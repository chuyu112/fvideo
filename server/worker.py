from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

from kernel.graph import GraphScheduler
from kernel.guard import GuardedExecutor
from kernel.heartbeat import DualHeartbeatService
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from transports.base import NonRetryableTransportError, RetryableTransportError
from transports.registry_loader import sync_router_from_registry
from workflows import register_all_workflows

logger = logging.getLogger("agent_platform.worker")


async def default_poll_checker(router: CapabilityRouter, run_record: dict[str, Any]) -> dict[str, Any]:
    """Generic async task polling bridge invoking `provider.poll_status(external_task_id)`."""
    meta = run_record.get("poll_meta") or {}
    provider_name = meta.get("provider")
    task_id = meta.get("external_task_id")
    if not provider_name or not task_id:
        return {"status": "failed", "error": "POLLING 任务缺少 provider 或 external_task_id"}

    snap = router._snapshot
    provider = snap.providers.get(provider_name)
    if provider is None:
        return {"status": "pending", "error": f"provider '{provider_name}' not registered"}

    try:
        polled = await provider.poll_status(str(task_id))
    except NonRetryableTransportError as exc:
        return {"status": "failed", "provider": provider_name, "external_task_id": str(task_id), "error": str(exc)}
    except RetryableTransportError as exc:
        return {"status": "pending", "provider": provider_name, "external_task_id": str(task_id), "error": str(exc)}

    if polled is None:
        return {"status": "pending", "provider": provider_name, "external_task_id": str(task_id)}
    if polled.status == "completed":
        return {"status": "completed", "provider": provider_name, "external_task_id": str(task_id)}
    if polled.status == "failed":
        err = str(
            (polled.data or {}).get("error")
            or (polled.data or {}).get("failedReason")
            or "远端异步任务执行失败"
        )
        return {"status": "failed", "provider": provider_name, "external_task_id": str(task_id), "error": err}
    return {"status": "pending", "provider": provider_name, "external_task_id": str(task_id)}


async def webhook_alert_hook(kind: str, payload: dict[str, Any]) -> None:
    webhook_url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    logger.warning("Watchdog alert [%s]: %s", kind, payload)
    if not webhook_url:
        return
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            await client.post(webhook_url, json={"event": kind, "payload": payload})
        except httpx.HTTPError as exc:
            logger.error("Failed to push alert webhook: %s", exc)


async def run_worker_daemon(
    db_path: str = "data/platform.db",
    registry_path: str = "plugins/registry.yaml",
    watchdog_interval_sec: int = 30,
) -> None:
    store = StateStore(db_path=db_path)
    await store.init()

    router = CapabilityRouter(registry_path=registry_path)
    sync_router_from_registry(router)

    executor = GuardedExecutor(store, router)
    scheduler = GraphScheduler(store, executor, max_active_runs=100)
    register_all_workflows(scheduler)

    heartbeat = DualHeartbeatService(
        store=store,
        scheduler=scheduler,
        poll_checker=lambda rec: default_poll_checker(router, rec),
        alert_hook=webhook_alert_hook,
        watchdog_interval_sec=watchdog_interval_sec,
    )
    await heartbeat.start()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker_daemon())
