from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from transports.base import BaseProvider


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    cooldown_sec: float = 60.0
    failures: int = 0
    opened_at: float | None = None

    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.monotonic() - self.opened_at >= self.cooldown_sec:
            # 冷却期结束进入半开探测
            self.opened_at = None
            self.failures = 0
            return False
        return True

    def check_half_open_recovery(self) -> bool:
        """显式巡检熔断器是否已度过冷却窗口并恢复半开探测态。"""
        if self.opened_at is not None and (time.monotonic() - self.opened_at >= self.cooldown_sec):
            self.opened_at = None
            self.failures = 0
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> bool:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()
            return True
        return False


@dataclass
class RouterSnapshot:
    version: int
    routes: dict[str, list[str]]  # capability -> [provider_a, provider_b]
    concurrency_limits: dict[str, int]  # provider_name -> max_concurrent_requests
    providers: dict[str, BaseProvider] = field(default_factory=dict)


class CapabilityRouter:
    """
    核心插件路由器：
    1. 原子热切换：修改 registry.yaml 或调用 API 更新路由后，仅替换快照指针；
       在途请求继续使用旧快照，下一节点立刻切到新插件，全程零重启。
    2. 插件级并发限流：不同插件独立 Semaphore。
    3. 熔断降级：单插件连错达到阈值后自动跳过，切到备用链路。
    """

    def __init__(self, registry_path: str | Path = "plugins/registry.yaml") -> None:
        self.registry_path = Path(registry_path)
        self._snapshot = RouterSnapshot(version=0, routes={}, concurrency_limits={}, providers={})
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._breakers: dict[str, CircuitBreaker] = {}
        self._provider_registry: dict[str, BaseProvider] = {}

    def register_provider(
        self,
        name: str,
        provider: BaseProvider,
        max_concurrency: int = 10,
        failure_threshold: int = 3,
        cooldown_sec: float = 60.0,
    ) -> None:
        self._provider_registry[name] = provider
        self._semaphores[name] = asyncio.Semaphore(max_concurrency)
        self._breakers[name] = CircuitBreaker(
            failure_threshold=failure_threshold,
            cooldown_sec=cooldown_sec,
        )
        # Keep snapshot providers visible immediately while preserving immutable snapshot semantics
        self._snapshot = RouterSnapshot(
            version=self._snapshot.version,
            routes=dict(self._snapshot.routes),
            concurrency_limits={**self._snapshot.concurrency_limits, name: max_concurrency},
            providers=dict(self._provider_registry),
        )

    def reload_from_yaml(self) -> int:
        raw = yaml.safe_load(self.registry_path.read_text(encoding="utf-8")) or {}
        routes: dict[str, list[str]] = raw.get("routes", {})
        limits: dict[str, int] = raw.get("concurrency_limits", {})
        for name, lim in limits.items():
            self._semaphores[name] = asyncio.Semaphore(int(lim))
            self._breakers.setdefault(name, CircuitBreaker())

        new_ver = self._snapshot.version + 1
        self._snapshot = RouterSnapshot(
            version=new_ver,
            routes=routes,
            concurrency_limits=limits,
            providers=dict(self._provider_registry),
        )
        return new_ver

    def update_route_hot(self, capability: str, provider_chain: list[str]) -> int:
        """供控制面 API 实时热切插件链，无需重启服务。"""
        routes = dict(self._snapshot.routes)
        routes[capability] = list(provider_chain)
        new_ver = self._snapshot.version + 1
        self._snapshot = RouterSnapshot(
            version=new_ver,
            routes=routes,
            concurrency_limits=dict(self._snapshot.concurrency_limits),
            providers=dict(self._provider_registry),
        )
        return new_ver

    def get_status(self) -> dict[str, Any]:
        snap = self._snapshot
        return {
            "version": snap.version,
            "routes": snap.routes,
            "providers": {
                name: {
                    "circuit_open": self._breakers[name].is_open(),
                    "failures": self._breakers[name].failures,
                    "limit": snap.concurrency_limits.get(name, 10),
                }
                for name in snap.providers
            },
        }

    def resolve_chain(
        self,
        capability: str,
        preferred: str | None = None,
        *,
        allow_fallback: bool = True,
    ) -> tuple[RouterSnapshot, list[str]]:
        snap = self._snapshot
        chain = list(snap.routes.get(capability, []))
        if preferred and not allow_fallback:
            # A missing explicit provider must not send the request to another one.
            return snap, [preferred]
        if preferred and preferred in snap.providers:
            chain = [preferred] + [p for p in chain if p != preferred]
        if not chain:
            raise LookupError(f"能力 {capability} 未配置任何可用插件路由")
        return snap, chain

    def get_semaphore(self, provider_name: str) -> asyncio.Semaphore:
        return self._semaphores.setdefault(provider_name, asyncio.Semaphore(10))

    def get_breaker(self, provider_name: str) -> CircuitBreaker:
        return self._breakers.setdefault(provider_name, CircuitBreaker())

    def probe_half_open_breakers(self) -> list[str]:
        """供零 Token 看门狗巡检冷却到期的熔断插件并返回恢复列表。"""
        recovered: list[str] = []
        for name, breaker in self._breakers.items():
            if breaker.check_half_open_recovery():
                recovered.append(name)
        return recovered
