"""Case material shared by topic selection, writing and shot planning."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SKILL = Path(__file__).resolve().parents[1] / "skills" / "huahua-copy" / "SKILL.md"
CASES = SKILL.parent / "references" / "cases.json"


def references() -> dict[str, dict[str, str]]:
    return {case["id"]: case for case in json.loads(CASES.read_text(encoding="utf-8"))}


def reference_text(cases: dict[str, dict[str, str]]) -> str:
    return "\n".join(
        "｜".join(filter(None, (f"{c['id']} {c['source']} / {c['name']}", c.get("scene"), c["lesson"], c["signal"])))
        for c in cases.values()
    )


def selected_examples(plan: dict[str, Any] | None) -> str:
    """Use only the selected cases. Earlier jobs may have one ID or no plan at all."""
    if not plan or not plan.get("reference_id"):
        return ""
    cases = references()
    selected = {}
    for key in ("reference_id", "companion_id"):
        ref = plan.get(key)
        if isinstance(ref, str) and ref.startswith(("U", "V")) and ref in cases:
            selected[ref] = cases[ref]
    if not selected:
        return ""
    return (
        "本题借鉴的原稿与画面，仅作创作参考。例子里的地名、人名、活动、数字、服务都不代表本次事实。\n"
        f"{reference_text(selected)}\n"
    )
