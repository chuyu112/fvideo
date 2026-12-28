"""Read-only attribution for kkcircle runs. Never infer a phone from its current USB slot."""
import csv
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _report(path: Path, mtime: int) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def task_origin(run_id: str, state: dict) -> str:
    """Use an immutable task receipt, including manual jobs absent from the scheduler ledger."""
    match = re.fullmatch(r"闭环 · ([a-f0-9]{16})", state.get("batch_name") or "")
    if not match or state.get("history_imported") or len(state.get("regions") or []) != 1:
        return ""
    day = re.fullmatch(r"shj_(\d{4})(\d{2})(\d{2})_\d{6}_[a-f0-9]{6}", run_id)
    if not day:
        return ""
    return _lookup(Path.home() / "Library/Application Support/ContentLoop", match[1], run_id,
                   state["regions"][0], "-".join(day.groups()))


def _lookup(root: Path, key: str, run_id: str, region: str, day: str) -> str:
    matches = set()
    ledger = root / "workflows.sqlite3"
    if ledger.is_file():
        try:
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
                row = db.execute("""SELECT slot, json_extract(data,'$.phoneNumber') FROM jobs
                    WHERE id=? AND kind='publish' AND json_extract(data,'$.id')=id
                    AND json_extract(data,'$.slot')=slot AND json_extract(data,'$.run')=?
                    AND json_extract(data,'$.region')=?""", (key, run_id, region)).fetchone()
                if row and all(type(n) is int and 1 <= n <= 999 for n in row):
                    matches.add(f"CH{row[0]}（{row[1]}号机）")
        except (sqlite3.Error, OSError):
            pass
    try:
        for path in (root / "发布日报").glob(f"{day}*/*机生产任务.csv"):
            if path.is_symlink() or path.stat().st_size > 1024 * 1024:
                continue
            for item in _report(path, path.stat().st_mtime_ns):
                if (item.get("任务编号"), item.get("FVideo 批次"), item.get("地点")) != (key, run_id, region):
                    continue
                slot, phone = item.get("通道") or "", item.get("机身号") or ""
                if re.fullmatch(r"CH[1-9][0-9]{0,2}", slot) and re.fullmatch(r"[1-9][0-9]{0,2}", phone):
                    matches.add(f"{slot}（{phone}号机）")
    except (OSError, UnicodeError, csv.Error):
        pass
    return next(iter(matches)) if len(matches) == 1 else ""
