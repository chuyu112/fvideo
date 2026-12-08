#!/usr/bin/env python3
"""Build local storyboard prompts for the curated 200-reference image set."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflows.product_showcase_library import (  # noqa: E402
    CURATED_SHOWCASE_PROMPTS_PATH,
    DEFAULT_SHOWCASE_PROMPTS_PATH,
)

PACK = CURATED_SHOWCASE_PROMPTS_PATH.parent
SUPPLEMENTS = ROOT / "assets_library/product_showcase_supplement/catalog.json"
GROUP_COUNTS = {"cleaned_original": 166, "cleaned_attachment": 14, "ai_guanyin_design": 20}

# These nine final files use the shallow black trays visible in the curated images.
TRAY_SUBJECTS = {
    "ps_171": "黄翡、紫罗兰、阳绿与蓝绿翡翠蛋面戒指和镶边小吊件",
    "ps_172": "同盘摆放的绿翡笑佛、叶形、豆荚及修长水滴吊坠",
    "ps_173": "冰蓝豆荚、水绿平安扣、翡翠如意及不同镶口的蓝绿吊件",
    "ps_174": "冰白、紫罗兰和翠绿佛公吊件以及下方错落的多色珠串",
    "ps_175": "不同色泽的翡翠蛋面、佛公与叶形镶嵌雕件",
    "ps_176": "成组翡翠珠串、镶嵌吊坠和垂落的细金属项链",
    "ps_177": "一侧陈列项链和冰白紫绿吊坠，另一侧排开小型绿翡雕件",
    "ps_178": "上半盘排列翡翠吊坠及戒指，下半盘分区陈列多色圆珠手串及绿珠长链",
    "ps_179": "冰蓝豆荚、不同尺寸平安扣和绿翡水滴吊坠",
}

COLOR_LIGHTING = {
    "白冰": "清透均匀的冰白色，软白光照出瓶口和薄缘通透感",
    "满绿": "均匀饱满的翠绿色，柔和斜侧光照出浮雕与翡翠水头",
    "墨翠": "反射光下近纯墨黑，窄幅中性白侧光勾出轮廓与净瓶纹理",
}


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def supplement_prompt(row: dict, image: dict) -> dict:
    sid = image["id"]
    if sid in TRAY_SUBJECTS:
        title = f"黑丝绒浅盘｜{TRAY_SUBJECTS[sid]}"
        category, duration, slot = "full_tray_array", 2.6, "middle_volume"
        movement = "略俯视沿盘沿平稳微移，最后停在同盘货品轮廓与内在高光。"
        description = (
            f"黑色丝绒无盖浅盘内自然错落摆放{TRAY_SUBJECTS[sid]}。"
            "保持实物原有几何比例，货品静止，中性柔白光掠过镶口与玉面。"
        )
    elif image["group"] == "ai_guanyin_design":
        title = row["title_zh"]
        category, duration, slot = "macro_single", 2.4, "middle_macro"
        movement = "微距缓推至观音衣纹和细颈圆腹净瓶，主体始终完整入镜。"
        description = (
            f"黑色丝绒浅盘内平放单件净瓶观音设计样式。{row['design_spec']}"
            f"{COLOR_LIGHTING[image['jadeite_color']]}。用作雕件外观与构图参考。"
        )
    else:
        title = row["title_zh"]
        category, duration, slot = "macro_single", 2.4, "middle_macro"
        movement = "沿吊扣和雕刻面缓推，锁定观音面容、衣褶、镶嵌与玉面高光。"
        description = f"完整微距展示{title}。保持原件外轮廓与综合色泽，柔白光照亮弧面和吊头。"
    return {
        "id": sid,
        "title_zh": title,
        "category": category,
        "jadeite_categories": row["jadeite_categories"],
        "jadeite_colors": row["jadeite_colors"],
        "recommended_duration_sec": duration,
        "applicable_slots": [slot],
        "camera_movement": movement,
        "t2v_prompt_zh": f"珠宝展示快切。{description}{movement}",
    }


def main() -> None:
    image_index = read_json(PACK / "index.json")
    images = image_index["images"]
    if image_index["total"] != len(images) or Counter(row["group"] for row in images) != GROUP_COUNTS:
        raise ValueError("预备参考图的数量或来源分组不符")
    base = {row["id"]: row for row in read_json(DEFAULT_SHOWCASE_PROMPTS_PATH)["prompts"]}
    supplements = {row["id"]: row for row in read_json(SUPPLEMENTS)["prompts"]}
    if len({row["id"] for row in images}) != 200 or len({row["sha256"] for row in images}) != 200:
        raise ValueError("预备参考图出现重复编号或重复内容")
    rows = []
    for image in images:
        sid, file, group = image["id"], image["file"], image["group"]
        path = PACK / file
        if Path(file).name != file or path.is_symlink() or not path.is_file():
            raise ValueError(f"缺少有效参考图 {sid}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != image["sha256"]:
                raise ValueError(f"参考图指纹不匹配 {sid}")
        prompt = base[sid] if group == "cleaned_original" else supplement_prompt(supplements[sid], image)
        rows.append({
            **prompt,
            "reference_file": file,
            "reference_group": group,
            "reference_review": image["human_review"],
        })
    payload = {
        "version": "curated-200-v1",
        "total_templates": len(rows),
        "category_counts": dict(Counter(row["category"] for row in rows)),
        "reference_groups": GROUP_COUNTS,
        "prompts": rows,
    }
    tmp = CURATED_SHOWCASE_PROMPTS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(CURATED_SHOWCASE_PROMPTS_PATH)
    print(f"货品分镜已编入 {len(rows)} 款参考模板 · {CURATED_SHOWCASE_PROMPTS_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
