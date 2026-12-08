"""花花衣柜的视觉评分、缓存与视频调用门禁。"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from jsonschema import validate

from transports.cli_runner import resolve_cli_binary

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REVIEWER_MODEL = "gemini-4-neon-medium"
RUBRIC_VERSION = 1
BLOCK_SCORE = 60
RECOMMEND_SCORE = 80
REVIEW_BATCH_SIZE = 4
logger = logging.getLogger(__name__)

_SCORE = {"type": "integer", "minimum": 0, "maximum": 100}
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ratings"],
    "properties": {
        "ratings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "faceRestoration", "outfitFit", "note"],
                "properties": {
                    "id": {"type": "string"},
                    "faceRestoration": {"anyOf": [_SCORE, {"type": "null"}]},
                    "outfitFit": {"anyOf": [_SCORE, {"type": "null"}]},
                    "note": {"type": "string"},
                },
            },
        },
    },
}


def quality_path(root: Path = PROJECT_ROOT) -> Path:
    return root / "workspace" / "fvideo_app" / "wardrobe_quality.json"


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _absolute(root: Path, raw: str) -> Path:
    return (root / raw).resolve()


def recommendation_weight(rating: dict[str, Any] | None) -> int:
    """Normal candidates get three turns for every lower-priority turn."""
    rating = rating or {}
    scores = [rating.get(key) for key in ("faceRestoration", "outfitFit")]
    valid = [score for score in scores if type(score) is int and 0 <= score <= 100]
    if valid and min(valid) < BLOCK_SCORE:
        return 0
    if len(valid) == 2 and min(valid) >= RECOMMEND_SCORE:
        return 3
    return 1


def load_ratings(root: Path = PROJECT_ROOT) -> dict[str, dict[str, Any]]:
    return _load(quality_path(root))


def rating_for_path(
    path: str | Path, ratings: dict[str, dict[str, Any]], *, root: Path = PROJECT_ROOT,
) -> dict[str, Any] | None:
    if not path:
        return None
    resolved = _absolute(root, str(path))
    rating = ratings.get(str(resolved))
    if not rating:
        return None
    try:
        if rating.get("imageSignature") == _signature(resolved):
            return rating
    except OSError:
        pass
    return None


def allowed_protagonist(path: str, ratings: dict[str, dict[str, Any]]) -> bool:
    return bool(path) and recommendation_weight(rating_for_path(path, ratings)) > 0


@dataclass(frozen=True)
class ReviewItem:
    id: str
    image: Path
    garment: Path | None = None
    description: str = ""


def read_wardrobe_review_items(root: Path = PROJECT_ROOT) -> tuple[Path, list[ReviewItem]]:
    data = _load(root / "assets_library" / "wardrobe.json") or _load(quality_path(root).with_name("wardrobe.json"))
    base = _absolute(root, str(data.get("basePortraitPath") or "assets_library/refs/wardrobe_base.png"))
    items = []
    for row in data.get("outfits", []):
        if not row.get("path") or not row.get("id"):
            continue
        image = _absolute(root, row["path"])
        garment = _absolute(root, row["sourceGarmentPath"]) if row.get("sourceGarmentPath") else None
        if image.is_file():
            items.append(ReviewItem(row["id"], image, garment if garment and garment.is_file() else None,
                                    str(row.get("sourceDesc") or row.get("name") or "")))
    return base, items


def _fingerprint(base_sha: str, item: ReviewItem) -> tuple[str, str]:
    signature = _signature(item.image)
    raw = [RUBRIC_VERSION, REVIEWER_MODEL, base_sha, _sha(item.image),
           _sha(item.garment) if item.garment else "", item.description]
    key = hashlib.sha256(json.dumps(raw, ensure_ascii=False).encode()).hexdigest()
    return key, signature


async def _review(base: Path, items: list[ReviewItem], root: Path) -> list[dict[str, Any]]:
    binary = resolve_cli_binary("agy")
    if not binary:
        raise RuntimeError("未找到 agy CLI")
    references = [
        {"id": str(index), "角色图": str(item.image), "服装参考": str(item.garment) if item.garment else None,
         "服装文字描述": item.description[:800]}
        for index, item in enumerate(items, 1)
    ]
    prompt = (
        "只读看图质检。用图像查看工具实际打开下面的文件，不执行任何 shell 命令，不写文件。"
        f"花花基准图：{base}。按编号分别审查：{json.dumps(references, ensure_ascii=False)}。"
        "每项使用0至100整数，90以上指高度一致且细节可靠，80至89指整体准确无明显问题，"
        "60至79指可用但有明显偏差，59及以下指明显不同人、不可用的服装或严重失真。"
        "脸还原度 faceRestoration 只对照基准脸，查眼眉、鼻唇、脸廓比例、妆容、正侧视一致性；不用衣服和背景判定脸。"
        "服装适配度 outfitFit 查真实上身剪裁与比例、衣领袖型颜色、层次与材质、正侧背一致、是否有穿模或多余结构；"
        "有原服装图时同时核对服装图，无服装图时参考服装文字及实际穿着合理性，不能因为无原图扣分。"
        "某项看不清或未能打开所需图像则只把该项返回 null；明确错脸、缺失五官或衣服变形应评分低于60。"
        "note只写一条画面证据和主要扣分点。使用给定 id，每张角色图一项。"
    )
    process = await asyncio.create_subprocess_exec(
        binary, "--mode", "plan", "-p", prompt, "--model", REVIEWER_MODEL, "--output-format", "json",
        "--json-schema", json.dumps(REVIEW_SCHEMA), "--print-timeout", "300s", "--disable-slash-commands",
        cwd=root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 315)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    envelope = json.loads(stdout)
    # agy omits the array when no tool action was rejected.
    result = envelope.get("structured_output")
    if process.returncode != 0 or envelope.get("denied_actions", []) != [] or not result:
        raise ValueError("agy 未返回通过校验的评分")
    validate(result, REVIEW_SCHEMA)
    rows = result["ratings"]
    by_id = {row["id"]: row for row in rows}
    ids = [entry["id"] for entry in references]
    if len(rows) != len(ids) or set(by_id) != set(ids):
        raise ValueError("评分结果与送审图片编号不一致")
    return [by_id[id_] for id_ in ids]


def _save_ratings(root: Path, ratings: dict[str, dict[str, Any]]) -> None:
    path = quality_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stored = _load(path)
        stored.update(ratings)
        with NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            json.dump(stored, tmp, ensure_ascii=False, indent=2)
        try:
            tmp_path.replace(path)
        finally:
            tmp_path.unlink(missing_ok=True)


async def review_wardrobe_items(
    root: Path, base: Path, items: list[ReviewItem], *, refresh: bool = False,
) -> int:
    """Assess a bounded set. Failed/uncertain observations never create a synthetic score."""
    if not items:
        return 0
    base_sha = await asyncio.to_thread(_sha, base)
    stored = load_ratings(root)
    pending = []
    for item in items:
        key, signature = await asyncio.to_thread(_fingerprint, base_sha, item)
        cached = stored.get(str(item.image), {})
        has_scores = all(cached.get(field) is not None for field in ("faceRestoration", "outfitFit"))
        if not refresh and has_scores and cached.get("cacheKey") == key and cached.get("imageSignature") == signature:
            continue
        pending.append((item, key, signature))
    if not pending:
        return 0
    reviews = await _review(base, [row[0] for row in pending], root)
    if await asyncio.to_thread(_sha, base) != base_sha:
        raise ValueError("花花基准图在评分期间变化")
    updates = {}
    for (item, key, signature), row in zip(pending, reviews, strict=True):
        if (key, signature) != await asyncio.to_thread(_fingerprint, base_sha, item):
            continue
        values = {field: row[field] for field in ("faceRestoration", "outfitFit") if row[field] is not None}
        if not values:
            continue
        # Preserve a prior valid dimension for the same input if the new review is incomplete.
        previous = stored.get(str(item.image), {})
        if previous.get("cacheKey") == key:
            values = {**{k: v for k, v in previous.items() if k in ("faceRestoration", "outfitFit")}, **values}
        updates[str(item.image)] = {**values, "note": row["note"][:350], "cacheKey": key, "imageSignature": signature}
    if updates:
        await asyncio.to_thread(_save_ratings, root, updates)
    return len(updates)


async def rate_current_wardrobe(root: Path, *, outfit_id: str | None = None) -> tuple[int, int]:
    base, items = read_wardrobe_review_items(root)
    selected = [item for item in items if outfit_id is None or item.id == outfit_id]
    if not base.is_file() or not selected:
        raise ValueError("缺少花花基准图或待评分的角色图")
    capacity = asyncio.Semaphore(3)

    async def score(group: list[ReviewItem]) -> tuple[int, int]:
        async with capacity:
            try:
                return await review_wardrobe_items(root, base, group, refresh=outfit_id is not None), 0
            except Exception as exc:
                logger.warning("衣柜评分失败: %s", type(exc).__name__)
                return 0, len(group)

    results = await asyncio.gather(*(
        score(selected[offset:offset + REVIEW_BATCH_SIZE])
        for offset in range(0, len(selected), REVIEW_BATCH_SIZE)
    ))
    return sum(result[0] for result in results), sum(result[1] for result in results)
