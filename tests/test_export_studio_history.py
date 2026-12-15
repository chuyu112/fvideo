"""Validate local export in disposable folders without invoking Git or media providers."""

import hashlib
import json
import sqlite3

import pytest

from kernel.store import StateStore
from scripts import export_studio_history as export
from server.studio_history import sync_studio_history

CREATED = "2026-12-01T04:00:00Z"
UPDATED = "2026-12-03T05:00:00Z"


@pytest.fixture
async def sandbox(tmp_path, monkeypatch):
    root = tmp_path / "project"
    db = root / "data/platform.db"
    await StateStore(db).init()
    monkeypatch.setattr(export, "_tracked", lambda root: {})
    return root, db, root / "archive/fvideo_history"


def task(rid="shj_new", **state):
    return dict(run_id=rid, workflow_ver="v1", created_at=CREATED, updated_at=UPDATED, status="DONE", state=dict(
        duration=10, regions=["台湾"], jobs=[dict(
            id="job_1", region="台湾", status="planned", title="手镯", copywriting="手镯很透亮。",
            english_copywriting="The bangle is translucent.", video_prompt="柜前展示。",
        )], **state,
    ))


def add(db, *rows):
    with sqlite3.connect(db) as conn:
        for row in rows:
            conn.execute("""INSERT OR REPLACE INTO runs
                (run_id,workflow,status,created_at,updated_at,state_json) VALUES (?,'shihuaji',?,?,?,?)""",
                         (row["run_id"], row["status"], row["created_at"], row["updated_at"], json.dumps(row["state"])))
    conn.close()


async def test_preview_incremental_roundtrip_and_privacy(sandbox):
    root, db, archive = sandbox
    raw = task(work_dir="/private/home", credentials="HIDDEN", libtv_project_id="HIDDEN")
    job = raw["state"]["jobs"][0]
    job.update(output_path="/private/output.mp4", node_id="HIDDEN", task_id="HIDDEN",
               detail="url https://example.org/a?token=HIDDEN key api_key=HIDDEN file /Users/HIDDEN/me.mp4",
               skeleton_snapshot={"id": "S08", "node_id": "HIDDEN", "key": {"secret": "HIDDEN"}})
    running = task("running")
    running["status"] = "RUNNING"
    queued = task("queued")
    queued["state"]["jobs"][0]["status"] = "pending"
    add(db, raw, running, queued, task("imported", history_imported=True), task("hidden", hidden_from_tasks=True))
    result = export.export_history(db, archive, root=root)
    assert result["inserted"] == 1 and result["skipped"] == 4 and result["subtitles"] == 3
    assert not archive.exists()
    export.export_history(db, archive, root=root, write=True)
    original = (archive / export.SYNC).read_text()
    assert "HIDDEN" not in original and "mp4" not in original and str(root) not in original
    job = json.loads(original)["state"]["jobs"][0]
    assert "手鐲" in (archive / job["subtitle_zh_path"]).read_text()
    assert "Dialogue:" in (archive / job["subtitle_ass_path"]).read_text()
    assert job["skeleton_snapshot"]["id"] == "S08"
    assert export.export_history(db, archive, root=root, write=True)["inserted"] == 0
    assert (archive / export.SYNC).read_text() == original
    target = StateStore(root / "other.db")
    await target.init()
    assert (await sync_studio_history(target, archive))["inserted"] == 1
    assert (await target.get_run("shj_new"))["state"]["jobs"][0]["status"] == "planned"


async def test_conflicts_and_atomic_snapshot(sandbox, monkeypatch):
    root, db, archive = sandbox
    archive.mkdir(parents=True)
    keep = json.dumps(task("remote"), indent=None) + "\n"
    remote = task("same")
    remote["updated_at"] = "2026-12-04T01:00:00+08:00"
    original = keep + json.dumps(remote) + "\n"
    (archive / export.SYNC).write_text(original)
    assets = '{"run_id":"remote","job_id":"job_1","references":{}}\n'
    (archive / export.ASSETS).write_text(assets)
    add(db, task("same"))
    assert export.export_history(db, archive, root=root, write=True)["updated"] == 0
    assert (archive / export.SYNC).read_text() == original
    newer = task("same")
    newer["updated_at"] = "2026-12-04T00:00:00Z"
    add(db, newer)
    replace = export.os.replace
    calls = []

    def fail(src, dest):
        calls.append(dest.name)
        if dest.name == export.SYNC:
            raise OSError("could not publish")
        replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(export.os, "replace", fail)
        with pytest.raises(OSError):
            export.export_history(db, archive, root=root, write=True)
    assert calls.index(export.ASSETS) < calls.index(export.SYNC)
    assert (archive / export.SYNC).read_text() == original
    assert (archive / export.ASSETS).read_text() == assets
    assert export.export_history(db, archive, root=root, write=True)["updated"] == 1
    assert (archive / export.SYNC).read_text().startswith(keep)
    assert (archive / export.ASSETS).read_text().startswith(assets)


async def test_only_authentic_tracked_or_mapped_assets_and_local_subtitles(sandbox, monkeypatch):
    root, db, archive = sandbox
    tracked = root / "assets_library/host.png"
    untracked = tracked.with_name("untracked.png")
    outside = root.parent / "private.png"
    ignored = root / "workspace/fvideo_app/outputs/ignored.jpg"
    mapped = archive / "materials/used.jpg"
    for file in (tracked, untracked, outside, ignored, mapped):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"mapped" if file in (ignored, mapped) else file.name.encode())
    oid = hashlib.sha1(f"blob {tracked.stat().st_size}\0".encode() + tracked.read_bytes()).hexdigest()
    rel = str(tracked.relative_to(root))
    monkeypatch.setattr(export, "_tracked", lambda root: {rel: oid})
    material = dict(file=str(mapped.relative_to(root)), sha256=hashlib.sha256(mapped.read_bytes()).hexdigest())
    (archive / "materials/files.jsonl").write_text(json.dumps(material) + "\n")
    zh = ignored.with_name("zh.srt")
    zh.write_text("1\n00:00:02,000 --> 00:00:03,000\n手镯很透亮。\n")
    row = task(references={"protagonist": str(tracked), "lobby": str(outside), "storefront": str(untracked)})
    row["state"]["jobs"][0].update(showcase_refs=[dict(path=str(ignored), id="p1", title="手镯")],
                                      subtitle_zh_path=str(zh), subtitle_timing_source="asr_aligned")
    add(db, row)
    result = export.export_history(db, archive, root=root, write=True)
    assert len(result["missing_assets"]) == 2 and str(root) not in str(result)
    links = json.loads((archive / export.ASSETS).read_text())
    assert list(links["references"]) == ["protagonist"] and links["references"]["protagonist"]["file"] == rel
    assert links["showcase_refs"] == [dict(material, id="p1", title="手镯")]
    job = json.loads((archive / export.SYNC).read_text())["state"]["jobs"][0]
    assert "00:00:02,000 -->" in (archive / job["subtitle_zh_path"]).read_text()
    assert not list(archive.rglob("*.png"))
