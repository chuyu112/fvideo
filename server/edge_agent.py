from __future__ import annotations

import hmac
import os
import sys
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import TransportError
from transports.cli_runner import BUILTIN_PARSERS, CliSubprocessProvider

DEFAULT_ALLOWED_BINARIES = {
    "agy",
    "codex",
    "dreamina-canvas",
    "ffmpeg",
    "ffprobe",
    "python3",
    Path(sys.executable).name,
}


class EdgeExecutePayload(BaseModel):
    provider_name: str
    command: list[str]
    parser: Literal["agy_print", "codex_exec", "json_stdout"] = "json_stdout"
    stdin_field: str | None = "prompt"
    use_output_file: bool = False
    request: CapabilityRequest


def create_edge_agent_app(
    *,
    token_env: str = "EDGE_AUTH_TOKEN",
    allowed_binaries: set[str] | None = None,
) -> FastAPI:
    """
    Remote Edge Worker execution node skeleton:
    Safely bridges server-side Control Plane requests to desktop-authenticated CLIs
    over Bearer-authenticated HTTP or WebSocket channels with strict binary allowlisting.
    """
    whitelist = set(allowed_binaries or DEFAULT_ALLOWED_BINARIES)
    edge_app = FastAPI(title="Agent Platform Edge Worker", version="0.1.0")

    def _verify_token(raw_header: str | None) -> None:
        expected = os.environ.get(token_env, "").strip()
        if not expected:
            raise HTTPException(status_code=503, detail=f"Edge node missing {token_env}")
        if not raw_header or not raw_header.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing Bearer token")
        provided = raw_header.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=403, detail="Invalid Edge auth token")

    async def require_auth(authorization: str | None = Header(default=None)) -> None:
        _verify_token(authorization)

    def _validate_command(command: list[str]) -> None:
        if not command:
            raise HTTPException(status_code=400, detail="Empty command")
        exe_name = Path(command[0]).name
        if exe_name not in whitelist and command[0] not in whitelist:
            raise HTTPException(
                status_code=403,
                detail=f"Binary '{command[0]}' is not in Edge allowlist",
            )

    async def _execute_payload(payload: EdgeExecutePayload) -> CapabilityResult:
        _validate_command(payload.command)
        if payload.parser not in BUILTIN_PARSERS:
            raise HTTPException(status_code=400, detail=f"Unsupported parser: {payload.parser}")
        runner = CliSubprocessProvider(
            name=payload.provider_name,
            command=payload.command,
            parser=payload.parser,
            stdin_field=payload.stdin_field,
            use_output_file=payload.use_output_file,
            mode="local",
        )
        return await runner.invoke(payload.request)

    @edge_app.get("/api/v1/edge/health")
    async def edge_health(_: None = Depends(require_auth)) -> dict[str, object]:
        return {"status": "ok", "allowed_binaries": sorted(whitelist)}

    @edge_app.post("/api/v1/edge/execute")
    async def edge_execute(
        payload: EdgeExecutePayload,
        _: None = Depends(require_auth),
    ) -> CapabilityResult:
        try:
            return await _execute_payload(payload)
        except TransportError as exc:
            code = exc.status_code or (502 if exc.retryable else 400)
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @edge_app.websocket("/api/v1/edge/ws")
    async def edge_websocket(ws: WebSocket) -> None:
        auth_header = ws.headers.get("authorization")
        try:
            _verify_token(auth_header)
        except HTTPException:
            await ws.close(code=4401)
            return

        await ws.accept()
        try:
            while True:
                raw = await ws.receive_json()
                req_id = raw.get("request_id")
                try:
                    payload = EdgeExecutePayload.model_validate(raw["payload"])
                    res = await _execute_payload(payload)
                    await ws.send_json(
                        {"request_id": req_id, "ok": True, "result": res.model_dump(mode="json")}
                    )
                except Exception as exc:
                    await ws.send_json({"request_id": req_id, "ok": False, "error": str(exc)})
        except WebSocketDisconnect:
            return

    return edge_app


edge_app = create_edge_agent_app()
