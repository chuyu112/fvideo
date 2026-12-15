"""Offline coverage for Studio's temporary, reference-guided writing templates."""
from __future__ import annotations

from collections import Counter

import pytest

from tests.test_copy_studio import desktop as desktop
from tests.test_copy_studio import submit, writer
from tests.test_narrative_skeletons import STUDIO, _copy
from workflows import shihuaji_assets as assets

AXES = ("hook", "pace", "conversion")
INTENTS = {"评论": "category", "询价": "quote", "到店": "location"}
UPLOAD = "U0123456789abcdef"


def reference(source="P04", goal="询价", axes=AXES):
    """Match the desktop payload, without needing the user's private Jade media."""
    version = {"P04": "长版", "N04": "短版"}.get(source, "")
    number = 97 if source == UPLOAD else 4
    tag = "仿创 · " + (f"第{number}套" if source == UPLOAD else f"{source} {version}")
    ref = {
        "id": source, "templateNo": number, "versionLabel": version, "duration": 25.9 if source == "N04" else 30.9,
        "shotCount": 17 if source == "N04" else 19, "verified": source != UPLOAD,
        "sha256": {"P04": "a" * 64, "N04": "b" * 64}.get(source, UPLOAD[1:] * 4),
        "hook": {"P04": "先埋挑货地点的谜面", "N04": "先抛出能数清的选款悬念"}.get(source, "揭布展示手镯"),
        "pace": {"P04": "全景慢推到同款细节", "N04": "短类比后迅速切柜台"}.get(source, "从托盘跳切到手腕"),
        "conversion": "请观众用一个词说出挑选意愿", "proof": "同腕对照条宽",
        "hookType": "悬念", "angle": "先提出选择再实拍对比", "axes": list(axes), "goal": goal,
    }
    return {
        "id": f"S9{number:05d}{2 if source == 'N04' else 1}", "name": tag, "shortTag": tag + " · " + goal,
        "family": "C", "themeId": "showroom", "roleMode": "any", "enabled": True, "allowSuperCodename": False,
        "brandRevealPolicy": "either", "dialogueMode": "single", "marketFit": {"avoid": []},
        "mechanism": "通过实物对照回答首句疑问",
        "guestLogic": {"motive": "挑翡翠", "tension": "如何挑", "evidence": "实物", "emotionArc": "好奇到选择"},
        "pivotLogic": {"turningReason": "亲眼观察", "preferredDevices": ["reveal", "anchor"]},
        "spokespersonLogic": {
            "preferredTrustLevers": ["同光线实拍"], "promise": "选到合适的", "ctaIntent": [INTENTS[goal]],
        },
        "generatorQuestions": ["怎么留人", "怎么演示"], "referenceOriginals": [source], "jadeReference": ref,
    }


def install_writer(provider, goal="询价"):
    """Simulate only model responses. Capture and verify the actual prompts separately."""
    count = Counter()

    def make_copy(prompt):
        market = "台湾" if "目标市场：台湾" in prompt else "新加坡"
        n = count[market]
        count[market] += 1
        sample = _copy({}, n)
        guest = sample["guest_copy"].replace("新加坡", market)
        close = {
            "询价": "想问哪款的价格，留言说宽版或窄版。",
            "评论": "更喜欢哪一只，留言选宽版或窄版。",
            "到店": "想来试戴的朋友，留言问展厅位置。",
        }[goal] + "拾花集珠宝，拾花集里，拾美好。"
        sample.update(guest_copy=guest, spokesperson_copy=close, hook=sample["hook"].replace("新加坡", market),
                      copywriting=guest + sample["pivot_line"] + close,
                      cta_keyword="位置" if goal == "到店" else "宽版")
        return sample

    provider.response_factory = writer(make_copy)


def check_prompts(calls, sk):
    ref = sk["jadeReference"]
    assert calls
    for call in calls:
        prompt = call.payload["prompt"]
        assert ref["id"] in prompt and ref["goal"] in prompt
        assert "花花" in prompt
        for axis in AXES:
            assert (ref[axis] in prompt) == (axis in ref["axes"])
        assert (ref["proof"] in prompt) == ("pace" in ref["axes"])
        assert ("保留【当地街景地标】开场" in prompt) == bool({"hook", "pace"}.intersection(ref["axes"]))
        if call.node_name.startswith("copy_"):
            assert "发最新翡翠图册/画册" not in prompt
            assert "收口留口令" not in prompt
            assert f"以{ref['goal']}为唯一转化目标" in prompt
        else:
            assert call.node_name.startswith("prompt_")
            if "hook" in ref["axes"] or "pace" in ref["axes"]:
                assert "开场画面骨架【" not in prompt


@pytest.mark.parametrize(("source", "goal", "axes"), [
    ("P04", "到店", AXES), ("N04", "评论", ("pace",)), (UPLOAD, "询价", ("hook", "conversion")),
    ("P04", "评论", ("conversion",)),
])
def test_same_cut_and_selected_axes_survive_rewrites(desktop, source, goal, axes):
    client, _, provider = desktop
    sk = reference(source, goal, axes)
    install_writer(provider, goal)
    [(job, url)] = submit(client, skeleton_pool=[sk], two_stage_copy=True)
    assert job["status"] == "planned", job.get("error")
    assert job["skeleton_id"] == sk["id"] and job["skeleton_short_tag"] == sk["shortTag"]
    assert job["creative_brief"]["cta_intent"] == INTENTS[goal]
    assert provider.call_count == 2
    check_prompts(provider.calls, sk)
    pinned = job["skeleton_snapshot"]["jadeReference"]
    for payload in ({"skeleton_id": sk["id"]}, {"only_stage2": True}, {}):
        begin = provider.call_count
        result = client.post(url + "/regenerate-copy", json=payload)
        assert result.status_code == 200, result.text
        updated = result.json()["job"]
        assert updated["id"] == job["id"] and updated["status"] == "planned"
        assert updated["role_mode"] == job["role_mode"] and updated["region"] == "新加坡"
        assert updated["opening_shot_id"] == job["opening_shot_id"]
        assert updated["skeleton_snapshot"]["jadeReference"] == pinned
        assert updated["skeleton_id"] == sk["id"]
        assert updated["video_prompt"] and updated["copywriting"] and updated["duration"] == 25
        only_shots = bool(payload.get("only_stage2"))
        assert (updated["copywriting"] == job["copywriting"]) == only_shots
        assert provider.call_count - begin == (1 if only_shots else 2)
        check_prompts(provider.calls[begin:], sk)
        job = updated


def test_multi_region_batch_reuses_queue_and_leaves_template_mode_unchanged(desktop):
    client, _, provider = desktop
    library = assets.load_skeleton_library()
    sk = reference()
    install_writer(provider)
    rows = list(submit(client, skeleton_pool=[sk], two_stage_copy=True, regions=["新加坡", "台湾"],
                       variants_per_region=2, host_share_tenths=5))
    assert len(rows) == len({job["id"] for job, _ in rows}) == 4
    assert Counter(job["role_mode"] for job, _ in rows) == {"host": 2, "visitor": 2}
    assert Counter(job["region"] for job, _ in rows) == {"新加坡": 2, "台湾": 2}
    for job, url in rows:
        assert job["status"] == "planned", job.get("error")
        assert job["region"] in job["hook"]
        assert job["skeleton_id"] == sk["id"]
        ref = job["skeleton_snapshot"]["jadeReference"]
        calls = [call for call in provider.calls if call.run_id == url.split("/")[-3]]
        assert len(calls) == 2
        check_prompts(calls, sk)
        assert all(ref["writingAngle"] in call.payload["prompt"] for call in calls)
        role = "主理人" if job["role_mode"] == "host" else "访客"
        assert role in calls[0].payload["prompt"]
    for market in {"新加坡", "台湾"}:
        refs = [job["skeleton_snapshot"]["jadeReference"] for job, _ in rows if job["region"] == market]
        assert {ref["variant"] for ref in refs} == {1, 2}
        assert len({ref["writingAngle"] for ref in refs}) == 2
    assert assets.load_skeleton_library() == library
    # Switch back to templates in the same runtime. No stale reference or CTA should leak.
    provider.response_factory = writer(lambda _: _copy({}))
    [(plain, _)] = submit(client)
    assert plain["status"] == "planned" and "jadeReference" not in plain["skeleton_snapshot"]
    assert "发最新翡翠图册/画册" in provider.calls[-2].payload["prompt"]
    assert all("爆款仿创" not in call.payload["prompt"] for call in provider.calls[-2:])
    batches = client.get(STUDIO + "/batches").json()["batches"]
    assert {j["id"] for batch in batches for j in batch["jobs"]} == {plain["id"], *(j["id"] for j, _ in rows)}


@pytest.mark.parametrize("seconds", [8, 9, 15, 25])
def test_goal_respects_short_duration_boundary(offline_studio, seconds):
    sk = reference(goal="询价")
    prompt = assets.build_stage1_copywriter_prompt(
        profile=assets.get_region_profile("台湾"), skeleton=sk, library_meta=assets.load_skeleton_library(),
        recent_history=[], batch_used_briefs=[], duration=seconds, auto_duration=False, min_duration=seconds,
    )
    assert sk["jadeReference"]["hook"] in prompt
    assert ("以询价为唯一转化目标" in prompt) == (seconds > 8)
    assert ("不另加留言引导" in prompt) == (seconds <= 8)
    assert ("保留【当地街景地标】开场" in prompt) == (seconds > 8)
    assert "收口留口令" not in prompt


@pytest.mark.parametrize("patch", [{"axes": []}, {"goal": "任意"}, {"id": "bad/id"}, {"pace": ""}])
def test_bad_reference_never_falls_back_to_random_template(desktop, patch):
    client, _, provider = desktop
    sk = reference()
    sk["jadeReference"].update(patch)
    result = client.post(STUDIO + "/tasks", json={
        "regions": ["新加坡"], "plan_only": True, "skeleton_mode": "sequential", "skeleton_pool": [sk],
    })
    assert result.status_code == 422
    assert not client.get(STUDIO + "/batches").json()["batches"]
    assert not provider.calls

def test_long_cut_can_be_rewritten_after_the_short_cut_is_queued(desktop):
    client, _, provider = desktop
    install_writer(provider)
    long, short = reference("P04"), reference("N04")
    [(first, first_url)] = submit(client, skeleton_pool=[long])
    [(second, second_url)] = submit(client, skeleton_pool=[short])
    assert first["skeleton_id"] != second["skeleton_id"]
    assert first["id"] != second["id"]
    assert first["status"] == second["status"] == "planned"
    check_prompts(provider.calls[:2], long)
    check_prompts(provider.calls[2:4], short)
    result = client.post(first_url + "/regenerate-copy", json={"skeleton_id": long["id"]})
    assert result.status_code == 200, result.text
    check_prompts(provider.calls[4:], long)
    for call in provider.calls[4:]:
        assert short["jadeReference"]["hook"] not in call.payload["prompt"]
    second_after = client.get(second_url.rsplit("/jobs/", 1)[0]).json()["batch"]["jobs"][0]
    assert second_after["copywriting"] == second["copywriting"]
    assert second_after["skeleton_snapshot"] == second["skeleton_snapshot"]


def test_single_uploaded_template_supports_full_twenty_slot_batch(desktop, monkeypatch):
    client, runtime, provider = desktop
    monkeypatch.setattr(runtime.scheduler, "submit_background", lambda rid: None)
    sk = reference(UPLOAD)
    result = client.post(STUDIO + "/tasks", json={
        "regions": ["台湾"], "plan_only": True, "two_stage_copy": True, "skeleton_mode": "sequential",
        "skeleton_start_index": 0, "skeleton_pool": [sk], "variants_per_region": 20, "host_share_tenths": 7,
    })
    assert result.status_code == 200, result.text
    tasks = result.json()["tasks"]
    assert len(tasks) == 20
    states = [client.portal.call(runtime.store.get_run, task["id"])["state"] for task in tasks]
    assert Counter(s["task_role_mode"] for s in states) == {"host": 14, "visitor": 6}
    refs = [s["task_skeleton"]["jadeReference"] for s in states]
    assert {ref["id"] for ref in refs} == {UPLOAD}
    assert {ref["variant"] for ref in refs} == set(range(1, 21))
    assert len({ref["writingAngle"] for ref in refs}) == 20
    assert not provider.calls


def test_wrong_brand_and_generic_catalogue_cta_are_corrected_before_storyboarding():
    from workflows.jade_remix import copy_feedback
    ref = reference("P04", "到店")["jadeReference"]
    assert len(copy_feedback(ref, {"copywriting": "老彭带你逛锦蝉珠宝，留言领画册。"}, 20)) == 2
    assert copy_feedback(ref, {"copywriting": "来试戴，想知道位置就在下方留言。拾花集珠宝。"}, 20) == []
    assert copy_feedback(ref, {"copywriting": "來試戴，想知道位置就在下方留言。拾花集珠寶。"}, 20) == []
    assert copy_feedback(ref, {"copywriting": "想看就留言，發你最新圖冊。"}, 24)
    assert copy_feedback(ref, {"copywriting": "看看手鐲的條寬。"}, 8) == []
