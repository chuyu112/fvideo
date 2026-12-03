from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

LIBTV_MODELS: dict[str, dict[str, Any]] = {
    "seedance_2_5": {
        "id": "seedance_2_5",
        "key": "star-video2.5",
        "name": "Seedance 2.5",
        "label": "Seedance 2.5（全能参考 · 音画同步 · 推荐）",
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "seedance_2_5_flash": {
        "id": "seedance_2_5_flash",
        "key": "star-video2.5-flash",
        "name": "Seedance 2.5 Flash",
        "label": "Seedance 2.5 Flash（高性价比 · 快速全能参考）",
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "seedance_2_5_draft": {
        "id": "seedance_2_5_draft",
        "key": "star-video2.5-draft",
        "name": "Seedance 2.5（样片模式）",
        "label": "Seedance 2.5 样片模式（480P 低成本试片）",
        "resolutions": ["480p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "magi_2": {
        "id": "magi_2",
        "key": "magi-2",
        "name": "MAGI-2",
        "label": "MAGI-2（1080P · 稳控多角色与手拿翡翠分镜）",
        "resolutions": ["1080p"],
        "default_resolution": "1080p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 15000,
    },
    "wan_3_0": {
        "id": "wan_3_0",
        "key": "wanx3.0",
        "name": "Wan 3.0",
        "label": "Wan 3.0（长提示词 · 全能参考）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "720P",
        "min_duration": 2,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
}


def safe_error(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", "[link]", str(text))
    cleaned = re.sub(r"(?:Bearer|token)[ =:]+\S+", "[redacted]", cleaned, flags=re.I)
    return cleaned.strip()[-500:]


def resolve_libtv_binary() -> str | None:
    env_bin = os.environ.get("LIBTV_BIN", "").strip()
    candidates = [
        env_bin,
        str(Path.home() / ".libtv" / "libtv"),
        shutil.which("libtv") or "",
        "/opt/homebrew/bin/libtv",
        "/usr/local/bin/libtv",
    ]
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return c
    return None


def _clean_env() -> dict[str, str]:
    allowed = {
        "HOME",
        "USERPROFILE",
        "PATH",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "LIBTV_CONFIG_DIR",
        "LIBTV_API_BASE_URL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    extra = f"{Path.home() / '.libtv'}:{Path.home() / '.local' / 'bin'}:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def normalize_resolution(model_id: str, resolution: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    for r in spec["resolutions"]:
        if r.lower() == resolution.lower():
            return r
    return str(spec["default_resolution"])


def normalize_ratio(model_id: str, ratio: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    cleaned = "adaptive" if ratio.strip().lower() in ("auto", "adaptive", "自适应") else ratio.strip()
    if cleaned in spec["ratios"]:
        return cleaned
    return "9:16" if "9:16" in spec["ratios"] else str(spec["ratios"][0])


def build_video_node_args(
    *,
    model_id: str,
    prompt: str,
    resolution: str,
    ratio: str,
    duration: int,
    project_id: str,
    node_name: str,
    ref_node_keys: list[str],
    enable_sound: bool = True,
    count: int = 1,
    enable_portrait_check: bool = True,
) -> list[str]:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    norm_res = normalize_resolution(model_id, resolution)
    norm_ratio = normalize_ratio(model_id, ratio)
    if not isinstance(duration, int) or duration < spec["min_duration"] or duration > spec["max_duration"]:
        raise ValueError(f"{spec['name']} 时长须在 {spec['min_duration']}–{spec['max_duration']} 秒之间")
    allowed_counts = spec.get("counts", [1, 2, 4])
    norm_count = count if count in allowed_counts else 1
    clean_prompt = prompt.strip()
    if not clean_prompt or len(clean_prompt) > spec["prompt_limit"]:
        raise ValueError(f"提示词为空或超过 {spec['prompt_limit']} 字符限制")
    if not ref_node_keys:
        raise ValueError("全能参考模式至少需要 1 个上传的参考节点")

    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "video",
        "--prompt",
        clean_prompt,
        "-s",
        f"model={spec['name']}",
        "-s",
        "modeType=mixed2video",
        "-s",
        f"resolution={norm_res}",
        "-s",
        f"ratio={norm_ratio}",
        "-s",
        f"duration={duration}",
        "-s",
        f"count={norm_count}",
    ]
    if spec.get("supports_sound_toggle", False):
        args.extend(["-s", f"enableSound={'on' if enable_sound else 'off'}"])
    if spec.get("supports_portrait_check", False):
        args.extend(["-s", f"enablePortraitCheck={1 if enable_portrait_check else 0}"])
    for node_key in ref_node_keys:
        args.extend(["--left", node_key])
    return args


def _parse_json_lenient(raw: str) -> dict[str, Any]:
    text = raw.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        idx = text.find("{")
        if idx >= 0:
            try:
                parsed = json.loads(text[idx:])
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except json.JSONDecodeError:
                pass
    raise RetryableTransportError(f"LibTV CLI 未返回有效 JSON：{safe_error(text)}")


async def run_libtv_cli(
    args: list[str],
    *,
    cwd: str | Path,
    expect_json: bool = True,
    timeout_sec: float = 600.0,
) -> Any:
    """Invoke the official `~/.libtv/libtv` binary as a subprocess (never reads credential files)."""
    bin_path = resolve_libtv_binary()
    if not bin_path:
        raise NonRetryableTransportError("未找到 LibTV CLI（~/.libtv/libtv），请先安装 LibTV CLI")
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        *args,
        cwd=str(cwd),
        env=_clean_env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise RetryableTransportError(f"LibTV CLI 超时（>{int(timeout_sec)}s）") from exc

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        msg = safe_error(stderr or stdout)
        if any(tok in msg.lower() for tok in ("401", "未登录", "登录", "unauthorized")):
            raise NonRetryableTransportError(f"LibTV 登录态已过期，请点击「登录 LibTV」重新授权：{msg}")
        raise RetryableTransportError(msg or f"LibTV CLI 退出码 {proc.returncode}")
    if not expect_json:
        return stdout
    return _parse_json_lenient(stdout)


async def check_libtv_auth(cwd: str | Path) -> dict[str, Any]:
    bin_path = resolve_libtv_binary()
    if not bin_path:
        return {"installed": False, "logged_in": False, "path": None, "detail": "未安装 ~/.libtv/libtv"}
    try:
        info = await run_libtv_cli(["account", "info"], cwd=cwd, expect_json=True, timeout_sec=15.0)
        return {
            "installed": True,
            "logged_in": True,
            "path": bin_path,
            "account": info,
            "detail": "已登录 LibTV",
        }
    except Exception as exc:
        return {
            "installed": True,
            "logged_in": False,
            "path": bin_path,
            "detail": str(exc),
        }


async def run_libtv_login(cwd: str | Path) -> dict[str, Any]:
    await run_libtv_cli(["login"], cwd=cwd, expect_json=False, timeout_sec=180.0)
    return await check_libtv_auth(cwd)


class LibTvCliProvider(BaseProvider):
    """
    Sanctioned thin custom plugin wrapping the official `~/.libtv/libtv` CLI for mixed2video
    multi-reference batch generation (`Seedance 2.5`, `Flash`, `Draft`, `MAGI-2`, `Wan 3.0`).
    Zero credential extraction; all status checks & downloads use official CLI subcommands.
    """

    def __init__(self, name: str = "libtv.cli") -> None:
        self.name = name

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()
        work_dir = Path(str(payload.get("work_dir") or Path.cwd()))
        work_dir.mkdir(parents=True, exist_ok=True)

        if action == "account_info":
            info = await check_libtv_auth(work_dir)
            return CapabilityResult(status="completed", provider=self.name, data=info)

        if action == "upload_refs":
            batch_name = str(payload.get("batch_name") or req.run_id)
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                created = await run_libtv_cli(
                    ["project", "create", f"FVideo · {batch_name}"],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=60.0,
                )
                project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
                if not project_id:
                    raise RetryableTransportError("LibTV 项目创建未返回有效项目 ID")

            uploaded: dict[str, str] = dict(payload.get("existing_uploaded_refs") or {})
            refs: list[dict[str, str]] = list(payload.get("refs") or [])
            for idx, ref in enumerate(refs, start=1):
                slot = str(ref["slot"])
                if slot in uploaded:
                    continue
                res = await run_libtv_cli(
                    ["upload", f"参考{idx}-{ref['label']}", "-p", project_id, "-f", ref["path"], "-t", ref["kind"]],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=120.0,
                )
                node_key = str(res.get("nodeKey") or "")
                if not node_key:
                    raise RetryableTransportError(f"LibTV 上传「{ref['label']}」未返回节点 key")
                uploaded[slot] = node_key
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"project_id": project_id, "uploaded_refs": uploaded},
            )

        if req.capability != CapabilityType.VIDEO_GENERATE:
            raise NonRetryableTransportError(f"{self.name}: unsupported capability {req.capability.value}")

        project_id = str(payload.get("project_id") or "").strip()
        if not project_id:
            raise NonRetryableTransportError(f"{self.name}: project_id is required")

        model_id = str(payload.get("model_id") or "seedance_2_5")
        prompt = str(payload.get("prompt") or "")
        resolution = str(payload.get("resolution") or LIBTV_MODELS.get(model_id, {}).get("default_resolution", "720p"))
        ratio = str(payload.get("ratio") or "9:16")
        duration = int(payload.get("duration", 21))
        node_name = str(payload.get("node_name") or f"FVideo-{req.node_name}")
        ref_node_keys = [str(k) for k in (payload.get("ref_node_keys") or []) if str(k)]
        dest_path = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}.mp4")))
        enable_sound = bool(payload.get("enable_sound", True))
        count = int(payload.get("count", 1))
        enable_portrait_check = bool(payload.get("enable_portrait_check", True))

        create_args = build_video_node_args(
            model_id=model_id,
            prompt=prompt,
            resolution=resolution,
            ratio=ratio,
            duration=duration,
            project_id=project_id,
            node_name=node_name,
            ref_node_keys=ref_node_keys,
            enable_sound=enable_sound,
            count=count,
            enable_portrait_check=enable_portrait_check,
        )

        node_id = str(payload.get("existing_node_id") or "").strip()
        if not node_id:
            created = await run_libtv_cli(create_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
            node_id = str(created.get("newNodeKey") or "")
            if not node_id:
                raise RetryableTransportError("LibTV 未返回有效视频节点 ID")

        # Official CLI `--run` blocks cleanly until terminal status JSON (no credential scraping)
        run_res = await run_libtv_cli(
            ["node", node_id, "-p", project_id, "--run"],
            cwd=work_dir,
            expect_json=True,
            timeout_sec=max(600.0, float(req.timeout_sec or 600.0)),
        )
        task_info = (run_res.get("data") or {}).get("taskInfo") or {}
        task_id = str(run_res.get("taskId") or task_info.get("taskId") or "")
        status_val = run_res.get("status")
        if status_val is None:
            status_val = task_info.get("status")
        if status_val == 3:
            raise RetryableTransportError("LibTV 远端任务生成失败（status=3）")

        dl_dir = work_dir / f"dl_{node_id}"
        dl_dir.mkdir(parents=True, exist_ok=True)
        await run_libtv_cli(
            ["download", "-n", node_id, "-p", project_id, "-o", str(dl_dir)],
            cwd=work_dir,
            expect_json=False,
            timeout_sec=240.0,
        )
        videos = [p for p in dl_dir.iterdir() if p.suffix.lower() in {".mp4", ".mov", ".webm"}]
        if not videos:
            raise RetryableTransportError("LibTV 下载目录未找到视频文件")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".partial")
        shutil.copy2(videos[0], tmp_path)
        os.replace(tmp_path, dest_path)

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(dest_path),
                "project_id": project_id,
                "node_id": node_id,
                "task_id": task_id,
                "model_id": model_id,
            },
            artifact_uri=str(dest_path),
        )


def build_providers() -> list[BaseProvider]:
    return [LibTvCliProvider()]
