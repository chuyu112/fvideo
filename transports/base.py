from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kernel.models import CapabilityRequest, CapabilityResult


class TransportError(RuntimeError):
    """Base error for all external transport providers with explicit retryability."""

    retryable: bool = False

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        if retryable is not None:
            self.retryable = retryable


class RetryableTransportError(TransportError):
    """Transient errors eligible for bounded retry or failover (429, 5xx, network timeout)."""

    retryable: bool = True


class NonRetryableTransportError(TransportError):
    """Deterministic client/auth/policy errors that must not be retried blindly (400, 401, policy block)."""

    retryable: bool = False


class BaseProvider(ABC):
    """Unified provider contract shared by all pluggable transport adapters."""

    name: str

    @abstractmethod
    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        raise NotImplementedError

    async def poll_status(self, external_task_id: str) -> CapabilityResult | None:
        """Optional polling hook for asynchronous generation tasks."""
        return None

    async def aclose(self) -> None:
        """Optional resource cleanup hook for persistent clients."""
        return None
