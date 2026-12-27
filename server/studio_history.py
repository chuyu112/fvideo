"""Import the checked-out Studio history as inert, read-only batches."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

from kernel.models import RunStatus
from kernel.store import StateStore

logger = logging.getLogger(__name__)
_PROJECT = Path(__file__).resolve().parents[1]
_SUBTITLES = {"subtitle_zh_path": ".srt", "subtitle_en_path": ".srt", "subtitle_ass_path": ".ass"}
_STATE_TEXT = """
batch_name template_id model_id llm_model llm_display reasoning_effort video_provider ratio resolution
brand_brief wardrobe_mode skeleton_mode task_role_mode history_origin provenance free_copy_place pronunciation_mode
"""
_JOB_TEXT = """
region title hook copywriting video_prompt english_copywriting social_copy detail error adk_stage quality_notes
template_id outfit_id outfit_name skeleton_id skeleton_name skeleton_short_tag skeleton_family
ad_format ad_format_name act2_proof_id act2_proof_name act2_proof_family pivot_device focus_category
role_mode narrative_mode opening_shot_id opening_shot_name topic_summary guest_copy pivot_line
spokesperson_copy cta_keyword market_fit_note subtitle_timing_source credits_source credits_discount_source
pronunciation_mode
"""
_PLANNING_TEXT = {
    "local_context": ("place", "region_id", "date", "season", "timezone", "time"),
    "topic_plan": ("subject", "audience", "reason", "reply", "reference_id", "reference"),
}
# Only descriptive planning metadata can cross the archive boundary.
_PRIVATE_KEY = re.compile(
    r"path|file|url|uri|folder|directory|token|password|credential|api_?key|secret|auth|cookie|"
    r"command|script_path|provider|upload|checkpoint|session|budget|work_dir|outputs_dir|references|refs", re.I,
)


@dataclass
class _Snapshot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    stamp: tuple | None = None
    subtitles: dict[tuple[str, str], dict] = field(default_factory=dict)
    error: str | None = None


_snapshots: WeakKeyDictionary[StateStore, _Snapshot] = WeakKeyDictionary()


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}", value):
        raise ValueError("invalid Studio identifier")
    return value


def _time(text: str) -> datetime:
    stamp = datetime.fromisoformat(text)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _metadata(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _metadata(v) for k, v in value.items() if not _PRIVATE_KEY.search(k)}
    if isinstance(value, list):
        return [_metadata(item) for item in value]
    if isinstance(value, str) and re.match(r"^\s*(?:[a-z]+://|[A-Za-z]:[\\/]|[/~\\]|\.\.?/)", value, re.I):
        return ""
    return value


def _fields(
    source: dict, *, text: str, integers: str, flags: str, objects: str, numbers: str,
) -> dict:
    result = {}
    for keys, allowed in (
        (text, (str,)), (integers, (int,)), (flags, (bool,)), (objects, (dict,)), (numbers, (float, int)),
    ):
        for key in keys.split():
            value = source.get(key)
            if value is None:
                continue
            if type(value) not in allowed:
                raise ValueError(f"invalid Studio field {key}")
            if isinstance(value, int) and not -(2**63) <= value < 2**63:
                raise ValueError("integer out of range")
            result[key] = _metadata(value) if isinstance(value, dict) else value
    if result.get("pronunciation_mode") not in ("off", "terms", "full"):
        result.pop("pronunciation_mode", None)
    return result


def _sidecars(root: Path, job: dict) -> dict:
    paths = {}
    for key, suffix in _SUBTITLES.items():
        value = job.get(key)
        if not isinstance(value, str) or not value or "\\" in value:
            continue
        rel = Path(value)
        if rel.parts[:1] != ("subtitles",) or ".." in rel.parts or rel.suffix.lower() != suffix:
            continue
        candidate = root / rel
        try:
            if candidate.resolve(strict=True) != candidate or not candidate.is_file():
                continue
            if 0 < candidate.stat().st_size <= 2_000_000:
                paths[key] = str(candidate)
        except (OSError, RuntimeError, ValueError):
            continue
    return paths


def _job(raw: dict, root: Path, index: int, state: dict) -> dict:
    job = _fields(
        raw, text=_JOB_TEXT, integers="index variant duration progress sort", flags="cached is_three_ref",
        objects="skeleton_snapshot creative_brief opening_shot showroom_beat storyboard_timeline stage_timings",
        numbers="copy_elapsed_sec credits_used credits_discount cost_cny credits_reference_seconds",
    )
    for key, fields in _PLANNING_TEXT.items():
        source = raw.get(key)
        if not isinstance(source, dict):
            continue
        plan = {k: source[k] for k in fields if isinstance(source.get(k), str)}
        if key == "topic_plan" and isinstance(source.get("alternatives"), list):
            plan["alternatives"] = [v for v in source["alternatives"] if isinstance(v, str)]
        if plan:
            job[key] = _metadata(plan)
    status = raw.get("status") or "done"
    job.update(
        id=_identifier(raw["id"]), history_imported=True, history_status=status,
        status=status if status in {"done", "planned", "failed", "partial", "escalated", "cancelled"} else "failed",
    )
    job.setdefault("index", index)
    job.setdefault("variant", 1)
    job.setdefault("region", next(iter(state["regions"]), ""))
    job.setdefault("progress", 100 if job["status"] == "done" else 0)
    job.setdefault("cached", False)
    for key in ("title", "hook", "copywriting", "video_prompt", "detail"):
        job.setdefault(key, "")
    job.update(_sidecars(root, raw))
    return job


def _batch(row: dict, root: Path) -> tuple[str, str, str, str, dict]:
    run_id = _identifier(row["run_id"])
    version = _identifier(row.get("workflow_ver") or "v1")
    created = row["created_at"]
    updated = row.get("updated_at") or created
    datetime.fromisoformat(created)
    datetime.fromisoformat(updated)
    raw = row["state"]
    if not isinstance(raw.get("jobs"), list) or not raw["jobs"]:
        raise ValueError("a Studio batch must contain jobs")
    state = _fields(
        raw, text=_STATE_TEXT, numbers="plan_elapsed_sec",
        integers=("task_index task_variant duration min_duration count concurrency "
                  "variants_per_region host_share_tenths"),
        flags=("auto_duration enable_sound enable_portrait_check normalize_loudness free_copy "
               "two_stage_copy direct_load_taiwan_template"),
        objects="task_skeleton task_opening_shot task_showroom_beat",
    )
    if "free_copy_place" in state:
        state["free_copy_place"] = _metadata(state["free_copy_place"])
    regions = raw.get("regions") or []
    if not isinstance(regions, list) or not all(isinstance(v, str) for v in regions):
        raise ValueError("invalid regions")
    original = raw.get("batch_status") or "done"
    state.update(
        history_imported=True, created_at=created, regions=regions, history_status=original,
        history_run_status=str(row.get("status") or RunStatus.DONE.value),
        batch_status=original if original in {"done", "planned", "partial", "failed"} else "failed",
        outputs_dir=str(root / "subtitles"),
    )
    jobs = [_job(job, root, i, state) for i, job in enumerate(raw["jobs"], 1)]
    if len({job["id"] for job in jobs}) != len(jobs):
        raise ValueError("duplicate job id")
    state["jobs"] = jobs
    if not regions:
        state["regions"] = list(dict.fromkeys(job["region"] for job in jobs if job["region"]))
    return run_id, version, created, updated, state


def _read_archive(path: Path) -> tuple[list[tuple], dict]:
    rows, subtitles, seen = [], {}, set()
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                rid, version, created, updated, state = _batch(json.loads(line), path.parent)
                if rid in seen:
                    raise ValueError("duplicate run id")
                seen.add(rid)
                encoded = json.dumps(state, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
                rows.append((rid, version, created, updated, encoded))
                for job in state["jobs"]:
                    if any(key in job for key in _SUBTITLES):
                        subtitles[rid, job["id"]] = {
                            key: job[key] for key in (
                                *_SUBTITLES, "subtitle_timing_source", "copywriting", "english_copywriting",
                                "video_prompt", "duration", "region",
                            ) if key in job
                        }
                        fallback = subtitles[rid, job["id"]]
                        fallback.setdefault("duration", state.get("duration"))
                        fallback.update(outputs_dir=state["outputs_dir"], ratio=state.get("ratio", "9:16"))
            except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
                raise ValueError(f"历史归档第 {line_no} 行格式错误") from exc
    return rows, subtitles


def _digest(encoded: str) -> str:
    return hashlib.sha256(encoded.encode()).hexdigest()


async def _merge(store: StateStore, rows: list[tuple]) -> dict:
    counts = dict(inserted=0, updated=0, unchanged=0, local=0)
    # Track ownership independently of the state flag. Even a local row carrying a
    # similarly named flag, or edited since import, must not be overwritten.
    async with store._write_lock, store._connect() as db:
        await db.execute("PRAGMA busy_timeout = 1000")
        await db.execute("BEGIN IMMEDIATE")
        try:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS studio_history_imports (
                    run_id TEXT PRIMARY KEY, state_sha256 TEXT NOT NULL
                )
            """)
            cursor = await db.execute("""
                SELECT r.run_id, r.workflow_ver, r.created_at, r.updated_at, r.state_json,
                       CASE WHEN r.workflow='shihuaji' AND r.status=? AND r.current_node IS NULL
                            THEN h.state_sha256 END
                FROM runs r LEFT JOIN studio_history_imports h USING (run_id)
                WHERE r.run_id IN (SELECT value FROM json_each(?))
            """, (RunStatus.DONE.value, json.dumps([row[0] for row in rows])))
            present = {row[0]: row for row in await cursor.fetchall()}
            changes = []
            for row in rows:
                old = present.get(row[0])
                if old is None:
                    counts["inserted"] += 1
                elif (not old[-1] or old[-1] != _digest(old[4])
                      or _time(old[2]) != _time(row[2]) or _time(old[3]) > _time(row[3])):
                    counts["local"] += 1
                    continue
                elif old[:-1] == row:
                    counts["unchanged"] += 1
                    continue
                else:
                    counts["updated"] += 1
                changes.append(row)
            if changes:
                await db.executemany("""
                    INSERT INTO runs (run_id, workflow_ver, created_at, updated_at, state_json, workflow, status)
                    VALUES (?, ?, ?, ?, ?, 'shihuaji', ?)
                    ON CONFLICT(run_id) DO UPDATE SET workflow_ver=excluded.workflow_ver,
                        created_at=excluded.created_at, updated_at=excluded.updated_at, state_json=excluded.state_json
                """, [(*row, RunStatus.DONE.value) for row in changes])
                await db.executemany("""
                    INSERT OR REPLACE INTO studio_history_imports (run_id, state_sha256) VALUES (?, ?)
                """, [(row[0], _digest(row[4])) for row in changes])
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return counts


def _stat(path: Path) -> tuple:
    info = path.stat()
    return path, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


async def _sync(store: StateStore, archive_root: Path | None, *, if_changed: bool) -> dict:
    result = dict(inserted=0, updated=0, unchanged=0, local=0, skipped=True, error=None)
    if not isinstance(store, StateStore):
        return result
    default = archive_root is None
    if default:
        if Path(store.db_path).resolve() != _PROJECT / "data/platform.db":
            return result
        archive_root = _PROJECT / "archive/fvideo_history"
    snapshot = _snapshots.setdefault(store, _Snapshot())
    async with snapshot.lock:
        stamp = None
        try:
            root = Path(archive_root) if default else Path(archive_root).resolve()
            path = root / "studio_sync.jsonl"
            if not path.is_file():
                snapshot.stamp = None
                snapshot.subtitles.clear()
                return result
            if path.resolve(strict=True) != path:
                raise ValueError("历史归档路径无效")
            stamp = _stat(path)
            if if_changed and snapshot.stamp == stamp:
                result["error"] = snapshot.error
                return result
            # During a checkout the manifest can land before its sidecars. Try
            # again on the next poll without caching the temporary partial tree.
            checkout = _PROJECT / ".git/index.lock"
            if default and checkout.exists():
                return result
            rows, subtitles = await asyncio.to_thread(_read_archive, path)
            if default and checkout.exists():
                return result
            if stamp != _stat(path):
                raise OSError("archive changed during read")
            result.update(await _merge(store, rows), skipped=False)
            snapshot.stamp, snapshot.subtitles, snapshot.error = stamp, subtitles, None
        except Exception as exc:
            result["error"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            logger.warning("Studio 历史同步失败，保留本机数据：%s", result["error"])
            if isinstance(exc, ValueError) and stamp is not None:
                snapshot.stamp, snapshot.error = stamp, result["error"]
    return result


async def sync_studio_history(store: StateStore, archive_root: Path | None = None) -> dict:
    """Merge the repository snapshot on startup. Other databases require explicit opt-in."""
    return await _sync(store, archive_root, if_changed=False)


async def sync_studio_history_if_changed(store: StateStore, archive_root: Path | None = None) -> dict:
    """Refresh a running Studio on the first list request after a pull."""
    return await _sync(store, archive_root, if_changed=True)


def history_subtitle_fallback(store: StateStore, run_id: str, job_id: str) -> dict:
    """The caller must compare the saved script and duration before using these tracks."""
    snapshot = _snapshots.get(store) if isinstance(store, StateStore) else None
    if snapshot is None:
        return {}
    return dict(snapshot.subtitles.get((run_id, job_id), {}))
