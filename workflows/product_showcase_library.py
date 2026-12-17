from __future__ import annotations

import fcntl
import json
import os
import random
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from showroom_copy.wording import CERTIFICATE_REF, bangle_wrist

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SHOWCASE_PROMPTS_PATH = _REPO_ROOT / "assets_library" / "product_showcase_prompts.json"
CURATED_SHOWCASE_PROMPTS_PATH = (
    DEFAULT_SHOWCASE_PROMPTS_PATH.parent / "product_showcase_reference_200" / "storyboard_prompts.json"
)
DEFAULT_RECENT_HISTORY_PATH = _REPO_ROOT / "workspace" / "fvideo_app" / "showcase_recent_usage.json"
DEFAULT_RECENT_WINDOW = 60  # ~10 recent videos cooldown at 5-7 shots/video before a shot can repeat

# Default 4-beat middle-section showcase cadence learned from 101 multimodal references:
# 1) Full tray volume -> 2) High-grade macro -> 3) Hand/body wearing -> 4) Unboxing/verify/crowd trust
DEFAULT_CADENCE_CATEGORIES: tuple[str, ...] = (
    "full_tray_array",
    "macro_single",
    "hand_body_wearing",
    "unboxing_verify_crowd",
)

# Canonical jadeite category taxonomy with Simplified + Traditional Chinese aliases.
# Ordered from most specific carved/motif forms to broader jewelry types so e.g. "观音吊坠" matches "观音" first.
JADEITE_CATEGORY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("观音", ("观音", "觀音")),
    ("笑佛", ("笑佛", "佛公", "弥勒", "彌勒")),
    ("平安扣", ("平安扣",)),
    ("无事牌", ("无事牌", "無事牌", "山水牌", "方牌")),
    ("叶子", ("叶子", "葉子", "金枝叶", "金枝葉")),
    ("福豆", ("四季豆", "福豆", "豆子")),
    ("福瓜", ("福瓜", "葫芦", "葫蘆", "如意")),
    ("手镯", (
        "手镯", "手鐲", "飘花镯", "飄花鐲", "贵妃镯", "貴妃鐲",
        "正圈镯", "正圈鐲", "白月光镯", "白月光鐲", "圆镯", "圓鐲", "镯子", "鐲子",
    )),
    ("蛋面戒指", ("蛋面", "戒指", "戒面", "钻戒", "鑽戒", "指环", "指環")),
    ("耳饰", ("耳钉", "耳釘", "耳坠", "耳墜", "耳环", "耳環", "耳饰", "耳飾")),
    ("珠串", ("珠串", "手串", "珠链", "珠鏈", "圆珠", "圓珠")),
    ("项链", ("项链", "項鍊", "套链", "套鏈", "锁骨链", "鎖骨鏈", "颈链", "頸鍊")),
    ("吊坠", ("吊坠", "吊墜", "挂件", "掛件")),
)

# Broad fallback group if a niche motif (e.g. 观音) has fewer shots in one visual slot
_BROAD_COMPATIBLE_FALLBACK: dict[str, tuple[str, ...]] = {
    "观音": ("吊坠", "笑佛", "无事牌"),
    "笑佛": ("吊坠", "观音"),
    "平安扣": ("吊坠",),
    "无事牌": ("吊坠", "观音"),
    "叶子": ("吊坠", "项链"),
    "福豆": ("吊坠", "福瓜"),
    "福瓜": ("吊坠", "福豆"),
}


# Act-2 proof family -> high-density 5-7 shot showcase cadence (links P01-P50 proof cards to 170 approved shots)
ACT2_FAMILY_SHOWCASE_CADENCE: dict[str, tuple[str, ...]] = {
    "A": (
        "full_tray_array", "unboxing_verify_crowd", "macro_single",
        "hand_body_wearing", "full_tray_array", "macro_single",
    ),
    "B": (
        "full_tray_array", "full_tray_array", "hand_body_wearing",
        "macro_single", "full_tray_array", "unboxing_verify_crowd",
    ),
    "C": (
        "full_tray_array", "macro_single", "hand_body_wearing",
        "full_tray_array", "unboxing_verify_crowd", "macro_single",
    ),
    "D": (
        "macro_single", "hand_body_wearing", "unboxing_verify_crowd",
        "macro_single", "full_tray_array", "hand_body_wearing",
    ),
    "E": (
        "unboxing_verify_crowd", "hand_body_wearing", "full_tray_array",
        "macro_single", "unboxing_verify_crowd", "full_tray_array",
    ),
}


def preferred_showcase_cadence_for_proof(act2_proof: dict[str, Any] | None) -> tuple[str, ...]:
    """Choose visual showcase shot cadence tailored to the assigned Act-2 strength/proof card."""
    if not isinstance(act2_proof, dict):
        return DEFAULT_CADENCE_CATEGORIES
    fam = str(act2_proof.get("family") or "").strip().upper()
    return ACT2_FAMILY_SHOWCASE_CADENCE.get(fam, DEFAULT_CADENCE_CATEGORIES)


def recommended_showcase_count(
    duration_sec: int | float | None,
    *,
    act2_duration_sec: float | None = None,
) -> int:
    """Target 4–6 jade showcase cuts in Act 2 (floor 4, typical/average 5, cap 6)."""
    if act2_duration_sec is not None and act2_duration_sec > 0:
        if act2_duration_sec <= 6.0:
            return 4
        if act2_duration_sec <= 9.5:
            return 5
        return 6
    if duration_sec is None:
        return 5
    dur = float(duration_sec)
    if dur <= 17.0:
        return 4
    if dur <= 24.0:
        return 5
    return 6


def extract_copy_categories(*texts: str) -> list[str]:
    """
    Extract canonical jadeite categories actually mentioned in copywriting / title / brief,
    preserving order of appearance (Traditional & Simplified Chinese supported).
    """
    merged = " ".join(t for t in texts if t)
    if not merged.strip():
        return []

    found_positions: list[tuple[int, str]] = []
    for canonical, aliases in JADEITE_CATEGORY_ALIASES:
        best_pos: int | None = None
        for alias in aliases:
            pos = merged.find(alias)
            if pos >= 0 and (best_pos is None or pos < best_pos):
                best_pos = pos
        if best_pos is not None:
            found_positions.append((best_pos, canonical))

    # Also catch single-char "镯"/"鐲" if not already caught as "手镯"
    if not any(cat == "手镯" for _, cat in found_positions):
        for ch in ("镯", "鐲"):
            pos = merged.find(ch)
            if pos >= 0:
                found_positions.append((pos, "手镯"))
                break

    found_positions.sort(key=lambda x: x[0])
    ordered = [cat for _, cat in found_positions]
    # If specific pendant motifs (观音/笑佛/平安扣/无事牌/叶子/福豆/福瓜) were explicitly found,
    # remove generic "吊坠" from primary targets (it remains available as a broad fallback only).
    specific_motifs = {"观音", "笑佛", "平安扣", "无事牌", "叶子", "福豆", "福瓜"}
    if "吊坠" in ordered and any(c in specific_motifs for c in ordered):
        ordered = [c for c in ordered if c != "吊坠"]
    return ordered


_LIB_CACHE: dict[Path, tuple[float, dict[str, Any]]] = {}


def load_showcase_prompt_library(
    path: str | Path = DEFAULT_SHOWCASE_PROMPTS_PATH,
) -> dict[str, Any]:
    """Load the approved T2V product showcase prompt library with mtime cache (empty if missing)."""
    p = Path(path)
    if not p.is_file():
        return {"version": "0", "total_approved": 0, "prompts": []}
    try:
        mtime = p.stat().st_mtime
        cached = _LIB_CACHE.get(p)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("prompts"), list):
            _LIB_CACHE[p] = (mtime, data)
            return data
    except Exception:
        pass
    return {"version": "0", "total_approved": 0, "prompts": []}


def has_certificate_reference(item: dict[str, Any]) -> bool:
    """Only used for automatic picks. Some documents are mentioned just in the shot notes."""
    return any(CERTIFICATE_REF.search(str(item.get(k) or "")) for k in ("title", "title_zh", "t2v_prompt_zh"))


_STACKED_ON_WRIST = re.compile(
    r"[叠疊]戴[\u4e00-\u9fff]{0,8}[镯鐲]|[镯鐲][\u4e00-\u9fff]{0,5}[叠疊]戴"
)


def skip_automatic_reference(item: dict[str, Any], *, bangle_hand: str = "左") -> bool:
    """Distinguish wearing bracelets together from displaying a full tray."""
    if has_certificate_reference(item):
        return True
    text = " ".join(str(item.get(k) or "") for k in ("title", "title_zh", "t2v_prompt_zh"))
    text = re.sub(r"(?:无|無|不戴|未戴|摘下|摘掉)(?:手|腕)?[表錶]|不[叠疊][放戴]", "", text)
    if _STACKED_ON_WRIST.search(text):
        return True
    if not re.search(r"[手腕][表錶]|[表錶][带帶盘盤]|[戴看][表錶]", text):
        return False
    # A clearly separated watch and bangle are compatible only with the left-wrist demo.
    return not (
        bangle_hand == "左"
        and re.search(r"右(?:手腕?|腕)(?:保留|佩?戴[着著]?)?(?:手|腕)?[表錶]", text)
        and re.search(r"左(?:手腕?|腕)[^，。；表錶]{0,10}[镯鐲]", text)
    )


_HIGH_ICE_BANGLE = re.compile(
    r"高冰(?:[种種]|[飘飄][花绿綠]|[满滿][绿綠]|蓝水|晴水|正圈|白|翡翠|的){0,5}手?[镯鐲]"
    r"|[镯鐲](?:是|属于|屬於|为|為|的)?高冰"
)


def needs_high_ice_bangle(text: str) -> bool:
    """Only narrow single-category requests. A mixed display may also need other products."""
    text = re.sub(r"(?:不是|并非|並非|不算|唔係|不到)高冰", "", text)
    return "高冰" in text and extract_copy_categories(text) == ["手镯"]


def matches_high_ice_bangle(item: dict[str, Any], brief: str) -> bool:
    """A compatible visual cue only. Neither a catalogue title nor a shot note certifies grade."""
    notes = " ".join(str(item.get(k) or "") for k in ("title", "title_zh", "t2v_prompt_zh"))
    if not _HIGH_ICE_BANGLE.search(notes):
        return False
    for pattern in (r"[飘飄][花绿綠]", r"[满滿][绿綠]"):
        if re.search(pattern, brief) and not re.search(pattern, notes):
            return False
    return True


def load_active_showcase_prompt_library(
    path: str | Path = DEFAULT_SHOWCASE_PROMPTS_PATH,
) -> dict[str, Any]:
    """Use the local 200-image storyboard library when its reference set is present."""
    if Path(path).resolve() == DEFAULT_SHOWCASE_PROMPTS_PATH.resolve():
        curated = load_showcase_prompt_library(CURATED_SHOWCASE_PROMPTS_PATH)
        prompts = curated["prompts"]
        if curated.get("total_templates") == len(prompts) == 200:
            ids: set[str] = set()
            for row in prompts:
                if not isinstance(row, dict):
                    break
                sid, name = row.get("id"), row.get("reference_file")
                if (
                    not isinstance(sid, str)
                    or not sid
                    or sid in ids
                    or not row.get("t2v_prompt_zh")
                    or not isinstance(name, str)
                    or Path(name).name != name
                    or not (CURATED_SHOWCASE_PROMPTS_PATH.parent / name).is_file()
                ):
                    break
                ids.add(sid)
            else:
                return curated
    return load_showcase_prompt_library(path)


def _item_matches_category(item: dict[str, Any], canonical_cat: str) -> bool:
    aliases = dict(JADEITE_CATEGORY_ALIASES).get(canonical_cat, (canonical_cat,))
    blob = " ".join(
        [
            str(item.get("title_zh") or ""),
            " ".join(str(x) for x in (item.get("jadeite_categories") or [])),
            " ".join(str(x) for x in (item.get("tags") or [])),
            str(item.get("t2v_prompt_zh") or ""),
        ]
    )
    if any(alias in blob for alias in aliases):
        return True
    if canonical_cat == "手镯" and ("镯" in blob or "鐲" in blob):
        return True
    return False


@contextmanager
def _history_file_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _resolve_history_path(history_path: str | Path | None) -> Path | None:
    if history_path is not None:
        return Path(history_path)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return DEFAULT_RECENT_HISTORY_PATH


def _load_recent_ids_unlocked(path: Path, window: int) -> list[str]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("recent_ids") if isinstance(raw, dict) else raw
        if isinstance(items, list):
            cleaned = [str(x).strip() for x in items if str(x).strip()]
            return cleaned[-max(1, window) :]
    except Exception:
        pass
    return []


def _record_recent_ids_unlocked(path: Path, existing: list[str], new_ids: list[str], window: int) -> None:
    if not new_ids:
        return
    # Maintain LRU recency order (most recently used at the tail)
    updated = [x for x in existing if x not in set(new_ids)] + list(new_ids)
    updated = updated[-max(1, window) :]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"recent_ids": updated}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def select_showcase_shots(
    *,
    count: int | None = None,
    duration_sec: int | float | None = None,
    copywriting: str = "",
    title: str = "",
    focus_category: str = "",
    preferred_categories: tuple[str, ...] = DEFAULT_CADENCE_CATEGORIES,
    exclude_ids: set[str] | None = None,
    seed: int | str | None = None,
    library_path: str | Path = DEFAULT_SHOWCASE_PROMPTS_PATH,
    history_path: str | Path | None = None,
    recent_window: int = DEFAULT_RECENT_WINDOW,
    record_usage: bool = True,
) -> list[dict[str, Any]]:
    """
    True-random selector with persistent recent-usage cooldown deduplication.

    1. Automatically extracts real jadeite categories from `copywriting`, `title`, and `focus_category`.
    2. Uses OS-entropy `random.SystemRandom()` by default (`seed=None`) for true randomness.
    3. Strictly avoids shots used in the recent cooldown window (`recent_window` shots, ~10-14 videos);
       only falls back to least-recently-used (LRU) shots when a small niche category runs out of fresh ones.
    4. Persists newly chosen shot IDs under a POSIX file lock so parallel videos never collide.
    """
    target_count = count if count is not None else recommended_showcase_count(duration_sec)
    lib = load_active_showcase_prompt_library(library_path)
    hand = bangle_wrist(copywriting)
    all_prompts: list[dict[str, Any]] = [
        p for p in (lib.get("prompts") or [])
        if isinstance(p, dict) and p.get("t2v_prompt_zh") and not skip_automatic_reference(p, bangle_hand=hand)
    ]
    brief = f"{title} {copywriting} {focus_category}"
    if needs_high_ice_bangle(brief):
        all_prompts = [p for p in all_prompts if matches_high_ice_bangle(p, brief)]
    if not all_prompts or target_count <= 0:
        return []

    rng: random.Random = random.Random(seed) if seed is not None else random.SystemRandom()
    target_cats = extract_copy_categories(copywriting, title, focus_category)
    resolved_hist = _resolve_history_path(history_path)

    def _run_selection(recent_list: list[str]) -> list[dict[str, Any]]:
        hard_excluded = set(exclude_ids or set())
        recent_set = set(recent_list)
        # Recency rank: fresh shots have rank -1; recently used shots ordered oldest (0) -> newest (N-1)
        recency_rank = {sid: idx for idx, sid in enumerate(recent_list)}

        # Split into fresh (not in cooldown) and cooled (in cooldown, ordered LRU first with random tie-break)
        fresh_pool = [
            p
            for p in all_prompts
            if str(p.get("id") or "") not in hard_excluded and str(p.get("id") or "") not in recent_set
        ]
        cooled_pool = [
            p
            for p in all_prompts
            if str(p.get("id") or "") not in hard_excluded and str(p.get("id") or "") in recent_set
        ]
        rng.shuffle(fresh_pool)
        rng.shuffle(cooled_pool)
        cooled_pool.sort(key=lambda p: recency_rank.get(str(p.get("id") or ""), 0))

        chosen: list[dict[str, Any]] = []
        chosen_ids: set[str] = set()

        def _pick_from(
            pool_slice: list[dict[str, Any]],
            *,
            jade_cat: str | None = None,
            visual_cat: str | None = None,
        ) -> dict[str, Any] | None:
            for item in pool_slice:
                iid = str(item.get("id") or "")
                if iid in chosen_ids:
                    continue
                if visual_cat and str(item.get("category") or "") != visual_cat:
                    continue
                if item.get("reference_group") == "ai_guanyin_design" and jade_cat != "观音":
                    continue
                if jade_cat and not _item_matches_category(item, jade_cat):
                    continue
                return item
            return None

        for idx in range(target_count):
            visual_slot = preferred_categories[idx % len(preferred_categories)]
            pick: dict[str, Any] | None = None

            if target_cats:
                primary_cat = target_cats[idx % len(target_cats)]
                # 1) Fresh exact category + visual slot -> Fresh exact category any slot
                pick = (
                    _pick_from(fresh_pool, jade_cat=primary_cat, visual_cat=visual_slot)
                    or _pick_from(fresh_pool, jade_cat=primary_cat)
                )
                # 2) Fresh other mentioned categories in copy
                if pick is None:
                    for alt_cat in target_cats:
                        if alt_cat == primary_cat:
                            continue
                        pick = (
                            _pick_from(fresh_pool, jade_cat=alt_cat, visual_cat=visual_slot)
                            or _pick_from(fresh_pool, jade_cat=alt_cat)
                        )
                        if pick is not None:
                            break
                # 3) If exact category has NO fresh shots left (e.g. niche 观音), reuse LRU exact-category shot
                if pick is None:
                    pick = (
                        _pick_from(cooled_pool, jade_cat=primary_cat, visual_cat=visual_slot)
                        or _pick_from(cooled_pool, jade_cat=primary_cat)
                    )
                # 4) Broad compatible motif fallback (fresh first, then LRU)
                if pick is None:
                    for compat in _BROAD_COMPATIBLE_FALLBACK.get(primary_cat, ()):
                        pick = (
                            _pick_from(fresh_pool, jade_cat=compat, visual_cat=visual_slot)
                            or _pick_from(fresh_pool, jade_cat=compat)
                            or _pick_from(cooled_pool, jade_cat=compat)
                        )
                        if pick is not None:
                            break

            # 5) General showroom fallback (strictly fresh first, then LRU)
            if pick is None:
                pick = (
                    _pick_from(fresh_pool, visual_cat=visual_slot)
                    or _pick_from(fresh_pool)
                    or _pick_from(cooled_pool, visual_cat=visual_slot)
                    or _pick_from(cooled_pool)
                )
            if pick is None:
                break
            chosen.append(pick)
            chosen_ids.add(str(pick.get("id") or ""))

        return chosen

    if resolved_hist is not None and record_usage:
        with _history_file_lock(resolved_hist):
            recent_list = _load_recent_ids_unlocked(resolved_hist, recent_window)
            chosen = _run_selection(recent_list)
            _record_recent_ids_unlocked(
                resolved_hist,
                recent_list,
                [str(c.get("id") or "") for c in chosen if c.get("id")],
                recent_window,
            )
            return chosen

    recent_list = _load_recent_ids_unlocked(resolved_hist, recent_window) if resolved_hist else []
    return _run_selection(recent_list)


def format_showcase_shots_for_prompt(
    shots: list[dict[str, Any]],
    *,
    matched_categories: list[str] | None = None,
    act2_duration_sec: float | None = None,
) -> str:
    """Render selected product showcase T2V prompts for Stage 2 and templates."""
    if not shots:
        return ""
    cat_note = f"｜已按文案自动匹配品类：{'、'.join(matched_categories)}" if matched_categories else ""
    per_shot_sec = (
        max(0.8, round(act2_duration_sec / len(shots), 1))
        if act2_duration_sec is not None and act2_duration_sec > 0
        else None
    )
    pace_note = f"｜每镜约 {per_shot_sec:.1f}s 高密度快切" if per_shot_sec is not None else ""
    approval = "" if any(s.get("reference_group") for s in shots) else "已审核通过的"
    header = (
        f"【{approval}第二段高密度翡翠展示镜头库（共 {len(shots)} 镜{pace_note}{cat_note}；"
        "全部为特写翡翠/满盘展示/佩戴生活/销售讲解翡翠镜头，不含大厅或街景空镜，请全部融入第二段快切，严禁出现字幕/水印/竞品名）】"
    )
    lines = [header]
    for i, s in enumerate(shots, 1):
        sid = s.get("id", f"ps_{i:03d}")
        title = s.get("title_zh", "")
        dur = per_shot_sec if per_shot_sec is not None else float(s.get("recommended_duration_sec") or 1.5)
        prompt_zh = s.get("t2v_prompt_zh", "")
        source_note = "｜AI造型参考，只用于雕件外观与构图" if s.get("reference_group") == "ai_guanyin_design" else ""
        lines.append(f"- 镜头模板 {i} [{sid}｜{title}｜约{dur:.1f}s{source_note}]：{prompt_zh}")
    return "\n".join(lines)
