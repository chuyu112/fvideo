from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from kernel.graph import GraphScheduler
from kernel.models import RunStatus
from kernel.router import CapabilityRouter
from kernel.store import StateStore


class DualHeartbeatService:
    """
    双层心跳引擎：
    1. Daemon Watchdog（每 30 秒，0 Token 消耗）：
       - 巡检 QUEUED 任务派发
       - 巡检 POLLING 中的异步外部任务是否完成并唤醒，并对超时卡死的 POLLING 任务告警
       - 告警卡死超过阈值的 RUNNING 任务与长时间未决的 WAITING_APPROVAL 审批单
       - 巡检插件熔断器冷却到期半开恢复
       - 无异常时零模型调用（call_count == 0），仅命中阈值时触发 Webhook 告警并落盘 Trace
    2. Session Idle Heartbeat（最低间隔 60 秒）：
       - 仅在活跃时段窗口且会话空闲时触发
       - 若无事项需汇报则模型返回 [SILENT] 静默吞掉，绝不打扰用户
    """

    def __init__(
        self,
        store: StateStore,
        scheduler: GraphScheduler,
        poll_checker: Callable[[dict[str, Any]], Awaitable[bool]],
        alert_hook: Callable[[str, dict[str, Any]], Awaitable[None]],
        watchdog_interval_sec: float = 30.0,
        stale_threshold_sec: float = 600.0,
        polling_timeout_sec: float = 1800.0,
        approval_timeout_sec: float = 3600.0,
        router: CapabilityRouter | None = None,
        session_beat_handler: Callable[[dict[str, Any]], Awaitable[str]] | None = None,
        session_min_interval_sec: int = 60,
        active_hours: tuple[int, int] = (0, 24),
    ) -> None:
        self.store = store
        self.scheduler = scheduler
        self.poll_checker = poll_checker
        self.alert_hook = alert_hook
        self.watchdog_interval_sec = watchdog_interval_sec
        self.stale_threshold_sec = stale_threshold_sec
        self.polling_timeout_sec = polling_timeout_sec
        self.approval_timeout_sec = approval_timeout_sec
        self.router = router
        self.session_beat_handler = session_beat_handler
        self.session_min_interval_sec = max(60, session_min_interval_sec)
        self.active_hours = active_hours
        self._stop = asyncio.Event()

    async def start(self) -> None:
        self._stop.clear()
        while not self._stop.is_set():
            try:
                await self._watchdog_tick()
                if self.session_beat_handler is not None:
                    await self.session_heartbeat_tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.alert_hook("watchdog_error", {"error": str(exc)})
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.watchdog_interval_sec)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()

    async def _emit_alert(self, run_id: str, alert_type: str, detail: dict[str, Any]) -> None:
        await self.store.emit_trace(
            run_id,
            alert_type,
            node_name=detail.get("node"),
            provider=detail.get("provider"),
            detail=detail,
        )
        await self.alert_hook(alert_type, detail)

    async def _watchdog_tick(self, now: datetime | None = None) -> None:
        current_time = now or datetime.now(UTC)

        # 1. 拉起排队中的任务（最多补齐 100 并发槽）
        queued = await self.store.list_runs(status=RunStatus.QUEUED.value, limit=100)
        for item in queued:
            self.scheduler.submit_background(item["run_id"])

        # 2. 巡检异步轮询中的外部任务 + 超时卡死 POLLING 检测
        polling = await self.store.list_runs(status=RunStatus.POLLING.value, limit=100)
        for item in polling:
            full = await self.store.get_run(item["run_id"])
            if not full:
                continue
            updated = datetime.fromisoformat(full["updated_at"])
            elapsed_poll = (current_time - updated).total_seconds()
            if elapsed_poll > self.polling_timeout_sec:
                await self._emit_alert(
                    full["run_id"],
                    "stale_polling_detected",
                    {
                        "run_id": full["run_id"],
                        "node": full["current_node"],
                        "polling_sec": int(elapsed_poll),
                    },
                )
                continue

            if full.get("poll_meta"):
                ready = await self.poll_checker(full)
                if ready:
                    self.scheduler.submit_background(full["run_id"])

        # 3. 零 Token 卡死 RUNNING 任务检测
        running = await self.store.list_runs(status=RunStatus.RUNNING.value, limit=100)
        for item in running:
            updated = datetime.fromisoformat(item["updated_at"])
            silent_sec = (current_time - updated).total_seconds()
            if silent_sec > self.stale_threshold_sec:
                await self._emit_alert(
                    item["run_id"],
                    "stale_run_detected",
                    {
                        "run_id": item["run_id"],
                        "node": item["current_node"],
                        "silent_sec": int(silent_sec),
                    },
                )

        # 4. 零 Token 积压未决 WAITING_APPROVAL 巡检
        pending_approvals = await self.store.list_approvals(status="PENDING", limit=100)
        for apr in pending_approvals:
            created = datetime.fromisoformat(apr["created_at"])
            wait_sec = (current_time - created).total_seconds()
            if wait_sec > self.approval_timeout_sec:
                await self._emit_alert(
                    apr["run_id"],
                    "stale_approval_detected",
                    {
                        "approval_id": apr["approval_id"],
                        "run_id": apr["run_id"],
                        "node": apr["node_name"],
                        "wait_sec": int(wait_sec),
                    },
                )

        # 5. 插件熔断器冷却到期半开恢复巡检
        if self.router is not None:
            for provider_name in self.router.probe_half_open_breakers():
                await self._emit_alert(
                    "system.watchdog",
                    "circuit_half_open",
                    {"provider": provider_name},
                )

    def _within_active_hours(self, now: datetime) -> bool:
        start_h, end_h = self.active_hours
        if start_h <= end_h:
            return start_h <= now.hour < end_h
        return now.hour >= start_h or now.hour < end_h

    async def session_heartbeat_tick(self, now: datetime | None = None) -> list[dict[str, str]]:
        """Session Idle Heartbeat: 忙时跳过、错拍合并、无事返回 [SILENT] 静默吞掉。"""
        if self.session_beat_handler is None:
            return []
        current_time = now or datetime.now(UTC)
        if not self._within_active_hours(current_time):
            return []

        delivered: list[dict[str, str]] = []
        sessions = await self.store.list_sessions(limit=100)
        for sess in sessions:
            if sess.get("is_busy"):
                continue
            last_beat_raw = sess.get("last_beat_at")
            if last_beat_raw:
                elapsed = (current_time - datetime.fromisoformat(last_beat_raw)).total_seconds()
                if elapsed < self.session_min_interval_sec:
                    continue

            reply = (await self.session_beat_handler(sess)).strip()
            await self.store.mark_session_beat(sess["session_id"], beat_at=current_time.isoformat())
            if not reply or "[SILENT]" in reply:
                continue
            delivered.append({"session_id": sess["session_id"], "message": reply})
        return delivered
