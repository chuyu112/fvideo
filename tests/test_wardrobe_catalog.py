from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from workflows import wardrobe_catalog as catalog


def put(root: Path, relative: str, contents: bytes = b"image") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    return path


def test_auto_sync_registers_unique_images_in_place_and_repairs_mirror(tmp_path: Path) -> None:
    source = put(tmp_path, "assets_library/garments/taipei_20/02_真丝裙.png")
    duplicate = put(tmp_path, "assets_library/garments/taipei_20_2/copy.jpg")
    put(tmp_path, "assets_library/garments/taipei_20_2/manifest.json")
    hair = put(tmp_path, "assets_library/wardrobe_items/hairstyles/low-bun.png")
    data = catalog.load_catalog(tmp_path)
    garment, hairstyle = data["items"]
    assert garment["name"] == "真丝裙"
    assert garment["path"] == source.relative_to(tmp_path).as_posix()
    assert garment["group"] == "taipei_20"
    assert hairstyle["path"] == hair.relative_to(tmp_path).as_posix()
    primary = tmp_path / "assets_library/wardrobe_catalog.json"
    mirror = tmp_path / "workspace/fvideo_app/wardrobe_catalog.json"
    assert primary.read_bytes() == mirror.read_bytes()
    mirror.unlink()
    assert catalog.load_catalog(tmp_path) == data
    assert primary.read_bytes() == mirror.read_bytes()
    source.unlink()
    duplicate.unlink()
    assert catalog.load_catalog(tmp_path)["items"] == [hairstyle]


def test_import_and_metadata_crud_preserve_source_files(tmp_path: Path) -> None:
    source = put(tmp_path, "input/02_礼服.png")
    [first, duplicate] = catalog.import_catalog_images(
        tmp_path, "garments", [str(source), str(source)], group="夏季", tags=["通勤"], name_prefix="新款"
    )
    assert duplicate == first
    installed = tmp_path / first["path"]
    assert installed.read_bytes() == source.read_bytes()
    assert first["name"] == "新款 礼服"
    changed = catalog.update_catalog_item(
        tmp_path, first["id"], name="珍珠配饰", group="新品", tags=["白色"], note="备注", category="jewelry"
    )
    assert changed["name"] == "珍珠配饰"
    assert changed["group"] == "新品"
    assert changed["tags"] == ["白色"]
    assert changed["note"] == "备注"
    assert changed["category"] == "jewelry"
    assert changed["id"] == first["id"]
    assert catalog.load_catalog(tmp_path)["items"] == [changed]
    assert catalog.delete_catalog_item(tmp_path, first["id"])
    assert installed.is_file() and catalog.load_catalog(tmp_path)["items"] == []
    [restored] = catalog.import_catalog_images(tmp_path, "garments", [str(installed)])
    assert catalog.delete_catalog_item(tmp_path, restored["id"], delete_file=True)
    assert not installed.exists() and source.is_file()
    assert not catalog.delete_catalog_item(tmp_path, restored["id"])


def test_invalid_batch_does_not_copy_partial_import(tmp_path: Path) -> None:
    image = put(tmp_path, "input/dress.png")
    with pytest.raises(ValueError, match="分类"):
        catalog.import_catalog_images(tmp_path, "characters", [str(image)])
    with pytest.raises(ValueError, match="不存在"):
        catalog.import_catalog_images(tmp_path, "garments", [str(image), "input/missing.png"])
    assert catalog.load_catalog(tmp_path)["items"] == []


def test_concurrent_imports_preserve_all_entries_and_dedupe(tmp_path: Path) -> None:
    a = put(tmp_path, "input/a/same.png", b"a")
    b = put(tmp_path, "input/b/same.png", b"b")
    with ThreadPoolExecutor() as pool:
        first, second, duplicate = pool.map(
            lambda path: catalog.import_catalog_images(tmp_path, "shoes", [str(path)])[0], [a, b, a]
        )
    assert first == duplicate
    assert second["path"] != first["path"]
    assert len(catalog.load_catalog(tmp_path)["items"]) == 2
    assert (tmp_path / first["path"]).read_bytes() == b"a"
    assert (tmp_path / second["path"]).read_bytes() == b"b"


def test_digest_cache_skips_redundant_reads_and_invalidates_on_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = put(tmp_path, "assets_library/garments/taipei_20/01_dress.png", b"v1-data")
    first = catalog.load_catalog(tmp_path)["items"][0]["sha256"]

    calls = 0
    real_file_digest = catalog.hashlib.file_digest

    def counting_digest(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_file_digest(*args, **kwargs)

    monkeypatch.setattr(catalog.hashlib, "file_digest", counting_digest)
    assert catalog.load_catalog(tmp_path)["items"][0]["sha256"] == first
    assert calls == 0

    source.write_bytes(b"v2-updated-content")
    second = catalog.load_catalog(tmp_path)["items"][0]["sha256"]
    assert second != first
    assert calls == 1
