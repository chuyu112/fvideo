"""Audit source pairs without treating their frequency as a recommendation."""

import hashlib
import json
import re
import sys
from pathlib import Path

if __package__:
    from .catalog import COPY, ROOT, VISUAL
    from .styles import find_styles
else:
    from catalog import COPY, ROOT, VISUAL
    from styles import find_styles


def digest(text):
    return hashlib.sha256(re.sub(r"\s+", "", text).encode()).hexdigest()[:20]


def validate_links(rows, links, copies, visuals):
    for code, pair in links.items():
        if code not in rows:
            raise ValueError("已归纳的案例缺失 " + code)
        if pair.get("copy") not in copies or pair.get("visual") not in visuals:
            raise ValueError("案例对应的文案或画面骨架不存在 " + code)
    return sorted(set(rows) - set(links))


def compile_library(folder):
    rows = {}
    for path in sorted(folder.glob("*/*.md")):
        text = path.read_text()
        if not text.startswith("---") or "类型: " not in text:
            continue
        meta = dict(line.split(": ", 1) for line in text.split("---", 2)[1].splitlines() if ": " in line)
        if json.loads(meta.get("类型", '""')) != "营销":
            continue
        code = json.loads(meta["编号"])
        _, _, raw = text.partition("## 口播文案")
        copy, _, shots = raw.partition("## 视频提示词")
        shots = shots.strip().removeprefix("```text").removesuffix("```").strip()
        if not code or not copy.strip() or not shots or code in rows:
            raise ValueError("缺少配对内容或编号重复 " + path.name)
        rows[code] = {
            "market": json.loads(meta["地区"]),
            "styles": find_styles(copy),
            "copy_hash": digest(copy),
            "visual_hash": digest(shots),
        }
    if not rows:
        raise ValueError("未找到营销案例，保留旧索引")
    return dict(sorted(rows.items()))


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "docs" / "锦蝉母题"
    data = compile_library(path)
    pending = validate_links(data, json.loads((ROOT / "case_links.json").read_text()), COPY, VISUAL)
    (ROOT / "library.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(f"收录 {len(data)} 对文案和视频提示词，待人工归纳 {len(pending)} 对。")
