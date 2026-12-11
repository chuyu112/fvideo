from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import signal
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)
from transports.cli_runner import resolve_cli_binary

CommandRunner = Callable[[list[str], float], Awaitable[tuple[int, str, str]]]

DEFAULT_AUDIO_MODEL = "seed_audio_v1_5"
DEFAULT_MUSIC_MODEL = "seed_music_1.0"
DEFAULT_TTS_SCENARIO = "omni-dubbing"

AUDIO_ROUTING_MODES: dict[str, dict[str, Any]] = {
    "dual_pass": {
        "id": "dual_pass",
        "name": "双轨精修 (DUAL_PASS · 推荐默认)",
        "description": "保留原片人声 + 720p 静音代理并发调用即梦 CLI 分别生成纯 BGM 与纯 SFX，三轨侧链闪避无损合轨",
        "keeps_original_vocal": True,
        "passes": ["bgm", "sfx"],
    },
    "bgm_only": {
        "id": "bgm_only",
        "name": "纯 BGM 跑量 (BGM_ONLY)",
        "description": "保留原片人声 + 720p 静音代理仅调用 1 次即梦 CLI 生成纯 BGM，两轨闪避无损合轨",
        "keeps_original_vocal": True,
        "passes": ["bgm"],
    },
    "single_pass": {
        "id": "single_pass",
        "name": "氛围快测 (SINGLE_PASS)",
        "description": "静音代理 1 次同出 BGM+SFX，适合无口播空镜或产品展示片快速打样",
        "keeps_original_vocal": False,
        "passes": ["single"],
    },
    "full_dub": {
        "id": "full_dub",
        "name": "全量翻配 (FULL_DUB)",
        "description": "720p 静音代理 + 干声参考音频 1 次重配全部配音与配乐（含防乱读画面字幕护栏）",
        "keeps_original_vocal": False,
        "passes": ["full_dub"],
    },
}

_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"}


def resolve_jimeng_binary(binary: str = "dreamina-canvas") -> str | None:
    """Safely locate the official `dreamina-canvas` binary without throwing on restricted paths."""
    env_override = (os.environ.get("DREAMINA_CANVAS_BIN") or os.environ.get("JIMENG_CLI_BIN") or "").strip()
    candidates: list[str] = [
        env_override,
        shutil.which(binary) or "",
        str(Path.home() / ".local" / "bin" / binary),
        f"/opt/homebrew/bin/{binary}",
        f"/usr/local/bin/{binary}",
    ]
    for c in candidates:
        if not c:
            continue
        try:
            if Path(c).is_file() and os.access(c, os.X_OK):
                return c
        except OSError:
            continue
    return None


def _sha256_file_sync(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


async def _default_run_subprocess(cmd: list[str], timeout_sec: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except asyncio.CancelledError:
        if proc.returncode is None and proc.pid:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.communicate()
        raise
    except TimeoutError as exc:
        if proc.returncode is None and proc.pid:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await proc.communicate()
        raise RetryableTransportError(f"dreamina-canvas timed out after {timeout_sec}s") from exc
    return (
        proc.returncode if proc.returncode is not None else -1,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


def _safe_parse_json(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        idx = text.find("{")
        if idx >= 0:
            try:
                parsed = json.loads(text[idx:])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def resolve_seed_audio_model(models_envelope: dict[str, Any] | None, *, mode: str = "tts") -> str:
    """
    Pick the best canonical model ID from `dreamina-canvas model ls --type audio --format json`.
    Falls back cleanly to `DEFAULT_AUDIO_MODEL` / `DEFAULT_MUSIC_MODEL` when unavailable.
    """
    default_id = DEFAULT_MUSIC_MODEL if mode == "music" else DEFAULT_AUDIO_MODEL
    if not isinstance(models_envelope, dict):
        return default_id

    data = models_envelope.get("data")
    items: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for key in ("items", "models", "list"):
            cand = data.get(key)
            if isinstance(cand, list):
                items = [it for it in cand if isinstance(it, dict)]
                break
    elif isinstance(data, list):
        items = [it for it in data if isinstance(it, dict)]
    elif isinstance(models_envelope.get("items"), list):
        items = [it for it in models_envelope["items"] if isinstance(it, dict)]

    if not items:
        return default_id

    def _model_id(item: dict[str, Any]) -> str:
        for k in ("canonicalModel", "model", "id", "name"):
            v = str(item.get(k) or "").strip()
            if v:
                return v
        return ""

    def _modes_of(item: dict[str, Any]) -> set[str]:
        raw = item.get("modes") or item.get("supportedModes") or []
        out: set[str] = set()
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, str):
                    out.add(entry.lower())
                elif isinstance(entry, dict):
                    m = str(entry.get("mode") or entry.get("id") or entry.get("name") or "").lower()
                    if m:
                        out.add(m)
        elif isinstance(raw, dict):
            out.update(str(k).lower() for k in raw)
        return out

    def _scenarios_of(item: dict[str, Any]) -> set[str]:
        raw = item.get("scenarios") or []
        out: set[str] = set()
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, str):
                    out.add(entry.lower())
                elif isinstance(entry, dict):
                    s = str(entry.get("scenario") or entry.get("id") or entry.get("name") or "").lower()
                    if s:
                        out.add(s)
        return out

    if mode == "music":
        for item in items:
            mid = _model_id(item)
            if mid and ("music" in _modes_of(item) or "music" in mid.lower()):
                return mid
        return default_id

    # Prefer a Seed Audio 1.5 model supporting omni-dubbing
    ranked: list[tuple[int, str]] = []
    for item in items:
        mid = _model_id(item)
        if not mid:
            continue
        low = mid.lower()
        modes = _modes_of(item)
        scenarios = _scenarios_of(item)
        score = 0
        if "seed_audio" in low or "seed-audio" in low or "seedaudio" in low:
            score += 50
        if "1_5" in low or "1.5" in low or "v1_5" in low:
            score += 30
        if "omni-dubbing" in scenarios:
            score += 20
        if "tts" in modes:
            score += 10
        if score > 0:
            ranked.append((score, mid))
    if ranked:
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return ranked[0][1]
    return default_id


async def check_jimeng_auth(
    *,
    binary: str = "dreamina-canvas",
    profile: str = "default",
    region: str = "cn",
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Read-only auth & version probe for `dreamina-canvas` (0 credits, never inspects credential files)."""
    bin_path = resolve_jimeng_binary(binary)
    if not bin_path and runner is None:
        return {
            "installed": False,
            "logged_in": False,
            "path": None,
            "version": None,
            "detail": "未安装即梦 CLI (dreamina-canvas)",
        }

    exec_fn = runner or _default_run_subprocess
    effective_bin = bin_path or binary
    version_str: str | None = None
    try:
        v_code, v_out, _ = await exec_fn([effective_bin, "version", "--format", "json"], 10.0)
        if v_code == 0:
            v_json = _safe_parse_json(v_out)
            if v_json and isinstance(v_json.get("data"), dict):
                version_str = str(v_json["data"].get("version") or "").strip() or None
    except Exception:
        version_str = None

    try:
        cmd = [
            effective_bin,
            "--profile",
            profile,
            "--region",
            region,
            "--non-interactive",
            "--format",
            "json",
            "auth",
            "account",
        ]
        code, stdout, stderr = await exec_fn(cmd, 15.0)
        parsed = _safe_parse_json(stdout)
        if code == 0 and parsed and parsed.get("ok") is True:
            acct = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
            display_name = str(acct.get("displayName") or acct.get("nickname") or acct.get("userName") or "").strip()
            detail = f"已登录即梦（{display_name}）" if display_name else "已登录即梦 CLI"
            return {
                "installed": True,
                "logged_in": True,
                "path": effective_bin,
                "version": version_str,
                "account": acct,
                "detail": detail,
            }
        err_msg = (
            str((parsed or {}).get("error", {}).get("message") or "").strip()
            or stderr.strip()
            or "Authentication is required"
        )
        return {
            "installed": True,
            "logged_in": False,
            "path": effective_bin,
            "version": version_str,
            "detail": f"未登录即梦 CLI：{err_msg}",
        }
    except Exception as exc:
        return {
            "installed": True,
            "logged_in": False,
            "path": effective_bin,
            "version": version_str,
            "detail": str(exc),
        }


async def run_jimeng_login(
    *,
    binary: str = "dreamina-canvas",
    profile: str = "default",
    region: str = "cn",
    no_browser: bool = False,
    timeout_sec: float = 300.0,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """
    Run the official device-code login flow (`auth login` -> `auth wait --device-code <deviceCode>`),
    strictly following the `dreamina-canvas-cli` skill protocol.
    """
    bin_path = resolve_jimeng_binary(binary)
    if not bin_path and runner is None:
        raise NonRetryableTransportError("未找到即梦 CLI（dreamina-canvas），请先安装即梦 CLI")

    exec_fn = runner or _default_run_subprocess
    effective_bin = bin_path or binary
    base = [
        effective_bin,
        "--profile",
        profile,
        "--region",
        region,
        "--non-interactive",
        "--format",
        "json",
    ]
    login_cmd = [*base, "auth", "login"]
    if no_browser:
        login_cmd.append("--no-browser")

    code, stdout, stderr = await exec_fn(login_cmd, 30.0)
    parsed = _safe_parse_json(stdout)
    if code != 0 or not parsed or parsed.get("ok") is not True:
        msg = (parsed or {}).get("error", {}).get("message") or stderr.strip() or stdout.strip()[:300]
        raise NonRetryableTransportError(f"即梦 CLI 发起登录失败：{msg}")

    data = parsed.get("data") if isinstance(parsed.get("data"), dict) else {}
    state_obj = data.get("state") if isinstance(data.get("state"), dict) else {}
    if state_obj.get("loggedIn") is True or str(data.get("status") or "").lower() == "logged_in":
        return await check_jimeng_auth(binary=effective_bin, profile=profile, region=region, runner=exec_fn)

    challenge = data.get("challenge") if isinstance(data.get("challenge"), dict) else {}
    device_code = str(challenge.get("deviceCode") or "").strip()
    verify_url = str(challenge.get("verificationUriComplete") or challenge.get("verificationUri") or "").strip()
    if not device_code:
        info = await check_jimeng_auth(binary=effective_bin, profile=profile, region=region, runner=exec_fn)
        if verify_url:
            info["verification_uri"] = verify_url
        return info

    wait_sec = max(30, int(timeout_sec))
    wait_cmd = [
        *base,
        "auth",
        "wait",
        "--device-code",
        device_code,
        "--timeout",
        f"{wait_sec}s",
    ]
    w_code, w_out, w_err = await exec_fn(wait_cmd, float(wait_sec + 15))
    info = await check_jimeng_auth(binary=effective_bin, profile=profile, region=region, runner=exec_fn)
    if verify_url:
        info["verification_uri"] = verify_url
    if w_code != 0 and not info.get("logged_in"):
        w_parsed = _safe_parse_json(w_out)
        err_msg = (w_parsed or {}).get("error", {}).get("message") or w_err.strip() or "等待授权超时"
        info["detail"] = f"即梦授权未完成：{err_msg}"
    return info


class JimengAudioProvider(BaseProvider):
    """
    Production adapter over the official Jimeng CLI (`dreamina-canvas`, v1.5.1+) for Seed Audio 1.5.

    Supports:
    - Zero-cost read-only discovery (`account`, `briefing`, `canvas_current`, `list_models`, `list_voices`)
    - `--dry-run` local validation and raw async `node create audio --run` + `operation status` polling
    - Full end-to-end Seed Audio 1.5 execution (`action="seed_audio_15"` or `wait_and_download=True`):
      canvas ensure -> SHA-256 deduplicated `resource upload` (silent video proxy / ref audio)
      -> `node create audio --run` (with stable `submit_id` + credit gate awareness)
      -> deterministic `operation wait` with 5s->15s backoff retry on the SAME `submit_id`
      -> `resource download` to local `output_path`
    - Never calls raw HTTP endpoints or reads local credential files.
    """

    name = "jimeng.seed_audio_15"

    def __init__(
        self,
        name: str = "jimeng.seed_audio_15",
        *,
        binary: str = "dreamina-canvas",
        profile: str = "default",
        region: str = "cn",
        timeout_sec: float = 240.0,
        retry_backoffs: tuple[float, ...] = (5.0, 15.0, 20.0),
        runner: CommandRunner | None = None,
    ) -> None:
        self.name = name
        self.binary = binary
        self.profile = profile
        self.region = region
        self.timeout_sec = timeout_sec
        self.retry_backoffs = retry_backoffs
        self._runner = runner or _default_run_subprocess
        self._resolved_models: dict[str, str] = {}
        self._uploaded_resource_cache: dict[tuple[str, str], str] = {}
        self._upload_lock = asyncio.Lock()
        self._project_lock = asyncio.Lock()

    def _base_cmd(self) -> list[str]:
        resolved = resolve_jimeng_binary(self.binary) or resolve_cli_binary(self.binary)
        return [
            resolved,
            "--profile",
            self.profile,
            "--region",
            self.region,
            "--non-interactive",
            "--format",
            "json",
        ]

    @staticmethod
    def _parse_cli_envelope(exit_code: int, stdout: str, stderr: str) -> dict[str, Any]:
        payload = _safe_parse_json(stdout)
        raw = stdout.strip()

        if exit_code == 11:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or "Authentication is required"
            raise NonRetryableTransportError(f"dreamina-canvas auth required (exit 11): {msg}", status_code=401)

        if exit_code in {2, 13}:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or raw[:300]
            diags = (payload or {}).get("error", {}).get("diagnostics") or []
            if isinstance(diags, list) and diags:
                details = "; ".join(
                    str(d.get("detail") or "") for d in diags if isinstance(d, dict) and d.get("detail")
                )
                if details:
                    msg = f"{msg} ({details})"
            raise NonRetryableTransportError(f"dreamina-canvas rejected request (exit {exit_code}): {msg}")

        if exit_code == 10:
            # Server requires explicit credit confirmation (HITL)
            return {
                "awaiting_confirmation": True,
                "exit_code": 10,
                "envelope": payload or {"raw": raw},
            }

        if exit_code in {1, 20} or exit_code != 0:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or raw[:300]
            raise RetryableTransportError(f"dreamina-canvas exited with code {exit_code}: {msg}")

        if payload is None:
            raise RetryableTransportError(f"dreamina-canvas returned non-JSON stdout: {raw[:300]}")

        if payload.get("ok") is False:
            err = payload.get("error") or {}
            raise RetryableTransportError(f"dreamina-canvas returned ok=false: {err}")

        return payload

    def build_command(self, req: CapabilityRequest) -> list[str]:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()

        if action in {"health", "account"}:
            return [*self._base_cmd(), "auth", "account"]
        if action == "briefing":
            return [*self._base_cmd(), "briefing"]
        if action == "canvas_current":
            return [*self._base_cmd(), "canvas", "current"]
        if action == "list_models":
            mtype = str(payload.get("model_type") or "audio")
            return [*self._base_cmd(), "model", "ls", "--type", mtype]
        if action == "list_voices":
            cmd = [*self._base_cmd(), "voice", "ls"]
            if payload.get("model"):
                cmd.extend(["--model", str(payload["model"])])
            return cmd
        if action == "translate_inspect":
            node_id = str(payload.get("node_id") or "").strip()
            if not node_id:
                raise NonRetryableTransportError("translate_inspect requires payload.node_id")
            cmd = [*self._base_cmd(), "node", "translate", "video", "inspect", "--node-id", node_id]
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])
            return cmd

        if req.capability == CapabilityType.AUDIO_SEPARATE:
            raise NonRetryableTransportError(
                "dreamina-canvas v1.5.1 does not expose a stem-separation (`separate`/`stem`) subcommand; "
                "route audio.separate to a dedicated local stem-separator plugin."
            )

        if req.capability == CapabilityType.AUDIO_DUB and str(payload.get("mode") or "") == "video_translate":
            node_id = str(payload.get("node_id") or "").strip()
            target_lang = str(payload.get("target_language") or "zh").strip()
            if not node_id:
                raise NonRetryableTransportError("video_translate requires payload.node_id")
            if payload.get("inspect_only"):
                cmd = [*self._base_cmd(), "node", "translate", "video", "inspect", "--node-id", node_id]
            else:
                cmd = [
                    *self._base_cmd(),
                    "node",
                    "translate",
                    "video",
                    "--node-id",
                    node_id,
                    "--target-language",
                    target_lang,
                ]
                if payload.get("dry_run"):
                    cmd.append("--dry-run")
                if payload.get("wait"):
                    cmd.append("--wait")
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])
            return cmd

        if req.capability in {CapabilityType.AUDIO_GENERATE, CapabilityType.AUDIO_DUB}:
            mode = str(payload.get("mode") or "tts").strip().lower()
            prompt = str(payload.get("prompt") or "").strip()
            if not prompt:
                raise NonRetryableTransportError(f"{self.name}: payload.prompt is required for audio generation")

            cmd = [*self._base_cmd(), "node", "create", "audio", "--mode", mode]
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])
            if payload.get("node_id"):
                cmd.extend(["--node-id", str(payload["node_id"])])
            if payload.get("submit_id"):
                cmd.extend(["--submit-id", str(payload["submit_id"])])

            if mode == "music":
                model = str(payload.get("model") or DEFAULT_MUSIC_MODEL)
                duration = float(payload.get("duration", 30))
                cmd.extend(["--model", model, "--duration", f"{duration:g}", "--prompt", prompt])
            else:
                model = str(payload.get("model") or DEFAULT_AUDIO_MODEL)
                scenario = str(payload.get("scenario") or DEFAULT_TTS_SCENARIO)
                cmd.extend(["--model", model, "--scenario", scenario, "--prompt", prompt])
                if payload.get("voice_id"):
                    cmd.extend(["--voice-id", str(payload["voice_id"])])

            for ref in payload.get("refs") or []:
                cmd.extend(["--ref", str(ref)])
            if payload.get("title"):
                cmd.extend(["--title", str(payload["title"])])
            if payload.get("credit_ceiling") is not None:
                cmd.extend(["--credit-ceiling", str(int(payload["credit_ceiling"]))])
            if payload.get("credit_token"):
                cmd.extend(["--credit-token", str(payload["credit_token"])])
            if payload.get("yes"):
                cmd.append("--yes")
            if payload.get("dry_run"):
                cmd.append("--dry-run")
            elif payload.get("run"):
                cmd.append("--run")
            return cmd

        raise NonRetryableTransportError(f"{self.name}: unsupported capability {req.capability.value}")

    async def _run_parsed(self, cmd: list[str], *, timeout_sec: float | None = None) -> dict[str, Any]:
        timeout = float(timeout_sec or self.timeout_sec)
        exit_code, stdout, stderr = await self._runner(cmd, timeout)
        return self._parse_cli_envelope(exit_code, stdout, stderr)

    async def ensure_project_id(
        self,
        *,
        project_id: str = "",
        canvas_name: str = "FVideo SeedAudio",
    ) -> tuple[str, str]:
        """Resolve an explicit project ID, reuse the currently bound canvas, or create & bind a fresh canvas."""
        if project_id.strip():
            return project_id.strip(), ""

        async with self._project_lock:
            cur = await self._run_parsed([*self._base_cmd(), "canvas", "current"], timeout_sec=30.0)
            cur_data = cur.get("data") if isinstance(cur.get("data"), dict) else {}
            cur_canvas = cur_data.get("currentCanvas")
            if isinstance(cur_canvas, dict):
                inner = cur_canvas.get("canvas") if isinstance(cur_canvas.get("canvas"), dict) else cur_canvas
                pid = str(inner.get("projectId") or inner.get("id") or "").strip()
                url = str(inner.get("webUrl") or "").strip()
                if pid:
                    return pid, url

            created = await self._run_parsed(
                [*self._base_cmd(), "canvas", "create", canvas_name, "--use"],
                timeout_sec=30.0,
            )
            c_data = created.get("data") if isinstance(created.get("data"), dict) else {}
            proj = c_data.get("project") if isinstance(c_data.get("project"), dict) else c_data
            pid = str(proj.get("projectId") or proj.get("id") or "").strip()
            url = str(proj.get("webUrl") or "").strip()
            if not pid:
                raise RetryableTransportError("dreamina-canvas canvas create 未返回有效 projectId")
            return pid, url

    async def _resolve_model(self, *, mode: str, explicit_model: str = "", auto_discover: bool = True) -> str:
        if explicit_model.strip():
            return explicit_model.strip()
        if mode in self._resolved_models:
            return self._resolved_models[mode]
        if auto_discover:
            try:
                env = await self._run_parsed(
                    [*self._base_cmd(), "model", "ls", "--type", "audio"],
                    timeout_sec=20.0,
                )
                picked = resolve_seed_audio_model(env, mode=mode)
                self._resolved_models[mode] = picked
                return picked
            except NonRetryableTransportError:
                raise
            except Exception:
                pass
        return DEFAULT_MUSIC_MODEL if mode == "music" else DEFAULT_AUDIO_MODEL

    async def upload_local_resource(
        self,
        *,
        project_id: str,
        file_path: str | Path,
        media_type: str,
        existing_cache: dict[str, str] | None = None,
    ) -> str:
        """Upload a local video/audio file to a Jimeng canvas project with SHA-256 deduplication."""
        src = Path(file_path)
        if not src.is_file():
            raise NonRetryableTransportError(f"上传即梦参考素材失败，文件不存在：{src}")

        sha = await asyncio.to_thread(_sha256_file_sync, src)
        async with self._upload_lock:
            if existing_cache and sha in existing_cache and existing_cache[sha]:
                return existing_cache[sha]
            cache_key = (project_id, sha)
            if cache_key in self._uploaded_resource_cache:
                return self._uploaded_resource_cache[cache_key]

            cmd = [
                *self._base_cmd(),
                "resource",
                "upload",
                "--project-id",
                project_id,
                "--file",
                str(src),
                "--type",
                media_type,
            ]
            res = await self._run_parsed(cmd, timeout_sec=180.0)
            data = res.get("data") if isinstance(res.get("data"), dict) else res
            rid = str(data.get("resourceId") or "").strip()
            if not rid:
                raise RetryableTransportError(f"dreamina-canvas resource upload 未返回有效 resourceId（{src.name}）")
            self._uploaded_resource_cache[cache_key] = rid
            if existing_cache is not None:
                existing_cache[sha] = rid
            return rid

    async def wait_for_operation(
        self,
        *,
        submit_id: str,
        project_id: str,
        timeout_sec: float = 180.0,
        interval_sec: int = 5,
    ) -> dict[str, Any]:
        """
        Deterministically wait on `operation wait <submitId>` with exponential backoff retry (5s -> 15s)
        using the EXACT SAME `submit_id` so interrupted polls never duplicate billable runs.
        """
        wait_cmd = [
            *self._base_cmd(),
            "operation",
            "wait",
            submit_id,
            "--project-id",
            project_id,
            "--timeout",
            f"{max(10, int(timeout_sec))}s",
            "--interval",
            f"{max(1, int(interval_sec))}s",
        ]
        last_exc: Exception | None = None
        max_attempts = 1 + len(self.retry_backoffs)
        for attempt in range(max_attempts):
            try:
                parsed = await self._run_parsed(wait_cmd, timeout_sec=float(timeout_sec) + 30.0)
                data = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
                state = str(data.get("state") or data.get("status") or "").lower()
                if state in {"failed", "error", "cancelled", "rejected"}:
                    raise NonRetryableTransportError(
                        f"{self.name}: operation {submit_id} ended in terminal failure state '{state}'"
                    )
                return data
            except RetryableTransportError as exc:
                last_exc = exc
                if attempt < len(self.retry_backoffs):
                    await asyncio.sleep(self.retry_backoffs[attempt])
                    continue
                raise
        raise RetryableTransportError(f"{self.name}: operation wait failed for {submit_id}: {last_exc}")

    @staticmethod
    def _extract_terminal_resource_id(data: dict[str, Any]) -> str:
        resources = data.get("resources")
        if isinstance(resources, list):
            for item in resources:
                if not isinstance(item, dict):
                    continue
                r_state = str(item.get("state") or item.get("status") or "succeeded").lower()
                if r_state in {"failed", "error", "rejected", "cancelled"}:
                    msg = str(item.get("message") or r_state)
                    raise NonRetryableTransportError(f"即梦 Seed Audio 1.5 生成资源失败：{msg}")
                rid = str(item.get("resourceId") or "").strip()
                if rid:
                    return rid
        rid_top = str(data.get("resourceId") or "").strip()
        if rid_top:
            return rid_top
        raise RetryableTransportError("dreamina-canvas operation wait 成功返回但未包含 resourceId")

    async def download_resource(
        self,
        *,
        resource_id: str,
        project_id: str,
        output_path: str | Path,
    ) -> Path:
        """Download a terminal audio resource to `output_path` and verify non-zero file size."""
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            *self._base_cmd(),
            "resource",
            "download",
            resource_id,
            "--project-id",
            project_id,
            "--output",
            str(dest),
        ]
        res = await self._run_parsed(cmd, timeout_sec=120.0)
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        reported_path = str(data.get("outputPath") or data.get("path") or "").strip()
        final_path = Path(reported_path) if reported_path and Path(reported_path).is_file() else dest
        if final_path.is_dir():
            cands = sorted(
                p for p in final_path.rglob("*") if p.is_file() and p.suffix.lower() in _AUDIO_EXTENSIONS
            )
            if cands:
                final_path = cands[0]
        if not final_path.is_file() or final_path.stat().st_size == 0:
            raise RetryableTransportError(f"dreamina-canvas resource download 未生成有效音频文件：{dest}")
        return final_path

    async def _invoke_end_to_end(self, req: CapabilityRequest) -> CapabilityResult:
        payload = dict(req.payload)
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise NonRetryableTransportError(f"{self.name}: payload.prompt is required for Seed Audio 1.5")

        canvas_name = str(payload.get("canvas_name") or f"FVideo · {req.run_id[:16]}")
        project_id, canvas_url = await self.ensure_project_id(
            project_id=str(payload.get("project_id") or ""),
            canvas_name=canvas_name,
        )

        uploaded_cache = payload.get("uploaded_resource_cache")
        if not isinstance(uploaded_cache, dict):
            uploaded_cache = None

        refs: list[str] = [str(r) for r in (payload.get("refs") or []) if str(r).strip()]
        video_path = str(payload.get("video_path") or payload.get("video_proxy") or "").strip()
        ref_audio_path = str(payload.get("ref_audio_path") or "").strip()

        audio_res_id: str | None = None
        if ref_audio_path:
            audio_res_id = await self.upload_local_resource(
                project_id=project_id,
                file_path=ref_audio_path,
                media_type="audio",
                existing_cache=uploaded_cache,
            )
            ref_tok = f"res:{audio_res_id}"
            if ref_tok not in refs:
                refs.append(ref_tok)
            if "@音频1" in prompt and f"{{{{res:{audio_res_id}}}}}" not in prompt:
                prompt = prompt.replace("@音频1", f"{{{{res:{audio_res_id}}}}}")

        video_res_id: str | None = None
        if video_path:
            video_res_id = await self.upload_local_resource(
                project_id=project_id,
                file_path=video_path,
                media_type="video",
                existing_cache=uploaded_cache,
            )
            ref_tok = f"res:{video_res_id}"
            if ref_tok not in refs:
                refs.append(ref_tok)

        audio_tool = str(payload.get("audio_tool") or payload.get("track") or "").strip().lower()
        requested_mode = str(payload.get("mode") or "").strip().lower()
        # In dreamina-canvas v1.5.1, `--mode music` does NOT accept `--ref` (video/audio references).
        # When any silent video proxy or audio ref is attached, route via `tts` + `omni-dubbing`.
        if refs:
            cli_mode = "tts"
            scenario = str(payload.get("scenario") or DEFAULT_TTS_SCENARIO)
        elif requested_mode == "music" or audio_tool == "music":
            cli_mode = "music"
            scenario = ""
        else:
            cli_mode = "tts"
            scenario = str(payload.get("scenario") or DEFAULT_TTS_SCENARIO)

        model_id = await self._resolve_model(
            mode=cli_mode,
            explicit_model=str(payload.get("model") or ""),
            auto_discover=bool(payload.get("auto_discover_model", False)),
        )

        raw_submit_id = str(payload.get("submit_id") or "").strip()
        if raw_submit_id:
            submit_id = raw_submit_id
        else:
            submit_seed = json.dumps(
                {
                    "project_id": project_id,
                    "mode": cli_mode,
                    "scenario": scenario,
                    "model": model_id,
                    "prompt": prompt,
                    "refs": sorted(refs),
                    "audio_tool": audio_tool,
                    "voice_id": str(payload.get("voice_id") or ""),
                    "duration": round(float(payload.get("duration") or payload.get("duration_sec") or 0.0), 3),
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            submit_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"jimeng-seed-audio:{submit_seed}"))
        create_payload: dict[str, Any] = {
            "project_id": project_id,
            "mode": cli_mode,
            "model": model_id,
            "prompt": prompt,
            "refs": refs,
            "submit_id": submit_id,
            "run": True,
            "title": str(payload.get("title") or payload.get("node_name") or f"SA15-{req.node_name[:20]}"),
        }
        if cli_mode == "music":
            raw_dur = float(payload.get("duration") or payload.get("duration_sec") or 30.0)
            create_payload["duration"] = max(30, round(raw_dur))
        else:
            create_payload["scenario"] = scenario
            if payload.get("voice_id"):
                create_payload["voice_id"] = str(payload["voice_id"])
        if payload.get("node_id"):
            create_payload["node_id"] = str(payload["node_id"])
        if payload.get("credit_ceiling") is not None:
            create_payload["credit_ceiling"] = int(payload["credit_ceiling"])
        if payload.get("credit_token"):
            create_payload["credit_token"] = str(payload["credit_token"])
        if payload.get("yes"):
            create_payload["yes"] = True

        sub_req = CapabilityRequest(
            capability=req.capability,
            run_id=req.run_id,
            node_name=req.node_name,
            payload=create_payload,
            timeout_sec=req.timeout_sec,
        )
        create_cmd = self.build_command(sub_req)
        parsed = await self._run_parsed(create_cmd, timeout_sec=min(float(req.timeout_sec or self.timeout_sec), 90.0))

        if parsed.get("awaiting_confirmation"):
            env = parsed.get("envelope") if isinstance(parsed.get("envelope"), dict) else {}
            cc = env.get("creditConfirmation") if isinstance(env.get("creditConfirmation"), dict) else {}
            min_ceiling = cc.get("minimumCreditCeiling")
            ceiling_hint = f"需批准至少 {min_ceiling} 积分，" if min_ceiling is not None else ""
            raw_summary = json.dumps(env, ensure_ascii=False)[:300]
            raise NonRetryableTransportError(
                f"即梦 CLI 需要积分确认（exit 10，{ceiling_hint}请确认报价后携带 "
                f"credit_token/credit_ceiling 续跑）：{raw_summary}"
            )

        data_obj = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        node_obj = data_obj.get("node") if isinstance(data_obj.get("node"), dict) else {}
        node_id = str(node_obj.get("nodeId") or data_obj.get("nodeId") or "").strip()
        submission = data_obj.get("submission") if isinstance(data_obj.get("submission"), dict) else {}
        returned_submit_id = str(
            submission.get("submitId") or data_obj.get("operationRef") or submit_id
        ).strip()

        timeout = float(req.timeout_sec or self.timeout_sec)
        waited = await self.wait_for_operation(
            submit_id=returned_submit_id,
            project_id=project_id,
            timeout_sec=timeout,
            interval_sec=int(payload.get("poll_interval_sec", 5)),
        )
        resource_id = self._extract_terminal_resource_id(waited)

        work_dir = Path(str(payload.get("work_dir") or Path.cwd()))
        default_out = work_dir / f"{req.node_name}_{returned_submit_id[:8]}.wav"
        dest_audio = Path(str(payload.get("output_path") or default_out))
        downloaded = await self.download_resource(
            resource_id=resource_id,
            project_id=project_id,
            output_path=dest_audio,
        )

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(downloaded),
                "audio_path": str(downloaded),
                "project_id": project_id,
                "canvas_url": canvas_url,
                "node_id": node_id,
                "submit_id": returned_submit_id,
                "task_id": returned_submit_id,
                "resource_id": resource_id,
                "refs_used": refs,
                "video_resource_id": video_res_id,
                "ref_audio_resource_id": audio_res_id,
                "model": model_id,
                "mode": cli_mode,
                "scenario": scenario or None,
                "track": audio_tool or "audio",
            },
            artifact_uri=str(downloaded),
        )

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()

        if action == "auth_status":
            info = await check_jimeng_auth(
                binary=self.binary,
                profile=self.profile,
                region=self.region,
                runner=self._runner,
            )
            return CapabilityResult(status="completed", provider=self.name, data=info)

        # Trigger full end-to-end Seed Audio 1.5 flow when explicitly requested or given local output/media files
        readonly_actions = {
            "health",
            "account",
            "briefing",
            "canvas_current",
            "list_models",
            "list_voices",
            "translate_inspect",
        }
        is_end_to_end = (
            action in {"seed_audio_15", "seed_audio_generate"}
            or bool(payload.get("wait_and_download"))
            or (
                req.capability in {CapabilityType.AUDIO_GENERATE, CapabilityType.AUDIO_DUB}
                and not payload.get("dry_run")
                and str(payload.get("mode") or "") != "video_translate"
                and bool(payload.get("output_path"))
                and bool(payload.get("run", True))
                and action not in readonly_actions
            )
        )
        if is_end_to_end:
            return await self._invoke_end_to_end(req)

        cmd = self.build_command(req)
        timeout = float(req.timeout_sec or self.timeout_sec)
        parsed = await self._run_parsed(cmd, timeout_sec=timeout)

        data_obj = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        submission = data_obj.get("submission") if isinstance(data_obj, dict) else None
        submit_id = submission.get("submitId") if isinstance(submission, dict) else None
        if isinstance(submit_id, str) and submit_id.strip():
            return CapabilityResult(
                status="pending_poll",
                provider=self.name,
                data=data_obj,
                external_task_id=submit_id.strip(),
                poll_after_sec=5,
            )

        return CapabilityResult(status="completed", provider=self.name, data=data_obj)

    async def poll_status(
        self,
        external_task_id: str,
        *,
        project_id: str | None = None,
    ) -> CapabilityResult | None:
        cmd = [*self._base_cmd(), "operation", "status", external_task_id]
        if project_id:
            cmd.extend(["--project-id", project_id])
        parsed = await self._run_parsed(cmd, timeout_sec=min(self.timeout_sec, 60.0))
        data_obj = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        state = str(data_obj.get("state") or data_obj.get("status") or "").lower()

        if state in {"succeeded", "completed", "done", "success"}:
            return CapabilityResult(status="completed", provider=self.name, data=data_obj)
        if state in {"failed", "error", "cancelled", "rejected"}:
            raise NonRetryableTransportError(
                f"{self.name}: async operation {external_task_id} ended in state '{state}'"
            )
        return None


class DreaminaVideoProvider(JimengAudioProvider):
    """Official `dreamina-canvas` video generation adapter (HappyWan / Seedance 2.5 / Wan 3.0)."""

    name = "dreamina.video"

    def __init__(
        self,
        *,
        binary: str = "dreamina-canvas",
        profile: str = "default",
        region: str = "cn",
        timeout_sec: float = 900.0,
        runner: CommandRunner | None = None,
    ) -> None:
        super().__init__(
            name=self.name,
            binary=binary,
            profile=profile,
            region=region,
            timeout_sec=timeout_sec,
            runner=runner,
        )
        self.capabilities = {CapabilityType.VIDEO_GENERATE}

    @staticmethod
    def _rewrite_prompt_mentions(prompt: str, ref_node_keys: list[str], input_files: list[str]) -> str:
        """Map @图片1/@图片2/@图片3 and @音频1/@音频3 mentions to Dreamina inline {{res:<id>}} tags."""
        import re

        img_rids: list[str] = []
        aud_rids: list[str] = []
        audio_exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
        for idx, raw_key in enumerate(ref_node_keys):
            rid = str(raw_key).removeprefix("res:").strip()
            if not rid:
                continue
            fpath = input_files[idx] if idx < len(input_files) else ""
            if Path(str(fpath)).suffix.lower() in audio_exts:
                aud_rids.append(rid)
            else:
                img_rids.append(rid)
        out = prompt
        for i, rid in enumerate(img_rids, start=1):
            out = re.sub(rf"@?[图圖]片{i}(?!\d)", f"{{{{res:{rid}}}}}", out)
        if aud_rids:
            first_aud = f"{{{{res:{aud_rids[0]}}}}}"
            out = re.sub(r"@?[音][频頻][134]", first_aud, out)
        return out

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        from plugins.custom.libtv_cli import LIBTV_MODELS, normalize_ratio, normalize_resolution

        payload = dict(req.payload or {})
        action = str(payload.get("action") or "").strip().lower()

        if action == "upload_refs":
            batch_name = str(payload.get("batch_name") or req.run_id)
            project_id, _ = await self.ensure_project_id(
                project_id=str(payload.get("project_id") or ""),
                canvas_name=f"FVideo-{batch_name[:28]}",
            )
            uploaded: dict[str, str] = dict(payload.get("existing_uploaded_refs") or {})
            hashes: dict[str, str] = dict(payload.get("existing_uploaded_ref_hashes") or {})
            for ref in payload.get("refs") or []:
                slot = str(ref.get("slot") or "").strip()
                fpath = str(ref.get("path") or "").strip()
                if not slot or not fpath or not Path(fpath).is_file():
                    continue
                sha = str(ref.get("sha256") or await asyncio.to_thread(_sha256_file_sync, fpath))
                if uploaded.get(slot) and hashes.get(slot) == sha:
                    continue
                kind = str(ref.get("kind") or "image").lower()
                media_type = "audio" if kind == "audio" else ("video" if kind == "video" else "image")
                rid = await self.upload_local_resource(
                    project_id=project_id,
                    file_path=fpath,
                    media_type=media_type,
                )
                uploaded[slot] = f"res:{rid}"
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

        model_id = str(payload.get("model_id") or "dreamina_happywan")
        spec = LIBTV_MODELS.get(model_id) or LIBTV_MODELS["dreamina_happywan"]
        canonical_model = str(spec["key"])
        resolution = normalize_resolution(spec["id"], str(payload.get("resolution") or spec["default_resolution"]))
        ratio = normalize_ratio(spec["id"], str(payload.get("ratio") or "9:16"))
        duration = max(int(spec["min_duration"]), min(int(spec["max_duration"]), int(payload.get("duration") or 24)))
        count = max(1, min(4, int(payload.get("count") or 1)))
        project_id, canvas_url = await self.ensure_project_id(
            project_id=str(payload.get("project_id") or ""),
            canvas_name=f"FVideo-{req.run_id[:16]}",
        )
        ref_node_keys = [str(k).strip() for k in (payload.get("ref_node_keys") or []) if str(k).strip()]
        raw_prompt = str(payload.get("prompt") or "").strip()
        if not raw_prompt:
            raise NonRetryableTransportError("即梦生视频缺少 prompt")
        prompt = self._rewrite_prompt_mentions(raw_prompt, ref_node_keys, list(req.input_files or []))
        mode = "m2v" if ref_node_keys else "t2v"

        raw_submit_id = str(payload.get("submit_id") or "").strip()
        if raw_submit_id:
            submit_id = raw_submit_id
        else:
            submit_seed = json.dumps(
                {
                    "project_id": project_id,
                    "mode": mode,
                    "model": canonical_model,
                    "ratio": ratio,
                    "resolution": resolution,
                    "duration": duration,
                    "count": count,
                    "prompt": prompt,
                    "refs": ref_node_keys,
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            submit_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"jimeng-video:{submit_seed}"))
        cmd = [
            *self._base_cmd(),
            "node",
            "create",
            "video",
            "--project-id",
            project_id,
            "--mode",
            mode,
            "--model",
            canonical_model,
            "--ratio",
            ratio,
            "--resolution",
            resolution,
            "--duration",
            str(duration),
            "--count",
            str(count),
            "--prompt",
            prompt,
            "--title",
            str(payload.get("node_name") or f"FVideo-{req.run_id[:8]}"),
            "--submit-id",
            submit_id,
            "--run",
            "--yes",
        ]
        for ref_key in ref_node_keys:
            typed = ref_key if ":" in ref_key else f"res:{ref_key}"
            cmd.extend(["--ref", typed])

        res = await self._run_parsed(cmd, timeout_sec=120.0)
        data_obj = res.get("data") if isinstance(res.get("data"), dict) else res
        submission = data_obj.get("submission") if isinstance(data_obj.get("submission"), dict) else {}
        eff_submit_id = str(submission.get("submitId") or data_obj.get("submitId") or submit_id).strip()
        node_id = str((data_obj.get("node") or {}).get("nodeId") or data_obj.get("nodeId") or "").strip()

        wait_timeout = float(payload.get("timeout_sec") or req.timeout_sec or 900.0)
        wait_data = await self.wait_for_operation(
            submit_id=eff_submit_id,
            project_id=project_id,
            timeout_sec=wait_timeout,
            interval_sec=5,
        )
        res_ids: list[str] = []
        for item in wait_data.get("resources") or []:
            if isinstance(item, dict):
                r_state = str(item.get("state") or item.get("status") or "succeeded").lower()
                if r_state in {"failed", "error", "rejected", "cancelled"}:
                    raise NonRetryableTransportError(f"即梦 {spec['name']} 生成失败：{item.get('message') or r_state}")
                rid = str(item.get("resourceId") or "").strip()
                if rid:
                    res_ids.append(rid)
        if not res_ids:
            rid = self._extract_terminal_resource_id(wait_data)
            if rid:
                res_ids.append(rid)
        if not res_ids:
            raise RetryableTransportError(
                f"即梦 {spec['name']} 任务完成但未返回 resourceId（submitId={eff_submit_id}）"
            )

        out_base = Path(str(payload.get("output_path") or f"workspace/fvideo_app/outputs/dreamina_{req.run_id}.mp4"))
        out_base.parent.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        for idx, rid in enumerate(res_ids, start=1):
            dst = out_base if idx == 1 else out_base.with_name(f"{out_base.stem}_v{idx}{out_base.suffix}")
            dl_cmd = [
                *self._base_cmd(),
                "resource",
                "download",
                rid,
                "--project-id",
                project_id,
                "--output",
                str(dst),
            ]
            await self._run_parsed(dl_cmd, timeout_sec=180.0)
            if not dst.is_file() or dst.stat().st_size == 0:
                raise RetryableTransportError(f"即梦视频下载为空：{dst}")
            saved_paths.append(str(dst))

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "project_id": project_id,
                "canvas_url": canvas_url,
                "task_id": eff_submit_id,
                "node_id": node_id,
                "resource_ids": res_ids,
                "output_path": saved_paths[0],
                "output_paths": saved_paths,
                "model_name": f"即梦 {spec['name']}",
            },
            artifact_uri=saved_paths[0],
        )


def build_providers() -> list[BaseProvider]:
    return [JimengAudioProvider(), DreaminaVideoProvider()]
