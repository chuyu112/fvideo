"""Clean-slate, transparent Stage-1 (copywriting) & Stage-2 (storyboard) engine.

Zero hidden bans, zero legacy skeleton/proof templates:
- Stage-1 learns directly from the 101 finished-jade hit originals + plain PLAYBOOK.md.
- Role mode (主理人 vs 访客) is controlled directly by the App slider (`1:9` .. `9:1`).
- Stage-2 picks 2–3 real PNGs from `assets_library/product_showcase_reference_200/` so they
  co-appear with the showroom in multi-ref video generation, while additional jade shots use T2V
  with unified visual styling.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

from showroom_copy.language import MANDARIN_VOICE, copy_language_rule
from showroom_copy.pacing import speech_range_label, speech_seconds
from showroom_copy.wording import (
    BANGLE_COPY_GUIDE,
    BANGLE_TRAY,
    CATALOG_SPREAD,
    CERTIFICATE_REF,
    OPENING_LINE_RULE,
    PRIVATE_SHOW_GUIDE,
    SHOWROOM_VALUE_GUIDE,
    SHOWROOM_WORDING,
    SPEECH_SCRIPT,
    STOREFRONT_SPACE,
    STORYBOARD_GUIDELINES,
    TAIWAN_VOICE_RULE,
    bangle_demo_for,
    bangle_wrist,
    visual_guidance,
    wording_issue,
)
from workflows.product_showcase_library import (
    load_showcase_prompt_library,
    matches_high_ice_bangle,
    needs_high_ice_bangle,
    skip_automatic_reference,
)

DEFAULT_HOST_SHARE_TENTHS = 5
_REF200_DIR = Path(__file__).resolve().parent.parent / "assets_library" / "product_showcase_reference_200"
_REF200_CACHE: tuple[float, list[dict[str, str]]] | None = None
_REGIONS_SKILL_DIR = Path(__file__).resolve().parent.parent / "skills" / "regions"
_REGION_PROFILE_CACHE: dict[str, tuple[int, str]] = {}
_FAMILY_LABELS: dict[str, str] = {
    "A": "A·亲历发现",
    "B": "B·他人背书",
    "C": "C·认知缺口",
    "D": "D·情感价值",
    "E": "E·理性决策",
}

_REGION_CORPUS_NAMES: dict[str, str] = {
    "tw": "台湾",
    "hk": "香港",
    "sg": "新加坡",
    "jp": "日本",
}


def load_region_agent_profile(
    profile_id: str,
    regions_dir: Path | None = None,
    *,
    section: str = "all",
) -> str:
    """Load `skills/regions/<id>.md` (mtime-cached hot reload), optionally slicing `copy` vs `visual` section."""
    base = regions_dir or _REGIONS_SKILL_DIR
    safe_id = "".join(ch for ch in str(profile_id or "").lower() if ch.isalnum() or ch in ("_", "-"))
    target = base / f"{safe_id}.md" if safe_id else base / "_default.md"
    if not target.is_file():
        target = base / "_default.md"
    if not target.is_file():
        return ""
    key = str(target.resolve())
    try:
        mtime_ns = target.stat().st_mtime_ns
    except OSError:
        return ""
    cached = _REGION_PROFILE_CACHE.get(key)
    if cached is not None and cached[0] == mtime_ns:
        text = cached[1]
    else:
        text = target.read_text(encoding="utf-8").strip()
        _REGION_PROFILE_CACHE[key] = (mtime_ns, text)
    if section == "all":
        return text
    lines = text.splitlines()
    title = lines[0] if lines and lines[0].startswith("# ") else ""
    parts: list[str] = [title] if title else []
    cur_heading = ""
    cur_buf: list[str] = []

    def _flush() -> None:
        if not cur_heading or not cur_buf:
            return
        is_visual = "画面" in cur_heading or "地标" in cur_heading
        if (section == "copy" and not is_visual) or (section == "visual" and is_visual):
            parts.append(cur_heading)
            parts.extend(cur_buf)

    for ln in lines[1:] if title else lines:
        if ln.startswith("## "):
            _flush()
            cur_heading = ln
            cur_buf = []
        elif cur_heading:
            cur_buf.append(ln)
    _flush()
    return "\n".join(parts).strip() if len(parts) > 1 else text


_SHORT_SINGLE_ITEM_IDS: frozenset[str] = frozenset({"#036", "#038", "#008", "#050", "#062", "#078"})


def _sample_diverse_entries(
    pool: list[dict[str, Any]],
    k: int,
    *,
    seed: int | None = None,
    prefer_short_single: bool = False,
) -> list[dict[str, Any]]:
    """Sample k diverse real originals (mixing short/medium/long or prioritizing 14s single-item hits)."""
    if len(pool) <= k:
        return list(pool)
    rng = random.Random(seed) if seed is not None else random.Random()
    if prefer_short_single:
        shorts = [
            e for e in pool
            if str(e.get("id") or "") in _SHORT_SINGLE_ITEM_IDS or len(str(e.get("text") or "")) <= 85
        ]
        rest = [e for e in pool if e not in shorts]
        rng.shuffle(shorts)
        rng.shuffle(rest)
        picked = shorts[: max(2, k - 1)]
        picked.extend(rest[: max(0, k - len(picked))])
        return picked[:k]

    # Stratify by length so each prompt sees varied pacing rather than converging to the full-corpus mean
    ordered = sorted(pool, key=lambda e: len(str(e.get("text") or "")))
    buckets = [ordered[i::k] for i in range(k)]
    picked: list[dict[str, Any]] = []
    for b in buckets:
        if b:
            picked.append(rng.choice(b))
    rng.shuffle(picked)
    return picked[:k]


# 4 Regional Market Corpus Clusters:
#   1. hk_cantonese      : 香港（粤语单独一池）
#   2. asia_mandarin     : 台湾 / 新加坡 / 马来西亚 / 泰国 / 日本 / 韩国（+ 越南）共享亚洲华语池
#   3. anglo_diaspora    : 澳大利亚 / 新西兰 / 加拿大 / 美国共享澳新美加池
#   4. europe_continental: 英国 / 德国 / 瑞士等欧洲国家共享欧洲池
REGIONAL_CORPUS_CLUSTERS: dict[str, dict[str, Any]] = {
    "hk_cantonese": {
        "name": "香港粤语专属池",
        "members": ("hk",),
        "tone_hint": "香港说粤语单独一池，重点学地道香港粤语口语与气口，保留粤语用词，口播直接用繁體中文写作。",
    },
    "asia_mandarin": {
        "name": "台新马泰日韩亚洲池",
        "members": ("tw", "sg", "my", "th", "jp", "kr", "vn"),
        "tone_hint": "台湾、新加坡、马来西亚、泰国、日本、韩国共享亚洲华语爆款池（不含粤语），学开场钩子与真人聊天节奏，输出按目标地区文字与本地习惯表达。",
    },
    "anglo_diaspora": {
        "name": "澳新美加华人池",
        "members": ("au", "nz", "ca", "us"),
        "tone_hint": "澳大利亚、新西兰、加拿大、美国共享国语节奏。按目标市场选当地生活细节，像真人聊天一样讲明顾客能得到什么。",
    },
    "europe_continental": {
        "name": "英德瑞欧洲华人池",
        "members": ("uk", "de", "ch", "fr", "it", "nl", "es", "at", "eu", "global"),
        "tone_hint": "英国、德国、瑞士等欧洲华人市场共享国语爆款节奏池（不含粤语），语气克制雅致，学开场钩子与真人聊天节奏，重天然种水与权威证书。",
    },
}


def resolve_corpus_cluster(profile_id: str) -> tuple[str, dict[str, Any]]:
    pid = str(profile_id or "").strip().lower()
    for cid, spec in REGIONAL_CORPUS_CLUSTERS.items():
        if pid in spec["members"]:
            return cid, spec
    return "default", {
        "name": "当地华人通用池",
        "members": (),
        "tone_hint": "用目标市场的自然华语讲选购经历，未提供的地标、货币和本地活动不编造。",
    }


def format_region_hit_corpus(
    profile_id: str,
    entries: list[dict[str, Any]],
    *,
    sample_size: int = 4,
    seed: int | None = None,
    prefer_short_single: bool = False,
) -> str:
    """Build a cluster-pooled, per-job sampled hit-copy corpus block.

    Clusters:
      - HK Cantonese (`hk`): 3 HK Cantonese anchors + 2 cross-market rhythm refs (output 100% Cantonese)
      - Asia Mandarin (`tw`/`sg`/`my`/`th`/`vn`/`jp`): shared 56-item Mandarin pool (TW+SG+JP, zero Cantonese);
        when local entries exist (TW/SG), anchors 2 local + (k-2) sister-market samples for freshness.
      - Anglo Diaspora (`au`/`nz`/`ca`/`us`/`uk`): shared Mandarin pool (zero Cantonese), k sampled per job.
      - Europe Continental (`de`/`ch`/`fr`...): shared Mandarin pool (zero Cantonese), k sampled per job.
    """
    if not entries:
        return ""
    k = max(2, min(8, int(sample_size or 4)))
    pid = str(profile_id or "").strip().lower()
    cluster_id, cluster_spec = resolve_corpus_cluster(pid)
    cluster_name = str(cluster_spec["name"])
    tone_hint = str(cluster_spec["tone_hint"])

    target_region = _REGION_CORPUS_NAMES.get(pid, "")
    local_entries = [e for e in entries if target_region and e.get("region") == target_region]
    # Pure Mandarin finished-jade pool (TW 28 + SG 25 + JP 3 = 56; excludes HK Cantonese)
    mandarin_pool = [e for e in entries if e.get("region") in {"台湾", "新加坡", "日本"}] or [
        e for e in entries if e.get("region") != "香港"
    ]

    # 1) Hong Kong Cantonese dedicated anchor + cross-market rhythm refs
    if cluster_id == "hk_cantonese" and local_entries:
        local_picked = _sample_diverse_entries(
            local_entries,
            min(len(local_entries), max(3, k - 1)),
            seed=seed,
            prefer_short_single=prefer_short_single,
        )
        rhythm_picked = _sample_diverse_entries(
            mandarin_pool,
            2,
            seed=(seed + 97) if seed is not None else None,
            prefer_short_single=prefer_short_single,
        )
        parts = [
            f"【101条实测跑量真爆款口播全集 · 香港专属池（本条随机抽 {len(local_picked)}/{len(local_entries)} 条粤语原话，{tone_hint}）】",
            "\n".join(f"[{e['id']}|{e['region']}] {e['text']}" for e in local_picked),
        ]
        if rhythm_picked:
            parts.append(
                f"\n【跨区节奏结构补充（{len(rhythm_picked)} 条，仅学开场抓停与转折节奏，输出必须 100% 用地道香港粤语）】"
            )
            parts.append("\n".join(f"[{e['id']}|{e['region']}] {e['text']}" for e in rhythm_picked))
        return "\n".join(parts)

    # 2) Asia Mandarin cluster (`tw`/`sg`/`my`/`th`/`jp`/`kr`): anchor local entries + sister-market Mandarin hits
    if cluster_id == "asia_mandarin" and local_entries:
        sister_entries = [e for e in mandarin_pool if e not in local_entries]
        local_k = min(len(local_entries), max(1, k // 2))
        sister_k = min(len(sister_entries), max(0, k - local_k))
        local_picked = _sample_diverse_entries(
            local_entries, local_k, seed=seed, prefer_short_single=prefer_short_single
        )
        sister_picked = _sample_diverse_entries(
            sister_entries,
            sister_k,
            seed=(seed + 131) if seed is not None else None,
            prefer_short_single=prefer_short_single,
        )
        picked = [*local_picked, *sister_picked]
        lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in picked]
        return (
            f"【101条实测跑量真爆款口播全集 · {cluster_name}（本条抽 {len(local_picked)} 条{target_region}本地 + "
            f"{len(sister_picked)} 条跨区，共 {len(picked)}/{len(mandarin_pool)} 条；{tone_hint}）】\n"
            + "\n".join(lines)
        )

    # 3) Anglo Diaspora (`au`/`nz`/`ca`/`us`/`uk`), Europe Continental (`de`/`ch`...), and MY/TH/VN
    pool = mandarin_pool or entries
    picked = _sample_diverse_entries(pool, k, seed=seed, prefer_short_single=prefer_short_single)
    lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in picked]
    return (
        f"【101条实测跑量真爆款口播全集 · {cluster_name}（本条随机抽 {len(picked)}/{len(pool)} 条成品翡翠真爆款原话；{tone_hint}）】\n"
        + "\n".join(lines)
    )


def load_copy_archetypes(path: Path | None = None) -> list[dict[str, Any]]:
    """Return the unified distilled copy archetypes from `assets_library/skeletons.json`."""
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return [dict(item) for item in (raw.get("skeletons") or raw.get("archetypes") or []) if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            return []
    from workflows.shihuaji_assets import load_skeleton_library

    lib = load_skeleton_library()
    return [dict(item) for item in (lib.get("skeletons") or []) if isinstance(item, dict)]


def _resolve_theme_labels(
    skeleton: dict[str, Any] | None,
    library_meta: dict[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    """Return `(theme_id, theme_name, sub_theme_id, sub_theme_name)` for a content template."""
    if not isinstance(skeleton, dict):
        return ("showroom", "展厅类", "showroom.host", "主理人类")
    theme_id = str(skeleton.get("themeId") or "showroom").strip()
    sub_id = str(skeleton.get("subThemeId") or "").strip()
    default_themes = {"showroom": "展厅类", "drama": "故事短剧类", "tvc": "TVC类"}
    default_subs = {
        "showroom.host": "主理人类",
        "showroom.visitor": "访客类",
        "drama.reversal": "买贵反转剧",
        "drama.family_gift": "送礼传家剧",
        "drama.social_flex": "社交名场面剧",
        "tvc.brand_film": "品牌形象大片",
        "tvc.macro_couture": "单品高定微距",
        "tvc.oriental_mood": "东方美学氛围片",
    }
    theme_map = dict(default_themes)
    sub_map = dict(default_subs)
    if isinstance(library_meta, dict):
        for t in library_meta.get("themes") or []:
            if isinstance(t, dict) and t.get("id") and t.get("name"):
                theme_map[str(t["id"])] = str(t["name"])
        for st in library_meta.get("subThemes") or []:
            if isinstance(st, dict) and st.get("id") and st.get("name"):
                sub_map[str(st["id"])] = str(st["name"])
    theme_name = theme_map.get(theme_id, theme_id or "展厅类")
    if not sub_id:
        sub_id = "showroom.visitor" if skeleton.get("roleMode") == "visitor" else "showroom.host"
    sub_name = sub_map.get(sub_id, sub_id)
    return (theme_id, theme_name, sub_id, sub_name)


_DEFAULT_THEME_SLOTS: dict[str, list[tuple[str, str]]] = {
    "showroom": [
        ("slot_1", "0–3s 抓停钩子"),
        ("slot_2", "3–10s 破题反差"),
        ("slot_3", "10–20s 展厅/实拍证据"),
        ("slot_4", "结尾获客收口"),
    ],
    "drama": [
        ("slot_1", "第一幕 · 人物关系与冲突起势"),
        ("slot_2", "第二幕 · 矛盾升级与剧情推进"),
        ("slot_3", "第三幕 · 核心反转或情感爆发"),
        ("slot_4", "第四幕 · 爽点余韵与软带品牌"),
    ],
    "tvc": [
        ("slot_1", "第一镜 · 开篇视觉意象与氛围定调"),
        ("slot_2", "第二镜 · 光影质感与情绪递进"),
        ("slot_3", "第三镜 · 单品/品牌高光主张"),
        ("slot_4", "第四镜 · 克制落版与品牌印记"),
    ],
}
_LEGACY_SLOT_KEYS: dict[str, str] = {
    "slot_1": "slot_hook",
    "slot_2": "slot_turn",
    "slot_3": "slot_proof",
    "slot_4": "slot_cta",
}


def _resolve_theme_slots(
    theme_id: str,
    library_meta: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    if isinstance(library_meta, dict):
        for t in library_meta.get("themes") or []:
            if isinstance(t, dict) and str(t.get("id") or "") == theme_id:
                raw_slots = t.get("blueprintSlots")
                if isinstance(raw_slots, list) and raw_slots:
                    parsed = [
                        (str(s.get("key") or f"slot_{idx + 1}"), str(s.get("label") or f"第{idx + 1}段"))
                        for idx, s in enumerate(raw_slots)
                        if isinstance(s, dict)
                    ]
                    if parsed:
                        return parsed
    return list(
        _DEFAULT_THEME_SLOTS.get(
            theme_id,
            [
                ("slot_1", "第一段 · 开场引入"),
                ("slot_2", "第二段 · 核心展开"),
                ("slot_3", "第三段 · 关键亮点"),
                ("slot_4", "第四段 · 自然收口"),
            ],
        )
    )


_TEMPLATE_TIME_RANGE = re.compile(r"\d+(?:\.\d+)?\s*(?:s|秒)?\s*[-–—~～至]\s*\d+(?:\.\d+)?\s*(?:s|秒)\s*[｜|]?")


def _retired_example(value: Any) -> bool:
    """Ignore retired lighting instructions in saved examples, never rewrite the user's spoken text."""
    text = str(value or "")
    return "窗" in text or bool(wording_issue(text))


def _template_guidance(text: str) -> str:
    """Keep catalog examples intact on disk, but don't send old timings or unverified sales figures."""
    text = _TEMPLATE_TIME_RANGE.sub("", str(text or "")).strip()
    if _retired_example(text):
        return "自然光下看底子和通透"
    return (
        text.replace("上万件手镯挂件", "手镯、挂件")
        .replace("工厂的价格、商场的品质，专柜买一件的预算在这儿能挑好几件", "同一预算看不同款式的厚薄和通透")
        .replace("几十只手镯/蛋面", "手镯或蛋面")
        .replace("十人九选现象揭秘", "选货偏好揭秘")
        .replace("身边十个懂翡翠的", "懂翡翠的")
        .replace("姐妹，九个最后都找到", "姐妹会想逛")
        .replace("最受欢迎的三份好彩头", "三种不同的好彩头")
        .replace("今天展厅刚到的", "今天展厅展示的")
        .replace("今天新到款式", "展示的款式")
    )


def _format_archetype_block(
    skeleton: dict[str, Any] | None,
    *,
    profile_id: str,
    opening_markers: str = "",
    library_meta: dict[str, Any] | None = None,
    corpus_count: int = 0,
    total_types: int = 20,
    target_seconds: int | None = None,
    speech_pace: str = "standard",
) -> str:
    cluster_id, cluster_spec = resolve_corpus_cluster(profile_id)
    source_label = (
        f"源自 {corpus_count} 条清洗后实测爆款浓缩的 {total_types} 套可批量内容模板"
        if corpus_count
        else f"源自实测爆款浓缩的 {total_types} 套可批量内容模板"
    )
    if not isinstance(skeleton, dict) or not (skeleton.get("mechanism") or skeleton.get("copyBlueprint") or skeleton.get("hook_guide")):
        return (
            f"【所属区域池：{cluster_spec['name']}】\n"
            f"- 区域节奏：{cluster_spec['tone_hint']}（{source_label}）"
        )
    sid = str(skeleton.get("id") or "").strip()
    name = _template_guidance(str(skeleton.get("name") or skeleton.get("shortTag") or ""))
    theme_id, theme_name, _sub_id, sub_name = _resolve_theme_labels(skeleton, library_meta)
    legacy_dual = skeleton.get("dialogueMode") == "dual_rich_lady"
    region_fill = (opening_markers or "本地").split("、", 1)[0]

    region_codenames: list[str] = []
    if skeleton.get("allowSuperCodename"):
        from workflows.shihuaji_assets import get_prioritized_region_codenames, get_region_profile
        region_codenames = get_prioritized_region_codenames(get_region_profile(profile_id), limit=4)

    primary_codename = region_codenames[0] if region_codenames else "翡翠界山姆"

    def _fill(text: str) -> str:
        return (
            _template_guidance(str(text or ""))
            .replace("{地区大名}", region_fill)
            .replace("{超级类比}", primary_codename)
            .strip()
        )

    bp = skeleton.get("copyBlueprint") if isinstance(skeleton.get("copyBlueprint"), dict) else {}
    market_fit = skeleton.get("marketFit") if isinstance(skeleton.get("marketFit"), dict) else {}
    pool_notes = market_fit.get("poolNotes") if isinstance(market_fit.get("poolNotes"), dict) else {}
    pool_note = str(pool_notes.get(cluster_id) or "").strip()

    lines = [
        f"【今日抽中批量内容模板：{sid} · {name}｜{theme_name} → {sub_name}】",
        f"- 所属区域池：{cluster_spec['name']}（{source_label}；{cluster_spec['tone_hint']}）",
    ]
    if region_codenames and (target_seconds is None or target_seconds > 8):
        _sample = " / ".join(f"「{c}」" for c in region_codenames)
        lines.append(
            f"- 超级类比爆款加分（强烈鼓励选 1 个，全篇最多 1 个）：如 {_sample}，用大众 0.5 秒秒懂的国民品牌类比直接打穿“好逛、海量、高性价比”心智。"
        )
    if target_seconds and target_seconds < 7:
        lines.append("- 只取模板主题中的一个选款细节，整句一次说清。")
    elif legacy_dual:
        lines.append("- 沿用模板名称对应的情境，由花花用自己的话讲，顾客以动作呈现反应。")
    elif bp:
        slot_defs = _resolve_theme_slots(theme_id, library_meta)
        brief = bool(target_seconds and target_seconds <= 16)
        for index, (key, label) in enumerate(slot_defs):
            legacy_key = _LEGACY_SLOT_KEYS.get(key, "")
            val = _fill(bp.get(key) or (bp.get(legacy_key) if legacy_key else "") or "")
            if val:
                label = _template_guidance(label)
                if brief and len(slot_defs) == 4 and index == 3:
                    continue  # Use only the short closing instruction below.
                if target_seconds and not brief and theme_id == "showroom" and len(slot_defs) == 4:
                    end = speech_seconds(target_seconds, speech_pace)
                    cuts = (0, 3, round(end * 0.4), round(end * 0.76), end)
                    label = f"{cuts[index]}–{cuts[index + 1]}s {label}"
                lines.append(f"- {label}：{val}")
    else:
        hook_guide = _fill(skeleton.get("mechanism") or skeleton.get("hook_guide") or "")
        guest_logic = skeleton.get("guestLogic") if isinstance(skeleton.get("guestLogic"), dict) else {}
        focus_parts = [
            _fill(skeleton.get("focus_guide") or ""),
            _fill(guest_logic.get("motive") or ""),
            _fill(guest_logic.get("evidence") or ""),
        ]
        focus_guide = "；".join(p for p in focus_parts if p)
        if hook_guide:
            lines.append(f"- 开头与心理抓手：{hook_guide}")
        if focus_guide:
            lines.append(f"- 中段展开与落点：{focus_guide}")
    full_length = target_seconds is None or target_seconds > 16
    if full_length and theme_id == "tvc":
        lines.append("- TVC 风格要求：电影级克制高级旁白，精炼留白给足画面呼吸感，严禁喊叫卖腔或促销口号。")
    elif full_length and theme_id == "drama":
        lines.append("- 短剧节奏要求：按四幕戏剧节拍自然推进，冲突→反转→落点清晰利落，花花用自然口语讲述故事。")
    if pool_note and not _retired_example(pool_note):
        lines.append(f"- 本地适配：{pool_note}")
    return "\n".join(lines)

OPENING_SHOT_SKELETONS: tuple[dict[str, str], ...] = (
    {
        "id": "street_landmark",
        "name": "当地街景地标",
        "guide": "前3–5秒拍当地人在地标附近的日常活动，花花用首句引出看货理由，再切展厅实物。",
    },
    {
        "id": "showroom_crowd",
        "name": "展厅热闹人气·花花在人群中",
        "guide": "开场 0–3 秒先带出展厅挑货人气，再切花花单人近景开口。华人顾客安静选货，华人销售递盘。",
    },
    {
        "id": "storefront_direct",
        "name": "花花直接迎镜开口·背后是门头",
        "guide": "镜头一在室外，花花在门头前空手迎镜说完首句，背景只见外立面和招牌。镜头二硬切到室内展厅拍选货。",
    },
)


def assign_opening_shots(
    total_count: int,
    *,
    rng: random.Random | None = None,
) -> list[dict[str, str]]:
    """Randomly mix the 3 opening shot skeletons across a batch without clumping."""
    n = max(1, int(total_count))
    gen = rng or random.Random()
    pool = [dict(item) for item in OPENING_SHOT_SKELETONS]
    result: list[dict[str, str]] = []
    while len(result) < n:
        chunk = [dict(item) for item in pool]
        gen.shuffle(chunk)
        if result and len(chunk) > 1 and chunk[0]["id"] == result[-1]["id"]:
            chunk[0], chunk[-1] = chunk[-1], chunk[0]
        result.extend(chunk)
    return result[:n]


def pick_opening_shot(seed: int | None = None) -> dict[str, str]:
    gen = random.Random(seed) if seed is not None else random.Random()
    return dict(gen.choice(OPENING_SHOT_SKELETONS))


def template_opening(skeleton: dict[str, Any], assigned: dict[str, str]) -> dict[str, str]:
    """Keep a place-led template's opening when Studio also draws a random shot."""
    if skeleton.get("jadeReference") or skeleton.get("themeId", "showroom") != "showroom":
        return assigned
    visual = skeleton.get("visualBlueprint") or {}
    title = f"{skeleton.get('name', '')} {skeleton.get('shortTag', '')}"
    if (isinstance(visual, dict) and visual.get("openingShot") == "street_landmark") or re.search(
        r"地[标標]|[带帶]路|猜猜哪|[专專]程|本地展[厅廳]", title
    ):
        return next(dict(o) for o in OPENING_SHOT_SKELETONS if o["id"] == "street_landmark")
    return assigned


_REFERENCE_OPENING = (
    "若所选开场或节奏的前三秒有街景、当地建筑、街上人流或寻店悬念，保留【当地街景地标】开场。"
    "若原片直接看货就保留实物开场，跳过下述地域开场要求。"
)
_LOCAL_SCENE = (
    "地域开场前3–5秒拍当地生活，像街头新闻的现场观察。选一处当地人熟悉的地标作背景，"
    "近处拍当地人通勤、逛市集或相约购物等一个具体动作。朋友带路、闺蜜相约的故事直接拍 @图片1 花花和闺蜜同行，花花含笑同步说首句。其他街景用花花画外音。首帧起声，连贯说完整句，"
    "用动作或物件匹配剪辑，硬切到展厅内看货。口播提到的商圈、街区或地标必须与实景一致，不擅自加地名。"
    "不要空拍风景拖满时长，不虚构新闻、客流或排队。"
)


SHOWROOM_SCENE_ELEMENTS: tuple[dict[str, str], ...] = (
    {
        "id": "grand_lobby",
        "name": "气派展厅大厅",
        "copy_hint": "带出开阔气派的专营翡翠展厅大厅实景，让人一眼感受到当地难得一见的专业翡翠大空间。",
        "visual_guide": "展厅开阔大厅实景：挑高大气、灯光通透、成排展柜纵深感强，体现专业旗舰翡翠展厅气场。",
    },
    {
        "id": "browsing_customers",
        "name": "挑货顾客群像",
        "copy_hint": "顺口带出展厅里不少本地爱翠顾客在展柜前挑货选款的热闹人气与口碑氛围。",
        "visual_guide": "大厅里多位体面优雅的华人顾客在展柜前认真挑翡翠（群像全程静音不出声），营造真实人气。",
    },
    {
        "id": "bulk_trays",
        "name": "批量现货横比",
        "copy_hint": "说清把同圈口手镯或同款挂件放在一起后，能看出哪些差别。",
        "visual_guide": f"近景拍整盘翡翠，按实物数量自然陈列。拍手镯时，{BANGLE_TRAY}",
    },
    {
        "id": "hero_piece_closeup",
        "name": "单独大货特写",
        "copy_hint": "重点夸一两件单拎出来细看的高冰、满绿或精品大货，呈现压得住场子的顶级成色。",
        "visual_guide": "单件近景慢移，展示定稿所说的同一件翡翠，拍清厚度与透光层次（静止摆放不自转不发光）。",
    },
    {
        "id": "sales_advisor",
        "name": "服务销售顾问",
        "copy_hint": "自然提到展厅销售顾问一对一耐心拿货盘、按手围和预算帮忙挑选的贴心服务。",
        "visual_guide": "华人顾问与花花同框，把黑绒托盘轻放在花花面前，微笑着指向其中一件。顾问不说话，由花花讲解。",
    },
    {
        "id": "tea_table",
        "name": "专门茶台品茶",
        "copy_hint": "顺口带出展厅专门设有茶台，可以坐下来喝杯茶、不慌不忙慢慢赏翠的松弛体验（轻带一句，重心仍在翡翠）。",
        "visual_guide": "展厅专属茶台轻松赏翠（整条最多轻带 1 个镜头，严禁连续反复写倒茶、端茶、喝茶动作，主体仍聚焦翡翠）。",
    },
    {
        "id": "tryon_wearing",
        "name": "柜前上手试戴",
        "copy_hint": "写出在展厅柜前直接上手试戴手镯、耳饰或吊坠，一眼看出贴肤显白与圈口舒适度的真实体验。",
        "visual_guide": "柜前近景上手试戴手镯/吊坠/耳饰，自然光下清晰呈现贴肤显白与合手质感（单手腕只戴一只手镯）。",
    },
    {
        "id": "window_natural_light",
        "name": "自然光下看底子和通透",
        "copy_hint": "自然光下看底子和通透，不靠强灯或滤镜。",
        "visual_guide": "展厅内手托翡翠，近景拍出自然光下的底子和通透度。",
    },
    {
        "id": "appraiser_eval",
        "name": "鉴定师鉴定评估",
        "copy_hint": "自然带出展厅有专业鉴定师现场看货鉴定评估，每件配权威鉴定证书，一物一证安心踏实。",
        "visual_guide": "工作台面只放检视垫和刚才试戴的同一件翡翠。鉴定师用放大镜观察，抬头点头示意，全程不说话。",
    },
    {
        "id": "inlay_master_custom",
        "name": "镶嵌师傅定制",
        "copy_hint": "带出展厅有专业镶嵌师傅驻场，可以根据手围、款式喜好现场定制或微调镶嵌。",
        "visual_guide": "展厅驻场镶嵌师傅安静专注地比对戒面/吊坠做高定镶嵌或微调细节（师傅全程闭嘴不出声）。",
    },
)


def assign_showroom_element_sets(
    total_count: int,
    *,
    pick_count: int = 3,
    rng: random.Random | None = None,
) -> list[list[dict[str, str]]]:
    """Randomly draw `pick_count` distinct showroom elements per video from the 10-element pool.

    Uses a shuffled bag across the batch so all 10 elements rotate evenly without clumping or repeating identical sets.
    """
    n = max(1, int(total_count))
    k = max(1, min(len(SHOWROOM_SCENE_ELEMENTS), int(pick_count or 3)))
    gen = rng or random.Random()
    bag: list[dict[str, str]] = []
    sets: list[list[dict[str, str]]] = []
    for _ in range(n):
        picked: list[dict[str, str]] = []
        picked_ids: set[str] = set()
        while len(picked) < k:
            if not bag:
                bag = [dict(el) for el in SHOWROOM_SCENE_ELEMENTS]
                gen.shuffle(bag)
            candidate = bag.pop()
            if candidate["id"] in picked_ids:
                # Re-insert at bottom and grab another distinct element
                bag.insert(0, candidate)
                continue
            picked.append(candidate)
            picked_ids.add(candidate["id"])
        sets.append(picked)
    return sets


def assign_fast_15s_flags(
    total_count: int,
    *,
    ratio: float = 0.22,
    eligible_mask: list[bool] | None = None,
    rng: random.Random | None = None,
) -> list[bool]:
    """Randomly tag ~20% of eligible single-speaker slots in batches (n >= 3) as 15s ultra-fast tries.

    - Small runs (`n < 3`) stay normal duration unless user manually sets `duration <= 16`.
    - When `eligible_mask` is provided, only eligible indices (e.g. single-speaker showroom templates) can be picked.
    """
    n = max(1, int(total_count))
    if n < 3:
        return [False] * n
    eligible_indices = (
        [i for i, ok in enumerate(eligible_mask[:n]) if ok]
        if eligible_mask is not None
        else list(range(n))
    )
    if not eligible_indices:
        return [False] * n
    gen = rng or random.Random()
    target = min(len(eligible_indices), max(1, round(n * ratio)))
    picked = set(gen.sample(eligible_indices, target))
    return [i in picked for i in range(n)]


def pick_showroom_elements(
    count: int = 3,
    *,
    seed: int | None = None,
) -> list[dict[str, str]]:
    k = max(1, min(len(SHOWROOM_SCENE_ELEMENTS), int(count or 3)))
    gen = random.Random(seed) if seed is not None else random.Random()
    pool = [dict(el) for el in SHOWROOM_SCENE_ELEMENTS]
    gen.shuffle(pool)
    return pool[:k]


SHOWROOM_INTERACTION_BEATS: tuple[dict[str, str], ...] = (
    {
        "id": "tray_and_window_light",
        "name": "展柜挑货，自然光下看底子和通透",
        "copy_hint": "画面重点围绕展柜满盘挑翡翠、自然光下看底子和通透、大厅选货氛围，无需提喝茶。",
        "guide": "重点穿插展柜满盘挑翡翠、自然光下看底子和通透、大厅华人顾客选货等活人画面；本条不要安排倒茶、端茶或喝茶动作。",
    },
    {
        "id": "tryon_and_cert",
        "name": "上手试戴与实物查验",
        "copy_hint": "画面重点围绕当面上手试戴手镯/吊坠、看显白效果与一物一证安心体验，无需提喝茶。",
        "guide": "先拍试戴效果，再轻转同一件翡翠看底色与飘花。特写保留完整轮廓，台面只见检视垫和实物。本条不安排茶席。",
    },
    {
        "id": "advisor_and_catalog",
        "name": "顾问递盘与图册跨页",
        "copy_hint": "画面重点围绕展厅顾问一对一耐心展示现货、对比水头与翻看高清翡翠图册，无需提喝茶。",
        "guide": f"华人销售顾问安静递盘，花花对比选款。{CATALOG_SPREAD}本条不安排茶席。",
    },
    {
        "id": "tea_lounge_brief",
        "name": "展厅轻松赏翠（轻带茶席）",
        "copy_hint": "可顺口带一句在展厅坐下喝茶慢慢挑货的松弛氛围（轻带一句即可，重心仍在翡翠货品）。",
        "guide": "可自然轻带最多 1 个展厅茶席落座赏翠的轻松镜头（整条视频最多 1 处轻带，严禁连续多个镜头反复写倒茶、端茶、喝茶动作），主体画面仍聚焦展柜挑翡翠、自然光看种水与上手试戴。",
    },
)


def assign_showroom_beats(
    total_count: int,
    *,
    rng: random.Random | None = None,
) -> list[dict[str, str]]:
    """Randomly rotate the 4 showroom interaction beats across a batch without clumping.

    Naturally surfaces the brief tea-lounge scene in ~25% of videos while keeping
    the other ~75% focused on tray browsing, window-light inspection, try-on, and catalog/advisor shots.
    """
    n = max(1, int(total_count))
    gen = rng or random.Random()
    pool = [dict(item) for item in SHOWROOM_INTERACTION_BEATS]
    result: list[dict[str, str]] = []
    while len(result) < n:
        chunk = [dict(item) for item in pool]
        gen.shuffle(chunk)
        if result and len(chunk) > 1 and chunk[0]["id"] == result[-1]["id"]:
            chunk[0], chunk[-1] = chunk[-1], chunk[0]
        result.extend(chunk)
    return result[:n]


def pick_showroom_beat(seed: int | None = None) -> dict[str, str]:
    gen = random.Random(seed) if seed is not None else random.Random()
    return dict(gen.choice(SHOWROOM_INTERACTION_BEATS))

_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("手镯", ("手镯", "手鐲", "镯", "鐲", "圈口")),
    ("平安扣", ("平安扣",)),
    ("吊坠", ("吊坠", "吊墜", "挂件", "掛件", "福豆", "四季豆", "叶子", "葉子", "如意", "葫芦", "葫蘆")),
    ("佛", ("佛", "笑佛", "佛公")),
    ("观音", ("观音", "觀音")),
    ("戒指", ("戒指", "蛋面", "戒面")),
    ("耳", ("耳饰", "耳飾", "耳坠", "耳墜", "耳钉", "耳釘")),
    ("珠", ("珠串", "手串", "项链", "項鍊", "珠链", "珠鏈")),
    ("牌", ("无事牌", "無事牌", "牌子", "玉牌")),
)


def clamp_host_share_tenths(raw: Any, default: int = DEFAULT_HOST_SHARE_TENTHS) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(9, val))


def assign_role_modes(
    total_count: int,
    host_share_tenths: int = DEFAULT_HOST_SHARE_TENTHS,
    *,
    rng: random.Random | None = None,
) -> list[str]:
    """Allocate exact `"host"` vs `"visitor"` roles honoring `1:9` .. `9:1`."""
    n = max(1, int(total_count))
    share = clamp_host_share_tenths(host_share_tenths)
    gen = rng or random.Random()
    if n == 1:
        return ["host" if gen.random() < (share / 10.0) else "visitor"]
    host_n = round(n * share / 10.0)
    if share >= 5 and host_n == 0:
        host_n = 1
    if share <= 5 and host_n == n:
        host_n = n - 1
    host_n = max(0, min(n, host_n))
    modes = ["host"] * host_n + ["visitor"] * (n - host_n)
    gen.shuffle(modes)
    return modes


def load_showcase_reference_200(ref_dir: Path | None = None) -> list[dict[str, str]]:
    """Load the 200 cleaned 4:3 product showcase reference PNGs."""
    global _REF200_CACHE
    base = ref_dir or _REF200_DIR
    index_path = base / "index.json"
    if not index_path.is_file():
        return []
    try:
        mtime = index_path.stat().st_mtime
    except OSError:
        return []
    if ref_dir is None and _REF200_CACHE is not None and _REF200_CACHE[0] == mtime:
        return _REF200_CACHE[1]
    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items: list[dict[str, str]] = []
    for entry in raw.get("images") or []:
        if not isinstance(entry, dict):
            continue
        fname = str(entry.get("file") or "").strip()
        if not fname:
            continue
        fpath = base / fname
        if not fpath.is_file():
            continue
        items.append(
            {
                "id": str(entry.get("id") or fpath.stem),
                "title": str(entry.get("title") or fpath.stem),
                "path": str(fpath),
                "sha256": str(entry.get("sha256") or ""),
            }
        )
    if ref_dir is None:
        _REF200_CACHE = (mtime, items)
    return items


def select_showcase_ref_images_200(
    count: int = 3,
    *,
    copywriting: str = "",
    title: str = "",
    focus_category: str = "",
    seed: int = 0,
    ref_dir: Path | None = None,
) -> list[dict[str, str]]:
    """Pick up to three compatible images. Do not pad a high-ice bangle request with arbitrary jade."""
    text = f"{title} {copywriting} {focus_category}"
    high_ice_bangle = needs_high_ice_bangle(text)
    hand = bangle_wrist(copywriting)
    # Titles alone miss e.g. a certificate on the table behind the bracelet.
    notes = load_showcase_prompt_library((ref_dir or _REF200_DIR) / "storyboard_prompts.json")
    by_id = {row["id"]: row for row in notes["prompts"] if isinstance(row, dict) and row.get("id")}
    items = []
    for row in load_showcase_reference_200(ref_dir):
        details = {**by_id.get(row["id"], {}), **row}
        if skip_automatic_reference(details, bangle_hand=hand):
            continue
        if high_ice_bangle and not matches_high_ice_bangle(details, text):
            continue
        items.append(row)
    if not items:
        return []
    target = max(1, min(3, int(count)))
    matched_tokens: list[str] = []
    for key, kws in _CATEGORY_KEYWORDS:
        if any(k in text for k in kws):
            matched_tokens.append(key)

    rng = random.Random(seed if seed else None)
    preferred = [it for it in items if matched_tokens and any(tok in it["title"] for tok in matched_tokens)]
    others = [it for it in items if it not in preferred]
    rng.shuffle(preferred)
    rng.shuffle(others)

    picked: list[dict[str, str]] = []
    for pool in (preferred, others):
        for it in pool:
            if len(picked) >= target:
                break
            if all(p["id"] != it["id"] for p in picked):
                picked.append(dict(it))
    return picked[:target]


def _language_instruction(profile_id: str, script_type: str) -> str:
    if profile_id == "hk":
        return f"地道香港粤语（对白和旁白用{script_type}），像香港本地人自然倾偈，保留粤语用词和语气"
    if profile_id == "tw":
        return f"华人听得懂的自然国语（中文普通话，对白和旁白用{script_type}），可适当带台湾日常习惯用语，亲切顺口不拗腔"
    if profile_id == "sg":
        return "新加坡华人日常说的中文普通话（自然华语，简体中文），亲切顺口"
    return f"{copy_language_rule(profile_id)}使用{script_type}。"


def build_clean_stage1_prompt(
    *,
    profile: Any,
    role_mode: str,
    hit_corpus_block: str = "",
    playbook_notes: str = "",
    opening_markers: str,
    duration_rule: str,
    suggested_cta: str,
    slogan: str,
    target_seconds: int | None = None,
    speech_pace: str = "standard",
    region_agent_rules: str = "",
    agent_title: str = "",
    recent_history: list[dict[str, Any]] | None = None,
    batch_used_briefs: list[dict[str, Any]] | None = None,
    brand_brief: str = "",
    revision_feedback: str = "",
    topic: dict[str, Any] | None = None,
    opening_shot: dict[str, str] | None = None,
    showroom_beat: dict[str, str] | None = None,
    showroom_elements: list[dict[str, str]] | None = None,
    skeleton: dict[str, Any] | None = None,
    copy_angle: dict[str, Any] | None = None,
    library_meta: dict[str, Any] | None = None,
    corpus_count: int = 0,
    total_types: int = 20,
) -> str:
    """Build a de-stiffened, 1-shot Stage-1 copywriter prompt driven by 1 batch-production content template.

    Raw competitor transcripts are NOT pasted into Stage-1; instead, the 69-script corpus is
    condensed into 3-level mass-production templates (`themes` -> `subThemes` -> `skeletons` with
    per-theme blueprintSlots + Stage-2 visualBlueprint) managed directly in the App UI.
    """
    active_archetype = (
        skeleton
        if (isinstance(skeleton, dict) and (skeleton.get("mechanism") or skeleton.get("copyBlueprint") or skeleton.get("hook_guide")))
        else copy_angle
    )
    is_host = role_mode == "host"
    compact = target_seconds is not None and target_seconds <= 16
    single_sentence = target_seconds is not None and target_seconds < 7
    if active_archetype and active_archetype.get("themeId", "showroom") == "showroom":
        if active_archetype.get("roleMode") not in (None, "any", role_mode):
            # A manually pinned or historical template may contain the opposite role's first-person lines.
            active_archetype = {
                "id": active_archetype.get("id"), "name": active_archetype.get("name"),
                "mechanism": "按模板主题从店方帮挑的角度展开。" if is_host else "按模板主题讲自己到店挑货的体验。",
            }
        active_archetype = {**active_archetype, "roleMode": role_mode, "subThemeId": f"showroom.{role_mode}"}
    theme_id, _, _, _ = _resolve_theme_labels(active_archetype, library_meta)
    private_show = bool(
        active_archetype and active_archetype.get("id") == "S10" and not active_archetype.get("jadeReference")
    )

    drawn_elements: list[dict[str, str]] = []
    if theme_id == "showroom" and not private_show:
        el_seed = sum(ord(c) for c in f"{profile.id}:{(active_archetype or {}).get('id', '')}:{suggested_cta}:{role_mode}")
        if isinstance(showroom_elements, list) and showroom_elements:
            drawn_elements = [dict(el) for el in showroom_elements if isinstance(el, dict) and el.get("name")]
        else:
            drawn_elements = pick_showroom_elements(count=3, seed=el_seed)
    if theme_id == "tvc":
        role_line = "视角：拾花集珠宝【高端 TVC 品牌叙事】，由花花以从容优雅、克制有留白的旁白与迎镜收口演绎。"
    elif is_host:
        role_line = "视角：花花作为【拾花集珠宝主理人】出镜，介绍货品、人气与专业服务。口播不必每条都写展厅。"
    else:
        role_line = "视角：花花作为来看货的访客，分享亲身挑货与看种水的体验。口播不必每条都写展厅，不要自称老板。"

    showroom_pool_block = ""
    if drawn_elements and not single_sentence:
        has_tea = any(el.get("id") == "tea_table" for el in drawn_elements)
        el_lines = "\n".join(
            f"- {idx}. {_template_guidance(el['name'])}：{_template_guidance(el.get('copy_hint', ''))}"
            for idx, el in enumerate(drawn_elements, start=1)
        )
        tea_note = (
            "（本条抽中了茶台品茶，可自然轻带一句坐茶台赏翠的松弛氛围）"
            if has_tea
            else "（本条未抽中茶台，无需提喝茶，聚焦上面抽中的展厅要素即可）"
        )
        showroom_pool_block = (
            f"\n\n【本条可选的 {len(drawn_elements)} 个展厅要素】\n"
            f"口播不必每条都写展厅。只有这条本来就要写到店逛展时，才把下面的要素揉进聊天。\n"
            f"{el_lines}\n"
            f"- 融入方式：需要写逛展时，自然带出上述要素{tea_note}。"
        )
    if private_show:
        role_line = "视角：花花以拾花集珠宝主理人的身份，帮顾客挑适合正式场合的翡翠。" if is_host else "视角：花花作为访客分享挑选宴会款翡翠的理由。"

    script_type = profile.script_type
    lang_line = _language_instruction(profile.id, script_type)
    region_rules = (region_agent_rules or load_region_agent_profile(profile.id, section="copy")).strip()
    currency = profile.currency.partition("（")[0] if profile.id != "vn" else "越南盾"
    # Preserve the unit and regional language, without passing sample starting prices as facts.
    region_rules = re.sub(r"(货币(?:与单位)?：[^（\n]+)（[几幾][^）\n]+）", r"\1", region_rules)
    prefix_parts = [p for p in (hit_corpus_block, region_rules, playbook_notes) if p]
    prefix = "\n\n".join(prefix_parts)

    extra_parts: list[str] = []
    if topic is not None:
        extra_parts.append(f"锁定选题：{json.dumps(topic, ensure_ascii=False)}")
    for label, history in (("近期避重", recent_history), ("同批避重", batch_used_briefs)):
        relevant = [row for row in history or [] if not _retired_example(row)]
        if relevant:
            extra_parts.append(f"{label}：{json.dumps(relevant[:4], ensure_ascii=False)}")
    if brand_brief.strip():
        extra_parts.append(f"本批重点：{brand_brief.strip()}")
    if revision_feedback.strip():
        extra_parts.append(f"修正意见：{revision_feedback.strip()}")
    extra_block = ("\n" + "\n".join(extra_parts)) if extra_parts else ""

    who = f"你是【{agent_title}】，" if agent_title else ""
    hdr = (
        f"第 1 步 选题与口播｜{who}好好说人话，像真人主播一样自然聊天，有情绪、有画面感，绝不写客服念稿腔。仅输出 JSON，不执行命令或读写文件。"
        if topic is None
        else f"第 2 步 口播文案｜{who}好好说人话，像真人主播一样自然聊天，有情绪、有画面感。仅输出 JSON，不执行命令或读写文件。"
    )
    angle_block = _format_archetype_block(
        active_archetype,
        profile_id=profile.id,
        opening_markers=opening_markers,
        library_meta=library_meta,
        corpus_count=corpus_count,
        total_types=total_types,
        target_seconds=target_seconds,
        speech_pace=speech_pace,
    )
    full_narration = target_seconds is not None and speech_seconds(target_seconds, speech_pace) == target_seconds
    ending = "全程口播" if full_narration else "含末尾 1 秒微笑定格"
    prefix_section = f"\n\n{prefix}" if prefix else ""
    opening_rule = f"{OPENING_LINE_RULE} 本条地区名用：{opening_markers}。"
    if target_seconds is not None and target_seconds <= 10:
        opening_rule = opening_rule.replace("建议 20 到 24 个发声字，", "建议 20 到 22 个发声字，")
    if single_sentence:
        rule1 = f"1. 首句即整篇，至少 20 个发声字，直接说出在{profile.name}挑翡翠的具体看点，不寒暄，不单喊地名。"
    elif private_show and (target_seconds is None or target_seconds > 8):
        rule1 = f"1. {opening_rule}{PRIVATE_SHOW_GUIDE}"
    elif compact:
        rule1 = f"1. 模板只取一个选款角度，按短版的总字数写。{opening_rule}"
    elif theme_id == "tvc":
        rule1 = f"1. 按 TVC 商业大片节奏原创：严格按【今日抽中批量内容模板】的四镜视听结构写精炼高级旁白，留足画面呼吸感，不喊促销口播腔。{opening_rule}"
    elif theme_id == "drama":
        rule1 = f"1. 按故事短剧四幕结构原创：跟随【今日抽中批量内容模板】的节拍，由花花讲清冲突与反转，软带品牌获客。{opening_rule}"
    else:
        rule1 = f"1. 按展厅模板写原创活人话：严格按【今日抽中批量内容模板】的 4 段结构原创，聚焦短视频获客留资。口播不必每条都写展厅。{opening_rule} 提不提「专柜」顺其自然。"

    split_at = "自然短语" if compact else "自然句界"
    if single_sentence:
        closing = "品牌自然提一次，不加品牌口号或留言引导。cta_keyword 字段填「无」。"
    elif target_seconds is not None and target_seconds <= 8:
        closing = f"只在结尾提一次品牌「{slogan}」，不另加留言引导。cta_keyword 字段填「无」。"
    elif private_show:
        closing = (
            "用本条的场合或款式做简短留言口令，写入 cta_keyword。"
            f"说清画册里能继续比较哪些款，结尾用「{slogan}」。"
        )
    elif compact:
        closing = f"结尾用「{slogan}」，收口留口令「{suggested_cta}」发画册。"
    else:
        brand = "拾花集珠寶" if script_type == "繁體中文" else "拾花集珠宝"
        closing = f"品牌「{brand}」提两处，结尾落「{slogan}」，收口留口令「{suggested_cta}」发最新翡翠图册/画册。"
    follow_reference = False
    if active_archetype and active_archetype.get("jadeReference"):
        from workflows import jade_remix
        ref = jade_remix.checked(active_archetype)
        follow_reference = bool({"hook", "pace"}.intersection(ref["axes"]))
        angle_block = jade_remix.instruction(ref)
        showroom_pool_block = ""
        if not single_sentence:
            rule1 = f"1. 参考上方指定的爆款结构，用花花自己的口气讲一件能拍出来的事。{opening_rule}"
        if target_seconds is None or target_seconds > 8:
            closing = jade_remix.closing(ref, slogan)
    if (theme_id == "showroom" and (target_seconds is None or target_seconds > 8)
            and (follow_reference or (opening_shot or {}).get("id") == "street_landmark")):
        rule1 += _REFERENCE_OPENING if follow_reference else f"本条从{profile.name}当地街景开场。"
        rule1 += (
            "街景由画面交代。口播直接讲当地顾客为什么挑这件翡翠，进展厅用实物回答。"
            "避免重复场景和比喻，不报行程、不写运镜，不编造新闻、排队、开店或地址。"
        )
    if theme_id == "showroom" and not single_sentence and not (active_archetype or {}).get("jadeReference"):
        rule1 += f"\n{SHOWROOM_VALUE_GUIDE}"
        if not private_show:
            rule1 += "当地的习惯、预算或场合要影响选择，不能只把地名换成目标市场。"
    region_scope = TAIWAN_VOICE_RULE if profile.id == "tw" else "不要用具体城市名、商圈名或地标名。"
    prompt = f"""{hdr}{prefix_section}

---
{angle_block}{showroom_pool_block}

【本次任务】
目标市场：{profile.name}（对白和旁白用{script_type}｜{currency}｜自然带出国家/地区名：{opening_markers}。{region_scope}）
语言口吻：{lang_line}
{role_line}
全部口播由花花一人完成。顾客、顾问等人物的需求由花花转述，配角只做动作和反应。文案直接写花花要说的话。产地、品名和证书分两句讲，切勿把几个名词连成一串。比较款式时用完整短句，例如「柜台只摆了几只，很难放在一起比较」。
时长节奏：{duration_rule}（{ending}）{extra_block}

【写作抓手与极简底线（仅此一次）】
{rule1}
2. {SHOWROOM_WORDING}
{BANGLE_COPY_GUIDE}
原料为缅甸天然翡翠。模板和地区示例只提供讲法。{closing}
除上述品牌事实外，具体售价、价差、库存、销量、客户证言、优惠和活动日期须有本批事实依据。缺少数字就用可比较的实物说明优势。
3. 输出 JSON。标题 title 和非台词说明用简体中文。对白和旁白（含口播、画外音）直接用{script_type}写作。先写整篇口播 copywriting，再按{split_at}原样拆为 guest_copy / pivot_line / spokesperson_copy。
三段各有发声字，直拼等于 copywriting。附 hook（第一句）、cta_keyword、duration（整数秒，{ending}）。
english_copywriting 为逐句对应的精简英文参考字幕，换行分隔，品牌译为 Shihuaji Jewelry。"""
    return prompt


def build_clean_stage2_prompt(
    *,
    profile: Any,
    item: dict[str, Any],
    role_mode: str,
    model_name: str,
    ratio: str,
    is_three_ref: bool,
    model_id: str,
    showcase_refs: list[dict[str, str]],
    timeline: dict[str, float],
    audio_tag: str,
    duration_header: str,
    opening_shot: dict[str, str] | None = None,
    showroom_beat: dict[str, str] | None = None,
    showroom_elements: list[dict[str, str]] | None = None,
    skeleton: dict[str, Any] | None = None,
    revision_feedback: str = "",
) -> str:
    """Build the template-linked video storyboard instructions for Huahua's solo narration."""
    duration = int(item["duration"])
    t1 = timeline["guest_end_sec"]
    t2 = timeline["pivot_end_sec"]
    speak_end = timeline["speak_end_sec"]
    if speak_end == duration:
        closing = "花花从首帧说到末帧，品牌尾句随画面自然结束。"
        last_cut = f"末镜在 {duration} 秒结束，每镜按发声字数除以 5 分配秒数。"
        voice_rule = "每镜均有台词，商品和环境镜头接花花画外音。"
        final_hold = ""
    else:
        closing = "末尾留 1 秒微笑定格（无台词）。"
        last_cut = f"倒数第二镜在 {speak_end:.1f} 秒结束，末镜在 {duration} 秒结束。"
        voice_rule = "无台词时 speech 填空字符串。末镜闭唇定格一秒，无台词。"
        final_hold = f"\n结尾定格（{speak_end:.1f}–{duration:.1f}秒）：无台词，花花闭唇微笑定格 1 秒。"

    copy_text = str(item.get("copywriting") or "".join(str(item.get(k) or "") for k in (
        "guest_copy", "pivot_line", "spokesperson_copy"
    )))
    subject = f"{item.get('title', '')} {item.get('focus_category', '')} {copy_text}"
    bangle = bool(re.search(r"[镯鐲]|圈口", subject))
    pendant = bool(
        re.search(r"吊[坠墜]|[项項][链鏈]|[挂掛]件|佛公|[观觀]音|平安扣|如意|福瓜|[叶葉]子|[无無]事牌|蛋面", subject)
    )
    ring = bool(re.search(r"戒指|指[环環]|戒面", subject))
    unlocked_parts: list[str] = []
    if bangle:
        unlocked_parts.append("腕部")
    if pendant:
        unlocked_parts.append("颈部/项链")
    if ring:
        unlocked_parts.append("指间")
    if unlocked_parts:
        parts_str = "与".join(unlocked_parts)
        pendant_override = (
            "；试戴或展示吊坠时颈间只戴本片正在试戴的那唯一一件主角吊坠，绝不保留、退回或叠加 @图片1 原有的绿蛋面项链"
            if pendant
            else ""
        )
        jewelry_rule = f"非{parts_str}饰品保持原样，{parts_str}按试戴镜头呈现{pendant_override}。"
    else:
        jewelry_rule = "未参与试戴的部位保持原样，试戴部位只展示本镜货品。"
    base_img_labels = ["花花", "展厅"] if is_three_ref else [
        "花花",
        "门头（仅用外立面，室内不使用）",
        "展厅（仅室内机位）",
    ]
    ref_parts = [f"@图片{i}={lbl}" for i, lbl in enumerate(base_img_labels, start=1)]
    lobby_tag = "@图片2" if is_three_ref else "@图片3"
    storefront_tag = None if is_three_ref else "@图片2"
    showcase_tags: list[str] = []
    start_idx = len(base_img_labels) + 1
    for offset, sref in enumerate(showcase_refs):
        tag = f"@图片{start_idx + offset}"
        label = sref.get("title") or sref.get("id") or "翡翠"
        if _retired_example(label) or CERTIFICATE_REF.search(label):
            label = "翡翠"
        ref_parts.append(f"{tag}=货品参考图「{label}」")
        showcase_tags.append(f"{tag}（{label}）")
    refs_line = "、".join(ref_parts) + f"、{audio_tag}=花花纯净干声"

    sk_meta = skeleton if isinstance(skeleton, dict) else (item.get("skeleton_snapshot") if isinstance(item.get("skeleton_snapshot"), dict) else {})
    visual_bp = sk_meta.get("visualBlueprint") if isinstance(sk_meta.get("visualBlueprint"), dict) else {}
    theme_id = str(sk_meta.get("themeId") or "showroom").strip()
    wrist_guide = (
        f"\n- 本条采用以下戴法。{bangle_demo_for(bangle_wrist(copy_text))}左右腕的佩戴分工只写进 setup。"
        "试戴镜头的 visual 只写戴镯一侧的动作，另一手留在画外。手腕远离脸颊，不托腮，不交叠双手。街景不安排举腕动作。"
        "花花本人讲上手效果的镜头用花花同步对白。掌心托镯只用于展示货品细节。换款用切镜，先后试戴。"
        if bangle else ""
    )
    pendant_guide = (
        "\n- 吊坠/挂件试戴防穿帮（极其重要）：@图片1 花花原有颈间绿蛋面项链严禁抢镜或替换本片主角货品！"
        "必须在 setup 明确写死本片唯一主角吊坠的【具体器型 + 具体底色/色带 + 扣头/镶嵌样式】"
        "（例如「白冰素扣笑佛吊坠」或「白底飘阳绿佛公吊坠」），从托盘拿起、贴肤/颈间试戴到自然光特写，"
        "保持同一件吊坠的器型与配色不变，严禁盘里拿白冰佛公、戴上脖子变回绿蛋面。"
        if pendant else ""
    )

    if opening_shot:
        chosen_opening = dict(opening_shot)
    elif visual_bp.get("openingShot"):
        pref_id = str(visual_bp["openingShot"])
        chosen_opening = next((dict(o) for o in OPENING_SHOT_SKELETONS if o["id"] == pref_id), pick_opening_shot())
    else:
        chosen_opening = pick_opening_shot(seed=sum(ord(c) for c in str(item.get("title") or "1")))
    opening_id = chosen_opening.get("id", "")
    opening_name = _template_guidance(chosen_opening.get("name", "当地街景地标"))
    if opening_id == "showroom_crowd":
        opening_line = (
            f"开场画面骨架【{opening_name}】：首帧机位已在{lobby_tag}展厅内部，背景只见室内。"
            "0–3 秒拍大厅华人买家在展柜前挑翡翠，华人销售安静递盘，切 @图片1 花花单人近景开口。"
        )
    elif opening_id == "storefront_direct":
        facade = (
            f"背景只取{storefront_tag}的门楣和招牌，门前通道留空。"
            if storefront_tag else "未绑定门头图，取花花近景，背景仅为虚化的建筑外墙，不虚构招牌。"
        )
        opening_line = (
            f"开场画面骨架【{opening_name}】：镜头一，@图片1 花花在门外空手迎镜开口，{facade}"
            "按自然语速把第一句完整说完，镜头一只有这一个门外机位。"
            f"下一镜从硬切后的{lobby_tag}展厅内部开始，再拍陈列、挑货和试戴。"
        )
    elif theme_id == "showroom" and duration > 8:
        opening_line = f"开场画面骨架【{opening_name}】：{_LOCAL_SCENE}"
    else:
        opening_line = (
            f"开场画面骨架【{opening_name}】：0–3 秒先拍{profile.name}当地真实街景与代表性地标实景，"
            f"随即硬切到{lobby_tag}展厅内与 @图片1 花花出镜。"
        )

    if profile.id == "hk":
        voice_line = f"@图片1 花花是全片唯一说话人，跨语种复刻 {audio_tag} 的花花本人音色，用地道香港粤语（广东话）自然演绎全部口播。"
    else:
        voice_line = f"@图片1 花花是全片唯一说话人，复刻 {audio_tag} 的花花本人音色。{MANDARIN_VOICE}"

        voice_line += (
            "在 setup 用一句话交代花花跟谁聊天。在两三个有转折的镜头，结合当句意思，"
            "把具体口气和对应的眼神或动作写进 visual，例如回忆尴尬时带点笑意，选定时语气笃定。"
            "语气指示只写在画面说明里，speech 只放原文。跨镜同一句要一口气接下去，"
            "短句轻松落下，下一句顺势接上。"
        )

    is_host = role_mode == "host"
    tea_beat = next(b for b in SHOWROOM_INTERACTION_BEATS if b["id"] == "tea_lounge_brief")
    if "茶" in copy_text:
        chosen_beat = dict(tea_beat)
    elif isinstance(showroom_beat, dict) and showroom_beat.get("id"):
        chosen_beat = dict(showroom_beat)
    else:
        chosen_beat = pick_showroom_beat(
            seed=sum(ord(c) for c in f"beat:{item.get('title') or '1'}")
        )
    beat_name = str(chosen_beat.get("name") or "展柜挑货，自然光下看底子和通透")
    beat_guide = str(chosen_beat.get("guide") or "")

    if theme_id == "tvc":
        scene_guide = (
            f"高端 TVC 电影级视觉：在{lobby_tag}静谧高级的展厅自然光影空间内，用舒缓慢推镜头、浅景深微距光晕与优雅留白构图展现翡翠与 @图片1 花花气质，全程克制高级不嘈杂。"
        )
    elif is_host:
        scene_guide = f"主理人花花视角：花花介绍拾花集珠宝及展厅（{lobby_tag}），穿插华人顾客静默挑货、华人服务员用托盘和手势展示翡翠、花花单人迎镜介绍。"
    else:
        scene_guide = f"访客花花视角：花花作为访客逛展厅（{lobby_tag}），也可介绍展厅；自然穿插花花亲自挑翡翠、花花欣赏翡翠、华人销售给花花展示翡翠、大厅华人顾客选货等活人画面。"

    if CERTIFICATE_REF.search(beat_name):
        beat_name = "试戴与实物查验"
    interaction_line = f"展厅互动重心【{_template_guidance(beat_name)}】：{visual_guidance(_template_guidance(beat_guide))}"
    active_elements = (
        [dict(el) for el in showroom_elements if isinstance(el, dict) and el.get("name")]
        if isinstance(showroom_elements, list) and showroom_elements
        else (
            [dict(el) for el in (item.get("showroom_elements") or []) if isinstance(el, dict) and el.get("name")]
            if isinstance(item.get("showroom_elements"), list)
            else []
        )
    )
    active_elements = [el for el in active_elements if not _retired_example(el)]
    for el in active_elements:
        if CERTIFICATE_REF.search(el["name"]):
            el["name"] = "实物查验"
    if active_elements:
        el_summary = "；".join(
            f"【{el['name']}】{visual_guidance(el.get('visual_guide') or el.get('copy_hint') or '')}"
            for el in active_elements
        )
        has_tea_el = any(el.get("id") == "tea_table" for el in active_elements) or ("茶" in copy_text)
        tea_guard = (
            "（已抽中茶台品茶：最多轻带 1 个展厅茶席落座赏翠的轻松镜头，严禁连续多个镜头反复写倒茶、端茶、喝茶动作）"
            if has_tea_el
            else "（本条未抽中茶台，不要安排倒茶、端茶或喝茶动作）"
        )
        interaction_line = f"展厅互动重心【{' + '.join(el['name'] for el in active_elements)}】：{el_summary}。{tea_guard}"
    template_visual_lines: list[str] = []
    if visual_bp.get("shotFormula") and sk_meta.get("dialogueMode") != "dual_rich_lady":
        shots = str(visual_bp["shotFormula"]).split("→")
        if (
            opening_id == "storefront_direct"
            or (opening_id == "showroom_crowd" and re.search(r"[门門]|街景", shots[0]))
            or (theme_id == "showroom" and duration > 8 and opening_id == "street_landmark" and len(shots) > 1)
        ):
            # Never ask for a second, incompatible scene at the same opening time.
            shots = shots[1:]
        if shots:
            formula = " → ".join(visual_guidance(_template_guidance(shot)) for shot in shots)
            name = _template_guidance(sk_meta.get("name") or "")
            scope = "切入室内后，" if opening_id == "storefront_direct" else ""
            template_visual_lines.append(f"- {scope}模板配套镜头公式（{sk_meta.get('id', '')}·{name}）：{formula}")
    if visual_bp.get("productFocus"):
        focus = visual_guidance(_template_guidance(visual_bp["productFocus"]))
        template_visual_lines.append(f"- 模板货品展示重点：{focus}")
    template_visual_block = ("\n" + "\n".join(template_visual_lines)) if template_visual_lines else ""
    if sk_meta.get("jadeReference"):
        from workflows import jade_remix
        ref = jade_remix.checked(sk_meta)
        if {"hook", "pace"}.intersection(ref["axes"]):
            guide = _REFERENCE_OPENING + _LOCAL_SCENE if duration > 8 else "前3秒用与首句相符的实物和动作引出问题。"
            opening_line = f"参考 {ref['id']} 的开场，@图片1 花花为唯一主讲。{guide}"
        interaction_line = "让华人顾客或花花用一次可拍的选货动作兑现开头的问题，保持物件、光线和手部连续。"
        template_visual_block = "\n" + jade_remix.instruction(ref, visual=True)
    if duration < 7:
        opening_line = f"前 {duration - 1} 秒只用一个清楚的选款动作承接整句口播，留最后一秒无台词定格。"
        if not sk_meta.get("jadeReference"):
            template_visual_block = ""
        interaction_line = "只安排与该句直接相关的动作，定格前不中断台词。"

    showcase_guide = (
        f"货品参考图同框：已抽选 {len(showcase_tags)} 张货品参考图（{'、'.join(showcase_tags)}），可直接与展厅（{lobby_tag}）同框展示；其余货品镜头用文生视频描写，全片保持统一的真实自然滤镜与纪实美术风格。"
        if showcase_tags
        else f"货品与展厅（{lobby_tag}）可以同时出现，全片保持统一的真实自然滤镜与纪实美术风格。"
    )
    if needs_high_ice_bangle(subject):
        showcase_guide += (
            "本条讲高冰手镯。货盘和其他款只作环境参考，讲到这只时近拍同一只镯子的完整镯圈和透光层次，"
            "不从满盘或多只手镯的画面推断种水。没有对应的实物素材时，不把其他款当作该件现货展示。"
        )

    region_rules = load_region_agent_profile(profile.id, section="visual").strip()
    region_rules = "\n".join(line for line in region_rules.splitlines() if "妆造穿搭**" not in line)
    # A market's styling guide is not evidence of a store address.
    region_rules = re.sub(r"(锁定场地氛围\*\*：)坐落于[^，。\n]*?的", r"\1", region_rules)
    region_rules = region_rules.replace("平滑切入", "硬切到")
    region_block = f"\n【{profile.name}万事通 · 当地画面与地标规则】\n{region_rules}\n" if region_rules else ""
    target_model = "".join(c for c in (model_id or model_name).lower() if c.isalnum())
    model_notes = "按拍摄顺序写清动作和切镜方式，每镜给出累计结束秒数。"
    if "happywan" in target_model:
        model_notes = (
            f"HappyWan 按「概要、参考素材绑定、整体设定、分镜」编排，用中文描述画面。{audio_tag}只参考花花本人音色，"
            "台词使用本次定稿。用镜头编号和连续时间区间交代动作、运镜、声音，保持人物站位、动作方向与光线连续。"
            "给台词、停顿和动作留足时间。引号内只放要念的话，标明说话人、语种或方言，必要时注明语气。"
        )
    elif "magi2" in target_model:
        model_notes = (
            "MAGI-2 每镜标起止秒数，写清开场画面、景别、机位与动作终点，动作或视线由下一镜接住。"
            "持续环境声只交代一次，局部音效与逐句台词写在触发它的镜头内。"
        )
    elif "wan30" in target_model:
        model_notes = "Wan 3.0 按统一时间格式逐镜写明起止秒数和切镜。先写动作，再写景别和一个主要运镜，局部声音随镜头。"
    elif "seedance25" in target_model:
        model_notes = "Seedance 2.5 系列用编号和起止秒数规划节奏，逐镜写画面、运镜、说话人和本镜原话，切到商品时原声接续。"
    elif "kling" in target_model:
        model_notes = "Kling 按镜头编号分块，每镜只写一个主动作，并写明切镜和说话人。平台支持自定义分镜时再按接口设置镜头时长。"
    fb = f"\n上轮反馈：{revision_feedback}" if revision_feedback.strip() else ""
    prompt = f"""第 3 步 视频提示词。你是【{profile.name}万事通 Agent】，为定稿口播写 {model_name} 的分镜提示词，画幅 {ratio}，目标市场 {profile.name}。仅输出 JSON video_prompt，不执行命令或读写文件。
标题、全片设定、画面描述、声音指示等非台词说明用简体中文。只有 speech 字段写对白和旁白（含口播、画外音），逐字引用下方定稿，保留原有字形、措辞和语气。
{region_block}
{SHOWROOM_WORDING}
【参考图与声音绑定】
参考绑定：{refs_line}。（只使用上述已绑定标签）
声音与对白规则：{voice_line}
- {SPEECH_SCRIPT}
- 可以有迎镜对白、画外音旁白，以及真实环境与拿放音效，全程不要 BGM（无背景音乐）。
- 在 setup 明确写出「只有 @图片1 花花说话，所有配角均无台词」。多人同框时按人物身份绑定声音，不按画面左右位置分配。

【画面与场景编排】
{STORYBOARD_GUIDELINES}
- {opening_line}
- 如果分镜涉及门头，{STOREFRONT_SPACE}不跟拍穿门，不在门口透拍展厅或把室内布景延伸到门外。
- 街景和门头镜头不用{lobby_tag}展厅图或货品图。商品陈列、顾问递盘和试戴只在室内拍。素材按需使用，室内开场不加门头。
- 花花和闺蜜同行时，斜前方双人中景跟拍，拍清双方的眼神。闺蜜先看花花，花花回望，两人对视一笑，脚步自然错开。闺蜜全程闭唇无声，不加笑声或台词。到柜前还是同一位闺蜜，两人顺着彼此的目光看向同一件翡翠。单人故事不加闺蜜。
- 全片概述和逐镜画面都要分清内外景，优先于模板和参考片的运镜安排。
- {scene_guide}
- {interaction_line}{template_visual_block}
- {showcase_guide}
- {jewelry_rule}
- 地标只交代受众熟悉的生活环境。展厅与门头按绑定素材呈现，保持开阔精致，未经确认不把地标当店址，不虚构从街景走进店门的路线。

【画面底线】
1. 满屏无黑边、无字幕、无水印；
2. 手镯镜头的腕部设定优先于人物参考图，腕部动作只服务于展示手镯。{wrist_guide}{pendant_guide}
3. 翡翠静止摆放，不自转、不发光；描写翡翠质感与飘花时严禁使用「纹理 / 纹路 / 内部纹理 / 丝状 / 丝络 / 脉络 / 纹裂 / 裂纹 / 石纹」等字眼（极易让视频模型生成满身纹裂），改用「水头清透、玉质纯净细腻、底子干净匀净、表面光洁如镜、色韵如云雾柔和晕开」；
4. 在 setup 锁定主角翡翠的器型、底色、飘花分布和镶嵌。拿起、试戴、鉴定和收尾都保持同一件。手镯保留原有圈口和条宽比例，白底局部飘绿不能变成通体满绿；
5. 模板或参考片中的证面特写改为同一件实物的检视镜头。整盘手镯近景写清每只手镯完整闭环、边界分明，实体画册镜头写清左右两页各一整张翡翠实物全貌照，画面铺满到页边。画面描述只写要拍的实物与动作，不把禁令或后期说明抄进分镜；
6. {closing}

{duration_header}
【逐镜写法】
- 第一句口播是一整句，保留在同一段台词里，按实际长度安排时间，不在逗号处截断，不要求三秒说完。
- video_prompt 请返回含 setup 和 shots 的 JSON 对象。setup 用自然语言概括内容、参考用途和全片画面与声音设定。shots 是按播放顺序排列的镜头数组。FVideo 会自动写入【逐镜分镜】、镜头编号、时间范围和台词标签，不要自己排版。
- 以下是最终成片的格式要求，编号、起止时间和引号由 FVideo 自动排版。{model_notes}
- 每镜只填 end_sec、visual、voice、speech。end_sec 是从视频开始算起的结束秒数，逐镜递增，起点由上一镜结束时间确定。{last_cut}
- 门头外景和展厅内景各用独立的 shots 元素。
- visual 只写本镜画面、动作、运镜、说话口气和现场声。voice 选「花花同步对白」「花花画外音」或「无台词」。同步对白拍花花的脸。
- 有配角的每个口播镜头都在 visual 写清谁开口。花花同步对白时写「花花开口讲解，配角只做无声反应」，花花画外音时写「花花画外音，画面中无人开口」。顾问的建议由花花转述。花花和顾问一起出镜递盘或选货时，花花面朝镜头同步说话，顾问在侧边闭唇递盘。只有商品或手部特写时用花花画外音。
- 只在各镜头写一遍台词，speech 填定稿原文，不加说话人或外层引号。{voice_rule}
- 首句之后按自然句或短意群依次分配定稿，一个镜头对应一条台词行。每句只说一次，不漏字、不换词、不换序，按每秒约 {speech_range_label(item.get("speech_pace", "standard"), duration)} 个发声字分配镜头，开场和品牌收尾也要留足换气时间。
- 每镜使用短而直接的画面、动作和声音描述。只有当前镜头会听到的局部环境声或音效才写在该镜。只使用上面确认的参考标签和本次总时长。

下方三段提供定稿与时长参考，可按自然语速重分镜，不必照搬三段切点。把台词拆进最终镜头，勿抄成独立声音时间轴：
第一段（0.0–{t1:.1f}秒）｜台词：{item['guest_copy']}
第二段（{t1:.1f}–{t2:.1f}秒）｜台词：{item['pivot_line']}
第三段（{t2:.1f}–{speak_end:.1f}秒）｜台词：{item['spokesperson_copy']}{final_hold}{fb}"""
    return prompt
