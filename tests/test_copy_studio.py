"""The desktop /tasks route splits one submission into independently retryable runs."""
from __future__ import annotations

from collections import Counter

import pytest
from fastapi.testclient import TestClient

from kernel.models import CapabilityResult
from showroom_copy.wording import first_sentence
from tests.mock_providers import MockSuccessProvider
from tests.test_narrative_skeletons import STUDIO, _copy, _create_app, _storyboard_from_prompt, _wait_batch
from workflows import shihuaji_assets as assets


@pytest.fixture
def desktop(offline_studio, tmp_path):
    app = _create_app(tmp_path)
    with TestClient(app) as client:
        rt = app.state.runtime
        provider = MockSuccessProvider("agy.neon4", cost_usd=0)
        rt.router.register_provider("agy.neon4", provider)
        rt.router.reload_from_yaml()
        yield client, rt, provider


def writer(make_copy, *, broken_time=False):
    async def respond(req):
        prompt = req.payload["prompt"]
        if req.node_name.startswith("copy_"):
            candidate = make_copy(prompt)
            data = {k: candidate[k] for k in assets.STAGE1_COPY_SCHEMA["required"]}
        else:
            assert req.node_name.startswith("prompt_")
            text = _storyboard_from_prompt(prompt)
            if broken_time:
                text = text.replace("镜头 1（0.0", "镜头 1（2.0")
            data = {"video_prompt": text}
        return CapabilityResult(provider="agy.neon4", status="completed", data=data)
    return respond


def submit(client, **overrides):
    response = client.post(STUDIO + "/tasks", json={
        "regions": ["新加坡"], "duration": 25, "auto_duration": False,
        "plan_only": True, "skeleton_mode": "sequential", "skeleton_start_index": 0, **overrides,
    })
    assert response.status_code == 200, response.text
    for task in response.json()["tasks"]:
        batch = _wait_batch(client, task["id"])
        [job] = batch["jobs"]
        yield job, f"{STUDIO}/batches/{batch['id']}/jobs/{job['id']}"


def short_copy():
    g = "我在新加坡试戴两只翡翠手镯，颜色很像但上手一比就看出了差别。"
    p = "原来底子差得远。这只衬肤色。"
    s = "留言画册，发你新款。拾花集珠宝，拾花集里，拾美好。"
    assert assets._count_spoken_chars(g + p + s) == 60
    return dict(_copy({}), guest_copy=g, pivot_line=p, spokesperson_copy=s, copywriting=g+p+s, hook=g, duration=15)


@pytest.mark.parametrize("repair", [True, False])
def test_private_show_checks_the_copy_before_spending_a_storyboard_call(desktop, repair):
    client, _, provider = desktop
    weak = (
        "在美国赴晚宴，刚下车就得从领口里捞翡翠吊坠，多尴尬呀！",
        "在展厅试戴，我把链子调短一点，让这颗满绿蛋面刚好落在锁骨下方。",
        "留言「翡翠」，发你画册。拾花集珠宝，拾花集里，拾美好。",
    )
    good = (
        "在美国参加慈善晚宴，翡翠要压得住场，非得挑大的吗？",
        "拾花集私享展厅，同预算并排比。",
        "留言翡翠看晚宴款画册。拾花集珠宝，拾花集里，拾美好。",
    )

    def respond(instructions):
        parts = good if repair and "修正意见" in instructions else weak
        return dict(short_copy(), guest_copy=parts[0], pivot_line=parts[1], spokesperson_copy=parts[2],
                    hook=parts[0], copywriting="".join(parts), title="美国晚宴怎么选翡翠")

    provider.response_factory = writer(respond)
    [(job, url)] = submit(client, regions=["美国"], duration=15, skeleton_pool=["S10"])
    assert job["skeleton_id"] == "S10"
    assert "修正意见：S10" in provider.calls[1].payload["prompt"]
    assert [c.node_name.split("_")[0] for c in provider.calls] == ["copy", "copy"] + (["prompt"] if repair else [])
    if repair:
        assert job["status"] == "planned", job.get("error")
        assert job["copywriting"] == "".join(good) and "捞翡翠" not in job["video_prompt"]
        edited = client.post(url + "/regenerate-copy", json={"only_stage2": True, "copywriting": "".join(weak)})
        assert edited.status_code == 422 and "S10" in edited.text and provider.call_count == 3
    else:
        assert job["status"] == "failed" and "S10" in job["error"]
        assert not job.get("video_prompt")


@pytest.mark.parametrize(("template", "street"), [("S15", True), ("S17", True), ("S18", False)])
def test_place_led_opening_reaches_copy_and_shots(desktop, monkeypatch, template, street):
    from workflows.clean_script_engine import OPENING_SHOT_SKELETONS

    client, _, provider = desktop
    monkeypatch.setattr("server.studio_api.assign_opening_shots", lambda n: [OPENING_SHOT_SKELETONS[1]] * n)
    provider.response_factory = writer(lambda _: _copy({}))
    [(job, url)] = submit(client, skeleton_pool=[template])
    assert job["status"] == "planned", job.get("error")
    assert job["opening_shot_id"] == ("street_landmark" if street else "showroom_crowd")
    copy, shots = (req.payload["prompt"] for req in provider.calls)
    assert ("新加坡当地街景开场" in copy) == street
    assert ("开场画面骨架【当地街景地标】" in shots) == street
    if street:
        assert "乌节路" not in copy and "不要用具体城市名" in copy
        assert "前3–5秒拍当地生活" in shots and "乌节路" in shots and "地标必须与实景一致" in shots
    else:
        assert "不要用具体城市名" in copy and "前3–5秒拍当地生活" not in shots
    assert "坐落于新加坡" not in shots and "第一视角推门进入" not in shots
    resp = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert resp.status_code == 200
    assert resp.json()["job"]["opening_shot_id"] == job["opening_shot_id"]


@pytest.mark.parametrize("failure", ["region", "long", "speaker", "opening", "bad_shots"])
def test_failed_card_can_retry_and_keep_identity(desktop, failure):
    client, _, provider = desktop
    invalid = short_copy()
    if failure == "region":
        invalid["guest_copy"] = invalid["guest_copy"].replace("新加坡", "香港")
    elif failure == "long":
        invalid["pivot_line"] *= 10
    elif failure == "speaker":
        invalid["pivot_line"] = "我也是第一次来逛这个展厅。"
    elif failure == "opening":
        invalid["guest_copy"] = "你好。"
    invalid["copywriting"] = assets.combine_skeleton_copy(invalid)
    provider.response_factory = writer(lambda _: invalid, broken_time=failure == "bad_shots")
    [(job, url)] = submit(client, duration=15)
    assert job["status"] == "failed" and job["skeleton_id"] == "S01", job
    assert job["error"] and job["variant"] == 1
    assert provider.call_count == (3 if failure == "bad_shots" else 2)
    if failure == "bad_shots":
        assert job["copywriting"] == invalid["copywriting"]
    else:
        saved = client.patch(url, json={"copywriting": short_copy()["copywriting"], "sync_prompt": True, "sync_mode": "inplace"})
        assert saved.status_code == 200 and saved.json()["job"]["copy_review_pending"]
    provider.response_factory = writer(lambda _: short_copy())
    result = client.post(url + "/regenerate-copy", json={"only_stage2": failure == "bad_shots"})
    assert result.status_code == 200, result.text
    fresh = result.json()["job"]
    assert fresh["id"] == job["id"] and fresh["status"] == "planned" and not fresh["error"]
    assert fresh["copywriting"] == short_copy()["copywriting"]
    assert fresh["video_prompt"] and fresh["duration"] == 15


@pytest.mark.parametrize("voice", ["花花同步对白", "花花画外音"])
def test_tw_s13_visible_co_stars_keep_huahua_as_only_speaker(desktop, monkeypatch, voice):
    from workflows.clean_script_engine import OPENING_SHOT_SKELETONS
    from workflows.shihuaji import ready_copy_issues

    client, _, provider = desktop
    monkeypatch.setattr("server.studio_api.assign_opening_shots", lambda n: [OPENING_SHOT_SKELETONS[0]] * n)
    parts = (
        "在台湾挑翡翠手镯，朋友带我去逛了一间能现场定制的展厅。",
        "拾花集珠宝把同圈口的手镯排在一起。",
        "顾问递来托盘，我试戴了这只。留言加一，发你画册。拾花集珠宝，拾花集里，拾美好。",
    )
    sample = dict(_copy({}), guest_copy=parts[0], pivot_line=parts[1], spokesperson_copy=parts[2],
                  copywriting="".join(parts), hook=parts[0], title="台湾熟人带路挑手镯", duration=27)
    base = writer(lambda _: sample)
    cast = "花花与华人顾问、顾客同框，三人正面露脸，顾问递盘，顾客微笑点头。"

    async def respond(req):
        result = await base(req)
        if req.node_name.startswith("prompt_"):
            raw = result.data["video_prompt"]
            idx = raw.index("展厅纪实", raw.index("镜头 3（"))
            result.data["video_prompt"] = raw[:idx] + raw[idx:].replace("展厅纪实", cast, 1).replace("花花画外音", voice, 1)
        return result

    provider.response_factory = respond
    [(job, _)] = submit(client, regions=["台湾"], duration=27, skeleton_pool=["S13"])
    assert job["status"] == "planned" and job["skeleton_id"] == "S13", job.get("error")
    assert provider.call_count == 2
    final = job["video_prompt"]
    assert cast in final and "配角嘴部" not in final
    assert "花花是唯一说话人" in final and "同步对白只有花花开口" in final
    assert "画外音也由花花说，画面中所有人都不对口型" in final
    assert f"花花同步对白：「{parts[2]}」" in final and "顾问在侧边闭唇" in final
    assert job["copywriting"] == "".join(parts)
    assert not ready_copy_issues(job)


def test_storefront_retries_picture_only_and_blocks_conflicting_edits(desktop, monkeypatch):
    from workflows.clean_script_engine import OPENING_SHOT_SKELETONS

    client, _, provider = desktop
    monkeypatch.setattr("server.studio_api.assign_opening_shots", lambda n: [OPENING_SHOT_SKELETONS[2]] * n)
    base = writer(lambda _: _copy({}))
    bad = "花花站在门头前，入口旁的工作台上摆满手镯。"
    good = "花花在门头外迎镜开口，3秒硬切到展厅内，顾客在展柜前挑货，配角嘴部在画外。"
    pictures = iter((bad, bad, good, good))

    async def respond(req):
        result = await base(req)
        if req.node_name.startswith("prompt_"):
            result.data["video_prompt"] = result.data["video_prompt"].replace("展厅纪实", next(pictures), 1)
        return result

    provider.response_factory = respond
    [(job, url)] = submit(client, skeleton_pool=["S18"])
    assert job["status"] == "failed" and "把门头和「工作台」" in (job.get("error") or "")
    assert provider.call_count == 3
    regenerated = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert regenerated.status_code == 200, regenerated.text
    job = regenerated.json()["job"]
    assert job["status"] == "planned" and provider.call_count == 4
    assert job["video_prompt"].count(assets.STOREFRONT_SPACE) == 1 and good in job["video_prompt"]
    assert not assets.validate_shot_dialogue(job["video_prompt"], job["copywriting"], keep_opening=True)
    edited = client.patch(url, json={"video_prompt": job["video_prompt"].replace(good, bad), "sync_prompt": False})
    assert edited.json()["job"]["copy_review_pending"]
    submit_bad = client.post(url.split("/jobs/")[0] + "/produce", json={})
    assert submit_bad.status_code == 422 and "工作台" in submit_bad.json()["detail"]
    regenerated = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert regenerated.status_code == 200, regenerated.text
    fixed = regenerated.json()["job"]
    assert fixed["copywriting"] == job["copywriting"] and good in fixed["video_prompt"]
    assert not fixed.get("copy_review_pending") and provider.call_count == 5


@pytest.mark.parametrize(("region", "template", "duration", "parts"), [
    ("台湾", "S33", 25, (
        "台灣這位姐姐把手鐲轉了半圈，我才看出哪只更襯她的手。",
        "拾花集珠寶這兩只都是緬甸天然翡翠。自然光下看底子和通透，左手這只淡紫的戴起來很秀氣。",
        "妳看，右手那抹綠更顯白！留言畫冊，我發妳。",
    )),
    ("越南", "S09", 15, (
        "越南的姐妹挑翡翠手镯，把这两只并排一比就知道哪只更透了。",
        "自然光下看，右边更清亮！",
        "底下留言画册，我发你。拾花集珠宝，拾花集里，拾美好。",
    )),
])
def test_storefront_shot_formats_on_studio_and_retry(desktop, monkeypatch, region, template, duration, parts):
    from workflows.clean_script_engine import OPENING_SHOT_SKELETONS

    client, _, provider = desktop
    monkeypatch.setattr("server.studio_api.assign_opening_shots", lambda n: [OPENING_SHOT_SKELETONS[2]] * n)
    sample = dict(_copy({}), guest_copy=parts[0], pivot_line=parts[1], spokesperson_copy=parts[2],
                  copywriting="".join(parts), hook=parts[0], title=f"{region}挑翡翠手镯", duration=duration)
    base = writer(lambda _: sample)
    mode = "structured"

    async def respond(req):
        result = await base(req)
        if not req.node_name.startswith("prompt_"):
            return result
        instructions = req.payload["prompt"]
        assert "end_sec" in instructions and "非腕部饰品" in instructions
        assert "右腕保留手表，左腕只戴一只完整的纯玉手镯" in instructions
        assert "全片双腕均不戴手表" not in instructions
        prompt = result.data["video_prompt"]
        if mode == "text":
            prompt = prompt.replace("镜头 1（", "**鏡頭一（", 1).replace("）：展厅纪实", "）**\n畫面：花花迎镜。", 1)
        else:
            labels = list(assets._SHOT_HEADING_RE.finditer(prompt))
            speech = [m["text"] for m in assets._SHOT_SPEECH_RE.finditer(prompt)]
            prompt = {
                "setup": "@图片1 花花。@图片2 门头，@图片3 展厅。",
                "shots": [
                    {"end_sec": float(m["end"]), "visual": (
                        "花花在 @图片2 门头前迎镜，3秒硬切到 @图片3 展厅内。"
                        if not n else "花花在展厅内。" if n < 3 else "闭唇微笑。"
                    ), "voice": ("花花同步对白" if not n else "花花画外音" if n < 3 else "无台词"),
                     "speech": speech[n] if n < len(speech) else ""}
                    for n, m in enumerate(labels)
                ],
            }
        result.data["video_prompt"] = prompt
        return result

    provider.response_factory = respond
    [(job, url)] = submit(client, regions=[region], duration=duration, skeleton_pool=[template], model_id="wan_3_0")
    assert job["status"] == "planned", job.get("error")
    assert job["opening_shot_id"] == "storefront_direct" and job["skeleton_id"] == template
    assert provider.call_count == 2
    assert "【试戴连续性】" in job["video_prompt"] and "【逐镜分镜】" in job["video_prompt"]
    assert job["duration"] == duration and job["copywriting"].startswith(parts[0])
    if region == "台湾":
        assert job["copywriting"] == job["subtitle_copywriting"]
        assert "妳看" in job["video_prompt"]
        assert "手鐲" in job["subtitle_copywriting"]
    download = client.get(url + "/subtitles")
    assert download.status_code == 200, download.text
    assert "Dialogue:" in download.json()["files"]["subtitles.ass"] and provider.call_count == 2
    assert not assets.storyboard_time_issue(job["video_prompt"], duration)
    mode = "text"
    result = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert result.status_code == 200, result.text
    fresh = result.json()["job"]
    assert fresh["id"] == job["id"] and fresh["copywriting"] == job["copywriting"]
    assert "镜头 1（" in fresh["video_prompt"] and "花花迎镜。" in fresh["video_prompt"]
    assert not assets.validate_shot_dialogue(fresh["video_prompt"], job["copywriting"], keep_opening=True)
    assert provider.call_count == 3


def test_edited_draft_is_reviewed_before_submission(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: short_copy())
    [(job, url)] = submit(client, duration=20)
    assert job["english_copywriting"]
    changed = job["copywriting"].replace("手镯", "戒指").replace("留言画册", "线上购买戒指")
    edited = client.patch(url, json={"copywriting": changed, "sync_prompt": True, "sync_mode": "inplace"})
    assert edited.status_code == 200, edited.text
    saved = edited.json()["job"]
    assert not saved["english_copywriting"] and saved["hook"] == first_sentence(changed)
    assert "通过" not in saved["quality_notes"] and saved["copy_review_pending"]
    assert "禁用词" in edited.json()["sync_warning"]
    produce = url.split("/jobs/")[0] + "/produce"
    assert client.post(produce, json={}).status_code == 422
    mismatch = {"copywriting": changed.replace("线上购买戒指", "留言画册"), "video_prompt": job["video_prompt"]}
    assert client.post(produce, json={"edits": {job["id"]: mismatch}}).status_code == 422
    assert provider.call_count == 2


def test_duration_only_edits_retime_body_and_stored_timeline(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: short_copy())
    [(job, url)] = submit(client, duration=20)
    new_header = assets.sync_prompt_duration_spec(job["video_prompt"], 15)
    result = client.patch(url, json={"duration": 15, "video_prompt": new_header, "sync_prompt": False})
    assert result.status_code == 200, result.text
    stored = result.json()["job"]
    assert stored["storyboard_timeline"]["speak_end_sec"] == 15.0
    assert "口播至15.0秒" in stored["video_prompt"] and "定格" not in stored["video_prompt"]
    assert assets.storyboard_time_issue(stored["video_prompt"], 15) is None
    assert not stored["copy_review_pending"]


def test_desktop_batch_shares_openings_without_blocking_other_slots(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda prompt: _copy({}, int("同批首句重复" in prompt)))
    rows = list(submit(client, variants_per_region=2))
    assert {j["status"] for j, _ in rows} == {"planned"}
    assert len({j["hook"] for j, _ in rows}) == 2
    assert provider.call_count == 5
    assert len({r.run_id for r in provider.calls}) == 2
    [(second_submission, _)] = submit(client)
    assert second_submission["status"] == "planned"


def test_minimum_duration_and_fallback_diversity(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: short_copy())
    [(j, _)] = submit(client, auto_duration=True, duration=15, min_duration=15)
    assert j["duration"] == 15
    rows = list(submit(client, regions=["台湾", "台灣"], variants_per_region=5, use_fallback_planner=True))
    assert len(rows) == len({j["copywriting"] for j, _ in rows}) == 5
    assert provider.call_count == 2


def test_120_tasks_keep_planned_roles_selected_duration_and_stable_pagination(desktop, monkeypatch):
    client, runtime, provider = desktop
    monkeypatch.setattr(runtime.scheduler, "submit_background", lambda rid: None)
    response = client.post(STUDIO + "/tasks", json={
        "regions": ["台湾", "香港", "新加坡", "英国", "日本", "美国"], "variants_per_region": 20,
        "duration": 28, "min_duration": 15, "host_share_tenths": 5, "auto_duration": True,
    })
    assert response.status_code == 200, response.text
    tasks = response.json()["tasks"]
    assert len(tasks) == 120
    first = client.get(STUDIO + "/batches?limit=100").json()
    second = client.get(STUDIO + "/batches?limit=100&offset=100").json()
    assert first["has_more"] and not second["has_more"]
    batches = first["batches"] + second["batches"]
    assert len(batches) == len({b["id"] for b in batches}) == 120
    assert {t["id"] for t in tasks} == {b["id"] for b in batches}
    states = [client.portal.call(runtime.store.get_run, t["id"])["state"] for t in tasks]
    assert Counter(s["task_role_mode"] for s in states) == {"host": 60, "visitor": 60}
    assert all(s["task_skeleton"]["roleMode"] == s["task_role_mode"] for s in states)
    assert all(s["duration"] == 28 and not s.get("task_fast_15s") for s in states)
    assert not provider.call_count


def test_replacing_obsolete_shots_does_not_validate_the_retired_prompt(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: short_copy())
    [(job, url)] = submit(client)
    old = job["video_prompt"].replace("展厅纪实", "窗边看货")
    saved = client.patch(url, json={"video_prompt": old, "sync_prompt": False})
    assert saved.json()["job"]["copy_review_pending"]
    result = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert result.status_code == 200, result.text
    assert "窗边" not in result.json()["job"]["video_prompt"]
    assert provider.call_count == 3


def test_failed_rewrite_keeps_saved_opening_and_edit_replaces_it(desktop):
    client, rt, provider = desktop
    provider.response_factory = writer(lambda prompt: _copy({}, int("同批首句重复" in prompt)))
    [(job, url), _] = list(submit(client, variants_per_region=2))
    run_id = url.split("/")[-3]
    group = client.portal.call(rt.store.get_run, run_id)["state"]["copy_group_id"]

    def latest():
        return client.portal.call(rt.store.get_fact, "studio.copy_openings", group + ":新加坡")[job["id"]]["opening"]

    old = latest()
    provider.response_factory = writer(lambda _: _copy({}, 3), broken_time=True)
    result = client.post(url + "/regenerate-copy", json={"skeleton_id": "S03"})
    assert result.status_code == 422
    assert latest() == old
    changed = client.patch(url, json={"copywriting": _copy({}, 4)["copywriting"], "sync_prompt": True})
    assert changed.status_code == 200
    assert latest() != old and latest().startswith("新加坡探店比较了三家")


def test_random_role_pools_can_alternate_one_template_each(desktop, monkeypatch):
    client, rt, _ = desktop
    monkeypatch.setattr(rt.scheduler, "submit_background", lambda rid: None)
    result = client.post(STUDIO + "/tasks", json={
        "regions": ["新加坡"], "skeleton_pool": ["S05", "S13"], "skeleton_mode": "random",
        "host_share_tenths": 5, "variants_per_region": 4,
    })
    assert result.status_code == 200, result.text
    jobs = [task["jobs"][0] for task in result.json()["tasks"]]
    assert Counter(j["role_mode"] for j in jobs) == {"host": 2, "visitor": 2}
    assert all(j["role_mode"] == j["skeleton_snapshot"]["roleMode"] for j in jobs)
