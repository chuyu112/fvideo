from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from jsonschema import validate as jsonschema_validate

from kernel.models import CapabilityRequest, CapabilityResult
from kernel.router import CapabilityRouter
from kernel.store import StateStore


class QuotaExceededError(RuntimeError):
    pass


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return (
        "timeout" in name
        or "timed out" in msg
        or "timeout" in msg
        or "超时" in str(exc)
    )


class GuardedExecutor:
    """
    所有对外模型/工具调用必须穿过此拦截链：
    SHA-256幂等缓存 + 并发合并 -> 原子配额预留与超时保留 -> 路由器熔断与并发限流 -> 输出Schema强校验 -> Trace审计
    """

    def __init__(self, store: StateStore, router: CapabilityRouter) -> None:
        self.store = store
        self.router = router
        self._quota_lock = asyncio.Lock()
        self._inflight_lock = asyncio.Lock()
        self._inflight: dict[str, asyncio.Future[CapabilityResult]] = {}

    @staticmethod
    def compute_cache_key(req: CapabilityRequest) -> str:
        h = hashlib.sha256()
        h.update(req.capability.value.encode("utf-8"))
        h.update((req.preferred_provider or "auto").encode("utf-8"))
        payload_for_key = req.cache_key_payload if req.cache_key_payload is not None else req.payload
        h.update(json.dumps(payload_for_key, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        for fp in sorted(req.input_files):
            p = Path(fp)
            if p.exists() and p.is_file():
                h.update(p.read_bytes())
        return h.hexdigest()

    @staticmethod
    def _is_valid_cached_entry(req: CapabilityRequest, cached: dict[str, Any] | None) -> bool:
        if not cached:
            return False
        if not req.artifact_path_field:
            return True
        uri = cached["result"].get(req.artifact_path_field) or cached.get("artifact_uri")
        return bool(uri and Path(uri).exists() and Path(uri).stat().st_size > 0)

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any]) -> CapabilityResult:
        # 1. 幂等缓存查重 + 同键并发合并（singleflight）
        cache_key = self.compute_cache_key(req) if req.idempotent else None
        leader_fut: asyncio.Future[CapabilityResult] | None = None
        is_leader = False

        if cache_key:
            cached = await self.store.get_cache(cache_key)
            if self._is_valid_cached_entry(req, cached):
                assert cached is not None
                await self.store.emit_trace(
                    req.run_id,
                    "cache_hit",
                    node_name=req.node_name,
                    provider=cached["provider"],
                    detail={"cache_key": cache_key[:12]},
                )
                return CapabilityResult(
                    status="completed",
                    provider=cached["provider"],
                    data=cached["result"],
                    artifact_uri=cached.get("artifact_uri"),
                    cost_usd=0.0,
                    cached=True,
                )

            waiter_fut: asyncio.Future[CapabilityResult] | None = None
            async with self._inflight_lock:
                waiter_fut = self._inflight.get(cache_key)
                if waiter_fut is None:
                    cached = await self.store.get_cache(cache_key)
                    if self._is_valid_cached_entry(req, cached):
                        assert cached is not None
                        await self.store.emit_trace(
                            req.run_id,
                            "cache_hit",
                            node_name=req.node_name,
                            provider=cached["provider"],
                            detail={"cache_key": cache_key[:12]},
                        )
                        return CapabilityResult(
                            status="completed",
                            provider=cached["provider"],
                            data=cached["result"],
                            artifact_uri=cached.get("artifact_uri"),
                            cost_usd=0.0,
                            cached=True,
                        )
                    leader_fut = asyncio.get_running_loop().create_future()
                    self._inflight[cache_key] = leader_fut
                    is_leader = True

            if waiter_fut is not None:
                shared = await asyncio.shield(waiter_fut)
                await self.store.emit_trace(
                    req.run_id,
                    "cache_hit",
                    node_name=req.node_name,
                    provider=shared.provider,
                    detail={"cache_key": cache_key[:12], "coalesced": True},
                )
                return shared.model_copy(update={"cached": True, "cost_usd": 0.0})

        reservation_key = cache_key or f"{req.run_id}:{req.node_name}:{req.capability.value}"
        reserved_here = False
        reused_reservation = False
        saw_timeout = False

        try:
            # 2. 原子配额预留（在调用远端插件前原子占坑，避免并发超额）
            if req.quota_bucket:
                blocked_info: tuple[int, int] | None = None
                async with self._quota_lock:
                    limits = budget_state.setdefault("limits", {})
                    used = budget_state.setdefault("used", {})
                    submissions = budget_state.setdefault("submissions", {})
                    existing_sub = submissions.get(reservation_key)
                    if (
                        isinstance(existing_sub, dict)
                        and existing_sub.get("bucket") == req.quota_bucket
                        and existing_sub.get("status") in {"pending", "timed_out"}
                    ):
                        reused_reservation = True
                        existing_sub["status"] = "pending"
                        existing_sub["attempts"] = int(existing_sub.get("attempts") or 1) + 1
                    else:
                        max_allowed = limits.get(req.quota_bucket)
                        cur = int(used.get(req.quota_bucket, 0))
                        if max_allowed is not None and cur + req.quota_cost > int(max_allowed):
                            blocked_info = (cur, int(max_allowed))
                        else:
                            used[req.quota_bucket] = cur + req.quota_cost
                            submissions[reservation_key] = {
                                "status": "pending",
                                "bucket": req.quota_bucket,
                                "cost": req.quota_cost,
                                "run_id": req.run_id,
                                "node_name": req.node_name,
                                "attempts": 1,
                            }
                            reserved_here = True

                if blocked_info is not None:
                    cur, max_allowed = blocked_info
                    await self.store.emit_trace(
                        req.run_id,
                        "quota_blocked",
                        node_name=req.node_name,
                        detail={"bucket": req.quota_bucket, "used": cur, "limit": max_allowed},
                    )
                    raise QuotaExceededError(f"配额超限: {req.quota_bucket} ({cur}/{max_allowed})")

            # 3. 路由解析 + 熔断降级链执行（allow_fallback=False 时仅执行用户指定插件，有故障直接报错）
            snap, chain = self.router.resolve_chain(
                req.capability.value,
                req.preferred_provider,
                allow_fallback=req.allow_fallback,
            )
            errors: list[str] = []

            for provider_name in chain:
                breaker = self.router.get_breaker(provider_name)
                if req.allow_fallback and breaker.is_open():
                    errors.append(f"{provider_name}: circuit_open")
                    continue

                provider = snap.providers.get(provider_name)
                if not provider:
                    errors.append(f"{provider_name}: not_registered")
                    continue

                sem = self.router.get_semaphore(provider_name)
                t0 = time.monotonic()
                try:
                    async with sem:
                        result = await provider.invoke(req)

                    # 4. 确定性输出 Schema 强校验
                    if result.status == "completed" and req.output_schema:
                        jsonschema_validate(instance=result.data, schema=req.output_schema)

                    breaker.record_success()
                    latency_ms = int((time.monotonic() - t0) * 1000)

                    if req.quota_bucket and (reserved_here or reused_reservation):
                        async with self._quota_lock:
                            submissions = budget_state.setdefault("submissions", {})
                            sub = submissions.get(reservation_key)
                            if isinstance(sub, dict):
                                sub["status"] = "pending_poll" if result.status == "pending_poll" else "completed"
                                sub["provider"] = provider_name
                                if result.external_task_id:
                                    sub["external_task_id"] = result.external_task_id

                    if cache_key and result.status == "completed":
                        await self.store.set_cache(
                            cache_key,
                            req.capability.value,
                            provider_name,
                            result.data,
                            result.artifact_uri,
                            result.cost_usd,
                        )

                    await self.store.emit_trace(
                        req.run_id,
                        "tool_completed",
                        node_name=req.node_name,
                        provider=provider_name,
                        latency_ms=latency_ms,
                        cost_usd=result.cost_usd,
                        detail={"status": result.status, "router_ver": snap.version},
                    )
                    if is_leader and leader_fut is not None and not leader_fut.done():
                        leader_fut.set_result(result)
                    return result
                except Exception as exc:
                    if _is_timeout_error(exc):
                        saw_timeout = True
                    tripped = breaker.record_failure()
                    errors.append(f"{provider_name}: {type(exc).__name__}({exc})")
                    await self.store.emit_trace(
                        req.run_id,
                        "provider_failed",
                        node_name=req.node_name,
                        provider=provider_name,
                        detail={"error": str(exc), "circuit_tripped": tripped, "timeout": _is_timeout_error(exc)},
                    )

            raise RuntimeError(f"能力 {req.capability.value} 全部候选插件失败: {'; '.join(errors)}")
        except BaseException as exc:
            if req.quota_bucket and (reserved_here or reused_reservation):
                async with self._quota_lock:
                    used = budget_state.setdefault("used", {})
                    submissions = budget_state.setdefault("submissions", {})
                    if saw_timeout or _is_timeout_error(exc):
                        sub = submissions.setdefault(
                            reservation_key,
                            {
                                "bucket": req.quota_bucket,
                                "cost": req.quota_cost,
                                "run_id": req.run_id,
                                "node_name": req.node_name,
                            },
                        )
                        sub["status"] = "timed_out"
                        sub["last_error"] = str(exc)
                    elif reserved_here:
                        used[req.quota_bucket] = max(0, int(used.get(req.quota_bucket, 0)) - req.quota_cost)
                        submissions.pop(reservation_key, None)
                if saw_timeout or _is_timeout_error(exc):
                    await self.store.emit_trace(
                        req.run_id,
                        "quota_reservation_retained",
                        node_name=req.node_name,
                        detail={"bucket": req.quota_bucket, "reservation_key": reservation_key[:16], "reason": str(exc)},
                    )
            if is_leader and leader_fut is not None and not leader_fut.done():
                leader_fut.set_exception(exc)
                leader_fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            raise
        finally:
            if is_leader and cache_key:
                async with self._inflight_lock:
                    if self._inflight.get(cache_key) is leader_fut:
                        self._inflight.pop(cache_key, None)
