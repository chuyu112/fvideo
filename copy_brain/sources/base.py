from __future__ import annotations

from typing import Protocol, runtime_checkable

from copy_brain.models import ReferenceBundle


@runtime_checkable
class ReferenceSource(Protocol):
    """Protocol for zero-token reference video/screenshot bundle discovery sources."""

    source_type: str

    async def discover(self) -> list[ReferenceBundle]:
        """Discover reference bundles and compute deterministic SHA-256 hashes."""
        ...
