from __future__ import annotations

import json
import os
import re
from typing import Any, Literal

import httpx
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Structured LLM output must be a JSON object")
    return parsed


class OpenAICompatProvider(BaseProvider):
    """
    Generic OpenAI-compatible Chat Completions provider via httpx.AsyncClient.
    - Reads API keys strictly from environment variables (never hardcoded).
    - Supports strict JSON output parsing & JSON Schema validation.
    - Computes token usage and USD cost.
    - Classifies 429/5xx/timeouts as RetryableTransportError and 400/401/403/422 as NonRetryableTransportError.
    """

    def __init__(
        self,
        name: str,
        *,
        model: str,
        base_url: str | None = None,
        base_url_env: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        input_cost_per_1m: float = 0.0,
        output_cost_per_1m: float = 0.0,
        timeout_sec: float = 120.0,
        structured_mode: Literal["json_schema", "json_object"] = "json_schema",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self._base_url = base_url
        self.base_url_env = base_url_env
        self.api_key_env = api_key_env
        self.input_cost_per_1m = input_cost_per_1m
        self.output_cost_per_1m = output_cost_per_1m
        self.timeout_sec = timeout_sec
        self.structured_mode = structured_mode
        self._external_client = http_client is not None
        self._client = http_client

    def _resolve_base_url(self) -> str:
        url = (os.environ.get(self.base_url_env, "") if self.base_url_env else "") or (self._base_url or "")
        url = url.strip().rstrip("/")
        if not url:
            raise NonRetryableTransportError(f"{self.name}: missing base_url configuration")
        return url

    def _resolve_api_key(self) -> str:
        key = os.environ.get(self.api_key_env, "").strip()
        if not key:
            raise NonRetryableTransportError(
                f"{self.name}: environment variable {self.api_key_env} is not set",
                status_code=401,
            )
        return key

    def _get_client(self, timeout_sec: float) -> httpx.AsyncClient:
        if self._client is not None:
            return self._client
        return httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec))

    @staticmethod
    def _build_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
        if isinstance(payload.get("messages"), list) and payload["messages"]:
            return list(payload["messages"])
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise NonRetryableTransportError("Request payload must contain 'messages' or non-empty 'prompt'")
        messages: list[dict[str, Any]] = []
        if payload.get("system_prompt"):
            messages.append({"role": "system", "content": str(payload["system_prompt"])})
        messages.append({"role": "user", "content": prompt})
        return messages

    def _compute_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        cost = (
            prompt_tokens * self.input_cost_per_1m + completion_tokens * self.output_cost_per_1m
        ) / 1_000_000.0
        return round(cost, 8)

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        base_url = self._resolve_base_url()
        api_key = self._resolve_api_key()
        messages = self._build_messages(req.payload)

        want_structured = req.capability == CapabilityType.LLM_STRUCTURED or req.output_schema is not None
        body: dict[str, Any] = {
            "model": req.payload.get("model") or self.model,
            "messages": messages,
            "temperature": req.payload.get("temperature", 0.2 if want_structured else 0.7),
        }
        if "max_tokens" in req.payload:
            body["max_tokens"] = int(req.payload["max_tokens"])

        if want_structured:
            if self.structured_mode == "json_schema" and req.output_schema:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "structured_response",
                        "strict": True,
                        "schema": req.output_schema,
                    },
                }
            else:
                body["response_format"] = {"type": "json_object"}

        timeout = float(req.timeout_sec or self.timeout_sec)
        client = self._get_client(timeout)
        endpoint = f"{base_url}/chat/completions"

        try:
            resp = await client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise RetryableTransportError(f"{self.name}: request timed out ({exc})") from exc
        except httpx.RequestError as exc:
            raise RetryableTransportError(f"{self.name}: network error ({exc})") from exc
        finally:
            if not self._external_client and self._client is None:
                await client.aclose()

        status = resp.status_code
        if status == 429 or 500 <= status < 600:
            raise RetryableTransportError(
                f"{self.name}: upstream transient HTTP {status}: {resp.text[:300]}",
                status_code=status,
            )
        if status >= 400:
            raise NonRetryableTransportError(
                f"{self.name}: upstream client/auth HTTP {status}: {resp.text[:300]}",
                status_code=status,
            )

        try:
            envelope = resp.json()
            choice = (envelope.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            content = msg.get("content") or ""
        except Exception as exc:
            raise RetryableTransportError(f"{self.name}: malformed response JSON ({exc})") from exc

        raw_usage = envelope.get("usage") or {}
        prompt_tokens = int(raw_usage.get("prompt_tokens", 0))
        completion_tokens = int(raw_usage.get("completion_tokens", 0))
        total_tokens = int(raw_usage.get("total_tokens", prompt_tokens + completion_tokens))
        usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }
        cost_usd = self._compute_cost(prompt_tokens, completion_tokens)

        if want_structured:
            try:
                structured_data = _extract_json_object(content)
                if req.output_schema:
                    jsonschema_validate(instance=structured_data, schema=req.output_schema)
            except (ValueError, json.JSONDecodeError, JsonSchemaValidationError) as exc:
                raise RetryableTransportError(
                    f"{self.name}: structured JSON validation failed ({exc})"
                ) from exc
            data = structured_data
        else:
            data = {"content": content, "tool_calls": msg.get("tool_calls")}

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=data,
            cost_usd=cost_usd,
            usage=usage,
        )

    async def aclose(self) -> None:
        if self._client is not None and not self._external_client:
            await self._client.aclose()
            self._client = None
