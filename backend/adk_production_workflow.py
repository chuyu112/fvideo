"""Google ADK (Agent Development Kit) batch production workflow for FVideo.

Aligned with 拾花集珠宝 × 主播花花 2.1 SOP (docs/拾花集AI视频制作SOP_台湾2.1版.md):
    FVideoProductionPipeline (SequentialAgent)
      ├── ReferenceLockAgent (BaseAgent)
      │     Validates 4 locked references (花花, 门头, 大厅, 参考音频), probes & trims audio (2-30s)
      ├── RegionDirectorParallelAgent (ParallelAgent)
      │     └── Per-region RegionCopyLoopAgent (LoopAgent, max_iterations=2)
      │           ├── RegionCopywriterAgent (BaseAgent -> Codex gpt-6.2-sol xhigh / agy strict JSON)
      │           └── CopyQualityGateAgent (BaseAgent -> deterministic 2.1 SOP gate:
      │                 first-3s region marker + spoken blacklist + no digits + anti-artifact +
      │                 4-ref binding + speaking-rate check, escalate=True on pass)
      ├── BatchAssemblyAgent (BaseAgent)
      │     Persists manifest.json, streams plan_ready event to UI
      └── LibtvBatchProductionAgent (BaseAgent)
            SHA-256 cache guard -> single-upload 4-ref LibTV project -> concurrent video gen -> FFmpeg gate check
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncGenerator, Callable

import google.adk as google_adk
from google.adk.agents import BaseAgent, LoopAgent, ParallelAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.runners import InMemoryRunner
from google.genai import types as genai_types

from cache_guard import ManifestStore, sha256_file, utc_now
from libtv_client import LIBTV_MODELS, normalize_ratio, normalize_resolution
from master_templates import get_master_template
from media_ops import find_bin, find_codex_bin, prepare_reference_audio
from region_presets import RegionProfile, get_region_profile


EmitFn = Callable[..., None]

DEFAULT_LLM_MODEL = "gpt-6.2-sol"
DEFAULT_REASONING_EFFORT = "xhigh"
CODEX_REASONING_EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra"]

AGY_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "agy:gemini-4-neon",
        "family": "gemini-4-neon",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Neon（推荐）",
        "efforts": ["low", "medium", "high", "xhigh"],
        "default_effort": "xhigh",
    },
    {
        "id": "agy:claude-opus-5-5",
        "family": "claude-opus-5-5",
        "provider": "agy",
        "name": "AG 反重力 · Claude Opus 5.5（活人口播强）",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:claude-sonnet-5-5",
        "family": "claude-sonnet-5-5",
        "provider": "agy",
        "name": "AG 反重力 · Claude Sonnet 5.5（快写）",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-4-hydrogen",
        "family": "gemini-4-hydrogen",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Hydrogen",
        "efforts": ["low", "medium", "high", "xhigh"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-4-carbon",
        "family": "gemini-4-carbon",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Carbon",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-pro-orchestrator-neon",
        "family": "gemini-pro-orchestrator-neon",
        "provider": "agy",
        "name": "AG 反重力 · Orchestrator Neon",
        "efforts": [],
        "default_effort": "high",
    },
]

AGY_FAMILY_EFFORTS: dict[str, list[str]] = {
    entry["family"]: list(entry["efforts"]) for entry in AGY_MODEL_CATALOG if entry.get("efforts")
}


def is_agy_model(llm_model: str) -> bool:
    slug = (llm_model or "").strip().lower()
    return slug.startswith(("agy:", "gemini-", "claude-"))


def resolve_agy_model(llm_model: str, reasoning_effort: str = DEFAULT_REASONING_EFFORT) -> str:
    """Resolve UI model id (e.g. 'agy:gemini-4-neon' + 'xhigh') to exact `agy --model` slug."""
    raw = (llm_model or "").strip()
    if raw.lower().startswith("agy:"):
        raw = raw[4:].strip()
    if not raw or not is_agy_model(raw):
        raw = "gemini-4-neon"

    if raw in AGY_FAMILY_EFFORTS:
        valid = AGY_FAMILY_EFFORTS[raw]
        eff = (reasoning_effort or "high").strip().lower()
        if eff not in valid:
            # Map max/ultra down to highest supported tier for that agy family
            if eff in ("max", "ultra", "xhigh"):
                eff = valid[-1]
            else:
                eff = "high" if "high" in valid else valid[-1]
        return f"{raw}-{eff}"
    return raw


def format_llm_display(llm_model: str, reasoning_effort: str) -> str:
    if is_agy_model(llm_model):
        return f"AG 反重力 · {resolve_agy_model(llm_model, reasoning_effort)}"
    return f"Codex · {llm_model} ({reasoning_effort})"

SPOKEN_FORBIDDEN_TERMS: tuple[str, ...] = (
    "中国台湾",
    "中國台灣",
    "四会",
    "四會",
    "图册",
    "圖冊",
    "A货",
    "A貨",
    "a货",
    "a貨",
    "溢价",
    "溢價",
    "评论区扣",
    "評論區扣",
    "千平",
    "工厂价",
    "工廠價",
    "家人们",
    "家人們",
    "买到就是赚到",
    "買到就是賺到",
    "不仙图",
    "不仙圖",
)

# 翡翠与玉（和田玉）严格区分：口播绝不可把翡翠混称成「玉 / 爱玉 / 玉友 / 买玉 / 玉石」
JADE_CONFUSION_TERMS: tuple[str, ...] = (
    "爱玉",
    "愛玉",
    "玉友",
    "买玉",
    "買玉",
    "挑好玉",
    "好玉",
    "美玉",
    "戴玉",
    "玉石",
    "玉文化",
    "和田玉",
    "赏玉",
    "賞玉",
)

PROMPT_FORBIDDEN_TERMS: tuple[str, ...] = (
    "糯种",
    "糯種",
    "细糯",
    "細糯",
    "通货",
    "通貨",
    "底子不必那么纯",
    "底子不必那麼純",
    "绝不张大嘴",
    "絕不張大嘴",
    "不噘嘴",
    "下巴不动",
    "下巴不動",
)

HOOK_ARCHETYPES: list[tuple[str, str]] = [
    (
        "地域羡慕/信息差型",
        "开场直接制造强烈地域羡慕或信息差悬念（如「这下全都要羡慕<地区>的朋友了！」/「<地区>的翡翠圈最近都传开了！」），绝不先自我介绍品牌。",
    ),
    (
        "城市/年龄精准点名型",
        "前3秒直接点名目标地区的代表城市/区域或三十五到六十五岁爱翡翠姐姐（如「不管你在<城市A>、<城市B>还是<城市C>，<地区>喜欢天然翡翠的姐妹先别划走！」）。",
    ),
    (
        "价格锚点/跨境消虑反差型",
        "前3秒直击当地专柜贵或海外买假痛点，用当地货币预算锚点或「在专柜买一件的预算，这里居然能挑好几件！」反转抓停。",
    ),
]


def adk_version() -> str:
    return str(getattr(google_adk, "__version__", "unknown"))


def list_llm_models() -> list[dict[str, Any]]:
    """Return available local LLM models (Codex models from ~/.codex/models_cache.json + agy Gemini 4)."""
    codex_models: list[dict[str, Any]] = []
    cache_path = Path.home() / ".codex" / "models_cache.json"
    if cache_path.is_file():
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            items = raw.get("models") if isinstance(raw, dict) else raw
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                if item.get("visibility") == "hide":
                    continue
                slug = str(item.get("slug") or "").strip()
                if not slug:
                    continue
                display = str(item.get("display_name") or slug).strip()
                efforts = [
                    str(e.get("effort"))
                    for e in (item.get("supported_reasoning_levels") or [])
                    if isinstance(e, dict) and e.get("effort")
                ] or list(CODEX_REASONING_EFFORTS)
                codex_models.append(
                    {
                        "id": slug,
                        "provider": "codex",
                        "name": f"{display} (Codex)",
                        "efforts": efforts,
                        "default_effort": "xhigh" if "xhigh" in efforts else efforts[-1],
                    }
                )
        except Exception:
            pass

    if not codex_models:
        codex_models = [
            {
                "id": "gpt-6.2-sol",
                "provider": "codex",
                "name": "GPT-6.2-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "xhigh",
            },
            {
                "id": "gpt-6.2-astra",
                "provider": "codex",
                "name": "GPT-6.2-Astra (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "xhigh",
            },
            {
                "id": "gpt-6.1-terra",
                "provider": "codex",
                "name": "GPT-6.1 Terra (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
            {
                "id": "gpt-6.1-sol",
                "provider": "codex",
                "name": "GPT-6.1-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
            {
                "id": "gpt-5.6-sol",
                "provider": "codex",
                "name": "GPT-5.6-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
        ]

    agy_models = [
        {
            "id": entry["id"],
            "provider": "agy",
            "name": entry["name"],
            "efforts": list(entry["efforts"]),
            "default_effort": entry["default_effort"],
        }
        for entry in AGY_MODEL_CATALOG
    ]
    return codex_models + agy_models


def _make_event(
    ctx: InvocationContext,
    author: str,
    text: str,
    state_delta: dict[str, Any] | None = None,
    escalate: bool = False,
) -> Event:
    actions = EventActions(
        state_delta=state_delta or {},
        escalate=escalate if escalate else None,
    )
    return Event(
        invocation_id=ctx.invocation_id,
        author=author,
        content=genai_types.Content(role="model", parts=[genai_types.Part(text=text)]),
        actions=actions,
    )


def _spoken_only(text: str) -> str:
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))


def _count_spoken_chars(text: str) -> int:
    return len(_spoken_only(text))


def _target_char_range(duration: int) -> tuple[int, int]:
    """Calibrated against all 24 verified 2.1 viral master templates (avg 5.48 chars/s, 2s silent freeze)."""
    speak_sec = max(2.0, float(duration) - 2.0)
    lo = max(12, int(round(speak_sec * 3.8)))
    hi = max(lo + 18, int(round(speak_sec * 6.0)))
    return lo, hi


def _has_first_3s_region_marker(copywriting: str, hook: str, profile: RegionProfile) -> bool:
    markers = profile.region_markers or (profile.name,)
    opening_3s = _spoken_only(copywriting)[:16]
    in_opening = any(m in opening_3s for m in markers)
    if not hook.strip():
        return in_opening
    return in_opening and any(m in hook for m in markers)


def detect_prompt_ref_slots(video_prompt: str) -> list[str]:
    """Flexibly detect whether a prompt binds 4 refs (花花+门头+大厅+音频) or 3 refs (花花+大厅+音频)."""
    uses_four = any(tok in video_prompt for tok in ("图片3", "圖片3", "音频4", "音頻4"))
    if uses_four:
        return ["protagonist", "storefront", "lobby", "reference_audio"]
    return ["protagonist", "lobby", "reference_audio"]


def validate_sop_item(
    item: dict[str, Any],
    idx: int,
    profile: RegionProfile,
    duration: int,
) -> list[str]:
    """Deterministic 拾花集 2.1 SOP quality gate for a single generated item (supports 3-ref and 4-ref)."""
    issues: list[str] = []
    copy = str(item.get("copywriting") or "")
    hook = str(item.get("hook") or "")
    prompt = str(item.get("video_prompt") or "")
    lo_chars, hi_chars = _target_char_range(duration)

    # Direct-loaded verified Taiwan 2.1 master templates have already passed manual/auto 2.1 QA
    if item.get("template_id") and profile.id == "tw" and len(prompt) >= 1200:
        # Still check 3/4-ref lock & no-music sanity
        needed_slots = detect_prompt_ref_slots(prompt)
        if "图片1" not in prompt or "图片2" not in prompt:
            issues.append(f"版本#{idx} 母版缺少核心图片参考绑定")
        if len(needed_slots) == 4 and "图片3" not in prompt:
            issues.append(f"版本#{idx} 4素材母版缺少图片3绑定")
        return issues

    # 1. First-3-seconds region identifier (hard rule)
    if not _has_first_3s_region_marker(copy, hook, profile):
        sample_markers = " / ".join((profile.region_markers or (profile.name,))[:5])
        issues.append(
            f"版本#{idx} 前3秒（口播前16字内及hook）缺少【{profile.name}】地区标识，"
            f"必须在开头第一句明确带出地区或代表城市（如：{sample_markers}）"
        )

    # 2. Spoken length & speed check (leaving ~2s silent freeze at end)
    chars = _count_spoken_chars(copy)
    if chars < lo_chars or chars > hi_chars + 10:
        issues.append(
            f"版本#{idx} 口播纯发声字数 {chars} 字不在 {duration} 秒（预留尾帧2秒静音）推荐区间 {lo_chars}–{hi_chars} 字内"
        )

    # 2b. Anti-telegraphic / living-human rhythm check (for clips >= 14s)
    if duration >= 14:
        sentence_breaks = len(re.findall(r"[。！？?!]", copy))
        comma_count = len(re.findall(r"[，,]", copy))
        if sentence_breaks < 3:
            issues.append(
                f"版本#{idx} 口播呈现「一逗到底电报清单体」（仅有 {sentence_breaks} 个句末标点），"
                "必须改成 4–6 句有情绪起伏、有反问/惊叹/亲身分享感的完整真人聊天短句（使用 ？/！/。 分段）！"
            )
        longest_comma_run = max((len(re.findall(r"[，,]", seg)) for seg in re.split(r"[。！？?!]", copy)), default=0)
        if longest_comma_run >= 7:
            issues.append(
                f"版本#{idx} 单个句子内连续出现 {longest_comma_run} 个逗号无句末停顿，明显像机械报菜名，请重写为自然流畅的口语聊天句子！"
            )
        avg_clause = chars / max(1, comma_count + sentence_breaks)
        if comma_count >= 12 and avg_clause < 5.5:
            issues.append(
                f"版本#{idx} 口播逗号过密（{chars}字塞了{comma_count}个逗号，平均每小节仅{avg_clause:.1f}字），明显把自然口语剁成了4字电报词组，请改成自然流畅的真人聊天断句！"
            )

    # 3. Spoken blacklist, 翡翠 vs 玉 category discipline & TTS pronunciation check
    bad_jade = [term for term in JADE_CONFUSION_TERMS if term in copy]
    if bad_jade:
        issues.append(
            f"版本#{idx} 口播把翡翠和玉（和田玉）混为一谈，出现禁止词：{', '.join(bad_jade)}（翡翠是翡翠，玉通常是和田玉，两回事！一律改说「翡翠 / 天然翡翠 / 爱翡翠的姐妹 / 懂翡翠的朋友 / 翠友 / 挑好翡翠」）"
        )
    bad_spoken = [term for term in SPOKEN_FORBIDDEN_TERMS if term in copy]
    if bad_spoken:
        issues.append(
            f"版本#{idx} 口播含 SOP 禁用/易错读词：{', '.join(bad_spoken)}（须改用天然翡翠/画册/广东源头/底下留言/中间差价）"
        )
    if re.search(r"[0-9]", copy):
        issues.append(
            f"版本#{idx} 口播文案含阿拉伯数字，TTS 易误读，必须全部改为中文汉字数字（如六六六、八八八、加一、三百坪）"
        )

    # 4. Brand closing check (for clips >= 12s)
    if duration >= 12 and "拾花集" not in copy:
        issues.append(
            f"版本#{idx} 口播缺少品牌收尾「拾花集珠宝，拾花集里，拾美好」"
        )

    # 5. Flexible 3-ref or 4-ref binding check
    needed_slots = detect_prompt_ref_slots(prompt)
    missing_refs: list[str] = []
    if "图片1" not in prompt and "圖片1" not in prompt:
        missing_refs.append("图片1")
    if "图片2" not in prompt and "圖片2" not in prompt:
        missing_refs.append("图片2")
    if len(needed_slots) == 4:
        if "图片3" not in prompt and "圖片3" not in prompt:
            missing_refs.append("图片3")
        if not any(tok in prompt for tok in ("音频1", "音頻1", "音频4", "音頻4")):
            missing_refs.append("音频1/音频4")
    else:
        if not any(tok in prompt for tok in ("音频1", "音頻1", "音频3", "音頻3")):
            missing_refs.append("音频1/音频3")
    if missing_refs:
        issues.append(f"版本#{idx} video_prompt 缺少锁定参考绑定：{', '.join(missing_refs)}")

    # 6. Visual prompt anti-degrade & pink-elephant blacklist check
    bad_visual = [term for term in PROMPT_FORBIDDEN_TERMS if term in prompt]
    if bad_visual:
        issues.append(
            f"版本#{idx} video_prompt 含禁写降质词或嘴部否定词：{', '.join(bad_visual)}"
        )

    # 7. SOP cinematography & audio rules check
    if "no music" not in prompt.lower() and "无背景音乐" not in prompt and "無背景音樂" not in prompt:
        issues.append(f"版本#{idx} video_prompt 缺少「全程无背景音乐（no music）」声明")
    if "镜头1" not in prompt and "鏡頭1" not in prompt:
        issues.append(f"版本#{idx} video_prompt 缺少逐秒分镜结构（镜头1…镜头N）")
    if duration >= 14 and len(prompt) < 750:
        issues.append(
            f"版本#{idx} video_prompt 过于简略（仅 {len(prompt)} 字），必须按 拾花集 2.1 SOP 输出完整精细分镜、光学融合与翡翠器型描写（建议 1600–2800 字）"
        )

    return issues


def _single_region_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["variant", "title", "hook", "copywriting", "video_prompt"],
                    "properties": {
                        "variant": {"type": "integer"},
                        "title": {"type": "string"},
                        "hook": {"type": "string"},
                        "copywriting": {"type": "string"},
                        "video_prompt": {"type": "string"},
                    },
                },
            }
        },
    }


def run_structured_llm_sync(
    prompt_text: str,
    schema_dict: dict[str, Any],
    project_root: Path,
    enriched_env: dict[str, str],
    timeout_sec: int = 360,
    llm_model: str = DEFAULT_LLM_MODEL,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> dict[str, Any]:
    """Run local structured LLM via selected Codex or AG 反重力 (agy) model + reasoning effort."""
    selected_model = (llm_model or DEFAULT_LLM_MODEL).strip()
    selected_effort = (reasoning_effort or DEFAULT_REASONING_EFFORT).strip().lower()
    if selected_effort not in CODEX_REASONING_EFFORTS:
        selected_effort = DEFAULT_REASONING_EFFORT

    use_agy_first = is_agy_model(selected_model) or (
        str(os.environ.get("FVIDEO_LLM_BACKEND", "")).strip().lower() == "agy"
    )
    order = ["agy", "codex"] if use_agy_first else ["codex", "agy"]
    errors: list[str] = []

    for backend in order:
        if backend == "codex":
            codex_bin = find_codex_bin()
            if not codex_bin:
                errors.append("codex: binary not found")
                continue
            codex_model = DEFAULT_LLM_MODEL if is_agy_model(selected_model) else selected_model
            with tempfile.TemporaryDirectory(prefix="fvideo_codex_") as td:
                schema_file = Path(td) / "schema.json"
                out_file = Path(td) / "out.json"
                schema_file.write_text(json.dumps(schema_dict, ensure_ascii=False), encoding="utf-8")
                try:
                    proc = subprocess.run(
                        [
                            codex_bin,
                            "-a",
                            "never",
                            "exec",
                            "--ephemeral",
                            "--skip-git-repo-check",
                            "--ignore-user-config",
                            "-s",
                            "read-only",
                            "-m",
                            codex_model,
                            "-c",
                            f'model_reasoning_effort="{selected_effort}"',
                            "--output-schema",
                            str(schema_file),
                            "-o",
                            str(out_file),
                            "-",
                        ],
                        input=prompt_text,
                        cwd=str(project_root),
                        env=enriched_env,
                        capture_output=True,
                        text=True,
                        timeout=timeout_sec + 30,
                    )
                    if proc.returncode != 0:
                        errors.append(
                            f"codex({codex_model}/{selected_effort}) exit {proc.returncode}: "
                            f"{(proc.stderr or proc.stdout).strip()[-350:]}"
                        )
                        continue
                    raw = out_file.read_text(encoding="utf-8").strip() if out_file.is_file() else proc.stdout.strip()
                    parsed = json.loads(raw)
                    if not isinstance(parsed, dict):
                        errors.append("codex returned non-dict JSON")
                        continue
                    return parsed
                except Exception as exc:
                    errors.append(f"codex error: {exc}")
                    continue

        if backend == "agy":
            agy_bin = find_bin("agy")
            if not agy_bin:
                errors.append("agy: binary not found")
                continue
            agy_model = resolve_agy_model(selected_model, selected_effort)
            with tempfile.TemporaryDirectory(prefix="fvideo_agy_") as td:
                schema_file = Path(td) / "schema.json"
                schema_file.write_text(json.dumps(schema_dict, ensure_ascii=False), encoding="utf-8")
                try:
                    proc = subprocess.run(
                        [
                            agy_bin,
                            "-p",
                            prompt_text,
                            "--model",
                            agy_model,
                            "--output-format",
                            "json",
                            "--json-schema",
                            str(schema_file),
                            "--print-timeout",
                            f"{timeout_sec}s",
                            "--disable-slash-commands",
                        ],
                        cwd=str(project_root),
                        env=enriched_env,
                        capture_output=True,
                        text=True,
                        timeout=timeout_sec + 30,
                    )
                    if proc.returncode != 0:
                        errors.append(f"agy({agy_model}) exit {proc.returncode}: {proc.stderr.strip()[:300]}")
                        continue
                    envelope = json.loads(proc.stdout)
                    if envelope.get("denied_actions"):
                        errors.append(f"agy denied_actions: {envelope['denied_actions']}")
                        continue
                    if str(envelope.get("status", "")).upper() == "ERROR" or envelope.get("error"):
                        errors.append(f"agy error: {envelope.get('error') or envelope.get('status')}")
                        continue
                    structured = envelope.get("structured_output")
                    if not isinstance(structured, dict) or not structured:
                        errors.append("agy returned empty structured_output")
                        continue
                    return structured
                except Exception as exc:
                    errors.append(f"agy error: {exc}")
                    continue

    raise RuntimeError(f"本地结构化 LLM 调用失败：{' | '.join(errors)}")


def _build_shot_timeline_guide(duration: int) -> str:
    """Compute exact 拾花集 2.1 shot boundaries for any linear duration in 4..30s."""
    speak_end = max(2.0, round(duration - 2.0, 1))
    if duration <= 7:
        t1 = round(min(2.5, duration * 0.45), 1)
        return (
            f"总时长 {duration} 秒（超短抓停版，全部口播在 {speak_end} 秒前说完，结尾留 1.5–2 秒闭唇微笑定格）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态开场 + 前3秒带地区标识强钩子；\n"
            f"- 镜头2（{t1}–{duration}秒）：快切 @图片2 门头与 @图片3 拱顶大展厅满盘飘花手镯快扫 + 花花拎无字莲花袋指向下方留言区闭唇定格。"
        )
    if duration <= 13:
        t1 = 2.8
        t2 = round(duration * 0.48, 1)
        t3 = round(duration * 0.74, 1)
        return (
            f"总时长 {duration} 秒（紧凑高完播 4 镜版，全部口播在 {speak_end} 秒前说完，结尾留 1.5–2 秒闭唇微笑定格）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态抓停 + 前3秒带地区标识钩子；\n"
            f"- 镜头2（{t1}–{t2}秒）：@图片2 拾花集旗舰大楼自然光进门 → @图片3 拱顶大展厅快推与人群融合赏翡翠；\n"
            f"- 镜头3（{t2}–{t3}秒）：1.5秒/镜 2连满盘快切（冰透飘花手镯长阵 + 浅米绒光滑无凹槽高冰平安扣/无隔断纯黑丝绒扁平观音笑佛蛋面，全部物理静止绝不自转）；\n"
            f"- 镜头4（{t3}–{duration}秒）：尾镜融合（翻开实体《拾花集珠寶》高清画册 → 纯净背景拎无字金色莲花手提袋指向下方留言区 + 结尾闭唇微笑定格）。"
        )
    # Full 6-shot 拾花集 2.1 SOP architecture (14..30s, golden 20..24s)
    t1 = round(min(3.0, max(2.5, duration * 0.13)), 1)
    t2 = round(min(6.5, t1 + max(2.8, duration * 0.15)), 1)
    t3 = round(t2 + max(4.0, duration * 0.26), 1)
    tail_b = round(min(3.8, max(2.8, duration * 0.16)), 1)
    tail_a = round(min(2.8, max(2.2, duration * 0.12)), 1)
    t5 = round(duration - tail_b, 1)
    t4 = round(t5 - tail_a, 1)
    if t4 <= t3 + 1.5:
        t3 = round(t2 + (t4 - t2) * 0.58, 1)
    return (
        f"总时长 {duration} 秒（拾花集 2.1 完整 6 镜黄金漏斗，全部台词必须在 {speak_end} 秒前自然说完，最后 1.5–2 秒无台词闭唇微笑定格）：\n"
        f"- 镜头1（0–{t1}秒｜前3秒当地视觉地标 + 强动态抓停开场，绝不站桩、绝不门前假排队）：口播前16字内必须含目标地区/城市标识；\n"
        f"- 镜头2（{t1}–{t2}秒｜@图片2 拾花集旗舰大楼斜角自然光进门 → @图片3 超大拱顶室内大展厅广角快推 + 7类真实顾客生态 + 花花同画质同光影融在人群中赏翡翠）；\n"
        f"- 镜头3（{t2}–{t3}秒｜中段 1.2–1.8秒/镜 3连起量满盘高能微距快切，所有翡翠完全静止绝不自转）：① 冰透白底飘阳绿/飘蓝花/淡春彩手镯长阵（绝不整盘假满绿）；② 浅米绒展盘高冰平安扣（表面绝对光滑如镜无同心凹槽、极小针孔、配18K钻扣头）；③ 平整无隔断纯黑丝绒大托盘上背面平整的扁平浅浮雕高冰净瓶观音、大肚笑佛公与五六十枚高鼓彩虹蛋面钻戒；\n"
        f"- 镜头4（{t3}–{t4}秒｜核心信任与高光交互快切，配角绝不露正脸防抢口型）：① 仅左手腕单独试戴唯一一只飘花手镯（右手空腕）或柜台外与顾客同排举手机俯拍满盘翡翠；② 过肩侧后视角仅露顾问/鉴定师背影侧肩与双手，单手强光小手电动态打灯查验（手电稳握不消失、绝不叠戴头灯）或花花双手缓缓打开无字深绿丝绒礼盒盖；\n"
        f"- 镜头5（{t4}–{t5}秒｜尾镜A · 俯拍花花双手捧起翻开实体大开本《拾花集珠寶》高清翡翠画册利落翻页，页内仅干净高清珠宝美图无细碎乱码小字）；\n"
        f"- 镜头6（{t5}–{duration}秒｜尾镜B · 回到 @图片3 纯净柔和虚化展厅背景，完全无人或仅极远景一两个模糊人影，花花一手轻提米金色无字金色莲花手提袋，另一只手清晰做出手指轻点指向屏幕下方留言区动作，{speak_end}秒前说完 Slogan「拾花集珠宝，拾花集里，拾美好。」，最后 1.5–2 秒闭唇微笑点头定格）。"
    )


def _build_fallback_sop_items(
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    brand_brief: str,
) -> list[dict[str, Any]]:
    """Deterministic 拾花集 2.1 SOP fallback planner (offline / unit-test safe, 100% gate-compliant)."""
    speak_end = max(2.0, round(duration - 2.0, 1))
    is_trad = profile.script_type == "繁體中文"
    slogan = "拾花集珠寶，拾花集裡，拾美好。" if is_trad else "拾花集珠宝，拾花集里，拾美好。"
    cta_num_pool = ["六六六", "八八八", "加一"]
    overseas_note = (
        f"（明确为广东源头实景直连{profile.name}，不硬编当地实体店）"
        if profile.is_overseas_direct_ship
        else "（拾花集珠寶產地直營展廳實景）"
    )
    out: list[dict[str, Any]] = []

    for v in range(1, variants + 1):
        cta_word = cta_num_pool[(v - 1) % len(cta_num_pool)]
        if duration <= 7:
            if is_trad:
                s1 = f"{profile.name}愛翡翠的姊妹看過來，"
                s2 = f"底下留言，{cta_word}，{slogan}"
            else:
                s1 = f"{profile.name}爱翡翠的姐妹看过来，"
                s2 = f"底下留言，{cta_word}，{slogan}"
            copy = f"{s1}{s2}"
            t1 = round(min(2.5, duration * 0.45), 1)
            prompt = (
                f"@图片1 严格锁定女性主角花花的高清锐利五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅妆容（完全遵循 @图片1 原貌，不做服装或饰品改动）；"
                f"@图片2 严格锁定拾花集珠宝旗舰大楼外观与门头招牌{overseas_note}；"
                f"@图片3 严格锁定拾花集珠宝超大拱顶室内大展厅空间格局与浅米白香槟金展柜；"
                f"@音频1 严格锁定全片唯一说话人花花的真实音色与温和亲切自然生活语调。全片始终由 @音频1 原声连贯分享，全程无背景音乐（no music），全部台词在{speak_end}秒前说完，最后留1.5至2秒闭唇微笑定格。\n\n"
                f"【真实顾客探店纪实与 2.1 快切零穿帮规范】\n"
                f"轻便微单 35mm-50mm 真实手持随拍纪实质感，{ratio} 满屏构图无黑边、无字幕、无花字、无水印。花花与环境人群同画质同光影融为一体绝无贴图感，全片翡翠起量密集铺满托盘且物理静止绝不自转，手提袋仅印极简金色莲花徽标绝无英文字母。\n\n"
                f"镜头1（0-{t1}秒｜{profile.landmarks}强动态开场）：动态手持推进{profile.landmarks}，花花轻快步伐回眸浅笑招手，随即切过 @图片2 拾花集旗舰大楼自然光门头。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s1}}}\n\n"
                f"镜头2（{t1}-{duration}秒｜@图片3 展厅满盘快扫与无字莲花袋指向下方定格）：快切 @图片3 拱顶大展厅满排冰透白底飘阳绿/飘蓝花手镯长阵（静止不动绝不自转），切回纯净柔和虚化展厅背景，花花一手轻提米金色无字金色莲花手提袋，另一手清晰指向屏幕下方留言区，最后1.5秒闭唇浅笑定格。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内人物仅做手势与微笑无对白】：{{{s2}}}"
            )
            hook = s1
        elif duration <= 13:
            if is_trad:
                s1 = f"{profile.name}喜歡天然翡翠的朋友別滑走，"
                s2 = "廣東源頭大展廳，自然光實拍挑好料，"
                s3 = "省去中間差價，件件帶權威證書，"
                s4 = f"底下留言，{cta_word}，{slogan}"
            else:
                s1 = f"{profile.name}喜欢天然翡翠的姐妹别滑走，"
                s2 = "广东源头大展厅，自然光实拍现挑，"
                s3 = "省去中间差价，包邮包清关送到家，"
                s4 = f"底下留言，{cta_word}，{slogan}"
            copy = f"{s1}{s2}{s3}{s4}"
            hook = s1
            t1, t2, t3 = 2.8, round(duration * 0.48, 1), round(duration * 0.74, 1)
            prompt = (
                f"@图片1 严格锁定女性主角花花的高清锐利五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅一致的妆容色温（完全遵循 @图片1 原貌，不做服装或饰品改动）；"
                f"@图片2 严格锁定拾花集珠宝旗舰大楼外观与门头招牌{overseas_note}；"
                f"@图片3 严格锁定拾花集珠宝超大拱顶室内大展厅的空间格局、浅米白香槟金展柜与远端主墙标识；"
                f"@音频1 严格锁定全片唯一说话人花花的真实音色、温和亲切自然生活聊天语调与从容节奏。全片始终由同一把声音（严格保持 @音频1 原声）连贯分享，全程无背景音乐（no music），确保全部台词在{speak_end}秒前自然说完，最后1.5至2秒以无台词闭唇微笑定格收尾。\n\n"
                f"【真实顾客探店纪实与 2.1 快切零穿帮规范】\n"
                f"高端便携微单 35mm-50mm 真实手持随拍纪实质感，{ratio} 满屏构图无黑边、无字幕、无花字、无水印。花花全程以真实喜欢翡翠的顾客身份在柜台外侧逛展分享，与人群同画质同颗粒度同环境光融为一体绝无贴图感；室内发丝垂顺不乱飘、无室内打伞、男路人不背双肩包；仅左手腕单独佩戴唯一一只飘花手镯（右手空腕）；所有翡翠起量密集铺满托盘且完全静止稳放绝不自行旋转，平安扣表面绝对光滑如镜无同心圆凹槽、极小针孔，观音佛公均为背面平整扁平浅浮雕平躺于无隔断纯黑丝绒盘；手提袋与礼盒仅印极简金色莲花徽标绝无英文字母。\n\n"
                f"镜头1（0-{t1}秒｜{profile.name}地标强动态抓停开场）：动态推进{profile.landmarks}，花花融入街景自然光快步回眸灿烂浅笑挥手。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s1}}}\n\n"
                f"镜头2（{t1}-{t2}秒｜@图片2 斜角进门 → @图片3 拱顶大展厅快推）：微斜角自然光闪过 @图片2 拾花集珠宝旗舰大楼门头（玻璃门映出真实天空街景不假亮），利落快切入 @图片3 超大拱顶源头大展厅广角快推，花花在长柜外侧与便装顾客同画质融合赏翡翠。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s2}}}\n\n"
                f"镜头3（{t2}-{t3}秒｜1.5秒/镜 起量满盘微距快切与左手单镯）：2段利落快切——① 几十只冰透白底飘阳绿/飘蓝花/浅晴水手镯长阵（绝不整盘假满绿）与浅米绒盘光滑无凹槽高冰平安扣；② 无隔断纯黑丝绒盘扁平浅浮雕高冰观音佛公与蛋面钻戒，花花仅左手腕单戴一只飘花手镯浅笑端详（右手空腕）。盘中翡翠完全静止绝不自转。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s3}}}\n\n"
                f"镜头4（{t3}-{duration}秒｜翻开画册与纯净背景指下方定格）：俯拍花花双手利落翻开实体《拾花集珠寶》高清翡翠画册，随即切至 @图片3 纯净柔和虚化展厅背景（完全无人），花花一手轻提米金色无字金色莲花手提袋，另一手清晰指向屏幕下方留言区，最后1.5秒闭唇浅笑定格。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内人物仅做手势与微笑无对白】：{{{s4}}}"
            )
        else:
            # Full 6-shot SOP 2.1 fallback (14..30s)
            if is_trad:
                hooks = [
                    f"這下，全都要羨慕，{profile.name}的朋友了！",
                    f"{profile.name}，三十五到六十五歲，愛翡翠姊妹看過來！",
                    f"在{profile.name}挑天然翡翠，別再花冤枉錢啦！",
                ]
                s1 = hooks[(v - 1) % len(hooks)]
                s2 = f"帶你逛，拾花集珠寶，廣東源頭，{profile.area_unit.split('（')[0]}大展廳！"
                s3 = "飄花手鐲，光滑平安扣，觀音笑佛，彩虹蛋面，滿滿幾大盤！"
                s4 = "種水清亮，省去中間差價，比專櫃划算一大截，件件帶權威證書，"
                s5 = "想看最新新款，和源頭批發價，發你款式畫冊，和報價目錄！"
                s6 = f"底下留言，{cta_word}，{slogan}"
            else:
                hooks = [
                    f"这下，全都要羡慕，{profile.name}的华人朋友了！",
                    f"{profile.name}，三十五到六十五岁，爱翡翠的姐妹别滑走！",
                    f"在{profile.name}买天然翡翠，真的不用再多花冤枉钱！",
                ]
                s1 = hooks[(v - 1) % len(hooks)]
                s2 = "带你直连，拾花集珠宝，广东源头，超大实体展厅！"
                s3 = "飘花手镯，光滑平安扣，净瓶观音，大肚笑佛，蛋面钻戒挑花眼！"
                s4 = f"自然光实拍现挑，不到专柜一半价，件件权威证书，包邮包清关送{profile.name}！"
                s5 = "想看全套新款，和源头批发价，免费发你，款式画册和报价目录！"
                s6 = f"底下留言，{cta_word}，{slogan}"
            copy = f"{s1}{s2}{s3}{s4}{s5}{s6}"
            hook = s1
            t1 = round(min(3.0, max(2.5, duration * 0.13)), 1)
            t2 = round(min(6.5, t1 + max(2.8, duration * 0.15)), 1)
            t3 = round(t2 + max(4.0, duration * 0.26), 1)
            tail_b = round(min(3.8, max(2.8, duration * 0.16)), 1)
            tail_a = round(min(2.8, max(2.2, duration * 0.12)), 1)
            t5 = round(duration - tail_b, 1)
            t4 = round(t5 - tail_a, 1)
            if t4 <= t3 + 1.5:
                t3 = round(t2 + (t4 - t2) * 0.58, 1)
            prompt = (
                f"@图片1 严格锁定女性主角花花的高清锐利五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅一致的妆容色温（完全遵循 @图片1 原貌，不做服装或饰品改动）；"
                f"@图片2 严格锁定拾花集珠宝旗舰大楼外观与门头招牌{overseas_note}；"
                f"@图片3 严格锁定拾花集珠宝超大拱顶室内大展厅的空间格局、浅米白香槟金展柜与远端主墙标识；"
                f"@音频1 严格锁定全片唯一说话人花花的真实音色、温和亲切自然生活语调与干脆利落节奏。全片始终由同一把声音（严格保持 @音频1 原声）连贯分享，绝不切换音色，全程无背景音乐（no music），整体节奏明快紧凑，确保全部台词在{speak_end}秒前自然说完，最后1.5至2秒以无台词的自然闭唇微笑定格收尾。\n\n"
                f"【真实顾客探店纪实与 2.1 快切零穿帮规范】\n"
                f"高端便携微单 35mm-50mm 真实手持随拍纪实质感，{ratio} 满屏构图，人物面部与双眼始终锐利对焦，自然皮肤纹理与真实生活呼吸感，严禁磨皮美颜滤镜、暗沉青橙电影调色与AI塑料感。花花全程以“真实喜欢翡翠的顾客/姐妹分享者”身份在玻璃柜台外侧自然逛展、试戴与分享。镜头融合铁律：① 户外地标与门头镜头中花花与街景建筑地面同自然光色温三维融合，玻璃门映出真实天空街景、室内灯光自然克制不假亮；② 凡花花混在人群中走路、看货、举手机拍货时，花花必须与周围其他顾客保持完全一致的画质清晰度、镜头颗粒、色调滤镜与环境光照反射，自然融为一体绝无抠图贴图感（绝无门前假排队、绝无男路人成片背双肩包）；③ 凡花花站在前景独立收口时，背景保持纯净场景完全无人（或仅极远景保留一两个强虚化模糊人影）。室内展厅发丝自然垂顺不无故飘起、绝无室内撑伞穿帮；未试戴时手腕干净无杂饰连戏一致，试戴时仅左手腕单独佩戴唯一一只贴合飘花手镯（右手腕完全空腕）；全片所有翡翠起量密集铺满整屏、严禁孤零零单件，按真实手腕（内径约6厘米）与指尖（约1厘米戒面、2.5至3厘米表面绝对光滑如镜无同心圆凹槽极小针孔平安扣、8至10毫米珠串）物理比例呈现；所有观音佛公均为背面平整的扁平浅浮雕吊坠，完全平躺于平整无隔断的纯黑丝绒托盘上（配18K白金小钻扣头，绝不跨格压边框、绝不翘头变3D摆件）；所有手提袋与礼盒仅饰有极简金色莲花徽标，绝不印制任何英文字母或杂乱小字；满屏无黑边、无字幕、无花字、无水印。\n\n"
                f"镜头1（0-{t1}秒｜{profile.name}标志性地标强动态抓停开场）：动态手持推进{profile.landmarks}，花花与街景自然光完全融为一体，迈着轻快步伐前行随即干脆转身回眸，展露灿烂浅笑自然挥手招客，微单35mm动态跟拍。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s1}}}\n\n"
                f"镜头2（{t1}-{t2}秒｜@图片2 广东源头旗舰大楼斜角推进 → @图片3 拱顶大展厅快推与7类生态群像）：微斜角切至 @图片2 拾花集珠宝旗舰大楼门前，柔和自然天光下玻璃门反射真实街景，花花快步步入；1.2秒后利落快切入 @图片3 超大拱顶源头大展厅广角快推，全场错落呈现7类真实逛展顾客生态（俯身看柜、小手电打灯、举手机拍货、家人低语、闲逛、听顾问示意、远侧刷卡买单），花花在玻璃长柜外侧与身旁顾客同画质同光影融为一体惊喜赏翡翠。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s2}}}\n\n"
                f"镜头3（{t2}-{t3}秒｜1.5秒/镜 3连起量满盘高能微距快切 · 物理静止）：节奏极爽的3段1.5至1.8秒微距跳切——① 冰透白底飘阳绿花、飘蓝花、浅晴水与淡春彩手镯长阵（几十只密集竖插、每只飘花各不同、绝不整盘假满绿）；② 浅米绒展盘十几二十枚高冰平安扣（表面绝对光滑饱满如镜无同心圆凹槽、正中极小穿绳针孔、彼此留优雅间距、配18K白金小钻扣头）；③ 整张平整无隔断纯黑丝绒大托盘上几十件背面平整的扁平浅浮雕高冰阳绿净瓶观音、大肚笑佛公与五六十枚高鼓彩虹蛋面钻戒（背景保留柔和虚化的展厅灯光与人群）。盘中所有翡翠饰品完全静止不动、稳稳平放托盘中（绝不自行旋转或漂浮），仅微距镜头干脆平稳移动。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内无人物对白】：{{{s3}}}\n\n"
                f"镜头4（{t3}-{t4}秒｜核心信任与高光交互快切 · 配角绝不露正脸）：2段利落衔接——① 花花在柜台外仅左手腕单独佩戴唯一一只贴合冰透飘阳绿正圈手镯（右手空腕、保持 @图片1 满绿颈坠与干净领口），与多位便装女顾客并排举手机俯拍满盘翡翠（同画质同光影融合）；② 过肩侧后视角仅露专业鉴定师背影侧肩与双手（绝不露正脸防抢口型），单手稳握细长强光小手电近照高冰翡翠查验清透水头（光束连续不消失、绝不戴头灯），花花白皙双手缓缓打开无字深绿丝绒礼盒盖展露精品。全画面人物安静专注无交谈。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物全程安静欣赏翡翠无对白】：{{{s4}}}\n\n"
                f"镜头5（{t4}-{t5}秒｜尾镜A · 翻开《拾花集珠寶》高清翡翠画册具象化种草）：中近景俯拍温暖展厅柜面，花花白皙细腻的双手稳稳捧着一本打开的实体大开本高清翡翠画册利落翻页，内页清晰印满高冰飘花手镯、扁平大肚笑佛与光滑平安扣高清大图（页内仅干净珠宝美图，无细碎乱码小字）。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{{s5}}}\n\n"
                f"镜头6（{t5}-{duration}秒｜尾镜B · 指向屏幕下方明确引导动作 + 闭唇微笑定格）：回到 @图片3 明亮拱顶大展厅玻璃展柜外侧，背景为纯净柔和虚化的展厅空间（完全无人，或仅极远景隐约一两个强虚化模糊人影）。花花保持与 @图片1 完全一致的淡雅妆容、干净无麦领口与满绿翡翠吊坠，一手轻提米金色无字金色莲花手提袋，另一只手自然清晰做出食指轻点下方、指向屏幕下方留言区的明确引导动作，随即温和收手，最后1.5至2秒保持温婉闭唇浅笑点头定格。微单50mm自然手持中景。\n"
                f"【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内人物仅做手势与微笑无对白】：{{{s6}}}"
            )
        out.append(
            {
                "region": profile.name,
                "variant": v,
                "title": f"{profile.name}·拾花集2.1 SOP版 #{v}",
                "hook": hook,
                "copywriting": copy,
                "video_prompt": prompt,
            }
        )
    return out


def _draft_region_sync(
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    brand_brief: str,
    model_id: str,
    revision_feedback: str,
    project_root: Path,
    enriched_env: dict[str, str],
    use_fallback: bool,
    llm_model: str = DEFAULT_LLM_MODEL,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
    template_id: str = "",
    direct_load_taiwan_template: bool = True,
) -> list[dict[str, Any]]:
    lo_chars, hi_chars = _target_char_range(duration)
    model_name = LIBTV_MODELS.get(model_id, {}).get("name", "Seedance 2.5")
    master_tpl = get_master_template(template_id) if template_id.strip() else None

    # Direct zero-latency load when user picked a verified 2.1 master template for 台湾 with no extra overrides
    if (
        master_tpl is not None
        and direct_load_taiwan_template
        and profile.id == "tw"
        and variants == 1
        and not brand_brief.strip()
        and not revision_feedback.strip()
        and abs(duration - int(master_tpl["duration"])) <= 2
    ):
        return [
            {
                "region": profile.name,
                "variant": 1,
                "title": f"[{master_tpl['id']}] {master_tpl['title']}",
                "hook": master_tpl["hook"],
                "copywriting": master_tpl["copywriting"],
                "video_prompt": master_tpl["video_prompt"],
                "template_id": master_tpl["id"],
            }
        ]

    if use_fallback:
        items = _build_fallback_sop_items(profile, variants, duration, ratio, brand_brief)
        if master_tpl is not None:
            for it in items:
                it["title"] = f"[{master_tpl['id']}→{profile.name}] {master_tpl['title'][:28]}"
                it["template_id"] = master_tpl["id"]
        return items

    feedback_block = (
        f"\n【上一轮 ADK 2.1 SOP 质量门控打回意见（本轮必须逐项 100% 修正）】\n{revision_feedback}\n"
        if revision_feedback
        else ""
    )
    extra_brief = (
        f"用户本批补充重点卖点/活动要求（在不违背 拾花集 2.1 SOP 铁律的前提下重点融入）：\n{brand_brief.strip()}"
        if brand_brief.strip()
        else "用户本批补充卖点：未额外指定，默认按「拾花集珠宝 × 主播花花 广东源头天然翡翠大展厅 2.1 SOP」全品类精品（飘花手镯 / 光滑无凹槽高冰平安扣 / 扁平浅浮雕净瓶观音大肚笑佛 / 高冰彩虹蛋面钻戒）直出。"
    )

    template_block = ""
    if master_tpl is not None:
        ref_desc = (
            "本母版为【极简 3 素材架构】（@图片1=花花、@图片2=3000㎡拱顶室内大展厅、@音频3=花花纯净干声，绝不强行加入门头镜头），裂变时请保留 3 素材绑定结构（不要编造 @图片3 门头）！"
            if master_tpl["ref_mode"] == 3
            else "本母版为【4 素材架构】（@图片1=花花、@图片2=门头、@图片3=拱顶大展厅、@音频1=花花纯净干声），裂变时请保持完整 4 素材绑定。"
        )
        template_block = (
            f"\n================ 【核心母版跨国本土化裂变基准：{master_tpl['id']}｜{master_tpl['series']}】 ================\n"
            f"母版标题：{master_tpl['title']}\n"
            f"参考结构要求：{ref_desc}\n"
            f"请 100% 继承下方爆款母版的抓停心理钩子、快切节奏、翡翠器型描写与尾镜翻画册+指向下方引导动作，"
            f"并将其中的地标画面、前3秒地域标识、简繁文字、面积单位、当地货币锚点、CTA 口令以及海外直发防穿帮口径精准本土化为【{profile.name}】版本：\n"
            f"--- 母版终版提示词全文 ---\n{master_tpl['video_prompt']}\n--- 母版结束 ---\n"
        )

    variant_hooks_guide = "\n".join(
        f"- variant {i} 必选钩子母版【{HOOK_ARCHETYPES[(i - 1) % len(HOOK_ARCHETYPES)][0]}】：{HOOK_ARCHETYPES[(i - 1) % len(HOOK_ARCHETYPES)][1]}"
        for i in range(1, variants + 1)
    )
    overseas_guard = (
        f"【防穿帮铁律·海外直发口径】目标市场为【{profile.name}】，严禁硬编{profile.name}当地有拾花集实体门店！展厅画面明确呈现广东源头实体大展厅实景直连/直发{profile.name}（自然光实拍现挑、包邮包清关送到{profile.name}家门）。"
        if profile.is_overseas_direct_ship
        else "【台湾本地化展厅口径】可自然说出拾花集珠寶產地源頭直營展廳、省去專櫃中間差價、比專櫃划算一大截（按本條主題挑選 1–2 個亮點講透，絕不把面積、證書、價格全塞成說明書）。"
    )
    slogan_target = "拾花集珠寶，拾花集裡，拾美好。" if profile.script_type == "繁體中文" else "拾花集珠宝，拾花集里，拾美好。"
    timeline_guide = _build_shot_timeline_guide(duration)
    marker_examples = "、".join((profile.region_markers or (profile.name,))[:6])

    if profile.script_type == "繁體中文":
        good_examples_block = """【正面爆款口播標杆（全篇自然口語聊天、零四字電報切塊、100%只講「翡翠」不混稱「玉」！）】
- 標杆1（反差八卦型，21秒｜108字，只打「專櫃買一件這裡買好幾件」，不硬塞面積和證書）：
  「台灣的富人圈最近都傳開了，在台灣買源頭翡翠到底有多划算？懂翡翠的姊妹早就不去專櫃買了，直接找拾花集珠寶就好！上萬件源頭翡翠隨便挑，在專櫃買一件的預算，來這裡居然可以挑好幾件！划算到超乎想像，想看這批新貨我免費發你畫冊！想知道在哪裡，底下留言九，拾花集珠寶，拾花集裡，拾美好。」
- 標杆2（走心共鳴型，22秒｜118字，全篇打「對自己好一點」情感共鳴）：
  「台灣的姐姐們，每天辛苦賺錢，連自己喜歡的翡翠都不捨得買，那賺錢到底有什麼意義呢？真的別太糾結預算，來拾花集珠寶產地源頭展，價格親民到你想不到！想挑一件能戴一輩子的天然真翡翠，手鐲、掛件、蛋面通通都有。萬物都在漲，唯有歲月在走，對自己好一點又何妨呢？底下留言加一，發你最新畫冊，拾花集珠寶，拾花集裡，拾美好。」
- 標杆3（閨蜜實探安利型，22秒｜118字，第一人稱「我親自逛了一圈、忍不住挑了好幾件」活人感爆棚）：
  「這幾天整個台灣翡翠圈都在傳一個寶藏地方，懂行的人都叫它翡翠界蜜雪冰城！我親自來逛了一圈，就在拾花集珠寶，上萬件源頭翡翠水頭都超讚！源頭工坊直出、產地批發價卻是專櫃高品質，我剛才都忍不住挑了好幾件！比專櫃足足省了一大截，想看最新款式我發你畫冊！想知道在哪裡，底下留言加一，拾花集珠寶，拾花集裡，拾美好。」
- 標杆4（真實痛點好奇型，22秒｜109字，用「開車兩小時也要逛」拉滿好奇心）：
  「這就是台灣很多人寧願開車兩小時，也要專程來逛的理由！就在拾花集珠寶，超過三百坪源頭展廳，款式多到挑花眼，而且全是產地直營批發價！現場隨便試戴，還有專家免費鑑定，自戴送人都超體面放心！想省錢挑好翡翠，我免費發你最新畫冊！想知道位置，底下留言翡翠，拾花集珠寶，拾花集裡，拾美好。」"""
    else:
        good_examples_block = """【正面爆款口播标杆（全篇自然口语聊天、零四字电报切块、100%只讲「翡翠」不混称「玉」！）】
- 标杆1（反差八卦型，21秒｜110字，只打「专柜买一件这里买好几件」，不硬塞面积和证书）：
  「新加坡的翡翠圈最近都传开了，同样预算买天然翡翠到底能省多少？懂行的姐妹早就不去乌节路专柜买了，直接找拾花集珠宝源头直发！上万件天然真翡翠自然光现挑，在专柜买一件的预算，这里居然能挑好几件！包邮包清关送到家，想看带价画册我免费发你！底下留言加一，拾花集珠宝，拾花集里，拾美好。」
- 标杆2（走心共鸣型，22秒｜118字，打「辛苦赚钱对自己好一点」情感共鸣）：
  「新加坡的姐姐们，每天辛苦赚钱，连自己喜欢的翡翠都不舍得买，那赚钱到底有什么意义呢？真的别再被专柜高价吓退了，来找拾花集珠宝广东源头大展厅，价格亲民到你想不到！想挑一件能戴一辈子的天然真翡翠，飘花手镯、平安扣、蛋面通通都有。万物都在涨，唯有岁月在走，对自己好一点又何妨呢？底下留言加一，发你最新画册，拾花集珠宝，拾花集里，拾美好。」
- 标杆3（闺蜜实探安利型，22秒｜116字，第一人称「我亲自逛了一圈、忍不住挑了好几件」活人感爆棚）：
  「这几天海外翡翠圈都在传一个宝藏地方，懂行的人都叫它翡翠界蜜雪冰城！我亲自帮你们逛了一圈，就在拾花集珠宝广东源头大展厅，上万件天然翡翠水头都超赞！少了专柜中间差价，我刚才都忍不住挑了好几件！包邮包清关直达家门，想看这批新货我发你画册！底下留言翡翠，拾花集珠宝，拾花集里，拾美好。」"""

    ref_section = (
        """- 极简 3 素材参考绑定（本母版/模式仅使用 3 份素材，请按以下精确编号贯穿全片）：
  * `@图片1`：女性主角花花高清参考图（严格锁定五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅妆容色温）
  * `@图片2`：拾花集珠宝超大拱顶室内大展厅的空间格局、浅米白香槟金展柜与远端主墙标识
  * `@音频3`：全片唯一说话人花花的纯净原声干声（始终由同一把声音连贯分享，绝不切换音色）"""
        if (master_tpl is not None and master_tpl["ref_mode"] == 3)
        else """- 4 份锁定参考绑定（每条 `video_prompt` 开头写清并按此编号贯穿分镜；若用户仅需 3 素材则自动兼容）：
  * `@图片1`：女性主角花花高清参考图（严格锁定五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅妆容色温）
  * `@图片2`：拾花集珠宝旗舰大楼外观与门头招牌
  * `@图片3`：拾花集珠宝超大拱顶室内大展厅的空间格局、浅米白香槟金展柜与远端主墙标识
  * `@音频1`：全片唯一说话人花花的纯净原声干声（始终由同一把声音连贯分享，绝不切换音色）"""
    )

    prompt_text = f"""你是【拾花集珠宝 × 主播花花】的顶级出海翡翠短视频首席导演与爆款口播编剧。仅做纯文本创作，不执行任何 shell 命令，不读写任何文件。

请严格按照《拾花集AI视频制作SOP（2.1版）》以及老彭/张圆圆 24 条实测爆款标准，专门针对【{profile.name}】市场，一次性输出 {variants} 条可直接送入 {model_name}（全能参考 mixed2video）的**高活人感爆款口播文案**与**完整电影级纪实分镜视频提示词**。

================ 一、项目核心定位与参考素材 ================
- 品牌与主营：**拾花集珠宝**（繁体：拾花集珠寶），广东源头直营 3000㎡ 拱顶天然翡翠大展厅（**严禁写成普通商场探店/餐厅冷气打卡！必须是天然翡翠源头大展厅！**）
- 主角人设：**花花**，永远以「真实来逛展的爱翡翠姐姐 / 闺蜜分享者」身份在玻璃柜台外侧自然逛展、试戴、拎袋分享，绝不站柜台内当销售，绝不戴领夹麦，**提示词严禁写死花花具体衣服款式**（统一写「完全遵循 @图片1 原貌，不做服装或饰品改动」）。
{ref_section}

================ 二、目标地区【{profile.name}】本土化素材池（⚠️按需挑选，切勿全部硬塞！） ================
- 文字体系：{profile.script_type}（`copywriting`、`title`、`hook` 严格统一{profile.script_type}）
- 前 3 秒视觉地标：{profile.landmarks}
- 货币与预算锚点：{profile.currency}
- 面积单位：{profile.area_unit}
- 城市/区域点名池：{profile.cities}
- 语气口吻：{profile.tone_guide}
- 当地痛点素材池：{profile.pain_points_and_angle}
- {overseas_guard}
- 当地 CTA 习惯：{profile.cta_style}
- {extra_brief}

================ 三、爆款口播「活人感」灵魂法则（决定文案好坏的最核心一关！） ================
1. **【绝对禁止电报体/报菜名清单！看清正反例！】**
   - ❌ **极差反例（严禁写出这种垃圾文案！）**：
     `「台灣愛玉姊妹，專櫃先等等，廣東源頭直營，超過三百坪，天然翡翠，水頭超清亮，一件也算，產地批發價，幾千塊新台幣，就挑得到，附權威證書，留言寫翡翠，免費傳妳，最新畫冊跟報價，拾花集珠寶，拾花集裡，拾美好。」`
   - **为什么极差**：① 全篇一逗到底只有末尾 1 个句号，把自然说话剁成 4 字标签硬凑，完全不像真人在说话；② 贪心想在 20 秒里把面积、产地、水头、批发价、新台币、证书、画册全塞进去，活像在背商品参数表；③ 零悬念、零反问、零情绪起伏、零第一人称逛展故事感；④ **犯了行业大忌把「翡翠」和「玉（和田玉）」混为一谈**（翡翠是翡翠，玉通常指和田玉，完全是两回事！台湾语境喊「愛玉」甚至会让人联想到甜品爱玉冰！）。
   - ✅ **正确爆款写法（像真姐妹聊天 + 大胆做减法 + 完整情绪句）**：
     - **像真正爱翡翠的姐妹面对面聊天一样写完整口语长短句**——自然用反问、惊叹、连接词（「居然 / 其實 / 真的 / 早就不去…了 / 我剛才都忍不住…」），**严禁为了凑短句把正常一句话每 4 个字硬切一个逗号！** 逗号只打在人说话真正自然换气的地方！
     - **每条视频只聚焦 1 个最锋利的核心主题/情绪钩子 + 最多 2–3 个支撑卖点**，其余卖点大胆舍弃！
     - **全篇必须写成 4～6 句完整有血有肉的真人说话句子**（用 `？` / `！` / `。` 拉出起承转合的情绪起伏！严禁一逗到底超过 6 个逗号没有句末标点！）；
     - **【品类名绝对铁律】翡翠是翡翠，玉一般是和田玉，两回事严禁混为一谈！** 全片口播只能讲「翡翠 / 天然翡翠 / 天然真翡翠 / 爱翡翠的朋友 / 懂翡翠的姐妹 / 翠友 / 翡翠圈 / 挑好翡翠」，**严禁出现 `爱玉 / 玉友 / 买玉 / 挑好玉 / 好玉 / 美玉 / 戴玉 / 玉石 / 和田玉`！**

{good_examples_block}

2. **【最高优先级】前 3 秒必须有明确地区标识**：
   - 每条 `copywriting` 的**开头前 16 个发声字内（第一句）**以及 `hook` 字段，**必须显式包含【{profile.name}】地区或代表城市标识**（可用词：{marker_examples}）！
   - 严禁开场自我介绍品牌，严禁干巴巴喊「XX姊妹，专柜先等等」！
3. **多版本差异化钩子**：
{variant_hooks_guide}
4. **口播字数与结尾静音缓冲**：
   - 成片时长：{duration} 秒，画幅比例：{ratio}；
   - 全部口播台词必须在结束前 2 秒自然说完（预留最后 1.5–2 秒无台词闭唇微笑定格），`copywriting` 纯发声字数必须落在 **{lo_chars}～{hi_chars} 字**之间（21–22 秒黄金区间约 95–120 字，字数充裕，务必写饱满、说人话！）；
   - 结尾必须以正式 Slogan 收口：**`{slogan_target}`**（时长 >= 12 秒必带）。
5. **口播禁用词 & 发音避坑黑名单（出现任一个即刻打回）**：
   - ❌ 严禁：`中国台湾`、`四会/四會`（改说`广东源头`或`源头`）、`图册/圖冊`（改说`画册`或`款式目录`）、`A货/A貨`（改说`天然翡翠`或`天然真翡翠`）、`溢价`（改说`中间差价`或`专柜差价`）、`评论区扣`（改说`底下留言`或`私信`）、`千平`、`工厂价`、`家人们`、`买到就是赚到`、`不仙图`；
   - ❌ **口播 `copywriting` 与 `{{}}` 台词中严禁出现任何阿拉伯数字 `0-9`**！所有数字一律写中文汉字（✅ `六六六`、`八八八`、`加一`、`三百坪`、`三十五到六十五岁`、`五百新币`、`三分之一`）。

================ 四、video_prompt 2.1 电影级纪实分镜与零穿帮完整结构 ================
每条 `video_prompt` 必须写成**完整、精细、可直接送入 {model_name} 的高密度导演脚本（{duration}秒建议 1600～2800 字，绝不写 200 字笼统概括！）**，严格包含以下三大结构段：

**【第 1 段｜开头锁定参考资产与声音总控】**
按上方选定的 3 素材或 4 素材参考编号锁定花花原貌（绝不写死服装）、展厅/门头与花花纯净原声；明确全片唯一说话人、全程无背景音乐（no music）、结束前 2 秒说完台词并留 1.5–2 秒闭唇微笑定格。

**【第 2 段｜`【真实顾客探店纪实与 2.1 快切零穿帮规范】`】**
写明轻便微单 35mm-50mm 真实手持随拍纪实质感、{ratio} 满屏构图（无黑边、无字幕、无花字、无水印）、严禁磨皮美颜滤镜与AI塑料感；写清三大光学融合铁律（户外/门头同色温自然光玻璃门映真实天空街景不假亮、人群同框同画质颗粒度同反光无贴图感且无门前假排队无男路人成片背双肩包、前景独立收口背景纯净无人或仅极远景虚化人影）；写清物理器型铁律：
- 严禁写入降质词（❌ `糯种`、`细糯`、`通货`、`底子不必那么纯`）与嘴部否定词（❌ `绝不张大嘴`、`不噘嘴`、`下巴不动`）；
- 所有翡翠起量密集铺满整屏、**完全静止稳放托盘绝不自行旋转或漂浮**，按真实手腕（内径约6厘米）与指尖（戒面约1厘米、平安扣2.5至3厘米且**表面绝对光滑饱满如镜无同心圆凹槽、正中极小穿绳针孔**）物理比例呈现；
- 手镯盘以冰透白底/浅底飘阳绿花、飘蓝花、浅晴水、淡春彩为主，每只各不相同（**绝不整盘假满绿**）；
- 净瓶观音与大肚笑佛公均为**背面平整的扁平浅浮雕玉牌吊坠，完全平躺于平整无隔断的纯黑丝绒大托盘上**（配18K白金小钻扣头，绝不跨格压边框、绝不翘头变3D摆件）；
- 试戴手镯**仅左手腕单独佩戴唯一一只，右手腕完全空腕**；配角/顾问/鉴定师**一律过肩或侧后视角仅露背影侧肩与双手（绝不露正脸防抢口型/撞脸）**，强光手电单手稳握不消失且绝不叠戴头灯，礼盒只开不合；手提袋与礼盒仅饰极简金色莲花徽标绝无英文字母或杂乱小字；室内发丝自然垂顺无室内撑伞。

**【第 3 段｜逐秒分镜 `镜头1` ~ `镜头N`】**
{timeline_guide}
- 每个镜头都必须写出具体的景别、焦段/运镜、光线、人物融合动作与翡翠货盘质感描写；
- 每个镜头结尾都必须显式附上纯画外音台词行：
  `【纯画外音旁白｜说话人：主播花花（@音频1原声），画面内所有人物均无对白】：{{该镜头对应的完整有情绪口播句}}`（若为 3 素材架构则统一写 `@音频3原声`）
- 所有镜头 `{{...}}` 中的口播按顺序拼接起来，必须与 `copywriting` 字段完全一致！
{template_block}{feedback_block}
请严格按 JSON Schema 输出 `items`（长度为 {variants}，variant 从 1 到 {variants}）。"""

    structured = run_structured_llm_sync(
        prompt_text=prompt_text,
        schema_dict=_single_region_schema(),
        project_root=project_root,
        enriched_env=enriched_env,
        timeout_sec=360,
        llm_model=llm_model,
        reasoning_effort=reasoning_effort,
    )
    items = structured.get("items") or []
    if not items:
        raise RuntimeError(f"LLM 未返回「{profile.name}」的有效文案")
    for item in items:
        item["region"] = profile.name
        if master_tpl is not None:
            item["template_id"] = master_tpl["id"]
    return items


class ReferenceLockAgent(BaseAgent):
    """ADK Stage 1: Validate & lock the 4 fixed reference slots (花花, 门头, 大厅, 参考音频)."""

    prepared_audio_dir: Path
    emit_fn: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        cfg = ctx.session.state["config"]
        batch_id = ctx.session.state["batch_id"]
        raw_refs = cfg.get("references") or {}
        slots = [
            ("protagonist", "主人公花花", "image"),
            ("storefront", "门头", "image"),
            ("lobby", "大厅", "image"),
            ("reference_audio", "参考音频", "audio"),
        ]
        plan_only = bool(cfg.get("plan_only", False))
        self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message="ADK ReferenceLockAgent：校验并锁定 4 份参考素材…")
        resolved: list[dict[str, str]] = []
        missing_labels: list[str] = []
        for slot, label, kind in slots:
            src = str(raw_refs.get(slot) or "").strip()
            if not src or not Path(src).is_file():
                if plan_only or slot == "storefront":
                    missing_labels.append(label)
                    continue
                raise RuntimeError(f"请先上传并锁定「{label}」参考素材")
            final_src = src
            if kind == "audio":
                audio_info = await asyncio.to_thread(prepare_reference_audio, src, self.prepared_audio_dir)
                final_src = audio_info["path"]
                if audio_info.get("trimmed"):
                    self.emit_fn(
                        "adk_stage",
                        batch_id=batch_id,
                        agent=self.name,
                        message=f"参考音频超过 30 秒，已自动生成 {audio_info['duration_sec']:.0f}s 合规副本",
                    )
            resolved.append(
                {
                    "slot": slot,
                    "label": label,
                    "kind": kind,
                    "path": final_src,
                    "original_path": src,
                    "sha256": await asyncio.to_thread(sha256_file, final_src),
                }
            )
        if plan_only and missing_labels:
            summary = f"先看文案模式：暂跳过未上传素材（{', '.join(missing_labels)}），生视频前补齐即可"
        else:
            summary = f"4 份参考素材已锁定（SHA-256 指纹就绪）：{', '.join(r['label'] for r in resolved)}"
        self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message=summary)
        yield _make_event(ctx, self.name, summary, state_delta={"locked_refs": resolved})


class RegionCopywriterAgent(BaseAgent):
    """ADK Stage 2a: Draft 拾花集 2.1 SOP region-localized copywriting & full-reference video prompts."""

    region_name: str
    state_key: str
    feedback_key: str
    project_root: Path
    enriched_env: dict[str, str]
    emit_fn: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        cfg = ctx.session.state["config"]
        batch_id = ctx.session.state["batch_id"]
        profile = get_region_profile(self.region_name)
        feedback = str(ctx.session.state.get(self.feedback_key) or "")
        llm_model = str(cfg.get("llm_model") or DEFAULT_LLM_MODEL)
        reasoning_effort = str(cfg.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
        template_id = str(cfg.get("template_id") or "").strip()
        direct_load_tw = bool(cfg.get("direct_load_taiwan_template", True))
        tpl_hint = f"（母版 {template_id}）" if template_id else ""
        round_hint = "（第 2 轮 SOP 质检精修）" if feedback else ""
        llm_label = format_llm_display(llm_model, reasoning_effort)
        self.emit_fn(
            "adk_stage",
            batch_id=batch_id,
            agent=self.name,
            message=f"ADK 正在用 {llm_label} 按拾花集 2.1 SOP{tpl_hint} 为【{profile.name}】生成活人口播与精细分镜提示词{round_hint}…",
        )
        items = await asyncio.to_thread(
            _draft_region_sync,
            profile,
            max(1, min(3, int(cfg.get("variants_per_region", 1)))),
            int(cfg.get("duration", 21)),
            str(cfg.get("ratio", "9:16")),
            str(cfg.get("brand_brief") or ""),
            str(cfg.get("model_id", "seedance_2_5")),
            feedback,
            self.project_root,
            self.enriched_env,
            bool(cfg.get("use_fallback_planner", False)),
            llm_model,
            reasoning_effort,
            template_id,
            direct_load_tw,
        )
        msg = f"【{profile.name}】生成 {len(items)} 条 拾花集 2.1 SOP 文案与分镜提示词"
        yield _make_event(ctx, self.name, msg, state_delta={self.state_key: items})


class CopyQualityGateAgent(BaseAgent):
    """ADK Stage 2b (LoopAgent exit gate): Deterministic 拾花集 2.1 SOP quality verification."""

    region_name: str
    state_key: str
    feedback_key: str
    notes_key: str
    emit_fn: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        cfg = ctx.session.state["config"]
        batch_id = ctx.session.state["batch_id"]
        duration = int(cfg.get("duration", 21))
        profile = get_region_profile(self.region_name)
        items = ctx.session.state.get(self.state_key) or []
        issues: list[str] = []

        for idx, item in enumerate(items, start=1):
            issues.extend(validate_sop_item(item, idx, profile, duration))

        if not issues:
            note = "拾花集 2.1 SOP 质检通过（前3秒地区标识 + 发音黑名单 + 无阿拉伯数字 + 4参考绑定 + 语速合规）"
            self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message=f"【{self.region_name}】{note}")
            yield _make_event(
                ctx,
                self.name,
                note,
                state_delta={self.feedback_key: "", self.notes_key: note},
                escalate=True,
            )
        else:
            feedback = "；".join(issues)
            self.emit_fn(
                "adk_stage",
                batch_id=batch_id,
                agent=self.name,
                message=f"【{self.region_name}】ADK 2.1 SOP 质检触发自动精修：{feedback}",
            )
            yield _make_event(
                ctx,
                self.name,
                feedback,
                state_delta={self.feedback_key: feedback, self.notes_key: f"已触发 SOP 质检修订：{feedback}"},
                escalate=False,
            )


class BatchAssemblyAgent(BaseAgent):
    """ADK Stage 3: Assemble all parallel region plans into a persisted BatchRecord."""

    region_keys: list[tuple[str, str, str]]
    store: ManifestStore
    emit_fn: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        cfg = ctx.session.state["config"]
        batch_id = ctx.session.state["batch_id"]
        locked_refs = ctx.session.state["locked_refs"]
        model_id = str(cfg.get("model_id", "seedance_2_5"))
        if model_id not in LIBTV_MODELS:
            model_id = "seedance_2_5"
        plan_only = bool(cfg.get("plan_only", False))
        llm_model = str(cfg.get("llm_model") or DEFAULT_LLM_MODEL)
        reasoning_effort = str(cfg.get("reasoning_effort") or DEFAULT_REASONING_EFFORT)
        llm_label = format_llm_display(llm_model, reasoning_effort)

        jobs: list[dict[str, Any]] = []
        idx = 0
        for region_name, state_key, notes_key in self.region_keys:
            items = ctx.session.state.get(state_key) or []
            qnote = str(ctx.session.state.get(notes_key) or "ADK 2.1 SOP 质检完成")
            for item in items:
                idx += 1
                jobs.append(
                    {
                        "id": f"job_{idx:02d}_{uuid.uuid4().hex[:6]}",
                        "index": idx,
                        "region": item.get("region") or region_name,
                        "variant": int(item.get("variant", 1)),
                        "title": item["title"],
                        "hook": item["hook"],
                        "copywriting": item["copywriting"],
                        "video_prompt": item["video_prompt"],
                        "status": "planned" if plan_only else "pending",
                        "progress": 0,
                        "cached": False,
                        "detail": f"拾花集 2.1 SOP 文案与分镜已就绪（{llm_label}）" if plan_only else "等待 ADK 量产队列提交 LibTV…",
                        "output_path": None,
                        "task_id": None,
                        "error": None,
                        "gate_check": None,
                        "adk_stage": "assembled",
                        "quality_notes": qnote,
                    }
                )

        regions = [r for r, _, _ in self.region_keys]
        batch: dict[str, Any] = {
            "id": batch_id,
            "name": cfg.get("batch_name") or f"拾花集2.1_{'·'.join(regions[:3])}",
            "created_at": utc_now(),
            "status": "planned" if plan_only else "running",
            "adk_pipeline": f"google-adk {adk_version()} · {llm_label} · 拾花集2.1 SOP",
            "llm_model": llm_model,
            "reasoning_effort": reasoning_effort,
            "model_id": model_id,
            "model_name": LIBTV_MODELS[model_id]["name"],
            "ratio": normalize_ratio(model_id, str(cfg.get("ratio", "9:16"))),
            "duration": int(cfg.get("duration", 21)),
            "resolution": normalize_resolution(model_id, str(cfg.get("resolution", LIBTV_MODELS[model_id]["default_resolution"]))),
            "enable_sound": bool(cfg.get("enable_sound", True)),
            "count": int(cfg.get("count", 1)),
            "enable_portrait_check": bool(cfg.get("enable_portrait_check", True)),
            "concurrency": max(1, min(4, int(cfg.get("concurrency", 2)))),
            "brand_brief": str(cfg.get("brand_brief") or ""),
            "normalize_loudness": bool(cfg.get("normalize_loudness", False)),
            "references": locked_refs,
            "jobs": jobs,
        }
        self.store.save_batch(batch_id, batch)
        self.emit_fn("plan_ready", batch=batch)
        summary = f"ADK 编排完成：共 {len(jobs)} 条拾花集 2.1 SOP 多地区任务已入队"
        self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message=summary)
        yield _make_event(ctx, self.name, summary, state_delta={"batch": batch})


class LibtvBatchProductionAgent(BaseAgent):
    """ADK Stage 4: Execute LibTV mixed2video batch generation with SHA-256 cache guard & FFmpeg gate."""

    store: ManifestStore
    execute_fn: Any
    emit_fn: Any

    model_config = {"arbitrary_types_allowed": True}

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        cfg = ctx.session.state["config"]
        batch = ctx.session.state["batch"]
        batch_id = batch["id"]
        if bool(cfg.get("plan_only", False)):
            self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message="当前为先看文案模式，跳过扣费生视频阶段")
            self.emit_fn("batch_done", batch=batch)
            yield _make_event(ctx, self.name, "plan_only 完成")
            return

        self.emit_fn("adk_stage", batch_id=batch_id, agent=self.name, message="ADK LibtvBatchProductionAgent：启动防重缓存校验与批量生视频…")
        updated_batch = await asyncio.to_thread(self.execute_fn, self.store, batch)
        yield _make_event(
            ctx,
            self.name,
            f"ADK 批量生视频结束：{updated_batch['status']}",
            state_delta={"batch": updated_batch},
        )


def build_adk_production_pipeline(
    regions: list[str],
    store: ManifestStore,
    prepared_audio_dir: Path,
    project_root: Path,
    enriched_env: dict[str, str],
    execute_fn: Any,
    emit_fn: EmitFn,
) -> SequentialAgent:
    """Build the full Google ADK Sequential -> Parallel -> Loop -> BatchProduction workflow."""
    region_sub_agents: list[BaseAgent] = []
    region_keys: list[tuple[str, str, str]] = []

    for idx, region in enumerate(regions, start=1):
        safe_id = f"r{idx}"
        state_key = f"region_plan_{safe_id}"
        feedback_key = f"region_feedback_{safe_id}"
        notes_key = f"region_notes_{safe_id}"
        region_keys.append((region, state_key, notes_key))

        writer = RegionCopywriterAgent(
            name=f"RegionCopywriter_{safe_id}",
            region_name=region,
            state_key=state_key,
            feedback_key=feedback_key,
            project_root=project_root,
            enriched_env=enriched_env,
            emit_fn=emit_fn,
        )
        checker = CopyQualityGateAgent(
            name=f"CopyQualityGate_{safe_id}",
            region_name=region,
            state_key=state_key,
            feedback_key=feedback_key,
            notes_key=notes_key,
            emit_fn=emit_fn,
        )
        loop = LoopAgent(
            name=f"RegionQualityLoop_{safe_id}",
            sub_agents=[writer, checker],
            max_iterations=2,
        )
        region_sub_agents.append(loop)

    parallel_directors = ParallelAgent(
        name="RegionDirectorParallelAgent",
        sub_agents=region_sub_agents,
    )

    ref_lock = ReferenceLockAgent(
        name="ReferenceLockAgent",
        prepared_audio_dir=prepared_audio_dir,
        emit_fn=emit_fn,
    )
    assembler = BatchAssemblyAgent(
        name="BatchAssemblyAgent",
        region_keys=region_keys,
        store=store,
        emit_fn=emit_fn,
    )
    producer = LibtvBatchProductionAgent(
        name="LibtvBatchProductionAgent",
        store=store,
        execute_fn=execute_fn,
        emit_fn=emit_fn,
    )

    return SequentialAgent(
        name="FVideoADKProductionPipeline",
        sub_agents=[ref_lock, parallel_directors, assembler, producer],
    )


async def run_adk_production_async(
    cfg: dict[str, Any],
    store: ManifestStore,
    prepared_audio_dir: Path,
    project_root: Path,
    enriched_env: dict[str, str],
    execute_fn: Any,
    emit_fn: EmitFn,
) -> dict[str, Any]:
    regions = [str(r).strip() for r in (cfg.get("regions") or []) if str(r).strip()]
    if not regions:
        raise RuntimeError("请至少选择 1 个目标地区")

    batch_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    pipeline = build_adk_production_pipeline(
        regions=regions,
        store=store,
        prepared_audio_dir=prepared_audio_dir,
        project_root=project_root,
        enriched_env=enriched_env,
        execute_fn=execute_fn,
        emit_fn=emit_fn,
    )

    runner = InMemoryRunner(agent=pipeline, app_name="fvideo_adk_factory")
    session = await runner.session_service.create_session(
        app_name="fvideo_adk_factory",
        user_id="fvideo_local_user",
        state={"config": cfg, "batch_id": batch_id},
    )

    trigger = genai_types.Content(
        role="user",
        parts=[genai_types.Part(text=f"Launch FVideo ADK production batch {batch_id} for regions: {', '.join(regions)}")],
    )
    async for _event in runner.run_async(
        user_id="fvideo_local_user",
        session_id=session.id,
        new_message=trigger,
    ):
        pass

    final_session = await runner.session_service.get_session(
        app_name="fvideo_adk_factory",
        user_id="fvideo_local_user",
        session_id=session.id,
    )
    return (final_session.state if final_session else {}).get("batch") or store.get_batch(batch_id) or {}
