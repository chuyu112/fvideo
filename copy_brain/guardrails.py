from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

DEFAULT_GUARDRAILS: dict[str, Any] = {
    "version": 1,
    "read_only": True,
    "brand_names": ["拾花集珠宝", "拾花集珠寶", "拾花集"],
    "require_brand_presence": True,
    "min_chars_for_brand_check": 12,
    "allowed_origins": ["缅甸源头翡翠", "緬甸源頭翡翠", "源头翡翠", "源頭翡翠"],
    "forbidden_origins": ["广东源头", "廣東源頭", "四会源头", "四會源頭"],
    "forbidden_jade_terms": [
        "和田玉",
        "爱玉",
        "愛玉",
        "玉友",
        "买玉",
        "買玉",
        "挑好玉",
        "好玉",
        "美玉",
        "戴玉",
        "玉石",
        "玉文化",
        "赏玉",
        "賞玉",
        "翡翠玉",
        "玉镯",
        "玉手镯",
        "玉鐲",
        "玉手鐲",
    ],
    "forbid_standalone_jade_char": True,
    "allowed_jade_exceptions": ["玉米", "玉兰", "玉蘭", "宝玉石级"],
    "forbid_arabic_digits": True,
    "compliance_risk_terms": [
        "中国台湾",
        "中國台灣",
        "A货",
        "A貨",
        "a货",
        "a貨",
        "保值",
        "升值",
        "稳赚",
        "穩賺",
        "包赚",
        "包賺",
        "投资回报",
        "投資回報",
        "假一赔十",
        "假一賠十",
        "买到就是赚到",
        "買到就是賺到",
        "全网最低",
        "全網最低",
        "工厂价",
        "工廠價",
        "家人们",
        "家人們",
        "不仙图",
        "不仙圖",
    ],
}


def load_brand_guardrails(path: str | Path | None = None) -> dict[str, Any]:
    """Read-only loader for workspace/copy_brain/brand_guardrails.yaml with safe defaults."""
    target = Path(path) if path is not None else Path("workspace/copy_brain/brand_guardrails.yaml")
    merged = dict(DEFAULT_GUARDRAILS)
    if target.exists() and target.is_file():
        loaded = yaml.safe_load(target.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            merged.update(loaded)
    return merged


def check_brand_guardrails(
    text: str,
    region_id: str = "",
    *,
    guardrails_path: str | Path | None = None,
) -> list[str]:
    """
    Deterministic read-only brand & compliance check.
    Never constrains narrative tactics, duration, or creative structure.
    """
    rules = load_brand_guardrails(guardrails_path)
    issues: list[str] = []
    content = (text or "").strip()
    if not content:
        return ["文案内容为空，无法通过品牌合规检查"]

    # 1. Brand presence check
    if rules.get("require_brand_presence", True):
        min_chars = int(rules.get("min_chars_for_brand_check", 12))
        brand_names = [str(b) for b in (rules.get("brand_names") or []) if str(b).strip()]
        if len(content) >= min_chars and brand_names and not any(b in content for b in brand_names):
            issues.append(f"缺少品牌名露出（需包含：{' / '.join(brand_names[:2])}）")

    # 2. Forbidden origin terms
    forbidden_origins = [str(x) for x in (rules.get("forbidden_origins") or [])]
    hit_origins = [term for term in forbidden_origins if term in content]
    if hit_origins:
        allowed = " / ".join(str(x) for x in (rules.get("allowed_origins") or ["缅甸源头翡翠", "源头翡翠"]))
        issues.append(f"出现禁用货源表述：{', '.join(hit_origins)}（请使用：{allowed}）")

    # 3. Jade vs Jadeite isolation (forbids 玉/和田玉/爱玉/玉友)
    forbidden_jade = [str(x) for x in (rules.get("forbidden_jade_terms") or [])]
    hit_jade = [term for term in forbidden_jade if term in content]
    if hit_jade:
        issues.append(f"禁止将翡翠与玉/和田玉混称，出现禁用词：{', '.join(hit_jade)}")
    elif rules.get("forbid_standalone_jade_char", True):
        cleaned = content
        for exc in rules.get("allowed_jade_exceptions") or []:
            cleaned = cleaned.replace(str(exc), "")
        if "玉" in cleaned:
            issues.append("禁止在翡翠文案中混称「玉」（请统一使用「翡翠 / 天然翡翠 / 翠友」）")

    # 4. Arabic digits in spoken copy
    if rules.get("forbid_arabic_digits", True) and re.search(r"[0-9]", content):
        issues.append("口播文案禁止出现阿拉伯数字 0-9（请改写为中文汉字数字，避免 TTS 误读）")

    # 5. Compliance & platform ad-policy risk words
    risk_terms = [str(x) for x in (rules.get("compliance_risk_terms") or [])]
    hit_risk = [term for term in risk_terms if term in content]
    if hit_risk:
        issues.append(f"触发平台合规风控词：{', '.join(hit_risk)}")

    # 6. Region-specific subtle guard (Taiwan market avoids Mainland political phrasing; already covered above)
    norm_region = region_id.strip().lower()
    if norm_region in {"hk", "hongkong", "香港"} and "大陆" in content:
        issues.append("香港市场文案避免不自然的「大陆」称谓，请使用贴合本地口语的表述")

    return issues
