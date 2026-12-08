"""Moonshot Kimi (Kimi K2.5) multimodal video analysis custom plugin.

Supports native MP4 video understanding over Moonshot's OpenAI-compatible Chat Completions API:
  POST https://api.moonshot.cn/v1/chat/completions
with `video_url` (`data:video/mp4;base64,...`) and selectable reasoning depth:
  - `low` (Instant mode): `thinking={"type": "disabled"}`, `temperature=0.6`
  - `medium` / `high` / `xhigh` (Thinking mode): `thinking={"type": "enabled"}`, `temperature=1.0`

Credentials are loaded in priority order (never committed to Git):
  1. Request payload `api_key`
  2. Local studio config `workspace/fvideo_app/kimi_vision_config.json`
  3. Environment variables `KIMI_API_KEY` or `MOONSHOT_API_KEY`
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import httpx
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

KIMI_DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
KIMI_DEFAULT_VISION_MODEL = "kimi-k2.5"
# Compress videos larger than 12 MB into a lightweight proxy MP4 before Base64 encoding
_MAX_RAW_VIDEO_BYTES = 12 * 1024 * 1024


def _default_kimi_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "workspace" / "fvideo_app" / "kimi_vision_config.json"


def load_kimi_vision_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or _default_kimi_config_path()
    file_cfg: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                file_cfg = raw
        except Exception:
            file_cfg = {}

    api_key = (
        str(file_cfg.get("api_key") or "").strip()
        or os.environ.get("KIMI_API_KEY", "").strip()
        or os.environ.get("MOONSHOT_API_KEY", "").strip()
    )
    base_url = (
        str(file_cfg.get("base_url") or "").strip()
        or os.environ.get("KIMI_BASE_URL", "").strip()
        or KIMI_DEFAULT_BASE_URL
    ).rstrip("/")
    return {
        "api_key": api_key,
        "base_url": base_url,
        "configured": bool(api_key),
    }


def save_kimi_vision_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    path = config_path or _default_kimi_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except Exception:
            existing = {}

    if api_key is not None:
        existing["api_key"] = api_key.strip()
    if base_url is not None and base_url.strip():
        existing["base_url"] = base_url.strip().rstrip("/")

    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_kimi_vision_config(path)


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(text[start : end + 1])
        else:
            raise
    if not isinstance(parsed, dict):
        raise ValueError("Kimi structured output must be a JSON object")
    return parsed


async def _encode_video_data_url(video_path: Path) -> str:
    if not video_path.is_file():
        raise NonRetryableTransportError(f"待分析的视频文件不存在: {video_path}")

    if video_path.stat().st_size <= _MAX_RAW_VIDEO_BYTES:
        b64 = base64.b64encode(video_path.read_bytes()).decode("ascii")
        return f"data:video/mp4;base64,{b64}"

    # Large video: build a compact 480p MP4 proxy so Moonshot HTTP payload stays fast and within limits
    fd, tmp_name = tempfile.mkstemp(prefix="kimi_vid_proxy_", suffix=".mp4")
    os.close(fd)
    tmp_proxy = Path(tmp_name)
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-vf",
            "scale='min(480,iw)':-2",
            "-r",
            "8",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "31",
            "-c:a",
            "aac",
            "-b:a",
            "48k",
            str(tmp_proxy),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0 or not tmp_proxy.is_file() or tmp_proxy.stat().st_size == 0:
            raise RetryableTransportError(
                f"压缩 Kimi 视频代理失败: {err.decode(errors='ignore')[:240]}"
            )
        b64 = base64.b64encode(tmp_proxy.read_bytes()).decode("ascii")
        return f"data:video/mp4;base64,{b64}"
    finally:
        tmp_proxy.unlink(missing_ok=True)


class KimiVisionProvider(BaseProvider):
    """Moonshot Kimi K2.5 native video understanding provider (`kimi.vision`)."""

    name = "kimi.vision"

    def __init__(self, *, config_path: Path | None = None) -> None:
        self._config_path = config_path

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        cfg = load_kimi_vision_config(self._config_path)
        api_key = str(req.payload.get("api_key") or cfg["api_key"] or "").strip()
        if not api_key:
            raise NonRetryableTransportError(
                "尚未配置 Kimi API 密钥：请在右侧参数面板点击「Kimi 密钥」填入 Moonshot API Key（或设置环境变量 KIMI_API_KEY）"
            )

        raw_model = str(req.payload.get("model") or KIMI_DEFAULT_VISION_MODEL).strip()
        model = raw_model.removeprefix("kimi:").strip() or KIMI_DEFAULT_VISION_MODEL
        effort = str(req.payload.get("reasoning_effort") or "high").strip().lower()
        use_thinking = effort not in {"low", "instant", "none", "off"}

        video_str = str(req.payload.get("video_path") or (req.input_files[0] if req.input_files else "")).strip()
        if not video_str:
            raise NonRetryableTransportError("Kimi 视频拆解缺少本地视频路径 (video_path)")

        prompt = str(req.payload.get("prompt") or "").strip()
        if not prompt:
            raise NonRetryableTransportError("Kimi 视频拆解缺少提示词 (prompt)")

        if req.output_schema:
            schema_str = json.dumps(req.output_schema, ensure_ascii=False)
            prompt = (
                f"{prompt}\n\n[STRICT JSON SCHEMA]\n"
                "只允许输出一个合法 JSON 对象（严禁使用 Markdown 代码块包裹，严禁输出额外解释），"
                f"字段必须严格符合以下 JSON Schema：\n{schema_str}"
            )

        video_data_url = await _encode_video_data_url(Path(video_str))
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "video_url", "video_url": {"url": video_data_url}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "max_tokens": int(req.payload.get("max_tokens") or (8192 if use_thinking else 4096)),
        }
        if use_thinking:
            # Moonshot Kimi K2.5 thinking mode requires temperature=1.0
            body["temperature"] = 1.0
            body["thinking"] = {"type": "enabled"}
        else:
            body["temperature"] = 0.6
            body["thinking"] = {"type": "disabled"}

        endpoint = f"{cfg['base_url']}/chat/completions"
        timeout = float(req.timeout_sec or 300.0)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
        except httpx.TimeoutException as exc:
            raise RetryableTransportError(f"Kimi 视频分析请求超时: {exc}") from exc
        except httpx.HTTPError as exc:
            raise RetryableTransportError(f"Kimi 视频分析网络异常: {exc}") from exc

        if resp.status_code in {401, 403}:
            raise NonRetryableTransportError(
                f"Kimi API 密钥无效 (HTTP {resp.status_code})：请点击右侧「Kimi 密钥」检查 Moonshot API Key"
            )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RetryableTransportError(
                f"Kimi 服务端繁忙 (HTTP {resp.status_code}): {resp.text[:240]}"
            )
        if resp.status_code >= 400:
            raise NonRetryableTransportError(
                f"Kimi 请求参数报错 (HTTP {resp.status_code}): {resp.text[:260]}"
            )

        envelope = resp.json()
        choice = (envelope.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "").strip()
        usage_raw = envelope.get("usage") or {}

        if req.output_schema:
            try:
                parsed = _extract_json_dict(content)
                jsonschema_validate(instance=parsed, schema=req.output_schema)
            except (ValueError, json.JSONDecodeError, JsonSchemaValidationError) as exc:
                raise RetryableTransportError(f"Kimi 返回 JSON 未通过 Schema 校验: {exc}") from exc
            data = parsed
        else:
            data = {"content": content, "reasoning_content": msg.get("reasoning_content")}

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data=data,
            usage={
                "prompt_tokens": int(usage_raw.get("prompt_tokens", 0)),
                "completion_tokens": int(usage_raw.get("completion_tokens", 0)),
                "total_tokens": int(usage_raw.get("total_tokens", 0)),
                "model": model,
                "thinking": use_thinking,
            },
        )


def build_providers() -> list[BaseProvider]:
    return [KimiVisionProvider()]
