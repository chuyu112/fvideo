#!/usr/bin/env python3
"""Clean the approved jadeite stills through the official Flova CLI."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import httpx
from jsonschema import validate
from jsonschema.exceptions import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.custom.flova_cli import (  # noqa: E402
    FlovaCLIProvider,
    check_flova_auth,
    parse_flova_envelope,
    resolve_flova_binary,
)

SOURCE_DIR = Path("assets_library/product_showcase_approved_170")
SUPPLEMENT_DIR = Path("assets_library/product_showcase_supplement")
SUPPLEMENT_FILE = SUPPLEMENT_DIR / "catalog.json"
OUTPUT_DIR = Path("assets_library/product_showcase_cleaned_4x3_170")
PROMPTS_FILE = Path("assets_library/product_showcase_prompts.json")
WORK_DIR = Path("workspace/showcase_clean_4x3")
DEFAULT_PILOT_IDS = ("ps_001", "ps_013", "ps_031", "ps_039", "ps_045", "ps_054")
# Visible old-brand marks confirmed in the source library by local OCR and visual review.
BRAND_REPLACEMENT_IDS = frozenset(
    {
        "ps_003",
        "ps_021",
        "ps_039",
        "ps_040",
        "ps_048",
        "ps_064",
        "ps_067",
        "ps_072",
        "ps_074",
        "ps_083",
        "ps_085",
        "ps_086",
        "ps_088",
        "ps_092",
        "ps_117",
        "ps_120",
        "ps_153",
        "ps_155",
        "ps_168",
    }
)
MODEL = "Seedream 5.5"
MODEL_KEY = "image_seedream_5_5"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FLOVA_XMP = "{https://www.flova.ai/ns/provenance/1.0/}"
PROMPT_VERSION = 1
MAX_ATTEMPTS = 2
MIN_BYTES = 50 * 1024
MIN_2K_WIDTH = 2048
MAX_IMAGE_UPLOAD_BYTES = 29_000_000
ACTIVE = frozenset({"running", "recover_artifacts", "waiting_user"})
REVIEWABLE = frozenset({"done", "needs_review"})
CERTIFICATES = {"ps_039", "ps_042", "ps_063"}
PANELS = {"ps_045", "ps_124", "ps_125"}
CATEGORY_RULES = {
    "macro_single": "维持微距焦平面与主体位置。延伸同材质展托、台面与柔焦柜灯，保留温润光泽和原有弧面高光。",
    "full_tray_array": "保留盘内原有件数、朝向、间距及相对位置。延伸托盘边和柜台，边缘不要生成新的饰品。",
    "hand_body_wearing": "保留手指数量、肤质、佩戴位置、饰品件数与手势。两侧延伸同色温、同景深的柜台背景。",
    "unboxing_verify_crowd": "保留实拍中的手套、绒盒、台灯和照明质感。向两侧延伸原有桌面与同景深背景。",
}
REASONS = ("残留字幕/文字", "残留水印/Logo", "残留特效/贴纸", "手镯/货品变形", "扩图不自然", "主体缺失")
SECRET_KEY = re.compile(r"token|secret|credential|password|authorization|signature|cookie|url$", re.I)
URL = re.compile(r'https?://[^\s"\'<>]+', re.I)
SECRET_VALUE = re.compile(
    r"\b(?:[\w-]*token|[\w-]*signature|secret|authorization|password|api[_-]?key)"
    r"\s*[:=]\s*(?:bearer\s+)?[^\s,;]+",
    re.I,
)
HANDLE = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
STREAM = re.compile(r"\bstream_chat_id=([A-Za-z0-9_-]+)\b")
FLIGHT_ERRORS = {"insufficient_credits", "membership_required", "unauthorized", "401"}
HUMAN_ACTIONS = {"buy_credits", "subscribe", "login", "confirm", "confirm_pending_action"}
MODEL_FIELDS = {
    "model",
    "model_name",
    "model_id",
    "model_version",
    "model_slug",
    "model_key",
    "model_key_name",
    "image_model",
    "image_model_name",
    "provider_model",
    "generation_model",
    "generation_model_id",
}
FLAGS = ("has_residual_text_or_watermark", "has_sticker_or_effect", "is_stretched_or_deformed")
QA_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verdict": {"enum": ["pass", "fail", "uncertain"]},
        "score": {"type": "number", "minimum": 0, "maximum": 10},
        **{key: {"type": "boolean"} for key in (*FLAGS, "subject_preserved")},
        "blocking_issues": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 200}},
        "recommended_fix_hint": {"type": "string", "maxLength": 300},
    },
}
QA_SCHEMA["required"] = list(QA_SCHEMA["properties"])


@dataclass(frozen=True)
class Item:
    id: str
    source: Path
    output: Path
    title: str
    prompt: str
    source_digest: str
    key: str
    shard: str
    is_design: bool = False


class Halt(RuntimeError):
    """A run requires attention or recovery before accepting new submissions."""


class RejectedImage(RuntimeError):
    """The backend finished, but its output failed validation."""


class NeedsImageReview(Halt):
    """This item exhausted its attempts and the other items can continue."""


class CliError(RuntimeError):
    def __init__(self, operation: str, envelope: dict):
        code = str(envelope.get("code", "unknown"))
        super().__init__(f"{operation} · {code if HANDLE.fullmatch(code) else 'unknown'}")
        self.code = code


def sha(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def safe_text(value: str) -> str:
    return SECRET_VALUE.sub("[敏感信息已移除]", URL.sub("[链接已移除]", value))


def sanitized(value):
    if isinstance(value, dict):
        return {key: sanitized(item) for key, item in value.items() if not SECRET_KEY.search(key)}
    if isinstance(value, list):
        return [sanitized(item) for item in value]
    return safe_text(value) if isinstance(value, str) else value


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def run_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Halt("同一工作区已有清洗进程") from exc
        yield


def build_prompt(row: dict) -> str:
    item_id = row["id"]
    if row.get("creative_reference"):
        return (
            f"独立设计并生成一件净瓶观音翡翠吊坠（{item_id}）。使用 {MODEL} ImageToImage，"
            "只借鉴本轮上传参考图的翡翠通透质感、手工雕刻层次和真实镶嵌尺度。"
            "按本次描述全新设计正面造型、手势、吊头和商品构图，不复刻参考图的原件或画面。"
            "只输出一张 4:3 横版、2K 静态产品图。禁止生成视频、音频、时间线、分屏或拼贴。"
            "指定模型不可用时直接停止。完成后说明实际模型与画幅。\n"
            f"商品设计｜{row['title_zh']}。{row['design_spec']}\n"
            f"用色｜{row['pure_color_rule']}\n"
            "净瓶必须是玉件雕刻中明确可辨的细颈圆腹瓶，可以由观音持于身前或置于身侧；"
            "瓶口、瓶颈和瓶腹全部清楚入画。观音神态安宁、面部比例和双手动作自然，轮廓、衣褶和瓶身工艺完整。"
            "只展示这一件吊坠，自然平放在黑色丝绒首饰盘内。画面要看得出黑丝绒纹理与部分盘沿。"
            "严禁任何手、手指、手套、人或穿戴展示。保留实际吊扣和玉件真实厚度。"
            "雕件及吊扣完整入画，避免裁切变形。细腻的珠宝静物摄影，使用柔和斜侧光显示雕刻和天然反光，"
            "尤其让深色玉件与黑绒底清楚分开，黑丝绒保持纯黑。"
            "图内不出现文字、数字、品牌、印章、标签、无关道具或叠加特效。"
        )
    if row.get("black_velvet_tray"):
        return (
            f"请立即使用 {MODEL} ImageToImage 将本轮唯一上传的实拍货品图（{item_id}）重新摆盘。"
            "只输出一张 4:3 横版 2K PNG 静态参考图，全程使用指定模型。请直接出图，无需确认。"
            "该规格或模型不可用时停止，禁止用其他模型，禁止生成分屏、贴图、视频或过程对比图。\n"
            f"实物清单以原画面为准。{row['black_velvet_tray']}\n"
            "把指定的原图货品全部自然平放在同一只黑色丝绒浅首饰盘内，件间留隙，主体和盘沿完整入镜。"
            "四周窄边与盘面同为哑光黑色丝绒，盘面无格挡，呈平坦浅托盘结构，无盖、无木边、无反光玻璃。"
            "盘外只留简单低亮深色背景，任何饰品及链条均不得伸出盘外。移去原来的手、人、桌面杂物、线缆和包装，"
            "擦净原有吊牌、字、账号、水印、条码、贴纸和人工闪光特效。不要添加品牌或任何新道具。"
            "用自然俯视或近俯视的商品实拍构图，柔和中性白侧光保留原图玉料冷暖、通透度、天然色分布与金属反射。"
            "每件货品保持原尺寸比例、轮廓、雕工、镶口、吊头、数量和相对大小，手掌原来的遮挡处可以自然还原。"
            "不要把戒指改成吊坠，勿变更珠串材质、把一件复制成多件或用相似货品替换。"
            "宁可拉开机位留出盘沿，也不要裁断、拉宽、压扁或过度美化货品。完成后说明实际模型和像素尺寸。"
        )
    text_rule = "全图不可残留或新加文字、数字、印章、二维码或 Logo。"
    if item_id in BRAND_REPLACEMENT_IDS:
        text_rule = (
            "唯一品牌文字例外：原图出现的‘锦蝉珠宝’统一在原位精准改为‘拾花集珠宝’五个字，"
            "匹配原有印刷、刺绣或金属烫印的材质透视，去掉旧蝴蝶图形与旧字。"
            "原图没有该品牌处不加新字。其余文字、数字、印章、二维码和商标全部清除，证书纸面保持空白。"
        )
    special = []
    if item_id in CERTIFICATES:
        special.append(
            "保留实体鉴定证书或卡片作为纸面轮廓。彻底擦掉证书文字、编号、二维码、红章和机构名，留下自然空白纸面。"
        )
    if item_id in PANELS:
        special.append(
            "擦掉三分屏拼缝、分割线和边框，忠实保留各格每件不同款式的翡翠，以同一细绒台面和柔和顶侧光整合为无缝同框。"
        )
    if item_id == "ps_054":
        special.append("原图是 3:4 竖幅，按此图现有透视向两侧延展。")
    extension = "按原始几何比例向左右自然扩图。禁止拉伸、压扁、改变透视或裁掉核心货品。"
    background = "两侧续接原有绒布、桌面、玻璃展柜与浅景深背景，保持同机位静态商业摄影质感，不虚构其他商品和摆件。"
    if row.get("supplement_cleanup"):
        special.append(row["supplement_cleanup"])
        if row.get("wide_source"):
            extension = "原图是 16:9 横幅。按原几何比例在上下两侧续接黑色绒布，到 4:3 为止，保持原画面完整。"
            background = "保留托盘边缘、原有光影、各件珠宝的相对位置和尺寸，只在新增画幅延展绒布。"
    return (
        f"仅编辑本轮上传的翡翠货品实拍图（{item_id}），唯一输入是该图。"
        f"用 {MODEL} 的 ImageToImage 编辑，输出恰好一张 4:3 横版 2K 参考图。"
        "禁止视频、音频、分镜、时间线和其他输出。若 Seedream 5.5 或该规格不可用，请告知后停止，禁止降级或改用其他模型。"
        "完成后请给出实际生成模型版本及像素尺寸。\n"
        "去字幕、去水印、去特效、去贴图。擦净所有语种字幕、花字、描边、字幕底条、账号名、商标与店招字样，"
        "擦除星芒、光圈、粒子、标注箭头、促销贴纸、价格牌和信息卡片。"
        f"{text_rule}"
        "保留珠宝真实反光及物理光影。在原叠加物处补齐被遮住的真实表面，匹配附近纹理、光线方向、色温、景深和阴影。\n"
        f"{extension}"
        "完整保留珠宝数量、款式、雕工、种水、颜色分布、棉絮、镶嵌细节和相对摆位。"
        f"{background}\n"
        f"修复依据｜主题 {row['title_zh']}｜品类 {'、'.join(row['jadeite_categories']) or '以参考图为准'}"
        f"｜色泽 {'、'.join(row['jadeite_colors']) or '以参考图为准'}｜材质光照 {row['surface_and_lighting']}\n"
        + CATEGORY_RULES[row["category"]]
        + "".join(special)
    )


def load_items(root: Path, count: int = 170, *, include_supplements: bool = True) -> dict[str, Item]:
    rows = read_json(root / PROMPTS_FILE, {})["prompts"]
    source_dir = root / SOURCE_DIR
    files = {p for p in source_dir.iterdir() if p.suffix.lower() == ".jpg" and p.is_file()}
    if source_dir.resolve() != source_dir or len(rows) != count or len(files) != count:
        raise Halt(f"需有恰好 {count} 张原图及一一对应的档案")
    if {row["id"] for row in rows} != {f"ps_{index:03d}" for index in range(1, count + 1)}:
        raise Halt("原有货品编号不连续")
    supplements = read_json(root / SUPPLEMENT_FILE, {}).get("prompts", []) if include_supplements else []
    if supplements:
        supplement_dir = root / SUPPLEMENT_DIR
        if supplement_dir.resolve() != supplement_dir:
            raise Halt("补充原图目录必须位于工作区内")
        files |= {p for p in supplement_dir.glob("*.png") if p.is_file()}
    items = {}
    used_sources = set()
    used_digests = set()
    for index, row in enumerate([*rows, *supplements]):
        item_id = row["id"]
        supplemental = index >= count
        reference_id = row.get("creative_reference")
        if reference_id:
            reference = items.get(reference_id)
            if (
                not supplemental
                or not reference
                or reference.is_design
                or reference.source.parent != root / SUPPLEMENT_DIR
            ):
                raise Halt(f"{item_id} 的设计参考无效")
            source = reference.source
            output_stem = f"{item_id}_{row['title_zh']}"
            if Path(output_stem).name != output_stem:
                raise Halt(f"{item_id} 的设计成图名称无效")
        else:
            source = root / row["approved_image"]
            parent = root / SUPPLEMENT_DIR if supplemental else source_dir
            if (
                source.parent != parent
                or source not in files
                or source.is_symlink()
                or not source.name.startswith(f"{item_id}_")
            ):
                raise Halt(f"{item_id} 的原图路径无效")
            output_stem = source.stem
        if item_id in items or (not reference_id and source in used_sources):
            raise Halt(f"{item_id} 的档案重复")
        prompt = build_prompt(row)
        if not 450 <= len(prompt) <= 900:
            raise Halt(f"{item_id} 的提示词长度为 {len(prompt)}")
        digest = sha(source)
        if supplemental and (item_id != f"ps_{index + 1:03d}" or (not reference_id and digest in used_digests)):
            raise Halt(f"{item_id} 的补充原图重复或编号不连续")
        used_digests.add(digest)
        key = hashlib.sha256(
            json.dumps([digest, MODEL, "4:3", "2K", PROMPT_VERSION, prompt], ensure_ascii=False).encode()
        ).hexdigest()
        shard = f"B{(int(item_id[3:]) - 1) // 10 + 1:02d}"
        if supplemental:
            shard = f"S{(index - count) // 7 + 1:02d}"
        if reference_id:
            shard = f"D{(int(item_id[3:]) - 1) // 10 + 1:02d}"
        items[item_id] = Item(
            item_id,
            source,
            root / OUTPUT_DIR / f"{output_stem}_4x3.png",
            row["title_zh"],
            prompt,
            digest,
            key,
            shard,
            is_design=bool(reference_id),
        )
        used_sources.add(source)
    return dict(sorted(items.items()))


def inspect_image(path: Path) -> tuple[int, int]:
    try:
        with path.open("rb") as file:
            header = file.read(24)
        if header.startswith(PNG_SIGNATURE):
            if len(header) != 24 or header[8:16] != b"\x00\x00\x00\x0dIHDR":
                raise RejectedImage("PNG 缺少有效的尺寸头")
            width, height = struct.unpack(">II", header[16:24])
            if not (0 < width < 2**31 and 0 < height < 2**31):
                raise RejectedImage("PNG 像素尺寸超出有效范围")
            return width, height
        process = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        stream = json.loads(process.stdout)["streams"][0]
        return int(stream["width"]), int(stream["height"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        raise RejectedImage("无法读取图片像素尺寸") from exc


def validate_image(path: Path, min_width: int = MIN_2K_WIDTH) -> tuple[int, int]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size < MIN_BYTES:
        raise RejectedImage("图片缺失或不足 50 KiB")
    width, height = inspect_image(path)
    if not height or not 1.28 <= width / height <= 1.38:
        raise RejectedImage(f"{width}×{height} 画幅错误，本次必须输出 4:3 横版")
    if width < min_width:
        raise RejectedImage(f"{width}×{height} 未达到 2K 像素门槛（宽至少 {min_width}）")
    if width * 3 != height * 4:
        raise RejectedImage(f"{width}×{height} 需要原生精确 4:3 画幅")
    return width, height


def compact_upload_image(source: Path, output: Path) -> None:
    """Re-encode an oversized original at its existing pixel dimensions for Flova."""
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-pix_fmt",
            "yuvj444p",
            str(output),
        ],
        capture_output=True,
        check=True,
        timeout=90,
    )
    if output.stat().st_size >= MAX_IMAGE_UPLOAD_BYTES or inspect_image(output) != inspect_image(source):
        raise Halt("高质量压缩副本仍超出 Flova 输入限制或改变了原始像素尺寸")


def prepare_png(source: Path, output: Path) -> tuple[int, int]:
    size = validate_image(source)
    with source.open("rb") as file:
        native_png = file.read(8) == PNG_SIGNATURE
    destination = ["-f", "null", "-"] if native_png else [str(output)]
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-y",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            *destination,
        ],
        capture_output=True,
        timeout=90,
    )
    if result.returncode:
        raise RejectedImage("无法以原像素尺寸完整解码图片")
    if native_png:
        source.replace(output)
    if validate_image(output) != size:
        raise RejectedImage("PNG 落盘后像素尺寸发生变化")
    return size


def png_model_key(path: Path, project_id: str, resource_id: str) -> str | None:
    """Read the model recorded in a Flova PNG, bound to this exact cloud resource."""
    with path.open("rb") as file:
        if file.read(8) != PNG_SIGNATURE:
            return None
        for header in iter(lambda: file.read(8), b""):
            if len(header) != 8:
                return None
            length, kind = struct.unpack(">I4s", header)
            if kind == b"IEND":
                return None
            if kind != b"iTXt" or length > 128 * 1024:
                file.seek(length + 4, os.SEEK_CUR)
                continue
            fields = file.read(length).split(b"\0", 5)
            file.seek(4, os.SEEK_CUR)
            if len(fields) != 6 or fields[0] != b"XML:com.adobe.xmp" or fields[1:3] != [b"", b""]:
                continue
            if b"<!" in fields[5]:
                continue
            try:
                xml = ElementTree.fromstring(fields[5])
            except ElementTree.ParseError:
                continue
            recipe = xml.find(f".//{FLOVA_XMP}recipeModelKey")
            if recipe is not None and xml.findtext(f".//{FLOVA_XMP}project_id") == project_id:
                if xml.findtext(f".//{FLOVA_XMP}resource_id") == resource_id:
                    return recipe.text
    return None


def current_output(item: Item, row: dict, statuses=REVIEWABLE) -> bool:
    if (
        row.get("status") not in statuses
        or row.get("cache_key") != item.key
        or row.get("model") != MODEL
        or not item.output.is_file()
        or item.output.is_symlink()
    ):
        return False
    try:
        size = validate_image(item.output)
        return (
            size == (row.get("width"), row.get("height"))
            and item.output.stat().st_size == row.get("file_bytes")
            and sha(item.output) == row.get("output_sha256")
        )
    except (OSError, RejectedImage):
        return False


class Manifest:
    def __init__(self, root: Path):
        self.path = root / WORK_DIR / "manifest.json"
        self.data = read_json(self.path, {"projects": {}, "items": {}, "billing": {}})
        self.rows = self.data["items"]

    def save(self) -> None:
        # No await occurs in a state update or save, so coroutine writers cannot interleave.
        atomic_json(self.path, sanitized(self.data))

    def update(self, item: Item, **fields) -> None:
        row = self.rows.setdefault(item.id, {})
        row.update(fields)
        row["updated_at"] = datetime.now(UTC).isoformat()
        self.save()


def data_of(envelope: dict) -> dict:
    data = envelope.get("data")
    return data if isinstance(data, dict) else {}


def ok(envelope: dict) -> bool:
    return envelope.get("code") == 0 and envelope["_exit"] == 0


def pending_actions(envelope: dict) -> list:
    return [
        action
        for action in data_of(envelope).get("pending_actions", [])
        if isinstance(action, dict) and action.get("blocking") is True
    ]


def needs_user(envelope: dict) -> bool:
    code = str(envelope.get("code", "")).lower()
    error = envelope.get("error") or {}
    action = error.get("user_action_required") if isinstance(error, dict) else None
    return bool(pending_actions(envelope)) or code in FLIGHT_ERRORS or action in HUMAN_ACTIONS or action is True


def handle(value) -> str | None:
    return value if isinstance(value, str) and HANDLE.fullmatch(value) else None


def public_project_link(value, project_id: str) -> str | None:
    if not isinstance(value, str):
        return None
    url = urlsplit(value)
    domains = {"flova.ai", "flova.tv", "www.flova.ai", "www.flova.tv", "app.flova.ai", "app.flova.tv"}
    if (
        url.scheme == "https"
        and url.netloc in domains
        and not url.fragment
        and url.path in {"/project", "/project/"}
        and parse_qs(url.query) == {"id": [project_id]}
    ):
        return f"{url.netloc}{url.path}?id={project_id}"
    return None


def resources_in(value):
    if isinstance(value, dict):
        if handle(value.get("resource_id")):
            yield value
        for part in value.values():
            yield from resources_in(part)
    elif isinstance(value, list):
        for part in value:
            yield from resources_in(part)


def reported_models(value):
    if isinstance(value, dict):
        for key, part in value.items():
            snake_key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()
            if snake_key in MODEL_FIELDS and isinstance(part, str):
                yield part
            elif isinstance(part, (dict, list)):
                yield from reported_models(part)
    elif isinstance(value, list):
        for part in value:
            yield from reported_models(part)


def verify_model(*records: dict) -> bool | None:
    names = []
    for value in reported_models(list(records)):
        normalized = re.sub(r"[\s_.-]+", "", value).lower()
        if "seedream" in normalized or "banana" in normalized or "gptimage" in normalized or "midjourney" in normalized:
            names.append(normalized)
    return all(re.search(r"seedream55(?:$|[a-z]|\d{6,8}$)", name) for name in names) if names else None


def assistant_note(data: dict) -> str:
    messages = []
    for message in data.get("assistant_messages") or []:
        for content in message.get("contents") or []:
            if content.get("type") == "text" and isinstance(content.get("text"), str):
                messages.append(content["text"])
    return safe_text("\n".join(messages))[:1200]


def artifact_https(value: dict) -> str | None:
    for key in ("resource_url", "download_url", "url"):
        candidate = value.get(key)
        if isinstance(candidate, str):
            url = urlsplit(candidate)
            if url.scheme == "https" and url.hostname and not url.username and not url.password:
                return candidate
    for part in value.values():
        if isinstance(part, dict) and (url := artifact_https(part)):
            return url
    return None


class Flova:
    def __init__(self, binary: str):
        self.binary = binary
        self.provider = FlovaCLIProvider(binary=binary)
        self.uploads: dict[str, dict] = {}

    async def command(
        self,
        *args: str,
        timeout: int = 60,
        attachment: dict | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> dict:
        pipe = os.pipe() if attachment is not None else ()
        if pipe:
            args = (*args, "--file-from", f"/dev/fd/{pipe[0]}")
        try:
            process = await asyncio.create_subprocess_exec(
                self.binary, *args, pass_fds=pipe[:1], stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except BaseException:
            for fd in pipe:
                os.close(fd)
            raise
        if pipe:
            os.close(pipe[0])

        async def write_attachment() -> None:
            if pipe:

                def send() -> None:
                    try:
                        with os.fdopen(pipe[1], "wb") as file:
                            file.write(json.dumps(attachment, ensure_ascii=False).encode())
                    except BrokenPipeError:
                        pass

                await asyncio.to_thread(send)

        async def stderr() -> None:
            async for line in process.stderr:
                if progress:
                    progress(line.decode(errors="replace"))

        try:
            async with asyncio.timeout(timeout):
                stdout, _, _ = await asyncio.gather(process.stdout.read(), stderr(), write_attachment())
                await process.wait()
            envelope = parse_flova_envelope(stdout.decode(errors="replace"))
            envelope["_exit"] = process.returncode
            return envelope
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise

    async def read(self, *args: str, **kwargs) -> dict:
        envelope = await self.command(*args, **kwargs)
        if needs_user(envelope):
            raise Halt(str(CliError(" ".join(args[:2]), envelope)))
        if not ok(envelope):
            raise CliError(" ".join(args[:2]), envelope)
        return data_of(envelope)

    async def balance(self) -> Decimal:
        account = await self.read("account", "user")
        try:
            value = Decimal(str(account["credits_balance"]))
        except (InvalidOperation, KeyError) as exc:
            raise Halt("Flova 未返回可核算的积分余额") from exc
        if not value.is_finite() or value < 0:
            raise Halt("Flova 返回了无效积分余额")
        return value

    async def require_model(self) -> None:
        description = await self.read("model", "describe", MODEL_KEY, "--media-type", "image")
        for model in description.get("models", []):
            if model.get("model_key") != MODEL_KEY or model.get("available") is not True:
                continue
            for capability in model.get("capabilities", []):
                parameters = capability.get("parameters", {})
                if (
                    capability.get("capability") == "ImageToImage"
                    and "4:3" in parameters.get("aspect_ratios", [])
                    and "2K" in parameters.get("resolutions", [])
                ):
                    return
        raise Halt("该 Flova 账号未开放 Seedream 5.5 的 4:3 2K 图生图能力")

    async def upload(self, item: Item) -> dict:
        if item.source_digest not in self.uploads:
            with tempfile.TemporaryDirectory(prefix="showcase-flova-upload-") as temporary:
                upload_path = item.source
                if item.source.stat().st_size >= MAX_IMAGE_UPLOAD_BYTES:
                    upload_path = Path(temporary) / f"{item.id}.jpg"
                    await asyncio.to_thread(compact_upload_image, item.source, upload_path)
                result = await self.command("upload", str(upload_path), "--timeout", "600", timeout=630)
            if needs_user(result):
                raise Halt(str(CliError("upload", result)))
            if not ok(result):
                raise CliError("upload", result)
            # --file-from consumes file_url on this CLI. Keep the upload envelope in memory.
            self.uploads[item.source_digest] = {
                key: result[key] for key in ("code", "message", "data") if key in result
            }
        return self.uploads[item.source_digest]

    async def download(self, url: str, path: Path) -> None:
        await self.provider.download_url_to_path(url, path)


async def review_image(source: Path, output: Path) -> dict:
    prompt = (
        "仅作只读图片对比分析，不执行任何 shell 命令，不写文件。"
        f"原图位于 {source}，清洗结果位于 {output}。"
        "检查去字幕水印、贴纸特效、原有主货品是否保留、扩图自然度及几何有无拉伸。"
        "原图出现‘锦蝉珠宝’的地方应改为‘拾花集珠宝’。正确的新品牌字样可以保留，"
        "不能将其判为残留文字。原图没有旧品牌处不新增品牌。旧字和旧蝴蝶标识不得残留。"
        "少量新增货品可以接受，仍需检查是否替换或遮挡了原有主货品。"
        "证书保留空白纸轮廓，分屏图应去除拼缝，将原有主要货品重排为同框。"
        "对无法看清或无法读取的画面返回 uncertain。"
    )
    process = await asyncio.create_subprocess_exec(
        "agy",
        "--mode",
        "plan",
        "-p",
        prompt,
        "--model",
        "gemini-4-neon-medium",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(QA_SCHEMA),
        "--print-timeout",
        "300s",
        "--disable-slash-commands",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 315)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    envelope = json.loads(stdout)
    result = envelope.get("structured_output")
    if process.returncode != 0 or envelope.get("denied_actions") != [] or not result:
        raise ValueError("agy 质检未通过执行契约")
    validate(result, QA_SCHEMA)
    if result["verdict"] == "pass" and (
        any(result[flag] for flag in FLAGS) or not result["subject_preserved"] or result["blocking_issues"]
    ):
        result["verdict"] = "fail"
    return sanitized(result)


class Batch:
    def __init__(self, root: Path, manifest: Manifest, flova: Flova, *, qa: bool = False):
        self.root = root
        self.manifest = manifest
        self.flova = flova
        self.qa = qa
        self.stop = asyncio.Event()
        self.counts: Counter = Counter()

    async def project(self, shard: str) -> dict:
        projects = self.manifest.data["projects"]
        if shard not in projects:
            name = "Pilot6" if shard == "pilot" else shard
            result = await self.flova.read(
                "project",
                "create",
                "--name",
                f"FVideo-货品图4x3清洗-{name}",
                "--description",
                "逐张清洗翡翠货品实拍及自然横向扩图，使用 Seedream 5.5",
            )
            project_id = handle(result.get("project_id"))
            if not project_id:
                raise Halt("项目创建回复缺少 project_id")
            projects[shard] = {
                "project_id": project_id,
                "project_link": public_project_link(
                    result.get("project_url"),
                    project_id,
                ),
            }
            self.manifest.save()
        return projects[shard]

    async def finish(self, item: Item, result: dict) -> None:
        row = self.manifest.rows[item.id]
        data = data_of(result)
        stream_id = handle(data.get("stream_chat_id"))
        if stream_id and stream_id != row.get("stream_chat_id"):
            if row.get("stream_chat_id"):
                raise Halt(f"{item.id} 返回的 run 标识与本轮不一致")
            self.manifest.update(item, stream_chat_id=stream_id)
        if needs_user(result):
            actions = pending_actions(result)
            self.manifest.update(
                item, status="waiting_user", pending_actions=actions, error=str(CliError("run", result))
            )
            print(f"{item.id} 等待人工操作 {json.dumps(sanitized(actions), ensure_ascii=False)}", flush=True)
            raise Halt(f"{item.id} Flova 要求人工操作")
        if data.get("terminal") is not True:
            raise Halt(f"{item.id} 尚无确定终态，保留原 run 以便恢复")
        note = assistant_note(data)
        self.manifest.update(item, model_note=note)
        if not ok(result) or data.get("status") != "completed":
            self.manifest.update(item, status="retryable", error=str(CliError("run", result)))
            raise RejectedImage("Flova 已结束本轮并返回失败")

        existing = set(row["existing_resources"])
        artifacts = FlovaCLIProvider._collect_artifacts(data)
        if any(
            artifact.get("media_type") in {"video", "audio", "music"}
            and handle(artifact.get("resource_id"))
            and artifact["resource_id"] not in existing
            for artifact in artifacts
        ):
            self.manifest.update(item, status="escalated", error="Flova 返回了超出静态图范围的媒体")
            raise Halt(f"{item.id} 生成结果含有非图片媒体")
        found = {
            artifact["resource_id"]: artifact
            for artifact in artifacts
            if handle(artifact.get("resource_id"))
            and artifact["resource_id"] not in existing
            and artifact.get("media_type") == "image"
            and artifact.get("status") == "success"
        }
        if not found:
            self.manifest.update(item, status="escalated", error="终态没有可归属的新增图片，模型无法核实")
            raise Halt(f"{item.id} 未返回新增图片。{note or 'Flova 未说明实际使用的模型。'}")
        self.manifest.update(item, status="recover_artifacts", candidate_ids=list(found), pending_actions=[])
        if len(found) > 1:
            print(f"{item.id} 本轮返回 {len(found)} 张候选图，按返回顺序从后向前验证", flush=True)
        await self.fetch_artifacts(item, found)

    async def fetch_artifacts(self, item: Item, artifacts: dict) -> None:
        row = self.manifest.rows[item.id]
        candidate_ids = row["candidate_ids"]
        verified = False
        rejection = ""
        for resource_id in reversed(candidate_ids):
            artifact = artifacts.get(resource_id, {})
            detail = {}
            url = artifact_https(artifact)
            if not url or not verify_model(artifact):
                detail = await self.flova.read("resource", "info", row["project_id"], resource_id)
                url = artifact_https(detail) or url
            reported_model = verify_model(artifact, detail)
            if reported_model is False:
                continue
            if not url:
                raise Halt(f"{item.id} 的已验证产物缺少下载地址，请恢复本轮产物")
            with tempfile.TemporaryDirectory(dir=self.manifest.path.parent) as directory:
                raw = Path(directory) / "download"
                ready = Path(directory) / "cleaned.png"
                await self.flova.download(url, raw)
                xmp_model = png_model_key(raw, row["project_id"], resource_id)
                if (xmp_model and xmp_model != MODEL_KEY) or (not reported_model and xmp_model != MODEL_KEY):
                    continue
                verified = True
                try:
                    width, height = await asyncio.to_thread(prepare_png, raw, ready)
                except RejectedImage as exc:
                    rejection = str(exc)
                    continue
                qa = None
                status = "done"
                if self.qa:
                    try:
                        qa = await review_image(item.source, ready)
                    except (OSError, ValueError, TimeoutError, ValidationError):
                        status = "needs_review"
                    if qa and qa["verdict"] == "uncertain":
                        status = "needs_review"
                    if qa and qa["verdict"] == "fail":
                        hint = "。".join([*qa["blocking_issues"], qa["recommended_fix_hint"]]).strip("。")
                        self.manifest.update(
                            item,
                            qa_result=qa,
                            qa_retried=True,
                            status="retryable",
                            error=hint[:280] or "独立审图未通过",
                        )
                        raise RejectedImage(hint[:280] or "独立审图未通过")
                item.output.parent.mkdir(parents=True, exist_ok=True)
                digest = sha(ready)
                num_bytes = ready.stat().st_size
                os.replace(ready, item.output)
                self.manifest.update(
                    item,
                    status=status,
                    model=MODEL,
                    model_evidence="flova_png_xmp" if xmp_model == MODEL_KEY else "flova_resource_metadata",
                    resource_id=resource_id,
                    output_path=str(item.output.relative_to(self.root)),
                    width=width,
                    height=height,
                    aspect_ratio="4:3",
                    file_bytes=num_bytes,
                    output_sha256=digest,
                    qa_result=qa,
                    error="独立质检需人工核实" if status == "needs_review" else "",
                )
                self.counts[status] += 1
                print(
                    f"{item.id} {status} · {MODEL} · {width}×{height} · {item.output.relative_to(self.root)}",
                    flush=True,
                )
                return
        if not verified:
            error = "Flova 产物元数据无法证实实际使用 Seedream 5.5"
            self.manifest.update(item, status="escalated", error=error)
            raise Halt(f"{item.id} {error}。{row.get('model_note') or ''}")
        self.manifest.update(item, status="retryable", error=rejection)
        raise RejectedImage(rejection)

    async def recover(self, item: Item) -> None:
        row = self.manifest.rows[item.id]
        if row["status"] == "recover_artifacts":
            await self.fetch_artifacts(item, {})
            return
        project_id = row["project_id"]
        stream_id = row.get("stream_chat_id")
        result = (
            await self.flova.command("run", "status", project_id, "--stream-chat-id", stream_id)
            if stream_id
            else await self.flova.command("run", "current", project_id)
        )
        data = data_of(result)
        recovered_id = handle(data.get("stream_chat_id"))
        if not stream_id:
            if not recovered_id or recovered_id == row.get("prior_stream_id"):
                raise Halt(f"{item.id} 无法把最近的 Flova run 安全归到本轮")
            stream_id = recovered_id
            self.manifest.update(item, stream_chat_id=stream_id)
        elif recovered_id and recovered_id != stream_id:
            raise Halt(f"{item.id} 的 Flova 恢复标识与本轮不一致")
        if needs_user(result):
            await self.finish(item, result)
        if data.get("terminal") is not True:
            raise Halt(f"{item.id} 原 run 仍在进行或未能读取终态，后续可继续恢复")
        final = await self.flova.command("run", "result", project_id, "--stream-chat-id", stream_id)
        await self.finish(item, final)

    async def submit(self, item: Item, shard: str) -> None:
        row = self.manifest.rows.get(item.id, {})
        project = await self.project(shard)
        project_id = project["project_id"]
        inventory = await self.flova.read("project", "resources", project_id, "--types", "image,video,audio,music")
        existing = sorted({entry["resource_id"] for entry in resources_in(inventory)})
        current = await self.flova.command("run", "current", project_id)
        current_data = data_of(current)
        if needs_user(current):
            raise Halt(f"{item.id} 项目当前存在需人工处理的 Flova 操作")
        if ok(current) and current_data.get("terminal") is not True:
            raise Halt(f"{item.id} 所属项目已有在途 run")
        if not ok(current) and current.get("code") != "no_active_run":
            raise Halt(f"{item.id} 无法核实项目是否有在途 run（{CliError('run current', current)}）")
        uploaded = await self.flova.upload(item)
        if sha(item.source) != item.source_digest:
            raise Halt(f"{item.id} 原图已变化，请重新加载清单")
        if self.stop.is_set():
            return

        correction = (
            f"\n【纠偏】保持单张 4:3 横版 2K，修正上一轮问题：{row['error'][:280]}。" if row.get("error") else ""
        )
        self.manifest.update(
            item,
            status="running",
            attempts=row.get("attempts", 0) + 1,
            cache_key=item.key,
            source_image=str(item.source.relative_to(self.root)),
            output_path=str(item.output.relative_to(self.root)),
            project_id=project_id,
            project_link=project["project_link"],
            stream_chat_id=None,
            prior_stream_id=handle(current_data.get("stream_chat_id")),
            existing_resources=existing,
            qa_result=None,
            error="",
        )

        def progress(line: str) -> None:
            stream = STREAM.search(line)
            if stream and not self.manifest.rows[item.id].get("stream_chat_id"):
                self.manifest.update(item, stream_chat_id=stream[1])
                print(f"{item.id} Flova 已受理", flush=True)

        print(f"{item.id} 提交第 {self.manifest.rows[item.id]['attempts']} 次生成", flush=True)
        self.counts["submitted"] += 1
        reply = await self.flova.command(
            "run",
            project_id,
            "--content",
            item.prompt + correction,
            "--no-progress-previews",
            "--timeout",
            "600",
            timeout=635,
            progress=progress,
            attachment=uploaded,
        )
        await self.finish(item, reply)

    async def process(self, item: Item, shard: str, *, force: bool = False, recover_only: bool = False) -> None:
        row = self.manifest.rows.get(item.id, {})
        if row.get("status") in ACTIVE:
            if row.get("cache_key") != item.key:
                raise Halt(f"{item.id} 原图或提示词已变，需先处理旧 run")
            try:
                await self.recover(item)
                return
            except RejectedImage:
                if recover_only:
                    return
        if recover_only:
            return
        if not force and current_output(item, row):
            self.counts["skipped_cache"] += 1
            return
        if not force and row.get("cache_key") == item.key and row.get("status") == "escalated":
            self.counts["escalated"] += 1
            raise NeedsImageReview(f"{item.id} 等待人工复核：{row.get('error') or '请查看运行记录'}")
        if not force and row.get("cache_key") == item.key and row.get("status") in REVIEWABLE:
            raise Halt(f"{item.id} 已达到人工检查点，重生成需明确指定 --force-rerun")
        if force or row.get("cache_key") != item.key:
            self.manifest.update(
                item,
                status="queued",
                attempts=0,
                cache_key=item.key,
                error="",
                qa_retried=False,
                output_sha256=None,
            )
            row = self.manifest.rows[item.id]
        while not self.stop.is_set() and row.get("attempts", 0) < MAX_ATTEMPTS:
            try:
                await self.submit(item, shard)
                return
            except RejectedImage as exc:
                self.manifest.update(item, status="retryable", error=str(exc))
        if not self.stop.is_set():
            self.manifest.update(item, status="escalated")
            self.counts["escalated"] += 1
            raise NeedsImageReview(f"{item.id} 已两次失败：{row.get('error', '请查看运行记录')}")

    async def run(
        self, batches: dict[str, list[Item]], workers: int, *, force: bool = False, recover_only: bool = False
    ) -> list[str]:
        slots = asyncio.Semaphore(workers)
        errors = []

        async def run_shard(shard: str, items: list[Item]) -> None:
            async with slots:
                for item in items:
                    if self.stop.is_set():
                        return
                    try:
                        await self.process(item, shard, force=force, recover_only=recover_only)
                    except NeedsImageReview as exc:
                        message = safe_text(str(exc))
                        errors.append(message)
                        print(message, flush=True)
                    except (Halt, CliError, OSError, TimeoutError, httpx.HTTPError, subprocess.SubprocessError) as exc:
                        self.stop.set()
                        row = self.manifest.rows.get(item.id, {})
                        message = safe_text(str(exc)) if isinstance(exc, (Halt, CliError)) else type(exc).__name__
                        self.manifest.update(item, error=message)
                        if row.get("status") == "waiting_user":
                            self.counts["waiting_user"] += 1
                        errors.append(f"{item.id} · {message}")

        await asyncio.gather(*(run_shard(shard, items) for shard, items in batches.items()))
        return errors


def sync_prompts(root: Path, items: dict[str, Item], manifest: Manifest) -> int:
    path = root / PROMPTS_FILE
    library = read_json(path, {})
    decisions = read_json(root / WORK_DIR / "review_decisions.json", {})
    approved = 0
    approved_supplements = []
    supplement_rows = read_json(root / SUPPLEMENT_FILE, {}).get("prompts", [])
    for row in [*library["prompts"], *supplement_rows]:
        item = items[row["id"]]
        output = manifest.rows.get(item.id, {})
        decision = decisions.get(item.id, {})
        if (
            decision.get("status") != "PASS"
            or decision.get("output_sha256") != output.get("output_sha256")
            or not current_output(item, output)
        ):
            row.pop("cleaned_4x3_image", None)
            row.pop("cleaned_4x3_size", None)
            continue
        row["cleaned_4x3_image"] = str(item.output.relative_to(root))
        row["cleaned_4x3_size"] = f"{output['width']}x{output['height']}"
        if item.source.parent == root / SUPPLEMENT_DIR:
            approved_supplements.append(row)
        approved += 1
    if supplement_rows:
        library["supplemental_cleaned_4x3"] = approved_supplements
    library["cleaned_4x3_images_dir"] = str(OUTPUT_DIR)
    library["cleaned_4x3_count"] = approved
    atomic_json(path, library)
    return approved


def select_items(args: argparse.Namespace, items: dict[str, Item]) -> list[Item]:
    if args.mode == "all":
        return list(items.values())
    if args.mode == "pilot":
        return [items[id_] for id_ in DEFAULT_PILOT_IDS]
    ids = list(dict.fromkeys(part.strip() for part in (args.ids or "").split(",") if part.strip()))
    if not ids or any(id_ not in items for id_ in ids):
        raise Halt("--ids 需要有效的 ps_NNN 编号，以逗号分隔")
    return [items[id_] for id_ in ids]


def verified_pilot(items: dict[str, Item], manifest: Manifest) -> dict[str, str]:
    return {
        id_: manifest.rows[id_]["output_sha256"]
        for id_ in DEFAULT_PILOT_IDS
        if current_output(items[id_], manifest.rows.get(id_, {}))
    }


def group_items(selected: list[Item], mode: str) -> dict[str, list[Item]]:
    batches = defaultdict(list)
    for item in selected:
        shard = "pilot" if item.id in DEFAULT_PILOT_IDS and mode != "all" else item.shard
        batches[shard].append(item)
    return batches


def check_paths(root: Path) -> None:
    for folder in (OUTPUT_DIR, WORK_DIR, SUPPLEMENT_DIR):
        path = root / folder
        if path.resolve() != path:
            raise Halt(f"{folder} 必须为工作区内的实际目录")
        ignored = subprocess.run(
            ["git", "check-ignore", "--quiet", "--", str(folder / "flova-output-probe")],
            cwd=root,
        ).returncode
        if ignored != 0:
            raise Halt(f"{folder} 须先加入 Git 忽略规则")
        tracked = subprocess.check_output(["git", "ls-files", "--", str(folder)], cwd=root)
        if tracked:
            raise Halt(f"{folder} 中已有进入 Git 索引的文件")


async def execute(args: argparse.Namespace, items: dict[str, Item], root: Path, manifest: Manifest) -> int:
    selected = [] if args.recover_only else select_items(args, items)
    pilots = verified_pilot(items, manifest)
    if not args.recover_only and any(item.id not in DEFAULT_PILOT_IDS for item in selected):
        if args.approve_pilot and len(pilots) == len(DEFAULT_PILOT_IDS):
            manifest.data["pilot_approval"] = pilots
            manifest.save()
        if not pilots or manifest.data.get("pilot_approval") != pilots:
            raise Halt("全量与非试点生成须先验收六张试点并明确使用 --approve-pilot")
    if not args.recover_only and any(item.id != "ps_001" for item in selected) and "ps_001" not in pilots:
        raise Halt("先单独运行 --mode ids --ids ps_001，以核对 Seedream 5.5 产物和画幅")

    binary = resolve_flova_binary(str(Path.home() / ".local/bin/flova"))
    if not binary or not (await asyncio.to_thread(check_flova_auth, binary)).get("logged_in"):
        raise Halt("官方 Flova CLI 未就绪或账号未登录")
    flova = Flova(binary)
    batch = Batch(root, manifest, flova, qa=args.enable_vlm_qa)
    before = await flova.balance()
    billing = manifest.data["billing"]
    if not args.recover_only and not pilots and {item.id for item in selected} == {"ps_001"}:
        billing.setdefault("pilot_credits_before", str(before))
    billing["credits_before"] = str(before)
    manifest.save()
    print(f"本轮积分余额 {before:g}", flush=True)
    started = time.monotonic()
    active = defaultdict(list)
    for item in items.values():
        row = manifest.rows.get(item.id, {})
        if row.get("status") in ACTIVE:
            active[row["project_id"]].append(item)
    errors = await batch.run(active, 1, recover_only=True)
    if not args.recover_only and not errors:
        remaining = sum(not current_output(item, manifest.rows.get(item.id, {})) for item in selected)
        if remaining or args.force_rerun:
            await flova.require_model()
        if before <= 0 and remaining:
            raise Halt("Flova 积分余额为零")
        if remaining and "pilot_unit_cost" in billing and any(item.id not in DEFAULT_PILOT_IDS for item in selected):
            cost = Decimal(billing["pilot_unit_cost"]) * remaining * Decimal("1.15")
            if cost > before:
                raise Halt(f"剩余 {remaining} 张预计需 {cost:.2f} 积分（含 15% 余量），余额 {before:g}")
        errors = await batch.run(group_items(selected, args.mode), args.workers, force=args.force_rerun)
    after = await flova.balance()
    billing["credits_after"] = str(after)
    billing["last_run_delta"] = str(before - after)
    pilots = verified_pilot(items, manifest)
    pilot_before = billing.get("pilot_credits_before")
    if pilots and pilot_before is not None and set(item.id for item in selected) <= set(DEFAULT_PILOT_IDS):
        unit = (Decimal(pilot_before) - after) / len(pilots)
        pilot_spend_changed = before != after and batch.counts["submitted"] > 0
        if unit >= 0 and ("pilot_unit_cost" not in billing or pilot_spend_changed):
            billing["pilot_credits_after"] = str(after)
            billing["pilot_completed"] = len(pilots)
            billing["pilot_observed_unit_cost"] = str(unit)
            if len(pilots) == len(DEFAULT_PILOT_IDS):
                billing["pilot_unit_cost"] = str(unit)
            remaining_cost = unit * (len(items) - len(pilots)) * Decimal("1.15")
            coverage = "足够" if after >= remaining_cost else "不足"
            print(
                f"试点 {len(pilots)}/6 · 实测 {unit:.2f} 积分/张 · "
                f"170 张基准 {unit * len(items):.2f} · 含 15% 余量 {unit * len(items) * Decimal('1.15'):.2f} · "
                f"余下 {len(items) - len(pilots)} 张含余量 {remaining_cost:.2f} · 余额 {coverage}",
                flush=True,
            )
    manifest.save()
    counts = {key: batch.counts[key] for key in ("done", "skipped_cache", "escalated", "waiting_user", "needs_review")}
    counts["qa_retried"] = sum(bool(manifest.rows.get(item.id, {}).get("qa_retried")) for item in selected)
    print(f"本轮 {time.monotonic() - started:.1f}s · 积分 {before:g} → {after:g} · 差额 {before - after:g} · {counts}")
    for shard, project in manifest.data["projects"].items():
        if project.get("project_link"):
            print(f"{shard} Flova 项目 https://{project['project_link']}")
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("pilot", "all", "ids"), default="pilot")
    parser.add_argument("--ids")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--enable-vlm-qa", action="store_true")
    parser.add_argument("--force-rerun", action="store_true")
    parser.add_argument("--recover-only", action="store_true")
    parser.add_argument("--approve-pilot", action="store_true", help="在收到六张试点的明确验收确认后开启全量")
    parser.add_argument("--sync-prompts-json", action="store_true", help="仅同步人工 PASS 且文件指纹匹配的图")
    args = parser.parse_args()
    if args.ids and args.mode != "ids":
        parser.error("--ids 只用于 --mode ids")
    if args.force_rerun and args.mode != "ids":
        parser.error("--force-rerun 只用于 --mode ids")
    if sum((args.dry_run, args.recover_only, args.sync_prompts_json)) > 1:
        parser.error("--dry-run、--recover-only 和 --sync-prompts-json 互斥")
    args.workers = args.workers or (2 if args.mode == "all" else 1)
    try:
        check_paths(ROOT)
        items = load_items(ROOT)
        if args.dry_run:
            selected = select_items(args, items)
            batches = group_items(selected, args.mode)
            for shard, members in batches.items():
                for item in members:
                    print(f"{shard} {item.id} prompt_chars={len(item.prompt)} sha256={item.key}")
            print(f"Dry-run · {len(selected)} 张 · {len(batches)} 个项目 · 0 次 Flova 调用")
            return 0
        with run_lock(ROOT / WORK_DIR / "batch.lock"):
            manifest = Manifest(ROOT)
            if args.sync_prompts_json:
                print(f"同步 {sync_prompts(ROOT, items, manifest)} 张人工通过的清洗图")
                return 0
            return asyncio.run(execute(args, items, ROOT, manifest))
    except (Halt, CliError, KeyError, TypeError, ValueError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
        print(f"暂停 · {safe_text(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
