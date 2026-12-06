from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Sequence
from typing import Any

from copy_brain.config import CopyBrainConfig
from copy_brain.deconstructor import scan_and_deconstruct_all
from copy_brain.reflection import check_reflection_readiness, run_reflection
from copy_brain.sources import GoogleDriveSource, LocalFolderSource, ReferenceSource
from copy_brain.store import CopyBrainStore
from kernel.guard import GuardedExecutor


class CopyBrainScheduler:
    """
    Zero-Token Periodic Watchdog for CopyBrain.

    Each tick performs deterministic hash-based reference scanning and DB metric counting;
    LLMs are invoked ONLY when unseen reference bundles exist or reflection threshold is met.
    """

    def __init__(
        self,
        store: CopyBrainStore,
        executor: GuardedExecutor,
        config: CopyBrainConfig,
        *,
        sources: Sequence[ReferenceSource] | None = None,
    ) -> None:
        self.store = store
        self.executor = executor
        self.config = config
        self._explicit_sources = list(sources) if sources is not None else None
        self._stop_event = asyncio.Event()
        self._running = False

    def _resolve_sources(self) -> list[ReferenceSource]:
        if self._explicit_sources is not None:
            return self._explicit_sources
        srcs: list[ReferenceSource] = [LocalFolderSource(self.config.inbox_refs, source_type="local")]
        if self.config.gdrive_remote:
            srcs.append(GoogleDriveSource(self.config.gdrive_mirror, remote=self.config.gdrive_remote))
        return srcs

    async def run_once(self) -> dict[str, Any]:
        """Execute a single zero-token scan + readiness check tick."""
        scan_result = await scan_and_deconstruct_all(
            self._resolve_sources(),
            self.executor,
            self.store,
        )
        readiness = await check_reflection_readiness(self.store, self.config)
        if readiness["ready"]:
            reflection_result = await run_reflection(
                self.store,
                self.executor,
                self.config,
                force=False,
            )
        else:
            reflection_result = {
                "triggered": False,
                "readiness": readiness,
                "reason": readiness["reason"],
                "proposal": None,
            }
        return {
            "scan": scan_result,
            "reflection": reflection_result,
        }

    async def start(self) -> None:
        self._stop_event.clear()
        self._running = True
        try:
            while not self._stop_event.is_set():
                try:
                    await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Keep watchdog resilient on transient errors; next tick retries cleanly.
                    pass
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(
                        self._stop_event.wait(),
                        timeout=max(10, int(self.config.watch_interval_sec)),
                    )
        finally:
            self._running = False

    def stop(self) -> None:
        self._stop_event.set()
