"""左侧只在导演台确认一项任务之后才被碰到。

查询、改设置、派单各走一次 HTTP。进度不写进对话。
已经有一批在跑时，新的一批排在后面，不并行开第二批。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from kernel.models import RunStatus
from workflows.shihuaji_assets import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    get_region_profile,
    normalize_skeleton_mode,
    normalize_wardrobe_mode,
)

ALLOWED_OVERRIDE_KEYS = {
    "llm_model",
    "reasoning_effort",
    "model_id",
    "ratio",
    "resolution",
    "duration",
    "min_duration",
    "auto_duration",
    "enable_sound",
    "template_id",
    "brand_brief",
    "concurrency",
    "enable_portrait_check",
    "normalize_loudness",
    "direct_load_taiwan_template",
    "sample_count",
    "skeleton_mode",
    "skeleton_start_index",
    "host_share_tenths",
}


def workspace_dir() -> Path:
    override = os.environ.get("FVIDEO_WORKSPACE", "").strip()
    path = Path(override) if override else Path(__file__).resolve().parent.parent / "workspace" / "fvideo_app"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(name: str) -> dict[str, Any]:
    path = workspace_dir() / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(name: str, payload: dict[str, Any]) -> None:
    path = workspace_dir() / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _choice_view(payload: dict[str, Any], *, empty_note: str) -> dict[str, Any]:
    model_id = str(payload.get("model_id") or "").strip()
    if not model_id:
        return {
            "model_id": None,
            "model_name": "未选择",
            "reasoning_effort": None,
            "provider_name": "",
            "note": empty_note,
        }
    return {
        "model_id": model_id,
        "model_name": str(payload.get("model_name") or model_id),
        "reasoning_effort": payload.get("reasoning_effort") or None,
        "provider_name": str(payload.get("provider_name") or ""),
        "badge": str(payload.get("badge") or ""),
        "note": "这是界面选择文件里的当前值，不是历史批次。",
    }


def query_workspace(
    topic: str,
    *,
    recent_jobs: list[dict[str, Any]] | None = None,
    queue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key = (topic or "").strip()
    if key == "copy_model":
        choice = _choice_view(
            read_json("copy_model_selection.json"),
            empty_note="左侧文案模型还没有写入选择文件。",
        )
        return {"topic": key, "copy": choice}
    if key == "director_model":
        choice = _choice_view(
            read_json("director_model_selection.json"),
            empty_note="右侧导演模型还没有写入选择文件。",
        )
        return {"topic": key, "director": choice}
    if key == "left_settings":
        return {
            "topic": key,
            "defaults": read_json("left_panel_defaults.json"),
            "copy": _choice_view(
                read_json("copy_model_selection.json"),
                empty_note="左侧文案模型还没有写入选择文件。",
            ),
        }
    if key == "recent_jobs":
        return {
            "topic": key,
            "note": "下面是最近批次。当时用过的模型不是现在的文案模型，也不是导演台模型。",
            "jobs": list(recent_jobs or []),
        }
    if key == "queue":
        return {"topic": key, **(queue or {"busy": False, "run_id": None})}
    raise ValueError("未知的查询主题")


def apply_settings(body: dict[str, Any]) -> dict[str, Any]:
    target = str(body.get("target") or "").strip()
    fields = body.get("fields") if isinstance(body.get("fields"), dict) else {}
    model_id = str(body.get("model_id") or "").strip()
    effort = body.get("reasoning_effort")
    effort_text = str(effort).strip() if effort is not None else ""
    changed: dict[str, Any] = {}

    if target == "copy":
        current = read_json("copy_model_selection.json")
        if model_id:
            current["model_id"] = model_id
            changed["model_id"] = model_id
        if effort_text:
            current["reasoning_effort"] = effort_text
            changed["reasoning_effort"] = effort_text
        for key, value in fields.items():
            current[key] = value
            changed[key] = value
        current["panel"] = "left"
        current["role"] = "copy_storyboard"
        write_json("copy_model_selection.json", current)
        return {
            "ok": True,
            "target": "copy",
            "changed": changed,
            "model_id": current.get("model_id"),
            "reasoning_effort": current.get("reasoning_effort"),
            "patch": {"target": "copy", **changed},
            "report": "已修改左侧文案模型设置。",
        }
    if target == "director":
        current = read_json("director_model_selection.json")
        if model_id:
            current["model_id"] = model_id
            changed["model_id"] = model_id
        if effort_text:
            current["reasoning_effort"] = effort_text
            changed["reasoning_effort"] = effort_text
        current["panel"] = "right"
        current["role"] = "director"
        write_json("director_model_selection.json", current)
        return {
            "ok": True,
            "target": "director",
            "changed": changed,
            "model_id": current.get("model_id"),
            "reasoning_effort": current.get("reasoning_effort"),
            "patch": {"target": "director", **changed},
            "report": "已修改右侧导演模型设置。",
        }
    if target == "left":
        current = read_json("left_panel_defaults.json")
        for key, value in fields.items():
            if key not in ALLOWED_OVERRIDE_KEYS and key not in {"regions", "wardrobe_mode", "variants_per_region"}:
                continue
            current[key] = value
            changed[key] = value
        write_json("left_panel_defaults.json", current)
        return {
            "ok": True,
            "target": "left",
            "changed": changed,
            "patch": {"target": "left", "fields": changed},
            "report": "已修改左侧工作台设置。",
        }
    raise ValueError("target 只能是 copy、director 或 left")


def merge_dispatch(
    explicit: dict[str, Any],
    defaults: dict[str, Any] | None = None,
    copy_choice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """只覆盖用户明确说了的字段，其余留下左侧快照。"""
    base = dict(defaults or {})
    market = str(explicit.get("market") or "").strip()
    if not market:
        raise ValueError("派单缺少市场")
    try:
        count = int(explicit["count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("派单缺少条数") from exc
    if count < 1 or count > 20:
        raise ValueError("条数需要在 1 到 20 之间")

    profile = get_region_profile(market)
    merged = dict(base)
    merged["regions"] = [profile.name]
    merged["variants_per_region"] = count
    if explicit.get("wardrobe"):
        merged["wardrobe_mode"] = normalize_wardrobe_mode(str(explicit["wardrobe"]))
    else:
        merged["wardrobe_mode"] = normalize_wardrobe_mode(str(base.get("wardrobe_mode") or ""))
    if "plan_only" in explicit and explicit.get("plan_only") is not None:
        merged["plan_only"] = bool(explicit["plan_only"])
    else:
        merged["plan_only"] = False

    overrides = explicit.get("overrides") if isinstance(explicit.get("overrides"), dict) else {}
    for key, value in overrides.items():
        if key in ALLOWED_OVERRIDE_KEYS and key != "sample_count":
            merged[key] = value
    if explicit.get("skeleton_mode"):
        merged["skeleton_mode"] = normalize_skeleton_mode(explicit["skeleton_mode"])
    elif "skeleton_mode" in merged:
        merged["skeleton_mode"] = normalize_skeleton_mode(merged["skeleton_mode"])
    if "sample_count" in overrides:
        merged["count"] = int(overrides["sample_count"])
    else:
        merged["count"] = int(base.get("count") or 1)

    if not str(merged.get("llm_model") or "").strip():
        merged["llm_model"] = str((copy_choice or {}).get("model_id") or DEFAULT_LLM_MODEL)
    if not str(merged.get("reasoning_effort") or "").strip():
        merged["reasoning_effort"] = str((copy_choice or {}).get("reasoning_effort") or DEFAULT_REASONING_EFFORT)

    filled = sorted(
        key
        for key in (
            "ratio",
            "resolution",
            "duration",
            "model_id",
            "llm_model",
            "reasoning_effort",
            "enable_sound",
            "references",
            "count",
        )
        if key not in overrides and (key in base or key in {"llm_model", "reasoning_effort", "count"})
    )
    return {
        "request": merged,
        "applied": {
            "market": market,
            "region": profile.name,
            "count": count,
            **({"wardrobe": merged["wardrobe_mode"]} if explicit.get("wardrobe") else {}),
            **({"skeleton_mode": merged["skeleton_mode"]} if "skeleton_mode" in merged else {}),
            "plan_only": merged["plan_only"],
        },
        "filled_from_defaults": filled,
    }


_ACTIVE = (RunStatus.QUEUED.value, RunStatus.RUNNING.value, RunStatus.POLLING.value)


async def director_side_busy(rt: Any) -> str | None:
    """已经在跑或即将开跑的左侧批次。排队中的导演台任务不算。"""
    for status in _ACTIVE:
        for rec in await rt.store.list_runs(status=status, limit=40):
            if rec.get("workflow") != "shihuaji":
                continue
            full = await rt.store.get_run(rec["run_id"])
            if not full:
                continue
            if (full.get("state") or {}).get("director_hold"):
                continue
            return str(full["run_id"])
    return None


async def release_director_queue(rt: Any) -> dict[str, Any] | None:
    """左侧空闲时，放行最早一条排队的导演台批次。不会并行开第二批。"""
    if await director_side_busy(rt):
        return None
    held: list[dict[str, Any]] = []
    for rec in await rt.store.list_runs(status=RunStatus.QUEUED.value, limit=40):
        if rec.get("workflow") != "shihuaji":
            continue
        full = await rt.store.get_run(rec["run_id"])
        if full and (full.get("state") or {}).get("director_hold"):
            held.append(full)
    if not held:
        return None
    held.sort(key=lambda item: str((item.get("state") or {}).get("created_at") or ""))
    nxt = held[0]
    state = dict(nxt.get("state") or {})
    state["director_hold"] = False
    state["batch_status"] = "running"
    await rt.store.update_run(
        nxt["run_id"],
        status=RunStatus.QUEUED,
        current_node=nxt.get("current_node"),
        state=state,
        budget=nxt.get("budget"),
    )
    rt.scheduler.submit_background(nxt["run_id"])
    return {"ok": True, "run_id": nxt["run_id"]}
