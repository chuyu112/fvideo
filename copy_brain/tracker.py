from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from copy_brain.config import CopyBrainConfig
from copy_brain.models import CopyRecord
from copy_brain.store import CopyBrainStore

logger = logging.getLogger(__name__)


def _resolve_tracker_config() -> CopyBrainConfig | None:
    """
    Resolve CopyBrainConfig for silent background copy tracking.
    Under pytest, tracking stays disabled unless `FVIDEO_COPY_BRAIN_DB` is explicitly set,
    preventing test runs from polluting the production `data/copy_brain.db`.
    """
    explicit_db = os.environ.get("FVIDEO_COPY_BRAIN_DB", "").strip()
    if os.environ.get("PYTEST_CURRENT_TEST") and not explicit_db:
        return None
    if os.environ.get("FVIDEO_DISABLE_COPY_BRAIN_TRACKER", "").strip().lower() in {"1", "true", "yes"}:
        return None
    if explicit_db:
        return CopyBrainConfig(db_path=Path(explicit_db))
    return CopyBrainConfig()


async def register_studio_jobs_silently(
    run_id: str,
    jobs: list[dict[str, Any]],
    *,
    config: CopyBrainConfig | None = None,
) -> list[str]:
    """
    Quietly register every newly planned Studio script into CopyBrain (`cb_copies`)
    and stamp `job["copy_id"]` in-place so future metrics can be attributed by copy_id.

    Always fail-safe: any storage error is logged and swallowed so Studio planning never breaks.
    """
    cfg = config if config is not None else _resolve_tracker_config()
    if cfg is None or not jobs:
        return []

    registered_ids: list[str] = []
    try:
        cfg.ensure_dirs()
        store = CopyBrainStore(cfg)
        await store.init()

        for job in jobs:
            if not isinstance(job, dict):
                continue
            existing_cid = str(job.get("copy_id") or "").strip()
            if existing_cid:
                registered_ids.append(existing_cid)
                continue

            copywriting = str(job.get("copywriting") or "").strip()
            title = str(job.get("title") or "").strip()
            if not copywriting and not title:
                continue

            skeleton_id = str(job.get("skeleton_id") or "").strip() or None
            family = str(job.get("skeleton_family") or "").strip() or None
            template_id = str(job.get("template_id") or "").strip() or None
            hook = str(job.get("hook") or "").strip()

            hypothesis_parts = []
            if skeleton_id:
                hypothesis_parts.append(f"骨架={skeleton_id}")
            if family:
                hypothesis_parts.append(f"家族={family}")
            if job.get("opening_device"):
                hypothesis_parts.append(f"开场={job['opening_device']}")
            if job.get("pivot_device"):
                hypothesis_parts.append(f"转折={job['pivot_device']}")
            if job.get("cta_keyword"):
                hypothesis_parts.append(f"暗号={job['cta_keyword']}")
            hypothesis = " · ".join(hypothesis_parts) or (
                f"模板={template_id}" if template_id else "Studio自动规划获客文案"
            )

            dur_val = job.get("duration") or 30
            try:
                duration_sec = max(1.0, float(dur_val))
            except (TypeError, ValueError):
                duration_sec = 30.0

            content_format = (
                "前客后代两段式口播"
                if skeleton_id
                else ("2.1SOP台湾母版" if template_id else "Studio短口播")
            )

            record = CopyRecord(
                region=str(job.get("region") or "台湾"),
                platform_target="wechat_channels",
                goal="lead_acquisition",
                content_format=content_format,
                title=title or f"{job.get('region') or '未命名'}脚本",
                copywriting=copywriting,
                structure_beats=[
                    beat
                    for beat in (
                        {"role": "hook", "text": hook} if hook else None,
                        {"role": "guest_hook", "text": str(job.get("guest_hook") or "").strip()}
                        if job.get("guest_hook")
                        else None,
                        {"role": "pivot_bridge", "text": str(job.get("pivot_bridge") or "").strip()}
                        if job.get("pivot_bridge")
                        else None,
                        {"role": "spokesperson_close", "text": str(job.get("spokesperson_close") or "").strip()}
                        if job.get("spokesperson_close")
                        else None,
                    )
                    if beat is not None
                ],
                duration_sec=duration_sec,
                hypothesis=hypothesis,
                explore_mode=False,
                lineage={
                    "source": "studio_shihuaji",
                    "skeleton_id": skeleton_id,
                    "skeleton_family": family,
                    "template_id": template_id,
                    "guest_persona": job.get("guest_persona"),
                    "opening_device": job.get("opening_device"),
                    "pivot_device": job.get("pivot_device"),
                    "cta_keyword": job.get("cta_keyword"),
                },
                fvideo_run_id=run_id,
                fvideo_job_id=str(job.get("id") or "") or None,
            )
            saved_id = await store.save_copy(record)
            job["copy_id"] = saved_id
            registered_ids.append(saved_id)
    except Exception as exc:
        logger.warning("CopyBrain silent studio tracking skipped for run %s: %s", run_id, exc)
    return registered_ids
