"""Bind a local edit to one task, independent of the selected workbench batch."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import stat
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any

from fastapi import HTTPException

from kernel.models import RunStatus
from server.runway_tasks import RunwayTasks
from workflows.delivery_names import companion_path, delivery_base, version_stem
from workflows.social_post import write_post

_HISTORY_EDITS = "studio.history_edits"
_BUSY = {RunStatus.QUEUED.value, RunStatus.RUNNING.value, RunStatus.POLLING.value}


async def with_local_edits(store, record: dict, *, versions: dict | None = None) -> dict:
    """Keep imported archive rows immutable. A machine-local version follows its source."""
    state = record["state"]
    if not state.get("history_imported") or not any(j.get("output_path") for j in state.get("jobs", [])):
        return record
    if versions is None:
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


async def save_edit(
    store, runway: RunwayTasks, record: dict, job: dict, *, before_commit: Callable[[], None] | None = None,
) -> dict:
    """Merge only fields changed by the editor. Re-check after slow rendering."""
    run_id, job_id = record["run_id"], job["id"]
    previous = selected_job(record, job_id)
    changes = {key: val for key, val in job.items() if val != previous.get(key)}
    checked = set(changes) | {"output_path"}
    if changes.get("output_path") and job.get("editroom_output_path") == changes["output_path"]:
        # A reviewer may have started or finished while the old video was rendering.
        # That report belongs to the old output regardless of its current status.
        changes["video_review"] = None
        checked.discard("video_review")
        # A new caption track added while the export was running is also a conflict,
        # even if the editor intended to keep this field empty.
        checked.update((*_CAPTIONS, "draft_subtitles", "subtitle_tracks", "saved_movie_path",
                        "editroom_project_path", "editroom_output_path"))

    def validate(fresh: dict) -> None:
        current = selected_job(fresh, job_id)
        if any(current.get(k) != previous.get(k) for k in checked):
            raise HTTPException(409, "编辑期间任务已变化，请重新打开剪辑窗口")

    if record["workflow"] == "tvc":
        validate(await edit_record(store, runway, run_id))
        runway.save_edit(run_id, changes)
        # TVC publishes its JSON synchronously. A later read may fail independently.
        if before_commit is not None:
            before_commit()
        return await edit_record(store, runway, run_id)

    archived = bool(record["state"].get("history_imported"))
    async with store.edit_run_state(
        run_id, fact_namespace=_HISTORY_EDITS if archived else None, before_commit=before_commit,
    ) as (fresh, versions):
        if fresh is None:
            raise HTTPException(404, "找不到视频任务")
        state = fresh["state"]
        if (fresh["workflow"] != record["workflow"] or fresh["status"] in _BUSY
                or bool(state.get("history_imported")) != archived):
            raise HTTPException(409, "编辑期间任务已变化，请重新打开剪辑窗口")
        if archived:
            validate(await with_local_edits(store, fresh, versions=versions))
            source = selected_job(fresh, job_id)["output_path"]
            old = versions.get(job_id, {})
            fields = old["fields"] if old and old.get("source") == source else {}
            versions[job_id] = {"source": source, "fields": {**fields, **changes}}
            return await with_local_edits(store, fresh, versions=versions)

        validate(fresh)
        state["jobs"] = [{**j, **changes} if j["id"] == job_id else j for j in state["jobs"]]
        # The subtitle-removal provider may have returned a replacement project.
        # Never reapply an older batch's ID over a concurrent batch update.
        if record["state"].get("libtv_project_id") and record.get("updated_at") == fresh["updated_at"]:
            state["libtv_project_id"] = record["state"]["libtv_project_id"]
        return fresh


def _validate_editroom_project(path: str, root: Path) -> None:
    project = Path(path)
    folder = project.parent
    try:
        if (project.is_absolute() and project.suffix.lower() == ".room"
                and re.fullmatch("[0-9a-fA-F]{64}", folder.name)
                and not root.is_symlink() and not folder.is_symlink() and not project.is_symlink()
                and folder.parent.resolve(strict=True) == root.resolve(strict=True)
                and project.is_file() and project.stat().st_size > 0):
            return
    except (OSError, ValueError, RuntimeError):
        pass
    raise HTTPException(400, "找不到本机 Editroom 工程，请重新打开工程")


def _export_revision(path: Path) -> tuple[int, ...]:
    try:
        info = path.lstat()
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "无法读取 Editroom 导出文件") from exc
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise HTTPException(400, "请选取已导出完成的视频文件，不支持链接或空文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


async def _copy_editroom_export(source: Path, target: Path) -> float:
    """Read only a finished local movie. A front-loaded MOV index alone does not imply a complete file."""
    from transports.base import TransportError
    from transports.media_pool import MediaProcessPool, resolve_media_binary

    if not source.is_absolute() or source.suffix.lower() not in {".mp4", ".mov", ".m4v"}:
        raise HTTPException(400, "请选择本地 MP4、MOV 或 M4V 视频")
    revision = _export_revision(source)

    def copy() -> None:
        # Do not follow a link substituted between lstat and open.
        with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != revision[:2]:
                raise HTTPException(409, "导出文件已变化，请重新选择")
            with target.open("xb") as out:
                shutil.copyfileobj(stream, out, length=1024 * 1024)

    await asyncio.to_thread(copy)
    try:
        # Restrict the demuxer and protocols before probing any user-selected file.
        code, output, errors = await MediaProcessPool()._run_cmd([
            resolve_media_binary("ffprobe"), "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
            "-select_streams", "V:0", "-count_packets", "-show_entries",
            "stream=width,height,duration,nb_frames,nb_read_packets:format=duration", "-of", "json", str(target),
        ])
        if code or errors.strip():
            raise ValueError("Incomplete or invalid movie")
        meta = json.loads(output)
        stream = meta["streams"][0]
        seconds = float(stream.get("duration") or meta["format"]["duration"])
        packets = int(stream["nb_read_packets"])
        if (not math.isfinite(seconds) or seconds <= 0 or min(stream["width"], stream["height"], packets) <= 0
                or packets < int(stream.get("nb_frames", 0))):
            raise ValueError("Invalid video stream")
    except (TransportError, ValueError, IndexError, KeyError, TypeError) as exc:
        raise HTTPException(422, "Editroom 导出视频不完整或没有有效画面，未更新任务") from exc
    if _export_revision(source) != revision or target.stat().st_size != revision[2]:
        raise HTTPException(409, "视频仍在写入，请等 Editroom 导出完成后再试")
    return seconds


def _project_snapshot(path: str, expected: str | None) -> tuple[bytes, tuple[int, ...]]:
    """Read exactly one revision. Never derive subtitles from a later autosave."""
    file = Path(path)
    revision = _export_revision(file)
    if revision[2] > 32 * 1024 * 1024:
        raise HTTPException(400, "工程文件超过 32 MB，请使用独立导出")
    with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != revision[:2]:
            raise HTTPException(409, "工程正在更新，请重新保存成片")
        data = stream.read(revision[2] + 1)
    if (len(data) != revision[2] or _export_revision(file) != revision
            or (expected is not None and hashlib.sha256(data).hexdigest() != expected)):
        raise HTTPException(409, "工程已发生变化，请重新保存成片")
    try:
        doc = json.loads(data)
        if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("project"), dict):
            raise ValueError("unsupported project")
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "无法读取 Editroom 工程，任务未修改") from exc
    return data, revision


def _bind_editroom_project(path: str, run: str, job: str) -> None:
    """Match the Studio's immutable marker. Older local CLI rooms bind on first return."""
    marker = Path(path + ".fvideo-owner")
    key = hashlib.sha256((run + "\x00" + job).encode()).hexdigest().encode("ascii")
    try:
        with marker.open("xb") as dest:
            dest.write(key)
    except FileExistsError:
        pass
    try:
        with os.fdopen(os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(65) == key:
                return
    except OSError:
        pass
    raise HTTPException(409, "剪辑工程不属于当前任务，请从对应任务重新打开")


def _editroom_captions(data: bytes, duration: float) -> dict[str, str]:
    """Read the two named text tracks only. Headlines and hidden layers are not captions."""
    from transports.media_pool import MediaProcessPool

    languages = {"字幕": "zh", "中文字幕": "zh", "英文字幕": "en"}
    entries = {"zh": [], "en": []}
    try:
        document = json.loads(data)
        project = document["project"]
        tracks = {t["id"]: languages[t["name"]] for t in project.get("videoTracks", [])
                  if not t.get("hidden") and t.get("name") in languages}
        for clip in project.get("clips", []):
            lang = tracks.get(clip.get("trackID"))
            if not lang or clip.get("kind") != "text":
                continue
            start, length = float(clip["start"]), float(clip["duration"])
            if not math.isfinite(start) or not math.isfinite(length) or length <= 0:
                continue
            end = min(duration, start + length)
            if end - max(start, 0) >= 0.001:
                entries[lang].append({"start_sec": max(0, start), "end_sec": end, lang: clip["text"]["string"]})
        return {
            lang: MediaProcessPool._render_srt_entries(sorted(cues, key=lambda cue: cue["start_sec"]), field=lang)
            for lang, cues in entries.items() if cues
        }
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError):
        # Older or unrelated project formats must never cause reuse of the original cues.
        return {}


_SUBTITLE_MODES = {
    "无字幕": set(), "中文字幕": {"zh"}, "英文字幕": {"en"}, "中英字幕": {"zh", "en"},
}


def burned_mode(job: dict) -> str:
    mode = job.get("burned_subtitle_mode") or ("中文字幕" if job.get("subtitle_ass_path") else "无字幕")
    return mode if mode in _SUBTITLE_MODES else "导入版"


def with_rendered_tracks(base: str, languages) -> str:
    visible = _SUBTITLE_MODES.get(base, set()) | set(languages)
    if not visible:
        return base
    return next((name for name, tracks in _SUBTITLE_MODES.items() if visible == tracks), "导入版")


async def save_movie(
    store, runway: RunwayTasks, record: dict, job: dict, folder: Path, *,
    editroom_export: Path | None = None, editroom_project: str | None = None, save_final: bool = True,
    editroom_sha256: str | None = None,
) -> dict:
    """Publish a new local cut and point only this task at the validated file."""
    from transports.base import TransportError
    from transports.media_pool import MediaProcessPool
    from workflows.studio_subtitles import read_subtitle_sidecar

    previous = selected_job(record, job["id"])
    source = editroom_export or Path(job["output_path"])
    snapshot = None
    if editroom_export is not None:
        if editroom_project is not None:
            _validate_editroom_project(editroom_project, folder.parent / "editroom")
            try:
                snapshot = await asyncio.to_thread(_project_snapshot, editroom_project, editroom_sha256)
            except OSError as exc:
                raise HTTPException(409, "工程无法读取，请重新打开") from exc
        elif editroom_sha256 is not None:
            raise HTTPException(400, "缺少对应的剪辑工程")
        if save_final:
            folder = folder / "成片"
        # The original sidecars are already remembered for restore_original.
        for key in (*_CAPTIONS, "draft_subtitles", "subtitle_tracks", "video_review"):
            job[key] = None
    original = Path(job["original_output_path"])
    tag = "成片" if save_final else "Editroom"
    suffix = source.suffix.lower() if source.suffix.lower() in {".mov", ".m4v"} else ".mp4"
    base = delivery_base(job, original)
    created = []
    timeline_captions = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder, prefix=".saving-") as work:
            video = Path(work) / ("render" + suffix)
            if editroom_export is not None:
                job["editroom_duration_sec"] = await _copy_editroom_export(source, video)
                if snapshot is not None and editroom_project is not None:
                    timeline_captions = await asyncio.to_thread(
                        _editroom_captions, snapshot[0], job["editroom_duration_sec"]
                    )
                    if _export_revision(Path(editroom_project)) != snapshot[1]:
                        raise HTTPException(409, "工程已更改，成片和字幕未更新，请重新保存")
                    _bind_editroom_project(editroom_project, str(record["run_id"]), str(job["id"]))
            else:
                await asyncio.to_thread(shutil.copyfile, source, video)
                try:
                    meta = await MediaProcessPool().probe(video)
                except (TransportError, ValueError) as exc:
                    raise HTTPException(422, "无法读取视频，未保存成片") from exc
                if not meta["has_video"] or (meta["video_duration_sec"] or meta["duration_sec"]) <= 0:
                    raise HTTPException(422, "视频没有有效画面，未保存成片")
            # The same project can be exported again with a track hidden. Only
            # captions baked into its input survive independently of its tracks.
            if editroom_export is not None:
                source_mode = burned_mode(previous) if snapshot else "导入版"
                if snapshot and editroom_project == previous.get("editroom_project_path"):
                    source_mode = previous.get("editroom_source_subtitle_mode") or "无字幕"
                job["editroom_source_subtitle_mode"] = source_mode
                mode = with_rendered_tracks(source_mode, timeline_captions)
            else:
                mode = burned_mode(job)
            job["burned_subtitle_mode"] = mode
            name = version_stem(folder, base, f"{tag}_{mode}") + suffix
            destination = folder / Path(name).stem / name
            # Stage the entire version. A Finder window never sees a half-filled delivery folder.
            staged = Path(work) / "delivery"
            staged.mkdir()
            staged_video = staged / name
            video.rename(staged_video)
            zh_srt = ""
            for lang in ("zh", "en"):
                key = f"subtitle_{lang}_path"
                # During a one-click render the current video is in a temporary
                # directory. Unchanged sidecars still belong to the previous cut.
                owner = previous if previous.get(key) == job.get(key) else job
                captions = (timeline_captions.get(lang) if editroom_export is not None
                            else read_subtitle_sidecar(owner, record["state"], lang))
                job[key] = None
                if captions:
                    if lang == "zh":
                        zh_srt = captions
                    sidecar = destination.with_name(f"{destination.stem}_{lang}.srt")
                    (staged / sidecar.name).write_text(captions, encoding="utf-8")
                    job[key] = str(sidecar)
                    if editroom_export is not None:
                        job["subtitle_timing_source"] = "saved"
            if mode != "导入版" or zh_srt:
                write_post(staged_video, job, zh_srt)
            files = [destination.parent / entry.name for entry in staged.iterdir()]
            staged.rename(destination.parent)
            created.extend([destination.parent, *files])
        job["output_path"] = str(destination)
        job["saved_movie_path"] = str(destination) if save_final else None
        if editroom_export is not None:
            job["editroom_project_path"] = editroom_project
            job["editroom_output_path"] = str(destination)
        job["detail"] = "成片已保存" if save_final else "已导入 Editroom 剪辑版"
        job["post_history"] = [*(job.get("post_history") or []), name][-10:]
        # Until the write is issued we own these files. Once COMMIT is queued
        # they may already be referenced, even if the caller loses its reply.
        return await save_edit(store, runway, record, job, before_commit=created.clear)
    except (Exception, asyncio.CancelledError) as exc:
        for path in reversed(created):
            if path.is_dir():
                try:
                    path.rmdir()  # Leave any files added by the user intact.
                except OSError:
                    pass
            else:
                path.unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise HTTPException(500, f"保存成片失败，{exc.strerror}") from exc
        raise


_CAPTIONS = ("subtitle_zh_path", "subtitle_en_path", "subtitle_ass_path", "subtitle_timing_source")


def remember_captions(job: dict) -> None:
    if "original_caption_paths" not in job:
        job["original_caption_paths"] = {key: job.get(key) for key in (*_CAPTIONS, "burned_subtitle_mode")}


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


@contextmanager
def staged_subtitle_export(video: Path, bilingual: bool, backup_root: Path):
    """Keep the Finder filenames stable and back up changed sidecars outside the delivery."""
    from transports.media_pool import MediaProcessPool as Media

    langs = ("zh", "en") if bilingual else ("zh",)
    targets = {f"{lang}_srt_path": companion_path(video, f"subtitle_{lang}_path") for lang in langs}
    if not any(os.path.lexists(p) for p in targets.values()) and targets["zh_srt_path"].stem == video.stem + "_zh":
        # The legacy flat exporter already writes these exact names.
        yield {key: str(p) for key, p in targets.items()}
        return
    with TemporaryDirectory(dir=video.parent, prefix=".srt-") as tmp:
        staged = {key: Path(tmp) / p.name for key, p in targets.items()}
        paths = {key: str(p) for key, p in staged.items()}
        yield paths
        try:
            changed = {}
            originals = {}
            for key, target in targets.items():
                new = staged[key]
                if new.is_symlink() or not new.is_file() or not Media._read_srt_segments(new.read_text("utf-8-sig")):
                    raise HTTPException(502, "字幕导出不完整，已保留原字幕")
                if os.path.lexists(target):
                    if target.is_symlink() or not target.is_file():
                        raise HTTPException(409, "字幕路径被占用，未覆盖")
                    if target.read_bytes() == new.read_bytes():
                        continue
                    originals[target] = Path(tmp) / ("old-" + target.name)
                    shutil.copyfile(target, originals[target])
                changed[target] = new
            if originals:
                backup_root.mkdir(parents=True, exist_ok=True)
                backup = Path(mkdtemp(dir=backup_root, prefix=datetime.now().strftime("%Y%m%d-%H%M%S-")))
                for dest, old in originals.items():
                    shutil.copyfile(old, backup / dest.name)
            installed = []
            try:
                for dest, new in changed.items():
                    os.replace(new, dest)
                    installed.append(dest)
            except OSError:
                for dest in installed:
                    if dest in originals:
                        os.replace(originals[dest], dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
            paths.update({key: str(p) for key, p in targets.items()})
        except OSError as exc:
            raise HTTPException(409, "字幕保存失败，请检查文件权限与磁盘空间") from exc
