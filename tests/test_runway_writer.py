"""Runway palette and preview revisions with a local, deterministic writer double."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kernel.guard import GuardedExecutor
from kernel.models import CapabilityResult, CapabilityType
from kernel.router import CapabilityRouter
from kernel.store import StateStore
from server import runway_api as api
from tests import test_runway_api
from tests.test_runway_media import _events
from workflows.runway_template import PALETTE, color_look
from workflows.runway_timing import planned

URL = test_runway_api.URL
studio = test_runway_api.studio
WRITER = "agy:gemini-4-neon"
DESIGN = {"outfit": "绸缎腰封收束成窄褶", "hair": "侧分波浪发收至耳后", "camera": "镜头贴着步伐小幅后移"}


@pytest.fixture
def executor(studio, monkeypatch):
    execute = AsyncMock()
    studio._transport.app.state.runtime.executor = SimpleNamespace(execute=execute)
    monkeypatch.setattr(api, "generate", AsyncMock(side_effect=AssertionError("预览不应调用视频生成")))
    return execute


def _write(state, writer=WRITER):
    return {key: state[key] for key in ("style_revision", "order", "prompt_revision")} | {"writer": writer}


def _result(state):
    return SimpleNamespace(data={"items": [dict(id=i, **DESIGN) for i in state["order"]]})


def _check_looks(state):
    catalog = {shot["id"]: shot for shot in state["shots"]}
    sections = state["prompt"].split("｜LOOK ")[1:]
    for i, section in zip(state["order"], sections, strict=True):
        shot = catalog[i]
        assert f'{shot["costume"]} × {shot["jade"]}' in section.splitlines()[0]
        for part, line in zip(("耳饰", "吊坠", "戒指", "手镯"), section.splitlines()[2:6], strict=True):
            assert part in line and shot["jade"] in line
            assert shot["color"] in line


@pytest.mark.parametrize(("width", "height"), [(480, 854), (854, 480)])
def test_custom_names_swap_on_their_exact_local_title_frames(width, height):
    palette = (*PALETTE, color_look("蜜桃粉", "桃夭"))
    order = [len(palette), 13, 12, 11, 14, 9, 10, 8]
    events = list(_events(order, palette=palette, width=width, height=height))
    for look, first, stop in planned(order, 26):
        for frame in range(first, stop):
            words = "".join(text.split("}")[-1] for role, start, end, text in events
                            if role in ("jade", "dress") and round(start*24) <= frame < round(end*24))
            if not look or (first == 0 and frame >= 43) or frame >= 571:
                assert not words
            else:
                current = palette[look - 1]
                assert words == current.jade + current.costume


async def test_extra_jades_work_in_any_slot_and_the_8_look_limit_survives_pinning(studio):
    base = (await studio.get(URL)).json()
    assert sorted(base["order"]) == list(range(1, 9))
    names = {s["id"]: s["jade"] for s in base["shots"]}
    assert {names[i] for i in range(9, 15)} == {"粉紫色", "油青", "苹果绿", "甜绿", "辣阳绿", "阳绿"}
    order = [11, 13, 9, 14, 12, 10, 1, 4]
    payload = {"order": order, "pin_green": False, "shuffle": False}
    updated = (await studio.post(URL + "/order", json=payload)).json()
    assert updated["order"] == order
    assert updated["beat_frames"] == base["beat_frames"]
    _check_looks(updated)
    assert (await studio.post(URL + "/order", json=payload | {"order": [*order, 8]})).status_code == 422
    await studio.post(URL + "/order", json=payload | {"pin_green": True})
    pinned = (await studio.get(URL)).json()
    assert len(pinned["order"]) <= 8
    if pinned["pin_green"]:
        assert pinned["order"][-1] == 8


async def test_add_color_to_full_show_preserves_palette_position_and_timing(studio, tmp_path):
    base = (await studio.get(URL)).json()
    payload = {"jade": "蜜桃粉", "costume": "桃夭", "color": "柔润的蜜桃粉色",
               "prompt_revision": base["prompt_revision"]}
    assert (await studio.post(URL + "/color", json=payload)).status_code in (409, 422)
    assert (await studio.get(URL)).json() == base
    old_id = next(i for i in base["order"] if i != 8)
    response = await studio.post(URL + "/color", json=payload | {"replace_id": old_id})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["prompt_revision"] > base["prompt_revision"]
    catalog = {s["jade"]: s for s in updated["shots"]}
    assert all(shot["jade"] in catalog for shot in base["shots"])
    new = catalog["蜜桃粉"]
    assert new["id"] > 14 and new["color"] == payload["color"] and new["costume"] == "桃夭"
    assert updated["order"] == [new["id"] if i == old_id else i for i in base["order"]]
    assert updated["beat_frames"] == base["beat_frames"]
    _check_looks(updated)
    stale = payload | {"jade": "烟粉", "replace_id": new["id"]}
    assert (await studio.post(URL + "/color", json=stale)).status_code == 409
    async with test_runway_api.client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == updated


async def test_single_chinese_jade_name_uses_defaults_and_rejects_bad_input(studio):
    base = (await studio.post(URL + "/order", json={"order": [8], "shuffle": False})).json()
    payload = {"costume": "", "color": "", "prompt_revision": base["prompt_revision"]}
    for invalid in ("", "蜜桃粉、油青", "@图片2", "蜜桃粉\n新分镜"):
        assert (await studio.post(URL + "/color", json=payload | {"jade": invalid})).status_code == 422
    response = await studio.post(URL + "/color", json=payload | {"jade": "蜜桃粉"})
    assert response.status_code == 200, response.text
    updated = response.json()
    custom = next(s for s in updated["shots"] if s["jade"] == "蜜桃粉")
    assert custom["costume"] and custom["color"]
    assert sorted(updated["order"]) == [8, custom["id"]]
    _check_looks(updated)


async def test_writer_only_changes_directions_and_stale_approval_never_starts_a_video(studio, executor, tmp_path):
    start = (await studio.get(URL)).json()
    styles = ["秦国风格", "东北大棉袄"]
    base = (await studio.post(URL + "/styles", json={
        "style_revision": start["style_revision"], "styles": styles,
    })).json()
    assert set(styles) <= set(base["styles"])
    executor.return_value = _result(base)
    response = await studio.post(URL + "/write", json=_write(base))
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["writer"] == WRITER and updated["prompt_revision"] > base["prompt_revision"]
    assert all(updated[k] == base[k] for k in ("order", "beat_frames", "slot_timings", "styles"))
    _check_looks(updated)
    assert all(phrase in updated["prompt"] for phrase in DESIGN.values())
    async with test_runway_api.client(tmp_path) as reopened:
        assert (await reopened.get(URL)).json() == updated
    stale = test_runway_api.approval(updated) | {"prompt_revision": base["prompt_revision"]}
    assert (await studio.post(URL + "/generate", json=stale)).status_code == 409
    api.generate.assert_not_called()
    assert (await studio.post(URL + "/write", json=_write(base))).status_code == 409
    restored = (await studio.post(URL + "/write", json=_write(updated, writer=""))).json()
    assert restored["writer"] == "" and restored["prompt_revision"] > updated["prompt_revision"]
    assert restored["prompt"] == base["prompt"]
    executor.assert_awaited_once()


async def test_writer_rejects_outdated_selection_or_unsupported_model_before_dispatch(studio, executor):
    base = (await studio.get(URL)).json()
    current = _write(base)
    for patch, status in (
        ({"order": base["order"][::-1]}, 409),
        ({"style_revision": base["style_revision"] + 1}, 409),
        ({"prompt_revision": base["prompt_revision"] + 1}, 409),
        ({"writer": "unavailable:test"}, 422),
    ):
        response = await studio.post(URL + "/write", json=current | patch)
        assert response.status_code == status, response.text
    assert (await studio.get(URL)).json() == base
    executor.assert_not_awaited()


async def test_reorder_keeps_each_draft_with_its_jade_and_palette_change_resets_it(studio, executor):
    order = [9, 2, 11, 8]
    base = (await studio.post(URL + "/order", json={"order": order, "shuffle": False})).json()
    shapes = {9: "披肩绣出鲸纹", 2: "提花褶裙及踝", 11: "长袍绣有翎羽", 8: "宽阔单肩礼服"}
    reply = _result(base)
    for item in reply.data["items"]:
        item["outfit"] = shapes[item["id"]]
    reply.data["items"].reverse()
    executor.return_value = reply
    written = (await studio.post(URL + "/write", json=_write(base))).json()
    moved = (await studio.post(URL + "/order", json={"order": [11, 2, 9, 8], "shuffle": False})).json()
    assert written["writer"] == moved["writer"] == WRITER
    for state in (written, moved):
        _check_looks(state)
        for i, section in zip(state["order"], state["prompt"].split("｜LOOK ")[1:], strict=True):
            assert [k for k, text in shapes.items() if text in section] == [i]
    new = (await studio.post(URL + "/color", json={
        "jade": "蜜桃粉", "replace_id": 2, "prompt_revision": moved["prompt_revision"],
    })).json()
    assert new["writer"] == "" and not any(phrase in new["prompt"] for phrase in shapes.values())
    _check_looks(new)
    executor.assert_awaited_once()


async def test_inflight_write_prevents_concurrent_prompt_changes_or_dispatch(studio, executor):
    entered, release = asyncio.Event(), asyncio.Event()
    base = (await studio.get(URL)).json()

    async def delayed(*args, **kwargs):
        entered.set()
        await release.wait()
        return _result(base)

    executor.side_effect = delayed
    pending = asyncio.create_task(studio.post(URL + "/write", json=_write(base)))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        rev = {"prompt_revision": base["prompt_revision"]}
        for path, payload in (
            ("write", _write(base)),
            ("color", rev | {"jade": "蜜桃粉", "replace_id": 1}),
            ("styles", {"style_revision": base["style_revision"], "styles": ["唐代"]}),
            ("settings", {"model": base["model"], "duration": 18}),
            ("order", {"order": [4, 2]}),
            ("generate", test_runway_api.approval(base) | rev),
        ):
            response = await asyncio.wait_for(studio.post(f"{URL}/{path}", json=payload), 2)
            assert response.status_code == 409, path
        assert (await studio.get(URL)).json() == base
    finally:
        release.set()
        result = await pending
    assert result.status_code == 200
    api.generate.assert_not_called()
    executor.assert_awaited_once()


@pytest.mark.parametrize("outfit", [
    "油青外套与及膝短裙", "丰盈雍容苹果绿礼服", "深蓝外套搭配细褶长裙",
    "鲜红领口拼接青绿长袍", "黑白印花长裙", "半袖礼服配橘黄裙摆",
])
async def test_writer_cannot_introduce_another_colour(studio, executor, outfit):
    base = (await studio.post(URL + "/order", json={"order": [5]})).json()
    bad = _result(base)
    bad.data["items"][0]["outfit"] = outfit
    executor.return_value = bad
    response = await studio.post(URL + "/write", json=_write(base))
    assert response.status_code == 502
    assert (await studio.get(URL)).json() == base


@pytest.mark.parametrize("invalid", ["color", "id"])
async def test_rejected_draft_does_not_poison_manual_retry_cache(studio, tmp_path, invalid):
    # An apparently successful result can pass the generic schema but fail
    # application rules. Exercise the real SQLite cache with a private stub.
    store = StateStore(tmp_path / "writer.db")
    await store.init()
    base = (await studio.get(URL)).json()
    first = _result(base).data
    if invalid == "color":
        first["items"][0]["outfit"] = "全身改用红色外套"
    else:
        first["items"][0]["id"] = 99
    provider = "agy.neon4"
    invoke = AsyncMock(side_effect=[
        CapabilityResult(provider=provider, data=first),
        CapabilityResult(provider=provider, data=_result(base).data),
    ])
    router = CapabilityRouter(tmp_path / "local.yaml")
    router.register_provider(provider, SimpleNamespace(invoke=invoke), max_concurrency=1)
    router.update_route_hot(CapabilityType.LLM_STRUCTURED.value, [provider])
    studio._transport.app.state.runtime.executor = GuardedExecutor(store, router)
    payload = _write(base)
    assert (await studio.post(URL + "/write", json=payload)).status_code == 502
    assert (await studio.get(URL)).json() == base
    assert invoke.await_count == 1
    retry = await studio.post(URL + "/write", json=payload)
    assert retry.status_code == 200, retry.text
    assert invoke.await_count == 2
    assert DESIGN["outfit"] in retry.json()["prompt"]


async def test_approved_revision_submits_exact_preview_without_rewriting(studio, executor, monkeypatch, tmp_path):
    base = (await studio.get(URL)).json()
    executor.return_value = _result(base)
    draft = (await studio.post(URL + "/write", json=_write(base))).json()
    submit = AsyncMock(return_value=tmp_path / "mock.mp4")
    monkeypatch.setattr(api, "generate", submit)
    monkeypatch.setattr(api, "finish", lambda src, dest, **kw: dest.write_bytes(b"local fake"))
    payload = test_runway_api.approval(draft) | {"prompt_revision": draft["prompt_revision"]}
    response = await studio.post(URL + "/generate", json=payload)
    assert response.status_code == 200, response.text
    assert (await test_runway_api.wait_for_result(studio))["status"] == "ready"
    submit.assert_awaited_once()
    assert submit.await_args.kwargs["prompt"] == draft["prompt"]
    executor.assert_awaited_once()


@pytest.mark.parametrize("fault", ["missing", "duplicate", "color", "short", "long", "offline"])
async def test_failed_writer_does_not_overwrite_last_approved_draft(studio, executor, fault):
    base = (await studio.get(URL)).json()
    executor.return_value = _result(base)
    saved = (await studio.post(URL + "/write", json=_write(base))).json()
    executor.return_value = _result(saved)
    items = executor.return_value.data["items"]
    if fault == "missing":
        items.pop()
    elif fault == "duplicate":
        items[0]["id"] = items[1]["id"]
    elif fault == "color":
        items[0]["outfit"] = "全身改用红色外套"
    elif fault == "short":
        items[0]["hair"] = "发髻"
    elif fault == "long":
        items[0]["camera"] = "镜头平移" * 23
    else:
        executor.side_effect = RuntimeError("模拟离线")
    response = await studio.post(URL + "/write", json=_write(saved))
    assert response.status_code in (400, 422, 502, 503), response.text
    assert (await studio.get(URL)).json() == saved
    api.generate.assert_not_called()
