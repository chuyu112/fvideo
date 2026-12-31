"""Read-only attribution for Fcircle runs. Never infer a phone from its current USB slot."""
import csv
import json
import os
import stat
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _report(path: Path, mtime: int) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def task_origin(run_id: str, state: dict, *, display: bool = False) -> str:
    """Exports keep the original task. Only UI labels follow verified album receipts."""
    match = re.fullmatch(r"闭环 · ([a-f0-9]{16})", state.get("batch_name") or "")
    if not match or state.get("history_imported") or len(state.get("regions") or []) != 1:
        return ""
    day = re.fullmatch(r"shj_(\d{4})(\d{2})(\d{2})_\d{6}_[a-f0-9]{6}", run_id)
    if not day:
        return ""
    return _lookup(Path.home() / "Library/Application Support/ContentLoop", match[1], run_id,
                   state["regions"][0], "-".join(day.groups()), display)


def _lookup(root: Path, key: str, run_id: str, region: str, day: str, display: bool) -> str:
    matches = set()
    target = ""
    ledger = root / "workflows.sqlite3"
    if ledger.is_file():
        try:
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
                row = db.execute("""SELECT slot, json_extract(data,'$.phoneNumber'),
                    json_extract(data,'$.stamp'), json_extract(data,'$.nodeRegion'),
                    json_extract(data,'$.media.video.sha256') FROM jobs
                    WHERE id=? AND kind='publish' AND json_extract(data,'$.id')=id
                    AND json_extract(data,'$.slot')=slot AND json_extract(data,'$.run')=?
                    AND json_extract(data,'$.region')=?""", (key, run_id, region)).fetchone()
                if row and all(type(n) is int and 1 <= n <= 999 for n in row[:2]):
                    matches.add(f"CH{row[0]}（{row[1]}号机）")
                    if display and row[3] == region and isinstance(row[2], str) and row[2].startswith(day + "T"):
                        target = _album_label(root, day, key, region, row[4])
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
    if len(matches) != 1:
        return ""
    source = matches.pop()
    if not display:
        return source
    return target or re.sub(r"^CH(\d)（", r"CH0\1（", source)


def _album_label(root: Path, day: str, key: str, region: str, sha: str) -> str:
    """Only a private, unambiguous save receipt for this exact video changes the label."""
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        return ""
    base = root / "node-transfers"
    path = base / day / "verified.json"
    try:
        info = path.lstat()
        if (base.is_symlink() or path.parent.is_symlink() or not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 256000):
            return ""
        doc = json.loads(path.read_bytes())
        if doc["day"] != day or not isinstance(doc["items"], list):
            return ""
        item, = [i for i in doc["items"] if i.get("job") == key and i.get("verified") is True
                 and i.get("sha256") == sha and i.get("region") == region]
        slot, number = item["slot"], item["phoneNumber"]
        if type(slot) is int and 1 <= slot <= 100 and type(number) is int and 1 <= number <= 999:
            return f"CH{slot:02}（{number}号机）"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return ""
