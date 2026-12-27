"""Resolve shared references for a fresh, unpaid local copy of one Studio job."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from plugins.custom.libtv_cli import DEFAULT_VIDEO_MODEL_ID, LIBTV_MODELS, normalize_ratio, normalize_resolution
from workflows import libtv_reference
from workflows.pronunciation import saved_mode
from workflows.shihuaji import replay_signature
from workflows.wardrobe_quality import allowed_protagonist, load_ratings

_SLOTS = {
    "protagonist": ("主人公花花", "protagonist.png"),
    "storefront": ("门头", "storefront.png"),
    "lobby": ("展厅", "lobby.png"),
    "reference_audio": ("参考音频", "reference_audio.mp3"),
}


def _resolve(root: Path, spec: dict | None, *, audio: bool = False) -> Path | None:
    if not spec or not isinstance(spec, dict):
        return None
    rel = Path(str(spec.get("file") or ""))
    if rel.is_absolute() or ".." in rel.parts or not (
        rel.parts[:1] == ("assets_library",) or
        rel.parts[:3] == ("archive", "fvideo_history", "materials")
    ):
        return None
    if rel.suffix.lower() not in ({".mp3", ".wav", ".m4a"} if audio else {".jpg", ".jpeg", ".png", ".webp"}):
        return None
    candidate = root / rel
    try:
        if candidate.resolve(strict=True) != candidate or not candidate.is_file():
            return None
        if not 0 < candidate.stat().st_size < 100_000_000:
            return None
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != spec.get("sha256"):
            return None
        return candidate
    except (OSError, ValueError, RuntimeError):
        return None


def _source(root: Path, run_id: str, job_id: str) -> dict:
    manifest = root / "archive/fvideo_history/studio_assets.jsonl"
    if manifest.is_file() and manifest.resolve() == manifest:
        with manifest.open(encoding="utf-8") as handle:
            for line in handle:
                entry = json.loads(line)
                if entry["run_id"] == run_id and entry["job_id"] == job_id:
                    return entry
    return {}


def local_copy(root: Path, source_run: str, state: dict, original: dict, new_id: str) -> tuple[dict, list[str]]:
    """Build from an allowlist. Never inherit a cloud node, checkpoint, local output, price or queue."""
    root = root.resolve()
    links = _source(root, source_run, original["id"])
    model = state.get("model_id") or DEFAULT_VIDEO_MODEL_ID
    if model not in LIBTV_MODELS:
        raise ValueError("原任务的模型目前不可用，请在制作台选择可用模型后新建任务")
    spec = LIBTV_MODELS[model]
    warnings = []
    region = original["region"]
    duration = int(original.get("duration") or state.get("duration") or 25)
    seconds = max(spec["min_duration"], min(duration, spec["max_duration"]))
    if seconds != duration:
        warnings.append(f"当前模型时长范围已变，已调整至 {seconds} 秒，请核对分镜")
    ratio = normalize_ratio(model, state.get("ratio") or "9:16")
    resolution = normalize_resolution(model, state.get("resolution") or spec["default_resolution"])
    if ratio != state.get("ratio", ratio) or resolution.lower() != str(state.get("resolution", resolution)).lower():
        warnings.append(f"当前模型支持的画幅或分辨率已变，已调整为 {ratio}、{resolution}")
    job = {k: original[k] for k in (
        "title", "hook", "copywriting", "english_copywriting", "social_copy", "video_prompt", "adk_stage",
        "skeleton_id", "skeleton_name", "skeleton_family", "skeleton_short_tag", "skeleton_snapshot", "local_context",
        "topic_plan", "topic_summary",
        "template_id", "role_mode", "opening_shot_id", "opening_shot_name", "is_three_ref", "opening_shot",
        "guest_copy", "pivot_line", "spokesperson_copy", "cta_keyword", "focus_category", "showroom_beat",
    ) if k in original}
    prompt = libtv_reference.clean_prompt(str(job.get("video_prompt") or ""))
    if not prompt.strip() or not str(job.get("copywriting") or "").strip():
        raise ValueError("这条历史记录没有完整的文案和分镜")
    job.update(
        id=new_id, index=1, variant=1, region=region, duration=seconds,
        status="planned", cached=False, progress=0, detail="已从历史复制，待确认报价后生成",
        video_prompt=prompt, pronunciation_mode=saved_mode(original, state),
        output_path=None, output_paths=[], error=None,
    )
    locked = []
    ratings = load_ratings()
    for slot, (label, default) in _SLOTS.items():
        entry = (links.get("references") or {}).get(slot)
        audio = slot == "reference_audio"
        path = _resolve(root, entry, audio=audio)
        if path is None:
            path = root / "assets_library/refs" / default
            if not path.is_file() or path.resolve() != path:
                if slot == "storefront" and job.get("is_three_ref"):
                    continue
                raise ValueError(f"缺少{label}参考文件，请先同步素材")
            warnings.append(f"{label}使用本机默认素材")
        elif entry.get("changed"):
            warnings.append(f"{label}已更新，请核对")
        locked.append(dict(slot=slot, label=label, kind="audio" if audio else "image",
                           path=str(path), original_path=str(path)))
    outfit = _resolve(root, links.get("outfit"))
    if outfit and allowed_protagonist(str(outfit), ratings):
        job.update(
            outfit_path=str(outfit), outfit_id=original.get("outfit_id"), outfit_name=original.get("outfit_name"),
        )
    elif links.get("expected_outfit") or original.get("outfit_id"):
        warnings.append("原穿搭不可用，请重新选择穿搭")
    products = []
    for entry in links.get("showcase_refs") or []:
        product = _resolve(root, entry)
        if product and not entry.get("changed"):
            products.append(dict(
                id=entry.get("id"), title=entry.get("title"), path=str(product), sha256=entry["sha256"],
            ))
    if len(products) != links.get("expected_showcase", len(products)):
        raise ValueError("原任务的货品图不齐或校验未通过，请先同步货品素材，避免引用错位")
    job["showcase_refs"] = products
    draft: dict[str, Any] = {
        "pronunciation_mode": job["pronunciation_mode"],
        "batch_name": "历史重做 · " + str(job["title"] or region)[:65],
        "recreated_from": {"run_id": source_run, "job_id": original["id"]},
        "task_index": 1, "task_variant": 1, "batch_status": "planned", "plan_only": True,
        "model_id": model, "video_provider": spec.get("provider") or "libtv.cli",
        "ratio": ratio, "resolution": resolution, "duration": seconds, "regions": [region],
        "count": max(1, min(int(state.get("count") or 1), 20)), "concurrency": 1,
        "enable_sound": state.get("enable_sound", True), "enable_portrait_check": True,
        "normalize_loudness": state.get("normalize_loudness", False), "auto_duration": False,
        "references": {entry["slot"]: entry["path"] for entry in locked}, "locked_refs": locked, "jobs": [job],
    }
    for k in ("llm_model", "reasoning_effort", "llm_display", "brand_brief", "two_stage_copy", "host_share_tenths"):
        if k in state:
            draft[k] = state[k]
    if job.get("skeleton_id") == "FREE" or (state.get("free_copy") and not job.get("skeleton_id")):
        place = (job.get("local_context") or {}).get("place") or state.get("free_copy_place") or ""
        draft.update(free_copy=True, free_copy_place=place, auto_duration=True)
    if duration == seconds:
        draft["recreated_from"]["script_sha256"] = replay_signature(job)
        notice = "沿用历史原稿，可能包含旧版站位、短开头或门头画面。修改稿件后将按当前规则检查。"
        job["quality_notes"] = notice
        warnings.append(notice)
    return draft, warnings
