from __future__ import annotations

import uuid
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import BaseProvider, NonRetryableTransportError
from transports.mcp_client import McpClientProvider

LIBTV_MCP_URL = "https://mcp.liblib.tv/mcp"
LIBTV_AUTH_ENV = "LIBTV_MCP_TOKEN"


class LibTvMcpAdapter(BaseProvider):
    """
    Thin capability adapter over `McpClientProvider` for LibTV Remote MCP (`https://mcp.liblib.tv/mcp`).
    Maps abstract image/video capabilities to verified LibTV MCP tools (`create_node`, `generate_video`,
    `generation_submit`, `task_status`) and read-only discovery (`doctor`, `search_models`, `get_model`).
    Auth token is read strictly from `LIBTV_MCP_TOKEN` env var; never extracts external client OAuth files.
    """

    def __init__(
        self,
        name: str,
        *,
        default_model: str,
        modality: str,
        url: str = LIBTV_MCP_URL,
        auth_token_env: str | None = LIBTV_AUTH_ENV,
        mcp_client: McpClientProvider | None = None,
    ) -> None:
        self.name = name
        self.default_model = default_model
        self.modality = modality
        self.mcp = mcp_client or McpClientProvider(
            name=f"{name}.mcp",
            transport="streamable_http",
            url=url,
            auth_token_env=auth_token_env,
            connect_timeout_sec=20.0,
            call_timeout_sec=180.0,
        )

    @staticmethod
    def _make_idempotency_key(req: CapabilityRequest) -> str:
        explicit = req.payload.get("idempotency_key") or req.payload.get("idempotencyKey")
        if isinstance(explicit, str) and len(explicit.strip()) >= 8:
            return explicit.strip()
        raw = f"{req.run_id}:{req.node_name}:{uuid.uuid4().hex[:12]}"
        return raw[:200]

    def build_mcp_call(self, req: CapabilityRequest) -> tuple[str, dict[str, Any]]:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()

        if action == "doctor":
            return "doctor", {}
        if action == "search_models":
            args: dict[str, Any] = {"action": "search"}
            if payload.get("node_type") or self.modality:
                args["nodeType"] = str(payload.get("node_type") or self.modality)
            if payload.get("query"):
                args["query"] = str(payload["query"])
            return "search_models", args
        if action == "get_model":
            return "get_model", {"model": str(payload.get("model") or self.default_model)}

        model = str(payload.get("model") or self.default_model)
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise NonRetryableTransportError(f"{self.name}: payload.prompt is required")

        idem_key = self._make_idempotency_key(req)
        params = dict(payload.get("params") or {})

        if req.capability == CapabilityType.IMAGE_GENERATE:
            params.setdefault("count", 1)
            params.setdefault("quality", str(payload.get("quality") or "2K"))
            params.setdefault("ratio", str(payload.get("ratio") or "16:9"))
            if payload.get("use_generation_submit"):
                project_id = str(payload.get("project_id") or "").strip()
                if not project_id:
                    raise NonRetryableTransportError(f"{self.name}: project_id is required for generation_submit")
                return "generation_submit", {
                    "project_id": project_id,
                    "idempotency_key": idem_key,
                    "kind": "image",
                    "request": {"model": model, "prompt": prompt, "params": params},
                }

            args = {
                "name": str(payload.get("name") or f"{req.node_name}_image"),
                "nodeType": "image",
                "model": model,
                "prompt": prompt,
                "params": params,
                "idempotencyKey": idem_key,
                "run": bool(payload.get("run", False)),
            }
            if payload.get("project_id"):
                args["projectId"] = str(payload["project_id"])
            if payload.get("left"):
                args["left"] = [str(x) for x in payload["left"]]
            return "create_node", args

        if req.capability == CapabilityType.VIDEO_GENERATE:
            params.setdefault("count", 1)
            params.setdefault("duration", int(payload.get("duration", 5)))
            if "resolution" not in params and payload.get("resolution"):
                params["resolution"] = str(payload["resolution"])
            if "ratio" not in params and payload.get("ratio"):
                params["ratio"] = str(payload["ratio"])
            if self.default_model.startswith("star-video2.5") and "enableSound" not in params:
                params["enableSound"] = str(payload.get("enable_sound", "on"))

            args = {
                "name": str(payload.get("name") or f"{req.node_name}_video"),
                "prompt": prompt,
                "model": model,
                "intent": str(payload.get("intent") or "generate"),
                "params": params,
                "run": bool(payload.get("run", False)),
                "idempotencyKey": idem_key,
            }
            if payload.get("project_id"):
                args["projectId"] = str(payload["project_id"])
            if payload.get("start_frame_node"):
                args["startFrameNode"] = str(payload["start_frame_node"])
            if payload.get("end_frame_node"):
                args["endFrameNode"] = str(payload["end_frame_node"])
            if payload.get("reference_image_nodes"):
                args["referenceImageNodes"] = [str(x) for x in payload["reference_image_nodes"]]
            if payload.get("reference_audio_nodes"):
                args["referenceAudioNodes"] = [str(x) for x in payload["reference_audio_nodes"]]
            if payload.get("reference_video_nodes"):
                args["referenceVideoNodes"] = [str(x) for x in payload["reference_video_nodes"]]
            return "generate_video", args

        raise NonRetryableTransportError(f"{self.name}: unsupported capability {req.capability.value}")

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if str(req.payload.get("action") or "").strip().lower() == "list_tools":
            tools = await self.mcp.list_tools()
            return CapabilityResult(status="completed", provider=self.name, data={"tools": tools})

        tool_name, arguments = self.build_mcp_call(req)
        timeout = float(req.timeout_sec or self.mcp.call_timeout_sec)
        data = await self.mcp.call_tool(tool_name, arguments, timeout_sec=timeout)

        task_id = data.get("task_id") or data.get("taskId") or data.get("external_task_id")
        if isinstance(task_id, str) and task_id.strip() and str(data.get("status") or "").lower() not in {
            "completed",
            "succeeded",
            "done",
        }:
            return CapabilityResult(
                status="pending_poll",
                provider=self.name,
                data=data,
                external_task_id=task_id.strip(),
                poll_after_sec=10,
            )

        artifact_uri = data.get("artifact_uri") if isinstance(data.get("artifact_uri"), str) else None
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=data,
            artifact_uri=artifact_uri,
        )

    async def poll_status(
        self,
        external_task_id: str,
        *,
        project_id: str | None = None,
    ) -> CapabilityResult | None:
        args: dict[str, Any] = {"task_id": external_task_id}
        if project_id:
            args["project_id"] = project_id
        data = await self.mcp.call_tool("task_status", args, timeout_sec=30.0)
        state = str(data.get("status") or data.get("state") or "").lower()
        if state in {"succeeded", "completed", "done", "success"}:
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data=data,
                artifact_uri=data.get("artifact_uri") if isinstance(data.get("artifact_uri"), str) else None,
            )
        if state in {"failed", "error", "cancelled", "canceled"}:
            raise NonRetryableTransportError(f"{self.name}: LibTV task {external_task_id} ended with '{state}'")
        return None


def build_providers() -> list[BaseProvider]:
    return [
        LibTvMcpAdapter(
            name="libtv.seedream",
            default_model="doubao-seedream-5-5",
            modality="image",
        ),
        LibTvMcpAdapter(
            name="libtv.seedance25",
            default_model="star-video2.5",
            modality="video",
        ),
        LibTvMcpAdapter(
            name="libtv.magi2",
            default_model="magi-2",
            modality="video",
        ),
    ]
