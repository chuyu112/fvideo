from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# ---------- Pipeline C (BGM / Foley Rescoring) Schemas ----------

BGM_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cuts", "foley_events", "mood_curve", "music_style"],
    "properties": {
        "cuts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["timestamp_sec", "description"],
                "properties": {
                    "timestamp_sec": {"type": "number", "minimum": 0},
                    "description": {"type": "string"},
                },
            },
        },
        "foley_events": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["timestamp_sec", "action", "sfx_cue"],
                "properties": {
                    "timestamp_sec": {"type": "number", "minimum": 0},
                    "action": {"type": "string"},
                    "sfx_cue": {"type": "string"},
                    "intensity": {"type": "number", "minimum": 1, "maximum": 10},
                },
            },
        },
        "mood_curve": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["start_sec", "end_sec", "mood", "intensity"],
                "properties": {
                    "start_sec": {"type": "number", "minimum": 0},
                    "end_sec": {"type": "number", "minimum": 0},
                    "mood": {"type": "string"},
                    "intensity": {"type": "number", "minimum": 1, "maximum": 10},
                    "music_directive": {"type": "string"},
                },
            },
        },
        "music_style": {"type": "string", "minLength": 1},
    },
}


# ---------- Pipeline B (Foreign Video Chinese Dubbing) Schemas ----------

DUB_DIALOGUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["lines"],
    "properties": {
        "lines": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["line_id", "start_sec", "end_sec", "duration_sec", "speaker_id", "original_text"],
                "properties": {
                    "line_id": {"type": "string"},
                    "start_sec": {"type": "number", "minimum": 0},
                    "end_sec": {"type": "number", "minimum": 0},
                    "duration_sec": {"type": "number", "exclusiveMinimum": 0},
                    "speaker_id": {"type": "string"},
                    "emotion": {"type": "string"},
                    "original_text": {"type": "string"},
                    "visual_context": {"type": "string"},
                },
            },
        },
        "has_hard_subtitles": {"type": "boolean"},
    },
}

DUB_TRANSLATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["translations"],
    "properties": {
        "translations": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["line_id", "zh_text"],
                "properties": {
                    "line_id": {"type": "string"},
                    "zh_text": {"type": "string", "minLength": 1},
                },
            },
        }
    },
}


# ---------- Pipeline A (Audio Novel -> Video Drama) Schemas ----------

DRAMA_SCRIPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "characters", "scenes", "props", "segments"],
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "appearance", "voice_style"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "appearance": {"type": "string", "minLength": 1},
                    "voice_style": {"type": "string"},
                },
            },
        },
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "description"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "description": {"type": "string", "minLength": 1},
                },
            },
        },
        "props": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "description"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "description": {"type": "string"},
                },
            },
        },
        "segments": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["segment_id", "dialogue_script", "shots"],
                "properties": {
                    "segment_id": {"type": "string", "minLength": 1},
                    "dialogue_script": {"type": "string", "minLength": 1},
                    "emotion": {"type": "string"},
                    "bgm_cue": {"type": "string"},
                    "shots": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["shot_id", "visual_prompt", "hero_shot"],
                            "properties": {
                                "shot_id": {"type": "string", "minLength": 1},
                                "visual_prompt": {"type": "string", "minLength": 1},
                                "hero_shot": {"type": "boolean"},
                                "motion_type": {"type": "string"},
                                "weight": {"type": "number", "exclusiveMinimum": 0},
                                "character_names": {"type": "array", "items": {"type": "string"}},
                                "scene_name": {"type": "string"},
                                "subtitle": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
    },
}


# ---------- Deterministic Utilities ----------


def count_chinese_spoken_chars(text: str) -> int:
    """Count Chinese characters (plus spoken alphanumeric tokens) excluding punctuation/whitespace."""
    return len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))


def validate_dub_speech_rates(
    lines: list[dict[str, Any]],
    translations: list[dict[str, Any]],
    *,
    min_cps: float = 3.5,
    max_cps: float = 4.8,
    short_utterance_floor_sec: float = 0.8,
) -> list[dict[str, Any]]:
    """
    Enforce AGENTS.md hard formula: len(Chinese spoken chars) / duration_sec in [3.5, 4.8]
    for all non-trivial lines (duration_sec >= 0.8s). Returns list of violating line diagnostics.
    """
    trans_map = {str(t["line_id"]): str(t["zh_text"]) for t in translations}
    violations: list[dict[str, Any]] = []
    for line in lines:
        lid = str(line["line_id"])
        dur = float(line["duration_sec"])
        zh = trans_map.get(lid, "")
        chars = count_chinese_spoken_chars(zh)
        if not zh.strip():
            violations.append(
                {
                    "line_id": lid,
                    "reason": "missing_translation",
                    "duration_sec": dur,
                    "chars": 0,
                    "cps": 0.0,
                }
            )
            continue
        if dur < short_utterance_floor_sec:
            continue
        cps = round(chars / dur, 2)
        if cps < min_cps or cps > max_cps:
            target_lo = max(1, round(dur * min_cps))
            target_hi = max(target_lo, round(dur * max_cps))
            violations.append(
                {
                    "line_id": lid,
                    "reason": "too_fast" if cps > max_cps else "too_slow",
                    "duration_sec": dur,
                    "chars": chars,
                    "cps": cps,
                    "target_chars_range": [target_lo, target_hi],
                    "zh_text": zh,
                }
            )
    return violations


def assemble_bgm_timeline_prompt(
    analysis: dict[str, Any],
    *,
    duration_sec: float,
    blocking_issues: list[str] | None = None,
) -> str:
    """Deterministically compile拉片 analysis JSON into a timeline-cued Seed Audio 1.5 prompt."""
    style = str(analysis.get("music_style") or "电影感现代配乐")
    lines = [
        f"总时长约 {duration_sec:.1f} 秒，整体配乐风格：{style}。",
        "混音原则：有人声或主体特写时音乐自然压低，空镜与镜头切换高潮处音乐渐推，结尾 1.5 秒自然淡出收束无突兀截断。",
        "【情绪曲线时间轴】",
    ]
    for seg in analysis.get("mood_curve") or []:
        s = float(seg.get("start_sec", 0.0))
        e = float(seg.get("end_sec", duration_sec))
        mood = seg.get("mood", "平稳")
        intensity = seg.get("intensity", 5)
        directive = seg.get("music_directive") or ""
        suffix = f"，{directive}" if directive else ""
        lines.append(f"- {s:05.2f}s–{e:05.2f}s：情绪={mood}（强度 {intensity}/10）{suffix}")

    foley = analysis.get("foley_events") or []
    if foley:
        lines.append("【关键拟音卡点】")
        for ev in foley:
            ts = float(ev.get("timestamp_sec", 0.0))
            action = ev.get("action", "")
            sfx = ev.get("sfx_cue", "")
            lines.append(f"- {ts:05.2f}s：{action} -> 拟音「{sfx}」")

    cuts = analysis.get("cuts") or []
    if cuts:
        cut_marks = ", ".join(f"{float(c.get('timestamp_sec', 0.0)):.2f}s" for c in cuts[:12])
        lines.append(f"【主要镜头切点】{cut_marks}")

    if blocking_issues:
        lines.append("【上一轮独立质检打回项（本轮必须逐项修正）】")
        for issue in blocking_issues:
            lines.append(f"- {issue}")

    return "\n".join(lines)


# ---------- Commercial Seed Audio 1.5 (fvideo × Jimeng CLI) Prompt Compilers ----------


def select_audio_routing_mode(
    *,
    has_vocal: bool,
    has_physical_sfx_cues: bool = True,
    need_full_dub: bool = False,
    budget_fast_mode: bool = False,
) -> str:
    """
    Deterministic Agent routing matrix from the fvideo × Jimeng CLI Seed Audio 1.5 SOP:
      - `dual_pass`: spoken commercial video with physical action cues (default)
      - `bgm_only`: spoken video without prominent physical cues or high-throughput fast mode
      - `single_pass`: silent B-roll / product showcase (no spoken vocal)
      - `full_dub`: completely silent video requiring full voiceover + music dubbing
    """
    if need_full_dub:
        return "full_dub"
    if not has_vocal:
        return "single_pass"
    if budget_fast_mode or not has_physical_sfx_cues:
        return "bgm_only"
    return "dual_pass"


def compile_bgm_track_prompt(
    *,
    duration_sec: float,
    style_desc: str = "轻奢东方温润质感纯器乐背景配乐，钢琴与清雅弦乐点缀",
    overall_instruments: str = "温暖通透的室内乐钢琴与轻柔弦乐铺底，律动平稳优雅，中频留白克制",
    mood_curve: list[dict[str, Any]] | None = None,
    end_fade_buffer_sec: float = 0.5,
    blocking_issues: list[str] | None = None,
) -> str:
    """Template A: Pure instrumental BGM track with strict anti-vocal & anti-SFX mutual-exclusion lock."""
    dur = max(1.0, round(float(duration_sec), 1))
    end_fade = max(0.5, round(dur - max(0.4, min(0.6, float(end_fade_buffer_sec))), 1))
    style = style_desc.strip() or "轻奢东方温润质感纯器乐背景配乐"
    overall = overall_instruments.strip() or style

    lines = [
        "全局设定",
        f"为无音轨商业宣传片生成一条 {dur:.1f} 秒的纯器乐立体声背景配乐，与参考视频同长。",
        "严格禁止任何人声、对白、旁白、和声哼唱及环境动作音效（纯器乐独奏/室内乐，绝对无任何声带发声）。",
        f"整体曲风为 {style}，音色清澈高级、中频克制留白以充分避让后期人声口播；"
        f"音乐在 {end_fade:.1f} 秒处落于干净和弦自然收尾，留出余韵不被突兀切断。",
        "",
        "全程铺底轨",
        f"[0.0s:{dur:.1f}s] [BGM] {overall}",
        "",
        "分段时间轴",
    ]

    if mood_curve:
        for seg in mood_curve:
            s = max(0.0, round(float(seg.get("start_sec", 0.0)), 1))
            e = min(dur, round(float(seg.get("end_sec", dur)), 1))
            mood = str(seg.get("mood") or "平稳推进").strip()
            directive = str(seg.get("music_directive") or "").strip()
            desc = f"{mood}，{directive}" if directive else mood
            if e >= dur - 0.15:
                desc = f"{desc}，在 {end_fade:.1f} 秒处干净收束。"
            lines.append(f"[{s:.1f}s:{e:.1f}s] [BGM] {desc}")
    else:
        t1 = round(dur * 0.18, 1)
        t2 = round(dur * 0.62, 1)
        t3 = round(dur * 0.85, 1)
        lines.extend(
            [
                f"[0.0s:{t1:.1f}s] [BGM] 轻盈清澈起奏，迅速建立高级画面氛围，中频保持通透留白。",
                f"[{t1:.1f}s:{t2:.1f}s] [BGM] 平稳克制铺底推进，轻柔陪衬人声口播不抢频段。",
                f"[{t2:.1f}s:{t3:.1f}s] [BGM] 情绪与质感细腻升温，弦乐轻抚点亮高光细节。",
                f"[{t3:.1f}s:{dur:.1f}s] [BGM] 优雅舒缓落版，在 {end_fade:.1f} 秒处干净收束。",
            ]
        )

    if blocking_issues:
        lines.append("")
        lines.append("【质检修正要求】")
        for issue in blocking_issues:
            lines.append(f"- {issue}")

    return "\n".join(lines)


def compile_sfx_track_prompt(
    *,
    duration_sec: float,
    foley_events: list[dict[str, Any]] | None = None,
    sfx_hint: str = "",
    max_events: int = 4,
    blocking_issues: list[str] | None = None,
) -> str:
    """Template B: Pure physical action SFX track with strict no-music / silence-outside-windows lock."""
    dur = max(1.0, round(float(duration_sec), 1))
    lines = [
        "全局设定",
        f"为无音轨商业宣传片生成一条 {dur:.1f} 秒的纯物理动作音效轨，与参考视频同长。",
        "严格禁止任何背景音乐、旋律、乐器声、人声、对白与持续性人群/脚步杂音。",
        "仅在以下标注的精确时间窗内生成干爽、真实、克制的立体声动作音效，其余所有空白时段必须保持绝对静音。",
        "",
        "分段时间轴",
    ]

    picked_events = list(foley_events or [])[: max(1, int(max_events))]
    if picked_events:
        for ev in picked_events:
            s = max(0.0, round(float(ev.get("start_sec", ev.get("timestamp_sec", 0.0))), 1))
            default_end = min(dur, round(s + 1.0, 1))
            e = min(dur, round(float(ev.get("end_sec", default_end)), 1))
            if e <= s:
                e = min(dur, round(s + 0.6, 1))
            action = str(ev.get("action") or "").strip()
            cue = str(ev.get("sfx_cue") or ev.get("desc") or "").strip()
            desc = f"{action}：{cue}" if (action and cue) else (cue or action or "轻柔真实物理动作音效")
            lines.append(f"[{s:.1f}s:{e:.1f}s] [SFX] {desc}")
    else:
        hint = sfx_hint.strip() or "清脆温润的珠宝/物件轻触与翻动精美画册纸页声"
        t_open_e = min(dur, 1.2)
        t_mid_s = round(dur * 0.42, 1)
        t_mid_e = min(dur, round(t_mid_s + 1.2, 1))
        t_late_s = round(dur * 0.72, 1)
        t_late_e = min(dur, round(t_late_s + 1.0, 1))
        lines.extend(
            [
                f"[0.2s:{t_open_e:.1f}s] [SFX] 开场柔和轻量转场气息声，干爽克制。",
                f"[{t_mid_s:.1f}s:{t_mid_e:.1f}s] [SFX] {hint}。",
                f"[{t_late_s:.1f}s:{t_late_e:.1f}s] [SFX] 细微干爽的收尾物件轻放/翻页声，随后完全静音。",
            ]
        )

    if blocking_issues:
        lines.append("")
        lines.append("【质检修正要求】")
        for issue in blocking_issues:
            lines.append(f"- {issue}")

    return "\n".join(lines)


def compile_full_dub_prompt(
    *,
    duration_sec: float,
    dialogue_script: str,
    style_desc: str = "自然克制的轻奢商业氛围配乐与微弱物理拟音",
    has_ref_audio: bool = False,
    ref_placeholder: str = "@音频1",
    end_fade_buffer_sec: float = 0.5,
    blocking_issues: list[str] | None = None,
) -> str:
    """
    FULL_DUB template: includes mandatory anti-subtitle-reading guardrail and omits
    voice age/timbre adjectives when `@音频1` voice cloning reference is bound.
    """
    dur = max(1.0, round(float(duration_sec), 1))
    end_fade = max(0.5, round(dur - max(0.4, min(0.6, float(end_fade_buffer_sec))), 1))
    script_clean = dialogue_script.strip()
    voice_rule = (
        f"说话人音色严格绑定参考音频 {ref_placeholder}，完整还原参考原声纹与语感。"
        if has_ref_audio
        else "说话人吐字清晰自然、真诚亲切、贴合商业短视频节奏。"
    )
    lines = [
        "全局设定",
        f"为无音轨视频生成一条 {dur:.1f} 秒的完整声轨（人声口播 + 克制铺底音乐），与参考视频同长。",
        voice_rule,
        "画面中的所有字幕、门头招牌、Logo、包装文字均无需朗读，仅朗读下方指定口播台词。",
        f"背景配乐为 {style_desc.strip() or '轻柔克制纯器乐'}，"
        f"说话时自然压低避让人声，在 {end_fade:.1f} 秒处自然收尾。",
        "",
        "全程铺底轨",
        f"[0.0s:{dur:.1f}s] [BGM] 轻柔克制纯器乐铺底，人声处自然退让，{end_fade:.1f} 秒干净收束。",
        "",
        "分段时间轴",
        f"[0.0s:{max(0.5, round(dur - 0.8, 1)):.1f}s] [VOICE] {script_clean}",
    ]
    if blocking_issues:
        lines.append("")
        lines.append("【质检修正要求】")
        for issue in blocking_issues:
            lines.append(f"- {issue}")
    return "\n".join(lines)


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt_file(entries: list[dict[str, Any]], srt_path: str | Path) -> str:
    """Write standard UTF-8 .srt subtitle file from [{start_sec, end_sec, text}, ...]."""
    dst = Path(srt_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = []
    for idx, entry in enumerate(entries, start=1):
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        start = _fmt_srt_time(float(entry.get("start_sec", 0.0)))
        end = _fmt_srt_time(max(float(entry.get("start_sec", 0.0)) + 0.2, float(entry.get("end_sec", 0.5))))
        blocks.append(f"{idx}\n{start} --> {end}\n{text}")
    dst.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return str(dst)
