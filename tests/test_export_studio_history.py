"""Validate local export in disposable folders without invoking Git or media providers."""

import hashlib
import json
import shutil
import sqlite3

import pytest

from kernel.store import StateStore
from scripts import export_studio_history as export
from server import studio_recreate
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


@pytest.fixture
def local_refs(sandbox, monkeypatch):
    root, _, _ = sandbox
    monkeypatch.setattr(studio_recreate, "load_ratings", lambda: {})
    refs = root / "assets_library/refs"
    refs.mkdir(parents=True)
    for name in ("protagonist.png", "storefront.png", "lobby.png", "reference_audio.mp3"):
        (refs / name).write_bytes(name.encode())
    return refs


@pytest.mark.parametrize("legacy", [False, True])
async def test_free_plan_roundtrip_and_same_version_backfill(sandbox, local_refs, legacy):
    root, db, archive = sandbox
    target = StateStore(root / "other.db")
    await target.init()
    row = task()
    state = row["state"]
    job = state["jobs"][0]
    job.update(skeleton_id="FREE", topic_summary="同一预算能试多款")
    if legacy:
        add(db, row)
        export.export_history(db, archive, root=root, write=True)
        assert (await sync_studio_history(target, archive))["inserted"] == 1
    context = dict(
        place="台北大安区", region_id="tw", date="2026-12-01", time="12:05", timezone="Asia/Taipei", season="冬季",
    )
    topic = dict(subject="试戴", reason=job["topic_summary"], alternatives=["现场定制", "选圈口"], reference_id="TW10")
    state.update(free_copy=True, free_copy_place=context["place"], pronunciation_mode="terms")
    job.update(local_context=dict(context, path="/private/HIDDEN"), pronunciation_mode="full",
               topic_plan=dict(topic, token="HIDDEN", private_note="HIDDEN"))
    add(db, row)
    result = export.export_history(db, archive, root=root, write=True)
    assert "HIDDEN" not in (archive / export.SYNC).read_text()
    action = "updated" if legacy else "inserted"
    assert result[action] == 1 and result["subtitles"] == (0 if legacy else 3)
    assert (await sync_studio_history(target, archive))[action] == 1
    saved = (await target.get_run("shj_new"))["state"]
    assert saved["free_copy"] and saved["pronunciation_mode"] == "terms"
    original = saved["jobs"][0]
    draft, _ = studio_recreate.local_copy(root, "shj_new", saved, original, "copy")
    assert draft["free_copy"] and draft["free_copy_place"] == context["place"]
    assert draft["pronunciation_mode"] == draft["jobs"][0]["pronunciation_mode"] == "full"
    assert draft["jobs"][0]["topic_plan"] == topic and draft["jobs"][0]["local_context"] == context
    fallback = {k: v for k, v in original.items() if k not in {"local_context", "pronunciation_mode"}}
    draft, _ = studio_recreate.local_copy(root, "shj_new", saved, fallback, "fallback")
    assert draft["free_copy_place"] == context["place"] and draft["pronunciation_mode"] == "terms"
    assert export.export_history(db, archive, root=root, write=True)["skipped"] == 1


async def test_recheck_missing_assets_without_overwriting_existing_links(sandbox, local_refs, monkeypatch):
    root, db, archive = sandbox
    staged = {}
    monkeypatch.setattr(export, "_tracked", lambda root: staged)

    def track(path):
        blob = path.read_bytes()
        staged[path.relative_to(root).as_posix()] = hashlib.sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest()

    storefront = local_refs / "taipei.png"
    storefront.write_bytes(b"taipei")
    outfit = local_refs / "outfit.png"
    outfit.write_bytes(b"outfit")
    first, second = local_refs / "a.png", local_refs / "b.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    track(second)
    lobby = local_refs / "lobby.png"
    track(lobby)
    row = task(references={"lobby": str(lobby), "storefront": str(storefront)})
    row["state"]["jobs"][0].update(
        outfit_path=str(outfit), showcase_refs=[dict(path=str(first), id="a"), dict(path=str(second), id="b")],
    )
    add(db, row)
    for _ in range(2):
        result = export.export_history(db, archive, root=root, write=True)
        assert result["missing_assets"] == [f"shj_new/job_1/{k}" for k in ("storefront", "outfit", "showcase_1")]
    original = (archive / export.SYNC).read_bytes()
    before = json.loads((archive / export.ASSETS).read_text())["references"]
    assert set(before) == {"lobby"}
    track(storefront)
    track(outfit)
    track(first)
    lobby.write_bytes(b"changed")
    track(lobby)
    preview = export.export_history(db, archive, root=root)
    assert preview["updated"] == 1 and not preview["missing_assets"]
    assert json.loads((archive / export.ASSETS).read_text())["references"] == before
    result = export.export_history(db, archive, root=root, write=True)
    assert result["updated"] == 1 and not result["subtitles"] and not result["missing_assets"]
    assert (archive / export.SYNC).read_bytes() == original
    repaired = json.loads((archive / export.ASSETS).read_text())
    assert repaired["outfit"]["sha256"] == hashlib.sha256(outfit.read_bytes()).hexdigest()
    refs = repaired["references"]
    assert refs["lobby"] == before["lobby"]
    assert refs["storefront"]["sha256"] == hashlib.sha256(storefront.read_bytes()).hexdigest()
    assert export.export_history(db, archive, root=root, write=True)["skipped"] == 1
    peer = root.parent / "peer"
    shutil.copytree(archive, peer / "archive/fvideo_history")
    shutil.copytree(root / "assets_library", peer / "assets_library")
    target = StateStore(peer / "other.db")
    await target.init()
    await sync_studio_history(target, peer / "archive/fvideo_history")
    saved = (await target.get_run("shj_new"))["state"]
    draft, _ = studio_recreate.local_copy(peer, "shj_new", saved, saved["jobs"][0], "copy")
    assert draft["references"]["storefront"] == str(peer / storefront.relative_to(root))
    assert [v["id"] for v in draft["jobs"][0]["showcase_refs"]] == ["a", "b"]


async def test_same_timestamp_different_scripts_do_not_mix(sandbox, local_refs):
    root, db, archive = sandbox
    row = task()
    add(db, row)
    export.export_history(db, archive, root=root, write=True)
    before = [(archive / name).read_bytes() for name in (export.SYNC, export.ASSETS)]
    row["state"].update(free_copy=True, references={"storefront": str(local_refs / "storefront.png")})
    row["state"]["jobs"][0].update(copywriting="另一份文案")
    add(db, row)
    result = export.export_history(db, archive, root=root, write=True)
    assert result["skipped"] == 1 and not result["missing_assets"]
    assert [(archive / name).read_bytes() for name in (export.SYNC, export.ASSETS)] == before
