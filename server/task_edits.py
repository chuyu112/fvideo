"""Bind a local edit to one task, independent of the selected workbench batch."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import HTTPException

from kernel.models import RunStatus
from server.runway_tasks import RunwayTasks

_HISTORY_EDITS = "studio.history_edits"
_BUSY = {RunStatus.QUEUED.value, RunStatus.RUNNING.value, RunStatus.POLLING.value}


async def with_local_edits(store, record: dict) -> dict:
    """Keep imported archive rows immutable. A machine-local version follows its source."""
    state = record["state"]
    if not state.get("history_imported") or not any(j.get("output_path") for j in state.get("jobs", [])):
        return record
    versions = await store.get_fact(_HISTORY_EDITS, record["run_id"]) or {}
    jobs = []
    for job in state["jobs"]:
        saved = versions.get(job["id"])
        if saved and saved["source"] == job.get("output_path"):
            job = {**job, **saved["fields"]}
        jobs.append(job)
    return {**record, "state": {**state, "jobs": jobs}}


async def edit_record(store, runway: RunwayTasks, run_id: str) -> dict:
    if run_id.startswith("tvc_"):
        batch = runway.batch(run_id)
        record = dict(run_id=run_id, workflow="tvc", status=batch["run_status"], state=batch, budget={})
    else:
        record = await store.get_run(run_id)
        if not record:
            raise HTTPException(404, "找不到视频任务")
        record = await with_local_edits(store, record)
    if record["status"] in _BUSY:
        raise HTTPException(409, "任务正在运行，请在完成后剪辑")
    return record


def selected_job(record: dict, job_id: str, expected_path: str | None = None) -> dict[str, Any]:
    job = next((j for j in record["state"].get("jobs") or [] if str(j.get("id")) == job_id), None)
    if job is None:
        raise HTTPException(404, "未找到指定任务条目")
    if expected_path is not None and job.get("output_path") != expected_path:
        raise HTTPException(409, "任务的成片已更新，请重新打开剪辑窗口")
    return dict(job)


async def save_edit(store, runway: RunwayTasks, record: dict, job: dict) -> dict:
    """Merge only fields changed by the editor. Re-check after slow rendering."""
    run_id, job_id = record["run_id"], job["id"]
    previous = selected_job(record, job_id)
    changes = {key: val for key, val in job.items() if val != previous.get(key)}
    fresh = await edit_record(store, runway, run_id)
    current = selected_job(fresh, job_id, previous.get("output_path"))
    if any(current.get(k) != previous.get(k) for k in changes):
        raise HTTPException(409, "编辑期间任务已变化，请重新打开剪辑窗口")
    if record["workflow"] == "tvc":
        runway.save_edit(run_id, changes)
        return await edit_record(store, runway, run_id)
    state = fresh["state"]
    if state.get("history_imported"):
        versions = await store.get_fact(_HISTORY_EDITS, run_id) or {}
        old = versions.get(job_id, {})
        if not old or old["fields"].get("output_path", old["source"]) != current.get("output_path"):
            old = {"source": current["output_path"], "fields": {}}
        versions[job_id] = {"source": old["source"], "fields": {**old["fields"], **changes}}
        await store.put_fact(_HISTORY_EDITS, run_id, versions)
    else:
        state["jobs"] = [{**j, **changes} if j["id"] == job_id else j for j in state["jobs"]]
        if record["state"].get("libtv_project_id"):
            state["libtv_project_id"] = record["state"]["libtv_project_id"]
        await store.update_run(run_id, status=RunStatus(fresh["status"]), current_node=fresh.get("current_node"),
                               state=state, budget=fresh.get("budget"))
    return await edit_record(store, runway, run_id)


async def save_movie(store, runway: RunwayTasks, record: dict, job: dict, folder: Path) -> dict:
    """Publish a new local cut and point only this task at the validated file."""
    from transports.base import TransportError
    from transports.media_pool import MediaProcessPool
    from workflows.studio_subtitles import read_subtitle_sidecar

    source = Path(job["output_path"])
    original = Path(job["original_output_path"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"{original.stem[:48]}_成片_{stamp}_{uuid.uuid4().hex[:8]}.mp4"
    destination = folder / name
    created = []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder, prefix=".saving-") as work:
            video = Path(work) / name
            await asyncio.to_thread(shutil.copyfile, source, video)
            try:
                meta = await MediaProcessPool().probe(video)
            except (TransportError, ValueError) as exc:
                raise HTTPException(422, "无法读取视频，未保存成片") from exc
            if not meta["has_video"] or (meta["video_duration_sec"] or meta["duration_sec"]) <= 0:
                raise HTTPException(422, "视频没有有效画面，未保存成片")
            for lang in ("zh", "en"):
                key = f"subtitle_{lang}_path"
                captions = read_subtitle_sidecar(job, record["state"], lang)
                if captions:
                    sidecar = destination.with_name(f"{destination.stem}_{lang}.srt")
                    with sidecar.open("x", encoding="utf-8") as stream:
                        created.append(sidecar)
                        stream.write(captions)
                    job[key] = str(sidecar)
            # A same-directory link publishes a complete copy without replacing any earlier version.
            destination.hardlink_to(video)
            created.append(destination)
        job["output_path"] = job["saved_movie_path"] = str(destination)
        job["detail"] = "成片已保存"
        job["post_history"] = [*(job.get("post_history") or []), name][-10:]
        return await save_edit(store, runway, record, job)
    except (Exception, asyncio.CancelledError) as exc:
        for path in created:
            path.unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise HTTPException(500, f"保存成片失败，{exc.strerror}") from exc
        raise


_CAPTIONS = ("subtitle_zh_path", "subtitle_en_path", "subtitle_ass_path", "subtitle_timing_source")


def remember_captions(job: dict) -> None:
    if "original_caption_paths" not in job:
        job["original_caption_paths"] = {key: job.get(key) for key in _CAPTIONS}


def retime_captions(job: dict, state: dict, destination: str, spans: list) -> None:
    """Clip the existing sidecars on the same intervals as the picture, leaving originals intact."""
    from transports.media_pool import MediaProcessPool
    from workflows.studio_subtitles import read_subtitle_sidecar

    for lang in ("zh", "en"):
        field = f"subtitle_{lang}_path"
        raw = read_subtitle_sidecar(job, state, lang)
        job[field] = None
        if not raw:
            continue
        entries = []
        for start, stop, text in MediaProcessPool._read_srt_segments(raw):
            offset = 0.0
            visible = []
            for a, b in spans:
                if min(b, stop) - max(a, start) >= 0.001:
                    visible.append((offset + max(start, a) - a, offset + min(stop, b) - a))
                offset += b - a
            if visible:
                entries.append({"start_sec": visible[0][0], "end_sec": visible[-1][1], lang: text})
        if entries:
            out = Path(destination)
            sidecar = out.with_name(f"{out.stem}_{lang}.srt")
            sidecar.write_text(MediaProcessPool._render_srt_entries(entries, field=lang), encoding="utf-8")
            job[field] = str(sidecar)
    job["subtitle_ass_path"] = None
    if not job.get("subtitle_zh_path"):
        job["subtitle_timing_source"] = None
