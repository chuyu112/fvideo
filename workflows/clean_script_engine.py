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


def format_region_hit_corpus(
    profile_id: str,
    entries: list[dict[str, Any]],
) -> str:
    """Build a region-isolated hit-copy corpus block so TW/HK/SG never cross-contaminate dialects."""
    if not entries:
        return ""
    target_region = _REGION_CORPUS_NAMES.get(str(profile_id or "").lower(), "")
    local_entries = [e for e in entries if target_region and e.get("region") == target_region]
    mandarin_pool = [e for e in entries if e.get("region") in {"台湾", "新加坡"}]

    # TW (28) & SG (25): pure 100% regional hit originals, zero cross-dialect contamination
    if len(local_entries) >= 15:
        lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in local_entries]
        return (
            f"【101条实测跑量真爆款口播全集 · {target_region}专属池（{len(local_entries)} 条本地区成品翡翠原话，"
            "学这种真人说话节奏与自然口语，自由原创绝不照抄）】\n"
            + "\n".join(lines)
        )

    # HK (7 Cantonese originals): prioritize all HK Cantonese hits + concise rhythm refs
    if local_entries:
        local_lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in local_entries]
        rhythm_refs = mandarin_pool[:12]
        rhythm_lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in rhythm_refs]
        parts = [
            f"【101条实测跑量真爆款口播全集 · {target_region}专属池（{len(local_entries)} 条本地区原话，重点学本地区口语与语感）】",
            "\n".join(local_lines),
        ]
        if rhythm_lines:
            parts.append(
                f"\n【节奏结构补充参考（{len(rhythm_lines)} 条，仅学开场与转折节奏，输出必须 100% 用{target_region}本地区语言）】"
            )
            parts.append("\n".join(rhythm_lines))
        return "\n".join(parts)

    # Other overseas markets (MY/TH/US/CA/AU/UK/etc.): clean Mandarin finished-jade pool (no HK Cantonese mix)
    pool = mandarin_pool or entries
    lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in pool]
    return (
        f"【101条实测跑量真爆款口播全集（{len(pool)} 条成品翡翠真爆款原话，学真人说话节奏，自由原创绝不照抄）】\n"
        + "\n".join(lines)
    )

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
    hit_corpus_block: str,
    playbook_notes: str,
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
) -> str:
    """Build the clean, plain-Chinese Stage-1 copywriter prompt (zero skeleton/proof templates)."""
    is_host = role_mode == "host"
    chosen_beat = dict(showroom_beat) if isinstance(showroom_beat, dict) and showroom_beat.get("id") else pick_showroom_beat()
    beat_copy_hint = str(chosen_beat.get("copy_hint") or "").strip()
    role_line = (
        f"视角：花花作为【拾花集珠宝主理人】出镜，介绍拾花集珠宝，也可以大方介绍展厅、展厅人气与挑货服务。{beat_copy_hint}"
        if is_host
        else f"视角：花花作为【爱翡翠的访客】逛拾花集珠宝展厅，分享亲自挑翡翠、欣赏翡翠、上手试戴与听讲解等体验（也可以介绍展厅，不要中途突然自称老板）。{beat_copy_hint}"
    )
    lang_line = _language_instruction(profile.id, profile.name, profile.script_type)
    region_rules = (region_agent_rules or load_region_agent_profile(profile.id, section="copy")).strip()
    prefix_parts = [p for p in (hit_corpus_block, region_rules, playbook_notes) if p]
    prefix = "\n\n".join(prefix_parts)

    extra_parts: list[str] = []
    if topic is not None:
        extra_parts.append(f"锁定选题：{json.dumps(topic, ensure_ascii=False)}")
    if recent_history:
        extra_parts.append(f"近期避重：{json.dumps(recent_history[:3], ensure_ascii=False)}")
    if batch_used_briefs:
        extra_parts.append(f"同批避重：{json.dumps(batch_used_briefs[:4], ensure_ascii=False)}")
    if brand_brief.strip():
        extra_parts.append(f"本批重点：{brand_brief.strip()}")
    if revision_feedback.strip():
        extra_parts.append(f"修正意见：{revision_feedback.strip()}")
    extra_block = ("\n" + "\n".join(extra_parts)) if extra_parts else ""

    who = f"你是【{agent_title}】，" if agent_title else ""
    hdr = (
        f"第 1 步 选题与口播｜{who}像真人主播一样自然说人话。仅输出 JSON，不执行命令或读写文件。"
        if topic is None
        else f"第 2 步 口播文案｜{who}像真人主播一样自然说人话。仅输出 JSON，不执行命令或读写文件。"
    )
    return f"""{hdr}

{prefix}

---
【本次任务】
目标市场：{profile.name}（{profile.script_type}｜{profile.currency}｜开口喊国家/地区大名：{opening_markers}，不要用具体城市名）
语言口吻：{lang_line}
{role_line}
时长要求：{duration_rule}（含末尾 1 秒微笑定格）{extra_block}

【极简要求】
1. 好好说人话：像面对面聊天一样句子完整连贯，每条只聊透 1–2 个真看点，不要把卖点切成四字/六字广告标语硬拼。
2. 开头自然圈人：第一句话自然带出国家/地区大名（{opening_markers}，不用具体城市名）+ 姐姐/姐妹 + 翡翠（至少两样）；提不提「专柜」顺其自然，可以用但不要硬来用。
3. 品牌与底线：品牌叫「拾花集珠宝」（全片自然提两处，结尾落「{slogan}」）；原料说缅甸翡翠（不说广东源头/四会源头）；不说「同款」、不复读「省快一半/省一半」、不写「免费」、不写阿拉伯数字、不写网购/线上下单。
4. 收口发图册：自然请姐姐在底下留言口令「{suggested_cta}」，发你最新翡翠图册/画册。
5. 输出 JSON：先写 title 和一口气说完的整篇 copywriting，再按自然句界原样切分为 guest_copy（开头）/ pivot_line（中段）/ spokesperson_copy（收口），三段直接拼起来等于 copywriting；附 hook（第一句）、cta_keyword（留言词）、duration（整数秒，含末尾 1 秒微笑定格）；并同步输出 english_copywriting（与中文 copywriting 按自然短句 1 对 1 对应的精简电影感英文参考字幕，用换行分隔每句，品牌统一译为 Shihuaji Jewelry，意译自然简练以便 9:16 竖屏显示）。"""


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
    revision_feedback: str = "",
) -> str:
    """Build the clean, transparent Stage-2 video storyboard prompt honoring ONLY user-approved rules."""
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

    chosen_opening = dict(opening_shot) if opening_shot else pick_opening_shot(
        seed=sum(ord(c) for c in str(item.get("title") or "1"))
    )
    opening_id = chosen_opening.get("id", "")
    opening_name = chosen_opening.get("name", "当地街景地标")
    if opening_id == "showroom_crowd":
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒直接进{lobby_tag}展厅热闹人气实景，大厅众多本地素人买家在展柜前挑翡翠，@图片1 花花自然站在人群中开口。"
    elif opening_id == "storefront_direct":
        sf_ref = f"{storefront_tag}门头" if storefront_tag else f"{lobby_tag}展厅门头入口"
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒 @图片1 花花直接迎镜开口说话，背后是{sf_ref}实景。"
    else:
        opening_line = f"开场画面骨架【{opening_name}】：0–3 秒先拍{profile.name}当地真实街景与代表性地标实景，随即自然切入{lobby_tag}展厅与 @图片1 花花出镜。"

    is_cantonese = profile.id == "hk"
    voice_line = (
        f"全片所有说话声音与口型 100% 只属于花花（锁定 {audio_tag}），跨语种复刻花花本人音色，用地道香港粤语（廣東話）自然演绎。"
        if is_cantonese
        else f"全片所有说话声音与口型 100% 只属于花花（锁定 {audio_tag}），复刻花花本人清亮音色，用华人听得懂的自然国语演绎（可适当带{profile.name}习惯用语）。"
    )

    is_host = role_mode == "host"
    copy_text = str(item.get("copywriting") or "")
    tea_beat = next(b for b in SHOWROOM_INTERACTION_BEATS if b["id"] == "tea_lounge_brief")
    if "茶" in copy_text:
        # Keep visuals consistent if copy explicitly mentions tea, while capping to at most 1 brief shot
        chosen_beat = dict(tea_beat)
    elif isinstance(showroom_beat, dict) and showroom_beat.get("id"):
        chosen_beat = dict(showroom_beat)
    else:
        chosen_beat = pick_showroom_beat(
            seed=sum(ord(c) for c in f"beat:{item.get('title') or '1'}")
        )
    beat_name = str(chosen_beat.get("name") or "展柜挑货与窗边看种水")
    beat_guide = str(chosen_beat.get("guide") or "")

    scene_guide = (
        f"主理人花花视角：花花介绍拾花集珠宝，也可大方介绍展厅（{lobby_tag}）；自然穿插大厅本地素人挑选翡翠、服务员给素人讲解翡翠（服务员闭嘴/不出声，只用手势与托盘展示）、花花在展厅迎镜自然介绍等活人画面。"
        if is_host
        else f"访客花花视角：花花作为访客逛展厅（{lobby_tag}），也可介绍展厅；自然穿插花花亲自挑翡翠、花花欣赏翡翠、销售给花花讲解翡翠（销售闭嘴或不出镜，绝不让销售出声）、大厅素人选货等活人画面。"
    )
    interaction_line = f"展厅互动重心【{beat_name}】：{beat_guide}"
    showcase_guide = (
        f"货品参考图同框：已抽选 {len(showcase_tags)} 张货品参考图（{'、'.join(showcase_tags)}），可直接与展厅（{lobby_tag}）同框展示；其余货品镜头用文生视频描写，全片保持统一的真实自然滤镜与纪实美术风格。"
        if showcase_tags
        else f"货品与展厅（{lobby_tag}）可以同时出现，全片保持统一的真实自然滤镜与纪实美术风格。"
    )

    region_rules = load_region_agent_profile(profile.id, section="visual").strip()
    region_block = f"\n【{profile.name}万事通 · 当地画面与地标规则】\n{region_rules}\n" if region_rules else ""
    fb = f"\n上轮反馈：{revision_feedback}" if revision_feedback.strip() else ""
    return f"""第 3 步 视频提示词。你是【{profile.name}万事通 Agent】，为定稿口播写 {model_name} 的分镜提示词，画幅 {ratio}，目标市场 {profile.name}。仅输出 JSON video_prompt，不执行命令或读写文件。
{region_block}
【参考图与声音绑定】
参考绑定：{refs_line}。（只使用上述已绑定标签）
声音与对白规则：{voice_line}
- 可以有花花的迎镜对白、画外音旁白，以及真实环境与拿放音效，全程不要 BGM（无背景音乐）。
- 销售和服务员全程闭嘴或不出镜（绝不让销售说话），所有说话声音和嘴形都只属于花花。

【画面与场景编排】
- {opening_line}
- {scene_guide}
- {interaction_line}
- {showcase_guide}
- 人物与环境贴合{profile.name}当地高端珠宝客群的讲究审美与自然光影：{profile.hairstyle_guide}；{profile.wardrobe_guide}。进店挑翡翠的客人群像须体面讲究、低调贵气、务实稳重（香港客群更偏富婆名媛贵气奢华感；轻薄高档挺括面料、有剪裁腰线、配精致耳饰/皮质手袋与低跟鞋或乐福鞋，严禁宽松皱感棉麻/亚麻套装、家居睡衣感或平底凉拖）；展厅珠宝顾问着挺括合身的高端珠宝职业套装（@图片1 花花本人严格保持参考图原貌穿搭不变）。
- 展厅/会所与门头选址定位：必须呈现坐落于{profile.name}核心豪华商业区、顶级奢侈品商圈或高端商业大厦内的开阔奢华旗舰展厅与私享会所，严禁呈现老旧居民小巷、狭窄街铺或破旧老街骑楼感。

【画面底线】
1. 满屏无黑边、无字幕、无水印；
2. 单手腕只戴唯一一只手镯，不和手表叠戴；
3. 翡翠静止摆放，不自转、不发光；
4. 末尾留 1 秒微笑定格（无台词）。

{duration_header}
按以下时间轴编排镜头（每段内自由切镜），每个发声段的台词完整逐字保留一次，不得改写或删节：
第一段（0.0–{t1:.1f}秒）｜台词：{item['guest_copy']}
第二段（{t1:.1f}–{t2:.1f}秒）｜台词：{item['pivot_line']}
第三段（{t2:.1f}–{speak_end:.1f}秒）｜台词：{item['spokesperson_copy']}
结尾定格（{speak_end:.1f}–{duration:.1f}秒）：无台词，花花闭唇微笑定格 1 秒。{fb}"""
