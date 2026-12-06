from __future__ import annotations

import csv
import difflib
import io
import math
import random
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from copy_brain.models import ArchetypeFlag, AttributionScore, CopyMetricsInput, CopyRecord
from copy_brain.store import CopyBrainStore
from kernel.models import utc_now

_BAYESIAN_PRIOR_WEIGHT = 3.0
_BAYESIAN_PRIOR_MEAN = 50.0

_COLUMN_ALIASES: dict[str, str] = {
    # copy_id
    "copy_id": "copy_id",
    "文案id": "copy_id",
    "id": "copy_id",
    # title
    "title": "title",
    "标题": "title",
    "標題": "title",
    "视频标题": "title",
    "作品标题": "title",
    # platform
    "platform": "platform",
    "平台": "platform",
    "发布平台": "platform",
    # region
    "region": "region",
    "地区": "region",
    "地區": "region",
    "市场": "region",
    # published_at
    "published_at": "published_at",
    "发布时间": "published_at",
    # leads
    "leads": "leads",
    "咨询数": "leads",
    "諮詢數": "leads",
    "有效咨询": "leads",
    "有效諮詢": "leads",
    "留资": "leads",
    "留資": "leads",
    "私信数": "leads",
    "线索数": "leads",
    # qualified_comments
    "qualified_comments": "qualified_comments",
    "高意向评论": "qualified_comments",
    "有效评论": "qualified_comments",
    # views
    "views": "views",
    "播放量": "views",
    "曝光": "views",
    "曝光量": "views",
    "浏览量": "views",
    # watch_3s_rate
    "watch_3s_rate": "watch_3s_rate",
    "3秒完播": "watch_3s_rate",
    "3秒完播率": "watch_3s_rate",
    "3秒留存": "watch_3s_rate",
    "3s留存": "watch_3s_rate",
    # completion_rate
    "completion_rate": "completion_rate",
    "完播率": "completion_rate",
    "完播": "completion_rate",
    # avg_watch_sec
    "avg_watch_sec": "avg_watch_sec",
    "平均观看时长": "avg_watch_sec",
    "平均停留": "avg_watch_sec",
    # likes
    "likes": "likes",
    "点赞": "likes",
    "點讚": "likes",
    "点赞数": "likes",
    # comments
    "comments": "comments",
    "评论": "comments",
    "評論": "comments",
    "评论数": "comments",
    # saves
    "saves": "saves",
    "收藏": "saves",
    "收藏数": "saves",
    # shares
    "shares": "shares",
    "转发": "shares",
    "轉發": "shares",
    "分享": "shares",
    "转发数": "shares",
}


def _cohort_percentiles(values: list[float]) -> tuple[list[float], bool]:
    """Compute mid-rank percentiles in [0, 100] and report whether variance exists."""
    n = len(values)
    if n <= 1:
        return ([50.0] * n, False)
    lo, hi = min(values), max(values)
    if math.isclose(lo, hi, rel_tol=1e-12, abs_tol=1e-12):
        return ([50.0] * n, False)
    out: list[float] = []
    for v in values:
        less = sum(1 for x in values if x < v)
        equal = sum(1 for x in values if x == v)
        pct = ((less + 0.5 * (equal - 1)) / (n - 1)) * 100.0
        out.append(pct)
    return (out, True)


def _bayesian_shrink(raw_pct: float, sample_size: int) -> float:
    return (sample_size * raw_pct + _BAYESIAN_PRIOR_WEIGHT * _BAYESIAN_PRIOR_MEAN) / (
        sample_size + _BAYESIAN_PRIOR_WEIGHT
    )


def _weighted_dimension_scores(
    sub_metrics: list[tuple[float, list[float]]],
    sample_size: int,
) -> tuple[list[float], bool]:
    """
    Combine weighted sub-metric cohort percentiles (ignoring constant zero-variance columns
    unless all columns are constant) and apply Bayesian shrinkage toward 50.0.
    """
    active_weights: list[float] = []
    active_pcts: list[list[float]] = []
    for weight, vals in sub_metrics:
        pcts, has_var = _cohort_percentiles(vals)
        if has_var:
            active_weights.append(weight)
            active_pcts.append(pcts)

    if not active_pcts:
        return ([_BAYESIAN_PRIOR_MEAN] * sample_size, False)

    total_w = sum(active_weights)
    scores: list[float] = []
    for i in range(sample_size):
        raw_pct = sum((w / total_w) * pcts[i] for w, pcts in zip(active_weights, active_pcts, strict=True))
        scores.append(round(_bayesian_shrink(raw_pct, sample_size), 2))
    return (scores, True)


def _classify_archetype(
    metric: CopyMetricsInput,
    lead_score: float,
    traffic_score: float,
    *,
    lead_has_var: bool,
    traffic_has_var: bool,
    sample_size: int,
) -> ArchetypeFlag:
    # Reported 0 leads with 0 qualified comments can never be high-lead
    if metric.leads is not None and metric.leads == 0 and metric.qualified_comments == 0:
        high_lead = False
    elif sample_size <= 1 or not lead_has_var:
        if metric.leads is not None:
            high_lead = metric.leads >= 3
        else:
            high_lead = (metric.comments + metric.saves + metric.qualified_comments) >= 20
    else:
        high_lead = lead_score >= 50.0

    if sample_size <= 1 or not traffic_has_var:
        high_traffic = metric.views >= 10_000 or metric.watch_3s_rate >= 0.35
    else:
        high_traffic = traffic_score >= 50.0

    if high_lead and high_traffic:
        return "viral_winner"
    if high_lead and not high_traffic:
        return "super_converter"
    if not high_lead and high_traffic:
        return "empty_views"
    return "underperformer"


def compute_attribution_scores(
    metrics_list: list[CopyMetricsInput],
    *,
    computed_at: str | None = None,
) -> list[AttributionScore]:
    """
    Deterministic lead-first cohort attribution engine:
    - 70% lead_efficiency_score (leads + leads_per_1k_views + qualified_comments;
      gracefully falls back to comments + saves when `leads` is None)
    - 20% traffic_scale_score (log1p(views) + watch_3s_rate + completion_rate)
    - 10% engagement_fuel_score (like_rate + save_rate + share_rate)
    Normalized per `(platform, region)` cohort with Bayesian shrinkage toward 50.0.
    """
    if not metrics_list:
        return []

    ts = computed_at or utc_now()
    cohorts: dict[str, list[CopyMetricsInput]] = {}
    for m in metrics_list:
        key = f"{m.platform}:{m.region}"
        cohorts.setdefault(key, []).append(m)

    results: list[AttributionScore] = []
    for cohort_key, items in cohorts.items():
        n = len(items)
        eff_leads_vals: list[float] = []
        eff_per_1k_vals: list[float] = []
        qual_rate_vals: list[float] = []
        leads_per_1k_display: list[float] = []

        log_views_vals: list[float] = []
        w3s_vals: list[float] = []
        comp_vals: list[float] = []

        like_rate_vals: list[float] = []
        save_rate_vals: list[float] = []
        share_rate_vals: list[float] = []

        for m in items:
            views_safe = max(m.views, 1)
            views_k = m.views / 1000.0 if m.views > 0 else 0.001

            if m.leads is not None:
                eff_leads = float(m.leads)
                real_per_1k = float(m.leads) / (m.views / 1000.0) if m.views > 0 else 0.0
                eff_per_1k = float(m.leads) / views_k
            else:
                # Graceful proxy when `leads` has not yet been reported
                eff_leads = float(m.comments + m.saves + m.qualified_comments)
                real_per_1k = 0.0
                eff_per_1k = eff_leads / views_k

            eff_leads_vals.append(eff_leads)
            eff_per_1k_vals.append(eff_per_1k)
            qual_rate_vals.append(float(m.qualified_comments) / views_safe)
            leads_per_1k_display.append(round(real_per_1k, 4))

            log_views_vals.append(math.log1p(m.views))
            w3s_vals.append(float(m.watch_3s_rate))
            comp_vals.append(float(m.completion_rate))

            like_rate_vals.append(float(m.likes) / views_safe)
            save_rate_vals.append(float(m.saves) / views_safe)
            share_rate_vals.append(float(m.shares) / views_safe)

        lead_scores, lead_has_var = _weighted_dimension_scores(
            [(0.35, eff_leads_vals), (0.50, eff_per_1k_vals), (0.15, qual_rate_vals)],
            n,
        )
        traffic_scores, traffic_has_var = _weighted_dimension_scores(
            [(0.50, log_views_vals), (0.25, w3s_vals), (0.25, comp_vals)],
            n,
        )
        engagement_scores, _ = _weighted_dimension_scores(
            [(0.40, like_rate_vals), (0.35, save_rate_vals), (0.25, share_rate_vals)],
            n,
        )

        for idx, m in enumerate(items):
            ls = lead_scores[idx]
            ts_score = traffic_scores[idx]
            es = engagement_scores[idx]
            composite = round(0.70 * ls + 0.20 * ts_score + 0.10 * es, 2)
            flag = _classify_archetype(
                m,
                ls,
                ts_score,
                lead_has_var=lead_has_var,
                traffic_has_var=traffic_has_var,
                sample_size=n,
            )
            results.append(
                AttributionScore(
                    copy_id=m.copy_id,
                    cohort_key=cohort_key,
                    lead_efficiency_score=ls,
                    traffic_scale_score=ts_score,
                    engagement_fuel_score=es,
                    composite_score=composite,
                    archetype_flag=flag,
                    leads_per_1k_views=leads_per_1k_display[idx],
                    sample_size=n,
                    computed_at=ts,
                )
            )

    results.sort(key=lambda s: s.composite_score, reverse=True)
    return results


def _aggregate_bandit_group(
    items: list[tuple[str, float]],
    exploit_budget: float,
    rng: random.Random,
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[float]] = {}
    for key, score in items:
        norm_key = key.strip() or "unknown"
        groups.setdefault(norm_key, []).append(score)

    if not groups:
        return {}

    raw_draws: dict[str, float] = {}
    stats: dict[str, dict[str, Any]] = {}
    for key, scores in groups.items():
        alpha = 2.0 + sum(max(0.0, min(1.0, s / 100.0)) for s in scores)
        beta = 2.0 + sum(max(0.0, min(1.0, 1.0 - s / 100.0)) for s in scores)
        draw = rng.betavariate(alpha, beta)
        raw_draws[key] = draw
        stats[key] = {
            "count": len(scores),
            "avg_score": round(sum(scores) / len(scores), 2),
            "posterior_mean": round(alpha / (alpha + beta), 4),
            "thompson_sample": round(draw, 4),
        }

    total_draw = sum(raw_draws.values()) or 1.0
    for key, meta in stats.items():
        meta["exploit_weight"] = round((raw_draws[key] / total_draw) * exploit_budget, 4)
    return stats


def compute_strategy_weights(
    scores_with_lineage: Iterable[tuple[AttributionScore, dict[str, Any]] | dict[str, Any]],
    *,
    explore_ratio: float = 0.25,
    seed: int | None = 42,
) -> dict[str, Any]:
    """
    Compute Thompson-sampled exploit weights across tactics/formats/triggers while
    guaranteeing at least `0.25` mandatory exploration budget.
    """
    effective_explore = max(0.25, min(1.0, float(explore_ratio)))
    exploit_budget = round(1.0 - effective_explore, 4)
    rng = random.Random(seed)

    tactic_items: list[tuple[str, float]] = []
    format_items: list[tuple[str, float]] = []
    trigger_items: list[tuple[str, float]] = []

    for entry in scores_with_lineage:
        if isinstance(entry, tuple):
            score_obj, lineage = entry
            comp = float(score_obj.composite_score)
            lin = lineage or {}
        else:
            comp = float(entry.get("composite_score", 50.0))
            lin = dict(entry.get("lineage") or {})
        tactic = str(lin.get("tactic_id") or lin.get("seed_skeleton_id") or lin.get("narrative_tactic") or "freeform")
        fallback_fmt = entry.get("content_format", "freeform") if isinstance(entry, dict) else "freeform"
        fmt = str(lin.get("content_format") or fallback_fmt)
        trig = str(lin.get("inquiry_trigger") or "unspecified")
        tactic_items.append((tactic, comp))
        format_items.append((fmt, comp))
        trigger_items.append((trig, comp))

    return {
        "explore_ratio": effective_explore,
        "exploit_ratio": exploit_budget,
        "strategies": _aggregate_bandit_group(tactic_items, exploit_budget, rng),
        "formats": _aggregate_bandit_group(format_items, exploit_budget, rng),
        "triggers": _aggregate_bandit_group(trigger_items, exploit_budget, rng),
    }


def _parse_int(raw: Any, default: int = 0) -> int:
    if raw is None:
        return default
    text = str(raw).strip().replace(",", "")
    if not text:
        return default
    return int(float(text))


def _parse_optional_int(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "")
    if not text:
        return None
    return int(float(text))


def _parse_rate(raw: Any, default: float = 0.0) -> float:
    if raw is None:
        return default
    text = str(raw).strip().replace(",", "")
    if not text:
        return default
    if text.endswith("%"):
        return round(float(text[:-1].strip()) / 100.0, 6)
    val = float(text)
    if val > 1.0 and val <= 100.0:
        return round(val / 100.0, 6)
    return val


def _parse_float(raw: Any, default: float = 0.0) -> float:
    if raw is None:
        return default
    text = str(raw).strip().replace(",", "")
    if not text:
        return default
    return float(text)


def _fuzzy_match_copy_by_title(title: str, copies: list[CopyRecord]) -> tuple[CopyRecord | None, float]:
    norm_target = title.strip().lower()
    if not norm_target:
        return (None, 0.0)

    # Exact title match first
    for c in copies:
        if c.title.strip().lower() == norm_target:
            return (c, 1.0)

    # Substring containment or SequenceMatcher similarity
    best_copy: CopyRecord | None = None
    best_score = 0.0
    for c in copies:
        cand = c.title.strip().lower()
        if not cand:
            continue
        if norm_target in cand or cand in norm_target:
            ratio = max(0.85, difflib.SequenceMatcher(None, norm_target, cand).ratio())
        else:
            ratio = difflib.SequenceMatcher(None, norm_target, cand).ratio()
        if ratio > best_score:
            best_score = ratio
            best_copy = c

    if best_copy is not None and best_score >= 0.65:
        return (best_copy, round(best_score, 3))
    return (None, round(best_score, 3))


async def recompute_all_attributions(store: CopyBrainStore) -> list[AttributionScore]:
    latest_metrics = await store.get_latest_metrics_per_copy()
    scores = compute_attribution_scores(latest_metrics)
    await store.save_attribution_scores(scores)
    return scores


async def import_metrics_csv(
    csv_text_or_path: str | Path,
    store: CopyBrainStore,
) -> dict[str, Any]:
    """
    Bulk-import metrics from CSV text or file path, supporting both English and Chinese
    column aliases, exact `copy_id` match, and fuzzy `title` fallback.
    """
    if isinstance(csv_text_or_path, Path):
        raw_csv = csv_text_or_path.read_text(encoding="utf-8-sig")
    else:
        candidate = str(csv_text_or_path)
        if "\n" not in candidate and "\r" not in candidate and Path(candidate).is_file():
            raw_csv = Path(candidate).read_text(encoding="utf-8-sig")
        else:
            raw_csv = candidate.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(raw_csv))
    if not reader.fieldnames:
        return {
            "total_rows": 0,
            "matched_count": 0,
            "unmatched_count": 0,
            "matched": [],
            "unmatched": [],
            "recomputed_scores": 0,
        }

    copies = await store.list_copies(limit=2000)
    copies_by_id = {c.copy_id: c for c in copies}

    matched: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    total_rows = 0

    for row_idx, raw_row in enumerate(reader, start=1):
        total_rows += 1
        norm_row: dict[str, Any] = {}
        for k, v in raw_row.items():
            if k is None:
                continue
            canon = _COLUMN_ALIASES.get(k.strip().lower(), k.strip().lower())
            norm_row[canon] = v

        raw_copy_id = str(norm_row.get("copy_id") or "").strip()
        raw_title = str(norm_row.get("title") or "").strip()

        matched_copy: CopyRecord | None = None
        match_type = ""
        match_score = 0.0

        if raw_copy_id and raw_copy_id in copies_by_id:
            matched_copy = copies_by_id[raw_copy_id]
            match_type = "exact_copy_id"
            match_score = 1.0
        elif raw_title:
            matched_copy, match_score = _fuzzy_match_copy_by_title(raw_title, copies)
            if matched_copy is not None:
                match_type = "fuzzy_title"

        if matched_copy is None:
            unmatched.append(
                {
                    "row": row_idx,
                    "copy_id": raw_copy_id,
                    "title": raw_title,
                    "best_similarity": match_score,
                    "reason": "未匹配到 copy_id 或相似标题",
                }
            )
            continue

        metrics = CopyMetricsInput(
            copy_id=matched_copy.copy_id,
            platform=str(norm_row.get("platform") or matched_copy.platform_target or "tiktok").strip(),
            region=str(norm_row.get("region") or matched_copy.region or "").strip(),
            published_at=str(norm_row.get("published_at") or "").strip() or None,
            leads=_parse_optional_int(norm_row.get("leads")),
            qualified_comments=_parse_int(norm_row.get("qualified_comments")),
            views=_parse_int(norm_row.get("views")),
            watch_3s_rate=_parse_rate(norm_row.get("watch_3s_rate")),
            completion_rate=_parse_rate(norm_row.get("completion_rate")),
            avg_watch_sec=_parse_float(norm_row.get("avg_watch_sec")),
            likes=_parse_int(norm_row.get("likes")),
            comments=_parse_int(norm_row.get("comments")),
            saves=_parse_int(norm_row.get("saves")),
            shares=_parse_int(norm_row.get("shares")),
            source="csv",
            raw_json={k: v for k, v in raw_row.items() if k is not None},
        )
        metric_id = await store.add_metrics(metrics)
        matched.append(
            {
                "row": row_idx,
                "metric_id": metric_id,
                "copy_id": matched_copy.copy_id,
                "title": matched_copy.title,
                "match_type": match_type,
                "similarity": match_score,
            }
        )

    recomputed = await recompute_all_attributions(store)
    return {
        "total_rows": total_rows,
        "matched_count": len(matched),
        "unmatched_count": len(unmatched),
        "matched": matched,
        "unmatched": unmatched,
        "recomputed_scores": len(recomputed),
    }
