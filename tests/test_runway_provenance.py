"""TVC task cards must describe the submitted prompt, independent of later previews."""

import json

import pytest

from server.runway_tasks import RunwayTasks

KEY = "a" * 64
WRITER = "agy:gemini-4-neon"
VIDEO = dict(model="seedance_2_5_flash", duration=26, ratio="9:16", resolution="480p", native_audio=True)


@pytest.mark.parametrize(
    ("writer", "styles"),
    [(WRITER, ["原版汉服"]), ("", ["复古", "科幻风"]), ("codex:gpt-6.3-astra", ["秦风:宽袖交领"])],
)
def test_submitted_writer_and_styles_survive_failure_and_recovery(tmp_path, writer, styles):
    tasks = RunwayTasks(tmp_path)
    data = dict(VIDEO, prompt="本次核准的提示词", writer=writer, styles=styles.copy())
    rid = tasks.start(KEY, data, titles=True, cached=False)

    def check(store, status):
        batch = store.batch(rid)
        assert batch["status"] == status
        assert batch["model_id"] == VIDEO["model"]
        assert batch["runway_writer"] == writer
        assert batch["runway_styles"] == styles
        assert not batch.get("runway_inferred")
        assert batch["jobs"][0]["video_prompt"] == "本次核准的提示词"

    data["styles"].append("唐代")
    data.update(writer="codex:another-model", prompt="另一个预览")
    check(tasks, "running")
    tasks.finish(rid, {"status": "failed", "error": "模拟断网"})
    tasks = RunwayTasks(tmp_path)
    check(tasks, "failed")
    tasks.resume(rid)
    check(tasks, "running")
    tasks.destination(KEY, True).write_bytes(b"fixture")
    tasks.finish(rid, {"status": "ready", "error": ""})
    tasks.save_edit(rid, {"saved_movie_path": "edited.mp4"})
    check(RunwayTasks(tmp_path), "done")


def test_cache_hit_preserves_first_writer_and_style_for_same_video(tmp_path):
    tasks = RunwayTasks(tmp_path)
    data = dict(VIDEO, prompt="两次选项产生完全相同的提示词", writer=WRITER, styles=["复古"])
    rid = tasks.start(KEY, data, titles=False, cached=False)
    tasks.destination(KEY, False).write_bytes(b"fixture")
    tasks.finish(rid, {"status": "ready", "error": ""})
    tasks = RunwayTasks(tmp_path)
    assert tasks.start(KEY, dict(data, writer="", styles=["唐代"]), titles=False, cached=True) == rid
    restored = RunwayTasks(tmp_path).batch(rid)
    assert restored["jobs"][0]["cached"]
    assert restored["runway_writer"] == WRITER
    assert restored["runway_styles"] == ["复古"]


def test_legacy_prompt_defaults_to_template_without_borrowing_another_take(tmp_path):
    tasks = RunwayTasks(tmp_path)
    work = tasks.jobs / KEY
    work.mkdir(parents=True)
    old = dict(VIDEO, status="done", created_at="2026-01-01T00:00:00Z")
    (work / "task_1.json").write_text(json.dumps(old), encoding="utf-8")
    (work / "prompt.txt").write_text("未记录写稿者的早期提示词", encoding="utf-8")
    tasks.destination(KEY, True).write_bytes(b"fixture")
    other = dict(run_id=f"tvc_{'b' * 64}_1", writer=WRITER, styles=["科幻风"])
    (tmp_path / "manifest.json").write_text(json.dumps(other), encoding="utf-8")
    batch = tasks.batch(f"tvc_{KEY}_1")
    assert batch["runway_writer"] == ""
    assert batch["runway_inferred"] is True
    assert "科幻风" not in (batch.get("runway_styles") or [])


def test_old_matching_manifest_is_bound_once_before_editing_another_preview(tmp_path):
    work = tmp_path / "jobs" / KEY
    work.mkdir(parents=True)
    rid = f"tvc_{KEY}_1"
    original = dict(VIDEO, status="done", created_at="2026-01-01T00:00:00Z", edit={"saved_movie_path": "mine.mp4"})
    (work / "task_1.json").write_text(json.dumps(original))
    (work / "prompt.txt").write_text("服装设计｜复古。绣花翻领\n复古卷发\n拉近镜头")
    draft = dict(outfit="绣花翻领", hair="复古卷发", camera="拉近镜头")
    saved = dict(run_id=rid, status="ready", styles=["复古"], writer=WRITER, drafts={"1": draft})
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(saved))
    tasks = RunwayTasks(tmp_path)
    tasks.preserve_source(rid)
    assert json.loads((work / "task_1.json").read_text()) == dict(original, writer=WRITER, styles=["复古"])
    manifest.write_text(json.dumps(dict(saved, status="idle", writer="codex:other")))
    assert RunwayTasks(tmp_path).batch(rid)["runway_writer"] == WRITER


def test_stale_manifest_does_not_change_old_template_details(tmp_path):
    work = tmp_path / "jobs" / KEY
    work.mkdir(parents=True)
    rid = f"tvc_{KEY}_1"
    (work / "task_1.json").write_text(json.dumps(dict(VIDEO, status="failed", created_at="2026-01-01")))
    (work / "prompt.txt").write_text("服装设计｜科幻风×复古。绣花翻领\n服装设计｜复古×民国复古风。缎面")
    saved = dict(run_id=rid, status="ready", writer=WRITER, styles=["复古"],
                 drafts={"1": dict(outfit="其他款式", hair="长发", camera="平移")})
    (tmp_path / "manifest.json").write_text(json.dumps(saved))
    batch = RunwayTasks(tmp_path).batch(rid)
    assert batch["runway_styles"] == ["科幻风", "复古", "民国复古风"]
    assert batch["runway_writer"] == ""
    assert batch["runway_inferred"]
