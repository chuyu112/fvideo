"""Copy a synced task across machines without queueing a paid job."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kernel.store import StateStore
from server import studio_api
from server.studio_history import sync_studio_history
from server.studio_recreate import _resolve

ARCHIVE = Path(__file__).resolve().parents[1] / "archive/fvideo_history"


@pytest.mark.asyncio
async def test_import_archive_and_make_local_copy_without_billing(tmp_path, monkeypatch):
    store = StateStore(tmp_path / 'studio.db')
    await store.init()
    result = await sync_studio_history(store, ARCHIVE)
    assert not result["error"] and result["inserted"] >= 126
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path / "app"))
    monkeypatch.setattr(studio_api, "get_libtv_pricing", AsyncMock(return_value={}))
    source_row = next(
        r for r in map(json.loads, (ARCHIVE / 'studio_sync.jsonl').read_text().splitlines())
        if r['state']["model_id"] == 'wan_3_0' and r['state']["jobs"][0].get('subtitle_en_path')
        and r['state']["jobs"][0].get("outfit_id")
    )
    rid = source_row["run_id"]
    job_id = source_row["state"]["jobs"][0]["id"]
    original = await store.get_run(rid)
    assert original["state"]["history_imported"]
    submit = Mock()
    execute = AsyncMock(side_effect=AssertionError("No provider calls allowed"))
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, scheduler=SimpleNamespace(submit_background=submit, _active_tasks={}),
                                        executor=SimpleNamespace(execute=execute))
    app.include_router(studio_api.build_studio_router())
    url = f"/api/v1/studio/batches/{rid}"
    task = url + f"/jobs/{job_id}"
    with TestClient(app) as http:
        batch = http.get(url).json()["batch"]
        assert batch["history_imported"] and not batch["early_video_available"]
        assert not batch["jobs"][0].get("output_path")
        for path in ("/produce", "/cancel", "/jobs/delete", f"/jobs/{job_id}/regenerate-copy",
                     f"/jobs/{job_id}/post-edit", f"/jobs/{job_id}/seed-audio", f"/jobs/{job_id}/doubao-tts"):
            assert http.post(url + path, json={}).status_code == 409, path
        assert http.delete(url).status_code == 409
        assert http.patch(task, json={"title": "must not save"}).status_code == 409
        assert http.get(task + "/subtitles").json()["files"]["subtitles.ass"]
        assert http.post(task + "/subtitles", json={"bilingual": False}).status_code == 200
        result = http.post(task + "/recreate", json={})
        assert result.status_code == 200, result.text
        cloned = result.json()["batch"]
        assert cloned["status"] == "planned" and cloned["run_status"] == "DONE" and not cloned["history_imported"]
        assert len(cloned["jobs"]) == 1 and cloned["independent_task"] and cloned["has_core_references"]
        assert (cloned["model_id"], cloned["resolution"], cloned["ratio"]) == (
            batch["model_id"], batch["resolution"], batch["ratio"],
        )
        job = cloned["jobs"][0]
        assert job["id"] != job_id and cloned["id"] != rid and job["status"] == "planned"
        assert job["copywriting"] == batch["jobs"][0]["copywriting"]
        assert not any(job.get(k) for k in ("task_id","node_id","node_fp","output_path","subtitle_ass_path","history_imported"))
        assert all(Path(s["path"]).is_file() for s in cloned["references"])
        assert Path(job["outfit_path"]).is_file()
        assert http.post(url + "/jobs/missing/recreate", json={}).status_code == 404
        assert http.get(f"/api/v1/studio/batches/{cloned['id']}/jobs/{job['id']}/subtitles").status_code == 200
    assert not submit.called and not execute.called
    assert (await store.get_run(cloned["id"]))["current_node"] is None
    assert await store.get_run(rid) == original
    assert not await store.list_runs(status="QUEUED")


def test_archive_reference_paths_are_bound_to_verified_media(tmp_path):
    import hashlib
    root = tmp_path.resolve()
    allowed = root / "assets_library"
    allowed.mkdir()
    asset = allowed / "frame.png"
    asset.write_bytes(b"test")
    digest = hashlib.sha256(b"test").hexdigest()
    assert _resolve(root, {"file": "assets_library/frame.png", "sha256": digest}) == asset
    assert not _resolve(root, {"file": "assets_library/frame.png", "sha256": "wrong"})
    assert not _resolve(root, {"file": str(asset), "sha256": digest})
    assert not _resolve(root, {"file": "assets_library/../assets_library/frame.png", "sha256": digest})
    (allowed / "alias.png").symlink_to(asset)
    assert not _resolve(root, {"file": "assets_library/alias.png", "sha256": digest})


@pytest.mark.asyncio
async def test_replay_only_unchanged_copy_gets_warning_not_rewrite(tmp_path, monkeypatch):
    """Use a synthetic fixture and stub scheduler. No real historical job goes to a provider."""
    store = StateStore(tmp_path/'replay.db')
    await store.init()
    folder = tmp_path/'snapshot'
    folder.mkdir()
    row = dict(run_id="synthetic", created_at="2026-12-01T00:00:00Z", state=dict(
        batch_status="done", model_id="wan_3_0", duration=15, resolution="480P", ratio="9:16",
        regions=["台湾"], jobs=[dict(id="old", title="旧版本", status="done", duration=15, region="台湾",
            copywriting="台湾姐姐。请看这个手镯。", video_prompt="镜头 1（0–15 秒）：展厅。\n花花同步对白：「台湾姐姐。请看这个手镯。」")],
    ))
    (folder/'studio_sync.jsonl').write_text(json.dumps(row)+'\n')
    assert (await sync_studio_history(store,folder))["inserted"]==1
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path / "app"))
    monkeypatch.setattr(studio_api, "get_libtv_pricing", AsyncMock(return_value={}))
    submit = Mock()
    app = FastAPI()
    app.state.runtime = SimpleNamespace(store=store, scheduler=SimpleNamespace(submit_background=submit, _active_tasks={}),
                                        executor=SimpleNamespace(execute=AsyncMock(side_effect=AssertionError("not allowed"))))
    app.include_router(studio_api.build_studio_router())
    with TestClient(app) as client:
        res = client.post("/api/v1/studio/batches/synthetic/jobs/old/recreate", json={})
        assert res.status_code == 200, res.text
        assert "历史原稿" in res.json()["warning"]
        batch = res.json()["batch"]
        job = batch["jobs"][0]
        url = "/api/v1/studio/batches/" + batch["id"] + "/produce"
        patch = {k:job[k] for k in ("title","copywriting","duration","video_prompt")}
        patch["outfit_path"] = batch["references"][0]["path"]
        body = {"only_job_id":job["id"],"edits":{job["id"]:patch}}
        for key,changed in (("title","更换标题"), ("video_prompt","修改过的提示词"), ("duration",14)):
            before=patch[key]
            patch[key]=changed
            assert client.post(url, json=body).status_code == 422, key
            patch[key]=before
        submit.assert_not_called()
        submitted = client.post(url,json=body)
        assert submitted.status_code == 200, submitted.text
        submit.assert_called_once_with(batch["id"])
    old = await store.get_run("synthetic")
    assert old["state"]["jobs"][0]["video_prompt"]==patch["video_prompt"]
    assert (await store.get_run(batch["id"]))["state"]["jobs"][0]["video_prompt"]==patch["video_prompt"]
