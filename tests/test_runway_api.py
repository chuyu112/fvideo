import asyncio
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from server import runway_api as api
from workflows.runway_template import LOOKS, beat_frames, runway_prompt

URL = "/tvc/runway"


def client(root):
    app = FastAPI()
    app.include_router(api.build_runway_router(root, root / "output"))
    app.state.runtime = SimpleNamespace(executor=object())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def studio(tmp_path, monkeypatch):
    for target, name in [
        ("assets_library/refs/花花基准TVC.png", "IDENTITY_SHA256"),
        ("workspace/fvideo_app/tvc/look2_音轨.wav", "MUSIC_SHA256"),
    ]:
        path = tmp_path / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(target.encode())
        monkeypatch.setattr(api, name, hashlib.sha256(target.encode()).hexdigest())
    async with client(tmp_path) as http:
        yield http


async def wait_for_result(studio):
    async with asyncio.timeout(5):
        while True:
            body = (await studio.get(URL)).json()
            if body["status"] != "running":
                return body
            await asyncio.sleep(0.01)


def approval(snapshot):
    fields = ("order", "model", "duration", "ratio", "resolution", "style_revision",
              "native_audio", "model_titles", "silent_audio")
    return {key: snapshot[key] for key in fields} | {
        "confirmed": True, "titles": not snapshot["model_titles"],
    }


async def test_shuffle_preserves_selection_and_saves_preview(studio, tmp_path):
    initial = (await studio.get(URL)).json()
    assert sorted(initial["order"]) == list(range(1, 9))
    assert initial["beat_frames"] == [0, 84, 149, 214, 314, 379, 444, 509, 624]
    for ids in ([], [0], [999], [2, 2], [True], ["1"]):
        assert (await studio.post(URL + "/order", json={"order": ids})).status_code == 422
    order = [6, 1]
    for _ in range(3):
        state = (await studio.post(URL + "/order", json={"order": order})).json()
        assert sorted(state["order"]) == [1, 6]
        assert state["beat_frames"] == [0, 314, 624]
        order = state["order"]
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == state
    shuffled = (await studio.post(URL + "/order", json={"order": order})).json()
    assert shuffled["order"] != order


async def test_verse_assignment_survives_drag_and_reopens_but_changes_on_shuffle(studio, tmp_path, monkeypatch):
    seeds = iter([1, 2])
    monkeypatch.setattr(api.secrets, "randbits", lambda _: next(seeds))

    def styles(snapshot):
        return dict(re.findall(r"玉名「([^」]+)」[^\n]*?竖诗用([^。]+)。", snapshot["prompt"]))

    initial = (await studio.get(URL)).json()
    assert len(set(styles(initial).values())) == 8
    order = initial["order"][::-1]
    moved = (await studio.post(URL + "/order", json={"order": order, "shuffle": False})).json()
    assert styles(moved) == styles(initial)
    async with client(tmp_path) as reopened:
        assert styles((await reopened.get(URL)).json()) == styles(initial)
    shuffled = (await studio.post(URL + "/order", json={"order": order, "shuffle": True})).json()
    assert styles(shuffled) != styles(initial)


async def test_preflight_rejects_stale_approval_and_wrong_identity(studio, monkeypatch):
    submit = AsyncMock()
    monkeypatch.setattr(api, "generate", submit)
    state = (await studio.get(URL)).json()
    payload = approval(state)
    for changes, code in [
        ({"confirmed": False}, 403), ({"confirmed": 1}, 422),
        ({"model": "general_3"}, 422), ({"order": payload["order"][::-1]}, 409),
        ({"count": 0}, 422), ({"count": 11}, 422), ({"count": True}, 422), ({"count": "2"}, 422),
        ({"extend_from": -1}, 422), ({"extend_from": 10}, 422), ({"extend_from": True}, 422),
        ({"duration": 4}, 409), ({"duration": 32}, 422), ({"prompt": "override"}, 422),
    ]:
        assert (await studio.post(URL + "/generate", json=payload | changes)).status_code == code
    Path(state["reference_path"]).write_bytes(b"changed")
    assert (await studio.post(URL + "/generate", json=payload)).status_code == 422
    submit.assert_not_called()


async def test_one_paid_call_locked_order_and_cached_export(studio, monkeypatch, tmp_path):
    release = asyncio.Event()
    state = (await studio.get(URL)).json()
    payload = approval(state)

    async def submit(executor, *, model, prompt, reference, work_dir, cache_key, **kwargs):
        assert reference == Path(state["reference_path"])
        assert prompt == state["prompt"]
        await release.wait()
        return work_dir / "clip.mp4"

    def render(source, dest, *, bgm, titles, order, **kwargs):
        assert bgm == Path(state["music_path"]) and order == state["order"]
        dest.write_bytes(b"result")
        return dest

    mock = AsyncMock(side_effect=submit)
    monkeypatch.setattr(api, "generate", mock)
    monkeypatch.setattr(api, "finish", render)
    assert (await studio.post(URL + "/generate", json=payload)).json()["status"] == "running"
    assert (await studio.post(URL + "/generate", json=payload)).status_code == 409
    assert (await studio.post(URL + "/order", json={"order": [1]})).status_code == 409
    release.set()
    done = await wait_for_result(studio)
    assert done["status"] == "ready" and Path(done["final_path"]).read_bytes() == b"result"
    check = Mock(side_effect=ValueError("音轨不匹配"))
    monkeypatch.setattr(api, "verify_soundtrack", check)
    async with client(tmp_path) as reopened:
        assert (await reopened.post(URL + "/generate", json=payload)).status_code == 409
        check.side_effect = None
        assert (await reopened.post(URL + "/generate", json=payload)).json() == done
        assert check.call_count == 2
    mock.assert_awaited_once()


async def test_failures_do_not_trigger_auto_retries(studio, monkeypatch):
    submit = AsyncMock(side_effect=RuntimeError("模拟失败"))
    monkeypatch.setattr(api, "generate", submit)
    payload = approval((await studio.get(URL)).json())
    for _ in range(2):
        assert (await studio.post(URL + "/generate", json=payload)).status_code == 200
        assert (await wait_for_result(studio))["error"] == "模拟失败"
    assert (await studio.post(URL + "/generate", json=payload)).status_code == 409
    assert submit.await_count == 2


def test_four_explicit_colors_follow_the_look_at_every_position():
    palette = ["浅青绿色", "正红色", "无色透明", "纯黑色", "淡紫色", "天蓝色", "蜜糖金黄色", "帝王绿色"]
    for offset in range(8):
        ids = list(range(1, 9))
        order = ids[offset:] + ids[:offset]
        script = runway_prompt(order)
        assert script.count("【") == 9 and script.count("@图片1") == 1
        groups = script.split("｜LOOK ")[1:]
        assert len(groups) == 8
        for idx, group in zip(order, groups, strict=True):
            look = LOOKS[idx-1]
            lines = group.splitlines()
            assert f"{look.costume} × {look.jade}" in lines[0]
            for part, line in zip(("耳饰", "吊坠", "戒指", "手镯"), lines[2:6], strict=True):
                assert part in line and look.jade in line and palette[idx-1] in line
            assert all(other.jade not in group for other in LOOKS if other != look)
        assert "极浅天蓝" not in script and "隐形叠衩" not in script and "禁止色调加深" not in script


@pytest.mark.parametrize("n", range(1, 9))
def test_selected_looks_only(n):
    order = [6, 7, 3, 8, 4, 2, 1, 5][:n]
    text = runway_prompt(order)
    assert text.count("｜LOOK ") == n
    assert all((item.jade in text) == (i in order) for i, item in enumerate(LOOKS, 1))
    assert text.count("11.60—13.10秒") == 1 and "25.00—26.00秒" in text
    frames = beat_frames(n)
    assert len(frames) == n+1 and frames == sorted(set(frames)) and frames[-1] == 624


async def test_tvc_shared_music_without_downloads(studio, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    legacy = tmp_path / "workspace/fvideo_app/tvc/look2_音轨.wav"
    shared = tmp_path / "assets_library/refs/look2_音轨.wav"
    legacy.rename(shared)
    assert (await studio.get(URL)).json()["music_path"] == str(shared)
    legacy.write_bytes(shared.read_bytes())
    shared.write_bytes(b"invalid")
    assert (await studio.get(URL)).json()["music_path"] == str(legacy)


async def test_tvc_dedicated_six_view_reference(studio, tmp_path):
    state = (await studio.get(URL)).json()
    ref = Path(state["reference_path"])
    assert ref == tmp_path / "assets_library/refs/花花基准TVC.png"
    prompt = state["prompt"]
    assert all(key in prompt for key in ("第4格正脸特写", "第5格侧脸特写", "左侧第1至3格", "第6格"))
    assert "手表" not in prompt and "右侧全身" not in prompt
    ref.rename(ref.with_name("protagonist.png"))
    assert (await studio.get(URL)).json()["reference_path"] == ""


async def test_identity_change_retains_selection_and_archives_previous_result(studio, tmp_path, monkeypatch):
    state = (await studio.get(URL)).json()
    monkeypatch.setattr(api, "generate", AsyncMock(return_value=tmp_path / "clip.mp4"))
    monkeypatch.setattr(api, "finish", lambda src, dest, **kwargs: dest.write_bytes(b"old"))
    assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 200
    result = await wait_for_result(studio)
    assert result["status"] == "ready"
    monkeypatch.setattr(api, "IDENTITY_SHA256", "new")
    async with client(tmp_path) as reopened:
        updated = (await reopened.get(URL)).json()
    assert updated["status"] == "idle" and not updated["final_path"]
    assert updated["order"] == state["order"]
    assert Path(result["final_path"]).read_bytes() == b"old"


async def test_pinned_green_drag_and_shuffle(studio, tmp_path):
    async def arrange(order, **kwargs):
        r = await studio.post(URL + "/order", json={"order": order, **kwargs})
        assert r.status_code == 200
        body = r.json()
        assert [f"{LOOKS[i-1].costume} × {LOOKS[i-1].jade}" for i in body["order"]] == re.findall(
            r"｜LOOK \d+｜([^｜]+)｜", body["prompt"]
        )
        return body

    assert (await arrange([4, 2, 6], shuffle=False))["order"] == [4, 2, 6]
    state = await arrange([4, 2, 6], pin_green=True, shuffle=False)
    assert state["order"] == [4, 2, 6, 8] and state["pin_green"]
    assert (await arrange([8, 6, 4, 2], shuffle=False))["order"] == [6, 4, 2, 8]
    for _ in range(4):
        state = await arrange(state["order"])
        assert state["order"][-1] == 8 and sorted(state["order"]) == [2, 4, 6, 8]
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == state
    assert (await arrange([8, 6, 2], pin_green=False, shuffle=False))["order"] == [8, 6, 2]
    assert (await arrange([8], pin_green=True))["order"] == [8]


async def test_settings_persist_and_validate_all_models(studio, tmp_path):
    state = (await studio.get(URL)).json()
    assert (state["model"], state["resolution"].lower()) == ("seedance_2_6_flash", "480p")
    default = (await studio.post(URL + "/settings", json={"model": state["model"]})).json()
    assert default["resolution"].lower() == "480p"
    assert {s["id"] for s in state["models"]} == set(api.LIBTV_MODELS)
    assert {s["platform"] for s in state["models"]} == {"libtv", "dreamina", "flova"}
    for spec in state["models"]:
        for duration in (spec["min_duration"], spec["max_duration"]):
            params = dict(model=spec["id"], duration=duration, ratio="16:9", resolution=spec["resolutions"][-1])
            resp = await studio.post(URL + "/settings", json=params)
            assert resp.status_code == 200
            data = resp.json()
            assert data["order"] == state["order"]
            assert all(data[k] == v for k, v in params.items())
            assert f"{duration}.00秒横屏视频，16:9" in data["prompt"]
            assert data["beat_frames"][-1] == 24 * duration
            assert not data["gray_video_path"]
    params = dict(model="dreamina_wan_3_0", duration=45, ratio="21:9", resolution="4k")
    result = (await studio.post(URL + "/settings", json=params)).json()
    assert (result["duration"], result["ratio"], result["resolution"]) == (15, "9:16", "720P")
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == result
    for invalid in ({"model": "bad"}, {"duration": True}, {"gray_video_path": "/tmp/video.mp4"}):
        assert (await studio.post(URL + "/settings", json=params | invalid)).status_code == 422


@pytest.mark.parametrize("model", ["seedance_2_5_flash", "seedance_2_6_flash"])
async def test_flash_preview_and_submit_use_only_the_identity(studio, monkeypatch, model):
    settings = dict(model=model, duration=19, ratio="16:9", resolution="720p")
    sent = []

    async def submit(executor, **kwargs):
        sent.append(kwargs)
        return kwargs["work_dir"] / "clip.mp4"

    def render(source, dest, *, order, titles, bgm, verse_seed, **params):
        assert type(verse_seed) is int and "verse_seed" not in sent[-1]
        assert params == {k: sent[-1][k] for k in ("duration", "ratio", "resolution")}
        dest.write_bytes(b"ok")
        return dest

    monkeypatch.setattr(api, "generate", submit)
    monkeypatch.setattr(api, "finish", render)
    for ratio in ("16:9", "9:16", "3:4"):
        settings["ratio"] = ratio
        flash = (await studio.post(URL + "/settings", json=settings)).json()
        assert not flash["gray_video_path"] and "@2" not in flash["prompt"]
        assert flash["prompt"].count("@图片1") == 1 and "灰色调" not in flash["prompt"]
        assert flash["beat_frames"][-1] == 456
        assert (await studio.post(URL + "/generate", json=approval(flash))).status_code == 200
        assert (await wait_for_result(studio))["status"] == "ready"
        assert "gray_video" not in sent[-1]
        assert sent[-1]["prompt"] == flash["prompt"] and sent[-1]["duration"] == 19
        plain = (await studio.post(URL + "/settings", json=settings | {"model": "seedance_2_5"})).json()
        assert not plain["gray_video_path"] and "@2" not in plain["prompt"]
        assert "@图片1" in plain["prompt"] and "灰色调" not in plain["prompt"]
        assert (await studio.post(URL + "/generate", json=approval(flash))).status_code == 409
    assert len({job["cache_key"] for job in sent}) == 3


@pytest.mark.parametrize("model", ["seedance_2_5", "seedance_2_5_flash", "seedance_2_6_flash", "wan_3_0"])
async def test_upgrade_old_idle_tvc_draft_only_once(studio, tmp_path, model):
    resolution = "720p" if model.endswith("_flash") else "480p"
    state = (await studio.post(URL + "/settings", json={"model": model, "resolution": resolution})).json()
    path = tmp_path / "output" / "manifest.json"
    saved = json.loads(path.read_text())
    saved.pop("video_defaults_version")
    path.write_text(json.dumps(saved))
    async with client(tmp_path) as reopened:
        preview = (await reopened.get(URL)).json()
        if model != "seedance_2_5":
            assert preview == state
            return
        assert (preview["model"], preview["resolution"].lower()) == ("seedance_2_6_flash", "480p")
        assert preview["order"] == state["order"]
        assert (await reopened.post(URL + "/generate", json=approval(state))).status_code == 409
        second = (await reopened.get(URL + "/slots/2")).json()
        assert second["model"] == preview["model"] and second["resolution"] == preview["resolution"]
        picked = (await reopened.post(URL + "/settings", json={"model": model, "resolution": "480p"})).json()
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == picked


async def test_completed_flash_legacy_titles_reuse_paid_node_without_gray_or_new_upload(studio, tmp_path, monkeypatch):
    preview = (await studio.post(URL + "/settings", json={
        "model": "seedance_2_5_flash", "native_audio": True, "model_titles": False,
    })).json()
    output = tmp_path / "output"
    path = output / "manifest.json"
    saved = json.loads(path.read_text())
    saved.pop("video_defaults_version")
    key = "e" * 64
    tasks = api.RunwayTasks(output)
    prompt = api.libtv_reference.bind_reference(preview["prompt"], selected=True)
    rid = tasks.start(key, dict(preview, prompt=prompt), False, cached=False)
    dest = tasks.destination(key, False)
    dest.write_bytes(b"old")
    saved.update(status="ready", final_path=str(dest), titles=False, run_id=rid)
    tasks.finish(rid, saved)
    path.write_text(json.dumps(saved))
    paid = AsyncMock()
    recover = AsyncMock(return_value=tmp_path / "clip.mp4")
    monkeypatch.setattr(api, "generate", paid)
    monkeypatch.setattr(api, "recover_libtv", recover)
    monkeypatch.setattr(api, "finish", lambda src, dest, **kw: dest.write_bytes(b"new titles"))
    async with client(tmp_path) as reopened:
        take = (await reopened.get(URL)).json()
        assert take["model"] == preview["model"] and take["prompt"] == prompt
        fresh = (await reopened.get(URL + "/slots/2")).json()
        assert (fresh["model"], fresh["resolution"].lower()) == ("seedance_2_6_flash", "480p")
        assert (await reopened.post(URL + "/generate", json=approval(take))).status_code == 200
        updated = await wait_for_result(reopened)
        assert Path(updated["final_path"]).read_bytes() == b"new titles"
        assert dest.read_bytes() == b"old"
        assert (output / "jobs" / key / "prompt.txt").read_text() == prompt
        recover.assert_awaited_once_with(output / "jobs" / key, prompt, key)
        paid.assert_not_awaited()


@pytest.mark.parametrize("duration", [2, 4, 10, 13, 15, 20, 26, 30, 45])
def test_timecodes_for_each_layout(duration):
    for ratio in ("9:16", "16:9", "21:9", "1:1", "3:4", "4:3", "adaptive"):
        script = runway_prompt([6, 1, 5, 4, 3, 2, 7, 8], duration=duration, ratio=ratio, resolution="720p")
        assert f"720p，24fps，连续{duration * 24}帧" in script
        cuts = [round(float(t)*24) for t in re.findall(r"(\d+\.\d+)—[.\d]+秒｜LOOK", script)]
        assert cuts == beat_frames(8, duration)[:-1]
        assert all(0 <= float(t) <= duration for t in re.findall(r"(\d+\.\d+)秒", script))
        if ratio in ("16:9", "21:9", "4:3"):
            assert "横屏视频" in script and not any(k in script for k in ("竖版", "竖幅", "竖屏"))


async def test_free_style_preview_and_stale_approval(studio, monkeypatch, tmp_path):
    submit = AsyncMock()
    monkeypatch.setattr(api, "generate", submit)
    state = (await studio.get(URL)).json()
    assert state["name"] == "新中式高定汉服珠宝翡翠走秀"
    assert state["styles"] == [
        "新中式", "唐代", "宋代", "现代", "前卫", "潮牌", "复古", "高定西装", "民国复古风", "科幻风",
    ]
    assert state["style_keywords"] == [*state["styles"], "新潮", "新生代"]
    for invalid in [[], ["唐代", "唐代"], ["  "], ["@图片1"], ["一" * 121], ["风格\n另一组"]]:
        r = await studio.post(URL + "/styles", json={"styles": invalid, "style_revision": 0})
        assert r.status_code == 422
    initial = (await studio.post(URL + "/order", json={"order": state["order"], "pin_green": True})).json()
    for rev, choices in enumerate((["现代"], ["宋代", "现代"], None)):
        payload = {"style_revision": rev}
        if choices:
            payload["styles"] = choices
        r = await studio.post(URL + "/styles", json=payload)
        assert r.status_code == 200
        new = r.json()
        assert new["style_revision"] == rev + 1
        assert new["order"] == initial["order"] and new["pin_green"]
        assert new["styles"] == (choices or ["宋代", "现代"])
        assert all(set(shot["style"].split("×")) == set(new["styles"]) for shot in new["shots"])
        assert state["prompt"] != new["prompt"]
        assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 409
        assert (await studio.post(URL + "/styles", json=payload)).status_code == 409
        state = new
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == state
    submit.assert_not_called()


async def test_style_change_keeps_finished_file_but_distinguishes_new_shoot(studio, monkeypatch):
    calls = []

    async def submit(executor, **kwargs):
        calls.append(kwargs)
        return kwargs["work_dir"] / "clip.mp4"

    monkeypatch.setattr(api, "generate", submit)
    monkeypatch.setattr(api, "finish", lambda src, dest, **kwargs: dest.write_bytes(b"finished"))
    state = (await studio.post(URL + "/settings", json={"model": "seedance_2_5_flash"})).json()
    paths = []
    for rev in range(2):
        assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 200
        done = await wait_for_result(studio)
        paths.append(Path(done["final_path"]))
        assert done["status"] == "ready" and done["prompt"] == calls[-1]["prompt"] == state["prompt"]
        assert "@2" not in done["prompt"] and done["prompt"].count("@图片1") == 1
        state = (await studio.post(URL + "/styles", json={"style_revision": rev})).json()
    assert calls[0]["cache_key"] != calls[1]["cache_key"]
    assert paths[0] != paths[1] and all(p.is_file() for p in paths)


def test_every_style_combination_preserves_clothing_and_all_four_stones():
    from itertools import combinations

    from workflows.runway_template import STYLE_KEYWORDS, dress_design

    order = [6, 1, 7, 3, 4, 5, 2, 8]
    for size in range(1, len(STYLE_KEYWORDS) + 1):
        for subset in combinations(STYLE_KEYWORDS, size):
            script = runway_prompt(order, styles=subset)
            for idx, group in zip(order, script.split("｜LOOK ")[1:], strict=True):
                look = LOOKS[idx - 1]
                design = dress_design(idx, subset, 0)
                assert design.brief != dress_design(idx, subset, 1).brief
                assert set(design.label.split("×")) <= set(subset)
                assert f"服装设计｜{design.label}。{design.brief}" in group
                assert f"服装主色｜{look.costume}的外层、内搭、衣袖和下装统一为{look.garment_color}" in group
                assert look.jewelry in group and look.jewelry.count(look.color) == 4
                if idx == 6:
                    assert look.garment_color == "明亮通透的天蓝色" and look.color == "清透匀净的中浅天蓝色"
                else:
                    assert look.garment_color == look.color or (idx == 3 and look.garment_color.startswith("冰白色"))


@pytest.mark.parametrize("name, required", [
    ("高定西装", "西装"), ("潮牌", "裤"), ("民国复古风", "手推波纹"), ("科幻风", "科技面料"),
    ("复古", "波浪发"), ("新潮", "湿发感"), ("新生代", "轻盈高马尾"),
])
def test_editorial_styles_do_not_inherit_hanfu_costumes(name, required):
    text = runway_prompt(list(range(1, 9)), styles=(name,))
    assert required in text
    assert all(term not in text for term in ("汉服", "凤冠", "花钿", "剑客", "广袖", "长褙子"))
    if name in ("高定西装", "潮牌"):
        assert "裙" not in text
    assert all(look.jewelry in text for look in LOOKS)


async def test_custom_only_and_combined_designs(studio, tmp_path):
    state = (await studio.get(URL)).json()
    for names in (["法式极简", "立体剪裁"], ["高定西装", "法式极简", "雕塑肩线"]):
        response = await studio.post(
            URL + "/styles", json={"styles": names, "style_revision": state["style_revision"]},
        )
        data = response.json()
        assert data["styles"] == names
        assert all(term in data["prompt"] for term in names)
        assert "汉服" not in data["prompt"]
        assert data["order"] == state["order"]
        assert all(look.jewelry in data["prompt"] for look in LOOKS)
        state = data
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == state


@pytest.mark.parametrize("duration", [4, 15, 26, 30])
async def test_take_prompt_handoff_uses_saved_prompt(studio, monkeypatch, duration):
    monkeypatch.setattr(api, "generate", AsyncMock(return_value=Path("mock.mp4")))
    monkeypatch.setattr(api, "finish", lambda src, dest, **kwargs: dest.write_bytes(b"finished"))
    state = (await studio.post(URL + "/settings", json={"model": "seedance_2_5_flash", "duration": duration})).json()
    assert not state["source_prompt"] and not state["scoring_prompt"]
    assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 200
    done = await wait_for_result(studio)
    assert done["source_prompt"] == state["prompt"]
    music = done["scoring_prompt"]
    assert "无人声无歌词" in music and "无口播" in music
    assert "灰色调" not in music and "@2" not in music and "静音画面" not in music
    assert music.count("｜LOOK ") == len(state["order"])
    assert all(float(t) <= duration for t in re.findall(r"(\d+\.\d+)秒", music))
    monkeypatch.setattr(api, "runway_prompt", lambda *args, **kwargs: "changed")
    after = (await studio.get(URL)).json()
    assert after["source_prompt"] == state["prompt"] and after["scoring_prompt"] == music


async def test_explicit_slot_lengths_preserve_interlude(studio):
    data = (await studio.get(URL)).json()
    assert data["slot_timings"] == {
        "starts": [0, 3.5, 6.2, 8.9, 13.1, 15.8, 18.5, 21.2],
        "lengths": [3.5] + [2.7] * 6 + [4.8],
        "interlude": 1.5,
    }
    assert "21.20—26.00秒｜LOOK 08" in data["prompt"]
    assert "11.60—13.10秒｜竖版中场三格" in data["prompt"]
    assert "26.20秒" not in data["prompt"]


async def test_native_audio_choice_pinned_and_independent_of_wav(studio, monkeypatch, tmp_path):
    sent, sounds = [], []

    async def submit(executor, **kwargs):
        sent.append(kwargs)
        return kwargs["work_dir"] / "clip.mp4"

    def finish(src, dest, *, bgm, **kwargs):
        sounds.append(bgm)
        dest.write_bytes(b"result")

    monkeypatch.setattr(api, "generate", submit)
    monkeypatch.setattr(api, "finish", finish)
    original = (await studio.get(URL)).json()
    assert not original["native_audio"] and "look2_音轨.wav" in original["prompt"]
    await studio.post(URL + "/generate", json=approval(original))
    assert (await wait_for_result(studio))["status"] == "ready"
    Path(original["music_path"]).unlink()
    params = {"model": original["model"], "native_audio": True}
    native = (await studio.post(URL + "/settings", json=params)).json()
    assert native["native_audio"] and not native["music_path"] and not native["error"]
    assert "同步生成完整音频" in native["prompt"] and "无口播" in native["prompt"]
    assert "静音" not in native["prompt"] and "look2" not in native["prompt"]
    assert (await studio.post(URL + "/generate", json=approval(original))).status_code == 409
    assert (await studio.post(URL + "/generate", json=approval(native))).status_code == 200
    assert (await wait_for_result(studio))["status"] == "ready"
    assert [s["enable_sound"] for s in sent] == [False, True]
    assert sent[0]["cache_key"] != sent[1]["cache_key"]
    assert sounds == [Path(original["music_path"]), None]
    async with client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json()["native_audio"] is True


async def test_original_hanfu_and_native_magazine_titles(studio, monkeypatch, tmp_path):
    generate = AsyncMock(return_value=tmp_path / "clip.mp4")
    monkeypatch.setattr(api, "generate", generate)
    modes = []

    def export(src, dest, **kw):
        modes.append(kw["titles"])
        dest.write_bytes(b"ok")

    monkeypatch.setattr(api, "finish", export)
    base = (await studio.get(URL)).json()
    assert base["original_style"] == "原版汉服" and base["model_titles"]
    invalid = {"style_revision": 0, "styles": ["原版汉服", "新中式"]}
    assert (await studio.post(URL + "/styles", json=invalid)).status_code == 422
    state = (await studio.post(URL + "/styles", json=invalid | {"styles": ["原版汉服"]})).json()
    assert state["order"] == base["order"]
    assert all(shot["style"] == "原版汉服" for shot in state["shots"])
    prompt = state["prompt"]
    assert all(k in prompt for k in ("直身对襟长褙子过膝", "玄黑暗纹长袍", "倒提", "凤冠霞帔", "原生动态杂志字版"))
    assert "生成的视频保持无字" not in prompt and "自由设计裁片" not in prompt
    for look in LOOKS:
        assert f"玉名「{look.jade}」" in prompt and f"竖排小字「{look.costume}」" in prompt
    assert (await studio.post(URL + "/styles", json={"style_revision": 1})).json() == state
    assert (await studio.post(URL + "/generate", json=approval(state) | {"titles": True})).status_code == 422
    assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 200
    done = await wait_for_result(studio)
    assert done["final_path"].endswith("直出版_原片_无字幕.mp4")
    assert done["source_prompt"] == prompt and modes == [False]
    post = (await studio.post(URL + "/settings", json={"model": state["model"], "model_titles": False})).json()
    assert "生成的视频保持无字" in post["prompt"]
    assert (await studio.post(URL + "/generate", json=approval(state))).status_code == 409
    generate.assert_awaited_once()


@pytest.mark.parametrize("styles", [("原版汉服",), ("高定西装", "潮牌"), ("新中式",), ("自定风格",)])
def test_green_earrings_pendant_and_both_rings_follow_the_look(styles):
    for index in range(8):
        order = list(range(1, 8))
        order.insert(index, 8)
        prompt = runway_prompt(order, styles=styles, model_titles=True)
        sections = prompt.split("｜LOOK ")[1:]
        for slot, section in enumerate(sections):
            assert ("左手中指戴一枚满绿帝王绿蛋面戒指" in section) == (slot == index)
            assert ("右手中指戴一枚满绿帝王绿蛋面戒指" in section) == (slot == index)
            assert "顶光扫过" in section and "锁骨下的" in section
            for kind in ("蛋面耳坠", "蛋面吊坠", "蛋面戒指"):
                assert kind in section
            assert ("左手中指戴一枚满绿帝王绿戒指" in section) == (slot == index)
        assert "顶光扫过满绿帝王绿耳坠与满绿帝王绿吊坠，和满绿帝王绿戒指。" in sections[index]
        assert "右腕戴一只满绿帝王绿手镯" in sections[index]
        assert "不留白底、不飘绿、不飘花" in sections[index]
        assert "整圈内外弧通体满绿" in sections[index]
        assert "顶光扫过耳坠与蛋面" not in prompt


@pytest.mark.parametrize("styles", [("原版汉服",), ("新中式",), ("潮牌", "唐代"), ("自定义款式",)])
def test_only_sky_blue_stones_are_lighter_than_the_fabric(styles):
    for index in range(8):
        order = [1, 2, 3, 4, 5, 7, 8]
        order.insert(index, 6)
        prompt = runway_prompt(order, styles=styles, model_titles=True)
        assert prompt.count("玉石只比衣料浅一档") == 1
        look = prompt.split("｜LOOK ")[index + 1]
        assert "不泛白、不偏紫、不偏绿" in look and "从中心到边缘都有清晰的天蓝底色" in look
        assert not any(term in look for term in ("淡色天空蓝", "浅两档", "饱和度低", "淡天蓝"))
        assert "天空蓝吊坠贴在锁骨下的裸肤上" in look
        if styles == ("原版汉服",):
            assert "对襟敞开露出两侧锁骨" in look
        assert "明亮通透的天蓝色" in next(s for s in look.splitlines() if s.startswith("服装主色"))
        for item in ("耳坠", "吊坠", "戒指", "手镯"):
            assert f"通体天空蓝{item}" in look
        assert "玉名「天空蓝」" in look and "竖排小字「浅青」" in look


def test_inset_bangle_follows_current_jade_and_black_stays_opaque():
    for slot, look in enumerate(LOOKS, 1):
        order = list(range(1, 9))
        order.remove(slot)
        order.insert(3, slot)
        prompt = runway_prompt(order, styles=("原版汉服",))
        assert "玉石透光" not in prompt and "墨翠只拍纯黑表面反光" in prompt
        assert "一整圈纯黑素面圆条" in prompt and "戒面通体纯黑" in prompt
        inset = prompt.split("竖版中场三格动态分屏")[1].split("｜LOOK ")[0]
        hand = inset.split("右上格｜")[1].splitlines()[0]
        assert f"{look.jade}手镯" in hand and look.color in hand and "取自同一块玉料" in hand


@pytest.mark.parametrize("styles", [("原版汉服",), ("高定西装",)])
def test_soft_lavender_jewellery_including_inset(styles):
    prompt = runway_prompt([4, 3, 1, 5, 2, 6, 7, 8], styles=styles)
    scene = prompt.split("紫云 × 紫罗兰")[1].split("｜LOOK ")[0]
    assert "浓紫" not in prompt and "浓郁的紫罗兰" not in prompt
    for item in ("蛋面耳坠", "蛋面吊坠", "蛋面戒指", "手镯"):
        assert f"粉紫色紫罗兰{item}" in scene
    assert "带柔和粉调的淡紫色" in scene.split("服装主色｜")[1].splitlines()[0]
    assert "粉紫色紫罗兰手镯" in scene.split("右上格｜")[1]

async def test_silent_render_without_music(studio, monkeypatch, tmp_path):
    base = (await studio.get(URL)).json()
    Path(base["music_path"]).unlink()
    config = {"model": base["model"], "model_titles": True, "silent_audio": True}
    assert (await studio.post(URL + "/settings", json=config | {"native_audio": True})).status_code == 422
    shown = (await studio.post(URL + "/settings", json=config)).json()
    assert not shown["music_path"] and not shown["error"] and "look2" not in shown["prompt"]
    render = Mock(side_effect=lambda src, dest, **kw: dest.write_bytes(b"silent"))
    submit = AsyncMock(return_value=tmp_path / "clip.mp4")
    monkeypatch.setattr(api, "finish", render)
    monkeypatch.setattr(api, "generate", submit)
    assert (await studio.post(URL + "/generate", json=approval(shown))).status_code == 200
    assert (await wait_for_result(studio))["status"] == "ready"
    assert not submit.await_args.kwargs["enable_sound"]
    assert render.call_args.kwargs["silent_audio"] and render.call_args.kwargs["bgm"] is None


def test_native_headlines_separate_look_jade_and_costume():
    for position in range(8):
        ids = [1, 2, 3, 4, 5, 6, 8]
        ids.insert(position, 7)
        prompt = runway_prompt(ids, model_titles=True)
        page = prompt.split("｜LOOK ")[position + 1]
        assert "近黑的焦茶墨" in page and "独立竖排小字「杏黄」" in page
        assert "玉名下方竖排" not in prompt and "取本套玉色" not in prompt
        if position == 5:
            assert "分列发髻两侧" in page and "左下独立两行" in page
