import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from server import studio_api
from transports.media_pool import MediaPoolProvider
from workflows.shihuaji_assets import build_wardrobe_tryon_prompt

BASE = "/api/v1/studio/wardrobe"


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calls: list[CapabilityRequest] = []
    reviews: list[Any] = []
    facts: dict[tuple[str, str], Any] = {}
    events: list[dict[str, Any]] = []
    media = MediaPoolProvider()

    async def execute(req: CapabilityRequest, **kwargs: Any) -> CapabilityResult:
        calls.append(req)
        if req.payload.get("operation") == "split_image_grid":
            return await media.invoke(req)
        match req.payload["action"] if "action" in req.payload else req.payload.get("operation"):
            case "probe":
                data = {"width": 1600, "height": 900}
            case "upload_refs":
                data = {
                    "project_id": "wardrobe-test",
                    "uploaded_refs": {ref["slot"]: f"node-{ref['slot']}" for ref in req.payload["refs"]},
                }
            case "image_generate":
                output = Path(req.payload["output_path"])
                output.write_bytes(b"fake provider image")
                data = {"output_path": str(output)}
            case _:
                raise AssertionError(req)
        return CapabilityResult(provider="test", data=data)

    async def read_fact(namespace: str, key: str) -> Any:
        return facts.get((namespace, key))

    async def write_fact(namespace: str, key: str, value: Any, **kwargs: Any) -> None:
        facts[(namespace, key)] = value

    async def review(root: Path, base: Path, items: list[Any]) -> int:
        reviews.extend(items)
        return len(items)

    monkeypatch.setattr(studio_api, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(studio_api, "review_wardrobe_items", review)
    app = FastAPI()
    app.include_router(studio_api.build_studio_router())
    app.state.runtime = SimpleNamespace(
        executor=SimpleNamespace(execute=execute),
        store=SimpleNamespace(get_fact=read_fact, put_fact=write_fact, events=SimpleNamespace(publish=events.append)),
    )
    with TestClient(app) as client:
        yield client, calls, reviews


def test_catalog_api_import_search_split_move_and_remove(
    studio: tuple, tmp_path: Path,
) -> None:
    client, _, _ = studio
    garment = tmp_path / "assets_library/garments/taipei_20/01_连衣裙.png"
    garment.parent.mkdir(parents=True)
    garment.write_bytes(b"dress")
    assert client.get(f"{BASE}/catalog", params={"q": "TAIPEI_20"}).json()["counts"]["garments"] == 1
    assert client.get(f"{BASE}/catalog", params={"category": "characters"}).status_code == 400

    # An actual two-color grid exercises the FFmpeg split provider and yields distinct bytes.
    grid = tmp_path / "two-colors.ppm"
    grid.write_bytes(b"P6\n32 16\n255\n" + ((b"\xff\x00\x00" * 16) + (b"\x00\xff\x00" * 16)) * 16)
    body = {"category": "jewelry", "image_path": str(grid), "layout": "2x1", "group": "宫格"}
    result = client.post(f"{BASE}/catalog/split-grid", json=body)
    assert result.status_code == 200, result.text
    first, second = result.json()["added"]
    assert first["group"] == second["group"] == "宫格"
    assert first["sha256"] != second["sha256"]
    assert client.post(f"{BASE}/catalog/split-grid", json=body).json()["skipped_duplicates"] == 2

    item = client.post(f"{BASE}/catalog/import", json={
        "category": "hairstyles", "paths": [first["abs_path"], first["abs_path"]], "tags": ["法式"],
    }).json()
    assert len(item["added"]) == item["skipped_duplicates"] == 1
    row = item["added"][0]
    assert client.get(f"{BASE}/catalog", params={"q": "法式"}).json()["items"] == [row]
    endpoint = f"{BASE}/catalog/{row['id']}"
    updated = client.patch(endpoint, json={"name": "手表参考", "category": "watches"}).json()["item"]
    assert updated["category"] == "watches"
    assert client.delete(endpoint).status_code == 200
    assert client.delete(endpoint).status_code == 404
    assert Path(row["abs_path"]).is_file()
    assert client.get(f"{BASE}/catalog").json()["counts"] == {
        "garments": 1, "hairstyles": 0, "jewelry": 2, "watches": 0, "shoes": 0,
    }


def test_wardrobe_generation_binds_references_and_persists_recipes(
    studio: tuple, tmp_path: Path,
) -> None:
    client, calls, reviews = studio
    refs = ["base.png", "dress.png", "hair.png", "翡翠手镯.png", "耳饰.png", "watch.png", "shoe.png"]
    for name in refs:
        (tmp_path / name).write_bytes(name.encode())
    library = tmp_path / "assets_library/wardrobe.json"
    library.parent.mkdir()
    existing = {"id": "previous", "name": "旧版穿搭", "path": "old.png"}
    initial = {"outfits": [existing], "basePortraitPath": "base.png", "mode": "random", "nextSequentialIndex": 1}
    library.write_text(json.dumps(initial), encoding="utf-8")

    recipe = {
        "garment_id": "grm_1", "hairstyle_id": "hair_1", "jewelry_ids": ["jwl_1", "jwl_2"],
        "watch_id": "watch_1", "shoe_id": "shoe_1",
    }
    item = dict(name="新搭配", garment_path=refs[1], hairstyle_path=refs[2], jewelry_paths=refs[3:5],
                watch_path=refs[5], shoe_path=refs[6], recipe=recipe)
    accessories_only = {"name": "只改发型", "hairstyle_path": refs[2], "recipe": {"hairstyle_id": "hair_1"}}
    accepted = client.post(f"{BASE}/jobs", json={"base_protagonist_path": refs[0], "items": [item, accessories_only]})
    assert accepted.status_code == 200, accepted.text
    end = time.monotonic() + 5
    while client.get(f"{BASE}/jobs/active").json()["active_job"] is not None and time.monotonic() < end:
        time.sleep(0.01)

    jobs = [call for call in calls if call.capability == CapabilityType.IMAGE_GENERATE]
    combo = next(call for call in jobs if len(call.input_files) > 2)
    assert combo.input_files == [str(tmp_path / path) for path in refs]
    assert combo.payload["ref_image_paths"] == combo.input_files
    assert len(combo.payload["ref_node_keys"]) == len(refs)
    prompt = combo.payload["prompt"]
    labels = ["主人公花花", "目标服装", "目标发型", "目标首饰", "目标首饰", "目标手表", "目标鞋子"]
    for i, label in enumerate(labels, 1):
        assert f"@图片{i} 为{label}" in prompt
    assert "手表戴在右手腕、翡翠手镯单独戴在左手腕" in prompt
    hair_only = next(call for call in jobs if len(call.input_files) == 2)
    assert "@图片2 为目标发型" in hair_only.payload["prompt"]
    assert len(reviews) == 2 and all(row.image.is_file() for row in reviews)

    current = json.loads(library.read_text())
    assert {k: v for k, v in current.items() if k != "outfits"} == {k: v for k, v in initial.items() if k != "outfits"}
    assert current["outfits"][0] == existing
    created = next(outfit for outfit in current["outfits"] if outfit["name"] == "新搭配")
    assert created["recipe"] == recipe
    assert created["sourceGarmentPath"] == "dress.png"
    assert (tmp_path / created["path"]).is_file()
    assert library.read_bytes() == (tmp_path / "workspace/fvideo_app/wardrobe.json").read_bytes()

    legacy = client.post(f"{BASE}/generate", json={
        "base_protagonist_path": refs[0], "items": [{"garment_path": refs[1]}],
    }).json()
    assert legacy["generated"][0]["prompt"] == build_wardrobe_tryon_prompt(has_garment_image=True)
    assert json.loads(library.read_text()) == current
