"""Dedicated Regional Expert Agents (各地万事通: 台湾 / 香港 / 新加坡 + 通用兜底).

Each region agent owns:
1. Local expert brain (`skills/regions/<id>.md`, hot-reloaded on mtime): language, lifestyle,
   idioms/nouns, climate wardrobe aesthetic, and local landmarks.
2. Region-isolated hit copy corpus (no cross-dialect contamination).
3. Region-locked visual asset scope (`assets_library/region_packs.json`):
   - Allowed Huahua wardrobe outfits / tags / climate filters (e.g., SG excludes winter coats)
   - Region-specific scene reference pools: `storefront` (门头), `showroom` (展厅),
     `clubhouse` (会所), and `extra_scenes` (其他场景).
   Unconfigured asset scopes gracefully fall back to the studio's global defaults.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from workflows.clean_script_engine import (
    format_region_hit_corpus,
    load_region_agent_profile,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PACKS_REL = Path("assets_library/region_packs.json")
_PACKS_MIRROR_REL = Path("workspace/fvideo_app/region_packs.json")
_SCENE_SLOTS = ("storefront", "showroom", "clubhouse", "extra_scenes")

_WINTER_KEYWORDS = ("大衣", "风衣", "毛衣", "针织外套", "羊绒大衣", "羽绒", "围巾", "呢子", "长靴", "秋冬", "毛呢")


def _default_pack(region_id: str) -> dict[str, Any]:
    return {
        "region_id": region_id,
        "wardrobe_outfit_ids": [],
        "exclude_winter_outfits": region_id == "sg",
        "scenes": {slot: [] for slot in _SCENE_SLOTS},
    }


def _pack_paths(root: Path | None = None) -> tuple[Path, Path]:
    base = (root or _REPO_ROOT).resolve()
    return base / _PACKS_REL, base / _PACKS_MIRROR_REL


def load_region_packs(root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load `assets_library/region_packs.json` (returns defaults for tw/hk/sg if missing)."""
    primary, mirror = _pack_paths(root)
    raw: dict[str, Any] = {}
    for candidate in (primary, mirror):
        if candidate.is_file():
            try:
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    raw = parsed
                    break
            except (OSError, json.JSONDecodeError):
                pass
    packs_raw = raw.get("regions") if isinstance(raw.get("regions"), dict) else {}
    packs: dict[str, dict[str, Any]] = {}
    for rid in ("tw", "hk", "sg", *packs_raw.keys()):
        if rid in packs:
            continue
        base_pack = _default_pack(rid)
        saved = packs_raw.get(rid) if isinstance(packs_raw.get(rid), dict) else {}
        if isinstance(saved.get("wardrobe_outfit_ids"), list):
            base_pack["wardrobe_outfit_ids"] = [
                str(x).strip() for x in saved["wardrobe_outfit_ids"] if str(x).strip()
            ]
        if "exclude_winter_outfits" in saved:
            base_pack["exclude_winter_outfits"] = bool(saved["exclude_winter_outfits"])
        saved_scenes = saved.get("scenes") if isinstance(saved.get("scenes"), dict) else {}
        for slot in _SCENE_SLOTS:
            entries = saved_scenes.get(slot)
            if isinstance(entries, list):
                base_pack["scenes"][slot] = [str(p).strip() for p in entries if str(p).strip()]
        packs[rid] = base_pack
    return packs


def save_region_packs(packs: dict[str, dict[str, Any]], root: Path | None = None) -> dict[str, dict[str, Any]]:
    primary, mirror = _pack_paths(root)
    payload = {"version": 1, "regions": packs}
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    staged: list[tuple[Path, Path]] = []
    try:
        for target in (primary, mirror):
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8", delete=False) as tmp:
                staged.append((Path(tmp.name), target))
                tmp.write(serialized)
        for tmp_path, target in staged:
            tmp_path.replace(target)
    finally:
        for tmp_path, _ in staged:
            tmp_path.unlink(missing_ok=True)
    return packs


def _resolve_existing_path(raw: str, root: Path) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    p = Path(text)
    if p.is_file():
        return str(p.resolve())
    rel = root / text
    if rel.is_file():
        return str(rel.resolve())
    return None


@dataclass(frozen=True)
class RegionExpertAgent:
    """Dedicated regional expert agent ('万事通') owning rules, corpus, wardrobe scope, and scene pools."""

    region_id: str
    name: str
    title: str
    language_label: str
    script_type: str
    currency_label: str
    landmarks: tuple[str, ...] = field(default_factory=tuple)
    local_nouns: tuple[str, ...] = field(default_factory=tuple)

    def rules_path(self, root: Path | None = None) -> Path:
        base = (root or _REPO_ROOT).resolve()
        dedicated = base / "skills" / "regions" / f"{self.region_id}.md"
        return dedicated if dedicated.is_file() else (base / "skills" / "regions" / "_default.md")

    def rules_text(self, *, section: str = "all", root: Path | None = None) -> str:
        regions_dir = ((root or _REPO_ROOT).resolve() / "skills" / "regions") if root else None
        return load_region_agent_profile(self.region_id, regions_dir=regions_dir, section=section)

    def copy_rules(self, root: Path | None = None) -> str:
        return self.rules_text(section="copy", root=root)

    def visual_rules(self, root: Path | None = None) -> str:
        return self.rules_text(section="visual", root=root)

    def hit_corpus_block(self, entries: list[dict[str, Any]]) -> str:
        return format_region_hit_corpus(self.region_id, entries)

    def asset_pack(self, root: Path | None = None) -> dict[str, Any]:
        packs = load_region_packs(root)
        return packs.get(self.region_id, _default_pack(self.region_id))

    def filter_wardrobe_outfits(
        self,
        wardrobe_refs: list[dict[str, Any]],
        *,
        root: Path | None = None,
    ) -> list[dict[str, Any]]:
        """Lock Huahua's wardrobe to this region's configured outfits & climate rules (with safe fallback)."""
        if not wardrobe_refs:
            return []
        pack = self.asset_pack(root)
        pinned_ids = set(pack.get("wardrobe_outfit_ids") or [])
        pool = list(wardrobe_refs)
        if pinned_ids:
            matched = [w for w in pool if str(w.get("id") or "") in pinned_ids]
            if matched:
                pool = matched
        if pack.get("exclude_winter_outfits"):
            summer_only = [
                w
                for w in pool
                if not any(kw in f"{w.get('name', '')} {w.get('sourceDesc', '')}" for kw in _WINTER_KEYWORDS)
            ]
            if summer_only:
                pool = summer_only
        return pool

    def pick_scene_references(
        self,
        *,
        seed: int = 0,
        root: Path | None = None,
    ) -> dict[str, str]:
        """Pick region-locked `storefront` (门头) and `lobby` (展厅/会所) images if configured for this region."""
        base = (root or _REPO_ROOT).resolve()
        pack = self.asset_pack(base)
        scenes = pack.get("scenes") or {}
        rng = random.Random(seed)
        chosen: dict[str, str] = {}

        storefronts = [p for raw in (scenes.get("storefront") or []) if (p := _resolve_existing_path(raw, base))]
        if storefronts:
            chosen["storefront"] = rng.choice(storefronts)

        # Showroom + clubhouse form the indoor venue pool for `@图片3` (`lobby`)
        venues = [
            p
            for slot in ("showroom", "clubhouse")
            for raw in (scenes.get(slot) or [])
            if (p := _resolve_existing_path(raw, base))
        ]
        if venues:
            chosen["lobby"] = rng.choice(venues)
        return chosen

    def build_consult_prompt(self, question: str, *, root: Path | None = None) -> str:
        """Build a focused local-expert consultation prompt for this region agent."""
        rules = self.rules_text(section="all", root=root)
        return (
            f"你是【{self.title}】（负责地区：{self.name}｜语言：{self.language_label}｜货币：{self.currency_label}）。\n"
            "你熟悉当地语言、生活习惯、消费心理、本地名词、气候穿搭、代表性地标以及翡翠珠宝沟通方式。\n"
            "请完全站在本地区万事通的角度，用简洁直接的中文回答用户问题；只做分析与建议，不执行任何命令或读写文件。\n\n"
            f"{rules}\n\n"
            f"用户提问：{question.strip()}"
        )

    def summary(self, *, entries: list[dict[str, Any]] | None = None, root: Path | None = None) -> dict[str, Any]:
        base = (root or _REPO_ROOT).resolve()
        pack = self.asset_pack(base)
        scenes = pack.get("scenes") or {}
        region_cn = {"tw": "台湾", "hk": "香港", "sg": "新加坡"}.get(self.region_id, "")
        local_corpus_count = (
            sum(1 for e in entries if e.get("region") == region_cn)
            if (entries is not None and region_cn)
            else 0
        )
        return {
            "region_id": self.region_id,
            "name": self.name,
            "title": self.title,
            "language": self.language_label,
            "script_type": self.script_type,
            "currency": self.currency_label,
            "landmarks": list(self.landmarks),
            "local_nouns": list(self.local_nouns),
            "rules_file": str(self.rules_path(base).relative_to(base)),
            "rules_text": self.rules_text(section="all", root=base),
            "local_corpus_count": local_corpus_count,
            "asset_pack": {
                "wardrobe_outfit_ids": list(pack.get("wardrobe_outfit_ids") or []),
                "exclude_winter_outfits": bool(pack.get("exclude_winter_outfits")),
                "scenes": {slot: list(scenes.get(slot) or []) for slot in _SCENE_SLOTS},
            },
        }


TAIWAN_AGENT = RegionExpertAgent(
    region_id="tw",
    name="台湾",
    title="台湾万事通 Agent",
    language_label="自然国语（繁体中文）",
    script_type="繁體中文",
    currency_label="新台币",
    landmarks=("台北101天际线", "信义商圈", "台湾林荫骑楼", "小黄计程车"),
    local_nouns=("百貨", "專櫃", "質感", "底下留言", "私訊", "台幣", "坪"),
)

HONGKONG_AGENT = RegionExpertAgent(
    region_id="hk",
    name="香港",
    title="香港万事通 Agent",
    language_label="地道香港粤语（繁体中文）",
    script_type="繁體中文",
    currency_label="港币",
    landmarks=("维多利亚港天际线", "中环/尖沙咀街景", "红色香港的士", "双层叮叮车"),
    local_nouns=("金行", "睇貨", "揀翡翠", "啱心水", "下面留言", "發畀你", "港幣", "呎"),
)

SINGAPORE_AGENT = RegionExpertAgent(
    region_id="sg",
    name="新加坡",
    title="新加坡万事通 Agent",
    language_label="自然华语/国语（简体中文）",
    script_type="简体中文",
    currency_label="新币",
    landmarks=("滨海湾天际线", "鱼尾狮晴空", "热带棕榈大道", "南洋五脚基骑楼"),
    local_nouns=("商场", "专柜", "全岛", "底下留言", "图册", "新币"),
)

CORE_REGION_AGENTS: dict[str, RegionExpertAgent] = {
    "tw": TAIWAN_AGENT,
    "hk": HONGKONG_AGENT,
    "sg": SINGAPORE_AGENT,
}

_REGION_ALIASES: dict[str, str] = {
    "tw": "tw", "台湾": "tw", "台灣": "tw", "taiwan": "tw",
    "hk": "hk", "香港": "hk", "hongkong": "hk", "hong kong": "hk",
    "sg": "sg", "新加坡": "sg", "singapore": "sg",
}


def resolve_region_id(region_or_id: str) -> str:
    raw = str(region_or_id or "").strip().lower()
    if raw in _REGION_ALIASES:
        return _REGION_ALIASES[raw]
    for alias, rid in _REGION_ALIASES.items():
        if alias in raw:
            return rid
    return raw or "default"


def get_region_agent(region_or_id: str) -> RegionExpertAgent:
    """Return the dedicated regional expert agent (TW/HK/SG) or a generic fallback agent."""
    rid = resolve_region_id(region_or_id)
    if rid in CORE_REGION_AGENTS:
        return CORE_REGION_AGENTS[rid]
    return RegionExpertAgent(
        region_id=rid,
        name=str(region_or_id or rid).strip() or "海外华人",
        title=f"{str(region_or_id or rid).strip() or '海外华人'}万事通 Agent",
        language_label="自然国语（大白话）",
        script_type="简体中文",
        currency_label="当地货币",
    )


def list_core_region_agents(
    *,
    entries: list[dict[str, Any]] | None = None,
    root: Path | None = None,
) -> list[dict[str, Any]]:
    return [agent.summary(entries=entries, root=root) for agent in CORE_REGION_AGENTS.values()]


def update_region_agent_config(
    region_or_id: str,
    *,
    rules_text: str | None = None,
    wardrobe_outfit_ids: list[str] | None = None,
    exclude_winter_outfits: bool | None = None,
    scenes: dict[str, list[str]] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Hot-update a region expert agent's markdown knowledge card and/or locked asset pack."""
    base = (root or _REPO_ROOT).resolve()
    agent = get_region_agent(region_or_id)
    rid = agent.region_id

    if rules_text is not None:
        target_md = base / "skills" / "regions" / f"{rid}.md"
        target_md.parent.mkdir(parents=True, exist_ok=True)
        target_md.write_text(rules_text.rstrip() + "\n", encoding="utf-8")

    if any(v is not None for v in (wardrobe_outfit_ids, exclude_winter_outfits, scenes)):
        packs = load_region_packs(base)
        pack = packs.get(rid, _default_pack(rid))
        if wardrobe_outfit_ids is not None:
            pack["wardrobe_outfit_ids"] = [str(x).strip() for x in wardrobe_outfit_ids if str(x).strip()]
        if exclude_winter_outfits is not None:
            pack["exclude_winter_outfits"] = bool(exclude_winter_outfits)
        if scenes is not None:
            for slot in _SCENE_SLOTS:
                if slot in scenes and isinstance(scenes[slot], list):
                    pack["scenes"][slot] = [str(p).strip() for p in scenes[slot] if str(p).strip()]
        packs[rid] = pack
        save_region_packs(packs, base)

    return agent.summary(root=base)
