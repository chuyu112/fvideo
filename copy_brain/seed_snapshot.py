from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from copy_brain.config import CopyBrainConfig
from copy_brain.models import EvolutionProposal, ReferenceBundle, ViralPatternCard
from copy_brain.store import CopyBrainStore

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SEED_SNAPSHOT_PATH = _REPO_ROOT / "assets_library" / "copy_brain_patterns_seed.json"


async def export_patterns_snapshot(
    store: CopyBrainStore,
    output_path: str | Path = DEFAULT_SEED_SNAPSHOT_PATH,
) -> dict[str, Any]:
    """
    Export all abstracted ViralPatternCards and pending EvolutionProposals from `store`
    into a portable, zero-PII, zero-local-path JSON seed snapshot suitable for Git.
    """
    patterns = await store.list_viral_patterns(limit=2000)
    proposals = await store.list_evolution_proposals(limit=200)

    clean_patterns = [p.model_dump(mode="json") for p in patterns]
    clean_proposals = [pr.model_dump(mode="json") for pr in proposals if pr.status == "PENDING"]

    payload = {
        "version": "1.0",
        "exported_at": datetime.now(UTC).isoformat(),
        "pattern_count": len(clean_patterns),
        "pending_proposal_count": len(clean_proposals),
        "patterns": clean_patterns,
        "pending_proposals": clean_proposals,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out)
    return {
        "output_path": str(out),
        "pattern_count": len(clean_patterns),
        "pending_proposal_count": len(clean_proposals),
    }


async def import_patterns_snapshot_if_empty(
    store: CopyBrainStore,
    snapshot_path: str | Path = DEFAULT_SEED_SNAPSHOT_PATH,
    *,
    force_merge: bool = False,
) -> dict[str, Any]:
    """
    Idempotently hydrate a fresh CopyBrainStore on a new machine from the Git-tracked JSON seed.
    By default only runs when `cb_viral_patterns` is empty (or all entries if `force_merge=True`).
    """
    path = Path(snapshot_path)
    if not path.is_file():
        return {"loaded": False, "reason": "snapshot_not_found", "patterns_inserted": 0, "proposals_inserted": 0}

    counts = await store.get_counts()
    if not force_merge and int(counts.get("patterns", 0)) > 0:
        return {"loaded": False, "reason": "already_populated", "patterns_inserted": 0, "proposals_inserted": 0}

    raw = json.loads(path.read_text(encoding="utf-8"))
    patterns_inserted = 0
    for item in raw.get("patterns") or []:
        card = ViralPatternCard.model_validate(item)
        existing = await store.get_viral_pattern_by_hash(card.file_hash)
        if existing is not None:
            continue
        bundle = ReferenceBundle(
            bundle_id=f"local:seed_snapshot/{card.pattern_id}:{card.file_hash[:12]}",
            file_hash=card.file_hash,
            source_type="local",
            source_uri=f"assets_library/copy_brain_patterns_seed.json#{card.pattern_id}",
            video_path=None,
            comment_screenshots=[],
            region_hint=card.region_hint,
        )
        await store.upsert_reference_video(bundle, "DONE")
        await store.save_viral_pattern(card)
        patterns_inserted += 1

    proposals_inserted = 0
    for pr_raw in raw.get("pending_proposals") or []:
        prop = EvolutionProposal.model_validate(pr_raw)
        existing_pr = await store.get_evolution_proposal(prop.proposal_id)
        if existing_pr is not None:
            continue
        await store.save_evolution_proposal(prop)
        proposals_inserted += 1

    logger.info(
        "Hydrated CopyBrain snapshot (%s): +%d patterns, +%d pending proposals",
        path.name,
        patterns_inserted,
        proposals_inserted,
    )
    return {
        "loaded": True,
        "patterns_inserted": patterns_inserted,
        "proposals_inserted": proposals_inserted,
    }


async def export_default_snapshot() -> dict[str, Any]:
    cfg = CopyBrainConfig()
    store = CopyBrainStore(cfg)
    await store.init()
    return await export_patterns_snapshot(store)
