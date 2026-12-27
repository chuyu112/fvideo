"""Image numbering must match the storefront that production resolves for this region."""

from types import SimpleNamespace

import pytest

from workflows import shihuaji
from workflows import shihuaji_assets as assets
from workflows.clean_script_engine import OPENING_SHOT_SKELETONS


def test_japan_prompt_names_the_protagonist_without_restyling_her(monkeypatch):
    # Match the empty showcase_refs below. A random mannequin's sweater is not Huahua's wardrobe.
    monkeypatch.setattr(assets, "select_showcase_shots", lambda **kwargs: [])
    profile = assets.get_region_profile("jp")
    prompt = assets.build_stage2_storyboard_prompt(
        profile=profile, skeleton={}, model_name="Seedance 2.5 Flash", ratio="9:16",
        is_three_ref=False, showcase_refs=[], opening_shot=OPENING_SHOT_SKELETONS[0],
        item={"duration": 15, "guest_copy": "在日本看手镯。", "pivot_line": "抬手试戴。",
              "spokesperson_copy": "看看这只。"},
    )
    director = assets.build_shihuaji_director_prompt(
        profile=profile, variants=1, duration=15, ratio="9:16", brand_brief="",
        model_name="Seedance 2.5 Flash", revision_feedback="",
    )
    for text in (prompt, director):
        assert assets.STORYBOARD_GUIDELINES in text
        assert "@图片1=花花" in text
        assert not any(term in text for term in ("【花花穿搭】", "针织", "垂感风衣", "真丝衬衫", "不做服装或饰品改动"))
    assert "@图片1=花花、@图片2=" in prompt
    assert "非腕部饰品" in prompt


@pytest.mark.parametrize("with_front", [True, False])
def test_storefront_replaces_incompatible_template_opening(with_front):
    formula = "0–3s 展厅内行家与本地客人认真端详满盘好料 → 3–14s 花花从黑绒托盘挑起高冰手镯"
    skeleton = {"visualBlueprint": {"shotFormula": formula}}

    def build(opening):
        return assets.build_stage2_storyboard_prompt(
            profile=assets.get_region_profile("sg"), skeleton=skeleton, model_name="Wan 3.0",
            ratio="9:16", is_three_ref=not with_front, showcase_refs=[{"title": "翡翠手镯"}],
            opening_shot=opening, model_id="wan30",
            item={"duration": 20, "guest_copy": "看颜色", "pivot_line": "再试戴", "spokesperson_copy": "合适"},
        )

    prompt = build(OPENING_SHOT_SKELETONS[2])
    lobby = "@图片3" if with_front else "@图片2"
    assert "满盘好料" not in prompt and "切入室内后" in prompt and "黑绒托盘" in prompt
    assert "空手迎镜" in prompt and f"下一镜从硬切后的{lobby}展厅内部开始" in prompt
    assert "镜头一只有这一个门外机位" in prompt
    assert "门头外景和展厅内景各用独立的 shots 元素" in prompt
    assert "切镜指令写在新镜开头" in prompt
    assert "全片设定和逐镜画面都不写服装名称" in prompt
    assert "平滑切入" not in prompt and "展厅门头入口" not in prompt
    assert ("未绑定门头图" in prompt) != with_front
    assert skeleton["visualBlueprint"]["shotFormula"] == formula
    skeleton["visualBlueprint"]["shotFormula"] = "第一视角推门进入满厅翡翠展柜 → 试戴一只手镯"
    indoor = build(OPENING_SHOT_SKELETONS[1])
    assert "第一视角推门" not in indoor and f"首帧机位已在{lobby}展厅内部" in indoor
    assert "试戴一只手镯" in indoor


@pytest.mark.parametrize("visual", [
    "花花站在门头前，入口深处客人端详满盘翡翠，3秒后从黑绒托盘拿镯子。",
    "背后是门头实景，随后她在入口旁移向迎宾工作台递出吊坠。",
    "前3秒门头清晰可辨，随后她把一只厚镯稳托在胸前，整句在同一镜内说完。",
    "花花站在門頭外親切迎鏡，身旁是珠寶櫃檯。",
    "店外的人行道摆满玻璃展柜。",
    "从 @圖片2 推门走进 @圖片3，入口纵深带出展柜。",
    "从 @图片2 缓推，同一画面出现 @图片3。",
    "从 @图片3 看满柜翡翠，背景还要带到 @图片2。",
])
def test_reject_same_picture_showroom_and_facade(visual):
    prompt = f"@图片2=门头，@图片3=展厅\n【逐镜分镜】\n镜头 1：{visual}\n花花画外音：「看这里」"
    issue = assets.showroom_fact_issue({"video_prompt": prompt}, assets.get_region_profile("sg"))
    assert "镜头 1" in issue and "硬切" in issue


@pytest.mark.parametrize(("picture", "facade"), [
    ("门头外花花佩戴原有项链，门外没有展柜、工作台。3秒硬切到 @图片3 拍展柜。", True),
    ("门头前迎镜，切入展厅后才能看到托盘和试戴。", True),
    ("短切 @圖片2 門頭，接回展廳全景，順勢跟拍花花沿展櫃挑翡翠。", True),
    ("门外只拍花花，禁止摆放展柜、货盘。", True),
    ("直接在展厅内从展柜侧拍，背景不出现门头。", False),
    ("@图片3 展厅内客人在柜台前挑货。", False),
    ("街头观察上班人群，硬切到 @图片3 展厅内，近拍托盘。", False),
])
def test_only_check_visible_scenes_not_dialogue_or_bindings(picture, facade):
    copy = "台湾姐姐在门头前问我展柜里那只翡翠手镯究竟值不值得试戴？"
    prompt = (f"@图片2=门头，@图片3=展厅，@图片4=货盘\n【逐镜分镜】\n镜头 1：{picture}\n"
              f"花花画外音：「{copy}」\n镜头 2：展柜旁花花微笑。\n无台词")
    assert not assets.storefront_scene_issue(prompt)
    guarded = assets.ensure_storefront_space(prompt)
    assert (guarded != prompt) == facade
    assert assets.ensure_storefront_space(guarded) == guarded
    assert not assets.storefront_scene_issue(guarded)
    assert not assets.validate_shot_dialogue(guarded, copy, keep_opening=True)


def test_old_timed_prompts_and_three_ref_layout():
    assert assets.storefront_scene_issue("门头外面有展柜")
    assert not assets.storefront_scene_issue("0–3秒｜花花在門頭前開口。3–6秒切入展廳，拿起貨盤。")
    assert not assets.storefront_scene_issue("@图片2=展厅，@图片3=货盘\n镜头 1：@图片2 陈列 @图片3，顾客挑货。")
    issue = assets.storefront_scene_issue("参考绑定：@图片2=门头\n0.0–5.8 秒｜门头前展柜上摆着托盘。")
    assert "镜头 1" in issue


def test_storefront_strictly_rejects_indoor_words_in_emotion_and_guides_neutral_rewrite():
    bad = (
        "@图片2=门头，@图片3=展厅\n【逐镜分镜】\n"
        "镜头 1（0.0–4.2 秒）：晴朗街头，花花画外音。\n花花画外音：「第一句。」\n"
        "镜头 2（4.2–7.1 秒）：硬切至 @图片2 室外门头外景，@图片1 花花空手站立，"
        "回忆过去挑货不便时嘴角带笑。\n"
        "（本镜读音不念：yǐqián zhuānguì zhǐ bǎi jǐzhī。）\n"
        "花花同步对白：「以前专柜只摆几只。」"
    )
    issue = assets.storefront_scene_issue(bad)
    assert issue and "镜头 2 把门头和「挑货」" in issue
    assert "表情和语气描写" in issue and "回忆过去不便时" in issue
    neutral = bad.replace("回忆过去挑货不便时", "回忆过去不便时")
    assert assets.storefront_scene_issue(neutral) is None


@pytest.mark.parametrize("shared,regional", [(False, True), (True, False), (True, True), (False, False)])
async def test_regional_storefront_numbering(monkeypatch, tmp_path, shared, regional):
    ctx = SimpleNamespace(run_id="test", state={"locked_refs": [{"slot": "storefront"}] if shared else []})
    engine = shihuaji.NarrativeEngine(ctx, {"visualSplit": {}}, tmp_path)
    scenes = {"storefront": "tw.png"} if regional else {}
    agent = SimpleNamespace(pick_scene_references=lambda **kw: scenes)
    monkeypatch.setattr(shihuaji, "get_region_agent", lambda rid: agent if rid == "tw" else None)
    prompts = []

    async def stage(_key, _name, _schema, build_prompt, *_, **_options):
        prompts.append(build_prompt(""))
        return {"video_prompt": "测试"}

    async def checkpoint():
        pass

    monkeypatch.setattr(engine, "_stage", stage)
    draft = {
        "key": "r1_v1", "region": "台湾", "skeleton": {}, "role_mode": "visitor",
        "showcase_refs": [{"id": "item1", "path": "item.png", "title": "手鐲"}],
        "copy": {"duration": 18, "guest_copy": "挑手鐲", "pivot_line": "試試圈口", "spokesperson_copy": "剛好"},
    }
    result = await engine.write_storyboard(draft, checkpoint)
    with_front = shared or regional
    assert result["is_three_ref"] == (not with_front)
    assert ("@图片2=门头" in prompts[0]) == with_front
    assert f"@图片{3 if with_front else 2}=展厅" in prompts[0]
    assert f"@图片{4 if with_front else 3}=货品参考图" in prompts[0]


def test_natural_light_does_not_require_a_window():
    from workflows.clean_script_engine import SHOWROOM_INTERACTION_BEATS, SHOWROOM_SCENE_ELEMENTS

    for pool in (SHOWROOM_SCENE_ELEMENTS, SHOWROOM_INTERACTION_BEATS):
        assert any("自然光下看底子和通透" in item["name"] for item in pool)
        assert all("窗边" not in str(item) for item in pool)


@pytest.mark.parametrize("field, phrase", [("title", "線上"), ("copywriting", "网络"), ("video_prompt", "窗邊")])
async def test_generated_wording_retries_once_and_blocks_bad_rewrites(tmp_path, field, phrase):
    from unittest.mock import AsyncMock

    from workflows.shihuaji_assets import get_region_profile, showroom_fact_issue

    invalid = {field: f"在{phrase}看翡翠"}
    valid = {field: "我在台湾挑翡翠原本只想看颜色，换到自然光下看底子和通透才改了主意。"}
    assert "禁用词" in showroom_fact_issue(invalid, get_region_profile("台湾"))
    assert showroom_fact_issue(valid, get_region_profile("台湾")) is None

    execute = AsyncMock()
    ctx = SimpleNamespace(
        run_id="test", state={}, executor=SimpleNamespace(execute=execute),
        store=SimpleNamespace(emit_trace=AsyncMock()), budget=None,
    )
    engine = shihuaji.NarrativeEngine(ctx, {"visualSplit": {}}, tmp_path)

    def run_stage():
        return engine._stage("draft", "生成", {}, lambda feedback: "重写" + feedback, lambda _: [], {}, AsyncMock())

    execute.side_effect = [SimpleNamespace(status="completed", data=data) for data in (invalid, valid)]
    assert await run_stage() == valid
    assert execute.await_count == 2
    assert "禁用词" in execute.await_args.args[0].payload["prompt"]
    execute.side_effect = [SimpleNamespace(status="completed", data=invalid) for _ in range(2)]
    with pytest.raises(shihuaji.NarrativeDraftError, match="禁用词"):
        await run_stage()
    assert execute.await_count == 4


def test_wording_issue_reports_exact_term_and_storyboard_cleans_window_light_visuals():
    from showroom_copy.wording import wording_issue

    assert "「窗边」" in (wording_issue("切至@图片3展厅窗边柔和自然光近景") or "")
    assert "「落地窗」" in (wording_issue("展厅落地窗前试戴手镯") or "")

    cleaned = shihuaji._clean_window_light_visuals({
        "setup": "展厅窗边柔和自然光实拍。",
        "shots": [
            {
                "end_sec": 6.0,
                "visual": "切至@图片3展厅窗边柔和自然光近景，托起手镯。",
                "voice": "花花画外音",
                "speech": "自然光下看底子和通透。",
            },
            {
                "end_sec": 12.0,
                "visual": "切至@图片3展厅靠窗自然光近中景，花花迎镜微笑。",
                "voice": "花花同步对白",
                "speech": "上手试戴显白。",
            },
        ],
    })
    assert cleaned["setup"] == "展厅柔和自然光实拍。"
    assert cleaned["shots"][0]["visual"] == "切至@图片3展厅柔和自然光近景，托起手镯。"
    assert cleaned["shots"][1]["visual"] == "切至@图片3展厅自然光近中景，花花迎镜微笑。"
    assert wording_issue(str(cleaned)) is None

    # Non-lighting window scenes and speech must NOT be silently stripped.
    untouched = shihuaji._clean_window_light_visuals({
        "setup": "展厅实拍。",
        "shots": [
            {"end_sec": 5.0, "visual": "花花站在落地窗前。", "voice": "花花画外音", "speech": "窗边自然光看货。"},
        ],
    })
    assert "落地窗" in untouched["shots"][0]["visual"]
    assert "窗边" in untouched["shots"][0]["speech"]
