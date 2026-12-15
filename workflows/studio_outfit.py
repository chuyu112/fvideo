"""One selected wardrobe reference per draft, from writing through submission."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from workflows.region_agents import get_region_agent
from workflows.shihuaji_assets import RegionProfile, normalize_wardrobe_mode, select_wardrobe_outfits

FIELDS = ("outfit_id", "outfit_name", "outfit_path")
_LOCK = re.compile(r"(?m)^【花花穿搭】[^\n]*\n?")
_SIMPLE = str.maketrans("襯藍長領連綠黃紅無褲絲針織淺禮單", "衬蓝长领连绿黄红无裤丝针织浅礼单")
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


def plan_outfits(state: dict, regions: list[str], variants: int) -> dict[str, dict]:
    """Checkpoint the draw. Parallel scripts and retries must not reshuffle it."""
    if "draft_outfits" not in state:
        plan = {}
        refs = state.get("wardrobe_refs") or []
        if refs:
            for i, region in enumerate(regions):
                choices = select_wardrobe_outfits(
                    get_region_agent(region).filter_wardrobe_outfits(refs), variants,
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
    name = outfit_name(job)
    if not name and not job.get("outfit_path"):
        return ""
    return (
        f"\n【本条已选服装】花花从首镜到尾镜只穿{('「' + name + '」') if name else '本条人物参考图中的服装'}。"
        "先核对这套衣服。标题、口播、中英文、画面动作都要相符，不必刻意讲衣服。"
        "没有衣袖就不写袖口或挽袖。不得借用案例或其他角色的服装。配角略写，不列备选服装。"
        "镜头里主角只用这一套，避免在提示词中提到其他服装，即使是否定句。"
    )


def bind_outfit(prompt: str, job: dict) -> str:
    """Replace only our own direction, never dialogue or user-authored shot content."""
    prompt = _LOCK.sub("", prompt)
    name = outfit_name(job)
    if not name or not prompt.strip():
        return prompt
    return f"【花花穿搭】花花从首镜到尾镜始终穿{name}，颜色、领型、袖型和剪裁与人物参考图完全一致。\n{prompt}"


def outfit_issues(job: dict[str, Any]) -> list[str]:
    name = outfit_name(job).translate(_SIMPLE)
    if not name:
        return []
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
