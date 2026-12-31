import json
import sqlite3
from pathlib import Path

from workflows.delivery_names import delivery_base
from workflows.task_origin import task_origin


def test_origin_joins_exact_run_region_and_task_only(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / "Library/Application Support/ContentLoop"
    reports = root / "发布日报/2026-12-28-test"
    reports.mkdir(parents=True)
    key = "a" * 16
    run = "shj_20261228_120000_abcdef"
    state = {"batch_name": f"闭环 · {key}", "regions": ["美国"]}
    assert not task_origin(run, state)
    ledger = root / "workflows.sqlite3"
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE jobs(id TEXT, kind TEXT, slot INTEGER, data TEXT)")
        data = dict(id=key, slot=6, phoneNumber=5, region="美国", run=run)
        db.execute("INSERT INTO jobs VALUES (?, 'publish', 6, ?)", (key, json.dumps(data)))
    db.close()
    assert task_origin(run, state) == "CH6（5号机）"
    assert not task_origin(run, dict(state, history_imported=True))
    assert not task_origin(run, dict(state, regions=["香港"]))
    assert not task_origin(run[:-1]+"1", state)
    (reports / "七机生产任务.csv").write_text(
        f"通道,机身号,地点,任务编号,FVideo 批次\nCH7,2,美国,{key},{run}\n", encoding="utf-8-sig")
    assert not task_origin(run, state)
    ledger.unlink()
    assert task_origin(run, state) == "CH7（2号机）"
    assert not task_origin(run, dict(state, batch_name="普通任务"))
    assert not task_origin(run, dict(state, batch_name="闭环 · "+"b"*16))
    job = dict(title="美国慈善晚宴", region="美国", task_origin=task_origin(run, state))
    assert delivery_base(job) == "001_CH7（2号机）_美国_慈善晚宴"
    assert delivery_base(job, Path("001_美国_慈善晚宴_原片_无字幕.mp4")) == "001_美国_慈善晚宴"


def test_display_uses_only_verified_album_target_without_rewriting_source(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / "Library/Application Support/ContentLoop"
    folder = root / "node-transfers/2026-12-29"
    folder.mkdir(parents=True)
    file = folder / "verified.json"
    key, sha = "a" * 16, "c" * 64
    run = "shj_20261229_080000_abcdef"
    state = {"batch_name": f"闭环 · {key}", "regions": ["美国"]}
    data = dict(id=key, slot=6, phoneNumber=5, region="美国", run=run, stamp="2026-12-29T20:00",
                nodeRegion="美国", media={"video": {"sha256": sha}})
    with sqlite3.connect(root / "workflows.sqlite3") as db:
        db.execute("CREATE TABLE jobs(id TEXT, kind TEXT, slot INTEGER, data TEXT)")
        db.execute("INSERT INTO jobs VALUES (?, 'publish', 6, ?)", (key, json.dumps(data)))
    db.close()
    target = dict(job=key, slot=8, phoneNumber=15, region="美国", sha256=sha, verified=True)

    def label(*items, mode=0o600):
        file.write_text(json.dumps(dict(day="2026-12-29", items=items)))
        file.chmod(mode)
        return task_origin(run, state, display=True)

    assert label(target) == "CH08（15号机）"
    assert task_origin(run, state) == "CH6（5号机）"
    assert not task_origin(run, dict(state, history_imported=True), display=True)
    source = "CH06（5号机）"
    assert label(target, mode=0o644) == source
    assert label(target, dict(target, slot=9)) == source
    for change in (dict(verified=False), dict(job="b"*16), dict(region="香港"),
                   dict(sha256="d"*64), dict(slot=True), dict(phoneNumber=0)):
        assert label(dict(target, **change)) == source
