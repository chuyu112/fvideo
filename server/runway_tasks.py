"""Expose TVC takes to Studio without submitting them to the copywriting scheduler."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

from fastapi import HTTPException

from kernel.models import utc_now
from plugins.custom.libtv_cli import LIBTV_MODELS

log = logging.getLogger(__name__)
INTERRUPTED = "上次任务中断。请在 TVC 中核对原任务。"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("Cannot read TVC record %s", path)
        return {}


def _task_id(key: str, titles: bool) -> str:
    return f"tvc_{key}_{int(titles)}"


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

    def destination(self, key: str, titles: bool, model_titles: bool = False) -> Path:
        base = self.output / f"东方霓裳_{key[:12]}_{_variant(titles, model_titles)}.mp4"
        if titles and not model_titles:
            for suffix in ("_封面版", "_校时"):
                edition = base.with_stem(base.stem + suffix)
                if edition.is_file() and edition.stat().st_size:
                    return edition
        return base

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
        files = [work / f"task_{i}.json" for i in (0, 1)]
        provider = next((p for p in ("libtv", "flova", "dreamina") if (work / f"{p}.json").is_file()), None)
        inputs = _read(work / f"{provider}.json").get("inputs", {}) if provider else {}
        legacy = inputs.get("cache_key") == key and inputs.get("model_id") in LIBTV_MODELS
        exports = [self.destination(key, titles) for titles in (False, True)]
        has_export = any(p.is_file() for p in exports)
        for i, path in enumerate(files):
            row = _read(path)
            dest = self.destination(key, bool(i), row.get("model_titles", False))
            if not row and legacy:
                # Before task history, only the submitted prompt, provider and final exports survived.
                if not dest.is_file() and (has_export or any(f.exists() for f in files)
                                           or bool(i) != saved.get("titles", True)):
                    continue
                stamp = (work / "prompt.txt").stat().st_mtime
                row = dict(model=inputs["model_id"], duration=inputs["duration"], ratio=inputs["ratio"],
                           resolution=inputs["resolution"], native_audio=inputs.get("enable_sound", False),
                           created_at=datetime.fromtimestamp(stamp, UTC).isoformat(), status="running")
                if key in saved.get("failures", {}):
                    row.update(status="failed", error=saved.get("error") or "TVC 生成失败")
            if not row or row.get("model") not in LIBTV_MODELS:
                continue
            row.update(key=key, titles=bool(i), run_id=_task_id(key, bool(i)))
            if "writer" not in row:
                row.update(_legacy_source(work, row, saved))
            if row["status"] == "running":
                if dest.is_file() and dest.stat().st_size:
                    row.update(status="done", error="")
                else:
                    row.update(status="failed", error=INTERRUPTED)
            yield row

    def preserve_source(self, run_id: str) -> None:
        """Before a legacy preview is replaced, keep its verified attribution."""
        row = self.records.get(run_id)
        if not row or row.get("writer_inferred"):
            return
        path = self.jobs / row["key"] / f"task_{int(row['titles'])}.json"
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
        path = self.jobs / row["key"] / f"task_{int(row['titles'])}.json"
        self._write(path, row)
        self.records[row["run_id"]] = row

    def start(self, key: str, data: dict, titles: bool, *, cached: bool) -> str:
        run_id = _task_id(key, titles)
        previous = self.records.get(run_id, {})
        work = self.jobs / key
        work.mkdir(parents=True, exist_ok=True)
        (work / "prompt.txt").write_text(data["prompt"], encoding="utf-8")
        row = {k: data[k] for k in ("model", "duration", "ratio", "resolution", "native_audio")}
        keep_time = cached and previous and not previous.get("hidden")
        source = previous if cached and previous else data
        row.update(writer=source.get("writer", ""), styles=list(source.get("styles") or []),
                   writer_inferred=source.get("writer_inferred", "writer" not in source))
        if keep_time and previous.get("edit"):
            row["edit"] = previous["edit"]
        row.update(key=key, run_id=run_id, titles=titles, cached=cached, take_index=data.get("take_index", 1),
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

    def finish(self, run_id: str, state: dict) -> None:
        status = {"ready": "done", "disconnected": "disconnected"}.get(state["status"], "failed")
        self._save(dict(self.records[run_id], status=status, error=state["error"]))

    def hide(self, run_id: str) -> None:
        row = self.records.get(run_id)
        if not row or row.get("hidden"):
            raise HTTPException(404, "未找到 TVC 任务")
        if row["status"] == "running":
            raise HTTPException(409, "TVC 正在生成，请在任务结束后移除。")
        self._save(dict(row, hidden=True))

    def batch(self, run_id: str) -> dict:
        row = self.records.get(run_id)
        if not row or row.get("hidden"):
            raise HTTPException(404, "未找到 TVC 任务")
        spec = LIBTV_MODELS[row["model"]]
        work = self.jobs / row["key"]
        dest = self.destination(row["key"], row["titles"], row.get("model_titles", False))
        edit = row.get("edit") or {}
        if edit.get("output_path"):
            dest = Path(edit["output_path"])
        record = _read(work / f"{spec['platform']}.json")
        status, error = row["status"], row.get("error", "")
        if status == "done" and not (dest.is_file() and dest.stat().st_size):
            status, error = "failed", "本地成片已移动或删除"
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
        title = f"东方霓裳 · 翡翠共赏 · {_variant(row['titles'], row.get('model_titles', False))}"
        audio = "静音" if row.get("silent_audio") else "模型原声" if row["native_audio"] else "原版音乐"
        if edit.get("output_path") and edit.get("output_path") != edit.get("original_output_path"):
            audio = f"剪辑版 · 原片{audio}"
        shown = progress if status in ("running", "disconnected") and isinstance(progress, int) else 0
        index = row.get("take_index", 1)
        job = dict(id=run_id, index=index, region="TVC", variant=index, title=title, duration=row["duration"],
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
