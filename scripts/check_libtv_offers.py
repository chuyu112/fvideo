"""Read LibTV activity changes for FVideo without starting a render or storing account data."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from server.libtv_pricing import _CST, LIBTV_MODELS, effective_offer, get_libtv_pricing

STATE = Path(__file__).resolve().parents[1] / "workspace" / "fvideo_app" / "pricing" / "libtv_offers.json"


def summarize(pricing: dict) -> dict:
    """Compare promotion terms, never poll timestamps or account identifiers."""
    rows = {}
    for model, spec in LIBTV_MODELS.items():
        if spec["platform"] != "libtv":
            continue
        for size in spec["resolutions"]:
            key = f"{spec['name']} {size.upper()}"
            details = {}
            for with_video, label in ((False, "普通"), (True, "有参待核实")):
                offer = effective_offer(pricing, model, size, with_video=with_video)
                if not offer:
                    continue
                details[label] = {
                    "折扣": f"{offer['discount'] * 10:g}折",
                    "截止北京时间": datetime.fromtimestamp(offer["ends_at"], _CST).isoformat(timespec="seconds"),
                    **({"活动条件": " ".join(offer["note"].split())} if offer.get("note") else {}),
                    **{k: offer[k] for k in ("discounted_credits_per_sec", "base_credits_per_sec", "reference_duration")
                       if k in offer},
                }
            if notice := pricing.get("notices", {}).get(model, {}).get(size.lower()):
                details["不计价"] = notice
            if details:
                rows[key] = details
    return rows


def compare(pricing: dict, path: Path = STATE) -> dict:
    status = pricing.get("status")
    path.parent.mkdir(exist_ok=True, parents=True)
    failures = path.with_suffix(".failures")
    if status not in {"synced", "inactive"} or (
        status == "synced" and not pricing.get("checked_at", 0) <= time.time() < pricing.get("expires_at", 0)
    ):
        count = 1 + (int(failures.read_text()) if failures.exists() else 0)
        failures.write_text(str(count))
        return {"status": "unavailable", "consecutive_failures": count, "notify": count == 2,
                "message": "无法核实活动，保留最近一次有效记录"}
    failures.unlink(missing_ok=True)
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    rows = summarize(pricing)
    old = previous["offers"] if previous else {}
    # A model schema timeout cannot prove that a video-input offer was withdrawn.
    # Keep its previous terms for comparison only, never for charging or attaching a clip.
    for model in pricing.get("unverified_reference_models", []):
        spec = LIBTV_MODELS[model]
        for size in spec["resolutions"]:
            key = f"{spec['name']} {size.upper()}"
            if pending := old.get(key, {}).get("有参待核实"):
                rows.setdefault(key, {})["有参待核实"] = pending
    changes = {
        key: {"before": old.get(key), "after": rows.get(key)}
        for key in sorted(old.keys() | rows.keys()) if old.get(key) != rows.get(key)
    }
    if previous and not changes and previous["status"] == status:
        return {"status": "unchanged"}
    snapshot = {"status": status, "offers": rows, "checked_at": pricing["checked_at"]}
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as fp:
        json.dump(snapshot, fp, ensure_ascii=False, indent=2)
    os.replace(fp.name, path)
    if previous is None:
        return {"status": "initial", "offers": rows}
    return {"status": "changed", "membership_status": status, "changes": changes}


if __name__ == "__main__":
    print(json.dumps(compare(asyncio.run(get_libtv_pricing(refresh=True))), ensure_ascii=False, indent=2))
