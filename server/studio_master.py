"""An on-demand local export from an existing Studio source, independent of billing."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from kernel.models import RunStatus
from transports.base import TransportError
from transports.media_pool import MediaProcessPool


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


async def save_clean_master(store, run_id: str, job_id: str) -> tuple[dict, list[str], bool]:
    job, sources = _sources(await store.get_run(run_id), job_id)
    existing = job.get("clean_master_paths") or [job.get("clean_master_path")]
    saved = job.get("clean_master_inputs") or []
    inputs = [_file_key(src) for src in sources]
    paths = []
    created: list[Path] = []
    pool = MediaProcessPool()
    try:
        for i, src in enumerate(sources):
            previous = Path(existing[i]) if i < len(existing) and existing[i] else None
            if (previous and previous.is_file() and previous.stat().st_size and previous.resolve() not in sources
                    and (not saved or (i < len(saved) and inputs[i] == saved[i]))):
                paths.append(str(previous))
                continue
            # Keep every pre-existing file, including an earlier manual export with the same name.
            with TemporaryDirectory(prefix=".studio-1080p-", dir=src.parent) as folder:
                pending = Path(folder) / "master.mp4"
                await pool.export_clean_master(src, pending)
                for n in range(10000):
                    suffix = "" if n == 0 else f"_{n}"
                    dest = src.with_name(f"{src.stem}_1080p{suffix}.mp4")
                    try:
                        os.link(pending, dest)
                    except FileExistsError:
                        continue
                    created.append(dest)
                    paths.append(str(dest))
                    break
                else:
                    raise OSError("没有可用的文件名")
        current = await store.get_run(run_id)
        latest, current_sources = _sources(current, job_id)
        if inputs != [_file_key(src) for src in current_sources]:
            raise HTTPException(409, "原片已变化，请刷新后重新另存")
        if created:
            latest.update(clean_master_paths=paths, clean_master_path=paths[0],
                          clean_master_inputs=inputs, clean_master_error=None)
            await store.update_run(run_id, status=RunStatus(current["status"]),
                                   current_node=current["current_node"], state=current["state"])
            created.clear()
            return await store.get_run(run_id), paths, False
        return current, paths, True
    except (OSError, TransportError) as exc:
        raise HTTPException(422, f"另存 1080P 失败，原片已保留。{str(exc)[:150]}") from exc
    finally:
        for path in created:
            path.unlink(missing_ok=True)
