"""Read LibTV's public membership benefits and match the active CLI membership locally.

Image + voice alone does not count as video input. Published RMB examples include
subscription gifts and are not the user's per-credit cost.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from plugins.custom.libtv_cli import LIBTV_MODELS, LIBTV_VIDEO_REFERENCE_MODELS, estimate_video_credits, run_libtv_cli

_BENEFITS = "https://api2.liblib.art/api/www/landing-activities/list"
_CST = timezone(timedelta(hours=8))
_TTL = 300
# A cold quote checks membership, the benefits table, then model schemas in parallel.
# Each CLI call can take 7–8 seconds. Keep the total below the Studio client's 35s.
_CLI_TIMEOUT = 12
_QUOTE_TIMEOUT = 30
# Exact video stream durations of the supplied 24 fps short and extended gray clips.
_CLIP_LENGTHS = {2: 2.0, 4: round(97 / 24, 6)}
# LibTV canvas quotes checked 2026-12-15, 480P: 65/5 and 91/(5+2).
# Only the base unit is recorded. The discount always comes from the active membership.
_CANVAS_BASE_RATES = {
    ("seedance_2_5_flash", "480p"): 13.0,
    # Wan 3.0, 26 s without a video input: 130 before the account-specific discount.
    ("wan_3_0", "480p"): LIBTV_MODELS["wan_3_0"]["credits_per_sec"]["480p"],
}
_MODELS = {
    "wan3.0": "wan_3_0",
    "wan3": "wan_3_0",
    "happywan": "happywan",
    "happywanprime": "happywan_prime",
    "sd2.6flash": "seedance_2_6_flash",
    "seedance2.6flash": "seedance_2_6_flash",
    "sd2.5flash": "seedance_2_5_flash",
    "seedance2.5flash": "seedance_2_5_flash",
    "sd2.5": "seedance_2_5",
    "seedance2.5": "seedance_2_5",
    "sd2.5样片": "seedance_2_5_draft",
    "magi2": "magi_2",
}
_DATE = re.compile(
    r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:\s*(\d{1,2})(?:点|时|:(\d\d)(?::(\d\d))?))?"
)
# Conditions that cannot be verified from an active subscription alone.
_CONDITIONAL = re.compile(
    r"新购|新开通|首购|首次|领取|兑换|首单|限享|限量|购买|白名单|指定用户|邀请|前\d+[次条]|"
    r"限[每个]|限\d+[天次条]|每日|仅限新|折上折|参考视频时长|(?:开通|生效)后"
)
_NO_CLI = re.compile(
    r"(?:不适用|不支持|不含|不包含|不面向|不覆盖|排除|不开放|不适用于|不包括).{0,8}(?:CLI|命令行)"
    r"|(?:CLI|命令行).{0,8}(?:不适用|不支持|不可用|不享受|不参与|除外)"
    r"|仅限(?:网页|网站|画布|Web端|App端)", re.I,
)


_RETIRED_FLASH_END = int(datetime(2026, 12, 25, tzinfo=_CST).timestamp())


def _restriction(model: str, with_video: bool, discount: float, desc: str, starts_at: int) -> str:
    if _NO_CLI.search(re.sub(r"\s+", "", desc)):
        return "活动不适用于 CLI，未计入报价"
    # The old 14-day benefit may still appear in a membership catalogue after
    # this account's entitlement ended. Other verified promotions remain live.
    if with_video and model == "seedance_2_5_flash" and discount == 0.26 and starts_at < _RETIRED_FLASH_END:
        return "优惠已结束，未计入报价"
    return ""


def _window(text: str, now: int) -> tuple[int, int] | None:
    """Convert the first advertised interval to [start, end), including cross-year events."""
    start = _DATE.search(text)
    if not start:
        return None
    end = _DATE.search(text, start.end())
    if not end or not re.fullmatch(r"\s*[-–—至到~～]+\s*", text[start.end():end.start()]):
        return None

    def instant(match: re.Match[str], year: int, closing: bool) -> datetime:
        _, month, day, hour, minute, second = match.groups()
        dt = datetime(year, int(month), int(day), tzinfo=_CST)
        if hour == "24" and int(minute or 0) == int(second or 0) == 0:
            return dt + timedelta(days=1)
        if not hour and closing:
            return dt + timedelta(days=1)
        dt = dt.replace(hour=int(hour or 0), minute=int(minute or 0), second=int(second or 0))
        return dt + timedelta(seconds=int(closing and second == "59"))

    crosses_year = int(end[2]) < int(start[2])
    year = datetime.fromtimestamp(now, _CST).year
    years = [int(start[1])] if start[1] else [year - 1, year]
    for first in years:
        last = int(end[1]) if end[1] else first + crosses_year
        try:
            a, b = instant(start, first, False), instant(end, last, True)
        except ValueError:
            continue
        if a.timestamp() <= now < b.timestamp() and b - a <= timedelta(days=366):
            return int(a.timestamp()), int(b.timestamp())
    return None


def _offers(benefits: list[dict], now: int) -> dict[tuple[bool, str, str], dict]:
    """Separate no-input rates from offers requiring video and account-level verification."""
    offers: dict[tuple[bool, str, str], dict] = {}
    conflicts = set()
    # Special gift packages can quote amortized RMB rather than credits. Only read a unit
    # multiplier where the table explicitly specifies the quoted resolution and formula.
    header = "".join(str(b.get("desc") or "") for b in benefits if b.get("type") == "sectionTitle")
    has_rates = all(label in header for label in ("MAGI-2为1080P", "其余为720P", "模型折扣后单秒消耗积分数"))
    for row in benefits:
        if row.get("type") != "table":
            continue
        name = re.sub(r"[\s()（）-]", "", str(row.get("left") or "")).lower()
        desc = re.sub(r"[ \t]", "", str(row.get("desc") or ""))
        right = str(row.get("right") or "")
        price = re.match(r"^\s*(\d+(?:\.\d+)?)\s*折(?=[·\s，,]|$)", right)
        window = _window(desc, now)
        if not price or not window or not 0 < float(price[1]) < 10:
            continue
        wants_video = name.endswith(("有参", "有参考视频", "带参考视频"))
        mid = _MODELS.get(re.sub(r"(?:全场景|[无有]参|[无有带]参考视频)$", "", name))
        if not mid:
            continue
        excludes_video = re.search(r"(?:无|不含|不带|不携带|未上传)参考视频", desc)
        if wants_video:
            if mid not in LIBTV_VIDEO_REFERENCE_MODELS or "参考视频" not in desc or excludes_video:
                continue
        elif _CONDITIONAL.search(desc) or "新老会员" not in desc:
            continue
        elif "参考视频" in desc and not excludes_video:
            continue

        targets = [mid]
        if mid == "happywan" and re.search(r"happywan[ -]?prime", desc, re.I):
            targets.append("happywan_prime")
        allowed = set(re.findall(r"\d{3,4}p|\dk", desc.lower()))
        quoted_resolution = "1080p" if mid == "magi_2" else "720p"
        rate = re.search(r"\{unitPrice\s*\*\s*(\d+(?:\.\d+)?)\}/秒", right)
        for model in targets:
            for res in LIBTV_MODELS[model]["resolutions"]:
                size = res.lower()
                if allowed and size not in allowed:
                    continue
                key = (wants_video, model, size)
                offer = {"discount": round(float(price[1]) / 10, 4), "ends_at": window[1]}
                reason = _restriction(model, wants_video, offer["discount"], desc, window[0])
                if reason:
                    offer["restriction"] = reason
                if wants_video:
                    offer["starts_at"] = window[0]
                    offer["note"] = desc[:400]
                if has_rates and model == mid and size == quoted_resolution and rate and 0 < float(rate[1]) < 1000:
                    offer["discounted_credits_per_sec"] = float(rate[1])
                elif (model, size) in _CANVAS_BASE_RATES:
                    offer["base_credits_per_sec"] = _CANVAS_BASE_RATES[model, size]
                if key in offers and offers[key] != offer:
                    conflicts.add(key)
                offers[key] = offer
    return {key: value for key, value in offers.items() if key not in conflicts}


def _tier(name: str) -> str:
    return next((m for m in ("至尊版", "豪华版", "高级版", "进阶版", "标准版", "入门版") if m in name), "")


def _period(name: str) -> str:
    match = re.search(r"([月季年])(?:包|卡|付)|包([月季年])", name)
    return (match[1] or match[2]) if match else ""


def _allowance(name: str) -> str:
    match = re.search(r"(\d{3,})(?:积分|$)", name.replace(",", "").replace(" ", ""))
    return match[1] if match else ""


def match_benefits(
    catalog: list[dict], member: str, now: int, *, notices: dict | None = None,
) -> tuple[dict, int, dict]:
    """Only apply rates common to all matching packages when the plan is ambiguous."""
    tier, period, allowance = _tier(member), _period(member), _allowance(member)
    options = []
    expires = now + _TTL + 60
    if not tier:
        raise ValueError("unrecognized membership")
    for item in catalog:
        begin, end = int(item["startTime"]), int(item["endTime"])
        if not begin <= now < end:
            continue
        levels = json.loads(item["linkUrl"])["membershipLevels"]
        for level in levels:
            name = level["name"]
            if _tier(name) != tier or (period and _period(name) != period):
                continue
            if allowance and _allowance(name) and allowance != _allowance(name):
                continue
            options.append(_offers(level["benefits"], now))
            expires = min(end, expires)
    if not options:
        raise ValueError("no matching active plan")
    discounts: dict[str, dict] = {}
    reference: dict[str, dict] = {}
    for key, value in options[0].items():
        if all(option.get(key) == value for option in options):
            wants_video, model, size = key
            if reason := value.get("restriction"):
                if notices is not None:
                    label = "有参" if wants_video else ""
                    end = datetime.fromtimestamp(value["ends_at"], _CST).strftime("%m月%d日 %H:%M")
                    heading = f"{value['discount'] * 10:g} 折{label}"
                    model_notices = notices.setdefault(model, {})
                    # The model picker advertises a single discount across resolutions.
                    # Explain its actual scope without copying the rate to other sizes.
                    if "CLI" in reason and wants_video:
                        limited = sorted(set(re.findall(r"\d{3,4}P|\dK", value["note"].upper())))
                        scope = f"仅限 {'/'.join(limited)} 且" if limited else ""
                        heading = f"限时 {value['discount'] * 10:g} 折{scope}需参考视频，"
                    message = f"{heading}{reason}（活动表截至北京时间 {end}）"
                    model_notices[size] = message
                    if "CLI" in reason and wants_video:
                        for res in LIBTV_MODELS[model]["resolutions"]:
                            model_notices.setdefault(res.lower(), message)
                    expires = min(expires, value["ends_at"])
                continue
            target = reference if wants_video else discounts
            target.setdefault(model, {})[size] = value
    return discounts, expires, reference


async def _account_info() -> dict:
    # Only use the CLI. No session material or account identifiers go to the public catalog.
    return await run_libtv_cli(["account", "info"], cwd=Path(__file__).resolve().parents[1], timeout_sec=_CLI_TIMEOUT)


async def _fetch_catalog(kind: int) -> list[dict]:
    # Same public, read-only plan table used by LibTV's membership dialog.
    headers = {"Origin": "https://www.libtv.com", "Referer": "https://www.libtv.com/"}
    async with httpx.AsyncClient(timeout=5) as client:
        response = await client.post(_BENEFITS, json={"type": kind}, headers=headers)
        response.raise_for_status()
        result = response.json()
    if result.get("code") != 0 or not isinstance(result["data"]["list"], list):
        raise ValueError("invalid membership table")
    return result["data"]["list"]


# Cache only the anonymous table, never the selected account or its entitlement.
_catalogs: dict[int, tuple[int, list[dict]]] = {}


_durations: dict[str, tuple[int, int | None]] = {}


def reference_length(schema: dict) -> int | None:
    """Read input constraints only. Output duration.min is unrelated to video references."""
    props = schema["properties"]
    mixed = props["modeType"]["mixed2videoConfig"]
    if int(mixed.get("videoMax") or 0) <= 0:
        return None
    constraints = props.get("mediaConstraints", {}).get("video", {})
    duration = constraints.get("duration", {})
    # Some mixed2video schemas specify only a clip count. Use the shortest supplied
    # clip then. Never substitute the output or audio limits for a missing video limit.
    low = float(duration.get("min", 0))
    high = min(float(duration.get("max", 30)), float(constraints.get("totalDuration", {}).get("max", 30)))
    return next((n for n, seconds in _CLIP_LENGTHS.items() if low <= seconds <= high), None)


async def _input_length(model: str, refresh: bool) -> int | None:
    checked, duration = _durations.get(model, (0, None))
    if not refresh and 0 <= time.time() - checked < _TTL:
        return duration
    key = LIBTV_MODELS[model]["key"]
    _durations.pop(model, None)
    try:
        result = await run_libtv_cli(["model", key], cwd=Path(__file__).resolve().parents[1], timeout_sec=_CLI_TIMEOUT)
        if result["modelKey"] != key:
            return None
        length = reference_length(result["schema"])
        _durations[model] = (int(time.time()), length)
        return length
    except Exception:
        return None


def effective_offer(pricing: dict, model: str, resolution: str, *, with_video: bool = False) -> dict | None:
    """Use the same validity boundary for previews, media selection and on-submit pricing."""
    now = int(time.time())
    if (
        not model or LIBTV_MODELS.get(model, {}).get("platform") != "libtv"
        or pricing.get("status") != "synced"
        or not pricing.get("checked_at", 0) <= now < pricing.get("expires_at", 0)
    ):
        return None
    group = pricing.get("reference_offers" if with_video else "discounts", {})
    rule = group.get(model, {}).get(resolution.strip().lower())
    if not rule or now >= rule.get("ends_at", 0) or not 0 < rule.get("discount", 0) < 1:
        return None
    start = rule.get("starts_at", 0)
    if now < start or _restriction(model, with_video, rule["discount"], str(rule.get("note") or ""), start):
        return None
    if with_video:
        if model not in LIBTV_VIDEO_REFERENCE_MODELS or rule.get("reference_seconds") not in (2, 4):
            return None
        ordinary = effective_offer(pricing, model, resolution)
        if ordinary and rule["discount"] >= ordinary["discount"]:
            return None
    return rule


async def _read_pricing(refresh: bool) -> dict[str, Any]:
    reference_deadline = asyncio.get_running_loop().time() + _QUOTE_TIMEOUT - 2
    account = (await _account_info())["activeAccount"]
    info = account.get("memberAccount") or {}
    if not info.get("effective"):
        return _empty("inactive", "未检测到有效会员，按本地基础费率预估")
    member = str(info.get("memberName") or "")
    kind = {1: 2, 2: 4}[int(account["accountType"])]
    now = int(time.time())
    fetched, rows = _catalogs.get(kind, (0, []))
    if refresh or not 0 <= now - fetched < _TTL or not any(int(r["endTime"]) > now for r in rows):
        _catalogs.pop(kind, None)
        rows = await _fetch_catalog(kind)
        fetched = int(time.time())
    now = int(time.time())
    notices: dict[str, dict[str, str]] = {}
    discounts, expires, scenario = match_benefits(rows, member, now, notices=notices)
    _catalogs[kind] = (fetched, rows)
    available = list(scenario)
    # Never discard a verified ordinary discount if optional video schema probes stall.
    try:
        async with asyncio.timeout_at(reference_deadline):
            lengths = await asyncio.gather(*(_input_length(model, refresh) for model in available))
    except TimeoutError:
        lengths = [None] * len(available)
    unverified = []
    for model, length in zip(available, lengths, strict=True):
        if not length:
            scenario.pop(model)
            # A failed schema request is distinct from a confirmed unsupported input.
            if model not in _durations:
                unverified.append(model)
        else:
            for offer in scenario[model].values():
                offer["reference_seconds"] = length
                offer["reference_duration"] = _CLIP_LENGTHS[length]
    label = ("团队" if kind == 4 else "") + _tier(member) + (_period(member) + "包" if _period(member) else "")
    return {
        "status": "synced", "membership": label, "checked_at": now, "expires_at": expires,
        "discounts": discounts, "reference_offers": scenario, "notices": notices,
        "unverified_reference_models": unverified,
        "message": f"{len(discounts)} 个模型可用普通折扣，{len(scenario)} 个模型有参考视频优惠条件",
    }


def _empty(status: str, message: str) -> dict[str, Any]:
    return {"status": status, "message": message, "membership": "", "checked_at": int(time.time()),
            "expires_at": 0, "discounts": {}, "reference_offers": {}}


async def get_libtv_pricing(*, refresh: bool = False) -> dict[str, Any]:
    try:
        async with asyncio.timeout(_QUOTE_TIMEOUT):
            return await _read_pricing(refresh)
    except Exception:
        # Sync is optional. Never fail or retry a video because the price service is offline.
        return _empty("unavailable", "无法核实 LibTV 会员优惠，按本地基础费率预估")


def video_estimate(
    model: str, resolution: str, duration: int, count: int, settings: dict, pricing: dict,
    *, reference_seconds: float = 0,
) -> dict[str, Any]:
    """Record a quote at submission time. Never rewrite user rates or stack concessions."""
    libtv = LIBTV_MODELS[model]["platform"] == "libtv"
    extra = reference_seconds if model in LIBTV_VIDEO_REFERENCE_MODELS else 0
    offer = effective_offer(pricing, model, resolution, with_video=bool(extra))
    if extra and offer and not 0 <= extra - offer["reference_seconds"] < 0.1:
        offer = None

    def estimate(active: dict | None) -> dict:
        rates = settings.get("model_credit_rates")
        if active and active.get("base_credits_per_sec"):
            rates = {model: {resolution.strip().lower(): active["base_credits_per_sec"]}}
        return estimate_video_credits(
            model, resolution, duration + extra, count,
            model_credit_rates=rates,
            model_discounts=None if libtv else settings.get("model_discounts"),
            credit_unit_price_cny=settings.get("credit_unit_price_cny"),
            automatic_discount=active["discount"] if active else None,
            discounted_rate=active.get("discounted_credits_per_sec") if active else None,
        )

    # Don't use a no-reference promotion for mixed inputs. The benefits table alone
    # cannot establish the holder's qualifying purchase date or remaining entitlement.
    base_offer = None
    if extra and offer and offer.get("base_credits_per_sec"):
        base_offer = {"discount": 1.0, "base_credits_per_sec": offer["base_credits_per_sec"]}
    elif extra and offer and offer.get("discounted_credits_per_sec"):
        # Compare the same mixed-input SKU at full price. Its base rate can
        # differ from the saved no-video rate, even at the same resolution.
        rate = Decimal(str(offer["discounted_credits_per_sec"])) / Decimal(str(offer["discount"]))
        base_offer = {"discount": 1.0, "discounted_credits_per_sec": rate}
    quote = estimate(base_offer if extra else offer)
    possible = estimate(offer) if extra and offer else {}
    source = ("libtv" if offer and not extra else "base") if libtv else "manual"
    return {
        "credits_used": quote["credits"], "credits_source": "estimated", "cost_cny": quote["cost_cny"],
        "credits_discount": quote["discount"], "credits_discount_source": source,
        "credits_reference_seconds": extra, "credits_conditional": possible.get("credits"),
        "credits_conditional_discount": possible.get("discount"), "cost_cny_conditional": possible.get("cost_cny"),
    }


def settle_credits(job: dict, *, actual: float | None, cached: bool, unit_price: float) -> None:
    """A cache hit costs nothing, even when the cached provider payload includes a prior debit."""
    if not cached and actual is None:
        return  # Keep the exact estimate from the time the job entered generation.
    credits = 0.0 if cached else round(float(actual), 2)
    job.update(
        credits_used=credits, credits_source="cached" if cached else "actual", cost_cny=round(credits * unit_price, 2)
    )
    job.pop("credits_discount", None)
    job.pop("credits_discount_source", None)
    for key in ("credits_conditional", "credits_conditional_discount", "cost_cny_conditional"):
        job.pop(key, None)
