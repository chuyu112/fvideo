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
_TROPICAL_REGION_IDS = {"sg", "my", "th", "vn"}
_ALL_PRESET_REGION_IDS = ("tw", "hk", "sg", "my", "th", "vn", "us", "ca", "au", "nz", "uk", "jp", "global")


def _default_pack(region_id: str) -> dict[str, Any]:
    return {
        "region_id": region_id,
        "wardrobe_outfit_ids": [],
        "exclude_winter_outfits": region_id in _TROPICAL_REGION_IDS,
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
    for rid in (*_ALL_PRESET_REGION_IDS, *packs_raw.keys()):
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

    def hit_corpus_block(
        self,
        entries: list[dict[str, Any]],
        *,
        sample_size: int = 4,
        seed: int | None = None,
        prefer_short_single: bool = False,
    ) -> str:
        return format_region_hit_corpus(
            self.region_id,
            entries,
            sample_size=sample_size,
            seed=seed,
            prefer_short_single=prefer_short_single,
        )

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

    def missing_scene_files(self, *, root: Path | None = None) -> list[str]:
        """Configured scene paths that do not exist on disk (e.g. image not synced to this machine).

        When a region has configured scenes but none resolve, callers must fail loudly instead of
        silently falling back to the global default (which is Taiwan's storefront/lobby).
        """
        base = (root or _REPO_ROOT).resolve()
        scenes = self.asset_pack(base).get("scenes") or {}
        missing: list[str] = []
        for slot in ("storefront", "showroom", "clubhouse"):
            entries = [str(x) for x in (scenes.get(slot) or []) if str(x).strip()]
            if entries and not any(_resolve_existing_path(raw, base) for raw in entries):
                missing.extend(entries)
        return missing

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
            "请完全站在本地区万事通的角度，用简洁直接的简体中文回答用户问题，只有对白和旁白按当地口播规则书写；只做分析与建议，不执行任何命令或读写文件。\n\n"
            f"{rules}\n\n"
            f"用户提问：{question.strip()}"
        )

    def summary(self, *, entries: list[dict[str, Any]] | None = None, root: Path | None = None) -> dict[str, Any]:
        base = (root or _REPO_ROOT).resolve()
        pack = self.asset_pack(base)
        scenes = pack.get("scenes") or {}
        region_cn = {"tw": "台湾", "hk": "香港", "sg": "新加坡", "jp": "日本"}.get(self.region_id, "")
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
    language_label="自然国语（对白和旁白用繁體中文）",
    script_type="繁體中文",
    currency_label="新台币",
    landmarks=("台北101天际线", "信义豪华商业大道", "顶级精品商圈", "高端现代地标"),
    local_nouns=("百货", "专柜", "质感", "底下留言", "私讯", "台币", "坪"),
)

HONGKONG_AGENT = RegionExpertAgent(
    region_id="hk",
    name="香港",
    title="香港万事通 Agent",
    language_label="地道香港粤语（对白和旁白用繁體中文）",
    script_type="繁體中文",
    currency_label="港币",
    landmarks=("维多利亚港天际线", "中环/尖沙咀豪华商业大道", "顶级奢侈品商圈", "现代摩天楼"),
    local_nouns=("金行", "睇货", "拣翡翠", "啱心水", "下面留言", "发畀你", "港币", "呎"),
)

SINGAPORE_AGENT = RegionExpertAgent(
    region_id="sg",
    name="新加坡",
    title="新加坡万事通 Agent",
    language_label="自然华语/国语（简体中文）",
    script_type="简体中文",
    currency_label="新币",
    landmarks=("滨海湾金沙天际线", "乌节路豪华商业大道", "鱼尾狮晴空", "高端现代商圈"),
    local_nouns=("商场", "专柜", "全岛", "底下留言", "图册", "新币"),
)

MALAYSIA_AGENT = RegionExpertAgent(
    region_id="my",
    name="马来西亚",
    title="马来西亚万事通 Agent",
    language_label="自然华语/国语（简体中文）",
    script_type="简体中文",
    currency_label="马币/令吉",
    landmarks=("吉隆坡双子塔天际线", "武吉免登豪华商业大道", "高端CBD商圈"),
    local_nouns=("商场", "金铺", "全马", "底下留言", "图册", "马币"),
)

THAILAND_AGENT = RegionExpertAgent(
    region_id="th",
    name="泰国",
    title="泰国万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="泰铢",
    landmarks=("曼谷现代摩天楼天际线", "高架轻轨绿荫大道", "湄南河晴空"),
    local_nouns=("高端商场", "专柜", "全泰", "底下留言", "图册", "泰铢"),
)

VIETNAM_AGENT = RegionExpertAgent(
    region_id="vn",
    name="越南",
    title="越南万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="源头直营价（不念越南盾大数字）",
    landmarks=("法式林荫大道", "现代都市天际线", "热带阳光街景"),
    local_nouns=("商场", "金银珠宝店", "底下留言", "图册", "画册"),
)

US_AGENT = RegionExpertAgent(
    region_id="us",
    name="美国",
    title="美国万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="美金/美元",
    landmarks=("北美现代摩天楼天际线", "林荫精品街区", "梧桐大道"),
    local_nouns=("百货专柜", "珠宝店", "质感高级", "底下留言", "美金"),
)

CANADA_AGENT = RegionExpertAgent(
    region_id="ca",
    name="加拿大",
    title="加拿大万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="加币",
    landmarks=("海湾雪山天际线", "北美现代都市大道", "枫叶林荫街景"),
    local_nouns=("商场专柜", "珠宝店", "温润耐看", "底下留言", "加币"),
)

AUSTRALIA_AGENT = RegionExpertAgent(
    region_id="au",
    name="澳大利亚",
    title="澳大利亚万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="澳币",
    landmarks=("港湾歌剧院天际线", "海滨蓝天步道", "绿荫都市街景"),
    local_nouns=("商场专柜", "全澳", "底下留言", "图册", "澳币"),
)

NEWZEALAND_AGENT = RegionExpertAgent(
    region_id="nz",
    name="新西兰",
    title="新西兰万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="纽币",
    landmarks=("港湾帆影", "天空塔天际线", "绿荫滨海街景"),
    local_nouns=("商场专柜", "温润清透", "底下留言", "图册", "纽币"),
)

UK_AGENT = RegionExpertAgent(
    region_id="uk",
    name="英国",
    title="英国万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="英镑",
    landmarks=("泰晤士河岸天际线", "石砌经典街景", "红色双层巴士"),
    local_nouns=("百货专柜", "珠宝店", "温润高级", "底下留言", "英镑"),
)

JAPAN_AGENT = RegionExpertAgent(
    region_id="jp",
    name="日本",
    title="日本万事通 Agent",
    language_label="中文普通话（国语，简体中文，面向在日华人）",
    script_type="简体中文",
    currency_label="日元",
    landmarks=("东京塔天际线", "现代繁华街景", "精致玻璃橱窗"),
    local_nouns=("百货专柜", "温润精致", "底下留言", "图册", "日元"),
)

GLOBAL_AGENT = RegionExpertAgent(
    region_id="global",
    name="全球华人",
    title="全球华人万事通 Agent",
    language_label="自然国语（简体中文）",
    script_type="简体中文",
    currency_label="缅甸源头直营价",
    landmarks=("国际化现代都市天际线", "林荫精品街区"),
    local_nouns=("海外姐姐", "百货专柜", "底下留言", "图册"),
)

CORE_REGION_AGENTS: dict[str, RegionExpertAgent] = {
    "tw": TAIWAN_AGENT,
    "hk": HONGKONG_AGENT,
    "sg": SINGAPORE_AGENT,
    "my": MALAYSIA_AGENT,
    "th": THAILAND_AGENT,
    "vn": VIETNAM_AGENT,
    "us": US_AGENT,
    "ca": CANADA_AGENT,
    "au": AUSTRALIA_AGENT,
    "nz": NEWZEALAND_AGENT,
    "uk": UK_AGENT,
    "jp": JAPAN_AGENT,
    "global": GLOBAL_AGENT,
}

_REGION_ALIASES: dict[str, str] = {
    "tw": "tw", "台湾": "tw", "台灣": "tw", "臺灣": "tw", "taiwan": "tw",
    "zh-tw": "tw", "zh_tw": "tw", "中国台湾": "tw", "中國臺灣": "tw", "中國台灣": "tw",
    "hk": "hk", "香港": "hk", "hongkong": "hk", "hong kong": "hk",
    "zh-hk": "hk", "zh_hk": "hk", "中国香港": "hk", "中國香港": "hk",
    "香港粤语": "hk", "香港粵語": "hk", "港粤": "hk", "港粵": "hk",
    "粤语": "hk", "粵語": "hk", "广东话": "hk", "廣東話": "hk",
    "cantonese": "hk", "hk cantonese": "hk",
    "sg": "sg", "新加坡": "sg", "singapore": "sg",
    "my": "my", "马来西亚": "my", "馬來西亞": "my", "大马": "my", "大馬": "my", "malaysia": "my",
    "th": "th", "泰国": "th", "泰國": "th", "thailand": "th",
    "泰国曼谷": "th", "泰國曼谷": "th", "曼谷": "th", "bangkok": "th",
    "vn": "vn", "越南": "vn", "vietnam": "vn",
    "us": "us", "美国": "us", "美國": "us", "usa": "us", "united states": "us",
    "ca": "ca", "加拿大": "ca", "canada": "ca",
    "au": "au", "澳大利亚": "au", "澳大利亞": "au", "澳洲": "au", "australia": "au",
    "nz": "nz", "新西兰": "nz", "新西蘭": "nz", "纽西兰": "nz", "紐西蘭": "nz", "new zealand": "nz",
    "uk": "uk", "英国": "uk", "英國": "uk", "britain": "uk", "united kingdom": "uk",
    "jp": "jp", "日本": "jp", "japan": "jp",
    "global": "global", "全球": "global", "全球华人": "global", "全球華人": "global", "海外": "global",
}


def resolve_region_id(region_or_id: str) -> str:
    """Only match complete aliases. In particular, every custom_* ID contains 'us'."""
    raw = str(region_or_id or "").strip().lower()
    return _REGION_ALIASES.get(raw, raw or "default")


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
