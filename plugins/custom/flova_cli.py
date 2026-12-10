"""Flova CLI (`flova`) custom microkernel adapter plugin.

Strict compliance with Flova CLI official Skill & Runtime Contract:
- Invokes only the official released `flova` binary (`~/.local/bin/flova` or on PATH).
- Never inspects, prints, logs, or exposes `~/.flova/credentials.yaml` or API tokens.
- Parses the single-line JSON envelope `{code, message, request_id, data, error, _notice}` from stdout.
- Respects non-retryable human-action errors (`membership_required`, `insufficient_credits`,
  `user_action_required`, `401 UNAUTHORIZED`) and preserves recovery handles (`stream_chat_id`,
  `task_id`, `retry_status`, `retry_result`, `recover_current`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _enriched_env() -> dict[str, str]:
    env = dict(os.environ)
    home = str(Path.home())
    extra = f"{home}/.local/bin:{home}/.flova:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def resolve_flova_binary(configured: str | None = None) -> str | None:
    """Locate the official `flova` CLI binary safely."""
    candidates: list[str] = []
    if configured:
        candidates.append(configured)
    env_bin = os.environ.get("FLOVA_CLI_BIN", "").strip()
    if env_bin:
        candidates.append(env_bin)
    which_bin = shutil.which("flova", path=_enriched_env().get("PATH"))
    if which_bin:
        candidates.append(which_bin)
    home = Path.home()
    candidates.extend(
        [
            str(home / ".local" / "bin" / "flova"),
            "/opt/homebrew/bin/flova",
            "/usr/local/bin/flova",
        ]
    )
    for cand in candidates:
        p = Path(cand).expanduser()
        if _safe_is_file(p) and os.access(p, os.X_OK):
            return str(p)
    return None


def parse_flova_envelope(stdout: str) -> dict[str, Any]:
    """Parse the single-line JSON envelope written to stdout by Flova CLI."""
    text = (stdout or "").strip()
    if not text:
        return {}
    # Prefer parsing from the last non-empty JSON line (per runtime contract: one JSON envelope on stdout)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if ln.startswith("{") and ln.endswith("}"):
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    return {"raw_stdout": text}


def _sha256_file_sync(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _extract_resource_url(obj: Any) -> str | None:
    """Recursively locate a downloadable URL inside a `flova resource info` / export envelope."""
    if isinstance(obj, dict):
        for key in ("resource_url", "download_url", "video_url", "output_url", "url"):
            val = obj.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
        for val in obj.values():
            found = _extract_resource_url(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _extract_resource_url(item)
            if found:
                return found
    return None


def _run_flova_sync(
    args: list[str],
    *,
    binary: str | None = None,
    timeout_sec: float = 20.0,
) -> tuple[int, dict[str, Any], str]:
    exe = resolve_flova_binary(binary)
    if not exe:
        return 127, {}, "Flova CLI 未安装"
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=_enriched_env(),
        )
        return proc.returncode, parse_flova_envelope(proc.stdout), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, {}, f"命令超时（>{int(timeout_sec)}s）"
    except OSError as exc:
        return 1, {}, str(exc)


def check_flova_auth(binary: str | None = None) -> dict[str, Any]:
    """Check whether Flova CLI is installed and actively authenticated (`account user`, not token_stored alone)."""
    exe = resolve_flova_binary(binary)
    if not exe:
        return {
            "installed": False,
            "logged_in": False,
            "binary": "",
            "version": "",
            "profile": "",
            "detail": "未安装 Flova CLI（运行 curl -fsSL https://cli.flova.ai/install-cn.sh | sh 安装）",
        }

    _, env_ver, _ = _run_flova_sync(["version"], binary=exe, timeout_sec=10.0)
    ver_data = env_ver.get("data") if isinstance(env_ver.get("data"), dict) else {}
    version = str(ver_data.get("version") or "")
    update_notice = (
        env_ver.get("_notice", {}).get("update")
        if isinstance(env_ver.get("_notice"), dict)
        else None
    )

    _, env_st, _ = _run_flova_sync(["auth", "status"], binary=exe, timeout_sec=10.0)
    st_data = env_st.get("data") if isinstance(env_st.get("data"), dict) else {}
    profile = str(st_data.get("profile") or "prod")
    api_base = str(st_data.get("api_base") or "")
    token_stored = bool(st_data.get("token_stored"))

    rc_u, env_u, stderr_u = _run_flova_sync(["account", "user"], binary=exe, timeout_sec=12.0)
    code_u = env_u.get("code")
    logged_in = rc_u == 0 and code_u == 0
    user_data = env_u.get("data") if isinstance(env_u.get("data"), dict) else {}

    if logged_in:
        nickname = str(
            user_data.get("nickname")
            or user_data.get("name")
            or user_data.get("email")
            or user_data.get("user_id")
            or "已授权"
        )
        detail = f"Flova {version} 已登录（{nickname} · {profile}）"
    else:
        msg_u = str(env_u.get("message") or stderr_u or "需要浏览器登录授权")
        if token_stored:
            detail = f"Flova {version} 凭证已过期或未生效（{msg_u}），请点击重新登录"
        else:
            detail = f"Flova {version} 未登录（{msg_u}），请点击登录 Flova"

    return {
        "installed": True,
        "logged_in": logged_in,
        "binary": exe,
        "version": version,
        "profile": profile,
        "api_base": api_base,
        "upgrade_url": str(user_data.get("upgrade_url") or ""),
        "update_available": bool(update_notice),
        "detail": detail,
    }


def run_flova_login(
    *,
    binary: str | None = None,
    no_browser: bool = False,
    timeout_sec: float = 180.0,
) -> dict[str, Any]:
    """Run official `flova auth login` browser flow (or `--no-browser` URL flow)."""
    exe = resolve_flova_binary(binary)
    if not exe:
        return {
            "ok": False,
            "error": "未找到 Flova CLI，请先安装：curl -fsSL https://cli.flova.ai/install-cn.sh | sh",
            "flova": check_flova_auth(binary),
        }

    args = ["auth", "login"]
    if no_browser:
        args.append("--no-browser")

    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=_enriched_env(),
        )
        combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
        urls = _URL_RE.findall(combined)
        status = check_flova_auth(exe)
        ok = bool(status.get("logged_in"))
        return {
            "ok": ok,
            "auth_url": urls[0] if urls else "",
            "flova": status,
            "error": "" if ok else (status.get("detail") or combined[:240] or "Flova 登录未完成"),
        }
    except subprocess.TimeoutExpired:
        status = check_flova_auth(exe)
        return {
            "ok": bool(status.get("logged_in")),
            "flova": status,
            "error": "" if status.get("logged_in") else "Flova 浏览器登录等待超时，请重试",
        }
    except OSError as exc:
        return {"ok": False, "error": str(exc), "flova": check_flova_auth(exe)}


class FlovaCLIProvider(BaseProvider):
    """Thin microkernel plugin wrapping the official Flova CLI (`flova`)."""

    name = "flova.cli"

    def __init__(
        self,
        *,
        name: str = "flova.cli",
        binary: str | None = None,
        profile: str | None = None,
        timeout_sec: float = 1800.0,
    ) -> None:
        self.name = name
        self.configured_binary = binary
        self.profile = profile
        self.timeout_sec = timeout_sec
        self._upload_lock = asyncio.Lock()

    def _base_cmd(self) -> list[str]:
        exe = resolve_flova_binary(self.configured_binary)
        if not exe:
            raise NonRetryableTransportError(
                "未找到 Flova CLI（请运行 `curl -fsSL https://cli.flova.ai/install-cn.sh | sh` 安装）"
            )
        cmd = [exe]
        if self.profile:
            cmd.extend(["--profile", self.profile])
        return cmd

    def _raise_for_envelope_error(self, envelope: dict[str, Any], rc: int, stderr: str) -> None:
        code = envelope.get("code")
        if rc == 0 and code == 0:
            return
        code_str = str(code or rc)
        message = str(envelope.get("message") or stderr or f"flova exited with code {rc}")
        req_id = str(envelope.get("request_id") or "")
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        err = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
        retryable = bool(err.get("retryable", False))
        user_action = str(err.get("user_action_required") or "")
        hint = str(err.get("hint") or "")
        upgrade_url = str(data.get("upgrade_url") or "")

        req_suffix = f" [request_id={req_id}]" if req_id else ""
        if code_str == "membership_required" or user_action == "subscribe":
            url_hint = f" 订阅链接：{upgrade_url}" if upgrade_url else ""
            raise NonRetryableTransportError(
                f"Flova 账号尚未开通 CLI 会员权限（{message}）。{url_hint}{req_suffix}"
            )
        if code_str == "insufficient_credits" or user_action == "buy_credits":
            url_hint = f" 充值链接：{upgrade_url}" if upgrade_url else ""
            raise NonRetryableTransportError(
                f"Flova 积分不足（{message}），请充值后继续当前项目。{url_hint}{req_suffix}"
            )
        if code_str in {"401", "unauthorized", "UNAUTHORIZED"} or str(data.get("error_code") or "") == "UNAUTHORIZED":
            raise NonRetryableTransportError(
                f"Flova 未登录或凭证已失效，请运行 `flova auth login` 完成浏览器授权。{req_suffix}"
            )
        if user_action:
            raise NonRetryableTransportError(
                f"Flova 需要人工处理（{user_action}）：{message}。{hint}{req_suffix}"
            )
        if retryable or code_str in {
            "agent_busy",
            "run_result_not_ready",
            "export_timeout",
            "download_timeout",
            "interrupted",
        }:
            recovery = (
                str(data.get("retry_result") or data.get("retry_status") or data.get("recover_current") or hint)
            )
            extra = f"（恢复命令：{recovery}）" if recovery else ""
            raise RetryableTransportError(f"Flova 任务可恢复/重试（{code_str}）：{message}{extra}{req_suffix}")
        raise NonRetryableTransportError(f"Flova CLI 错误（{code_str}）：{message}{req_suffix}")

    async def _run_cli(
        self,
        args: list[str],
        *,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        cmd = [*self._base_cmd(), *args]
        eff_timeout = float(timeout_sec or self.timeout_sec)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_enriched_env(),
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=eff_timeout)
        except TimeoutError:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except TimeoutError:
                proc.kill()
            raise RetryableTransportError(
                f"Flova CLI 本地等待超时（>{int(eff_timeout)}s）；"
                "后端任务可能仍在运行，请用 `flova run current` 恢复观测"
            )
        stdout_text = stdout_b.decode("utf-8", errors="replace")
        stderr_text = stderr_b.decode("utf-8", errors="replace").strip()
        envelope = parse_flova_envelope(stdout_text)
        self._raise_for_envelope_error(envelope, proc.returncode or 0, stderr_text)
        return envelope

    async def upload_file(
        self,
        file_path: str | Path,
        *,
        work_dir: str | Path,
        timeout_sec: float = 600.0,
    ) -> tuple[Path, dict[str, Any]]:
        """Upload a local media file via `flova upload` and cache its envelope JSON by SHA-256."""
        src = Path(file_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"Flova 上传文件不存在：{src}")
        wdir = Path(work_dir)
        wdir.mkdir(parents=True, exist_ok=True)
        sha = await asyncio.to_thread(_sha256_file_sync, src)
        env_file = wdir / f"flova_upload_{sha[:12]}.json"

        async with self._upload_lock:
            if env_file.is_file() and env_file.stat().st_size > 2:
                try:
                    cached = json.loads(env_file.read_text(encoding="utf-8"))
                    if isinstance(cached, dict) and cached.get("code") == 0:
                        return env_file, cached
                except Exception:
                    pass
            envelope = await self._run_cli(
                ["upload", str(src), "--timeout", str(int(timeout_sec))],
                timeout_sec=timeout_sec + 30.0,
            )
            env_file.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
            return env_file, envelope

    async def create_project(self, name: str, description: str = "") -> dict[str, Any]:
        args = ["project", "create", "--name", name]
        if description:
            args.extend(["--description", description])
        env = await self._run_cli(args, timeout_sec=60.0)
        return env.get("data") if isinstance(env.get("data"), dict) else {}

    async def list_projects(self, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        env = await self._run_cli(
            ["project", "list", "--page", str(page), "--page-size", str(page_size)],
            timeout_sec=30.0,
        )
        return env.get("data") if isinstance(env.get("data"), dict) else {}

    async def list_skills(self, *, view: str = "all") -> dict[str, Any]:
        env = await self._run_cli(["skill", "list", "--view", view], timeout_sec=30.0)
        return env.get("data") if isinstance(env.get("data"), dict) else {}

    async def run_agent(
        self,
        project_id: str,
        content: str,
        *,
        file_envelopes: list[str | Path] | None = None,
        skill_id: str | None = None,
        skill_share_code: str | None = None,
        timeout_sec: float = 1800.0,
    ) -> dict[str, Any]:
        if skill_id and skill_share_code:
            raise NonRetryableTransportError("Flova run 不允许同时传入 skill_id 与 skill_share_code")
        args = ["run", project_id, "--content", content, "--timeout", str(int(timeout_sec))]
        if skill_share_code:
            args.extend(["--skill-share-code", skill_share_code.strip()])
        elif skill_id:
            args.extend(["--skill-id", skill_id.strip()])
        for fpath in file_envelopes or []:
            args.extend(["--file-from", str(fpath)])
        env = await self._run_cli(args, timeout_sec=timeout_sec + 60.0)
        return env.get("data") if isinstance(env.get("data"), dict) else {}

    async def download_url_to_path(self, url: str, output_path: str | Path) -> Path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(follow_redirects=True, timeout=180.0) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with out.open("wb") as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                        fh.write(chunk)
        if not out.is_file() or out.stat().st_size == 0:
            raise RetryableTransportError(f"Flova 产物下载为空：{out}")
        return out

    async def download_resource(
        self,
        project_id: str,
        resource_id: str,
        output_path: str | Path,
    ) -> Path:
        env = await self._run_cli(["resource", "info", project_id, resource_id], timeout_sec=60.0)
        url = _extract_resource_url(env.get("data"))
        if not url:
            raise NonRetryableTransportError(f"Flova resource info 未返回可下载 URL（resource_id={resource_id}）")
        return await self.download_url_to_path(url, output_path)

    async def export_video(
        self,
        project_id: str,
        *,
        output_path: str | Path | None = None,
        timeout_sec: float = 1800.0,
    ) -> dict[str, Any]:
        readiness = await self._run_cli(["export", "readiness", project_id], timeout_sec=60.0)
        r_data = readiness.get("data") if isinstance(readiness.get("data"), dict) else {}
        if r_data.get("ready") is False:
            raise RetryableTransportError("Flova 项目时间线尚未就绪（timeline_not_ready），请先继续生成或装配时间线")

        env = await self._run_cli(
            ["export", "video", project_id, "--timeout", str(int(timeout_sec))],
            timeout_sec=timeout_sec + 60.0,
        )
        e_data = env.get("data") if isinstance(env.get("data"), dict) else {}
        local_path: str | None = None
        if output_path:
            dl_url = _extract_resource_url(e_data)
            if dl_url:
                saved = await self.download_url_to_path(dl_url, output_path)
                local_path = str(saved)
        return {
            "project_id": project_id,
            "task_id": str(e_data.get("task_id") or ""),
            "status": str(e_data.get("status") or "completed"),
            "output_path": local_path,
        }

    @staticmethod
    def _collect_artifacts(run_data: dict[str, Any], media_type: str | None = None) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for msg in run_data.get("assistant_messages") or []:
            if not isinstance(msg, dict):
                continue
            for art in msg.get("artifacts") or []:
                if not isinstance(art, dict):
                    continue
                if media_type and str(art.get("media_type") or "").lower() != media_type:
                    continue
                if str(art.get("status") or "success").lower() in {"failed", "error"}:
                    continue
                artifacts.append(art)
        return artifacts

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        payload = dict(req.payload or {})
        action = str(payload.get("action") or "").strip().lower()
        timeout_sec = float(payload.get("timeout_sec") or req.timeout_sec or self.timeout_sec)

        if action == "project_list":
            data = await self.list_projects(
                page=int(payload.get("page") or 1),
                page_size=int(payload.get("page_size") or 20),
            )
            return CapabilityResult(status="completed", provider=self.name, data=data)

        if action == "project_create":
            data = await self.create_project(
                name=str(payload.get("name") or f"FVideo-{req.run_id}"),
                description=str(payload.get("description") or ""),
            )
            return CapabilityResult(status="completed", provider=self.name, data=data)

        if action == "skill_list":
            data = await self.list_skills(view=str(payload.get("view") or "all"))
            return CapabilityResult(status="completed", provider=self.name, data=data)

        if action == "upload_refs":
            work_dir = Path(str(payload.get("work_dir") or "workspace/fvideo_app/flova_work"))
            work_dir.mkdir(parents=True, exist_ok=True)
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                proj = await self.create_project(
                    name=str(payload.get("batch_name") or f"FVideo-{req.run_id}"),
                    description="FVideo multi-ref video batch",
                )
                project_id = str(proj.get("project_id") or proj.get("id") or "")
                if not project_id:
                    raise RetryableTransportError("Flova project create 未返回 project_id")
            uploaded: dict[str, str] = dict(payload.get("existing_uploaded_refs") or {})
            hashes: dict[str, str] = dict(payload.get("existing_uploaded_ref_hashes") or {})
            for ref in payload.get("refs") or []:
                slot = str(ref.get("slot") or "").strip()
                fpath = str(ref.get("path") or "").strip()
                if not slot or not fpath or not Path(fpath).is_file():
                    continue
                sha = str(ref.get("sha256") or await asyncio.to_thread(_sha256_file_sync, Path(fpath)))
                if uploaded.get(slot) and hashes.get(slot) == sha and Path(uploaded[slot]).is_file():
                    continue
                ep, _ = await self.upload_file(fpath, work_dir=work_dir, timeout_sec=min(timeout_sec, 600.0))
                uploaded[slot] = str(ep)
                hashes[slot] = sha
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "project_id": project_id,
                    "uploaded_refs": uploaded,
                    "uploaded_ref_hashes": hashes,
                },
            )

        if action == "upload":
            fp = str(payload.get("file_path") or (req.input_files[0] if req.input_files else ""))
            work_dir = str(payload.get("work_dir") or "workspace/fvideo_app/flova_work")
            env_path, env = await self.upload_file(fp, work_dir=work_dir, timeout_sec=min(timeout_sec, 600.0))
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"envelope_path": str(env_path), "upload": env.get("data")},
            )

        if action == "export_video":
            project_id = str(payload.get("project_id") or "")
            if not project_id:
                raise NonRetryableTransportError("flova export_video 缺少 project_id")
            out_path = payload.get("output_path")
            res_data = await self.export_video(project_id, output_path=out_path, timeout_sec=timeout_sec)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data=res_data,
                artifact_uri=res_data.get("output_path"),
            )

        # High-level run / video_generate / image_generate flow
        work_dir = Path(str(payload.get("work_dir") or "workspace/fvideo_app/flova_work"))
        work_dir.mkdir(parents=True, exist_ok=True)
        project_id = str(payload.get("project_id") or "").strip()
        project_url = ""
        if not project_id:
            proj = await self.create_project(
                name=str(payload.get("project_name") or payload.get("node_name") or f"FVideo-{req.run_id}"),
                description=str(payload.get("description") or "Created via FVideo microkernel"),
            )
            project_id = str(proj.get("project_id") or proj.get("id") or "")
            project_url = str(proj.get("project_url") or "")
            if not project_id:
                raise RetryableTransportError("Flova project create 未返回 project_id")

        envelope_paths: list[Path] = []
        pre_uploaded = payload.get("ref_node_keys") or []
        if isinstance(pre_uploaded, list) and pre_uploaded and all(Path(str(p)).is_file() for p in pre_uploaded):
            envelope_paths = [Path(str(p)) for p in pre_uploaded]
        else:
            raw_files: list[str] = []
            for candidate_list in (payload.get("ref_image_paths"), payload.get("files"), req.input_files):
                if isinstance(candidate_list, list):
                    for fp in candidate_list:
                        s = str(fp or "").strip()
                        if s and s not in raw_files and Path(s).is_file():
                            raw_files.append(s)
            for fp in raw_files:
                ep, _ = await self.upload_file(fp, work_dir=work_dir, timeout_sec=min(timeout_sec, 600.0))
                envelope_paths.append(ep)

        content = str(payload.get("content") or payload.get("prompt") or "").strip()
        if not content:
            raise NonRetryableTransportError("Flova run 缺少 prompt/content")
        if req.capability == CapabilityType.VIDEO_GENERATE and payload.get("model_id"):
            from plugins.custom.libtv_cli import LIBTV_MODELS

            m_spec = LIBTV_MODELS.get(str(payload.get("model_id"))) or {}
            m_name = str(m_spec.get("name") or payload.get("model_id"))
            m_res = str(payload.get("resolution") or m_spec.get("default_resolution") or "480P")
            m_ratio = str(payload.get("ratio") or "9:16")
            m_dur = int(payload.get("duration") or 24)
            m_sound = "开启原生音频" if payload.get("enable_sound", True) else "静音无音频"
            content = (
                f"请直接使用 {m_name} 视频模型生成单段成片视频"
                f"（清晰度 {m_res}、比例 {m_ratio}、时长 {m_dur} 秒、{m_sound}），"
                "严格参考已上传的人物/场景/音频附件，一步生成并交付最终视频产物：\n\n"
                f"{content}"
            )
        elif req.capability == CapabilityType.IMAGE_GENERATE and "do not generate video" not in content.lower():
            content = (
                f"{content}\n"
                "（仅生成静态图片参考产物，不要生成视频、音频或时间线。）"
            )

        credits_before: float | None = None
        try:
            auth_before = await asyncio.to_thread(check_flova_auth, self.configured_binary)
            if auth_before.get("credits_balance") is not None:
                credits_before = float(auth_before["credits_balance"])
        except Exception:
            credits_before = None

        run_data = await self.run_agent(
            project_id,
            content,
            file_envelopes=envelope_paths,
            skill_id=str(payload.get("skill_id") or "").strip() or None,
            skill_share_code=str(payload.get("skill_share_code") or "").strip() or None,
            timeout_sec=timeout_sec,
        )
        credits_used: float | None = None
        if credits_before is not None:
            try:
                auth_after = await asyncio.to_thread(check_flova_auth, self.configured_binary)
                if auth_after.get("credits_balance") is not None:
                    diff = round(credits_before - float(auth_after["credits_balance"]), 2)
                    if diff >= 0:
                        credits_used = diff
            except Exception:
                credits_used = None
        if credits_used is not None:
            run_data = dict(run_data)
            run_data["credits_used"] = credits_used
        project_url = str(run_data.get("project_url") or project_url)
        stream_chat_id = str(run_data.get("stream_chat_id") or "")

        want_media = (
            "image"
            if req.capability == CapabilityType.IMAGE_GENERATE or action == "image_generate"
            else ("video" if req.capability == CapabilityType.VIDEO_GENERATE or action == "video_generate" else None)
        )
        artifacts = self._collect_artifacts(run_data, media_type=want_media)
        if not artifacts and want_media:
            artifacts = self._collect_artifacts(run_data, media_type=None)

        output_path = str(payload.get("output_path") or "").strip()
        saved_path: str | None = None
        if output_path:
            if payload.get("export_video") and want_media == "video":
                exp = await self.export_video(project_id, output_path=output_path, timeout_sec=timeout_sec)
                saved_path = exp.get("output_path")
            elif artifacts:
                first_art = artifacts[0]
                direct_url = _extract_resource_url(first_art)
                rid = str(first_art.get("resource_id") or "")
                if direct_url:
                    saved_path = str(await self.download_url_to_path(direct_url, output_path))
                elif rid:
                    saved_path = str(await self.download_resource(project_id, rid, output_path))

        # Redact signed URLs from durable returned artifacts per Flova Skill security guidance
        safe_artifacts = [
            {
                "resource_id": str(a.get("resource_id") or ""),
                "media_type": str(a.get("media_type") or ""),
                "artifact_role": str(a.get("artifact_role") or ""),
                "status": str(a.get("status") or ""),
            }
            for a in artifacts
        ]
        texts: list[str] = []
        for msg in run_data.get("assistant_messages") or []:
            if not isinstance(msg, dict):
                continue
            for block in msg.get("contents") or []:
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                    texts.append(str(block["text"]))

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "project_id": project_id,
                "project_url": project_url,
                "stream_chat_id": stream_chat_id,
                "output_path": saved_path,
                "output_paths": [saved_path] if saved_path else [],
                "artifacts": safe_artifacts,
                "reply_text": "\n".join(texts).strip(),
                "model_name": "Flova Agent",
                "credits_used": credits_used,
            },
            artifact_uri=saved_path,
        )


def build_providers() -> list[BaseProvider]:
    return [FlovaCLIProvider()]
