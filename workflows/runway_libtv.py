"""One TVC per approved request, routed to the chosen Studio video provider."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import uuid
from pathlib import Path

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom import libtv_cli
from plugins.custom.libtv_cli import LIBTV_MODELS, mixed_video_prompt
from workflows import libtv_reference

_IMAGES = {".png", ".jpg", ".jpeg", ".webp"}


class PendingLibTV(RuntimeError):
    """The remote job may still be running. Only read the saved node."""


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _save(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _output(work_dir: Path, value: str, record: dict) -> Path:
    path = (work_dir / value).resolve()
    if path.parent != work_dir or path.suffix.lower() != ".mp4":
        raise RuntimeError("视频平台返回了无效的产物路径。")
    # The LibTV CLI keeps the original download. Restore a deleted copy only from
    # the exact completed node and only if the original digest still matches.
    if not path.exists() and record.get("output_sha256") and record.get("node_id"):
        source = work_dir / f"dl_{record['node_id']}"
        if source.resolve().parent == work_dir:
            for candidate in source.rglob("*"):
                if (candidate.is_file() and candidate.resolve().is_relative_to(work_dir)
                        and _sha256(candidate) == record["output_sha256"]):
                    tmp = path.with_suffix(".partial")
                    shutil.copyfile(candidate, tmp)
                    tmp.replace(path)
                    break
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError("未找到有效的视频产物，已阻止重复生成。请检查原任务下载结果。")
    if record.get("output_sha256") and _sha256(path) != record["output_sha256"]:
        raise RuntimeError("缓存视频已变化，请检查原任务下载结果。")
    return path


def _gray_selection(
    model: str, ratio: str, prompt: str, gray_video: dict | None,
) -> libtv_reference.LibTVReference | None:
    if gray_video is None:
        if model == "seedance_2_5_flash":
            raise ValueError("LibTV Seedance 2.5 Flash 缺少 2 秒灰卡，已停止提交。")
        if not re.search(r"(?<![A-Za-z0-9._])@图片1(?![0-9A-Za-z_])", prompt):
            raise ValueError("视频须以花花基准TVC @图片1 作为唯一人物参考。")
        mixed_video_prompt(prompt, ["face"], ["image"])  # reject stray tags before upload
        return None
    if model != "seedance_2_5_flash":
        raise ValueError("仅 LibTV Seedance 2.5 Flash 可绑定 TVC 灰片。")
    selection = libtv_reference.LibTVReference.model_validate(gray_video)
    orientation = "9:16" if ratio in {"9:16", "3:4"} else "16:9"
    if not 2 <= selection.duration < 2.1 or Path(selection.path) != libtv_reference.preset_path(orientation, 2):
        raise ValueError("请使用匹配画幅的内置 2 秒灰片。")
    if (prompt != libtv_reference.bind_reference(prompt, selected=True)
            or not re.search(r"(?<![A-Za-z0-9._])@1(?![0-9A-Za-z_])", prompt)
            or mixed_video_prompt(prompt, ["face", "gray"], ["image", "video"]).count("@2") != 1):
        raise ValueError("TVC 全能参考须绑定 @1 人物、@2 灰片，且只添加一次灰片说明。")
    return selection


async def recover_libtv(
    work: Path, prompt: str, cache_key: str, *, timeout: float = 7200, interval: float = 20,
) -> Path:
    """Observe one submitted node. This path can never upload, create or run a node."""
    work = work.resolve()
    record = work / "libtv.json"
    state = json.loads(record.read_text(encoding="utf-8"))
    inputs = state["inputs"]
    model = inputs["model_id"]
    project = state["project_id"]
    if (not project or LIBTV_MODELS[model]["provider"] != "libtv.cli"
            or inputs["cache_key"] != cache_key
            or inputs["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest()):
        raise RuntimeError("LibTV 任务与原提示词不匹配，已停止恢复。")
    if state["status"] == "completed":
        return await asyncio.to_thread(_output, work, state["output"], state)
    if state["status"] != "submitted":
        raise RuntimeError("没有已提交的 LibTV 节点。")
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:20]
    ckpt = work / f"ckpt_{fingerprint}_c1.json"
    node = state.get("node_id")
    task_id = state.get("task_id")
    if ckpt.is_file():
        info = json.loads(ckpt.read_text(encoding="utf-8"))
        if (info.get("project_id") != project or info.get("model_id") != model or info.get("submitted") is not True
                or info.get("job_id") != f"runway-{fingerprint}" or (node and info.get("node_id") != node)):
            raise RuntimeError("LibTV 检查点与原任务不符，已停止恢复。")
        node = info.get("node_id")
        task_id = task_id or info.get("task_id")
    if not node or node == "create" or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", node):
        raise RuntimeError("LibTV 任务结果未确认，缺少原节点，已阻止重复提交。")
    refs = [state["ref_node"]]
    if "gray_sha256" in inputs:
        refs.append(state["gray_node"])
    deadline = asyncio.get_running_loop().time() + timeout
    failed_reads = 0
    while True:
        try:
            result = await libtv_cli.run_libtv_cli(["node", node, "-p", project], cwd=work, timeout_sec=30)
            data = result["data"]
            task_info = data["taskInfo"]
            failed_reads = 0
        except (libtv_cli.RetryableTransportError, KeyError, TypeError, TimeoutError) as exc:
            failed_reads += 1
            if failed_reads >= 2:
                raise PendingLibTV("原节点查询连续失败，已保留任务，未重新提交。") from exc
        else:
            cloud_id = task_info.get("taskId")
            if task_id and cloud_id and str(cloud_id) != str(task_id):
                raise RuntimeError("LibTV 节点已被其他任务使用，已停止恢复。")
            task_id = task_id or cloud_id
            status = str(task_info.get("status"))
            if status in {"3", "4"} or (status == "6" and task_info.get("loading") is False):
                state.update(status="failed", node_id=node, task_id=task_id)
                _save(record, state)
                if status == "4":
                    raise RuntimeError("LibTV 原任务云端生成超时，未重新提交。")
                raise RuntimeError("LibTV 原任务生成失败，未重新提交。")
            libtv_cli.check_mixed_inputs(data.get("params") or {}, prompt, refs, inputs["ref_kinds"])
            progress = task_info.get("progressPercent")
            state.update(node_id=node, task_id=task_id)
            if isinstance(progress, (int, float)) and 0 <= progress <= 100:
                state["progress"] = int(progress)
            _save(record, state)
            if status == "2" and (data.get("url") or data.get("urls") or data.get("videoUrl")):
                break
        if asyncio.get_running_loop().time() >= deadline:
            raise PendingLibTV("LibTV 云端仍未返回成片，已保留原节点，未重新提交。")
        await asyncio.sleep(interval)
    try:
        videos = await libtv_cli._download_libtv_video_node(node, project, work)
    except (libtv_cli.RetryableTransportError, TimeoutError) as exc:
        raise PendingLibTV("云端成片已生成，等待恢复下载。") from exc
    target = work / "clip.mp4"
    tmp = target.with_suffix(".partial")
    await asyncio.to_thread(shutil.copyfile, videos[0], tmp)
    tmp.replace(target)
    digest = await asyncio.to_thread(_sha256, target)
    state.update(status="completed", progress=100, output=target.name, output_sha256=digest)
    _save(record, state)
    ckpt.unlink(missing_ok=True)
    return target


async def generate(
    executor: GuardedExecutor, *, model: str, prompt: str, reference: Path, work_dir: Path, cache_key: str,
    duration: int = 26, ratio: str = "9:16", resolution: str = "480p", gray_video: dict | None = None,
    enable_sound: bool = False,
) -> Path:
    """Submit one guarded request, or recover the exact job from its isolated directory."""
    spec = LIBTV_MODELS.get(model)
    if not spec or spec.get("provider") not in {"libtv.cli", "dreamina.video", "flova.cli"}:
        raise ValueError("请选择已接入的视频模型。")
    platform, provider = spec["platform_label"], spec["provider"]
    if type(enable_sound) is not bool:
        raise ValueError("请确认是否启用模型原生音频。")
    if enable_sound and not spec.get("supports_audio"):
        raise ValueError(f"{spec['name']} 不支持模型原生音频。")
    if type(duration) is not int or not spec["min_duration"] <= duration <= spec["max_duration"]:
        raise ValueError(f"{spec['name']} 时长须在 {spec['min_duration']}–{spec['max_duration']} 秒之间。")
    if ratio not in spec["ratios"]:
        raise ValueError(f"{spec['name']} 不支持所选画幅。")
    allowed = {res.lower(): res for res in spec["resolutions"]}
    if not isinstance(resolution, str) or resolution.lower() not in allowed:
        raise ValueError(f"{spec['name']} 不支持所选分辨率。")
    if not prompt.strip() or not cache_key:
        raise ValueError("请检查提示词和任务标识。")
    if len(prompt) > spec["prompt_limit"]:
        raise ValueError(f"视频提示词超过 {spec['name']} 字数限制。")
    gray = _gray_selection(model, ratio, prompt, gray_video)
    kinds = ["image", "video"] if gray else ["image"]
    reference = reference.resolve()
    if reference.suffix.lower() not in _IMAGES or not reference.is_file() or not reference.stat().st_size:
        raise ValueError("缺少有效的参考图。")

    work_dir = work_dir.resolve()
    work_dir.mkdir(exist_ok=True, parents=True)
    record = work_dir / f"{spec['platform']}.json"
    options = {
        "model_id": model, "duration": duration, "ratio": ratio, "resolution": allowed[resolution.lower()],
        "count": 1, "ref_kinds": kinds, "enable_sound": enable_sound, "enable_portrait_check": True,
    }
    signature = {
        "cache_key": cache_key, **options,
        "reference_sha256": await asyncio.to_thread(_sha256, reference),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    }
    if gray:
        signature["gray_sha256"] = gray.sha256
    fingerprint = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()[:20]
    job = f"runway-{fingerprint}"
    state = {}
    if record.exists():
        try:
            state = json.loads(record.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{platform} 任务记录损坏，已停止提交。") from exc
        if (not isinstance(state, dict) or not state.get("status") or state.get("inputs") != signature
                or not state.get("project_id") or not state.get("ref_node")
                or (gray and (not state.get("gray_node") or state["gray_node"] == state["ref_node"]))):
            raise RuntimeError(f"{platform} 任务记录与本次输入不符，已停止提交。")
        if state.get("status") == "completed":
            return await asyncio.to_thread(_output, work_dir, state.get("output") or "", state)

    refs = [{
        "slot": "identity", "label": "花花基准TVC", "kind": "image",
        "path": str(reference), "sha256": signature["reference_sha256"],
    }]
    if gray:
        pinned = await asyncio.to_thread(libtv_reference.locked_video, gray, work_dir, recover=bool(state))
        if pinned["duration"] != gray.duration or pinned["size"] != gray.size:
            raise ValueError("灰片与所选素材不一致，已停止提交。")
        refs.append({
            "slot": libtv_reference.SLOT, "label": "灰片参考视频", "kind": "video",
            "path": pinned["path"], "sha256": gray.sha256,
        })
    budget = {"limits": {"hero_video_shots": 1}}

    async def execute(action: str, payload: dict):
        upload = action == "upload_refs"
        request = CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE, run_id=job, node_name=f"runway.{action}",
            preferred_provider=provider, allow_fallback=False, idempotent=True,
            input_files=[item["path"] for item in refs],
            payload={"action": action, "work_dir": str(work_dir), **payload},
            cache_key_payload={"workflow": "runway", "action": action, "dir": str(work_dir), **signature},
            artifact_path_field=None if upload else "output_path",
            quota_bucket=None if upload else "hero_video_shots", timeout_sec=240 if upload else 3600,
        )
        return await executor.execute(request, budget_state=budget)

    if not state:
        try:
            uploaded = await execute("upload_refs", {"batch_name": f"花花八色秀-{fingerprint[:8]}", "refs": refs})
        except Exception as exc:
            raise RuntimeError(f"{platform} 参考素材上传失败，请检查 CLI 登录状态与网络。") from exc
        project = uploaded.data.get("project_id")
        nodes = uploaded.data.get("uploaded_refs") or {}
        hashes = uploaded.data.get("uploaded_ref_hashes") or {}
        keys = [nodes.get(item["slot"]) for item in refs]
        if (uploaded.status != "completed" or uploaded.provider != provider or not project
                or not all(keys) or len(set(keys)) != len(keys)):
            raise RuntimeError(f"{platform} 未确认参考素材绑定，已停止生成。")
        for item in refs:
            digest = hashes.get(item["slot"])
            if (digest or gray) and digest != item["sha256"]:
                raise RuntimeError(f"{platform} 参考素材校验失败，已停止生成。")
            if await asyncio.to_thread(_sha256, Path(item["path"])) != item["sha256"]:
                raise RuntimeError("参考素材在上传时发生变化，已停止生成。")
        state = {"inputs": signature, "project_id": project, "ref_node": keys[0], "status": "ready"}
        if gray:
            state["gray_node"] = keys[1]
        _save(record, state)

    payload = {
        **options, "project_id": state["project_id"],
        "ref_node_keys": [state["ref_node"], state["gray_node"]] if gray else [state["ref_node"]],
        "prompt": prompt, "job_id": job, "checkpoint_key": fingerprint,
        "node_name": f"TVC-{fingerprint[:12]}", "output_path": str(work_dir / "clip.mp4"),
    }
    uncertain = f"{platform} 任务结果未确认，已阻止重复提交。请核对原任务状态。"
    if state["status"] == "submitted":
        # Only the LibTV provider supports a read-only recovery by existing_node_id.
        if provider != "libtv.cli":
            raise RuntimeError(uncertain)
        return await recover_libtv(work_dir, prompt, cache_key)
    elif state["status"] == "failed":
        state.pop("node_id", None)
        state.pop("task_id", None)
        payload["node_name"] += f"-{uuid.uuid4().hex[:4]}"
    elif state["status"] != "ready":
        raise RuntimeError(uncertain)

    if provider == "dreamina.video":
        payload["submit_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{job}:{payload['node_name']}"))
    state.update(status="submitted", node_name=payload["node_name"])
    _save(record, state)
    try:
        result = await execute("video_generate", payload)
    except Exception as exc:
        # Only a confirmed terminal failure allows a later user-initiated retry.
        markers = ("（status=3）", "节点已停止", "生成失败：", "已停止生成", "云端生成超时，已停止等待",
                   "ended in terminal failure state")
        if any(marker in str(exc) for marker in markers):
            state.update(status="failed")
            _save(record, state)
            raise RuntimeError(f"{platform} 生成失败，请检查原任务与参考素材后重试。") from exc
        if provider == "libtv.cli" and (work_dir / f"ckpt_{fingerprint}_c1.json").is_file():
            raise PendingLibTV(uncertain) from exc
        raise RuntimeError(uncertain) from exc
    data = result.data
    if (result.provider != provider or data.get("project_id", state["project_id"]) != state["project_id"]
            or data.get("model_id", model) != model):
        raise RuntimeError(f"{platform} 返回的项目或模型与本次请求不符。")
    state.update(node_id=data.get("node_id"), task_id=data.get("task_id") or result.external_task_id
                 or data.get("stream_chat_id"))
    if result.status != "completed":
        if result.status == "failed":
            state.update(status="failed")
        _save(record, state)
        if provider == "libtv.cli" and state["status"] == "submitted" and state.get("node_id"):
            raise PendingLibTV(uncertain)
        raise RuntimeError(f"{platform} 生成失败，请检查原任务后重试。" if result.status == "failed" else uncertain)
    path = _output(work_dir, data.get("output_path") or result.artifact_uri or "", state)
    state.update(status="completed", output=path.name, output_sha256=await asyncio.to_thread(_sha256, path))
    _save(record, state)
    return path
