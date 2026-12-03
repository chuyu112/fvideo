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
