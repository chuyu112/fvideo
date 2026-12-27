"""Exercise the actual desktop endpoints without model or video charges."""
import re
from datetime import UTC, datetime

import pytest

from kernel.models import CapabilityResult
from tests.test_copy_studio import desktop  # noqa: F401
from tests.test_narrative_skeletons import STUDIO, _wait_batch
from workflows import free_copy, free_topics, storyboard_format
from workflows.shihuaji import ready_copy_issues

NOW = datetime(2026, 12, 1, 5, 30, tzinfo=UTC)


def test_local_day_and_season_follow_place():
    toronto = free_copy.local_context("加拿大", now=NOW)
    vancouver = free_copy.local_context("加拿大", "温哥华", now=NOW)
    assert (toronto["date"], toronto["season"]) == ("2026-12-01", "冬季")
    assert (vancouver["date"], vancouver["season"]) == ("2026-11-30", "秋季")
    assert free_copy.local_context("新西兰", now=NOW)["season"] == "夏季"
    assert free_copy.local_context("新加坡", now=NOW)["season"] == "热带全年温暖"
    assert free_copy.local_context("奥克兰", now=NOW)["region_id"] == "nz"
    assert free_copy.local_context("澳大利亚珀斯", now=NOW)["timezone"] == "Australia/Perth"
    assert free_copy.local_context("未知地点", now=NOW)["timezone"] == "device"


def test_heart_is_a_visual_cue_on_the_matching_line_and_preserves_script():
    prompt = (
        "【逐镜分镜】\n镜头 1（0–3 秒）：花花举起爱心吊坠。\n花花画外音：「喜欢这一只吗？」\n"
        "镜头 2（3–6 秒）：她笑了。\n花花画外音：「喜欢的点个小心心。」\n"
        "镜头 3（6–9 秒）：柜台近景。\n花花画外音：「底下留言看实拍。」"
    )
    with_cue = free_copy.ensure_heart_shot(prompt)
    assert with_cue.index("镜头 2") < with_cue.index("手绘红心") < with_cue.index("喜欢的点个小心心")
    assert storyboard_format.VOICE_RE.findall(with_cue) == storyboard_format.VOICE_RE.findall(prompt)
    assert storyboard_format.SHOT_RE.findall(with_cue) == storyboard_format.SHOT_RE.findall(prompt)
    assert free_copy.ensure_heart_shot(with_cue) == with_cue
    original = prompt.replace("她笑了。", "她看向镜头，比了个心。")
    assert free_copy.ensure_heart_shot(original) == original


def test_silent_shot_can_invite_a_heart_without_adding_speech_or_covering_comments():
    prompt = (
        "【逐镜分镜】\n镜头 1（0–3 秒）：花花回头一笑。\n无台词\n"
        "镜头 2（3–6 秒）：镜头拉远。\n花花画外音：「评论区写下你的圈口。」"
    )
    with_cue = free_copy.ensure_heart_shot(prompt)
    assert "点小心心" in with_cue.partition("无台词")[0]
    assert with_cue.partition("无台词")[2] == prompt.partition("无台词")[2]


def test_no_animated_sticker_over_a_natural_reaction():
    prompt = (
        "全片无点赞动画。\n【逐镜分镜】\n镜头 1（0–3 秒）：花花抬手。\n花花画外音：「先戴上。」\n"
        "镜头 2（3–6 秒）：两只手腕并排。\n花花画外音：「好看吗？」\n"
        "镜头 3（6–9 秒）：镜头拉远。\n花花画外音：「底下告诉我。」"
    )
    with_cue = free_copy.ensure_heart_shot(prompt)
    assert "手绘红心" not in with_cue
    assert with_cue.index("镜头 2") < with_cue.index("比心") < with_cue.index("好看吗")


def _candidates():
    return {"candidates": [
        {"subject": subject, "audience": "想给自己添一件喜欢的翡翠", "reason": reason,
         "reply": reply, "reference_id": case_id, "companion_id": other}
        for subject, reason, reply, case_id, other in [
            ("姐妹聚会的合照", "想试试镜头里的耳环", "能看一对短一点的吗？", "U03", "V02"),
            ("聚餐时换一只吊坠", "让旧衣服有新搭配", "配黑色好看吗？", "V12", "U01"),
            ("原本只是陪朋友逛", "进了展厅反倒自己先看中了", "在哪里看？", "V03", "U02"),
        ]
    ]}


def _writer(lines, calls):
    async def respond(req):
        calls.append(req)
        if req.node_name.startswith("topic_"):
            data = _candidates()
        elif req.node_name.startswith("copy_"):
            data = {"title": "来电", "copywriting": lines}
        else:
            text = req.payload["prompt"].split("定稿\n")[-1].split("\n请修复")[0].strip()
            duration = int(re.search(r"、(\d+) 秒的短视频", req.payload["prompt"])[1])
            shots = []
            rows = text.splitlines()
            for i, line in enumerate(rows, 1):
                role, _, speech = line.partition("：")
                if not speech:
                    role, speech = "花花", line
                shots.append({"end_sec": duration*i/len(rows), "visual": "镜头跟着手慢慢向前。",
                              "voice": role+"画外音", "speech": speech})
            data = {"video_prompt": {"setup": "由窗外转向柜台。", "shots": shots}}
        return CapabilityResult(provider="agy.neon4", status="completed", data=data)
    return respond


def _create(client, **kwargs):
    resp = client.post(STUDIO+"/tasks", json={"regions": ["加拿大"], "duration": 30, "plan_only": True, **kwargs})
    assert resp.status_code == 200, resp.text
    for t in resp.json()["tasks"]:
        b = _wait_batch(client, t["id"])
        [job] = b["jobs"]
        yield job, f"{STUDIO}/batches/{t['id']}/jobs/{job['id']}"


@pytest.mark.parametrize(("bad", "good", "reason"), [
    ("花花站在门头前，身旁摆满展厅图中的玻璃展柜。", "花花在门头外迎镜，硬切到展厅内的玻璃展柜。", "把门头和"),
    ("花花右手腕同时佩戴手表和手镯。", "花花右腕戴表，左腕戴镯。", "不能同腕或融合"),
    ("花花的手表与手镯融合。", "花花先摘下手表再在右腕戴手镯。", "不能同腕或融合"),
])
def test_free_shots_retry_visual_conflicts_and_block_invalid_edits(desktop, bad, good, reason):  # noqa: F811
    client, _, provider = desktop
    calls = []
    copy = "你说门头和展厅在哪儿？手表和手镯能叠戴吗？"
    writer = _writer(copy, calls)
    pictures = iter((bad, good))

    async def respond(req):
        result = await writer(req)
        if req.node_name.startswith("prompt_"):
            result.data["video_prompt"]["shots"][0]["visual"] = next(pictures)
        return result

    provider.response_factory = respond
    [(job, url)] = _create(client, free_copy=True)
    assert job["status"] == "planned", job.get("error")
    assert len(calls) == 4 and reason in calls[-1].payload["prompt"].partition("请修复分镜")[2]
    assert job["copywriting"] == copy and good in job["video_prompt"]
    assert not ready_copy_issues(job)
    edited = dict(job, video_prompt=job["video_prompt"].replace(good, bad))
    assert any(reason in issue for issue in ready_copy_issues(edited))
    response = client.patch(url, json={"video_prompt": edited["video_prompt"], "sync_prompt": False})
    assert response.json()["job"]["copy_review_pending"]
    rejected = client.post(url.split("/jobs/")[0] + "/produce", json={})
    assert rejected.status_code == 422 and reason in rejected.json()["detail"]
    assert len(calls) == 4


def test_free_copy_all_steps_and_edit(desktop, monkeypatch):  # noqa: F811
    client, _, provider = desktop
    monkeypatch.setattr("server.studio_api._utc_now", lambda: NOW.isoformat())
    calls = []
    text = "客人：等等！\n花花：窗邊那隻？"
    provider.response_factory = _writer(text, calls)
    [(job, url)] = _create(client, free_copy=True, free_copy_place="温哥华", brand_brief="不能漏掉此旧口号")
    assert job["status"] == "planned", job.get("error")
    assert len(calls) == 3
    assert calls[0].output_schema == free_topics.TOPIC_SCHEMA
    assert "过年看展与图册" in calls[0].payload["prompt"] and "纸巾留镯" in calls[0].payload["prompt"]
    assert job["topic_plan"]["subject"] == "姐妹聚会的合照"
    assert job["topic_plan"]["reference"] == "用户改稿 · 新加坡 · 合照里最好找的姐姐\n道阳追石 · 新加坡 · 老板再说一遍"
    for req in calls[1:]:
        for case_id in ("V02", "U03"):
            case = free_topics.references()[case_id]
            assert case["scene"] in req.payload["prompt"] and case["signal"] in req.payload["prompt"]
    assert len(job["topic_plan"]["alternatives"]) == 2 and job["stage_timings"]["topic_sec"] >= 0
    assert job["skeleton_id"] == "FREE" and job["copywriting"] == text
    assert all("点小心心" in c.payload["prompt"] for c in calls)
    assert job["video_prompt"].count("点小心心") == 1
    from transports.media_pool import MediaProcessPool
    subs = MediaProcessPool.build_subtitle_files(
        region="加拿大", zh_text=text, duration=job["duration"], ratio="9:16",
        video_prompt=job["video_prompt"], include_ass=False,
    )["zh.srt"]
    assert "客人" not in subs and "花花" not in subs and "等等" in subs and "窗" in subs
    assert "小心心" not in subs
    assert job["local_context"]["date"] == "2026-11-30"
    assert not ready_copy_issues(job)
    assert "花花连续口播" not in job["video_prompt"] and "花花独播" not in job["video_prompt"]
    assert "像在柜台边" not in job["video_prompt"]
    assert ready_copy_issues(dict(job, video_prompt=job["video_prompt"].replace("客人画外音", "花花画外音")))
    req = calls[1]
    assert not req.input_files
    prompt = req.payload["prompt"]
    assert "温哥华" in prompt and "秋季" in prompt and "海外华人大姐姐" in prompt
    assert job["topic_plan"]["subject"] in prompt and job["topic_plan"]["reply"] in prompt
    assert "聚餐时换一只吊坠" not in prompt and "过年看展与图册" not in prompt
    assert "能看一对短一点的吗" not in job["video_prompt"]
    assert job["duration"] == 4
    assert "扩大曝光" in prompt and "开口" in prompt and "私信" not in prompt and "全由你决定" in prompt
    assert not any(x in prompt for x in ("此旧口号", "拾美好", "目标字数", "三段", "窗边", "26秒", "26 秒"))
    assert set(req.output_schema["required"]) == {"title", "copywriting"}
    changed = "客人：等等！\n花花：哪一隻？"
    response = client.patch(url, json={"copywriting": changed, "sync_mode": "rewrite", "sync_prompt": True})
    assert response.status_code == 200, response.text
    current = response.json()["job"]
    assert current["copywriting"] == changed
    assert "像在柜台边" not in current["video_prompt"]
    assert not ready_copy_issues(current), current.get("quality_notes")
    response = client.post(url+"/regenerate-copy", json={"only_stage2": True, "copywriting": "等等！"})
    assert response.status_code == 200, response.text
    assert response.json()["job"]["copywriting"] == "等等！"
    assert response.json()["job"]["topic_plan"] == job["topic_plan"]
    assert sum(c.node_name.startswith("topic_") for c in calls) == 1
    assert "点小心心" in response.json()["job"]["video_prompt"]
    response = client.post(url+"/regenerate-copy", json={"free_copy": True})
    assert response.status_code == 200, response.text
    assert response.json()["job"]["local_context"]["place"] == "温哥华"
    assert response.json()["job"]["topic_plan"]["subject"] == "聚餐时换一只吊坠"
    assert job["topic_plan"]["subject"] in calls[-3].payload["prompt"]
    assert response.json()["job"]["copywriting"] == text
    assert "点小心心" in response.json()["job"]["video_prompt"]
    assert free_copy.instructions() in calls[-2].payload["prompt"]


@pytest.mark.parametrize("text", [
    "留言 1", "评论区扣666", "評論區打個９９９", "底下写一二三", "想看请私 信。", "私訊花花",
    "私聊", "DM我", "留下电话", "加我的微信", "评论区扣一",
])
def test_only_public_comments_or_supported_codes(text):
    assert free_copy.channel_issue(text)


@pytest.mark.parametrize("text", [
    "想看哪只？底下留言。", "姐姐们，评论区扣111。", "底下留言「８８８」。", "平安扣一只。",
    "六十五圈口不好找。", "评论区写下你的圈口。", "50后到80后的姐姐们，等一下。",
    "评论区写下65圈口。", "评论区写下1000元预算。", "扣一颗扣子", "想问地址的在底下留言一声。",
])
def test_contact_check_leaves_the_story_alone(text):
    assert free_copy.channel_issue(text) is None


def test_comment_guidance_reaches_retry_and_preflight(desktop):  # noqa: F811
    client, _, provider = desktop
    calls = []
    good = "姐姐，想看哪一只？在底下留言。"

    async def generate(req):
        retry = any(c.node_name.startswith("copy_") for c in calls)
        return await _writer(good if retry else "评论区扣1。", calls)(req)

    provider.response_factory = generate
    [(job, url)] = _create(client, duration=45, min_duration=45, auto_duration=False, model_id="happywan")
    assert len(calls) == 4 and "只选 111 或 888" in calls[2].payload["prompt"]
    assert job["copywriting"] == good and 4 <= job["duration"] < 30
    assert not ready_copy_issues(job)
    for key in ("title", "copywriting", "video_prompt"):
        assert ready_copy_issues({**job, key: "加微信"})
    assert ready_copy_issues({**job, "duration": 31})
    changed = "这只镯子你先别摘。" * 6
    response = client.patch(url, json={"copywriting": changed, "sync_mode": "rewrite", "sync_prompt": True})
    assert response.status_code == 200, response.text
    assert job["duration"] < response.json()["job"]["duration"] <= 30
    assert not ready_copy_issues(response.json()["job"])


@pytest.mark.parametrize("model,limit", [("happywan", 30), ("dreamina_wan_3_0", 15)])
def test_duration_tracks_model_and_copy(desktop, model, limit):  # noqa: F811
    client, _, provider = desktop
    calls = []
    provider.response_factory = _writer("姐姐先别摘。" * limit, calls)
    [(job, _)] = _create(client, duration=45, model_id=model)
    assert job["status"] == "planned" and job["duration"] == limit
    assert f"{limit} 秒" in calls[0].payload["prompt"]
    assert not ready_copy_issues(job)


def test_oversize_draft_preserved_after_one_retry(desktop):  # noqa: F811
    client, _, provider = desktop
    calls = []
    text = "我今天有话想说。" * 60
    provider.response_factory = _writer(text, calls)
    [(job, url)] = _create(client)
    assert job["skeleton_id"] == "FREE"
    assert job["copywriting"] == text and not job["video_prompt"] and len(calls) == 3
    assert job["status"] == "failed" and "保留" in job["detail"]
    edit = client.patch(url, json={"copywriting": text + "明天也有。", "sync_prompt": False})
    assert edit.status_code == 200, edit.text
    assert edit.json()["job"]["copywriting"] == text + "明天也有。"


@pytest.mark.parametrize("model,provider_id", [("gpt-6.3-astra", "codex.local"), ("grok:grok-4.7", "grok.build")])
def test_one_brief_shared_across_routes(desktop, model, provider_id):  # noqa: F811
    from tests.mock_providers import MockSuccessProvider
    client, rt, _ = desktop
    calls = []
    mock = MockSuccessProvider(provider_id, cost_usd=0, response_factory=_writer("等一下。", calls))
    rt.router.register_provider(provider_id, mock)
    rt.router.reload_from_yaml()
    [(job, _)] = _create(client, llm_model=model, free_copy=True)
    assert job["status"] == "planned", job.get("error")
    assert calls[1].payload["prompt"] == free_copy.prompt(job["local_context"], plan=job["topic_plan"])
    assert "扩大曝光" in calls[0].payload["prompt"] and "只在公开评论区接话" in calls[0].payload["prompt"]


def test_same_instant_free_tasks_share_location_with_the_wardrobe(desktop, monkeypatch, tmp_path):  # noqa: F811
    client, _, provider = desktop
    now = datetime(2026, 12, 25, 13, 30, tzinfo=UTC)
    monkeypatch.setattr("server.studio_api._utc_now", lambda: now.isoformat())
    calls = []
    text = "妈，你怎么还没睡？"
    provider.response_factory = _writer(text, calls)
    clothes = []
    for name in ["羊绒大衣", "真丝无袖裙"]:
        path = tmp_path / (name + ".png")
        path.write_bytes(name.encode())
        clothes.append({"name": name, "path": str(path)})
    jobs = list(_create(client, regions=["加拿大", "奥克兰"], protagonist_wardrobe=clothes))
    assert len(jobs) == 2
    for (job, _), season, date, outfit in zip(
        jobs, ["冬季", "夏季"], ["2026-12-25", "2026-12-26"], clothes, strict=True,
    ):
        assert job["status"] == "planned", job.get("error")
        assert job["copywriting"] == text and "拾美好" not in job["video_prompt"]
        assert job["outfit_path"] == outfit["path"]
        context = job["local_context"]
        assert context["season"] == season and context["date"] == date
        expected = free_copy.prompt(context, plan=job["topic_plan"])
        assert any(r.payload["prompt"] == expected and not r.input_files for r in calls)


def test_no_slogan_or_fixed_acting_inserted_on_video_handoff(desktop, monkeypatch, tmp_path):  # noqa: F811
    from pathlib import Path

    from kernel.models import CapabilityType

    client, rt, provider = desktop
    refs = {}
    for slot in ("protagonist", "lobby", "reference_audio"):
        path = tmp_path / slot
        path.write_bytes(b"test reference")
        refs[slot] = str(path)
    calls = []
    provider.response_factory = _writer("妈妈：等等！\n女儿：怎么啦？", calls)
    execute = rt.executor.execute
    submitted = []

    async def mock_media(req, budget_state):
        if req.capability == CapabilityType.LLM_STRUCTURED:
            return await execute(req, budget_state)
        if req.capability == CapabilityType.MEDIA_PROCESS:
            return CapabilityResult(status="completed", provider="test", data={"passed": True})
        assert req.capability == CapabilityType.VIDEO_GENERATE
        if req.payload.get("action") == "upload_refs":
            data = {"project_id": req.run_id, "uploaded_refs": refs}
        else:
            submitted.append(req.payload["prompt"])
            out = Path(req.payload["output_path"])
            out.write_bytes(b"mock video")
            data = {"output_path": str(out)}
        return CapabilityResult(status="completed", provider="test", data=data)

    monkeypatch.setattr(rt.executor, "execute", mock_media)
    [(job, url)] = _create(client, references=refs, normalize_loudness=False)
    assert job["status"] == "planned", job.get("error")
    batch_url = url.partition("/jobs/")[0]
    resp = client.post(batch_url + "/produce", json={"only_job_id": job["id"]})
    assert resp.status_code == 200, resp.text
    result = _wait_batch(client, batch_url.rsplit("/", 1)[1])
    assert len(submitted) == 1, result["jobs"][0].get("error")
    assert "妈妈画外音" in submitted[0] and "女儿画外音" in submitted[0]
    assert "点小心心" in submitted[0]
    assert not any(w in submitted[0] for w in ("像在柜台边", "拾美好", "花花连续口播", "花花独播"))


def test_case_library_and_topic_gate():
    cases = free_topics.references()
    assert set(cases) == {
        *(f"V{n:02d}" for n in range(1, 13)), *(f"U{n:02d}" for n in range(1, 7)), *(f"N{n:02d}" for n in range(1, 8))
    }
    assert "老彭" in cases["V03"]["source"] and "张圆圆" in cases["V12"]["source"]
    assert cases["V11"]["source"] == "昭仪珠宝" and "未实测" in cases["U02"]["signal"]
    assert free_topics.validate(_candidates(), cases) == []
    for field, value in (
        ("reply", "加微信"), ("subject", "  "), ("reference_id", "V99"), ("reference_id", "N04"),
        ("companion_id", "V04"), ("companion_id", "N05"), ("companion_id", "U77"),
    ):
        data = _candidates()
        data["candidates"][1][field] = value
        assert free_topics.validate(data, cases)
    data = _candidates()
    data["candidates"][0]["subject"] = "原本，只是陪朋友逛！"
    assert free_topics.validate(data, cases)
    assert free_topics.validate({"candidates": []}, cases)


def test_local_life_is_an_option_in_topic_writing_and_shots():
    context = free_copy.local_context("新加坡", now=NOW)
    cases = free_topics.references()
    notes = free_topics.prompt(context, cases, [], variant=1, ceiling=30)
    assert cases["N02"]["lesson"] in notes and "包括备选题" in notes
    assert cases["N05"]["lesson"] in notes and "一听就懂" in notes
    assert cases["U02"]["lesson"] in notes and cases["U03"]["lesson"] in notes
    assert cases["N06"]["lesson"] in notes and cases["U04"]["lesson"] in notes
    assert "最好找的就是我" in notes
    assert all(c["scene"] in notes for key, c in cases.items() if not key.startswith("N"))
    # A real local habit can drive a story. Neither the old scene nor a specific word is banned.
    rows = _candidates()
    rows["candidates"][0].update(subject="巴刹回来，姐姐又替妹妹挑了一份", reason="留一份给妹妹")
    assert not free_topics.validate(rows, cases)
    plan = free_topics.choose(rows["candidates"], cases, [])
    brief = free_copy.prompt(context, plan=plan)
    assert "为自己做选择" in brief and "可以换掉或删掉" in brief
    assert "直接、明白，听一遍就懂" in brief and "心情和生活经验" not in brief
    assert "姐姐自己挑、自己试戴" in brief and "观音、佛公、平安扣" in brief
    assert "留一份给妹妹" in brief and "虎口" not in brief
    item = {"duration": 20, "local_context": context, "topic_plan": plan, "copywriting": "我想替妹妹挑一只。"}
    shots = free_copy.storyboard_prompt(item, "9:16")
    assert "定稿已舍弃的情节不要再补拍" in shots and shots.endswith(item["copywriting"])
    assert "姐姐本人挑选、试戴" in shots
    assert "手镯" not in shots and "右腕戴表" not in shots
    item["copywriting"] = "这只手镯我想戴着看看。"
    assert "手表与手镯不能同腕" in free_copy.storyboard_prompt(item, "9:16")


def test_selected_examples_follow_the_actual_job_and_allow_previous_single_reference_jobs():
    cases = free_topics.references()
    context = free_copy.local_context("加拿大", now=NOW)
    row = _candidates()["candidates"][0]
    row.update(subject="加拿大的姐姐看过来", reference_id="U06", companion_id="V03")
    plan = free_topics.choose([row], cases, [])
    item = {"duration": 22, "local_context": context, "topic_plan": plan, "copywriting": "今天跟大家说两件事。"}
    for text in (free_copy.prompt(context, plan=plan), free_copy.storyboard_prompt(item, "9:16")):
        assert cases["U06"]["scene"] in text and cases["V03"]["scene"] in text
        assert cases["V03"]["signal"] in text and cases["U05"]["scene"] not in text
    del plan["companion_id"]
    assert cases["U06"]["scene"] in free_copy.prompt(context, plan=plan)
    plan["reference_id"] = "missing"
    assert "本题借鉴的原稿" not in free_copy.prompt(context, plan=plan)


def test_variety_uses_story_and_product_history_without_a_product_schedule():
    cases = free_topics.references()
    rows = _candidates()["candidates"]
    assert free_topics.choose(rows, cases, [])["subject"] == "姐妹聚会的合照"
    assert free_topics.choose(rows, cases, ["試戴耳環"])["subject"] == "聚餐时换一只吊坠"
    prior = {"送自己的礼物": {"subject": "送自己的礼物", "reason": "周末试戴耳钉"}}
    plan = free_topics.choose(rows, cases, ["送自己的礼物", "吊坠配旧衣裳"], prior_plans=prior)
    assert plan["subject"] == "原本只是陪朋友逛"
    # A genuinely new angle still works if the other choices have both already run.
    plan = free_topics.choose(rows, cases, [rows[2]["subject"], rows[1]["subject"], "翡翠耳钉"])
    assert plan and plan["subject"] == rows[0]["subject"]


def test_topics_distinguish_pendant_motifs_and_multi_item_looks():
    def focus(subject):
        return free_topics.product_focus({"subject": subject})

    items = ("吊坠", "耳饰", "戒指", "手镯", "观音吊坠", "佛公吊坠", "平安扣")
    assert len({focus(item) for item in items} - {""}) == len(items)
    assert focus("吊坠配耳饰") == focus("耳環配吊墜") != focus("耳釘")
    assert focus("平安扣配戒指") != focus("平安扣")
    assert focus("佛公") == focus("笑佛吊墜")


def test_local_reference_is_a_preference_not_a_repeated_script():
    cases = free_topics.references()
    rows = _candidates()["candidates"]
    rows[2].update(subject="姐姐，大衣先别脱", reason="镜头跟着姐姐挑胸针", reference_id="U06", companion_id="V03")
    first = free_topics.choose(rows, cases, [], region_id="ca")
    assert first["subject"] == rows[2]["subject"]
    assert free_topics.choose(rows, cases, [], region_id="sg")["subject"] == rows[0]["subject"]
    assert free_topics.choose(rows, cases, ["昨天看过胸针"], region_id="ca")["subject"] == rows[0]["subject"]
    previous = {"来聊两件事": dict(first, subject="来聊两件事", reason="现场逛展")}
    assert free_topics.choose(rows, cases, list(previous), prior_plans=previous, region_id="ca") == (
        free_topics.choose(rows, cases, [], region_id="sg")
    )
    assert free_topics.choose(rows, cases, [], region_id="au")["subject"] == rows[0]["subject"]


def test_same_product_in_three_different_scenes_gets_a_rewrite():
    cases = free_topics.references()
    data = _candidates()
    for row, subject in zip(data["candidates"], ("我试的镯子", "一对玉鐲", "圈口到底怎么量"), strict=True):
        row["subject"] = subject
    assert "同一类货品" in free_topics.validate(data, cases)[0]
    data["candidates"][2]["subject"] = "陪姐妹逛展"
    assert not free_topics.validate(data, cases)


@pytest.mark.asyncio
async def test_parallel_topic_reservations_persist_and_deduplicate(tmp_path):
    import asyncio

    from kernel.store import StateStore

    store = StateStore(tmp_path / "db")
    await store.init()
    await store.create_run("shihuaji", "start", {"jobs": [
        {"title": "姐妹聚会，的合照！", "copywriting": "不应送给选题模型的全文"},
        {"title": "私信拿地址"},
    ]})
    history, previous = await free_topics.load_history(store, "new")
    assert previous is None
    assert history == ["姐妹聚会，的合照！"]
    batch = [_candidates() for _ in range(3)]
    outcomes = await asyncio.gather(*(
        free_topics.reserve(store, str(i), row, free_topics.references(), history.copy())
        for i, row in enumerate(batch)
    ))
    assert outcomes.count(None) == 2 and any("已经选过" in str(o) for o in outcomes)
    assert {r["plan"]["subject"] for r in batch if "plan" in r} == {"聚餐时换一只吊坠", "原本只是陪朋友逛"}
    slot = next(i for i, row in enumerate(batch) if "plan" in row)
    restored, recovered = await free_topics.load_history(StateStore(store.db_path), str(slot))
    assert recovered == batch[slot]["plan"]
    assert len(restored) == 3
    assert not free_topics.choose(_candidates()["candidates"], free_topics.references(), restored)


def test_topic_only_preview_and_resume():
    from workflows.shihuaji import narrative_job_preview

    ctx = free_copy.local_context("新加坡", now=NOW)
    plan = free_topics.choose(_candidates()["candidates"], free_topics.references(), [])
    draft = {
        "topic": {"title": plan["subject"], "topic_plan": plan, "topic_summary": plan["reason"]},
        "key": "r1_v1", "region_index": 0, "variant": 1, "region": "新加坡", "skeleton": free_copy.skeleton(),
        "local_context": ctx,
    }
    state = {"skeleton_drafts": [draft]}
    [preview] = narrative_job_preview("test_run", state)
    assert preview["adk_stage"] == "topic_ready" and preview["topic_plan"] == plan
    assert preview["topic_summary"] == plan["reason"] and not preview["copywriting"]
    draft["copy"] = {"title": "女儿回来了", "copywriting": "试试这只。"}
    [copy] = narrative_job_preview("test_run", state)
    assert copy["id"] == preview["id"] and copy["title"] == "女儿回来了" and copy["topic_plan"] == plan


def test_no_writing_after_two_invalid_topic_attempts(desktop):  # noqa: F811
    client, _, provider = desktop
    calls = []

    async def invalid(req):
        calls.append(req)
        data = _candidates()
        data["candidates"][0]["reference_id"] = "无此案例"
        return CapabilityResult(provider="agy.neon4", status="completed", data=data)

    provider.response_factory = invalid
    [(job, _)] = _create(client)
    assert job["status"] == "failed" and not job["copywriting"]
    assert len(calls) == 2 and all(c.node_name.startswith("topic_") for c in calls)
    assert "资料里的一个编号" in calls[-1].payload["prompt"]


def test_same_place_batch_uses_distinct_topics(desktop):  # noqa: F811
    client, _, provider = desktop
    calls = []
    provider.response_factory = _writer("姐姐我帮你试一下。", calls)
    jobs = list(_create(client, regions=["新加坡"], variants_per_region=3))
    assert len(jobs) == 3 and all(job["status"] == "planned" for job, _ in jobs)
    assert len({job["topic_plan"]["subject"] for job, _ in jobs}) == 3
    assert sum(c.node_name.startswith("topic_") for c in calls) == 3


@pytest.mark.asyncio
async def test_restart_between_topic_reservation_and_checkpoint_never_reselects(tmp_path):
    from unittest.mock import AsyncMock

    from kernel.graph import ExecutionContext
    from kernel.store import StateStore
    from workflows.shihuaji import NarrativeEngine

    store = StateStore(tmp_path / "studio.db")
    await store.init()
    run_id = await store.create_run("shihuaji", "test", {}, planned_only=True)
    result = _candidates()
    slot = f"{run_id}:r1_v1"
    assert await free_topics.reserve(store, slot, result, free_topics.references(), []) is None
    context = free_copy.local_context("首尔", now=NOW)
    executor = AsyncMock()
    engine = NarrativeEngine(ExecutionContext(run_id, "shihuaji", {}, {}, store, executor), {}, tmp_path)
    draft = {"key": "r1_v1", "variant": 1}
    checkpoint = AsyncMock()
    plan = await engine._free_topic(draft, context, 30, checkpoint)
    assert plan == result["plan"] == draft["topic"]["topic_plan"]
    assert await engine._free_topic(draft, context, 30, checkpoint) == plan
    executor.execute.assert_not_awaited()
    checkpoint.assert_awaited_once()
