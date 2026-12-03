"""Generic transport provider abstractions and concrete protocol adapters."""

from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
    TransportError,
)
from transports.cli_runner import CliRawOutput, CliSubprocessProvider
from transports.custom_loader import load_custom_providers
from transports.mcp_client import McpClientProvider
from transports.media_pool import GateCheckFailedError, MediaPoolProvider, MediaProcessPool
from transports.openai_compat import OpenAICompatProvider
from transports.registry_loader import instantiate_provider_from_spec, sync_router_from_registry

__all__ = [
    "BaseProvider",
    "CliRawOutput",
    "CliSubprocessProvider",
    "GateCheckFailedError",
    "McpClientProvider",
    "MediaPoolProvider",
    "MediaProcessPool",
    "NonRetryableTransportError",
    "OpenAICompatProvider",
    "RetryableTransportError",
    "TransportError",
    "instantiate_provider_from_spec",
    "load_custom_providers",
    "sync_router_from_registry",
]
