"""Curated structures. Case frequency never affects the runtime draw."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read_bank(path, kind):
    rows = json.loads(path.read_text())
    bank = {}
    for row in rows:
        code = row["id"]
        if not code or code in bank or not row["name"].strip() or not row["keywords"]:
            raise ValueError(f"骨架编号重复或信息不完整 {code}")
        if kind == "copy":
            if not row["flow"].strip():
                raise ValueError(f"缺少口播思路 {code}")
            for locale in ("zh", "tw", "hk"):
                sample = row["examples"][locale]
                if "{款}" not in sample["body"] or not all(
                    sample[field].strip() for field in ("host", "visitor", "end")
                ):
                    raise ValueError(f"请补齐两种视角的示例 {code}")
        elif not row["shots"] or not all(x.strip() for x in row["shots"]) or not row["guard"].strip():
            raise ValueError(f"缺少画面动作或注意事项 {code}")
        bank[code] = row
    if not bank:
        raise ValueError(f"骨架库为空 {path.name}")
    return bank


COPY = read_bank(ROOT / "copy_skeletons.json", "copy")
VISUAL = read_bank(ROOT / "visual_skeletons.json", "visual")


def choose(bank, text, count, used, rng, *, family_used=None):
    """Pick from eligible structures. No relationship between the two banks' IDs."""
    choices = [s for s in bank.values() if s.get("enabled", True) and (count > 1 or not s.get("multi"))]
    if not choices:
        raise ValueError("没有符合当前款式数量的启用骨架")

    def hits(s):
        return sum(word in text for word in s["keywords"])

    def rank(s):
        family_count = family_used[s["family"]] if family_used is not None else 0
        return hits(s), -used[s["id"]], -family_count, rng.random()

    # Avoid repeating a structure while another equally suitable option is available.
    if family_used is not None:
        least = min(used[s["id"]] for s in choices)
        choices = [s for s in choices if used[s["id"]] == least]
    selected = max(choices, key=rank)
    used[selected["id"]] += 1
    if family_used is not None:
        family_used[selected["family"]] += 1
    return selected
