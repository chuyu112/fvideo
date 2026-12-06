from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import aiosqlite

from copy_brain.config import CopyBrainConfig
from copy_brain.models import (
    AttributionScore,
    CopyMetricsInput,
    CopyRecord,
    EvolutionProposal,
    ProposalStatus,
    ReferenceBundle,
    ReferenceStatus,
    ViralPatternCard,
)
from kernel.models import utc_now

COPY_BRAIN_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS cb_reference_videos (
    file_hash       TEXT PRIMARY KEY,
    source_type     TEXT NOT NULL,
    source_uri      TEXT NOT NULL,
    region_hint     TEXT NOT NULL DEFAULT '',
    duration_sec    REAL,
    bundle_json     TEXT NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL,
    error_message   TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cb_ref_status ON cb_reference_videos(status, region_hint);

CREATE TABLE IF NOT EXISTS cb_viral_patterns (
    pattern_id                  TEXT PRIMARY KEY,
    file_hash                   TEXT NOT NULL,
    region_hint                 TEXT NOT NULL DEFAULT '',
    content_format              TEXT NOT NULL,
    duration_bucket             TEXT NOT NULL,
    attention_mechanism         TEXT NOT NULL,
    narrative_tactic            TEXT NOT NULL,
    trust_threshold_device      TEXT NOT NULL,
    inquiry_trigger             TEXT NOT NULL,
    has_comment_section         INTEGER NOT NULL DEFAULT 0,
    comment_proof_grade         TEXT NOT NULL DEFAULT 'NONE',
    unique_inquirer_count       INTEGER NOT NULL DEFAULT 0,
    comment_to_like_ratio       REAL NOT NULL DEFAULT 0.0,
    comment_geo_signals_json    TEXT NOT NULL DEFAULT '[]',
    comment_voc_questions_json    TEXT NOT NULL DEFAULT '[]',
    comment_cta_compliance      TEXT NOT NULL DEFAULT '',
    abstract_principles_json    TEXT NOT NULL DEFAULT '[]',
    times_used                  INTEGER NOT NULL DEFAULT 0,
    avg_lead_score              REAL NOT NULL DEFAULT 0.0,
    created_at                  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cb_patterns_region_grade
    ON cb_viral_patterns(region_hint, comment_proof_grade, created_at DESC);

CREATE TABLE IF NOT EXISTS cb_copies (
    copy_id                 TEXT PRIMARY KEY,
    region                  TEXT NOT NULL,
    platform_target         TEXT NOT NULL,
    goal                    TEXT NOT NULL DEFAULT 'lead_acquisition',
    content_format          TEXT NOT NULL DEFAULT 'freeform',
    title                   TEXT NOT NULL,
    copywriting             TEXT NOT NULL,
    structure_beats_json    TEXT NOT NULL DEFAULT '[]',
    duration_sec            REAL NOT NULL DEFAULT 30.0,
    hypothesis              TEXT NOT NULL,
    explore_mode            INTEGER NOT NULL DEFAULT 0,
    lineage_json            TEXT NOT NULL DEFAULT '{}',
    fvideo_run_id           TEXT,
    fvideo_job_id           TEXT,
    created_at              TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cb_copies_region ON cb_copies(region, created_at DESC);

CREATE TABLE IF NOT EXISTS cb_metrics (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    copy_id             TEXT NOT NULL,
    platform            TEXT NOT NULL,
    region              TEXT NOT NULL,
    published_at        TEXT,
    recorded_at         TEXT NOT NULL,
    leads               INTEGER,
    qualified_comments  INTEGER NOT NULL DEFAULT 0,
    views               INTEGER NOT NULL DEFAULT 0,
    watch_3s_rate       REAL NOT NULL DEFAULT 0.0,
    completion_rate     REAL NOT NULL DEFAULT 0.0,
    avg_watch_sec       REAL NOT NULL DEFAULT 0.0,
    likes               INTEGER NOT NULL DEFAULT 0,
    comments            INTEGER NOT NULL DEFAULT 0,
    saves               INTEGER NOT NULL DEFAULT 0,
    shares              INTEGER NOT NULL DEFAULT 0,
    source              TEXT NOT NULL DEFAULT 'ui',
    raw_json            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_cb_metrics_copy ON cb_metrics(copy_id, id DESC);

CREATE TABLE IF NOT EXISTS cb_attribution_scores (
    copy_id                 TEXT PRIMARY KEY,
    cohort_key              TEXT NOT NULL,
    lead_efficiency_score   REAL NOT NULL,
    traffic_scale_score     REAL NOT NULL,
    engagement_fuel_score   REAL NOT NULL,
    composite_score         REAL NOT NULL,
    archetype_flag          TEXT NOT NULL,
    leads_per_1k_views      REAL NOT NULL DEFAULT 0.0,
    sample_size             INTEGER NOT NULL DEFAULT 1,
    computed_at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cb_attr_score ON cb_attribution_scores(composite_score DESC);

CREATE TABLE IF NOT EXISTS cb_evolution_proposals (
    proposal_id                     TEXT PRIMARY KEY,
    mode_at_creation                TEXT NOT NULL,
    status                          TEXT NOT NULL,
    playbook_version_before         TEXT NOT NULL,
    playbook_version_after          TEXT NOT NULL,
    evidence_summary                TEXT NOT NULL,
    playbook_diff_md                TEXT NOT NULL,
    proposed_playbook_md            TEXT NOT NULL DEFAULT '',
    weight_changes_json             TEXT NOT NULL DEFAULT '{}',
    new_skeleton_candidates_json    TEXT NOT NULL DEFAULT '[]',
    decision_note                   TEXT NOT NULL DEFAULT '',
    created_at                      TEXT NOT NULL,
    decided_at                      TEXT
);
"""

_VERSION_RE = re.compile(r"^v(\d{4})\.md$")


class CopyBrainStore:
    """Async SQLite-WAL store for the 6 CopyBrain tables and versioned PLAYBOOK.md."""

    def __init__(self, config: CopyBrainConfig | None = None) -> None:
        self.config = config or CopyBrainConfig()
        self.db_path = Path(self.config.db_path)
        self._write_lock = asyncio.Lock()

    async def init(self) -> None:
        self.config.ensure_dirs()
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(COPY_BRAIN_SCHEMA_SQL)
            cur = await db.execute("PRAGMA table_info(cb_evolution_proposals)")
            cols = {row[1] for row in await cur.fetchall()}
            if "proposed_playbook_md" not in cols:
                await db.execute(
                    "ALTER TABLE cb_evolution_proposals ADD COLUMN proposed_playbook_md TEXT NOT NULL DEFAULT ''"
                )
            if "decision_note" not in cols:
                await db.execute(
                    "ALTER TABLE cb_evolution_proposals ADD COLUMN decision_note TEXT NOT NULL DEFAULT ''"
                )
            await db.commit()

    # -------------------------------------------------------------------------
    # Reference Videos
    # -------------------------------------------------------------------------
    async def get_reference_video(self, file_hash: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM cb_reference_videos WHERE file_hash = ?",
                (file_hash,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            rec = dict(row)
            rec["bundle"] = json.loads(rec.pop("bundle_json") or "{}")
            return rec

    async def upsert_reference_video(
        self,
        bundle: ReferenceBundle,
        status: ReferenceStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        now = utc_now()
        bundle_json = json.dumps(bundle.model_dump(mode="json"), ensure_ascii=False)
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO cb_reference_videos (
                    file_hash, source_type, source_uri, region_hint, duration_sec,
                    bundle_json, status, error_message, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_hash) DO UPDATE SET
                    source_type = excluded.source_type,
                    source_uri = excluded.source_uri,
                    region_hint = excluded.region_hint,
                    duration_sec = COALESCE(excluded.duration_sec, cb_reference_videos.duration_sec),
                    bundle_json = excluded.bundle_json,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    updated_at = excluded.updated_at
                """,
                (
                    bundle.file_hash,
                    bundle.source_type,
                    bundle.source_uri,
                    bundle.region_hint,
                    bundle.duration_sec,
                    bundle_json,
                    status,
                    error_message,
                    now,
                    now,
                ),
            )
            await db.commit()

    async def list_reference_videos(self, *, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if status:
                cur = await db.execute(
                    "SELECT * FROM cb_reference_videos WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM cb_reference_videos ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                rec = dict(r)
                rec["bundle"] = json.loads(rec.pop("bundle_json") or "{}")
                out.append(rec)
            return out

    # -------------------------------------------------------------------------
    # Viral Pattern Cards
    # -------------------------------------------------------------------------
    @staticmethod
    def _row_to_pattern(row: aiosqlite.Row) -> ViralPatternCard:
        return ViralPatternCard(
            pattern_id=row["pattern_id"],
            file_hash=row["file_hash"],
            region_hint=row["region_hint"],
            content_format=row["content_format"],
            duration_bucket=row["duration_bucket"],
            attention_mechanism=row["attention_mechanism"],
            narrative_tactic=row["narrative_tactic"],
            trust_threshold_device=row["trust_threshold_device"],
            inquiry_trigger=row["inquiry_trigger"],
            has_comment_section=bool(row["has_comment_section"]),
            comment_proof_grade=row["comment_proof_grade"],
            unique_inquirer_count=int(row["unique_inquirer_count"] or 0),
            comment_to_like_ratio=float(row["comment_to_like_ratio"] or 0.0),
            comment_geo_signals=json.loads(row["comment_geo_signals_json"] or "[]"),
            comment_voc_questions=json.loads(row["comment_voc_questions_json"] or "[]"),
            comment_cta_compliance=row["comment_cta_compliance"] or "",
            abstract_principles=json.loads(row["abstract_principles_json"] or "[]"),
            times_used=int(row["times_used"] or 0),
            avg_lead_score=float(row["avg_lead_score"] or 0.0),
            created_at=row["created_at"],
        )

    async def save_viral_pattern(self, card: ViralPatternCard) -> None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO cb_viral_patterns (
                    pattern_id, file_hash, region_hint, content_format, duration_bucket,
                    attention_mechanism, narrative_tactic, trust_threshold_device, inquiry_trigger,
                    has_comment_section, comment_proof_grade, unique_inquirer_count,
                    comment_to_like_ratio, comment_geo_signals_json, comment_voc_questions_json,
                    comment_cta_compliance, abstract_principles_json, times_used,
                    avg_lead_score, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pattern_id) DO UPDATE SET
                    content_format = excluded.content_format,
                    duration_bucket = excluded.duration_bucket,
                    attention_mechanism = excluded.attention_mechanism,
                    narrative_tactic = excluded.narrative_tactic,
                    trust_threshold_device = excluded.trust_threshold_device,
                    inquiry_trigger = excluded.inquiry_trigger,
                    has_comment_section = excluded.has_comment_section,
                    comment_proof_grade = excluded.comment_proof_grade,
                    unique_inquirer_count = excluded.unique_inquirer_count,
                    comment_to_like_ratio = excluded.comment_to_like_ratio,
                    comment_geo_signals_json = excluded.comment_geo_signals_json,
                    comment_voc_questions_json = excluded.comment_voc_questions_json,
                    comment_cta_compliance = excluded.comment_cta_compliance,
                    abstract_principles_json = excluded.abstract_principles_json
                """,
                (
                    card.pattern_id,
                    card.file_hash,
                    card.region_hint,
                    card.content_format,
                    card.duration_bucket,
                    card.attention_mechanism,
                    card.narrative_tactic,
                    card.trust_threshold_device,
                    card.inquiry_trigger,
                    1 if card.has_comment_section else 0,
                    card.comment_proof_grade,
                    card.unique_inquirer_count,
                    card.comment_to_like_ratio,
                    json.dumps(card.comment_geo_signals, ensure_ascii=False),
                    json.dumps(card.comment_voc_questions, ensure_ascii=False),
                    card.comment_cta_compliance,
                    json.dumps(card.abstract_principles, ensure_ascii=False),
                    card.times_used,
                    card.avg_lead_score,
                    card.created_at,
                ),
            )
            await db.commit()

    async def get_viral_pattern_by_hash(self, file_hash: str) -> ViralPatternCard | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM cb_viral_patterns WHERE file_hash = ? ORDER BY created_at DESC LIMIT 1",
                (file_hash,),
            )
            row = await cur.fetchone()
            return self._row_to_pattern(row) if row else None

    async def list_viral_patterns(
        self,
        *,
        region: str | None = None,
        grade: str | None = None,
        limit: int = 100,
    ) -> list[ViralPatternCard]:
        clauses: list[str] = []
        params: list[Any] = []
        if region:
            clauses.append("region_hint = ?")
            params.append(region)
        if grade:
            clauses.append("comment_proof_grade = ?")
            params.append(grade.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM cb_viral_patterns
            {where}
            ORDER BY CASE comment_proof_grade
                WHEN 'S' THEN 1 WHEN 'A' THEN 2 WHEN 'B' THEN 3 WHEN 'C' THEN 4 ELSE 5 END,
                created_at DESC
            LIMIT ?
        """
        params.append(limit)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, tuple(params))
            rows = await cur.fetchall()
            return [self._row_to_pattern(r) for r in rows]

    async def increment_pattern_usage(self, pattern_ids: Iterable[str]) -> int:
        unique_ids = list(dict.fromkeys(str(pid).strip() for pid in pattern_ids if str(pid).strip()))
        if not unique_ids:
            return 0
        placeholders = ", ".join("?" for _ in unique_ids)
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                f"UPDATE cb_viral_patterns SET times_used = times_used + 1 WHERE pattern_id IN ({placeholders})",
                tuple(unique_ids),
            )
            await db.commit()
            return int(cur.rowcount or 0)

    # -------------------------------------------------------------------------
    # Copies
    # -------------------------------------------------------------------------
    @staticmethod
    def _row_to_copy(row: aiosqlite.Row) -> CopyRecord:
        return CopyRecord(
            copy_id=row["copy_id"],
            region=row["region"],
            platform_target=row["platform_target"],
            goal=row["goal"],
            content_format=row["content_format"],
            title=row["title"],
            copywriting=row["copywriting"],
            structure_beats=json.loads(row["structure_beats_json"] or "[]"),
            duration_sec=float(row["duration_sec"] or 30.0),
            hypothesis=row["hypothesis"],
            explore_mode=bool(row["explore_mode"]),
            lineage=json.loads(row["lineage_json"] or "{}"),
            fvideo_run_id=row["fvideo_run_id"],
            fvideo_job_id=row["fvideo_job_id"],
            created_at=row["created_at"],
        )

    async def save_copy(self, record: CopyRecord) -> str:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO cb_copies (
                    copy_id, region, platform_target, goal, content_format, title,
                    copywriting, structure_beats_json, duration_sec, hypothesis,
                    explore_mode, lineage_json, fvideo_run_id, fvideo_job_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(copy_id) DO UPDATE SET
                    region = excluded.region,
                    platform_target = excluded.platform_target,
                    goal = excluded.goal,
                    content_format = excluded.content_format,
                    title = excluded.title,
                    copywriting = excluded.copywriting,
                    structure_beats_json = excluded.structure_beats_json,
                    duration_sec = excluded.duration_sec,
                    hypothesis = excluded.hypothesis,
                    explore_mode = excluded.explore_mode,
                    lineage_json = excluded.lineage_json,
                    fvideo_run_id = excluded.fvideo_run_id,
                    fvideo_job_id = excluded.fvideo_job_id
                """,
                (
                    record.copy_id,
                    record.region,
                    record.platform_target,
                    record.goal,
                    record.content_format,
                    record.title,
                    record.copywriting,
                    json.dumps(record.structure_beats, ensure_ascii=False),
                    record.duration_sec,
                    record.hypothesis,
                    1 if record.explore_mode else 0,
                    json.dumps(record.lineage, ensure_ascii=False),
                    record.fvideo_run_id,
                    record.fvideo_job_id,
                    record.created_at,
                ),
            )
            await db.commit()
        return record.copy_id

    async def get_copy(self, copy_id: str) -> CopyRecord | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM cb_copies WHERE copy_id = ?", (copy_id,))
            row = await cur.fetchone()
            return self._row_to_copy(row) if row else None

    async def list_copies(self, *, region: str | None = None, limit: int = 100) -> list[CopyRecord]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if region:
                cur = await db.execute(
                    "SELECT * FROM cb_copies WHERE region = ? ORDER BY created_at DESC LIMIT ?",
                    (region, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM cb_copies ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
            return [self._row_to_copy(r) for r in rows]

    # -------------------------------------------------------------------------
    # Metrics & Attribution Scores
    # -------------------------------------------------------------------------
    async def add_metrics(self, metrics: CopyMetricsInput) -> int:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """
                INSERT INTO cb_metrics (
                    copy_id, platform, region, published_at, recorded_at, leads,
                    qualified_comments, views, watch_3s_rate, completion_rate,
                    avg_watch_sec, likes, comments, saves, shares, source, raw_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    metrics.copy_id,
                    metrics.platform,
                    metrics.region,
                    metrics.published_at,
                    metrics.recorded_at,
                    metrics.leads,
                    metrics.qualified_comments,
                    metrics.views,
                    metrics.watch_3s_rate,
                    metrics.completion_rate,
                    metrics.avg_watch_sec,
                    metrics.likes,
                    metrics.comments,
                    metrics.saves,
                    metrics.shares,
                    metrics.source,
                    json.dumps(metrics.raw_json, ensure_ascii=False),
                ),
            )
            await db.commit()
            return int(cur.lastrowid or 0)

    async def get_latest_metrics_per_copy(self) -> list[CopyMetricsInput]:
        """Return the latest metric snapshot per copy_id."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT m.* FROM cb_metrics m
                INNER JOIN (
                    SELECT copy_id, MAX(id) AS max_id
                    FROM cb_metrics
                    GROUP BY copy_id
                ) latest ON m.id = latest.max_id
                ORDER BY m.id DESC
                """
            )
            rows = await cur.fetchall()
            return [
                CopyMetricsInput(
                    copy_id=r["copy_id"],
                    platform=r["platform"],
                    region=r["region"],
                    published_at=r["published_at"],
                    recorded_at=r["recorded_at"],
                    leads=r["leads"],
                    qualified_comments=int(r["qualified_comments"] or 0),
                    views=int(r["views"] or 0),
                    watch_3s_rate=float(r["watch_3s_rate"] or 0.0),
                    completion_rate=float(r["completion_rate"] or 0.0),
                    avg_watch_sec=float(r["avg_watch_sec"] or 0.0),
                    likes=int(r["likes"] or 0),
                    comments=int(r["comments"] or 0),
                    saves=int(r["saves"] or 0),
                    shares=int(r["shares"] or 0),
                    source=r["source"],
                    raw_json=json.loads(r["raw_json"] or "{}"),
                )
                for r in rows
            ]

    async def save_attribution_scores(self, scores: list[AttributionScore]) -> None:
        if not scores:
            return
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            for sc in scores:
                await db.execute(
                    """
                    INSERT INTO cb_attribution_scores (
                        copy_id, cohort_key, lead_efficiency_score, traffic_scale_score,
                        engagement_fuel_score, composite_score, archetype_flag,
                        leads_per_1k_views, sample_size, computed_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(copy_id) DO UPDATE SET
                        cohort_key = excluded.cohort_key,
                        lead_efficiency_score = excluded.lead_efficiency_score,
                        traffic_scale_score = excluded.traffic_scale_score,
                        engagement_fuel_score = excluded.engagement_fuel_score,
                        composite_score = excluded.composite_score,
                        archetype_flag = excluded.archetype_flag,
                        leads_per_1k_views = excluded.leads_per_1k_views,
                        sample_size = excluded.sample_size,
                        computed_at = excluded.computed_at
                    """,
                    (
                        sc.copy_id,
                        sc.cohort_key,
                        sc.lead_efficiency_score,
                        sc.traffic_scale_score,
                        sc.engagement_fuel_score,
                        sc.composite_score,
                        sc.archetype_flag,
                        sc.leads_per_1k_views,
                        sc.sample_size,
                        sc.computed_at,
                    ),
                )
            await db.commit()

    async def list_attribution_scores(
        self,
        *,
        cohort_key: str | None = None,
        limit: int = 200,
    ) -> list[AttributionScore]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if cohort_key:
                cur = await db.execute(
                    """
                    SELECT * FROM cb_attribution_scores
                    WHERE cohort_key = ?
                    ORDER BY composite_score DESC
                    LIMIT ?
                    """,
                    (cohort_key, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM cb_attribution_scores ORDER BY composite_score DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
            return [
                AttributionScore(
                    copy_id=r["copy_id"],
                    cohort_key=r["cohort_key"],
                    lead_efficiency_score=float(r["lead_efficiency_score"]),
                    traffic_scale_score=float(r["traffic_scale_score"]),
                    engagement_fuel_score=float(r["engagement_fuel_score"]),
                    composite_score=float(r["composite_score"]),
                    archetype_flag=r["archetype_flag"],
                    leads_per_1k_views=float(r["leads_per_1k_views"] or 0.0),
                    sample_size=int(r["sample_size"] or 1),
                    computed_at=r["computed_at"],
                )
                for r in rows
            ]

    async def list_copies_with_scores(
        self,
        *,
        region: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        copies = await self.list_copies(region=region, limit=limit)
        scores = {s.copy_id: s for s in await self.list_attribution_scores(limit=500)}
        out: list[dict[str, Any]] = []
        for c in copies:
            item = c.model_dump(mode="json")
            sc = scores.get(c.copy_id)
            item["attribution"] = sc.model_dump(mode="json") if sc else None
            out.append(item)
        return out

    async def list_measured_copies_with_scores(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return copies that have at least one recorded metric snapshot, joined with latest metrics & attribution."""
        latest_metrics = {m.copy_id: m for m in await self.get_latest_metrics_per_copy()}
        if not latest_metrics:
            return []
        copies_by_id = {c.copy_id: c for c in await self.list_copies(limit=max(limit * 5, 1000))}
        scores_by_id = {s.copy_id: s for s in await self.list_attribution_scores(limit=max(limit * 5, 1000))}

        items: list[dict[str, Any]] = []
        for copy_id, m in latest_metrics.items():
            copy = copies_by_id.get(copy_id)
            if copy is None:
                continue
            sc = scores_by_id.get(copy_id)
            item = copy.model_dump(mode="json")
            item["metrics"] = m.model_dump(mode="json")
            item["attribution"] = sc.model_dump(mode="json") if sc else None
            items.append(item)

        items.sort(
            key=lambda x: (
                float((x.get("attribution") or {}).get("composite_score") or 0.0),
                str((x.get("metrics") or {}).get("recorded_at") or ""),
            ),
            reverse=True,
        )
        return items[:limit]

    async def count_metrics_since(self, ts: str | None) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            if ts:
                cur = await db.execute(
                    "SELECT COUNT(*) FROM cb_metrics WHERE recorded_at > ?",
                    (ts,),
                )
            else:
                cur = await db.execute("SELECT COUNT(*) FROM cb_metrics")
            row = await cur.fetchone()
            return int(row[0]) if row else 0

    async def get_last_applied_or_created_reflection_ts(self) -> str | None:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """
                SELECT MAX(created_at) FROM cb_evolution_proposals
                WHERE status IN ('PENDING', 'APPROVED', 'APPLIED', 'REJECTED')
                """
            )
            row = await cur.fetchone()
            return str(row[0]) if row and row[0] else None

    # -------------------------------------------------------------------------
    # Evolution Proposals & Counts
    # -------------------------------------------------------------------------
    @staticmethod
    def _row_to_proposal(row: aiosqlite.Row) -> EvolutionProposal:
        keys = set(row.keys())
        return EvolutionProposal(
            proposal_id=row["proposal_id"],
            mode_at_creation=row["mode_at_creation"],
            status=row["status"],
            playbook_version_before=row["playbook_version_before"],
            playbook_version_after=row["playbook_version_after"],
            evidence_summary=row["evidence_summary"],
            playbook_diff_md=row["playbook_diff_md"],
            proposed_playbook_md=row["proposed_playbook_md"] if "proposed_playbook_md" in keys else "",
            weight_changes=json.loads(row["weight_changes_json"] or "{}"),
            new_skeleton_candidates=json.loads(row["new_skeleton_candidates_json"] or "[]"),
            decision_note=row["decision_note"] if "decision_note" in keys else "",
            created_at=row["created_at"],
            decided_at=row["decided_at"],
        )

    async def save_evolution_proposal(self, proposal: EvolutionProposal) -> None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO cb_evolution_proposals (
                    proposal_id, mode_at_creation, status, playbook_version_before,
                    playbook_version_after, evidence_summary, playbook_diff_md,
                    proposed_playbook_md, weight_changes_json, new_skeleton_candidates_json,
                    decision_note, created_at, decided_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(proposal_id) DO UPDATE SET
                    status = excluded.status,
                    playbook_version_after = excluded.playbook_version_after,
                    evidence_summary = excluded.evidence_summary,
                    playbook_diff_md = excluded.playbook_diff_md,
                    proposed_playbook_md = excluded.proposed_playbook_md,
                    weight_changes_json = excluded.weight_changes_json,
                    new_skeleton_candidates_json = excluded.new_skeleton_candidates_json,
                    decision_note = excluded.decision_note,
                    decided_at = excluded.decided_at
                """,
                (
                    proposal.proposal_id,
                    proposal.mode_at_creation,
                    proposal.status,
                    proposal.playbook_version_before,
                    proposal.playbook_version_after,
                    proposal.evidence_summary,
                    proposal.playbook_diff_md,
                    proposal.proposed_playbook_md,
                    json.dumps(proposal.weight_changes, ensure_ascii=False),
                    json.dumps(proposal.new_skeleton_candidates, ensure_ascii=False),
                    proposal.decision_note,
                    proposal.created_at,
                    proposal.decided_at,
                ),
            )
            await db.commit()

    async def get_evolution_proposal(self, proposal_id: str) -> EvolutionProposal | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM cb_evolution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            )
            row = await cur.fetchone()
            return self._row_to_proposal(row) if row else None

    async def list_evolution_proposals(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[EvolutionProposal]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if status:
                cur = await db.execute(
                    "SELECT * FROM cb_evolution_proposals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM cb_evolution_proposals ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
            return [self._row_to_proposal(r) for r in rows]

    async def update_evolution_proposal_status(
        self,
        proposal_id: str,
        status: ProposalStatus,
        *,
        playbook_version_after: str | None = None,
        decided_at: str | None = None,
        decision_note: str | None = None,
    ) -> EvolutionProposal | None:
        async with self._write_lock, aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM cb_evolution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            new_ver_after = (
                playbook_version_after
                if playbook_version_after is not None
                else row["playbook_version_after"]
            )
            new_decided_at = decided_at if decided_at is not None else utc_now()
            new_note = decision_note if decision_note is not None else row["decision_note"]
            await db.execute(
                """
                UPDATE cb_evolution_proposals
                SET status = ?, playbook_version_after = ?, decided_at = ?, decision_note = ?
                WHERE proposal_id = ?
                """,
                (status, new_ver_after, new_decided_at, new_note, proposal_id),
            )
            await db.commit()
            cur2 = await db.execute(
                "SELECT * FROM cb_evolution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            )
            updated = await cur2.fetchone()
            return self._row_to_proposal(updated) if updated else None

    async def get_counts(self) -> dict[str, int]:
        async with aiosqlite.connect(self.db_path) as db:
            tables = {
                "reference_videos": "cb_reference_videos",
                "patterns": "cb_viral_patterns",
                "copies": "cb_copies",
                "metrics": "cb_metrics",
                "attribution_scores": "cb_attribution_scores",
            }
            counts: dict[str, int] = {}
            for key, tbl in tables.items():
                cur = await db.execute(f"SELECT COUNT(*) FROM {tbl}")
                row = await cur.fetchone()
                counts[key] = int(row[0]) if row else 0
            cur = await db.execute(
                "SELECT COUNT(*) FROM cb_evolution_proposals WHERE status = 'PENDING'"
            )
            row = await cur.fetchone()
            counts["pending_proposals"] = int(row[0]) if row else 0
            return counts

    # -------------------------------------------------------------------------
    # Versioned PLAYBOOK.md Management
    # -------------------------------------------------------------------------
    def _version_files(self) -> list[tuple[int, str, Path]]:
        versions_dir = self.config.playbook_versions
        if not versions_dir.exists():
            return []
        found: list[tuple[int, str, Path]] = []
        for p in sorted(versions_dir.iterdir()):
            m = _VERSION_RE.match(p.name)
            if m and p.is_file():
                num = int(m.group(1))
                found.append((num, f"v{num:04d}", p))
        found.sort(key=lambda item: item[0])
        return found

    def _ensure_initial_snapshot(self) -> None:
        self.config.ensure_dirs()
        pb = self.config.playbook_file
        if pb.exists() and not self._version_files():
            v1 = self.config.playbook_versions / "v0001.md"
            v1.write_text(pb.read_text(encoding="utf-8"), encoding="utf-8")

    def read_playbook(self) -> str:
        pb = self.config.playbook_file
        if not pb.exists():
            return ""
        return pb.read_text(encoding="utf-8")

    def current_playbook_version(self) -> str:
        self._ensure_initial_snapshot()
        versions = self._version_files()
        if not versions:
            return "v0000"
        current_text = self.read_playbook()
        for _num, ver, path in reversed(versions):
            if path.read_text(encoding="utf-8") == current_text:
                return ver
        return versions[-1][1]

    def list_playbook_versions(self) -> list[dict[str, Any]]:
        self._ensure_initial_snapshot()
        out: list[dict[str, Any]] = []
        for _num, ver, path in self._version_files():
            text = path.read_text(encoding="utf-8")
            out.append(
                {
                    "version": ver,
                    "path": str(path),
                    "chars": len(text),
                    "mtime": path.stat().st_mtime,
                }
            )
        return out

    def save_playbook_version(self, content: str, *, max_chars: int | None = None) -> str:
        self._ensure_initial_snapshot()
        limit = max_chars if max_chars is not None else self.config.playbook_max_chars
        if len(content) > limit:
            raise ValueError(f"PLAYBOOK.md 超过字符上限 ({len(content)} > {limit})")

        versions = self._version_files()
        next_num = (versions[-1][0] + 1) if versions else 1
        version_tag = f"v{next_num:04d}"
        snap_path = self.config.playbook_versions / f"{version_tag}.md"
        snap_path.write_text(content, encoding="utf-8")
        self.config.playbook_file.write_text(content, encoding="utf-8")
        return version_tag

    def rollback_playbook(self, version: str) -> str:
        self._ensure_initial_snapshot()
        normalized = version.strip().lower()
        if normalized.isdigit():
            normalized = f"v{int(normalized):04d}"
        elif re.fullmatch(r"v\d+", normalized):
            normalized = f"v{int(normalized[1:]):04d}"
        snap_path = self.config.playbook_versions / f"{normalized}.md"
        if not snap_path.exists():
            raise FileNotFoundError(f"Playbook version not found: {version}")
        content = snap_path.read_text(encoding="utf-8")
        self.config.playbook_file.write_text(content, encoding="utf-8")
        return normalized
