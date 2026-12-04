from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

MIN_VIDEO_COUNT = 1
MAX_VIDEO_COUNT = 20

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
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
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
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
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
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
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
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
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
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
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


def plan_libtv_count_chunks(total_count: int, allowed: list[int] | None = None) -> list[int]:
    """Decompose a linear 1..20 count into optimal LibTV single-node chunks (e.g. [4, 2, 1])."""
    remaining = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(total_count)))
    valid = sorted({int(c) for c in (allowed or [1, 2, 4]) if int(c) > 0}, reverse=True)
    if 1 not in valid:
        valid.append(1)
    chunks: list[int] = []
    while remaining > 0:
        picked = next((c for c in valid if c <= remaining), 1)
        chunks.append(picked)
        remaining -= picked
    return chunks


def _extract_downloaded_videos(dl_dir: Path) -> list[Path]:
    """Collect direct video files and safely unpack any ZIP bundles created for count > 1."""
    video_exts = {".mp4", ".mov", ".webm"}
    for zip_path in sorted(dl_dir.glob("*.zip")):
        extract_dir = dl_dir / f"unzipped_{zip_path.stem}"
        extract_dir.mkdir(parents=True, exist_ok=True)
        base_resolved = extract_dir.resolve()
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                target = (extract_dir / member.filename).resolve()
                if not target.is_relative_to(base_resolved):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
    return sorted(
        p
        for p in dl_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in video_exts and not p.name.startswith("._")
    )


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
        spec = LIBTV_MODELS.get(model_id)
        if not spec:
            raise NonRetryableTransportError(f"不支持的 LibTV 模型：{model_id}")
        prompt = str(payload.get("prompt") or "")
        resolution = str(payload.get("resolution") or spec.get("default_resolution", "720p"))
        ratio = str(payload.get("ratio") or "9:16")
        duration = int(payload.get("duration", 21))
        node_name = str(payload.get("node_name") or f"FVideo-{req.node_name}")
        ref_node_keys = [str(k) for k in (payload.get("ref_node_keys") or []) if str(k)]
        dest_path = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}.mp4")))
        enable_sound = bool(payload.get("enable_sound", True))
        requested_count = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(payload.get("count", 1))))
        enable_portrait_check = bool(payload.get("enable_portrait_check", True))

        chunks = plan_libtv_count_chunks(requested_count, spec.get("counts"))
        existing_node_id = str(payload.get("existing_node_id") or "").strip() if len(chunks) == 1 else ""
        node_ids: list[str] = []
        task_ids: list[str] = []
        downloaded_videos: list[Path] = []
        per_chunk_timeout = max(600.0, float(req.timeout_sec or 600.0) / max(1, len(chunks)))

        for c_idx, chunk_count in enumerate(chunks, start=1):
            chunk_node_name = node_name if len(chunks) == 1 else f"{node_name}-b{c_idx}"
            create_args = build_video_node_args(
                model_id=model_id,
                prompt=prompt,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                project_id=project_id,
                node_name=chunk_node_name,
                ref_node_keys=ref_node_keys,
                enable_sound=enable_sound,
                count=chunk_count,
                enable_portrait_check=enable_portrait_check,
            )

            chunk_node_id = existing_node_id if c_idx == 1 and existing_node_id else ""
            if not chunk_node_id:
                created = await run_libtv_cli(create_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
                chunk_node_id = str(created.get("newNodeKey") or "")
                if not chunk_node_id:
                    raise RetryableTransportError(f"LibTV 第 {c_idx}/{len(chunks)} 批未返回有效视频节点 ID")
            node_ids.append(chunk_node_id)

            # Official CLI `--run` blocks cleanly until terminal status JSON (no credential scraping)
            run_res = await run_libtv_cli(
                ["node", chunk_node_id, "-p", project_id, "--run"],
                cwd=work_dir,
                expect_json=True,
                timeout_sec=per_chunk_timeout,
            )
            task_info = (run_res.get("data") or {}).get("taskInfo") or {}
            chunk_task_id = str(run_res.get("taskId") or task_info.get("taskId") or "")
            if chunk_task_id:
                task_ids.append(chunk_task_id)
            status_val = run_res.get("status")
            if status_val is None:
                status_val = task_info.get("status")
            if status_val == 3:
                raise RetryableTransportError(f"LibTV 第 {c_idx}/{len(chunks)} 批远端任务生成失败（status=3）")

            dl_dir = work_dir / f"dl_{chunk_node_id}"
            dl_dir.mkdir(parents=True, exist_ok=True)
            await run_libtv_cli(
                ["download", "-n", chunk_node_id, "-p", project_id, "-o", str(dl_dir)],
                cwd=work_dir,
                expect_json=False,
                timeout_sec=240.0,
            )
            chunk_videos = _extract_downloaded_videos(dl_dir)
            if not chunk_videos:
                raise RetryableTransportError(f"LibTV 第 {c_idx}/{len(chunks)} 批下载目录未找到视频文件")
            downloaded_videos.extend(chunk_videos)

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        for idx, src_video in enumerate(downloaded_videos, start=1):
            target_path = (
                dest_path
                if idx == 1
                else dest_path.with_name(f"{dest_path.stem}_{idx:02d}{dest_path.suffix}")
            )
            tmp_path = target_path.with_suffix(target_path.suffix + ".partial")
            shutil.copy2(src_video, tmp_path)
            os.replace(tmp_path, target_path)
            saved_paths.append(str(target_path))

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": saved_paths[0],
                "output_paths": saved_paths,
                "project_id": project_id,
                "node_id": node_ids[0],
                "node_ids": node_ids,
                "task_id": task_ids[0] if task_ids else "",
                "task_ids": task_ids,
                "model_id": model_id,
                "requested_count": requested_count,
                "generated_count": len(saved_paths),
                "chunks": chunks,
            },
            artifact_uri=saved_paths[0],
        )


def build_providers() -> list[BaseProvider]:
    return [LibTvCliProvider()]
