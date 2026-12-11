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
from pathlib import Path
from typing import Any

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
        "tone_hint": "香港说粤语单独一池，重点学地道香港粤语口语与气口，输出 100% 繁体香港粤语。",
    },
    "asia_mandarin": {
        "name": "台新马泰日韩亚洲池",
        "members": ("tw", "sg", "my", "th", "jp", "kr", "vn"),
        "tone_hint": "台湾、新加坡、马来西亚、泰国、日本、韩国共享亚洲华语爆款池（不含粤语），学开场钩子与真人聊天节奏，输出按目标地区文字与本地习惯表达。",
    },
    "anglo_diaspora": {
        "name": "澳新美加华人池",
        "members": ("au", "nz", "ca", "us"),
        "tone_hint": "澳大利亚、新西兰、加拿大、美国共享国语爆款节奏池（不含粤语），突出当地专营翡翠展厅稀缺、专柜缺乏可比性、重自然光实拍与权威证书。",
    },
    "europe_continental": {
        "name": "英德瑞欧洲华人池",
        "members": ("uk", "de", "ch", "fr", "it", "nl", "es", "at", "eu", "global"),
        "tone_hint": "英国、德国、瑞士等欧洲华人市场共享国语爆款节奏池（不含粤语），语气克制雅致，突出欧洲极少专营翡翠展厅、重天然种水与权威证书。",
    },
}


def resolve_corpus_cluster(profile_id: str) -> tuple[str, dict[str, Any]]:
    pid = str(profile_id or "").strip().lower()
    for cid, spec in REGIONAL_CORPUS_CLUSTERS.items():
        if pid in spec["members"]:
            return cid, spec
    return "europe_continental", REGIONAL_CORPUS_CLUSTERS["europe_continental"]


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


def _format_archetype_block(
    skeleton: dict[str, Any] | None,
    *,
    profile_id: str,
    opening_markers: str = "",
    library_meta: dict[str, Any] | None = None,
    corpus_count: int = 0,
    total_types: int = 20,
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
    name = str(skeleton.get("name") or skeleton.get("shortTag") or "").strip()
    theme_id, theme_name, _sub_id, sub_name = _resolve_theme_labels(skeleton, library_meta)
    dialogue_mode = str(skeleton.get("dialogueMode") or "single").strip()
    region_fill = opening_markers or "本地"

    region_codenames: list[str] = []
    if skeleton.get("allowSuperCodename"):
        from workflows.shihuaji_assets import get_prioritized_region_codenames, get_region_profile
        region_codenames = get_prioritized_region_codenames(get_region_profile(profile_id), limit=4)

    primary_codename = region_codenames[0] if region_codenames else "翡翠界山姆"

    def _fill(text: str) -> str:
        return (
            str(text or "")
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
    if dialogue_mode == "dual_rich_lady":
        lines.append(
            "- 对白模式：【主理人花花 × 富婆双人对戏（纯净双人场）】文案必须严格用「富婆：」「花花：」开头标清每一句说话人（富婆短句提问/惊叹，花花亲自接球端盘展示与迎镜收口），两人一问一答绝不混写；全片只允许出现花花与富婆 2 人，严禁写入销售、顾问、鉴定师、镶嵌师傅或第三人对话。"
        )
    if region_codenames:
        _sample = " / ".join(f"「{c}」" for c in region_codenames)
        lines.append(
            f"- 超级类比爆款加分（强烈鼓励选 1 个，全篇最多 1 个）：如 {_sample}，用大众 0.5 秒秒懂的国民品牌类比直接打穿“好逛、海量、高性价比”心智。"
        )
    if bp:
        slot_defs = _resolve_theme_slots(theme_id, library_meta)
        for key, label in slot_defs:
            legacy_key = _LEGACY_SLOT_KEYS.get(key, "")
            val = _fill(bp.get(key) or (bp.get(legacy_key) if legacy_key else "") or "")
            if val:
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
    if theme_id == "tvc":
        lines.append("- TVC 风格要求：电影级克制高级旁白，精炼留白给足画面呼吸感，严禁喊叫卖腔或促销口号。")
    elif theme_id == "drama":
        lines.append("- 短剧节奏要求：按四幕戏剧节拍自然推进，冲突→反转→落点清晰利落，生活化真实对白，不硬叫卖。")
    if pool_note:
        lines.append(f"- 本地适配：{pool_note}")
    return "\n".join(lines)

OPENING_SHOT_SKELETONS: tuple[dict[str, str], ...] = (
    {
        "id": "street_landmark",
        "name": "当地街景地标",
        "guide": "开场 0–3 秒先拍目标市场当地真实街景与代表性地标实景，紧接着自然切入展厅或花花出镜说话。",
    },
    {
        "id": "showroom_crowd",
        "name": "展厅热闹人气·花花在人群中",
        "guide": "开场 0–3 秒直接进展厅热闹人气实景，大厅里众多本地素人买家在展柜前挑翡翠，花花自然站在人群中开口。",
    },
    {
        "id": "storefront_direct",
        "name": "花花直接迎镜开口·背后是门头",
        "guide": "开场 0–3 秒花花直接迎镜开口说话，背后是拾花集珠宝门头实景。",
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
        "visual_guide": "大厅里多位体面优雅的本地素人顾客在展柜前认真挑翡翠（群像全程静音不出声），营造真实人气。",
    },
    {
        "id": "bulk_trays",
        "name": "批量现货横比",
        "copy_hint": "自然聊出几十只同圈口手镯、挂件一盘盘摆开随便对比的爽感。",
        "visual_guide": "满盘批量货盘实拍：成排黑绒托盘整齐码放几十只同品类手镯/挂件，方便一眼横向对比种水。",
    },
    {
        "id": "hero_piece_closeup",
        "name": "单独大货特写",
        "copy_hint": "重点夸一两件单拎出来细看的高冰、满绿或精品大货，呈现压得住场子的顶级成色。",
        "visual_guide": "单独大货精品特写：近景慢移展示单件高冰或满绿大货的通透起光与厚实工艺（静止摆放不自转不发光）。",
    },
    {
        "id": "sales_advisor",
        "name": "服务销售顾问",
        "copy_hint": "自然提到展厅销售顾问一对一耐心拿货盘、按手围和预算帮忙挑选的贴心服务。",
        "visual_guide": "展厅销售顾问着合身高端职业套装稳托黑绒托盘一对一耐心展示（顾问全程闭嘴不出声，只用手势与托盘）。",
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
        "name": "窗边自然光看货",
        "copy_hint": "强调把翡翠拿到展厅落地窗边自然光下细看真实水头、起胶与厚薄，不靠强灯滤镜。",
        "visual_guide": "展厅落地窗边自然日光看货特写，手托翡翠在自然光下清晰展现真实通透水头与底子细节。",
    },
    {
        "id": "appraiser_eval",
        "name": "鉴定师鉴定评估",
        "copy_hint": "自然带出展厅有专业鉴定师现场看货鉴定评估，每件配权威鉴定证书，一物一证安心踏实。",
        "visual_guide": "展厅专业鉴定师在工作台用放大镜安静看货评估、并呈现一物一证权威鉴定证书细节（鉴定师全程闭嘴不出声）。",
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


THIRD_PERSON_SHOWROOM_ELEMENT_IDS: frozenset[str] = frozenset({
    "sales_advisor",
    "browsing_customers",
    "appraiser_eval",
    "inlay_master_custom",
})


def filter_dual_safe_showroom_elements(
    elements: list[dict[str, str]] | None,
    *,
    count: int = 3,
    seed: int | None = None,
) -> list[dict[str, str]]:
    """Keep only pure 2-person-safe showroom elements (no sales/advisor/customers/appraiser/inlay master)."""
    safe_pool = [dict(el) for el in SHOWROOM_SCENE_ELEMENTS if el["id"] not in THIRD_PERSON_SHOWROOM_ELEMENT_IDS]
    kept: list[dict[str, str]] = []
    seen: set[str] = set()
    for el in (elements or []):
        if isinstance(el, dict) and el.get("id") not in THIRD_PERSON_SHOWROOM_ELEMENT_IDS and el.get("name"):
            eid = str(el.get("id") or el["name"])
            if eid not in seen:
                kept.append(dict(el))
                seen.add(eid)
    k = max(1, min(len(safe_pool), int(count or 3)))
    if len(kept) < k:
        gen = random.Random(seed) if seed is not None else random.Random()
        rem = [el for el in safe_pool if el["id"] not in seen]
        gen.shuffle(rem)
        kept.extend(rem[: k - len(kept)])
    return kept[:k]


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
        "name": "展柜挑货与窗边看种水",
        "copy_hint": "画面重点围绕展柜满盘挑翡翠、窗边自然光下细看种水与大厅选货氛围，无需提喝茶。",
        "guide": "重点穿插展柜满盘挑翡翠、窗边自然光下细看起光水头、大厅本地素人选货等活人画面；本条不要安排倒茶、端茶或喝茶动作。",
    },
    {
        "id": "tryon_and_cert",
        "name": "上手试戴与证书细节",
        "copy_hint": "画面重点围绕当面上手试戴手镯/吊坠、看显白效果与一物一证安心体验，无需提喝茶。",
        "guide": "重点穿插花花或当地素人近景上手试戴手镯/吊坠、自然光下看佩戴效果与核对鉴定证书细节；本条不要安排倒茶、端茶或喝茶动作。",
    },
    {
        "id": "advisor_and_catalog",
        "name": "顾问静音展托盘与翻图册",
        "copy_hint": "画面重点围绕展厅顾问一对一耐心展示现货、对比水头与翻看高清翡翠图册，无需提喝茶。",
        "guide": "重点穿插销售/顾问（全程闭嘴不出声）稳托黑绒托盘展示翡翠、花花自然对比选款及翻看实体翡翠图册；本条不要安排倒茶、端茶或喝茶动作。",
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
    seed: int = 0,
    ref_dir: Path | None = None,
) -> list[dict[str, str]]:
    """Pick 2–3 real PNG reference images from the 200-image library, preferring copy-matched jade types."""
    items = load_showcase_reference_200(ref_dir)
    if not items:
        return []
    target = max(1, min(3, int(count)))
    text = f"{title} {copywriting}"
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


def _language_instruction(profile_id: str, profile_name: str, script_type: str) -> str:
    if profile_id == "hk":
        return "地道香港粵語（繁體中文），像香港本地人自然傾偈，用詞自然順口"
    if profile_id == "tw":
        return "華人聽得懂的自然國語（繁體中文），可適當帶台灣日常習慣用語，親切順口不拗腔"
    if profile_id == "sg":
        return "华人听得懂的自然国语/华语（简体中文），可适当带新加坡日常习惯用语，亲切顺口"
    return f"华人听得懂的自然国语大白话（{script_type}），可适当带{profile_name}日常习惯用语"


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
    region_agent_rules: str = "",
    agent_title: str = "",
    recent_history: list[dict[str, Any]] | None = None,
    batch_used_briefs: list[dict[str, Any]] | None = None,
    brand_brief: str = "",
    revision_feedback: str = "",
    topic: dict[str, Any] | None = None,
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
    tpl_role = str((active_archetype or {}).get("roleMode") or "").strip().lower()
    effective_role = tpl_role if tpl_role in {"host", "visitor"} else role_mode
    is_host = effective_role == "host"
    dialogue_mode = str((active_archetype or {}).get("dialogueMode") or "single").strip()
    theme_id, _, _, _ = _resolve_theme_labels(active_archetype, library_meta)

    drawn_elements: list[dict[str, str]] = []
    if theme_id == "showroom":
        el_seed = sum(ord(c) for c in f"{profile.id}:{(active_archetype or {}).get('id', '')}:{suggested_cta}:{effective_role}")
        if isinstance(showroom_elements, list) and showroom_elements:
            drawn_elements = [dict(el) for el in showroom_elements if isinstance(el, dict) and el.get("name")]
        else:
            drawn_elements = pick_showroom_elements(count=3, seed=el_seed)
        if dialogue_mode == "dual_rich_lady":
            drawn_elements = filter_dual_safe_showroom_elements(drawn_elements, count=3, seed=el_seed)

    if dialogue_mode == "dual_rich_lady":
        role_line = (
            "视角：花花作为【拾花集珠宝主理人】与【当地贵气富婆顾客】在拾花集珠宝翡翠展厅纯净双人一问一答对戏；"
            "每句台词必须以「富婆：」或「花花：」开头清晰区分说话人，结尾由花花迎镜收口留口令；"
            "全片只写花花与富婆两人互动，绝不写入销售、顾问、鉴定师、镶嵌师傅或其他顾客/访客，由花花亲自端盘展示。"
        )
    elif theme_id == "tvc":
        role_line = "视角：拾花集珠宝【高端 TVC 品牌叙事】，由花花以从容优雅、克制有留白的旁白与迎镜收口演绎。"
    elif is_host:
        role_line = "视角：花花作为【拾花集珠宝主理人】在自家翡翠展厅出镜，大方介绍拾花集珠宝翡翠展厅的现货、人气与专业服务。"
    else:
        role_line = "视角：花花作为【爱翡翠的访客】亲自逛拾花集珠宝翡翠展厅，分享亲身挑货、对比与看种水体验（不要自称老板）。"

    showroom_pool_block = ""
    if theme_id == "showroom" and drawn_elements:
        has_tea = any(el.get("id") == "tea_table" for el in drawn_elements)
        el_lines = "\n".join(
            f"- {idx}. {el['name']}：{el.get('copy_hint', '')}"
            for idx, el in enumerate(drawn_elements, start=1)
        )
        tea_note = (
            "（本条抽中了茶台品茶，可自然轻带一句坐茶台赏翠的松弛氛围）"
            if has_tea
            else "（本条未抽中茶台，无需提喝茶，聚焦上面抽中的展厅要素即可）"
        )
        showroom_pool_block = (
            f"\n\n【本条展厅必写核心 + 随机抽中的 {len(drawn_elements)} 个展厅要素】\n"
            f"- 必写展厅：口播正文必须明确说出「翡翠展厅 / 专营翡翠展厅 / 拾花集珠宝展厅」（至少 1 处），"
            f"把当地专营翡翠展厅稀缺的诱惑力直接说出口，绝不能只含糊写成「进门 / 展柜 / 来拾花集」！\n"
            f"{el_lines}\n"
            f"- 融入方式：自然把上述 {len(drawn_elements)} 个要素揉进真人聊天里{tea_note}。"
        )

    lang_line = _language_instruction(profile.id, profile.name, profile.script_type)
    region_rules = (region_agent_rules or load_region_agent_profile(profile.id, section="copy")).strip()
    prefix_parts = [p for p in (hit_corpus_block, region_rules, playbook_notes) if p]
    prefix = "\n\n".join(prefix_parts)

    extra_parts: list[str] = []
    if topic is not None:
        extra_parts.append(f"锁定选题：{json.dumps(topic, ensure_ascii=False)}")
    if recent_history:
        extra_parts.append(f"近期避重：{json.dumps(recent_history[:4], ensure_ascii=False)}")
    if batch_used_briefs:
        extra_parts.append(f"同批避重：{json.dumps(batch_used_briefs[:4], ensure_ascii=False)}")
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
    )
    prefix_section = f"\n\n{prefix}" if prefix else ""
    if theme_id == "tvc":
        rule1 = f"1. 按 TVC 商业大片节奏原创：严格按【今日抽中批量内容模板】的四镜视听结构写精炼高级旁白，留足画面呼吸感，不喊促销口播腔；开头自然带出地区大名（{opening_markers}）。"
    elif theme_id == "drama":
        rule1 = f"1. 按故事短剧四幕结构原创：严格按【今日抽中批量内容模板】的戏剧节拍写生活化真实对白/叙事，冲突与反转利落自然，软带品牌获客；自然带出地区大名（{opening_markers}）。"
    else:
        rule1 = f"1. 按展厅模板写原创活人话：严格按【今日抽中批量内容模板】的 4 段结构原创，正文必须明确说出「翡翠展厅 / 拾花集珠宝展厅」并自然融入本条抽中的展厅要素，聚焦短视频获客留资；第一句自然带出地区大名（{opening_markers}）即可，不必每条套「XX姐姐你好」；提不提「专柜」顺其自然。"

    return f"""{hdr}{prefix_section}

---
{angle_block}{showroom_pool_block}

【本次任务】
目标市场：{profile.name}（{profile.script_type}｜{profile.currency}｜自然带出国家/地区名：{opening_markers}，不要用具体城市名）
语言口吻：{lang_line}
{role_line}
时长节奏：{duration_rule}（含末尾 1 秒微笑定格）{extra_block}

【写作抓手与极简底线（仅此一次）】
{rule1}
2. 唯一底线：品牌「拾花集珠宝」（提两处，结尾落「{slogan}」），原料缅甸天然翡翠，不承诺固定展会日期；收口留口令「{suggested_cta}」发最新翡翠图册/画册。
3. 输出 JSON：先写 title 和整篇 copywriting，再按自然句界原样拆为 guest_copy / pivot_line / spokesperson_copy（三段直拼等于 copywriting）；附 hook（第一句）、cta_keyword、duration（整数秒，含末尾 1 秒微笑定格）及 english_copywriting（按自然短句 1 对 1 对应的精简电影感英文参考字幕，换行分隔，品牌译为 Shihuaji Jewelry）。"""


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
    """Build the clean, template-linked Stage-2 video storyboard prompt (supporting single & dual rich-lady dialogue)."""
    duration = int(item["duration"])
    t1 = timeline["guest_end_sec"]
    t2 = timeline["pivot_end_sec"]
    speak_end = timeline["speak_end_sec"]

    base_img_labels = ["花花（严格锁定长相、发型、穿搭与饰品）", "展厅"] if is_three_ref else [
        "花花（严格锁定长相、发型、穿搭与饰品）",
        "门头",
        "展厅",
    ]
    ref_parts = [f"@图片{i}={lbl}" for i, lbl in enumerate(base_img_labels, start=1)]
    lobby_tag = "@图片2" if is_three_ref else "@图片3"
    storefront_tag = None if is_three_ref else "@图片2"
    showcase_tags: list[str] = []
    start_idx = len(base_img_labels) + 1
    for offset, sref in enumerate(showcase_refs):
        tag = f"@图片{start_idx + offset}"
        ref_parts.append(f"{tag}=货品参考图「{sref.get('title', sref.get('id', '翡翠'))}」")
        showcase_tags.append(f"{tag}（{sref.get('title', '翡翠')}）")
    refs_line = "、".join(ref_parts) + f"、{audio_tag}=花花纯净干声"

    sk_meta = skeleton if isinstance(skeleton, dict) else (item.get("skeleton_snapshot") if isinstance(item.get("skeleton_snapshot"), dict) else {})
    visual_bp = sk_meta.get("visualBlueprint") if isinstance(sk_meta.get("visualBlueprint"), dict) else {}
    theme_id = str(sk_meta.get("themeId") or "showroom").strip()
    copy_text = str(item.get("copywriting") or "")
    is_dual_rich_lady = (
        str(sk_meta.get("dialogueMode") or "").strip() == "dual_rich_lady"
        or ("富婆：" in copy_text and "花花：" in copy_text)
    )

    if opening_shot:
        chosen_opening = dict(opening_shot)
    elif visual_bp.get("openingShot"):
        pref_id = str(visual_bp["openingShot"])
        chosen_opening = next((dict(o) for o in OPENING_SHOT_SKELETONS if o["id"] == pref_id), pick_opening_shot())
    else:
        chosen_opening = pick_opening_shot(seed=sum(ord(c) for c in str(item.get("title") or "1")))
    opening_id = chosen_opening.get("id", "")
    opening_name = chosen_opening.get("name", "当地街景地标")
    if is_dual_rich_lady and opening_id == "showroom_crowd":
        opening_line = (
            f"开场画面骨架【纯净双人展厅实景】：0–3 秒直接进{lobby_tag}安静雅致的拾花集珠宝展厅柜前，"
            f"前景画面中只有 @图片1 花花与 1 位文生当地贵气富婆共 2 人，不安排第三人站到两人身边。"
        )
    elif opening_id == "showroom_crowd":
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒直接进{lobby_tag}展厅热闹人气实景，大厅众多本地素人买家在展柜前挑翡翠，@图片1 花花自然站在人群中开口。"
    elif opening_id == "storefront_direct":
        sf_ref = f"{storefront_tag}门头" if storefront_tag else f"{lobby_tag}展厅门头入口"
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒 @图片1 花花直接迎镜开口说话，背后是{sf_ref}实景。"
    else:
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒先拍{profile.name}当地真实街景与代表性地标实景，随即自然切入{lobby_tag}展厅与 @图片1 花花出镜。"

    is_cantonese = profile.id == "hk"
    lang_spoken = "地道香港粤语（廣東話）" if is_cantonese else f"华人听得懂的自然国语（可适当带{profile.name}习惯用语）"
    if is_dual_rich_lady:
        voice_line = (
            f"【双人对白严格分切与纯净双人场铁律】（严禁串音叠音、严禁第三人入戏）："
            f"① 标有「花花：」的全部台词由 @图片1 花花演绎，100% 锁定 {audio_tag}（复刻花花本人清亮音色，用{lang_spoken}自然表达）；"
            f"② 标有「富婆：」的台词由视频模型按{profile.name}当地贵气名媛气质直接文生 1 位女顾客出镜，由系统自然配温润沉稳的成熟女声（用{lang_spoken}）；"
            f"③ 前景与近景镜头严格只拍花花与这位富婆共 2 人，绝不混入第三人（绝不安排销售、顾问、服务员、鉴定师、镶嵌师傅站在两人身边或插话）；"
            f"④ 两人镜头严格按「富婆：」「花花：」一问一答分切，绝不同时开口。"
        )
        silence_rule = (
            "- 【严禁第三人入戏 + 全员绝对闭嘴铁律】前景只允许出现 @图片1 花花与对戏的文生富婆共 2 人，由花花亲自端黑绒托盘、迎光展示与讲解；"
            "画面中绝不混入销售、顾问、鉴定师、镶嵌师傅等第三人，若远景空间偶有虚化背景人员（任何销售、顾客、访客、鉴定师、镶嵌师傅），"
            "一律全程绝对闭嘴闭口不出声、严禁张嘴做说话状、严禁抢音！"
        )
    else:
        voice_line = (
            f"全片所有说话声音与口型 100% 只属于花花（锁定 {audio_tag}），跨语种复刻花花本人音色，用地道香港粤语（廣東話）自然演绎。"
            if is_cantonese
            else f"全片所有说话声音与口型 100% 只属于花花（锁定 {audio_tag}），复刻花花本人清亮音色，用华人听得懂的自然国语演绎（可适当带{profile.name}习惯用语）。"
        )
        silence_rule = "- 销售、顾客、访客、鉴定师、镶嵌师傅等所有其余人员全程绝对闭嘴不出声、绝不张嘴抢麦，全片所有说话声音和嘴形都只属于花花。"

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
    beat_name = str(chosen_beat.get("name") or "展柜挑货与窗边看种水")
    beat_guide = str(chosen_beat.get("guide") or "")

    if is_dual_rich_lady:
        scene_guide = (
            f"纯净双人主理人花花 × 富婆对戏视角：在{lobby_tag}安静高级的展厅柜前与窗边自然光区，"
            f"仅由 @图片1 花花与 1 位{profile.name}高端名媛气质文生富婆面对面一问一答对戏；"
            f"富婆从容端详托盘或上手试戴，@图片1 花花亲自微笑端托盘迎光展示与讲解，前景绝不混入销售、顾问、鉴定师、镶嵌师傅或其他路人。"
        )
    elif theme_id == "tvc":
        scene_guide = (
            f"高端 TVC 电影级视觉：在{lobby_tag}静谧高级的展厅自然光影空间内，用舒缓慢推镜头、浅景深微距光晕与优雅留白构图展现翡翠与 @图片1 花花气质，全程克制高级不嘈杂。"
        )
    elif is_host:
        scene_guide = f"主理人花花视角：花花介绍拾花集珠宝，也可大方介绍展厅（{lobby_tag}）；自然穿插大厅本地素人挑选翡翠、服务员给素人讲解翡翠（所有销售、顾客、访客、鉴定师、镶嵌师傅全程绝对闭嘴不出声，只用手势与托盘展示）、花花在展厅迎镜自然介绍等活人画面。"
    else:
        scene_guide = f"访客花花视角：花花作为访客逛展厅（{lobby_tag}），也可介绍展厅；自然穿插花花亲自挑翡翠、花花欣赏翡翠、销售给花花展示翡翠（所有销售、顾客、访客、鉴定师、镶嵌师傅全程绝对闭嘴不出声）、大厅素人选货等活人画面。"

    interaction_line = f"展厅互动重心【{beat_name}】：{beat_guide}"
    active_elements = (
        [dict(el) for el in showroom_elements if isinstance(el, dict) and el.get("name")]
        if isinstance(showroom_elements, list) and showroom_elements
        else (
            [dict(el) for el in (item.get("showroom_elements") or []) if isinstance(el, dict) and el.get("name")]
            if isinstance(item.get("showroom_elements"), list)
            else []
        )
    )
    if is_dual_rich_lady and active_elements:
        active_elements = filter_dual_safe_showroom_elements(
            active_elements,
            count=3,
            seed=sum(ord(c) for c in f"dual:{item.get('title') or '1'}"),
        )
    if active_elements:
        el_summary = "；".join(
            f"【{el['name']}】{el.get('visual_guide') or el.get('copy_hint') or ''}"
            for el in active_elements
        )
        has_tea_el = any(el.get("id") == "tea_table" for el in active_elements) or ("茶" in copy_text)
        tea_guard = (
            "（已抽中茶台品茶：最多轻带 1 个展厅茶席落座赏翠的轻松镜头，严禁连续多个镜头反复写倒茶、端茶、喝茶动作）"
            if has_tea_el
            else "（本条未抽中茶台，不要安排倒茶、端茶或喝茶动作）"
        )
        if is_dual_rich_lady:
            interaction_line = (
                f"展厅互动重心【{' + '.join(el['name'] for el in active_elements)}】：{el_summary}。{tea_guard}"
                "（全片前景仅花花与富婆 2 人互动，严禁混入销售、顾问、访客、鉴定师、镶嵌师傅等第三人；远景如偶有人影全程绝对闭嘴闭口不出声）"
            )
        else:
            interaction_line = (
                f"展厅互动重心【{' + '.join(el['name'] for el in active_elements)}】：{el_summary}。{tea_guard}"
                "（所有销售、顾客、访客、鉴定师、镶嵌师傅在画面中全程绝对闭嘴不出声，绝不张嘴抢声）"
            )
    template_visual_lines: list[str] = []
    if visual_bp.get("shotFormula"):
        template_visual_lines.append(f"- 模板配套镜头公式（{sk_meta.get('id', '')}·{sk_meta.get('name', '')}）：{visual_bp['shotFormula']}")
    if visual_bp.get("productFocus"):
        template_visual_lines.append(f"- 模板货品展示重点：{visual_bp['productFocus']}")
    template_visual_block = ("\n" + "\n".join(template_visual_lines)) if template_visual_lines else ""

    showcase_guide = (
        f"货品参考图同框：已抽选 {len(showcase_tags)} 张货品参考图（{'、'.join(showcase_tags)}），可直接与展厅（{lobby_tag}）同框展示；其余货品镜头用文生视频描写，全片保持统一的真实自然滤镜与纪实美术风格。"
        if showcase_tags
        else f"货品与展厅（{lobby_tag}）可以同时出现，全片保持统一的真实自然滤镜与纪实美术风格。"
    )

    region_rules = load_region_agent_profile(profile.id, section="visual").strip()
    region_block = f"\n【{profile.name}万事通 · 当地画面与地标规则】\n{region_rules}\n" if region_rules else ""
    target_model = "".join(c for c in (model_id or model_name).lower() if c.isalnum())
    timed_shots = any(model in target_model for model in ("seedance25", "magi2", "happywan", "wan30"))
    example_range = "（0.0–3.0 秒）" if timed_shots else ""
    model_notes = "按镜头编号写清先后与切镜方式。模型或平台支持分镜时长时可标注时间，时间须覆盖成片。"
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
    return f"""第 3 步 视频提示词。你是【{profile.name}万事通 Agent】，为定稿口播写 {model_name} 的分镜提示词，画幅 {ratio}，目标市场 {profile.name}。仅输出 JSON video_prompt，不执行命令或读写文件。
{region_block}
【参考图与声音绑定】
参考绑定：{refs_line}。（只使用上述已绑定标签）
声音与对白规则：{voice_line}
- 可以有迎镜对白、画外音旁白，以及真实环境与拿放音效，全程不要 BGM（无背景音乐）。
{silence_rule}

【画面与场景编排】
- {opening_line}
- {scene_guide}
- {interaction_line}{template_visual_block}
- {showcase_guide}
- 人物与环境贴合{profile.name}当地高端珠宝客群的讲究审美与自然光影：{profile.hairstyle_guide}；{profile.wardrobe_guide}。进店挑翡翠的客人群像须体面讲究、低调贵气、务实稳重（香港客群更偏富婆名媛贵气奢华感；轻薄高档挺括面料、有剪裁腰线、配精致耳饰/皮质手袋与低跟鞋或乐福鞋，严禁宽松皱感棉麻/亚麻套装、家居睡衣感或平底凉拖）；展厅珠宝顾问着挺括合身的高端珠宝职业套装（@图片1 花花本人严格保持参考图原貌穿搭不变）。
- 展厅/会所与门头选址定位：必须呈现坐落于{profile.name}核心豪华商业区、顶级奢侈品商圈或高端商业大厦内的开阔奢华旗舰展厅与私享会所，严禁呈现老旧居民小巷、狭窄街铺或破旧老街骑楼感。

【画面底线】
1. 满屏无黑边、无字幕、无水印；
2. 单手腕只戴唯一一只手镯，不和手表叠戴；
3. 翡翠静止摆放，不自转、不发光；
4. 末尾留 1 秒微笑定格（无台词）。

{duration_header}
【逐镜写法】
- 最终 video_prompt 用自然语言。开头一句概括内容，再简述参考用途和全片共用的画面与声音设定，随后单列「【逐镜分镜】」。每镜先写主要画面与运镜，再另起一行写本镜台词。只在各镜头写一遍台词，不另列口播总表，也不在画面描述中复述台词。
- {model_notes}
- 格式示例，正式输出使用本条实际画面、时长和定稿：
  镜头 1{example_range}：街景中景，跟拍走到门头。
  花花画外音：「本镜的原文」
- 出镜开口用「花花同步对白」或「富婆同步对白」，按台词对口型。切到街景、货品或证书时，用「花花画外音」或「富婆画外音」接续原话，保持同一声线。无口播单写「无台词」，末镜闭唇定格一秒。
- 按自然句或短意群依次分配定稿，一个镜头对应一条台词行。每句只说一次，不漏字、不换词、不换序。给每句留足自然说完的时间，长句可拆到相邻镜头。两人轮流说时按说话人切镜。
- 每镜使用短而直接的画面、动作和声音描述。只有当前镜头会听到的局部环境声或音效才写在该镜。只使用上面确认的参考标签和本次总时长。

下方三段提供定稿与时长参考，可按自然语速重分镜，不必照搬三段切点。把台词拆进最终镜头，勿抄成独立声音时间轴：
第一段（0.0–{t1:.1f}秒）｜台词：{item['guest_copy']}
第二段（{t1:.1f}–{t2:.1f}秒）｜台词：{item['pivot_line']}
第三段（{t2:.1f}–{speak_end:.1f}秒）｜台词：{item['spokesperson_copy']}
结尾定格（{speak_end:.1f}–{duration:.1f}秒）：无台词，花花闭唇微笑定格 1 秒。{fb}"""
