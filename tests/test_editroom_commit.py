"""Exercise local cut publication across separate SQLite connections and lost replies."""

import asyncio
from pathlib import Path

import aiosqlite
import pytest
from fastapi import HTTPException

from kernel.store import StateStore
from server import task_edits
from server.runway_tasks import RunwayTasks
from tests.test_task_audio_edit import ff


@pytest.fixture
async def stores(tmp_path):
    primary = StateStore(tmp_path / "commit.db")
    await primary.init()
    return primary, StateStore(primary.db_path)


async def seed(store, root, archived):
    source = root / "original.mp4"
    ff("-f", "lavfi", "-i", "color=black:s=96x128:r=24:d=1", "-an", "-c:v", "libx264", source)
    captions = source.with_suffix(".srt")
    captions.write_text("1\n00:00:00,000 --> 00:00:00,900\n原字幕 台灣試戴翡翠手鐲\n")
    jobs = [dict(id=name, output_path=str(source), subtitle_zh_path=str(captions)) for name in ["one", "two"]]
    return await store.create_run(
        "shihuaji", "completed", dict(jobs=jobs, history_imported=archived),
        budget={"sentinel": 42}, planned_only=True,
    )


async def publish(store, record, folder, *, import_cut=True, runway=None):
    job = dict(record["state"]["jobs"][0])
    job["original_output_path"] = job["output_path"]
    task_edits.remember_captions(job)
    return await task_edits.save_movie(
        store, runway, record, job, folder,
        editroom_export=Path(job["output_path"]) if import_cut else None,
    )


@pytest.mark.parametrize("archived", [False, True])
async def test_two_connections_merge_different_jobs(stores, tmp_path, archived):
    first, peer = stores
    rid = await seed(first, tmp_path, archived)
    record = await task_edits.edit_record(first, None, rid)
    before = await first.get_run(rid)
    one, two = record["state"]["jobs"]
    await asyncio.gather(
        task_edits.save_edit(first, None, record, dict(one, detail="剪辑完成")),
        task_edits.save_edit(peer, None, record, dict(two, detail="字幕完成")),
    )
    latest = await task_edits.edit_record(peer, None, rid)
    assert [job["detail"] for job in latest["state"]["jobs"]] == ["剪辑完成", "字幕完成"]
    assert latest["budget"] == {"sentinel": 42}
    if archived:
        assert await first.get_run(rid) == before


@pytest.mark.parametrize("archived", [False, True])
async def test_only_one_concurrent_export_wins_and_conflict_cleans_its_own_files(stores, tmp_path, archived):
    first, peer = stores
    rid = await seed(first, tmp_path, archived)
    record = await task_edits.edit_record(first, None, rid)
    out = tmp_path / "outputs"
    results = await asyncio.gather(
        publish(first, record, out), publish(peer, record, out), return_exceptions=True,
    )
    assert [result.status_code for result in results if isinstance(result, HTTPException)] == [409]
    [saved] = [result for result in results if isinstance(result, dict)]
    latest = await task_edits.edit_record(peer, None, rid)
    assert saved["state"]["jobs"] == latest["state"]["jobs"]
    movie = Path(latest["state"]["jobs"][0]["output_path"])
    assert movie.parent == out / "成片" / movie.stem
    assert movie.name.endswith("_导入版.mp4")
    assert list((out / "成片").iterdir()) == [movie.parent]
    assert list(movie.parent.iterdir()) == [movie]
    assert movie.read_bytes() == (tmp_path / "original.mp4").read_bytes()


async def test_batch_project_update_cannot_be_undone_by_a_stale_job(stores, tmp_path):
    first, peer = stores
    rid = await seed(first, tmp_path, False)
    async with first.edit_run_state(rid) as (raw, _):
        raw["state"]["libtv_project_id"] = "earlier"
    record = await task_edits.edit_record(first, None, rid)
    peer_record = await task_edits.edit_record(peer, None, rid)
    # A provider returned a new project ID while a different job was being edited.
    record["state"]["libtv_project_id"] = "updated"
    await task_edits.save_edit(first, None, record, dict(record["state"]["jobs"][0], detail="完成"))
    second = dict(peer_record["state"]["jobs"][1], detail="另一条")
    await task_edits.save_edit(peer, None, peer_record, second)
    latest = (await first.get_run(rid))["state"]
    assert latest["libtv_project_id"] == "updated"
    assert [job["detail"] for job in latest["jobs"]] == ["完成", "另一条"]


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("already_running", [False, True])
async def test_old_review_never_follows_new_export(stores, tmp_path, archived, already_running):
    first, peer = stores
    rid = await seed(first, tmp_path, archived)
    record = await task_edits.edit_record(first, None, rid)
    if already_running:
        active = dict(record["state"]["jobs"][0], video_review={"status": "running"})
        record = await task_edits.save_edit(peer, None, record, active)
    finished = dict(record["state"]["jobs"][0], video_review={"status": "done", "summary": "旧成片"})
    await task_edits.save_edit(peer, None, record, finished)
    saved = await publish(first, record, tmp_path / "out")
    job = saved["state"]["jobs"][0]
    assert job["output_path"] != finished["output_path"] and not job.get("video_review")
    latest = await task_edits.edit_record(peer, None, rid)
    assert not latest["state"]["jobs"][0].get("video_review")


@pytest.mark.parametrize("archived", [False, True])
async def test_cancel_after_sqlite_commit_keeps_published_movie_and_srt(stores, tmp_path, monkeypatch, archived):
    first, peer = stores
    rid = await seed(first, tmp_path, archived)
    record = await task_edits.edit_record(first, None, rid)
    committed = asyncio.Event()
    commit = aiosqlite.Connection.commit

    async def lose_reply(db):
        await commit(db)
        committed.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(aiosqlite.Connection, "commit", lose_reply)
    out = tmp_path / "export"
    request = asyncio.create_task(publish(first, record, out, import_cut=False))
    try:
        await asyncio.wait_for(committed.wait(), 5)
    finally:
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    latest = await task_edits.edit_record(peer, None, rid)
    job = latest["state"]["jobs"][0]
    movie, captions = Path(job["output_path"]), Path(job["subtitle_zh_path"])
    assert movie.parent == captions.parent == out / movie.stem
    assert movie.name.endswith("_无字幕.mp4")
    assert movie.is_file() and "原字幕" in captions.read_text()
    post = movie.with_name(f"{movie.stem}_发布文案.txt")
    assert post.read_text(encoding="utf-8").strip().splitlines()[-1] == "#翡翠 #台湾 #翡翠手镯 #翡翠吊坠 #翡翠珠宝"


@pytest.mark.parametrize("archived", [False, True])
async def test_precommit_conflict_cleans_movie_and_srt(stores, tmp_path, archived):
    first, peer = stores
    rid = await seed(first, tmp_path, archived)
    record = await task_edits.edit_record(first, None, rid)
    job = dict(record["state"]["jobs"][0], output_path=str(tmp_path / "newer.mp4"))
    await task_edits.save_edit(peer, None, record, job)
    out = tmp_path / "export"
    with pytest.raises(HTTPException) as exc:
        await publish(first, record, out, import_cut=False)
    assert exc.value.status_code == 409
    assert not list(out.iterdir())
    latest = await task_edits.edit_record(peer, None, rid)
    assert latest["state"]["jobs"][0] == job


async def test_tvc_readback_failure_preserves_committed_movie(stores, tmp_path, monkeypatch):
    first, _ = stores
    runway = RunwayTasks(tmp_path / "jade_runway")
    key = "d" * 64
    data = dict(model="seedance_2_5_flash", duration=15, ratio="9:16", resolution="480p",
                native_audio=False, prompt="测试")
    rid = runway.start(key, data, titles=True, cached=True)
    ff("-f", "lavfi", "-i", "color=black:s=96x128:r=24:d=1", "-an", "-c:v", "libx264",
       runway.destination(key, True))
    record = await task_edits.edit_record(first, runway, rid)
    original_batch = runway.batch

    def interrupted_read(run_id):
        if runway.records[run_id].get("edit"):
            raise HTTPException(409, "模拟保存后任务切换")
        return original_batch(run_id)

    monkeypatch.setattr(runway, "batch", interrupted_read)
    with pytest.raises(HTTPException) as exc:
        await publish(first, record, tmp_path / "outputs", runway=runway)
    assert exc.value.status_code == 409
    movie = Path(original_batch(rid)["jobs"][0]["output_path"])
    assert movie.parent == tmp_path / "outputs" / "成片" / movie.stem
    assert movie.is_file()
