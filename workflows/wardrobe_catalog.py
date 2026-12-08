"""Local wardrobe item catalog. Finished character images live in wardrobe.json."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

CATEGORY_LABELS = {
    "garments": "服装",
    "hairstyles": "发型",
    "jewelry": "首饰",
    "watches": "手表",
    "shoes": "鞋子",
}
WARDROBE_ITEM_CATEGORIES = tuple(CATEGORY_LABELS)
_PREFIXES = {"garments": "grm", "hairstyles": "hair", "jewelry": "jwl", "watches": "watch", "shoes": "shoe"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff"}


def category_directory(root: Path, category: str) -> Path:
    if category not in CATEGORY_LABELS:
        raise ValueError(f"无效的衣柜单品分类：{category}")
    assets = root / "assets_library"
    return assets / "garments" if category == "garments" else assets / "wardrobe_items" / category


def _catalog_paths(root: Path) -> tuple[Path, Path]:
    return (
        root / "assets_library/wardrobe_catalog.json",
        root / "workspace/fvideo_app/wardrobe_catalog.json",
    )


@contextmanager
def _catalog_lock(root: Path) -> Iterator[None]:
    lock_path = root / "workspace/fvideo_app/wardrobe_catalog.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write_catalog(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    targets = _catalog_paths(root)
    staged: list[tuple[Path, Path]] = []
    try:
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8", delete=False) as temp:
                staged.append((Path(temp.name), target))
                temp.write(serialized)
        for temp_path, target in staged:
            temp_path.replace(target)
    finally:
        for temp_path, _ in staged:
            temp_path.unlink(missing_ok=True)
    return data


def save_catalog(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    with _catalog_lock(root):
        return _write_catalog(root, data)


def _read_catalog(root: Path) -> dict[str, Any]:
    for path in _catalog_paths(root):
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("衣柜单品索引格式无效")
            return data
    return {"version": 1, "categories": list(WARDROBE_ITEM_CATEGORIES), "items": []}


def _image_path(root: Path, path: str | Path) -> Path:
    return (root / path).resolve()


def _managed_file(root: Path, path: Path) -> bool:
    return any(path.is_relative_to(category_directory(root, cat)) for cat in WARDROBE_ITEM_CATEGORIES)


_DIGEST_CACHE: dict[Path, tuple[int, int, str]] = {}


def _digest(path: Path) -> str:
    resolved = path.resolve()
    stat = resolved.stat()
    cached = _DIGEST_CACHE.get(resolved)
    if cached is not None and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
        return cached[2]
    with resolved.open("rb") as image:
        digest = hashlib.file_digest(image, "sha256").hexdigest()
    _DIGEST_CACHE[resolved] = (stat.st_size, stat.st_mtime_ns, digest)
    return digest


def _item_key(item: dict[str, Any]) -> tuple[str, str]:
    return item["category"], item["sha256"]


def _excluded_keys(data: dict[str, Any]) -> set[tuple[str, str]]:
    return {_item_key(item) for item in data.get("excluded", [])}


def _exclude(data: dict[str, Any], category: str, digest: str) -> None:
    if (category, digest) not in _excluded_keys(data):
        data.setdefault("excluded", []).append({"category": category, "sha256": digest})


def _new_item(
    category: str, path: Path, digest: str, *, group: str, tags: list[str] | None = None, name_prefix: str = ""
) -> dict[str, Any]:
    name = re.sub(r"^\d+[\s_.、-]+", "", path.stem).strip() or path.stem
    return {
        "id": f"{_PREFIXES[category]}_{digest[:16]}",
        "category": category,
        "name": " ".join(part for part in (name_prefix.strip(), name) if part),
        "path": path.as_posix(),
        "filename": path.name,
        "sha256": digest,
        "group": group,
        "tags": list(tags or []),
        "note": "",
        "source": "imported",
        "created_at": datetime.now(UTC).isoformat(),
    }


def _load_synced(root: Path) -> dict[str, Any]:
    data = _read_catalog(root)
    remaining = []
    for item in data["items"]:
        path = _image_path(root, item["path"])
        if _managed_file(root, path) and path.is_file():
            # Keep the ID and catalog metadata if a user replaces a file in place.
            remaining.append({**item, "sha256": _digest(path)})
    paths = {_image_path(root, item["path"]) for item in remaining}
    keys = {_item_key(item) for item in remaining} | _excluded_keys(data)
    for category in WARDROBE_ITEM_CATEGORIES:
        directory = category_directory(root, category)
        for path in sorted(directory.rglob("*")):
            resolved = path.resolve()
            if (
                resolved in paths or path.suffix.lower() not in _IMAGE_SUFFIXES
                or not resolved.is_relative_to(directory) or not path.is_file()
            ):
                continue
            digest = _digest(path)
            key = (category, digest)
            if key in keys:
                continue
            group = path.parent.name if path.parent != directory else ""
            item = _new_item(category, resolved.relative_to(root), digest, group=group)
            # A moved or replaced item may still hold the original deterministic ID.
            if any(row["id"] == item["id"] for row in remaining):
                item["id"] += "_" + uuid4().hex[:12]
            remaining.append(item)
            paths.add(resolved)
            keys.add(key)

    updated = {**data, "categories": list(WARDROBE_ITEM_CATEGORIES), "items": remaining}
    primary, mirror = _catalog_paths(root)
    if updated != data or not primary.is_file() or not mirror.is_file() or primary.read_bytes() != mirror.read_bytes():
        _write_catalog(root, updated)
    return updated


def load_catalog(root: Path, *, auto_sync_disk: bool = True) -> dict[str, Any]:
    root = root.resolve()
    if not auto_sync_disk:
        return _read_catalog(root)
    with _catalog_lock(root):
        return _load_synced(root)


def import_catalog_batch(
    root: Path, category: str, file_paths: list[str], *,
    group: str = "", tags: list[str] | None = None, name_prefix: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return all requested entries and the subset newly added in this transaction."""
    root = root.resolve()
    directory = category_directory(root, category)
    # Validate the entire batch before copying files.
    sources = [_image_path(root, path) for path in file_paths]
    for path in sources:
        if not path.is_file():
            raise ValueError(f"图片文件不存在：{path}")
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ValueError(f"不支持的图片格式：{path.name}")

    with _catalog_lock(root):
        data = _load_synced(root)
        known = {_item_key(item): item for item in data["items"]}
        ids = {item["id"] for item in data["items"]}
        requested, added = [], []
        if directory.resolve() != directory:
            raise ValueError(f"衣柜目录无效：{directory}")
        if sources:
            directory.mkdir(parents=True, exist_ok=True)
        for source in sources:
            digest = _digest(source)
            key = (category, digest)
            if key in known:
                requested.append(known[key])
                continue
            item = _new_item(category, source, digest, group=group, tags=tags, name_prefix=name_prefix)
            destination = source
            if not source.is_relative_to(directory):
                destination = directory / source.name
                if destination.exists() or destination.is_symlink():
                    destination = directory / f"{source.stem}_{uuid4().hex[:12]}{source.suffix}"
                with NamedTemporaryFile(dir=directory, delete=False) as temp:
                    replacement = Path(temp.name)
                try:
                    shutil.copyfile(source, replacement)
                    replacement.replace(destination)
                finally:
                    replacement.unlink(missing_ok=True)
            item.update(path=destination.relative_to(root).as_posix(), filename=destination.name)
            if item["id"] in ids:
                item["id"] += "_" + uuid4().hex[:12]
            ids.add(item["id"])
            known[key] = item
            data["items"].append(item)
            if "excluded" in data:
                data["excluded"] = [row for row in data["excluded"] if _item_key(row) != key]
            requested.append(item)
            added.append(item)
        if added:
            _write_catalog(root, data)
        return requested, added


def import_catalog_images(
    root: Path, category: str, file_paths: list[str], *,
    group: str = "", tags: list[str] | None = None, name_prefix: str = "",
) -> list[dict[str, Any]]:
    requested, _ = import_catalog_batch(root, category, file_paths, group=group, tags=tags, name_prefix=name_prefix)
    return requested


def update_catalog_item(
    root: Path, item_id: str, *, name: str | None = None, group: str | None = None,
    tags: list[str] | None = None, note: str | None = None, category: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    if category is not None:
        category_directory(root, category)
    with _catalog_lock(root):
        data = _load_synced(root)
        item = next((row for row in data["items"] if row["id"] == item_id), None)
        if item is None:
            raise KeyError(item_id)
        if category is not None and category != item["category"]:
            if any(_item_key(row) == (category, item["sha256"]) for row in data["items"]):
                raise ValueError("目标分类已经有相同的图片")
            # Keep the physical path stable for existing wardrobe.json references.
            _exclude(data, *_item_key(item))
            item["category"] = category
        for field, value in (("name", name), ("group", group), ("tags", tags), ("note", note)):
            if value is not None:
                item[field] = value
        _write_catalog(root, data)
        return item


def delete_catalog_item(root: Path, item_id: str, *, delete_file: bool = False) -> bool:
    root = root.resolve()
    with _catalog_lock(root):
        data = _load_synced(root)
        item = next((row for row in data["items"] if row["id"] == item_id), None)
        if item is None:
            return False
        path = _image_path(root, item["path"])
        _exclude(data, *_item_key(item))
        data["items"].remove(item)
        _write_catalog(root, data)
        if delete_file and not any(row["path"] == item["path"] for row in data["items"]):
            path.unlink(missing_ok=True)
        return True
