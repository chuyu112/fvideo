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
