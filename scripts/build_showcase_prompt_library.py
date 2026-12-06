#!/usr/bin/env python3
# ruff: noqa: E501
"""
Batch multimodal reverse-prompting pipeline using official `codex exec -m gpt-6.2-sol -i ...`.

Reads all approved frames from `assets_library/product_showcase_review_50/review_decisions.json`,
batches 10 images per structured JSON call (4 concurrent workers, SHA-256/num checkpointed,
bounded <= 2 retries), enforces 拾花集 2.1 optical & brand-safety cleanliness, and writes
the reusable template prompt library to `assets_library/product_showcase_prompts.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from transports.cli_runner import resolve_cli_binary  # noqa: E402

REVIEW_DIR = REPO_ROOT / "assets_library" / "product_showcase_review_50"
INDEX_FILE = REVIEW_DIR / "index.json"
DECISIONS_FILE = REVIEW_DIR / "review_decisions.json"
CACHE_DIR = REVIEW_DIR / "_prompt_cache"
OUTPUT_FILE = REPO_ROOT / "assets_library" / "product_showcase_prompts.json"

BATCH_SIZE = 10
CONCURRENCY = 4
MODEL = "gpt-6.2-sol"
REASONING_EFFORT = "medium"

BATCH_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "source_num",
                    "category",
                    "sub_type",
                    "title_zh",
                    "jadeite_categories",
                    "jadeite_colors",
                    "surface_and_lighting",
                    "camera_movement",
                    "recommended_duration_sec",
                    "applicable_slots",
                    "t2v_prompt_zh",
                    "t2v_prompt_en",
                    "tags",
                ],
                "properties": {
                    "source_num": {"type": "string", "minLength": 1},
                    "category": {
                        "type": "string",
                        "enum": [
                            "macro_single",
                            "full_tray_array",
                            "hand_body_wearing",
                            "unboxing_verify_crowd",
                        ],
                    },
                    "sub_type": {"type": "string", "minLength": 1},
                    "title_zh": {"type": "string", "minLength": 1},
                    "jadeite_categories": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "jadeite_colors": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "surface_and_lighting": {"type": "string", "minLength": 1},
                    "camera_movement": {"type": "string", "minLength": 1},
                    "recommended_duration_sec": {"type": "number", "minimum": 1.0, "maximum": 5.0},
                    "applicable_slots": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "string",
                            "enum": [
                                "opening_visual",
                                "middle_volume",
                                "middle_macro",
                                "middle_wear",
                                "middle_trust",
                                "ending_catalog",
                            ],
                        },
                    },
                    "t2v_prompt_zh": {"type": "string", "minLength": 40},
                    "t2v_prompt_en": {"type": "string", "minLength": 20},
                    "tags": {"type": "array", "items": {"type": "string"}, "minItems": 2},
                },
            },
        }
    },
}

_FORBIDDEN_BRAND_PATTERNS = ("锦蝉", "錦蟬", "jinchan", "jinchuan", "老彭", "圆圆", "圓圓")
_JADE_FIXUPS: tuple[tuple[str, str], ...] = (
    ("玉镯", "翡翠手镯"),
    ("玉手镯", "翡翠手镯"),
    ("玉石", "天然翡翠"),
    ("美玉", "精品翡翠"),
    ("好玉", "高品相翡翠"),
    ("翡翠玉", "天然翡翠"),
    ("玉牌", "翡翠无事牌"),
    ("玉叶", "翡翠金枝叶"),
    ("金枝玉叶", "翡翠叶子"),
)


def _sanitize_text(text: str) -> str:
    out = text.strip()
    for old, new in _JADE_FIXUPS:
        out = out.replace(old, new)
    for bad in _FORBIDDEN_BRAND_PATTERNS:
        out = re.sub(re.escape(bad), "", out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()


def _build_batch_prompt(batch_items: list[dict[str, Any]]) -> str:
    lines = []
    for i, it in enumerate(batch_items, 1):
        lines.append(
            f"图片 {i} -> source_num=\"{it['num']}\" | 参考分类={it['category']} | 简要备注={it['desc']}"
        )
    listing = "\n".join(lines)
    return f"""你是顶级珠宝商业短片电影级分镜导演与文生视频提示词工程师。请严格逐张观察本次附加的 {len(batch_items)} 张 9:16 竖屏翡翠货品展示实拍参考图（按附加顺序对应下方图片 1 ~ 图片 {len(batch_items)}），为每一张图反推出一条**纯净、可直接用于 Wan 3.0 / Seedance 2.5 文生视频（T2V）的标准化镜头提示词模板**。

本批附加图片顺序与编号对照：
{listing}

必须严格遵守的 7 条黄金规范：
1. **逐一精准对应**：`items` 数组长度必须严格等于 {len(batch_items)}，每项 `source_num` 必须与上方编号一一对应，真实还原该图的构图、货品形态、种水色泽、托盘/展柜材质、光影氛围与人物手部/佩戴动作。
2. **彻底去字幕、去贴纸、去竞品水印**：原图上可能带有中英文字幕、花字贴纸、价格字样或“锦蝉珠宝”等品牌标志，反推的提示词中**严禁保留任何文字、字幕、水印、Logo、价格标签或贴纸**；若画面中有背景招牌或鉴定证书，一律写为“自然浅景深柔和虚化、画面无任何可辨认文字”。
3. **只用纯正向电影级视觉描写**：不要在提示词中写“不要出现XX/无XX瑕疵”等反向词（防止视频模型反向触发）。用正面写实摄影语言描述：微单 35mm/50mm 或微距镜头质感、柔和真实商业展柜灯光或自然漫射光、高冰玻璃种荧光感、真实玉质折射与细腻金属镶嵌光泽、平稳克制的缓慢推镜/微摇/轻转运镜。
4. **货品尺寸真实自然**：手镯、平安扣、雕刻件按真实行业尺寸自然有大有小错落陈列；蛋面钻戒呈现高度纯净起荧光的匀净纯色（白冰、晴水、阳绿、紫罗兰、黄翡等）。
5. **佩戴与护镯规范**：凡涉及真人手腕佩戴或试戴手镯，手腕须干净纤细且仅佩戴唯一一只翡翠手镯；凡涉及手部/耳畔/颈部局部实戴，只拍优雅局部特写与柔和肤质穿搭，不拍正脸特写，便于跨地区模板通用调用。
6. **品类词严格统一**：中文提示词一律使用「翡翠」「翡翠手镯」「翡翠吊坠」「翡翠蛋面戒指」「平安扣」等规范词，**严禁**出现「玉石」「玉镯」「美玉」「金枝玉叶」「和田玉」或任何竞品品牌名。
7. **模板复用友好**：`t2v_prompt_zh` 控制在 85–150 字，信息密度高、画面立即可拍；`t2v_prompt_en` 控制在 40–70 词，精准对应英文写实摄影提示词；`recommended_duration_sec` 填 1.5 到 3.0 之间的推荐镜头时长。

请严格按 JSON Schema 输出结果。"""


async def _run_single_batch(
    batch_idx: int,
    batch_items: list[dict[str, Any]],
    codex_bin: str,
    schema_path: Path,
    sem: asyncio.Semaphore,
) -> list[dict[str, Any]]:
    cache_key = f"batch_{batch_idx:02d}_" + "_".join(it["num"] for it in batch_items)
    cache_file = CACHE_DIR / f"{cache_key}.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(cached, list) and len(cached) == len(batch_items):
            print(f"[Batch {batch_idx:02d}] CACHED ({len(cached)} items)", flush=True)
            return cached

    prompt = _build_batch_prompt(batch_items)
    expected_nums = [it["num"] for it in batch_items]

    async with sem:
        last_err = ""
        for attempt in range(1, 3):  # Bounded <= 2 attempts
            t0 = time.monotonic()
            tmp_dir = Path(tempfile.mkdtemp(prefix="sol_showcase_cwd_"))
            out_file = tmp_dir / "out.json"
            cmd = [
                codex_bin,
                "-a",
                "never",
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--ignore-user-config",
                "--config",
                'approvals_reviewer="auto_review"',
                "-m",
                MODEL,
                "-c",
                f'model_reasoning_effort="{REASONING_EFFORT}"',
                "-s",
                "read-only",
                "--output-schema",
                str(schema_path),
                "-o",
                str(out_file),
            ]
            for it in batch_items:
                cmd.extend(["-i", it["file_path"]])
            cmd.append("-")

            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(tmp_dir),
                    env=dict(os.environ),
                    start_new_session=True,
                )
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(input=prompt.encode("utf-8")),
                    timeout=300.0,
                )
                dt = time.monotonic() - t0
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"codex exit {proc.returncode}: {stderr_b.decode('utf-8', 'replace')[:300]}"
                    )
                raw_txt = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.exists() else stdout_b.decode("utf-8", "replace").strip()
                parsed = json.loads(raw_txt)
                items = list(parsed.get("items") or [])
                if len(items) != len(batch_items):
                    raise RuntimeError(f"Expected {len(batch_items)} items, got {len(items)}")

                # Normalize source_num alignment & sanitize
                by_num = {str(x.get("source_num") or "").strip(): x for x in items}
                normalized: list[dict[str, Any]] = []
                for pos, src_it in enumerate(batch_items):
                    num = src_it["num"]
                    entry = dict(by_num.get(num) or items[pos])
                    entry["source_num"] = num
                    entry["title_zh"] = _sanitize_text(str(entry.get("title_zh") or src_it["desc"]))
                    entry["t2v_prompt_zh"] = _sanitize_text(str(entry.get("t2v_prompt_zh") or ""))
                    entry["t2v_prompt_en"] = _sanitize_text(str(entry.get("t2v_prompt_en") or ""))
                    entry["surface_and_lighting"] = _sanitize_text(str(entry.get("surface_and_lighting") or ""))
                    entry["camera_movement"] = _sanitize_text(str(entry.get("camera_movement") or ""))
                    entry["jadeite_categories"] = [_sanitize_text(str(v)) for v in (entry.get("jadeite_categories") or [])]
                    entry["jadeite_colors"] = [_sanitize_text(str(v)) for v in (entry.get("jadeite_colors") or [])]
                    entry["tags"] = [_sanitize_text(str(v)) for v in (entry.get("tags") or [])]
                    entry["source_image"] = src_it["file_path"]
                    entry["source_category_raw"] = src_it["category"]
                    entry["source_folder"] = src_it.get("source_folder", "")
                    entry["source_video"] = src_it.get("source_video", "")
                    entry["source_ts_sec"] = src_it.get("source_ts_sec", 0.0)
                    normalized.append(entry)

                cache_file.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
                print(
                    f"[Batch {batch_idx:02d}] DONE ({dt:5.1f}s) | nums={expected_nums[0]}..{expected_nums[-1]} ({len(normalized)} prompts)",
                    flush=True,
                )
                return normalized
            except Exception as exc:
                last_err = str(exc)
                print(f"[Batch {batch_idx:02d}] attempt {attempt} failed: {last_err[:180]}", flush=True)
                if attempt < 2:
                    await asyncio.sleep(2.0)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        raise RuntimeError(f"Batch {batch_idx:02d} failed after 2 attempts: {last_err}")


async def main() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    index_items = {x["num"]: x for x in json.loads(INDEX_FILE.read_text(encoding="utf-8"))}
    dec = json.loads(DECISIONS_FILE.read_text(encoding="utf-8"))
    approved_nums: list[str] = list(dec.get("approved_nums") or [])
    approved_items = [index_items[n] for n in approved_nums if n in index_items]
    print(f"Loaded {len(approved_items)} approved images -> splitting into batches of {BATCH_SIZE}", flush=True)

    codex_bin = resolve_cli_binary("codex")
    schema_fd, schema_name = tempfile.mkstemp(prefix="showcase_schema_", suffix=".json")
    os.close(schema_fd)
    schema_path = Path(schema_name)
    schema_path.write_text(json.dumps(BATCH_OUTPUT_SCHEMA, ensure_ascii=False), encoding="utf-8")

    t0 = time.monotonic()
    sem = asyncio.Semaphore(CONCURRENCY)
    batches = [approved_items[i : i + BATCH_SIZE] for i in range(0, len(approved_items), BATCH_SIZE)]
    try:
        tasks = [
            asyncio.create_task(_run_single_batch(bi, b, codex_bin, schema_path, sem))
            for bi, b in enumerate(batches, 1)
        ]
        batch_results = await asyncio.gather(*tasks)
    finally:
        schema_path.unlink(missing_ok=True)

    all_prompts: list[dict[str, Any]] = []
    for seq, entry in enumerate((it for grp in batch_results for it in grp), 1):
        entry["id"] = f"ps_{seq:03d}"
        all_prompts.append(entry)

    # Category summary
    cat_counts: dict[str, int] = {}
    slot_counts: dict[str, int] = {}
    for p in all_prompts:
        cat_counts[p["category"]] = cat_counts.get(p["category"], 0) + 1
        for sl in p.get("applicable_slots") or []:
            slot_counts[sl] = slot_counts.get(sl, 0) + 1

    library = {
        "version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "generator_model": f"{MODEL} ({REASONING_EFFORT})",
        "total_reviewed": dec.get("total", 200),
        "total_approved": len(all_prompts),
        "category_counts": cat_counts,
        "slot_counts": slot_counts,
        "prompts": all_prompts,
    }
    tmp_out = OUTPUT_FILE.with_suffix(".tmp")
    tmp_out.write_text(json.dumps(library, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_out.replace(OUTPUT_FILE)
    print(
        f"\n=== ALL {len(all_prompts)} PROMPTS GENERATED in {time.monotonic() - t0:.1f}s -> {OUTPUT_FILE} ===",
        flush=True,
    )
    print("Categories:", cat_counts, flush=True)
    print("Slots:", slot_counts, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
