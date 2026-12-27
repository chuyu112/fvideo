"""Expose TVC takes to Studio without submitting them to the copywriting scheduler."""

from __future__ import annotations

import json
import logging
import re
import stat
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

from fastapi import HTTPException

from kernel.models import utc_now
from plugins.custom.libtv_cli import LIBTV_MODELS
from workflows.delivery_names import DELIVERY_SUFFIXES, companion_stem, delivery_base
from workflows.social_post import write_post

log = logging.getLogger(__name__)
INTERRUPTED = "上次任务中断。请在 TVC 中核对原任务。"
SLOT_COUNT = 8


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("Cannot read TVC record %s", path)
        return {}


def _index(slot: int, take_index: int) -> int:
    # Keep 001–008 for single takes. Further takes encode slot + two-digit
    # position (102, 103, ... 810), outside the old 001–080 range.
    return slot if take_index == 1 else slot * 100 + take_index


def has_video(path: Path) -> bool:
    try:
        info = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0


def _suffix(slot: int) -> str:
    return "" if slot == 1 else f"_s{slot}"


def _task_id(key: str, titles: bool, slot: int = 1) -> str:
    return f"tvc_{key}_{int(titles)}{_suffix(slot)}"


def _task_file(work: Path, titles: bool, slot: int) -> Path:
    return work / f"task_{int(titles)}{_suffix(slot)}.json"


def _variant(titles: bool, model_titles: bool = False) -> str:
    if model_titles:
        return "直出版"
    return "杂志版" if titles else "无字版"


def _prompt_styles(prompt: str) -> list[str]:
    """Read only the wardrobe labels, never infer the writer from a style."""
    names = []
    for label in re.findall(r"^服装设计｜([^。\n]+)。", prompt, re.MULTILINE):
        names.extend(label.split("×"))
    custom = re.search(r"^全片服装补充关键词「(.+?)」。", prompt, re.MULTILINE)
    if custom:
        names.extend(custom[1].split("、"))
    return list(dict.fromkeys(name.strip() for name in names if name.strip()))


def _matches_drafts(prompt: str, drafts: dict) -> bool:
    for item in drafts.values():
        if not isinstance(item, dict):
            return False
        for key in ("outfit", "hair", "camera"):
            text = item.get(key)
            if not isinstance(text, str) or not text or text not in prompt:
                return False
    return True


def _legacy_source(work: Path, row: dict, saved: dict) -> dict:
    try:
        prompt = (work / "prompt.txt").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        prompt = ""
    # The editor can retain the last run_id after switching to a new draft.
    # Confirm the actual text before borrowing an old manifest's model choice.
    if (saved.get("run_id") == row["run_id"] and saved.get("status") != "idle"
            and isinstance(saved.get("writer"), str) and prompt):
        drafts = saved.get("drafts")
        styles = saved.get("styles")
        if (isinstance(styles, list) and styles and all(isinstance(s, str) and s in prompt for s in styles)
                and isinstance(drafts, dict) and bool(drafts) == bool(saved["writer"])
                and _matches_drafts(prompt, drafts)):
            return {"writer": saved["writer"], "styles": styles}
    return {"writer": "", "styles": _prompt_styles(prompt), "writer_inferred": True}


class RunwayTasks:
    """One record per export. The editable TVC preview is never a task."""

    def __init__(self, output: Path):
        self.output = output
        self.jobs = output / "jobs"
        self.checking: dict[str, int] = {}

    def destination(self, key: str, titles: bool, model_titles: bool = False, *,
                    new: bool = False, slot: int = 1, take_index: int = 1) -> Path:
        base = self.output / f"东方霓裳_{key[:12]}_{_variant(titles, model_titles)}.mp4"
        stem = delivery_base({"index": _index(slot, take_index), "region": "TVC", "title": base.stem})
        current = self.output / stem / (stem + DELIVERY_SUFFIXES["video_path"])
        # Preserve every previous layout for reopening and cache checks. Only slot 1
        # existed before numbered exports, so never let another slot claim its file.
        numbered = f"{slot:03d}_{base.stem}_无字幕"
        candidates = [current]
        if take_index > 1:
            previous = f"{(slot - 1) * 10 + take_index:03d}_TVC_{base.stem}"
            candidates.append(self.output / previous / (previous + DELIVERY_SUFFIXES["video_path"]))
        if slot == 1:
            if titles and not model_titles:
                candidates.extend(base.with_stem(base.stem + suffix) for suffix in ("_封面版", "_校时"))
            candidates.append(self.output / base.stem / base.name)
        candidates.append(self.output / numbered / f"{numbered}.mp4")
        if slot == 1:
            candidates.append(base)
        for path in candidates:
            if has_video(path):
                return path
        # A moved file can leave its folder and sidecars behind. Point recovery
        # back to the exact older folder instead of suggesting a new filename.
        for path in candidates:
            if path.parent != self.output and path.parent.is_dir():
                return path
        return current if new or slot != 1 else base

    @cached_property
    def records(self) -> dict[str, dict]:
        records = {}
        # A new router has no local producer for a previously running take.
        # Read older projects without writing to their manifest or provider checkpoints.
        saved = _read(self.output / "manifest.json")
        for work in self.jobs.glob("*"):
            if not re.fullmatch("[0-9a-f]{64}", work.name) or work.is_symlink() or not work.is_dir():
                continue
            try:
                for row in self._restore(work, saved):
                    records[row["run_id"]] = row
            except (ValueError, KeyError, TypeError, OSError):
                log.warning("Skipping invalid TVC record %s", work, exc_info=True)
        return records

    def _restore(self, work: Path, saved: dict):
        key = work.name
        files = [(1, bool(i), _task_file(work, bool(i), 1)) for i in (0, 1)]
        for path in work.glob("task_*_s*.json"):
            match = re.fullmatch(r"task_([01])_s([2-8])\.json", path.name)
            if match:
                files.append((int(match[2]), bool(int(match[1])), path))
        provider = next((p for p in ("libtv", "flova", "dreamina") if (work / f"{p}.json").is_file()), None)
        inputs = _read(work / f"{provider}.json").get("inputs", {}) if provider else {}
        legacy = inputs.get("cache_key") == key and inputs.get("model_id") in LIBTV_MODELS
        exports = [self.destination(key, titles) for titles in (False, True)]
        has_export = any(p.is_file() for p in exports)
        for slot, titles, path in files:
            row = _read(path)
            dest = self.destination(key, titles, row.get("model_titles", False), slot=slot,
                                    take_index=row.get("take_index", 1))
            if slot == 1 and not row and legacy:
                # Before task history, only the submitted prompt, provider and final exports survived.
                if not dest.is_file() and (has_export or any(f.exists() for _, _, f in files)
                                           or titles != saved.get("titles", True)):
                    continue
                stamp = (work / "prompt.txt").stat().st_mtime
                row = dict(model=inputs["model_id"], duration=inputs["duration"], ratio=inputs["ratio"],
                           resolution=inputs["resolution"], native_audio=inputs.get("enable_sound", False),
                           created_at=datetime.fromtimestamp(stamp, UTC).isoformat(), status="running")
                if key in saved.get("failures", {}):
                    row.update(status="failed", error=saved.get("error") or "TVC 生成失败")
            if not row or row.get("model") not in LIBTV_MODELS:
                continue
            row.update(key=key, titles=titles, slot=slot, run_id=_task_id(key, titles, slot))
            if "writer" not in row:
                row.update(_legacy_source(work, row, saved))
            if row["status"] == "running":
                if has_video(dest):
                    row.update(status="done", error="")
                else:
                    row.update(status="failed", error=INTERRUPTED)
            yield row

    def preserve_source(self, run_id: str) -> None:
        """Before a legacy preview is replaced, keep its verified attribution."""
        row = self.records.get(run_id)
        if not row or row.get("writer_inferred"):
            return
        path = _task_file(self.jobs / row["key"], row["titles"], row["slot"])
        original = _read(path)
        if original and "writer" not in original:
            try:
                self._write(path, {**original, "writer": row["writer"], "styles": row.get("styles", [])})
            except OSError:
                log.warning("Could not persist legacy TVC prompt source %s", run_id, exc_info=True)

    @staticmethod
    def _write(path: Path, row: dict) -> None:
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)

    def _save(self, row: dict) -> None:
        path = _task_file(self.jobs / row["key"], row["titles"], row["slot"])
        self._write(path, row)
        self.records[row["run_id"]] = row

    def cached_export(self, key: str, titles: bool, model_titles: bool, slot: int,
                      take_index: int = 1) -> tuple[Path, dict] | None:
        """Look up the original delivery only. A later edit belongs solely to its own task."""
        for candidate in (slot, *(i for i in range(1, SLOT_COUNT + 1) if i != slot)):
            path = self.destination(key, titles, model_titles, slot=candidate, take_index=take_index)
            if has_video(path):
                return path, self.records.get(_task_id(key, titles, candidate), {})
        return None

    def active_slot(self, key: str) -> int | None:
        # Hiding a row does not cancel a submitted provider job.
        return next((row["slot"] for row in self.records.values()
                     if row["key"] == key and row["status"] in ("running", "disconnected")), self.checking.get(key))

    def failure_count(self, key: str) -> int:
        """One retry budget per paid request, even across slots and restarts."""
        path = self.jobs / key / "attempts.json"
        if path.exists():
            count = _read(path).get("failures")
        else:
            # Pre-batch installations kept this in the original preview.
            count = _read(self.output / "manifest.json").get("failures", {}).get(key, 0)
        if type(count) is not int or count < 0:
            raise HTTPException(409, "同一生成任务的重试记录损坏，请先检查原任务。")
        return count

    def record_failure(self, key: str, state: dict, *, on_reconnect: bool = False) -> None:
        # A network error while polling isn't a failed generation. Only the
        # provider can confirm that the job we reattached to actually failed.
        if on_reconnect and _read(self.jobs / key / "libtv.json").get("status") != "failed":
            return
        count = self.failure_count(key) + 1
        state["failures"][key] = count
        self._write(self.jobs / key / "attempts.json", {"failures": count})

    def start(self, key: str, data: dict, titles: bool, *, cached: bool, source: dict | None = None) -> str:
        slot = data.get("slot", 1)
        run_id = _task_id(key, titles, slot)
        previous = self.records.get(run_id, {})
        work = self.jobs / key
        work.mkdir(parents=True, exist_ok=True)
        (work / "prompt.txt").write_text(data["prompt"], encoding="utf-8")
        row = {k: data[k] for k in ("model", "duration", "ratio", "resolution", "native_audio")}
        keep_time = cached and previous and not previous.get("hidden")
        source = (source or previous or data) if cached else data
        row.update(writer=source.get("writer", ""), styles=list(source.get("styles") or []),
                   writer_inferred=source.get("writer_inferred", "writer" not in source))
        if keep_time and previous.get("edit"):
            row["edit"] = previous["edit"]
        row.update(key=key, run_id=run_id, slot=slot, titles=titles, cached=cached,
                   take_index=data.get("take_index", 1),
                   model_titles=data.get("model_titles", False),
                   silent_audio=data.get("silent_audio", False),
                   status="done" if cached else "running",
                   created_at=previous["created_at"] if keep_time else utc_now())
        self._save(row)
        return run_id

    def resume(self, run_id: str) -> None:
        self._save(dict(self.records[run_id], status="running", error=""))

    def save_edit(self, run_id: str, changes: dict) -> None:
        row = self.records[run_id]
        if row.get("hidden") or row["status"] != "done":
            raise HTTPException(409, "这条 TVC 暂时无法剪辑")
        self._save(dict(row, edit={**row.get("edit", {}), **changes}))

    def export_path(self, row: dict, *, new: bool = False) -> Path:
        return self.destination(row["key"], row["titles"], row.get("model_titles", False), slot=row["slot"],
                                take_index=row.get("take_index", 1), new=new)

    def playback_path(self, row: dict) -> Path:
        edited = (row.get("edit") or {}).get("output_path")
        return Path(edited) if edited else self.export_path(row, new=True)

    def finish(self, run_id: str, state: dict) -> None:
        status = {"ready": "done", "disconnected": "disconnected"}.get(state["status"], "failed")
        row = self.records[run_id]
        self._save(dict(row, status=status, error=state["error"]))
        if status == "done":
            self._write(self.jobs / row["key"] / "attempts.json", {"failures": 0})
            video = self.export_path(row)
            if video.parent.name == companion_stem(video) and video.is_file():
                try:
                    prompt = (self.jobs / row["key"] / "prompt.txt").read_text(encoding="utf-8")
                    write_post(video, {"region": "TVC", "video_prompt": prompt})
                except FileExistsError:
                    pass
                except (OSError, ValueError):
                    log.warning("Could not save TVC publishing text for %s", run_id, exc_info=True)

    def hide(self, run_id: str) -> None:
        row = self.records.get(run_id)
        if not row or row.get("hidden"):
            raise HTTPException(404, "未找到 TVC 任务")
        if row["status"] in ("running", "disconnected"):
            raise HTTPException(409, "TVC 正在生成或等待重连，请在任务结束后移除。")
        self._save(dict(row, hidden=True))

    def batch(self, run_id: str) -> dict:
        row = self.records.get(run_id)
        if not row or row.get("hidden"):
            raise HTTPException(404, "未找到 TVC 任务")
        spec = LIBTV_MODELS[row["model"]]
        work = self.jobs / row["key"]
        dest = self.playback_path(row)
        edit = row.get("edit") or {}
        record = _read(work / f"{spec['platform']}.json")
        status, error = row["status"], row.get("error", "")
        if status == "done" and not has_video(dest):
            status, error = "failed", f"本地成片缺失或为空，请将文件放回原位后刷新。{dest}"
        try:
            prompt = (work / "prompt.txt").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            prompt = ""
        progress = record.get("progress")
        if status == "disconnected":
            detail = "等待重连 · 打开 TVC 可重新连接原任务"
        elif status == "running":
            detail = {"submitted": f"{spec['platform_label']} 生成中", "completed": "正在合成成片"}.get(
                record.get("status"), "准备参考素材")
            if record.get("status") == "submitted" and isinstance(progress, int):
                detail += f" · {progress}%"
        else:
            detail = error or ("已复用本地成片" if row.get("cached") else "生成完成")
        take_index = row.get("take_index", 1)
        title = (f"第 {row['slot']} 组 · 第 {take_index} 条 · 东方霓裳 · 翡翠共赏 · "
                 f"{_variant(row['titles'], row.get('model_titles', False))}")
        audio = "静音" if row.get("silent_audio") else "模型原声" if row["native_audio"] else "原版音乐"
        if edit.get("output_path") and edit.get("output_path") != edit.get("original_output_path"):
            audio = f"剪辑版 · 原片{audio}"
        shown = progress if status in ("running", "disconnected") and isinstance(progress, int) else 0
        job = dict(id=run_id, index=_index(row["slot"], take_index), region="TVC", variant=take_index,
                   title=title, duration=row["duration"],
                   hook="", copywriting="", video_prompt=prompt, status=status,
                   progress=100 if status == "done" else shown,
                   cached=bool(row.get("cached")), detail=detail, error=error or None,
                   task_id=str(record.get("task_id") or record.get("node_id") or "") or None,
                   output_path=str(dest) if status == "done" else None)
        if status == "done":
            job.update(edit)
        return dict(id=run_id, name="TVC · " + title, created_at=row["created_at"], status=status,
                    run_status={"done": "DONE", "running": "RUNNING", "disconnected": "POLLING",
                                "failed": "ESCALATED"}[status],
                    independent_task=False, model_id=row["model"], model_name=spec["name"],
                    runway_writer=row.get("writer", ""), runway_styles=row.get("styles") or [],
                    runway_inferred=row.get("writer_inferred", False),
                    video_provider=spec["provider"], ratio=row["ratio"], duration=row["duration"],
                    resolution=row["resolution"], concurrency=1, count=1, brand_brief="拾花集珠宝",
                    adk_pipeline=f"TVC · {audio} · 无口播", enable_sound=not row.get("silent_audio", False),
                    jobs=[job], last_error=error or None)
