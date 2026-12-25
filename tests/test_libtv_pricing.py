"""No live CLI, account or provider calls in this suite."""
import json
import time
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import libtv_pricing as p
from server.libtv_pricing import _account_info as cli_account_info
from server.studio_api import build_studio_router
from server.studio_settings import default_studio_settings, load_studio_settings, save_studio_settings

MEMBER = "至尊版VIP-92000积分 连续包月"
NOW = int(datetime(2026, 12, 15, 14, tzinfo=p._CST).timestamp())
DATES = "活动时间：12月1日–12月17日24点。"
ALL = DATES + "新老会员使用，无参考视频。"


def row(name, discount, desc=ALL):
    return {"type": "table", "left": name, "right": f"{discount}折·¥{{unitPrice*16.8}}/秒", "desc": desc}


def catalog(*offers, at=NOW, name="至尊版 月包"):
    levels = [{"name": name, "benefits": list(offers)}]
    return [{"startTime": at - 60, "endTime": at + 86400, "linkUrl": json.dumps({"membershipLevels": levels})}]


def account(member=MEMBER, active=True, kind=1):
    return {"activeAccount": {
        "accountId": "must-not-leak", "accountType": kind,
        "memberAccount": {"memberName": member, "effective": active, "accountLevel": 7},
    }}


def test_exact_plan_model_reference_resolution_and_calendar():
    entries = catalog(
        row("SD 2.5 Flash 有参", 2.6, DATES + "新老会员携带参考视频"),
        row("SD 2.5 Flash 无参", 6, DATES + "新老会员（480P/720P，不携带参考视频）"),
        row("MAGI-2 有参", 6, DATES + "新购至尊会员携带参考视频享14天优惠"),
        row("HappyWan 全场景", 8, "12月8日15点–12月21日24点。新老会员使用HappyWan、HappyWan-Prime"),
        row("Wan 3.0", 8, "9月16日 18:00:00-2027年1月4日 23:59:59，新老会员使用"),
        row("SD 2.5 无参", 8.4, ALL + "每个账户限享一次"),
    ) + catalog(row("SD 2.5 无参", 5), name="至尊版 年包 92000")
    rates, expires, possible = p.match_benefits(entries, MEMBER, NOW)
    assert possible["magi_2"]["1080p"]["discount"] == 0.6
    assert "新购" in possible["magi_2"]["1080p"]["note"]
    assert "seedance_2_5_flash" not in possible
    assert expires == NOW + 360
    assert set(rates) == {"seedance_2_5_flash", "happywan", "happywan_prime", "wan_3_0"}
    assert rates["wan_3_0"]["480p"] == {
        "discount": 0.8, "base_credits_per_sec": 5, "ends_at": datetime(2027, 1, 5, tzinfo=p._CST).timestamp(),
    }
    assert rates["seedance_2_5_flash"]["720p"]["discount"] == 0.6
    assert len(rates["happywan_prime"]) == len(rates["happywan"]) == 3
    assert sum(map(len, rates.values())) == 11


def test_wan_480p_26s_canvas_and_old_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(p.time, "time", lambda: NOW)
    rates, expires, _ = p.match_benefits(catalog(row("Wan 3.0", 8)), MEMBER, NOW)
    pricing = {"status": "synced", "checked_at": NOW, "expires_at": expires, "discounts": rates}
    model = "wan_3_0"
    old = {"480p": 10, "720p": 20, "1080p": 35}
    path = tmp_path / "app_settings.json"
    path.write_text(json.dumps({"model_credit_rates": {model: old}}))
    settings = load_studio_settings(tmp_path)
    assert settings["model_credit_rates"][model] == old | {"480p": 5}
    assert p.video_estimate(model, "480P", 26, 1, settings, {})["credits_used"] == 130
    quote = p.video_estimate(model, "480P", 26, 1, settings, pricing)
    assert quote["credits_used"] == 104 and quote["credits_discount"] == 0.8
    assert quote["credits_reference_seconds"] == 0 and quote["credits_source"] == "estimated"
    assert p.video_estimate(model, "480p", 26, 2, settings, pricing)["credits_used"] == 208
    path.write_text(json.dumps({"model_credit_rates": {model: old | {"480p": 7}}}))
    assert load_studio_settings(tmp_path)["model_credit_rates"][model]["480p"] == 7
    save_studio_settings({"model_credit_rates": {model: old}}, tmp_path)
    assert load_studio_settings(tmp_path)["model_credit_rates"][model] == old


def test_flash_480p_canvas_discounts_and_actual_reference_debit(monkeypatch):
    entries = catalog(row("SD 2.5 Flash 无参", 6), row("SD 2.5 Flash 有参", 2.6, DATES + "新老会员携带参考视频"))
    regular, expires, mixed = p.match_benefits(entries, MEMBER, NOW)
    monkeypatch.setattr(p.time, "time", lambda: NOW)
    model = "seedance_2_5_flash"
    assert model not in mixed
    pricing = {"status": "synced", "checked_at": NOW, "expires_at": expires,
               "discounts": regular, "reference_offers": mixed}
    cfg = default_studio_settings()
    assert p.video_estimate(model, "480p", 5, 1, cfg, pricing)["credits_used"] == 39
    recorded = dict(credits_used=91, credits_reference_seconds=2, credits_conditional=24)
    p.settle_credits(recorded, actual=None, cached=False, unit_price=0.008)
    assert recorded == dict(credits_used=91, credits_reference_seconds=2, credits_conditional=24)


def test_no_mixing_plans_and_conflicting_discounts():
    entries = catalog(row("Wan 3.0", 8)) + catalog(row("Wan 3.0", 5))
    assert not p.match_benefits(entries, MEMBER, NOW)[0]
    entries = catalog(row("Wan 3.0", 8), name="至尊版 年包 50500")
    with pytest.raises(ValueError):
        p.match_benefits(entries, "至尊版VIP-92000积分 连续包年", NOW)
    with pytest.raises(ValueError):
        p.match_benefits(entries, MEMBER, NOW + 86400)
    rates, _, _ = p.match_benefits(catalog(row("SD 2.5 无参", 8, ALL + "仅限720P")), MEMBER, NOW)
    assert set(rates["seedance_2_5"]) == {"720p"}


def test_other_libtv_models_need_a_specific_better_video_offer(monkeypatch):
    entries = catalog(
        row("HappyWan", 8), row("HappyWan 有参", 6, DATES + "新老会员携带参考视频"),
        row("Wan 3.0 有参", 6, DATES + "新老会员不携带参考视频"),
    )
    regular, expires, video = p.match_benefits(entries, MEMBER, NOW)
    assert set(video) == {"happywan"}
    monkeypatch.setattr(p.time, "time", lambda: NOW)
    quote = {"status": "synced", "checked_at": NOW, "expires_at": expires,
             "discounts": regular, "reference_offers": video}
    rule = video["happywan"]["720p"]
    assert p.effective_offer(quote, "happywan", "720p", with_video=True) is None
    rule["reference_seconds"] = 2
    assert p.effective_offer(quote, "happywan", "720p", with_video=True) == rule
    rule["discount"] = 0.8
    assert p.effective_offer(quote, "happywan", "720p", with_video=True) is None


@pytest.mark.parametrize("candidate", [
    row("Wan 3.0", 8, "新老会员，日期待定"),
    row("Wan 3.0", 8, "11月1日–11月18日24点。新老会员"),
    row("Wan 3.0", 8, "12月15日15点–12月18日24点。新老会员"),
    row("Wan 3.0", 8, DATES + "新老会员需携带参考视频"),
    row("Wan 3.0", 8, DATES + "限新购会员"),
    row("Wan 3.0", 8, ALL + "需额外购买"),
    row("Wan 3.0", "6~8"), row("Wan 3.0", -2), row("Wan 3.0", 12),
    row("Wan 3.0 Prime", 5), row("SD 2.5 Flash Pro", 4),
])
def test_ambiguous_and_expired_rules_are_not_prices(candidate):
    assert not p.match_benefits(catalog(candidate), MEMBER, NOW)[0]


def test_window_exact_boundary_new_year_and_explicit_year():
    end = int(datetime(2027, 1, 5, tzinfo=p._CST).timestamp())
    for desc in ("9月16日18点–1月4日24点", "9月16日18:00:00-2027年1月4日23:59:59"):
        assert p._window(desc, end - 1)[1] == end
        assert not p._window(desc, end)
    assert p._window("12月1日–12月17日24点", NOW)
    assert not p._window("12月1日–12月17日24点", int(datetime(2026, 12, 18, tzinfo=p._CST).timestamp()))


def test_submission_quote_ignores_legacy_discounts_on_libtv_only():
    cfg = default_studio_settings()
    mid = "wan_3_0"
    cfg["model_credit_rates"][mid]["480p"] = 10
    cfg["model_discounts"][mid] = 0.5
    now = int(time.time())
    rule = {"discount": 0.8, "ends_at": now + 86400}
    pricing = {"status": "synced", "checked_at": now, "expires_at": now + 360, "discounts": {mid: {"480p": rule}}}

    def estimate():
        return p.video_estimate(mid, "480P", 15, 1, cfg, pricing)

    snap = estimate()
    assert snap["credits_used"] == 120 and snap["credits_discount_source"] == "libtv"
    assert snap["credits_source"] == "estimated" and snap["cost_cny"] == 0.96
    assert p.video_estimate(mid, "720p", 15, 1, cfg, pricing)["credits_used"] == 300
    assert p.video_estimate("flova_wan_3_0", "480p", 15, 1, cfg, pricing)["credits_discount_source"] == "manual"
    rule["ends_at"] = now
    assert estimate()["credits_used"] == 150
    rule["ends_at"] = now + 100
    pricing["expires_at"] = now
    assert estimate()["credits_used"] == 150
    assert snap["credits_used"] == 120 and cfg["model_discounts"][mid] == 0.5
    pricing["expires_at"] += 100
    cfg["model_credit_rates"][mid]["480p"] = 0
    assert estimate()["credits_used"] == 0
    cfg["model_credit_rates"][mid]["480p"] = 3
    rule["discount"] = 0.5
    assert p.video_estimate(mid, "480p", 5, 3, cfg, pricing)["credits_used"] == 24
    p.settle_credits(snap, actual=None, cached=False, unit_price=1)
    assert snap["cost_cny"] == 0.96
    p.settle_credits(snap, actual=101, cached=False, unit_price=0.01)
    assert snap == {"credits_source": "actual", "credits_used": 101, "cost_cny": 1.01, "credits_reference_seconds": 0}
    p.settle_credits(snap, actual=101, cached=True, unit_price=0.01)
    assert snap == {"credits_source": "cached", "credits_used": 0, "cost_cny": 0, "credits_reference_seconds": 0}


@pytest.mark.parametrize("model,size,factor,net,gross,discounted", [
    ("magi_2", "1080p", 0.60, 7.2, 84, 50),
    ("seedance_2_5_flash", "720p", 0.5, 14, 196, 98),
])
def test_five_second_canvas_quotes_include_reference_duration(model, size, factor, net, gross, discounted):
    now = int(time.time())
    cfg = default_studio_settings()
    saved = cfg["model_credit_rates"][model][size]
    rule = {"discount": factor, "discounted_credits_per_sec": net, "reference_seconds": 2, "ends_at": now + 60}
    pricing = {"status": "synced", "checked_at": now, "expires_at": now + 60,
               "reference_offers": {model: {size: rule}}}
    for count in (1, 2):
        quote = p.video_estimate(model, size, 5, count, cfg, pricing, reference_seconds=2)
        assert quote["credits_used"] == gross * count
        assert quote["credits_conditional"] == discounted * count
    assert cfg["model_credit_rates"][model][size] == saved
    assert not p.video_estimate(model, size, 5, 1, cfg, pricing)["credits_conditional"]


def test_sync_endpoint_cache_account_change_and_offline_no_discount(monkeypatch, tmp_path):
    monkeypatch.setenv("FVIDEO_APP_WORKSPACE", str(tmp_path))
    now = int(time.time())
    member = AsyncMock(return_value=account())
    desc = f"{datetime.fromtimestamp(now, p._CST).year}年1月1日–12月31日24点。新老会员"
    feed = AsyncMock(return_value=catalog(row("Wan 3.0", 8, desc), at=now))
    monkeypatch.setattr(p, "_account_info", member)
    monkeypatch.setattr(p, "_fetch_catalog", feed)
    app = FastAPI()
    app.include_router(build_studio_router())
    url = "/api/v1/studio/libtv/pricing"
    save_studio_settings({"model_discounts": {"wan_3_0": 0.55}}, tmp_path)
    before = (tmp_path / "app_settings.json").read_bytes()
    with TestClient(app) as client:
        resp = client.get(url)
        assert resp.headers["cache-control"] == "no-store"
        assert "must-not-leak" not in resp.text
        assert resp.json()["discounts"]["wan_3_0"]["480p"]["discount"] == 0.8
        assert client.get(url).json()["status"] == "synced"
        feed.assert_awaited_once_with(2)
        assert client.get(url + "?refresh=true").json()["status"] == "synced"
        assert feed.await_count == 2
        member.return_value = account("高级版VIP 连续包月")
        assert client.get(url).json()["discounts"] == {}
        member.return_value = account(active=False)
        assert client.get(url).json()["status"] == "inactive"
        member.return_value = account()
        feed.side_effect = TimeoutError("private error")
        failed = client.get(url + "?refresh=true")
        assert failed.json()["status"] == "unavailable" and not failed.json()["discounts"]
        assert "private" not in failed.text
        assert (tmp_path / "app_settings.json").read_bytes() == before
    saved = load_studio_settings(tmp_path)
    assert saved["model_discounts"]["wan_3_0"] == 0.55
    assert p.video_estimate("wan_3_0", "480p", 15, 1, saved, failed.json())["credits_used"] == 75


def _input_schema(video, count=5):
    return {"properties": {
        "modeType": {"mixed2videoConfig": {"videoMax": count}},
        "duration": {"min": 4},
        "mediaConstraints": {"video": video, "audio": {"duration": {"min": 5}}},
    }}


@pytest.mark.parametrize("video,count,expected", [
    ({}, 5, 2), ({"duration": {"min": 2, "max": 30}}, 1, 2),
    ({"duration": {"min": 4}}, 1, 4), ({"duration": {"min": 4, "max": 4}}, 1, None),
    ({"duration": {"min": 4}, "totalDuration": {"max": 4}}, 1, None),
    ({"duration": {"min": 5}}, 1, None), ({}, 0, None),
])
def test_reference_length_uses_only_video_input_limits(video, count, expected):
    assert p.reference_length(_input_schema(video, count)) == expected


@pytest.mark.asyncio
async def test_cold_flash_quote_allows_slow_member_and_schema_queries(monkeypatch):
    key = p.LIBTV_MODELS["seedance_2_5_flash"]["key"]
    feed = catalog(row("SD 2.5 Flash 有参", 5, DATES + "新老会员携带参考视频"))

    async def slow_cli(args, *, cwd, timeout_sec):
        # Simulate an eight-second response without waiting or contacting LibTV.
        if timeout_sec < 8:
            raise TimeoutError()
        if args == ["account", "info"]:
            return account()
        assert args == ["model", key]
        return {"modelKey": key, "schema": _input_schema({"duration": {"min": 2}})}

    monkeypatch.setattr(p.time, "time", lambda: NOW)
    monkeypatch.setattr(p, "run_libtv_cli", slow_cli)
    monkeypatch.setattr(p, "_account_info", cli_account_info)
    monkeypatch.setattr(p, "_fetch_catalog", AsyncMock(return_value=feed))
    pricing = await p.get_libtv_pricing(refresh=True)
    assert pricing["status"] == "synced"
    quote = p.video_estimate("seedance_2_5_flash", "480p", 26, 1, default_studio_settings(),
                             pricing, reference_seconds=2)
    assert quote["credits_conditional"] == 182


@pytest.mark.asyncio
async def test_sync_reads_video_input_minimum_and_exact_billed_length(monkeypatch):
    now = int(time.time())
    desc = f"{datetime.fromtimestamp(now, p._CST).year}年1月1日–12月31日24点。新购会员携带参考视频"
    header = {"type": "sectionTitle", "desc": "MAGI-2为1080P，其余为720P，模型折扣后单秒消耗积分数"}
    feed = catalog(header, row("MAGI-2 有参", 6, desc), at=now)
    monkeypatch.setattr(p, "_account_info", AsyncMock(return_value=account()))
    monkeypatch.setattr(p, "_fetch_catalog", AsyncMock(return_value=feed))
    key = p.LIBTV_MODELS["magi_2"]["key"]
    model = AsyncMock(return_value={"modelKey": key, "schema": _input_schema({"duration": {"min": 4}})})
    monkeypatch.setattr(p, "run_libtv_cli", model)
    result = await p.get_libtv_pricing(refresh=True)
    assert model.await_args.args[0] == ["model", key]
    offer = result["reference_offers"]["magi_2"]["1080p"]
    assert offer["reference_seconds"] == 4
    assert offer["reference_duration"] == round(97 / 24, 6)
    assert offer["discounted_credits_per_sec"] == 16.8
    assert "新购会员" in offer["note"]
    model.side_effect = TimeoutError()
    assert not (await p.get_libtv_pricing(refresh=True))["reference_offers"]


@pytest.mark.asyncio
async def test_flash26_tracks_only_current_cli_eligible_rates(monkeypatch):
    monkeypatch.setattr(p.time, "time", lambda: NOW)
    monkeypatch.setattr(p, "_account_info", AsyncMock(return_value=account()))
    model = "seedance_2_6_flash"
    base = "新老会员使用 Seedance 2.6 Flash 可享折扣（含所有分辨率）"
    reference = "仅限720P，且携带参考视频。规则暂不适用CLI"
    entries = catalog(
        {"type": "sectionTitle", "desc": "MAGI-2为1080P，其余为720P，模型折扣后单秒消耗积分数"},
        dict(row("SD 2.6 Flash全场景", 8, DATES + base), right="8折·¥{unitPrice*14.4}/秒"),
        dict(row("SD 2.6 Flash 有参", 4, DATES + reference), right="4折·¥{unitPrice*7.2}/秒"),
    )
    fetch = AsyncMock(return_value=entries)
    monkeypatch.setattr(p, "_fetch_catalog", fetch)
    schema = AsyncMock()
    monkeypatch.setattr(p, "_input_length", schema)
    pricing = await p.get_libtv_pricing(refresh=True)
    assert "4 折" in pricing["notices"][model]["720p"]
    assert "不适用于 CLI" in pricing["notices"][model]["720p"]
    assert "4 折仅限 720P 且需参考视频" in pricing["notices"][model]["480p"]
    assert "不适用于 CLI" in pricing["notices"][model]["480p"]
    assert model not in pricing["reference_offers"]
    schema.assert_not_called()
    cfg = default_studio_settings()
    quote = p.video_estimate(model, "720p", 15, 1, cfg, pricing)
    assert quote["credits_used"] == 216 and quote["credits_discount"] == 0.8
    assert quote["credits_reference_seconds"] == 0 and not quote["credits_conditional"]
    for size, expected in (("480p", 187), ("1080p", None)):
        other = p.video_estimate(model, size, 26, 1, cfg, pricing)
        assert other["credits_used"] == expected
        assert other["credits_discount"] == 0.8 and other["credits_discount_source"] == "libtv"
        assert other["credits_reference_seconds"] == 0 and not other["credits_conditional"]
    # A later ordinary campaign is allowed to replace the old price without a client update.
    fetch.return_value = catalog(row("Seedance 2.6 Flash", 4, DATES + base))
    new = await p.get_libtv_pricing(refresh=True)
    assert new["notices"] == {}
    assert p.video_estimate(model, "720p", 15, 1, cfg, new)["credits_used"] == 108
    monkeypatch.setattr(p.time, "time", lambda: NOW + 400)
    assert p.video_estimate(model, "720p", 15, 1, cfg, new)["credits_used"] == 270
    assert p.video_estimate(model, "480p", 26, 1, cfg, pricing)["credits_used"] == 234
    assert quote["credits_used"] == 216


def test_repeated_flash_campaign_is_tracked_by_start_date(monkeypatch):
    now = int(datetime(2027, 1, 3, tzinfo=p._CST).timestamp())
    monkeypatch.setattr(p.time, "time", lambda: now)
    model = "seedance_2_5_flash"
    feed = catalog(row("SD 2.5 Flash 有参", 2.6, "1月1日–1月10日。新老会员携带参考视频"), at=now)
    _, expires, possible = p.match_benefits(feed, MEMBER, now)
    offer = possible[model]["720p"]
    offer["reference_seconds"] = 2
    pricing = {"status": "synced", "checked_at": now, "expires_at": expires, "reference_offers": possible}
    assert p.effective_offer(pricing, model, "720p", with_video=True) == offer
    del offer["starts_at"]
    assert p.effective_offer(pricing, model, "720p", with_video=True) is None
