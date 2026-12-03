from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import BaseProvider


class MockSuccessProvider(BaseProvider):
    """Deterministic mock provider supporting latency simulation, artifacts, and call tracking."""

    def __init__(
        self,
        name: str = "mock.primary",
        *,
        delay_sec: float = 0.0,
        cost_usd: float = 0.05,
        artifact_dir: Path | None = None,
        response_factory: Any = None,
    ) -> None:
        self.name = name
        self.delay_sec = delay_sec
        self.cost_usd = cost_usd
        self.artifact_dir = artifact_dir
        self.response_factory = response_factory
        self.calls: list[CapabilityRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0

    @property
    def call_count(self) -> int:
        return len(self.calls)

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls.append(req)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay_sec > 0:
                await asyncio.sleep(self.delay_sec)

            if self.response_factory is not None:
                return await self.response_factory(req)

            data: dict[str, Any] = {
                "provider": self.name,
                "run_id": req.run_id,
                "echo": req.payload,
            }
            artifact_uri: str | None = None
            if self.artifact_dir is not None and req.artifact_path_field:
                self.artifact_dir.mkdir(parents=True, exist_ok=True)
                out_file = self.artifact_dir / f"{req.run_id}_{req.node_name}_{len(self.calls)}.bin"
                out_file.write_bytes(f"artifact:{req.run_id}:{req.payload}".encode())
                artifact_uri = str(out_file)
                data[req.artifact_path_field] = artifact_uri

            return CapabilityResult(
                status="completed",
                provider=self.name,
                data=data,
                artifact_uri=artifact_uri,
                cost_usd=self.cost_usd,
            )
        finally:
            self.in_flight -= 1


class MockFailingProvider(BaseProvider):
    """Simulates failures, timeouts, or schema violations to verify retries and circuit breaking."""

    def __init__(
        self,
        name: str = "mock.failing",
        *,
        mode: str = "error",  # "error" | "timeout" | "bad_schema"
        fail_times: int | None = None,
        delay_sec: float = 0.0,
    ) -> None:
        self.name = name
        self.mode = mode
        self.fail_times = fail_times
        self.delay_sec = delay_sec
        self.call_count = 0

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.call_count += 1
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)

        should_fail = self.fail_times is None or self.call_count <= self.fail_times
        if should_fail:
            if self.mode == "timeout":
                raise TimeoutError(f"{self.name} timed out")
            if self.mode == "bad_schema":
                return CapabilityResult(
                    status="completed",
                    provider=self.name,
                    data={"invalid_field": "does_not_match_schema"},
                )
            raise RuntimeError(f"{self.name} simulated failure #{self.call_count}")

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={"recovered": True, "provider": self.name, "call": self.call_count},
        )


class MockAsyncPollingProvider(BaseProvider):
    """Simulates async media generation jobs that return pending_poll and finish after N polls."""

    def __init__(
        self,
        name: str = "mock.async_video",
        *,
        polls_until_done: int = 2,
        submit_delay_sec: float = 0.005,
    ) -> None:
        self.name = name
        self.polls_until_done = polls_until_done
        self.submit_delay_sec = submit_delay_sec
        self.tasks: dict[str, dict[str, Any]] = {}
        self.submit_count = 0

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if self.submit_delay_sec > 0:
            await asyncio.sleep(self.submit_delay_sec)
        self.submit_count += 1
        task_id = f"ext_{req.run_id}_{self.submit_count}"
        self.tasks[task_id] = {
            "run_id": req.run_id,
            "item_id": req.payload.get("item_id"),
            "polls": 0,
            "done": False,
        }
        return CapabilityResult(
            status="pending_poll",
            provider=self.name,
            external_task_id=task_id,
            poll_after_sec=1,
            data={"task_id": task_id, "item_id": req.payload.get("item_id")},
        )

    async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
        rec = self.tasks.get(external_task_id)
        if not rec:
            return None
        rec["polls"] += 1
        if rec["polls"] >= self.polls_until_done:
            rec["done"] = True
            return CapabilityResult(
                status="completed",
                provider=self.name,
                external_task_id=external_task_id,
                artifact_uri=f"mock://videos/{rec['item_id']}.mp4",
                data={"item_id": rec["item_id"], "video_uri": f"mock://videos/{rec['item_id']}.mp4"},
                cost_usd=0.25,
            )
        return CapabilityResult(
            status="pending_poll",
            provider=self.name,
            external_task_id=external_task_id,
            data={"progress": int(rec["polls"] * 100 / self.polls_until_done)},
        )
