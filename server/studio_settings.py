"""Persistent Studio App settings (credit unit price, per-model credit rates, preferences)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from plugins.custom.libtv_cli import (
    DEFAULT_CREDIT_UNIT_PRICE_CNY,
    default_model_credit_rates,
    default_model_discounts,
)

_ROOT = Path(__file__).resolve().parent.parent
VIDEO_REVIEW_MODEL = "gpt-6.3-astra"
VIDEO_REVIEW_EFFORT = "max"


def settings_path(workspace_dir: Path | None = None) -> Path:
    base = workspace_dir or Path(
        os.environ.get("FVIDEO_APP_WORKSPACE") or (_ROOT / "workspace" / "fvideo_app")
    )
    return base / "app_settings.json"


def default_studio_settings() -> dict[str, Any]:
    return {
        "credit_unit_price_cny": dict(DEFAULT_CREDIT_UNIT_PRICE_CNY),
        "libtv_package_price_cny": 736.0,
        "libtv_package_credits": 92000.0,
        "model_credit_rates": default_model_credit_rates(),
        "model_rate_revision": 1,
        "model_discounts": default_model_discounts(),
        "default_host_share_tenths": 5,
        "auto_export_subtitles": True,
        "auto_video_review": False,
        "video_review_model": VIDEO_REVIEW_MODEL,
        "video_review_effort": VIDEO_REVIEW_EFFORT,
    }


def _merge_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    merged = default_studio_settings()
    if not isinstance(raw, dict):
        return merged

    raw_prices = raw.get("credit_unit_price_cny")
    if isinstance(raw_prices, dict):
        for plat, val in raw_prices.items():
            try:
                fval = float(val)
                if fval >= 0:
                    merged["credit_unit_price_cny"][str(plat)] = round(fval, 6)
            except (TypeError, ValueError):
                pass

    if "libtv_package_price_cny" in raw:
        try:
            fval = float(raw["libtv_package_price_cny"])
            if fval >= 0:
                merged["libtv_package_price_cny"] = round(fval, 2)
        except (TypeError, ValueError):
            pass

    if "libtv_package_credits" in raw:
        try:
            fval = float(raw["libtv_package_credits"])
            if fval > 0:
                merged["libtv_package_credits"] = round(fval, 2)
        except (TypeError, ValueError):
            pass

    raw_rates = raw.get("model_credit_rates")
    if isinstance(raw_rates, dict):
        for mid, res_map in raw_rates.items():
            if not isinstance(res_map, dict):
                continue
            target = merged["model_credit_rates"].setdefault(str(mid), {})
            for res_key, val in res_map.items():
                try:
                    fval = float(val)
                    if fval >= 0:
                        target[str(res_key).lower()] = round(fval, 3)
                except (TypeError, ValueError):
                    pass

    raw_discounts = raw.get("model_discounts")
    if isinstance(raw_discounts, dict):
        for mid, val in raw_discounts.items():
            try:
                fval = float(val)
                if 0.0 <= fval <= 1.0:
                    merged["model_discounts"][str(mid)] = round(fval, 4)
            except (TypeError, ValueError):
                pass

    if "default_host_share_tenths" in raw:
        try:
            merged["default_host_share_tenths"] = max(1, min(9, int(raw["default_host_share_tenths"])))
        except (TypeError, ValueError):
            pass

    if "auto_export_subtitles" in raw:
        merged["auto_export_subtitles"] = bool(raw["auto_export_subtitles"])

    if "auto_video_review" in raw:
        merged["auto_video_review"] = bool(raw["auto_video_review"])

    # Review is pinned independently of the copy model and any older saved choices.
    return merged


def load_studio_settings(workspace_dir: Path | None = None) -> dict[str, Any]:
    path = settings_path(workspace_dir)
    if not path.is_file():
        return default_studio_settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default_studio_settings()
    # Older installations persisted all defaults. Only migrate the exact old Wan
    # row on read. Once saved with a revision, even an explicit 10 is retained.
    settings = _merge_settings(raw)
    if isinstance(raw, dict) and "model_rate_revision" not in raw:
        rates = settings["model_credit_rates"]
        if rates.get("wan_3_0") == {"480p": 10, "720p": 20, "1080p": 35}:
            rates["wan_3_0"]["480p"] = default_model_credit_rates()["wan_3_0"]["480p"]
    return settings


def save_studio_settings(payload: dict[str, Any], workspace_dir: Path | None = None) -> dict[str, Any]:
    current = load_studio_settings(workspace_dir)
    combined = dict(current)
    if isinstance(payload.get("credit_unit_price_cny"), dict):
        combined["credit_unit_price_cny"] = {
            **current["credit_unit_price_cny"],
            **payload["credit_unit_price_cny"],
        }
    if isinstance(payload.get("model_credit_rates"), dict):
        merged_rates = {k: dict(v) for k, v in current["model_credit_rates"].items()}
        for mid, res_map in payload["model_credit_rates"].items():
            if isinstance(res_map, dict):
                merged_rates.setdefault(str(mid), {}).update(res_map)
        combined["model_credit_rates"] = merged_rates
    if isinstance(payload.get("model_discounts"), dict):
        combined["model_discounts"] = {
            **current.get("model_discounts", {}),
            **payload["model_discounts"],
        }
    for k in (
        "libtv_package_price_cny",
        "libtv_package_credits",
        "default_host_share_tenths",
        "auto_export_subtitles",
        "auto_video_review",
    ):
        if k in payload:
            combined[k] = payload[k]

    validated = _merge_settings(combined)
    path = settings_path(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(validated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return validated
