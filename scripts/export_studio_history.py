#!/usr/bin/env python3
"""Preview or export finished local Studio records, without copying media or pushing Git."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.studio_history import _SUBTITLES, _batch, _time  # noqa: E402
from workflows.studio_subtitles import download_subtitles  # noqa: E402

SYNC = "studio_sync.jsonl"
ASSETS = "studio_assets.jsonl"
_MEDIA = {".jpg", ".jpeg", ".png", ".webp"}
_AUDIO = {".mp3", ".wav", ".m4a"}
_SECRET = re.compile(
    r"(?i)https?://[^\s\"'<>]+|(?:file://|(?<![\w/])(?:[a-z]:[\\/]|~/|/(?!/)))[^\s，。；、\"'<>]+"
    r"|(?:bearer\s+|(?:api[_-]?key|password|secret|cookie|authorization|[\w]*token|access_key|"
    r"project_id|task_id|node_id|session_id)[\s\"']*[：:=]\s*)[^\s，。；]+"
    r"|(?:sk-|gh[pousr]_|github_pat_|AKIA|AIza)[a-z0-9_-]{12,}|-----BEGIN [^-]+PRIVATE KEY-----[\s\S]*"
)


def _clean(value):
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()
                if not re.search(r"(?i)(?:project|task|node|voice|session)[_-]?id$|upload|remote|cloud|base64", k)}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return _SECRET.sub("[已移除]", value) if isinstance(value, str) else value


def _line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode() + b"\n"


def _read(path):
    if path.resolve() != path:
        raise ValueError("归档不能使用符号链接")
    return path.read_bytes() if path.exists() else b""


def _index(data, fields):
    lines = {}
    for line in data.splitlines(keepends=True):
        if not line.strip():
            continue
        item = json.loads(line)
        key = tuple(item[k] for k in fields)
        if key in lines:
            raise ValueError("归档含重复任务，请先核对")
        lines[key] = line
    return lines


def _tracked(root):
    raw = subprocess.check_output(
        ["git", "--no-optional-locks", "ls-files", "--stage", "-z", "--", "assets_library"], cwd=root,
    )
    return {os.fsdecode(name): meta.split()[1].decode() for line in raw.split(b"\0") if line
            for meta, name in [line.split(b"\t", 1)] if meta.startswith(b"100") and meta.endswith(b" 0")}


def _local(root, name, suffixes):
    if not isinstance(name, str) or not name or "\\" in name:
        return None
    path = root / name
    if path.suffix.lower() not in suffixes or not path.is_relative_to(root) or ".." in path.parts:
        return None
    if path.resolve() != path or not path.is_file() or not 0 < path.stat().st_size < 100_000_000:
        return None
    return path


def _asset_resolver(root, archive, warnings):
    tracked = _tracked(root)
    mapped = {}
    for line in _read(archive / "materials/files.jsonl").splitlines():
        item = json.loads(line)
        if item["file"].startswith(("assets_library/", "archive/fvideo_history/materials/")):
            mapped[item["sha256"]] = item["file"]

    def resolve(name, label, expected=None, audio=False):
        suffixes = _AUDIO if audio else _MEDIA
        path = _local(root, name, suffixes)
        if path:
            relative = path.relative_to(root).as_posix()
            data = path.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            match = mapped.get(sha)
            oid = tracked.get(relative)
            if oid and hashlib.new("sha1" if len(oid) == 40 else "sha256",
                                   f"blob {len(data)}\0".encode() + data).hexdigest() == oid:
                match = relative
            if match and (dest := _local(root, match, suffixes)):
                if dest == path or hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
                    spec = {"file": match, "sha256": sha}
                    if expected and sha != expected:
                        spec["changed"] = True
                    return spec
        warnings.append(label)
        return None

    return resolve


def _links(resolve, rid, state, job, previous=None):
    jid = job["id"]
    label = f"{rid}/{jid}/"
    products = job.get("showcase_refs") or []
    # A same-version repair can fill missing slots but must keep verified links
    # from the original export, even if those files are unavailable locally.
    result = dict(previous) if previous else dict(
        run_id=rid, job_id=jid, references={}, outfit=None, showcase_refs=[],
        expected_outfit=bool(job.get("outfit_id") or job.get("outfit_path")), expected_showcase=len(products),
    )
    refs = dict(result.get("references") or {})
    locked = {r["slot"]: r for r in state.get("locked_refs") or []}
    for slot in ("protagonist", "storefront", "lobby", "reference_audio"):
        if refs.get(slot):
            continue
        entry = locked.get(slot, {})
        src = entry.get("path") or entry.get("original_path") or (state.get("references") or {}).get(slot)
        if src and (spec := resolve(src, label + slot, entry.get("sha256"), slot == "reference_audio")):
            refs[slot] = spec
    if refs:
        result["references"] = refs
    if not result.get("outfit") and job.get("outfit_path"):
        if outfit := resolve(job["outfit_path"], label + "outfit"):
            result["outfit"] = outfit
    prior = result.get("showcase_refs") or []
    if len(prior) >= len(products) or result.get("expected_showcase", len(products)) != len(products):
        return result
    links = []
    for i, product in enumerate(products, 1):
        spec = resolve(product.get("path"), label + f"showcase_{i}", product.get("sha256"))
        if spec:
            links.append(dict(spec, id=_clean(product.get("id")), title=_clean(product.get("title"))))
    if len(links) > len(prior) and all(item in links for item in prior):
        result["showcase_refs"] = links
    return result


def _backfill(old, state):
    """Only add newly supported metadata to an otherwise matching snapshot."""
    prior = old["state"]
    jobs = {job["id"]: job for job in prior["jobs"]}
    if jobs.keys() != {job["id"] for job in state["jobs"]}:
        return None
    pairs = [(prior, state, ("free_copy", "free_copy_place", "pronunciation_mode"))]
    for job in state["jobs"]:
        saved = jobs[job["id"]]
        if any(saved.get(k) != job.get(k) for k in (
            "region", "title", "copywriting", "video_prompt", "duration", "skeleton_id", "outfit_id",
        )):
            return None
        pairs.append((saved, job, ("topic_plan", "local_context", "pronunciation_mode")))
    changed = False
    for saved, source, keys in pairs:
        for key in keys:
            if key in source and key in saved and source[key] != saved[key]:
                return None
            if key in source and key not in saved:
                saved[key] = source[key]
                changed = True
    return changed


def _captions(root, rid, raw, job, state, files):
    for key in _SUBTITLES:
        job.pop(key, None)
    source = dict(job)
    for key in ("subtitle_zh_path", "subtitle_en_path"):
        path = _local(root, raw.get(key), {".srt"})
        if path and path.is_relative_to(root / "workspace/fvideo_app/outputs"):
            source[key] = str(path)
    if not job["copywriting"].strip() and "subtitle_zh_path" not in source:
        return
    result = download_subtitles(source, dict(state, outputs_dir=str(root / "workspace/fvideo_app/outputs")))
    if result["timing"] == "estimated":
        job["subtitle_timing_source"] = "estimated"
    for name, key in (
        ("zh.srt", "subtitle_zh_path"), ("en.srt", "subtitle_en_path"), ("subtitles.ass", "subtitle_ass_path"),
    ):
        if name in result["files"]:
            body = _clean(result["files"][name]).encode()
            version = hashlib.sha256(body).hexdigest()[:16]
            relative = f"subtitles/by_task/{rid}/{job['id']}_{version}_{name}"
            files[relative] = body
            job[key] = relative


def _publish(archive, before, files):
    archive.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=archive, prefix=".studio-export-") as tmp:
        for name, data in files.items():
            existing = _read(archive / name)
            if name not in before and existing and existing != data:
                raise ValueError("字幕文件内容冲突")
            pending = Path(tmp) / name
            pending.parent.mkdir(parents=True, exist_ok=True)
            pending.write_bytes(data)
        if any(_read(archive / name) != data for name, data in before.items()):
            raise RuntimeError("导出过程中历史归档已更新，请重新运行")
        # Newly versioned sidecars cannot change the prior snapshot.
        restore = Path(tmp) / "prior-assets"
        if (archive / ASSETS).exists():
            restore.write_bytes(before[ASSETS])
        for name in files:
            target = archive / name
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(Path(tmp) / name, target)
            except OSError:
                if name == SYNC:
                    if restore.exists():
                        os.replace(restore, archive / ASSETS)
                    else:
                        (archive / ASSETS).unlink(missing_ok=True)
                raise


def export_history(db: Path, archive: Path, *, root: Path = ROOT, write: bool = False) -> dict:
    root, archive = root.resolve(), archive.absolute()
    before = {name: _read(archive / name) for name in (SYNC, ASSETS)}
    tasks = _index(before[SYNC], ("run_id",))
    links = _index(before[ASSETS], ("run_id", "job_id"))
    files, resolver = {}, None
    report = dict(inserted=0, updated=0, skipped=0, subtitles=0, missing_assets=[], write=write)

    def resolve(*args):
        nonlocal resolver
        if resolver is None:
            resolver = _asset_resolver(root, archive, report["missing_assets"])
        return resolver(*args)

    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        for rec in conn.execute("""
            SELECT run_id, workflow_ver, status, created_at, updated_at, state_json
            FROM runs WHERE workflow='shihuaji' ORDER BY created_at, run_id
        """):
            row = dict(rec)
            raw = json.loads(row.pop("state_json"))
            jobs = raw.get("jobs") or []
            if (raw.get("history_imported") or not jobs or raw.get("hidden_from_tasks")
                    or rec["status"] not in {"DONE", "CANCELLED", "ESCALATED"}
                    or raw.get("batch_status") == "running"
                    or any(j.get("history_imported") or j.get("status") in
                           {"pending", "running", "queued", "drafting", "polling"} for j in jobs)):
                report["skipped"] += 1
                continue
            rid = row["run_id"]
            old = json.loads(tasks[rid,]) if (rid,) in tasks else None
            previous_stamp = _time(old.get("updated_at") or old["created_at"]) if old else None
            if old and (_time(row["updated_at"]) < previous_stamp
                        or _time(row["created_at"]) != _time(old["created_at"])
                        or not {j["id"] for j in old["state"]["jobs"]} <= {j["id"] for j in jobs}):
                report["skipped"] += 1
                continue
            state = _clean(_batch(dict(row, state=raw), archive)[-1])
            for key in ("history_imported", "history_run_status", "history_status", "outputs_dir", "provenance"):
                state.pop(key, None)
            state["history_origin"] = old["state"].get("history_origin", "studio") if old else "studio"
            if old and _time(row["updated_at"]) == previous_stamp:
                changed = _backfill(old, state)
                if changed is None:
                    report["skipped"] += 1
                    continue
                if changed:
                    tasks[rid,] = _line(old)
                for source in jobs:
                    key = (rid, source["id"])
                    prior = json.loads(links[key]) if key in links else None
                    repaired = _links(resolve, rid, raw, source, previous=prior)
                    if repaired != prior and (prior or repaired["references"] or repaired["outfit"]
                                               or repaired["expected_outfit"] or repaired["expected_showcase"]):
                        links[key] = _line(repaired)
                        changed = True
                report["updated" if changed else "skipped"] += 1
                continue
            for source, job in zip(jobs, state["jobs"], strict=True):
                job.pop("history_imported", None)
                job.pop("history_status", None)
                _captions(root, rid, source, job, state, files)
                links[rid, job["id"]] = _line(_links(resolve, rid, raw, source))
            tasks[rid,] = _line(dict(row, state=state))
            report["updated" if old else "inserted"] += 1
    report["subtitles"] = len(files)
    if write and (report["inserted"] or report["updated"]):
        for name, records in ((ASSETS, links), (SYNC, tasks)):
            files[name] = b"".join(line if line.endswith(b"\n") else line + b"\n" for line in records.values())
        _publish(archive, before, files)
    return report


def main():
    parser = argparse.ArgumentParser(description="增量整理本机历史和字幕，默认仅预览。不会提交或推送。")
    parser.add_argument("--db", type=Path, default=ROOT / "data/platform.db")
    parser.add_argument("--archive", type=Path, default=ROOT / "archive/fvideo_history")
    parser.add_argument("--write", action="store_true", help="将增量写入本机归档")
    args = parser.parse_args()
    report = export_history(args.db, args.archive, write=args.write)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["missing_assets"]:
        print("以上缺失、外部或未跟踪的素材须另行同步。", file=sys.stderr)


if __name__ == "__main__":
    main()
