"""Exercise Studio archive imports in temporary databases, without any model calls."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kernel.models import RunStatus
from kernel.store import StateStore
from server import studio_history as history
from workflows.studio_subtitles import download_subtitles


@pytest.fixture
async def store(tmp_path):
    value = StateStore(tmp_path / "data" / "platform.db")
    await value.init()
    return value


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "archive" / "fvideo_history"
    (path / "subtitles").mkdir(parents=True)
    (path / "subtitles" / "zh.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n手镯很透亮。\n", encoding="utf-8")
    return path


def record(rid="shj_old", day=5):
    return {
        "run_id": rid, "status": "QUEUED", "workflow_ver": "v1",
        "created_at": f"2026-12-{day:02d}T08:00:00Z", "updated_at": f"2026-12-{day:02d}T09:00:00Z",
        "state": {
            "batch_status": "running", "batch_name": "历史视频", "history_origin": "legacy", "duration": 15,
            "regions": ["台湾"], "ratio": "9:16", "model_id": "wan_3_0", "task_index": 9,
            "jobs": [{
                "id": "job_01", "status": "planned", "copywriting": "手镯很透亮。", "region": "台湾",
                "title": "买翡翠", "video_prompt": "拍清手腕。", "opening_shot_id": "local_open",
                "outfit_id": "HH2", "is_three_ref": True, "skeleton_snapshot": {"id": "S03", "name": "看货"},
                "subtitle_zh_path": "subtitles/zh.srt", "subtitle_timing_source": "asr_aligned",
            }],
        },
    }


def write(archive, *rows):
    path = archive / "studio_sync.jsonl"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


async def test_sync_inert_order_preserves_text_and_existing_subtitle(store, archive):
    row = record()
    row["state"].update(
        poll_meta={"id": "remote"}, work_dir="/private/work", outputs_dir="/private/out",
        references={"audio": "/private/voice"}, locked_refs=["/private/host"], libtv_project_id="ref",
        hidden_from_tasks=True, history_imported=False, budget={"key": "unsafe"},
    )
    raw = row["state"]["jobs"][0]
    raw.update(task_id="cloud", output_path="/private/video", clean_master_paths=["/private/master"],
               original_output_path="/private/original", audio_path="/private/music", outfit_path="/private/look")
    raw["skeleton_snapshot"].update(secret_token="unsafe", actor={"portraitPath": "x", "id": "huahua"})
    other = record("legacy_20261202_220124_1f0840", 2)
    other["state"].update(batch_status="failed")
    other["state"]["jobs"][0].update(status="running")
    write(archive, other, row)
    result = await history.sync_studio_history(store, archive)
    assert not result["error"] and result["inserted"] == 2
    runs = await store.workflow_page("shihuaji", limit=2, hidden_flag="hidden_from_tasks")
    assert [r["run_id"] for r in runs] == ["shj_old", other["run_id"]]
    assert all(r["status"] == "DONE" and r["current_node"] is None for r in runs)
    assert all(r["budget"] == {} and r["poll_meta"] is None and r["last_heartbeat"] is None for r in runs)
    assert runs[0]["updated_at"] == row["updated_at"]
    assert not await store.list_runs("QUEUED")
    state = runs[0]["state"]
    assert state["history_origin"] == "legacy"
    assert state["history_imported"] and state["created_at"] == row["created_at"]
    assert state["batch_status"] == "failed" and state["history_status"] == "running"
    assert state["model_id"] == "wan_3_0" and state["task_index"] == 9
    assert not {"work_dir", "poll_meta", "references", "libtv_project_id", "locked_refs", "budget"} & state.keys()
    job = state["jobs"][0]
    assert job["history_imported"] and job["status"] == "planned"
    assert job["skeleton_snapshot"] == {"id": "S03", "name": "看货", "actor": {"id": "huahua"}}
    assert job["opening_shot_id"] == "local_open" and job["is_three_ref"] and job["outfit_id"] == "HH2"
    assert not {"task_id", "output_path", "original_output_path", "audio_path", "outfit_path"} & job.keys()
    assert runs[1]["state"]["jobs"][0]["status"] == "failed"
    captions = download_subtitles(job, state)
    assert captions["timing"] == "aligned"
    assert "00:00:01,000 --> 00:00:02,000" in captions["files"]["zh.srt"]
    assert "手鐲很透亮" in captions["files"]["subtitles.ass"]
    async with store._connect() as db:
        for table in ("traces", "approvals", "artifact_cache", "structured_facts", "sessions"):
            assert not await (await db.execute(f"SELECT * FROM {table}")).fetchall()


async def test_same_id_local_run_and_manually_changed_import_survive(store, archive):
    await store.create_run("shihuaji", "local", {"history_imported": True, "jobs": []}, run_id="local")
    local = await store.get_run("local")
    write(archive, record("local"), record(), record("updated"))
    result = await history.sync_studio_history(store, archive)
    assert result["local"] == 1 and result["inserted"] == 2
    assert await store.get_run("local") == local
    fallback = history.history_subtitle_fallback(store, "local", "job_01")
    assert fallback["duration"] == 15 and fallback["copywriting"] == "手镯很透亮。"
    assert fallback["video_prompt"] == "拍清手腕。" and Path(fallback["subtitle_zh_path"]).is_file()
    assert history.history_subtitle_fallback(store, "local", "missing") == {}
    result = await history.sync_studio_history(store, archive)
    assert result["local"] == 1 and result["unchanged"] == 2
    changed = {"history_imported": True, "note": "本地手改"}
    await store.update_run("shj_old", status=RunStatus.DONE, current_node=None, state=changed)
    incoming = record("updated")
    incoming["state"]["jobs"][0]["copywriting"] = "第二版"
    write(archive, record("local"), record(), incoming)
    result = await history.sync_studio_history_if_changed(store, archive)
    assert result["local"] == 2 and result["updated"] == 1 and not result["inserted"]
    assert (await store.get_run("shj_old"))["state"] == changed
    assert await store.get_run("local") == local
    assert (await store.get_run("updated"))["state"]["jobs"][0]["copywriting"] == "第二版"


async def test_older_snapshot_and_reused_run_id_do_not_replace_import(store, archive):
    original = record()
    write(archive, original)
    assert (await history.sync_studio_history(store, archive))["inserted"] == 1
    saved = await store.get_run("shj_old")
    for row in (dict(record(), updated_at="2026-12-05T16:59:00+08:00"), record(day=6)):
        row["state"]["jobs"][0]["copywriting"] = "不应该覆盖"
        write(archive, row)
        assert (await history.sync_studio_history(store, archive))["local"] == 1
        assert await store.get_run("shj_old") == saved


async def test_only_app_db_by_default_and_skip_same_stat_concurrently(store, archive, tmp_path, monkeypatch):
    assert (await history.sync_studio_history(store))["skipped"]
    assert (await history.sync_studio_history(store, archive))["skipped"]
    assert history.history_subtitle_fallback(SimpleNamespace(), "x", "y") == {}
    monkeypatch.setattr(history, "_PROJECT", tmp_path)
    path = write(archive, record())
    read_count = 0
    original = history._read_archive

    def read(file):
        nonlocal read_count
        read_count += 1
        return original(file)

    monkeypatch.setattr(history, "_read_archive", read)
    assert (await history.sync_studio_history(store))["inserted"] == 1
    assert (await history.sync_studio_history_if_changed(store))["skipped"] and read_count == 1
    replacement = archive / "pull.tmp"
    replacement.write_text(path.read_text().replace("shj_old", "shj_new"))
    replacement.replace(path)
    git_lock = tmp_path / ".git/index.lock"
    git_lock.parent.mkdir()
    git_lock.touch()
    assert (await history.sync_studio_history_if_changed(store))["skipped"] and read_count == 1
    git_lock.unlink()
    results = await asyncio.gather(*(history.sync_studio_history_if_changed(store) for _ in range(8)))
    assert read_count == 2
    assert sum(r["inserted"] for r in results) == 1 and sum(r["skipped"] for r in results) == 7
    assert len(await store.list_runs()) == 2


async def test_bad_file_or_database_error_never_partly_imports(store, archive):
    path = write(archive, record())
    assert (await history.sync_studio_history(store, archive))["inserted"] == 1
    old = await store.get_run("shj_old")
    write(archive, record("new"), record("new"))
    assert (await history.sync_studio_history_if_changed(store, archive))["error"]
    path.write_text(json.dumps(record("new")) + "\n{bad json!\n")
    assert (await history.sync_studio_history_if_changed(store, archive))["error"]
    assert await store.get_run("shj_old") == old
    assert await store.get_run("new") is None
    write(archive, record("new"), record("bad"))
    async with store._connect() as db:
        await db.execute("""CREATE TRIGGER test_fail BEFORE INSERT ON runs WHEN NEW.run_id = 'bad'
            BEGIN SELECT RAISE(ABORT, 'test'); END""")
        await db.commit()
    assert (await history.sync_studio_history_if_changed(store, archive))["error"]
    assert await store.get_run("new") is None
    assert await store.get_run("shj_old") == old
    async with store._connect() as db:
        await db.execute("DROP TRIGGER test_fail")
        await db.commit()
    assert (await history.sync_studio_history_if_changed(store, archive))["inserted"] == 2


async def test_archive_subtitle_paths_are_not_trusted(store, archive, tmp_path):
    outside = tmp_path / "unrelated.srt"
    outside.write_text("private")
    (archive / "subtitles/link.srt").symlink_to(outside)
    first, second = record(), record("next")
    first["state"]["jobs"][0].update(
        subtitle_zh_path="subtitles/link.srt", subtitle_ass_path="subtitles/zh.srt", subtitle_en_path=str(outside),
    )
    second["state"]["jobs"][0].update(
        subtitle_zh_path="subtitles/../../unrelated.srt", subtitle_en_path="subtitles/missing.srt",
        subtitle_ass_path="subtitles/..\\path.ass",
    )
    write(archive, first, second)
    assert (await history.sync_studio_history(store, archive))["inserted"] == 2
    for row in await store.list_runs():
        rec = await store.get_run(row["run_id"])
        job = rec["state"]["jobs"][0]
        assert not {"subtitle_zh_path", "subtitle_en_path", "subtitle_ass_path"} & job.keys()
        assert history.history_subtitle_fallback(store, row["run_id"], job["id"]) == {}
