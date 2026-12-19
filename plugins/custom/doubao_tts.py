"""Volcengine Doubao Speech Synthesis 2.0 (Seed-TTS 2.0 / Seed-ICL 2.0) custom plugin.

Endpoint:
  POST https://openspeech.bytedance.com/api/v3/tts/unidirectional

Supports both Volcengine auth modes:
  1. Single API Key: `X-Api-Key` + `X-Api-Resource-Id` (`seed-tts-2.0` / `seed-icl-2.0`)
  2. Classic AppID + Access Token: `X-Api-App-Id` + `X-Api-Access-Key` + `X-Api-Resource-Id`

Credentials are loaded from (in priority order):
  1. Request payload (`api_key` or `app_id` + `access_key`)
  2. Local non-committed studio config `workspace/fvideo_app/doubao_tts_config.json`
  3. Environment variables (`VOLC_TTS_API_KEY` / `DOUBAO_TTS_API_KEY`, or
     `VOLC_TTS_APP_ID` + `VOLC_TTS_ACCESS_KEY`)
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path
from typing import Any

import httpx

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

DOUBAO_TTS_ENDPOINT = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"

# Verified Volcengine Seed-TTS 2.0 (`_uranus_bigtts`) preset voices
DOUBAO_TTS_2_SPEAKERS: list[dict[str, str]] = [
    {"id": "zh_female_vv_uranus_bigtts", "label": "Vivi 2.0（自然女声·默认）", "lang": "zh"},
    {"id": "zh_female_xiaohe_uranus_bigtts", "label": "小何 2.0（亲切顾问女声）", "lang": "zh"},
    {"id": "zh_female_cancan_uranus_bigtts", "label": "知性灿灿 2.0（高级讲解女声）", "lang": "zh"},
    {"id": "zh_female_qingxinnvsheng_uranus_bigtts", "label": "清新女声 2.0", "lang": "zh"},
    {"id": "zh_female_shuangkuaisisi_uranus_bigtts", "label": "爽快思思 2.0（干脆利落）", "lang": "zh"},
    {"id": "zh_female_linjianvhai_uranus_bigtts", "label": "邻家女孩 2.0（温暖聊天）", "lang": "zh"},
    {"id": "zh_female_tianmeixiaoyuan_uranus_bigtts", "label": "甜美小源 2.0", "lang": "zh"},
    {"id": "zh_female_kefunvsheng_uranus_bigtts", "label": "暖阳女声 2.0（舒缓旁白）", "lang": "zh"},
    {"id": "zh_male_m191_uranus_bigtts", "label": "云舟 2.0（沉稳男声）", "lang": "zh"},
    {"id": "zh_male_taocheng_uranus_bigtts", "label": "小天 2.0（青年男声）", "lang": "zh"},
    {"id": "zh_male_liufei_uranus_bigtts", "label": "刘飞 2.0（大气旁白男声）", "lang": "zh"},
    {"id": "en_female_dacey_uranus_bigtts", "label": "Dacey 2.0（英文女声）", "lang": "en"},
    {"id": "en_male_tim_uranus_bigtts", "label": "Tim 2.0（英文男声）", "lang": "en"},
]


def _default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "workspace" / "fvideo_app" / "doubao_tts_config.json"


def load_doubao_tts_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or _default_config_path()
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
        or os.environ.get("VOLC_TTS_API_KEY", "").strip()
        or os.environ.get("DOUBAO_TTS_API_KEY", "").strip()
    )
    app_id = (
        str(file_cfg.get("app_id") or "").strip()
        or os.environ.get("VOLC_TTS_APP_ID", "").strip()
        or os.environ.get("DOUBAO_TTS_APP_ID", "").strip()
    )
    access_key = (
        str(file_cfg.get("access_key") or "").strip()
        or os.environ.get("VOLC_TTS_ACCESS_KEY", "").strip()
        or os.environ.get("DOUBAO_TTS_ACCESS_KEY", "").strip()
    )
    default_speaker = (
        str(file_cfg.get("default_speaker") or "").strip()
        or os.environ.get("VOLC_TTS_SPEAKER", "").strip()
        or DOUBAO_TTS_2_SPEAKERS[0]["id"]
    )
    resource_id = (
        str(file_cfg.get("resource_id") or "").strip()
        or os.environ.get("VOLC_TTS_RESOURCE_ID", "").strip()
    )
    endpoint = (
        str(file_cfg.get("endpoint") or "").strip()
        or os.environ.get("VOLC_TTS_ENDPOINT", "").strip()
        or DOUBAO_TTS_ENDPOINT
    )
    custom_voices_raw = file_cfg.get("custom_voices")
    custom_voices: list[dict[str, str]] = []
    if isinstance(custom_voices_raw, list):
        for item in custom_voices_raw:
            if isinstance(item, dict) and str(item.get("id") or "").strip():
                vid = str(item["id"]).strip()
                custom_voices.append(
                    {
                        "id": vid,
                        "label": str(item.get("label") or vid).strip(),
                        "note": str(item.get("note") or "").strip(),
                        "resource_id": str(item.get("resource_id") or infer_resource_id(vid)).strip(),
                        "is_custom": "true",
                    }
                )

    return {
        "api_key": api_key,
        "app_id": app_id,
        "access_key": access_key,
        "default_speaker": default_speaker,
        "resource_id": resource_id,
        "endpoint": endpoint,
        "custom_voices": custom_voices,
        "configured": bool(api_key or (app_id and access_key)),
    }


def upsert_custom_voice(
    *,
    voice_id: str,
    label: str,
    note: str = "",
    resource_id: str = "",
    config_path: Path | None = None,
) -> dict[str, Any]:
    vid = voice_id.strip()
    if not vid:
        raise ValueError("音色 ID 不能为空")
    path = config_path or _default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except Exception:
            existing = {}

    voices = [v for v in (existing.get("custom_voices") or []) if isinstance(v, dict) and str(v.get("id") or "").strip() != vid]
    voices.insert(
        0,
        {
            "id": vid,
            "label": label.strip() or vid,
            "note": note.strip(),
            "resource_id": infer_resource_id(vid, resource_id),
        },
    )
    existing["custom_voices"] = voices
    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_doubao_tts_config(path)


def delete_custom_voice(voice_id: str, *, config_path: Path | None = None) -> dict[str, Any]:
    vid = voice_id.strip()
    path = config_path or _default_config_path()
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                existing["custom_voices"] = [
                    v for v in (existing.get("custom_voices") or []) if isinstance(v, dict) and str(v.get("id") or "").strip() != vid
                ]
                path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return load_doubao_tts_config(path)


def _default_history_path() -> Path:
    return Path(__file__).resolve().parents[2] / "workspace" / "fvideo_app" / "doubao_tts" / "history.json"


def load_tts_history(history_path: Path | None = None) -> list[dict[str, Any]]:
    path = history_path or _default_history_path()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
    except Exception:
        pass
    return []


def append_tts_history(entry: dict[str, Any], *, history_path: Path | None = None, limit: int = 120) -> list[dict[str, Any]]:
    path = history_path or _default_history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    items = load_tts_history(path)
    items.insert(0, entry)
    items = items[:limit]
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return items


def delete_tts_history(entry_id: str, *, history_path: Path | None = None) -> list[dict[str, Any]]:
    path = history_path or _default_history_path()
    items = [x for x in load_tts_history(path) if str(x.get("id") or "") != entry_id]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return items


def save_doubao_tts_config(
    *,
    api_key: str | None = None,
    app_id: str | None = None,
    access_key: str | None = None,
    default_speaker: str | None = None,
    resource_id: str | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    path = config_path or _default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except Exception:
            existing = {}

    # Switching auth mode via UI:
    # - Providing a new non-empty single `api_key` without app creds clears stale app_id/access_key
    # - Providing `app_id` + `access_key` without `api_key` clears any stale `api_key` so it won't shadow them
    has_new_api_key = bool(api_key is not None and api_key.strip())
    has_new_app_creds = bool(
        (app_id is not None and app_id.strip()) and (access_key is not None and access_key.strip())
    )

    if api_key is not None:
        existing["api_key"] = api_key.strip()
    elif has_new_app_creds:
        existing["api_key"] = ""

    if app_id is not None:
        existing["app_id"] = app_id.strip()
    elif has_new_api_key and access_key is None:
        existing["app_id"] = ""

    if access_key is not None:
        existing["access_key"] = access_key.strip()
    elif has_new_api_key and app_id is None:
        existing["access_key"] = ""

    if default_speaker is not None and default_speaker.strip():
        existing["default_speaker"] = default_speaker.strip()
    if resource_id is not None:
        existing["resource_id"] = resource_id.strip()

    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_doubao_tts_config(path)


def infer_resource_id(speaker: str, explicit_resource_id: str = "") -> str:
    if explicit_resource_id.strip():
        return explicit_resource_id.strip()
    sp = (speaker or "").strip()
    if sp.startswith("S_"):
        return "seed-icl-2.0"
    return "seed-tts-2.0"


class DoubaoTTS2Provider(BaseProvider):
    """Volcengine Doubao TTS 2.0 (Seed-TTS 2.0) HTTP unidirectional streaming provider."""

    name = "doubao.tts_2_0"

    def __init__(self, *, config_path: Path | None = None) -> None:
        self._config_path = config_path

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        text = str(req.payload.get("text") or req.payload.get("prompt") or "").strip()
        if not text:
            raise NonRetryableTransportError("豆包语音 2.0 缺少待合成台词文本 (text)")

        cfg = load_doubao_tts_config(self._config_path)
        api_key = str(req.payload.get("api_key") or cfg["api_key"] or "").strip()
        app_id = str(req.payload.get("app_id") or cfg["app_id"] or "").strip()
        access_key = str(req.payload.get("access_key") or cfg["access_key"] or "").strip()
        if not api_key and not (app_id and access_key):
            raise NonRetryableTransportError(
                "尚未配置豆包语音 2.0 密钥：请在后期面板填入火山引擎 API Key（或 App ID + Access Token），"
                "或设置环境变量 VOLC_TTS_API_KEY。"
            )

        speaker = str(req.payload.get("speaker") or cfg["default_speaker"] or DOUBAO_TTS_2_SPEAKERS[0]["id"]).strip()
        resource_id = infer_resource_id(
            speaker,
            str(req.payload.get("resource_id") or cfg.get("resource_id") or ""),
        )
        audio_format = str(req.payload.get("format") or "mp3").strip().lower()
        if audio_format not in {"mp3", "wav", "pcm", "ogg_opus"}:
            audio_format = "mp3"
        sample_rate = int(req.payload.get("sample_rate") or 24000)
        speech_rate = max(-50, min(100, int(req.payload.get("speech_rate") or 0)))
        loudness_rate = max(-50, min(100, int(req.payload.get("loudness_rate") or 0)))
        pitch = max(-12, min(12, int(req.payload.get("pitch") or 0)))
        enable_timestamp = bool(req.payload.get("enable_timestamp", True))
        context_text = str(req.payload.get("context_text") or req.payload.get("emotion_instruction") or "").strip()
        uid = str(req.payload.get("uid") or "fvideo_studio")
        endpoint = str(req.payload.get("endpoint") or cfg["endpoint"] or DOUBAO_TTS_ENDPOINT)

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "X-Api-Resource-Id": resource_id,
            "X-Api-Request-Id": uuid.uuid4().hex,
        }
        if api_key:
            headers["X-Api-Key"] = api_key
        else:
            headers["X-Api-App-Id"] = app_id
            headers["X-Api-Access-Key"] = access_key

        req_params: dict[str, Any] = {
            "text": text,
            "speaker": speaker,
            "audio_params": {
                "format": audio_format,
                "sample_rate": sample_rate,
                "speech_rate": speech_rate,
                "loudness_rate": loudness_rate,
                "enable_timestamp": enable_timestamp,
            },
        }
        additions_obj: dict[str, Any] = {}
        if context_text:
            additions_obj["context_texts"] = [context_text]
        if pitch != 0:
            additions_obj["post_process"] = {"pitch": pitch}
        if additions_obj:
            req_params["additions"] = json.dumps(additions_obj, ensure_ascii=False)

        body = {
            "user": {"uid": uid},
            "req_params": req_params,
        }

        out_path_raw = str(req.payload.get("output_path") or "").strip()
        if out_path_raw:
            out_path = Path(out_path_raw)
        else:
            out_dir = Path("workspace/fvideo_app/doubao_tts")
            out_dir.mkdir(parents=True, exist_ok=True)
            ext = "ogg" if audio_format == "ogg_opus" else audio_format
            out_path = out_dir / f"doubao_tts2_{uuid.uuid4().hex[:10]}.{ext}"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        audio_buf = bytearray()
        sentences: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        timeout = float(req.timeout_sec or 90)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", endpoint, headers=headers, json=body) as resp:
                    if resp.status_code in {401, 403}:
                        err_text = (await resp.aread()).decode(errors="ignore")[:300]
                        if "Invalid X-Api-Key" in err_text or "45000010" in err_text:
                            raise NonRetryableTransportError(
                                "API 密钥无效 (HTTP 401)：请点右上角「API 密钥」填入火山引擎【豆包语音】控制台的真实 API Key（36位UUID）或旧版 AppID + Access Token"
                            )
                        if "resource" in err_text.lower() or "grant" in err_text.lower():
                            raise NonRetryableTransportError(
                                f"语音资源包或复刻音色未授权 ({resource_id})：请确认该账号已开通豆包语音合成/声音复刻 2.0 且音色属于该账号 ({err_text})"
                            )
                        raise NonRetryableTransportError(
                            f"豆包语音 2.0 鉴权失败 (HTTP {resp.status_code})，请检查 API Key / AppID / Resource-Id：{err_text}"
                        )
                    if resp.status_code >= 500:
                        err_text = (await resp.aread()).decode(errors="ignore")[:300]
                        raise RetryableTransportError(f"豆包语音 2.0 服务端异常 (HTTP {resp.status_code}): {err_text}")
                    if resp.status_code >= 400:
                        err_text = (await resp.aread()).decode(errors="ignore")[:300]
                        raise NonRetryableTransportError(f"豆包语音 2.0 请求参数错误 (HTTP {resp.status_code}): {err_text}")

                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line:
                            continue
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if not line or line == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        code = int(chunk.get("code") or 0)
                        if code == 20000000:
                            if isinstance(chunk.get("usage"), dict):
                                usage = chunk["usage"]
                            break
                        if code != 0:
                            msg = str(chunk.get("message") or chunk)
                            raise NonRetryableTransportError(f"豆包语音 2.0 合成报错 (code={code}): {msg}")
                        b64_data = chunk.get("data")
                        if isinstance(b64_data, str) and b64_data:
                            audio_buf.extend(base64.b64decode(b64_data))
                        sent = chunk.get("sentence")
                        if isinstance(sent, dict):
                            sentences.append(sent)
        except (NonRetryableTransportError, RetryableTransportError):
            raise
        except httpx.TimeoutException as exc:
            detail = str(exc) or type(exc).__name__
            raise RetryableTransportError(f"豆包语音 2.0 请求超时 ({type(exc).__name__}): {detail}") from exc
        except httpx.HTTPError as exc:
            detail = str(exc) or "连接被中断或代理抖动，请重试"
            raise RetryableTransportError(f"豆包语音 2.0 网络错误 ({type(exc).__name__}): {detail}") from exc

        if not audio_buf:
            raise NonRetryableTransportError("豆包语音 2.0 未返回音频数据，请确认音色 ID 与 resource_id 是否匹配")

        out_path.write_bytes(bytes(audio_buf))
        return CapabilityResult(
            status="completed",
            provider=self.name,
            artifact_uri=str(out_path),
            usage=usage,
            data={
                "audio_path": str(out_path),
                "speaker": speaker,
                "resource_id": resource_id,
                "format": audio_format,
                "sample_rate": sample_rate,
                "bytes": len(audio_buf),
                "sentences": sentences,
                "text": text,
            },
        )


def build_providers() -> list[BaseProvider]:
    return [DoubaoTTS2Provider()]
