"""An on-demand local export from an existing Studio source, independent of billing."""
from __future__ import annotations

import os
import shutil
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from transports.base import TransportError
from transports.media_pool import MediaProcessPool
from workflows.delivery_names import companion_stem, delivery_base


def _sources(rec: dict | None, job_id: str) -> tuple[dict, list[Path]]:
    if not rec or rec.get("workflow") != "shihuaji":
        raise HTTPException(404, "未找到任务")
    if rec["state"].get("history_imported"):
        raise HTTPException(409, "同步记录不含视频，请在原片所在电脑另存")
    if rec["status"] in {"RUNNING", "POLLING", "QUEUED"}:
        raise HTTPException(409, "当前批次正在运行，请等待完成后再另存")
    job = next((j for j in rec["state"].get("jobs", []) if j.get("id") == job_id), None)
    if not job:
        raise HTTPException(404, "未找到视频条目")
    sources = job.get("source_video_paths")
    if not sources:
        if job.get("original_output_path"):
            sources = [job["original_output_path"]]
        else:
            sources = job.get("output_paths") or [job.get("output_path")]
    if (job.get("status") != "done" or not isinstance(sources, list)
            or any(not p or not Path(p).is_file() for p in sources)):
        raise HTTPException(409, "找不到本机原片，未进行转码")
    return job, list(dict.fromkeys(Path(p).resolve() for p in sources))


def _file_key(path: Path) -> list:
    st = path.stat()
    return [str(path), st.st_size, st.st_mtime_ns]


def _deliveries(job: dict, sources: list[Path]) -> list[Path]:
    # The original deliverables stay aligned with source_video_paths across later edits.
    # output_path and subtitle_*_path may already describe a different timeline.
    originals = job.get("source_video_paths")
    outputs = job.get("output_paths")
    if originals and isinstance(outputs, list) and len(originals) == len(outputs):
        by_source = {}
        for source, output in zip(originals, outputs, strict=True):
            if output:
                by_source.setdefault(Path(source).resolve(), Path(output).absolute())
        return [by_source.get(src, src) for src in sources]
    if len(sources) == 1 and job.get("original_output_path"):
        return [Path(job["original_output_path"]).absolute()]
    return sources


def _root(rec: dict, video: Path) -> Path:
    parent = video.parent
    # Never publish in the private provider cache, even after an earlier copy failure.
    if parent.name == ".generated" or (parent.name == "generated" and parent.parent.parent.name == "runs"):
        folder = rec["state"].get("outputs_dir")
        if not folder or Path(folder).resolve().is_relative_to(parent.resolve()):
            raise HTTPException(409, "找不到可用的原片输出目录，请检查任务文件")
        return Path(folder)
    return parent.parent if parent.name == companion_stem(video) else parent


def _companions(video: Path) -> dict[str, Path]:
    files = {}
    for suffix in ("_zh.srt", "_en.srt", "_发布文案.txt"):
        path = video.with_name(companion_stem(video) + suffix)
        if not path.is_symlink() and path.is_file() and path.stat().st_size:
            files[suffix] = path
    return files


def _inputs(sources: list[Path], deliveries: list[Path]) -> list[list]:
    return [
        [*_file_key(src), str(video), [_file_key(p) for p in _companions(video).values()]]
        for src, video in zip(sources, deliveries, strict=True)
    ]


def _publish(pending: Path, root: Path, video: Path, created: list[Path], job: dict) -> Path:
    base = delivery_base(job, video)
    for n in range(10000):
        suffix = "" if n == 0 else f"_v{n+1:02d}"
        stem = f"{base}{suffix}_1080P_无字幕"
        folder = root / stem
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        created.append(folder)
        for ending, sibling in _companions(video).items():
            target = folder / (stem + ending)
            with sibling.open("rb") as source, target.open("xb") as output:
                created.append(target)
                shutil.copyfileobj(source, output)
        dest = folder / (stem + ".mp4")
        os.link(pending, dest)
        created.append(dest)
        return dest
    raise OSError("没有可用的文件夹名")


async def save_clean_master(store, run_id: str, job_id: str) -> tuple[dict, list[str], bool]:
    record = await store.get_run(run_id)
    job, sources = _sources(record, job_id)
    deliveries = _deliveries(job, sources)
    existing = job.get("clean_master_paths") or [job.get("clean_master_path")]
    saved = job.get("clean_master_inputs") or []
    paths = []
    created: list[Path] = []
    pool = MediaProcessPool()
    try:
        inputs = _inputs(sources, deliveries)
        for i, (src, video) in enumerate(zip(sources, deliveries, strict=True)):
            previous = Path(existing[i]) if i < len(existing) and existing[i] else None
            reusable = (previous and not previous.is_symlink() and previous.is_file() and previous.stat().st_size
                        and previous.resolve() not in sources
                        and (not saved or (i < len(saved) and inputs[i][:3] == saved[i][:3])))
            if reusable:
                legacy = not saved or len(saved[i]) == 3
                if legacy or (saved[i] == inputs[i] and _companions(video).keys() <= _companions(previous).keys()):
                    paths.append(str(previous))
                    continue
            root = _root(record, video)
            root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".studio-1080p-", dir=root) as folder:
                pending = Path(folder) / "master.mp4"
                if reusable:
                    # A changed caption/post needs a fresh delivery, not another transcode.
                    shutil.copyfile(previous, pending)
                else:
                    await pool.export_clean_master(src, pending)
                paths.append(str(_publish(pending, root, video, created, job)))

        def validate(current: dict) -> dict:
            latest, current_sources = _sources(current, job_id)
            if inputs != _inputs(current_sources, _deliveries(latest, current_sources)):
                raise HTTPException(409, "原片或配套文件已变化，请刷新后重新另存")
            return latest

        if not created:
            current = await store.get_run(run_id)
            validate(current)
            return current, paths, True
        # Do not overwrite another edit or delete a published file after COMMIT was queued.
        async with store.edit_run_state(run_id, before_commit=created.clear) as (current, _):
            latest = validate(current)
            latest.update(clean_master_paths=paths, clean_master_path=paths[0],
                          clean_master_inputs=inputs, clean_master_error=None)
        return current, paths, False
    except (OSError, TransportError) as exc:
        raise HTTPException(422, f"另存 1080P 失败，原片已保留。{str(exc)[:150]}") from exc
    finally:
        for path in reversed(created):
            if path.is_dir():
                with suppress(OSError):
                    path.rmdir()
            else:
                path.unlink(missing_ok=True)
