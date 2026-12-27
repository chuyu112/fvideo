"""One selected wardrobe reference per draft, from writing through submission."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from workflows.pronunciation import strip_reading_guides
from workflows.region_agents import get_region_agent
from workflows.shihuaji_assets import RegionProfile, normalize_wardrobe_mode, select_wardrobe_outfits
from workflows.storyboard_format import VOICE_RE, normalize_storyboard

FIELDS = ("outfit_id", "outfit_name", "outfit_path")
_LOCK = re.compile(r"(?m)^【花花穿搭】[^\n]*\n?")
_SIMPLE = str.maketrans("襯藍長領連綠黃紅無褲絲針織淺禮單絨風熱帶", "衬蓝长领连绿黄红无裤丝针织浅礼单绒风热带")
_GARMENTS = {
    "衬衫": r"衬衫|衬衣",
    "裙装": r"连衣裙|洋装|礼服|长裙|短裙|裙子|裙摆|[色蓝黑白红绿]裙",
    "裤装": r"长裤|西裤|西装裤|牛仔裤|阔腿裤|裤子",
    "外套": r"外套|西装外衣|夹克|风衣",
    "上衣": r"上衣|针织衫|毛衣|背心|短袖衫",
}
_COLOR = r"米色|米白|象牙白|白色?|蓝色?|藏青|黑色?|红色?|黄色?|绿色?|粉色?|紫色?|灰色?|咖色|棕色"
_COLORED = re.compile(
    rf"({_COLOR})(?:的|真丝|丝绸|无袖|长袖|短袖|收腰|修身|翻领|高领|纯棉|缎面){{0,3}}"
    rf"(?:{'|'.join(_GARMENTS.values())}|裙|袖口|衣领|衣服)"
)
_OTHER = re.compile(r"顾客|客人|路人|配角|顾问|通勤者|店员|柜员|模特|闺蜜|旁人")
_ROOT = Path(__file__).resolve().parents[1]
_OUTER = re.compile(r"羽绒|棉服|棉袄|派克|防寒|大衣|呢子|毛呢|长外套|双面羊毛.{0,10}外套")
_WARM = re.compile(r"羊绒|羊毛|毛衣|绒衫|围巾|长靴|加绒|厚针织|秋冬|冬季|冬装|寒冷")
_LIGHT = re.compile(r"热带|春夏|夏季|夏装|无袖|短袖|单肩|削肩|吊带|挂脖|亚麻|短裤|短裙")
_LAYER = re.compile(r"春秋|夹克|风衣|外套|开衫|西服|西装(?![长短]?裤)|针织|长袖")
_SHIRT = re.compile(r"衬衫|衬衣|七分袖|中袖|五分袖|四季")


def _wardrobe_notes() -> dict[str, dict]:
    """The desktop submits only id, name and path. Recover labels, never add new candidates."""
    for path in (_ROOT / "assets_library/wardrobe.json", _ROOT / "workspace/fvideo_app/wardrobe.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(data, dict) and isinstance(data.get("outfits"), list):
            return {str(x["id"]): x for x in data["outfits"] if isinstance(x, dict) and x.get("id")}
    return {}


def _clothing_group(text: str) -> str:
    if _OUTER.search(text):
        return "coat"
    warm = _WARM.search(text)
    if _LIGHT.search(text) and not re.search(r"开衫|外套|夹克", text):
        return "neutral" if warm else "light"
    if warm:
        return "warm"
    if _LAYER.search(text):
        return "layer"
    if _SHIRT.search(text):
        return "shirt"
    if "背心" in text:
        return "light"
    return "neutral"


def seasonal_pool(refs: list[dict], context: dict) -> list[dict]:
    """Narrow the region-approved pool before the existing sequential or weighted draw."""
    refs = [ref for ref in refs if str(ref.get("recommendation_weight")) != "0"]
    if len(refs) < 2:
        return refs
    agent = get_region_agent(context.get("region_id") or context.get("place") or "")
    region = agent.region_id
    season = context.get("season")
    if season in ("夏季", "热带全年温暖", "雨季", "旱季") or region in ("sg", "my", "th"):
        preference = ("light", "shirt", "neutral", "layer", "warm", "coat")
    elif season == "冬季":
        if region in ("hk", "tw", "au", "nz", "vn"):
            preference = ("layer", "warm", "shirt", "neutral", "coat", "light")
        else:
            preference = ("coat", "warm", "layer", "shirt", "neutral", "light")
    elif season == "春季":
        preference = ("shirt", "layer", "neutral", "light", "warm", "coat")
    elif season == "秋季":
        preference = ("layer", "shirt", "warm", "neutral", "coat", "light")
    else:
        return refs

    catalog = _wardrobe_notes()
    groups: dict[str, list[dict]] = {}
    local: dict[str, list[dict]] = {}
    names = [context.get("place"), agent.name]
    for ref in refs:
        record = catalog.get(str(ref.get("id")), {})
        if record and Path(record.get("path") or "").name != Path(ref.get("path") or "").name:
            record = {}
        description = str(ref.get("sourceDesc") or record.get("sourceDesc") or "").partition("｜")[0]
        occasion = str(ref.get("occasion") or record.get("occasion") or "")
        text = f"{ref.get('name', '')} {description} {occasion}".translate(_SIMPLE)
        group = _clothing_group(text)
        groups.setdefault(group, []).append(ref)
        if any(name and name in text for name in names):
            local.setdefault(group, []).append(ref)
    best = next(group for group in preference if group in groups)
    # A single locally labelled outfit should not monopolize every variant.
    candidates = local[best] if len(local.get(best, [])) > 1 else groups[best]
    # A cycling kit can be seasonally correct but needs a specific activity in the scene.
    everyday = [ref for ref in candidates if not re.search(r"骑行|网球|慢跑", str(ref.get("name") or ""))]
    return everyday or candidates


def plan_outfits(state: dict, regions: list[str], variants: int) -> dict[str, dict]:
    """Checkpoint the draw. Parallel scripts and retries must not reshuffle it."""
    if "draft_outfits" not in state:
        plan = {}
        refs = state.get("wardrobe_refs") or []
        if refs:
            for i, region in enumerate(regions):
                pool = get_region_agent(region).filter_wardrobe_outfits(refs)
                context = (state.get("local_contexts") or {}).get(region)
                if state.get("free_copy") and context:
                    pool = seasonal_pool(pool, context)
                choices = select_wardrobe_outfits(
                    pool, variants,
                    mode=normalize_wardrobe_mode(state.get("wardrobe_mode")),
                    start_index=int(state.get("wardrobe_start_index") or 0) + i * variants,
                )
                for v, outfit in enumerate(choices, 1):
                    plan[f"r{i + 1}_v{v}"] = {k: outfit.get(k[7:]) for k in FIELDS}
        state["draft_outfits"] = plan
    return state["draft_outfits"]


def outfit_name(job: dict) -> str:
    name = " ".join(str(job.get("outfit_name") or "").split())
    if not name or name == Path(job.get("outfit_path") or "").stem or not re.search("[一-鿿]", name):
        return ""
    return re.sub(r"[@【】]", "", name)[:100]


def writing_profile(profile: RegionProfile, job: dict) -> RegionProfile:
    # The regional examples otherwise suggest specific competing clothes (e.g. silk shirts).
    if not job.get("outfit_path"):
        return profile
    return replace(profile, wardrobe_guide="花花只按本条定妆图穿着。背景客人穿着得体，不展开服装细节")


def outfit_instruction(job: dict) -> str:
    if not job.get("outfit_path") and not job.get("outfit_name"):
        return ""
    return "\n花花以已绑定的人物参考图为准，不写服装名称或描述。"


def outfit_issues(job: dict[str, Any]) -> list[str]:
    name = outfit_name(job).translate(_SIMPLE)
    if not name:
        return []
    if job.get("skeleton_id") == "FREE" or (job.get("skeleton") or {}).get("id") == "FREE":
        # Clothing mentioned by a speaker is not a direction to change the locked portrait.
        prompt = normalize_storyboard(strip_reading_guides(str(job.get("video_prompt") or "")))
        job = {"video_prompt": VOICE_RE.sub("", prompt)}
    kinds = {k for k, pattern in _GARMENTS.items() if re.search(pattern, name)}
    colors = set(re.findall(_COLOR, name))

    def hue(color: str) -> str:
        return "白" if color in ("米色", "象牙白", "米白") else "蓝" if color == "藏青" else color[0]

    hues = {hue(c) for c in colors}
    for key, field in (("title", "标题"), ("copywriting", "口播"), ("guest_copy", "口播"),
                       ("pivot_line", "口播"), ("spokesperson_copy", "口播"), ("video_prompt", "分镜")):
        text = _LOCK.sub("", str(job.get(key) or "")).translate(_SIMPLE)
        for line in re.split(r"[。！？；\n]", text):
            if not line or (_OTHER.search(line) and not re.search(r"花花|我这|我的|我穿", line)):
                continue
            conflict = None
            if "无袖" in name:
                conflict = re.search(r"袖口|[挽卷拉捋撸撩]起?.{0,3}袖|长袖|短袖|衣袖", line)
            if not conflict and kinds:
                for kind, pattern in _GARMENTS.items():
                    if kind in kinds or (kind == "上衣" and "衬衫" in kinds):
                        continue
                    if conflict := re.search(pattern, line):
                        break
            if not conflict and hues:
                conflict = next((m for m in _COLORED.finditer(line) if hue(m[1]) not in hues), None)
            if conflict:
                return [f"{field}里的「{conflict[0]}」与花花穿搭「{name}」不符，请按当前服装修改口播和分镜"]
    english = str(job.get("english_copywriting") or "")
    for kind, pattern in (("衬衫", r"\b(?:shirt|blouse)\b"), ("裙装", r"\b(?:dress|gown|skirt)\b"),
                          ("裤装", r"\b(?:trousers|pants|jeans)\b")):
        if kinds and kind not in kinds and (match := re.search(pattern, english, re.I)):
            if kind == "裙装" and re.search(r"\bdress (?:up|down|well|for|code)\b", english, re.I):
                continue
            return [f"英文字幕里的「{match[0]}」与花花穿搭「{name}」不符，请同步修改译文"]
    return []
