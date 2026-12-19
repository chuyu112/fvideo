"""FastAPI endpoints for the FVideo local partial color-fix tool (局部改色)."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from scripts.video_color_fix import (
    JADE_COLOR_PRESETS,
    PRESET_BY_ID,
    ColorFixSegment,
    encode_rgb_to_png_bytes,
    extract_frame_rgb,
    preview_single_frame,
    probe_video_info,
    render_video_color_fix,
)
from server.task_edits import edit_record, remember_captions, save_edit, selected_job


class ColorFixProbeReq(BaseModel):
    video_path: str
    time_sec: float | None = None


class ColorFixFrameReq(BaseModel):
    video_path: str
    time_sec: float = 0.0


class ColorFixSegmentPayload(BaseModel):
    start_sec: float = 0.0
    end_sec: float = 0.0
    sample_time_sec: float = 0.0
    sample_points: list[list[float]] = Field(default_factory=list)
    roi: list[float] | None = None
    target_preset: str = "lavender_classic"
    target_hex: str | None = None
    tolerance: float = 1.0
    saturation: float = 1.0
    lightness_shift: float = 0.0
    protect_skin: bool = True
    protect_highlights: bool = True
    compensate_dissolve: bool = True


class ColorFixPreviewReq(BaseModel):
    video_path: str
    time_sec: float = 0.0
    segment: ColorFixSegmentPayload


class ColorFixRenderReq(BaseModel):
    video_path: str
    segments: list[ColorFixSegmentPayload] = Field(default_factory=list)
    run_id: str | None = None
    job_id: str | None = None
    expected_output_path: str | None = None
    apply_to_task: bool = False


def register_color_fix_routes(
    router: APIRouter,
    *,
    project_root: Callable[[], Path],
    outputs_dir: Callable[[], Path],
    runtime_getter: Callable[[Request], Any],
    runway: Any,
    format_batch: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    def _history_path() -> Path:
        return project_root() / "workspace" / "fvideo_app" / "color_fix" / "history.json"

    def _load_history() -> list[dict[str, Any]]:
        hp = _history_path()
        if not hp.is_file():
            return []
        try:
            raw = json.loads(hp.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict) and Path(str(item.get("output_video") or "")).is_file()]
        except Exception:
            pass
        return []

    def _save_history(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        hp = _history_path()
        hp.parent.mkdir(parents=True, exist_ok=True)
        trimmed = items[:60]
        hp.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
        return trimmed

    @router.get("/color-fix/bootstrap")
    async def studio_color_fix_bootstrap() -> dict[str, Any]:
        return {
            "ok": True,
            "presets": JADE_COLOR_PRESETS,
            "history": _load_history(),
        }

    @router.delete("/color-fix/history/{entry_id}")
    async def studio_color_fix_delete_history(entry_id: str) -> dict[str, Any]:
        items = [x for x in _load_history() if str(x.get("id") or "") != entry_id]
        return {"ok": True, "history": _save_history(items)}

    @router.post("/color-fix/probe")
    async def studio_color_fix_probe(req: ColorFixProbeReq) -> dict[str, Any]:
        src = Path(req.video_path.strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail=f"找不到视频文件：{src}")
        try:
            meta = await asyncio.to_thread(probe_video_info, src)
            t = float(req.time_sec) if req.time_sec is not None else min(1.0, meta["duration"] * 0.5)
            t = max(0.0, min(t, max(0.0, meta["duration"] - 0.02)))
            rgb = await asyncio.to_thread(extract_frame_rgb, src, t, meta["width"], meta["height"])
            png_b64 = base64.b64encode(await asyncio.to_thread(encode_rgb_to_png_bytes, rgb)).decode("ascii")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"解析视频失败：{exc}") from exc
        return {
            "ok": True,
            **meta,
            "time_sec": round(t, 4),
            "frame_png_b64": png_b64,
        }

    @router.post("/color-fix/frame")
    async def studio_color_fix_frame(req: ColorFixFrameReq) -> dict[str, Any]:
        src = Path(req.video_path.strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail=f"找不到视频文件：{src}")
        try:
            meta = await asyncio.to_thread(probe_video_info, src)
            t = max(0.0, min(float(req.time_sec), max(0.0, meta["duration"] - 0.02)))
            rgb = await asyncio.to_thread(extract_frame_rgb, src, t, meta["width"], meta["height"])
            png_b64 = base64.b64encode(await asyncio.to_thread(encode_rgb_to_png_bytes, rgb)).decode("ascii")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"提取帧失败：{exc}") from exc
        return {
            "ok": True,
            "width": meta["width"],
            "height": meta["height"],
            "time_sec": round(t, 4),
            "frame_png_b64": png_b64,
        }

    @router.post("/color-fix/preview")
    async def studio_color_fix_preview(req: ColorFixPreviewReq) -> dict[str, Any]:
        src = Path(req.video_path.strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail=f"找不到视频文件：{src}")
        seg = ColorFixSegment.from_dict(req.segment.model_dump())
        try:
            return await asyncio.to_thread(preview_single_frame, src, float(req.time_sec), seg)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"预览生成失败：{exc}") from exc

    @router.post("/color-fix/render")
    async def studio_color_fix_render(req: ColorFixRenderReq, request: Request) -> dict[str, Any]:
        src = Path(req.video_path.strip())
        if not src.is_file():
            raise HTTPException(status_code=400, detail=f"找不到视频文件：{src}")
        segments = [ColorFixSegment.from_dict(s.model_dump()) for s in req.segments if s.sample_points]
        if not segments:
            raise HTTPException(status_code=400, detail="请至少在画面上点击标注 1 个需要改色的位置")

        t0 = time.perf_counter()
        stamp = datetime.now().strftime("%H%M%S") + "_" + uuid.uuid4().hex[:6]
        base_stem = re.sub(r"_colorfix_\d{6}_[0-9a-f]{6}$", "", src.stem)

        # If applying directly to a task, place output alongside studio outputs; otherwise under color_fix/
        if req.apply_to_task and req.run_id and req.job_id:
            out_dir = src.parent if src.parent.is_dir() else outputs_dir()
        else:
            out_dir = project_root() / "workspace" / "fvideo_app" / "color_fix" / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"{base_stem}_colorfix_{stamp}.mp4"

        try:
            report = await asyncio.to_thread(render_video_color_fix, src, dst, segments)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"视频改色渲染失败：{exc}") from exc

        elapsed_sec = round(time.perf_counter() - t0, 2)
        first_seg = segments[0]
        preset_label = (
            (PRESET_BY_ID.get(first_seg.target_preset) or {}).get("name")
            if first_seg.target_preset != "custom"
            else (first_seg.target_hex or "自定义颜色")
        )
        entry_id = f"cf_{uuid.uuid4().hex[:10]}"
        history_item = {
            "id": entry_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source_video": str(src),
            "output_video": str(dst),
            "duration_sec": report["duration"],
            "modified_frames": report["modified_frames"],
            "segment_count": len(segments),
            "target_label": preset_label or first_seg.target_preset,
            "elapsed_sec": elapsed_sec,
        }
        history = _save_history([history_item, *_load_history()])

        batch_out: dict[str, Any] | None = None
        job_out: dict[str, Any] | None = None
        if req.apply_to_task and req.run_id and req.job_id:
            rt = runtime_getter(request)
            rec = await edit_record(rt.store, runway, req.run_id)
            job = selected_job(rec, req.job_id, req.expected_output_path)
            if not job.get("original_output_path"):
                job["original_output_path"] = str(job.get("output_path") or src)
            remember_captions(job)
            job["output_path"] = str(dst)
            job["detail"] = f"已局部改色（{preset_label} · {report['modified_frames']} 帧）"
            post_history = list(job.get("post_history") or [])
            post_history.append(f"局部改色:{preset_label}")
            job["post_history"] = post_history[-10:]
            saved = await save_edit(rt.store, runway, rec, job)
            batch_out = saved["state"] if saved["workflow"] == "tvc" else format_batch(saved)
            job_out = job

        return {
            **report,
            "elapsed_sec": elapsed_sec,
            "target_label": preset_label,
            "history_entry": history_item,
            "history": history,
            "batch": batch_out,
            "job": job_out,
        }
