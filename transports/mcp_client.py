from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator
from typing import Any, Literal

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
    TransportError,
)


def _unwrap_leaf_exception(exc: BaseException) -> BaseException:
    """Unwrap single-cause anyio TaskGroup ExceptionGroups to preserve typed TransportErrors."""
    cur = exc
    while isinstance(cur, BaseExceptionGroup) and len(cur.exceptions) >= 1:
        # Prefer any nested TransportError first
        transport_sub = next((sub for sub in cur.exceptions if isinstance(sub, TransportError)), None)
        cur = transport_sub if transport_sub is not None else cur.exceptions[0]
    return cur


def _normalize_tool_result(result: Any) -> dict[str, Any]:
    """Extract structured JSON or text content from an MCP CallToolResult."""
    if getattr(result, "isError", False) or getattr(result, "is_error", False):
        texts = [
            getattr(block, "text", str(block))
            for block in getattr(result, "content", [])
        ]
        raise NonRetryableTransportError(f"MCP tool returned error: {'; '.join(texts)}")

    structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured

    content_blocks = getattr(result, "content", []) or []
    texts: list[str] = []
    for block in content_blocks:
        txt = getattr(block, "text", None)
        if isinstance(txt, str):
            texts.append(txt)

    if len(texts) == 1:
        raw = texts[0].strip()
        if raw.startswith("{") and raw.endswith("}"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        return {"content": texts[0]}

    return {"content": "\n".join(texts), "items": texts}


class McpClientProvider(BaseProvider):
    """
    Standard Model Context Protocol (MCP) provider supporting both:
    - `transport="streamable_http"`: Remote Streamable HTTP MCP endpoints (with env-based auth headers)
    - `transport="stdio"`: Local subprocess MCP servers
    Enforces independent connect/call timeouts and deterministic AsyncExitStack cleanup.
    """

    def __init__(
        self,
        name: str,
        *,
        transport: Literal["streamable_http", "stdio"] = "streamable_http",
        url: str | None = None,
        url_env: str | None = None,
        auth_token_env: str | None = None,
        command: str | None = None,
        args: list[str] | None = None,
        env_vars: list[str] | None = None,
        default_tool: str | None = None,
        connect_timeout_sec: float = 15.0,
        call_timeout_sec: float = 120.0,
        http_client_factory: Any = None,
    ) -> None:
        self.name = name
        self.transport = transport
        self._url = url
        self.url_env = url_env
        self.auth_token_env = auth_token_env
        self.command = command
        self.args = list(args or [])
        self.env_vars = env_vars
        self.default_tool = default_tool
        self.connect_timeout_sec = connect_timeout_sec
        self.call_timeout_sec = call_timeout_sec
        self.http_client_factory = http_client_factory

    def _resolve_url(self) -> str:
        resolved = (os.environ.get(self.url_env, "") if self.url_env else "") or (self._url or "")
        resolved = resolved.strip()
        if not resolved:
            raise NonRetryableTransportError(f"{self.name}: MCP streamable_http url is not configured")
        return resolved

    def _build_stdio_env(self) -> dict[str, str]:
        if self.env_vars is None:
            return dict(os.environ)
        allowed = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONPATH", *self.env_vars}
        return {k: v for k, v in os.environ.items() if k in allowed}

    def _build_http_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.auth_token_env:
            token = os.environ.get(self.auth_token_env, "").strip()
            if not token:
                raise NonRetryableTransportError(
                    f"{self.name}: environment variable {self.auth_token_env} is not set",
                    status_code=401,
                )
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @contextlib.asynccontextmanager
    async def open_session(self) -> AsyncIterator[ClientSession]:
        """Open an isolated MCP session and guarantee transport/process teardown on exit."""
        try:
            async with contextlib.AsyncExitStack() as stack:
                try:
                    async with asyncio.timeout(self.connect_timeout_sec):
                        if self.transport == "stdio":
                            if not self.command:
                                raise NonRetryableTransportError(f"{self.name}: stdio command is required")
                            params = StdioServerParameters(
                                command=self.command,
                                args=self.args,
                                env=self._build_stdio_env(),
                            )
                            streams = await stack.enter_async_context(stdio_client(params))
                        elif self.transport == "streamable_http":
                            target_url = self._resolve_url()
                            headers = self._build_http_headers()
                            if self.http_client_factory is not None:
                                http_client = await stack.enter_async_context(self.http_client_factory(headers))
                            else:
                                http_client = await stack.enter_async_context(
                                    create_mcp_http_client(headers=headers or None)
                                )
                            streams = await stack.enter_async_context(
                                streamable_http_client(target_url, http_client=http_client)
                            )
                        else:
                            raise NonRetryableTransportError(f"Unsupported MCP transport: {self.transport}")

                        read_stream, write_stream = streams[0], streams[1]
                        session = await stack.enter_async_context(
                            ClientSession(
                                read_stream,
                                write_stream,
                                read_timeout_seconds=self.connect_timeout_sec,
                            )
                        )
                        await session.initialize()
                except NonRetryableTransportError:
                    raise
                except TimeoutError as exc:
                    raise RetryableTransportError(
                        f"{self.name}: MCP connection timed out after {self.connect_timeout_sec}s"
                    ) from exc
                except Exception as exc:
                    raise RetryableTransportError(f"{self.name}: MCP connection failed ({exc})") from exc

                yield session
        except BaseExceptionGroup as eg:
            leaf = _unwrap_leaf_exception(eg)
            if isinstance(leaf, TransportError):
                raise leaf from eg
            if isinstance(leaf, TimeoutError):
                raise RetryableTransportError(f"{self.name}: MCP session timed out ({leaf})") from eg
            raise RetryableTransportError(f"{self.name}: MCP session error ({leaf})") from eg

    async def list_tools(self) -> list[dict[str, Any]]:
        async with self.open_session() as session:
            try:
                async with asyncio.timeout(self.call_timeout_sec):
                    res = await session.list_tools()
            except TimeoutError as exc:
                raise RetryableTransportError(f"{self.name}: MCP list_tools timed out") from exc

            tools: list[dict[str, Any]] = []
            for t in getattr(res, "tools", []) or []:
                tools.append(
                    {
                        "name": t.name,
                        "description": getattr(t, "description", "") or "",
                        "input_schema": getattr(t, "inputSchema", None) or getattr(t, "input_schema", None) or {},
                    }
                )
            return tools

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        effective_timeout = timeout_sec or self.call_timeout_sec
        async with self.open_session() as session:
            try:
                async with asyncio.timeout(effective_timeout):
                    raw_res = await session.call_tool(
                        tool_name,
                        arguments or {},
                        read_timeout_seconds=effective_timeout,
                    )
            except NonRetryableTransportError:
                raise
            except TimeoutError as exc:
                raise RetryableTransportError(
                    f"{self.name}: MCP tool '{tool_name}' timed out after {effective_timeout}s"
                ) from exc
            except Exception as exc:
                raise RetryableTransportError(f"{self.name}: MCP tool '{tool_name}' failed ({exc})") from exc

            return _normalize_tool_result(raw_res)

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if req.payload.get("action") == "list_tools":
            tools = await self.list_tools()
            return CapabilityResult(status="completed", provider=self.name, data={"tools": tools})

        tool_name = str(req.payload.get("tool_name") or self.default_tool or "").strip()
        if not tool_name:
            raise NonRetryableTransportError(
                f"{self.name}: MCP invocation requires 'tool_name' in payload or default_tool on provider"
            )
        arguments = req.payload.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {k: v for k, v in req.payload.items() if k != "tool_name"}

        timeout = float(req.timeout_sec or self.call_timeout_sec)
        data = await self.call_tool(tool_name, arguments, timeout_sec=timeout)
        artifact_uri = data.get("artifact_uri") if isinstance(data.get("artifact_uri"), str) else None
        external_task_id = data.get("external_task_id") if isinstance(data.get("external_task_id"), str) else None
        status: Literal["completed", "pending_poll"] = "pending_poll" if external_task_id else "completed"

        return CapabilityResult(
            status=status,
            provider=self.name,
            data=data,
            artifact_uri=artifact_uri,
            external_task_id=external_task_id,
        )
