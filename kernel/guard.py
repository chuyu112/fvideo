from __future__ import annotations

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


class GuardedExecutor:
    """
    所有对外模型/工具调用必须穿过此拦截链：
    SHA-256幂等缓存 -> 配额硬拦截 -> 路由器熔断与并发限流 -> 输出Schema强校验 -> Trace审计
    """

    def __init__(self, store: StateStore, router: CapabilityRouter) -> None:
        self.store = store
        self.router = router

    @staticmethod
    def compute_cache_key(req: CapabilityRequest) -> str:
        h = hashlib.sha256()
        h.update(req.capability.value.encode("utf-8"))
        h.update((req.preferred_provider or "auto").encode("utf-8"))
        h.update(json.dumps(req.payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        for fp in sorted(req.input_files):
            p = Path(fp)
            if p.exists() and p.is_file():
                h.update(p.read_bytes())
        return h.hexdigest()

    async def execute(self, req: CapabilityRequest, budget_state: dict[str, Any]) -> CapabilityResult:
        # 1. 幂等缓存查重（命中直接零费用返回）
        cache_key = self.compute_cache_key(req) if req.idempotent else None
        if cache_key:
            cached = await self.store.get_cache(cache_key)
            if cached:
                valid_file = True
                if req.artifact_path_field:
                    uri = cached["result"].get(req.artifact_path_field) or cached.get("artifact_uri")
                    valid_file = bool(uri and Path(uri).exists() and Path(uri).stat().st_size > 0)
                if valid_file:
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

        # 2. 配额硬拦截（仅在未命中缓存、即将真正消耗算力时扣减）
        if req.quota_bucket:
            limits = budget_state.setdefault("limits", {})
            used = budget_state.setdefault("used", {})
            max_allowed = limits.get(req.quota_bucket)
            cur = int(used.get(req.quota_bucket, 0))
            if max_allowed is not None and cur + req.quota_cost > int(max_allowed):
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

                if req.quota_bucket:
                    used = budget_state.setdefault("used", {})
                    used[req.quota_bucket] = int(used.get(req.quota_bucket, 0)) + req.quota_cost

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
                return result
            except Exception as exc:
                tripped = breaker.record_failure()
                errors.append(f"{provider_name}: {type(exc).__name__}({exc})")
                await self.store.emit_trace(
                    req.run_id,
                    "provider_failed",
                    node_name=req.node_name,
                    provider=provider_name,
                    detail={"error": str(exc), "circuit_tripped": tripped},
                )

        raise RuntimeError(f"能力 {req.capability.value} 全部候选插件失败: {'; '.join(errors)}")
