from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from copy_brain.attribution import (
    compute_strategy_weights,
    import_metrics_csv,
    recompute_all_attributions,
)
from copy_brain.config import CopyBrainConfig, EvolutionMode
from copy_brain.deconstructor import scan_and_deconstruct_all
from copy_brain.guardrails import check_brand_guardrails
from copy_brain.models import CopyMetricsInput, CopyRecord
from copy_brain.reflection import (
    approve_proposal,
    reject_proposal,
    rollback_proposal,
    run_reflection,
)
from copy_brain.scheduler import CopyBrainScheduler
from copy_brain.sources import GoogleDriveSource, LocalFolderSource, ReferenceSource
from copy_brain.store import CopyBrainStore
from copy_brain.writer_agent import CopyBrainWriterAgent


class ScanRefsReq(BaseModel):
    include_gdrive: bool = True
    budget: dict[str, Any] = Field(default_factory=dict)


class CreateCopyReq(BaseModel):
    copy_id: str | None = None
    region: str
    platform_target: str = "tiktok"
    goal: str = "lead_acquisition"
    content_format: str = "freeform"
    title: str
    copywriting: str
    structure_beats: list[Any] = Field(default_factory=list)
    duration_sec: float = Field(default=30.0, gt=0)
    hypothesis: str = ""
    explore_mode: bool = False
    lineage: dict[str, Any] = Field(default_factory=dict)
    fvideo_run_id: str | None = None
    fvideo_job_id: str | None = None


class ImportMetricsCsvReq(BaseModel):
    csv_text: str | None = None
    csv_path: str | None = None


class PlaybookRollbackReq(BaseModel):
    version: str = Field(min_length=1)


class GenerateCopiesReq(BaseModel):
    region: str = Field(min_length=1)
    platform: str = "tiktok"
    count: int = Field(default=3, ge=1, le=20)
    goal: str = "lead_acquisition"
    preferred_provider: str | None = None
    enable_review: bool = True
    include_skit: bool = False
    brief: str = ""
    budget: dict[str, Any] = Field(default_factory=dict)


class ReflectReq(BaseModel):
    force: bool = True
    preferred_provider: str | None = None
    budget: dict[str, Any] = Field(default_factory=dict)


class ProposalDecisionReq(BaseModel):
    note: str = ""


class EvolutionModeReq(BaseModel):
    evolution_mode: EvolutionMode


def build_copy_brain_router(config: CopyBrainConfig | None = None) -> APIRouter:
    """Build FastAPI router for `/api/v1/copy-brain/*` mounted on `server/app.py`."""
    base_config = config or CopyBrainConfig()
    router = APIRouter(prefix="/api/v1/copy-brain", tags=["copy-brain"])

    async def _get_store(request: Request) -> tuple[CopyBrainStore, CopyBrainConfig]:
        app_state = request.app.state
        cfg: CopyBrainConfig = getattr(app_state, "copy_brain_config", None) or base_config
        store: CopyBrainStore | None = getattr(app_state, "copy_brain_store", None)
        if store is None:
            store = CopyBrainStore(cfg)
            await store.init()
            app_state.copy_brain_config = cfg
            app_state.copy_brain_store = store
        elif not getattr(app_state, "_copy_brain_inited", False):
            await store.init()
        app_state._copy_brain_inited = True
        return store, cfg

    @router.get("/status")
    async def get_status(request: Request) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        counts = await store.get_counts()
        return {
            "status": "ok",
            "evolution_mode": cfg.evolution_mode,
            "explore_ratio": cfg.explore_ratio,
            "watch_interval_sec": cfg.watch_interval_sec,
            "playbook_version": store.current_playbook_version(),
            "playbook_max_chars": cfg.playbook_max_chars,
            "gdrive_configured": bool(cfg.gdrive_remote),
            "paths": {
                "db_path": str(cfg.db_path),
                "workspace_dir": str(cfg.workspace_dir),
                "inbox_refs": str(cfg.inbox_refs),
                "metrics_inbox": str(cfg.metrics_inbox),
            },
            "counts": counts,
        }

    @router.post("/scan-refs")
    async def scan_refs(request: Request, req: ScanRefsReq | None = None) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        runtime = getattr(request.app.state, "runtime", None)
        if runtime is None or getattr(runtime, "executor", None) is None:
            raise HTTPException(status_code=503, detail="Control plane runtime executor unavailable")

        body = req or ScanRefsReq()
        sources: list[ReferenceSource] = [
            LocalFolderSource(cfg.inbox_refs, source_type="local"),
        ]
        if body.include_gdrive and cfg.gdrive_remote:
            sources.append(GoogleDriveSource(cfg.gdrive_mirror, remote=cfg.gdrive_remote))

        return await scan_and_deconstruct_all(
            sources,
            runtime.executor,
            store,
            budget_state=dict(body.budget),
        )

    @router.get("/patterns")
    async def list_patterns(
        request: Request,
        region: str | None = None,
        grade: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        store, _ = await _get_store(request)
        patterns = await store.list_viral_patterns(region=region, grade=grade, limit=limit)
        return [p.model_dump(mode="json") for p in patterns]

    @router.post("/copies")
    async def create_copy(req: CreateCopyReq, request: Request) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        record_kwargs: dict[str, Any] = {
            "region": req.region,
            "platform_target": req.platform_target,
            "goal": req.goal,
            "content_format": req.content_format,
            "title": req.title,
            "copywriting": req.copywriting,
            "structure_beats": req.structure_beats,
            "duration_sec": req.duration_sec,
            "hypothesis": req.hypothesis,
            "explore_mode": req.explore_mode,
            "lineage": req.lineage,
            "fvideo_run_id": req.fvideo_run_id,
            "fvideo_job_id": req.fvideo_job_id,
        }
        if req.copy_id:
            record_kwargs["copy_id"] = req.copy_id
        record = CopyRecord(**record_kwargs)
        copy_id = await store.save_copy(record)
        warnings = check_brand_guardrails(
            record.copywriting,
            record.region,
            guardrails_path=cfg.brand_guardrails_file,
        )
        return {
            "copy_id": copy_id,
            "record": record.model_dump(mode="json"),
            "guardrail_warnings": warnings,
        }

    @router.get("/copies")
    async def list_copies(
        request: Request,
        region: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        store, _ = await _get_store(request)
        return await store.list_copies_with_scores(region=region, limit=limit)

    @router.post("/metrics")
    async def post_metrics(req: CopyMetricsInput, request: Request) -> dict[str, Any]:
        store, _ = await _get_store(request)
        existing = await store.get_copy(req.copy_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"copy_id 不存在: {req.copy_id}")
        metric_obj = req
        if not metric_obj.region:
            metric_obj = metric_obj.model_copy(update={"region": existing.region})
        metric_id = await store.add_metrics(metric_obj)
        scores = await recompute_all_attributions(store)
        this_score = next((s for s in scores if s.copy_id == req.copy_id), None)
        return {
            "metric_id": metric_id,
            "copy_id": req.copy_id,
            "attribution": this_score.model_dump(mode="json") if this_score else None,
            "recomputed_scores": len(scores),
        }

    @router.post("/metrics/import-csv")
    async def import_metrics_csv_endpoint(
        req: ImportMetricsCsvReq,
        request: Request,
    ) -> dict[str, Any]:
        store, _ = await _get_store(request)
        payload = req.csv_text if req.csv_text is not None else req.csv_path
        if not payload:
            raise HTTPException(status_code=400, detail="必须提供 csv_text 或 csv_path")
        return await import_metrics_csv(payload, store)

    @router.get("/leaderboard")
    async def get_leaderboard(
        request: Request,
        cohort_key: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        scores = await store.list_attribution_scores(cohort_key=cohort_key, limit=limit)
        copies = {c.copy_id: c for c in await store.list_copies(limit=1000)}

        quadrants = {
            "viral_winner": 0,
            "super_converter": 0,
            "empty_views": 0,
            "underperformer": 0,
        }
        leaderboard: list[dict[str, Any]] = []
        lineage_pairs: list[tuple[Any, dict[str, Any]]] = []
        for s in scores:
            quadrants[s.archetype_flag] = quadrants.get(s.archetype_flag, 0) + 1
            copy = copies.get(s.copy_id)
            lin = dict(copy.lineage) if copy else {}
            if copy and "content_format" not in lin:
                lin["content_format"] = copy.content_format
            lineage_pairs.append((s, lin))
            leaderboard.append(
                {
                    **s.model_dump(mode="json"),
                    "title": copy.title if copy else "",
                    "region": copy.region if copy else "",
                    "platform_target": copy.platform_target if copy else "",
                    "explore_mode": copy.explore_mode if copy else False,
                    "lineage": lin,
                }
            )

        weights = compute_strategy_weights(lineage_pairs, explore_ratio=cfg.explore_ratio)
        return {
            "total": len(leaderboard),
            "leaderboard": leaderboard,
            "quadrants": quadrants,
            "strategy_weights": weights,
        }

    @router.get("/playbook")
    async def get_playbook(request: Request) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        content = store.read_playbook()
        return {
            "version": store.current_playbook_version(),
            "content": content,
            "chars": len(content),
            "max_chars": cfg.playbook_max_chars,
        }

    @router.get("/playbook/versions")
    async def get_playbook_versions(request: Request) -> list[dict[str, Any]]:
        store, _ = await _get_store(request)
        return store.list_playbook_versions()

    @router.post("/playbook/rollback")
    async def post_playbook_rollback(req: PlaybookRollbackReq, request: Request) -> dict[str, Any]:
        store, _ = await _get_store(request)
        try:
            ver = store.rollback_playbook(req.version)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        content = store.read_playbook()
        return {
            "version": ver,
            "content": content,
            "chars": len(content),
        }

    # -------------------------------------------------------------------------
    # Phase 2: Autonomous Writer, Reflection, Proposals, Mode Switch, Scheduler
    # -------------------------------------------------------------------------
    @router.post("/generate")
    async def generate_copies_endpoint(req: GenerateCopiesReq, request: Request) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        runtime = getattr(request.app.state, "runtime", None)
        if runtime is None or getattr(runtime, "executor", None) is None:
            raise HTTPException(status_code=503, detail="Control plane runtime executor unavailable")

        agent = CopyBrainWriterAgent(store, runtime.executor, cfg)
        return await agent.generate_copies(
            region=req.region,
            platform=req.platform,
            count=req.count,
            goal=req.goal,
            preferred_provider=req.preferred_provider,
            enable_review=req.enable_review,
            include_skit=req.include_skit,
            brief=req.brief,
            budget_state=dict(req.budget),
        )

    @router.post("/reflect")
    async def reflect_endpoint(request: Request, req: ReflectReq | None = None) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        runtime = getattr(request.app.state, "runtime", None)
        if runtime is None or getattr(runtime, "executor", None) is None:
            raise HTTPException(status_code=503, detail="Control plane runtime executor unavailable")

        body = req or ReflectReq()
        return await run_reflection(
            store,
            runtime.executor,
            cfg,
            force=body.force,
            preferred_provider=body.preferred_provider,
            budget_state=dict(body.budget),
        )

    @router.get("/proposals")
    async def list_proposals_endpoint(
        request: Request,
        status: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        store, _ = await _get_store(request)
        proposals = await store.list_evolution_proposals(status=status, limit=limit)
        return [p.model_dump(mode="json") for p in proposals]

    @router.post("/proposals/{proposal_id}/approve")
    async def approve_proposal_endpoint(
        proposal_id: str,
        request: Request,
        req: ProposalDecisionReq | None = None,
    ) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        body = req or ProposalDecisionReq()
        try:
            proposal = await approve_proposal(proposal_id, store, cfg, note=body.note)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            **proposal.model_dump(mode="json"),
            "playbook_version": proposal.playbook_version_after,
        }

    @router.post("/proposals/{proposal_id}/reject")
    async def reject_proposal_endpoint(
        proposal_id: str,
        request: Request,
        req: ProposalDecisionReq | None = None,
    ) -> dict[str, Any]:
        store, _ = await _get_store(request)
        body = req or ProposalDecisionReq()
        try:
            proposal = await reject_proposal(proposal_id, store, note=body.note)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return proposal.model_dump(mode="json")

    @router.post("/proposals/{proposal_id}/rollback")
    async def rollback_proposal_endpoint(proposal_id: str, request: Request) -> dict[str, Any]:
        store, _ = await _get_store(request)
        try:
            proposal = await rollback_proposal(proposal_id, store)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            **proposal.model_dump(mode="json"),
            "playbook_version": store.current_playbook_version(),
        }

    @router.post("/config/evolution-mode")
    async def set_evolution_mode_endpoint(req: EvolutionModeReq, request: Request) -> dict[str, Any]:
        _, cfg = await _get_store(request)
        cfg.evolution_mode = req.evolution_mode
        request.app.state.copy_brain_config = cfg
        return {"evolution_mode": cfg.evolution_mode}

    @router.post("/scheduler/tick")
    async def scheduler_tick_endpoint(request: Request) -> dict[str, Any]:
        store, cfg = await _get_store(request)
        runtime = getattr(request.app.state, "runtime", None)
        if runtime is None or getattr(runtime, "executor", None) is None:
            raise HTTPException(status_code=503, detail="Control plane runtime executor unavailable")
        scheduler = CopyBrainScheduler(store, runtime.executor, cfg)
        return await scheduler.run_once()

    return router
