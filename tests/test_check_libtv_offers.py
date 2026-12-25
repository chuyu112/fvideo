"""Exercise the read-only discount monitor using synthetic membership responses."""
import time

from scripts.check_libtv_offers import compare

MODEL = "seedance_2_6_flash"
KEY = "Seedance 2.6 Flash 720P"


def snapshot():
    now = int(time.time())
    return {
        "status": "synced", "checked_at": now - 1, "expires_at": now + 300,
        "membership": "private-member-data", "accountId": "private-account-data",
        "discounts": {MODEL: {"720p": {"discount": 0.8, "ends_at": now + 3600}}},
        "notices": {MODEL: {"720p": "4 折不适用于 CLI"}},
    }


def test_monitor_ignores_poll_time_tracks_terms_deadline_price_and_expiry(tmp_path):
    state = tmp_path / "offers.json"
    data = snapshot()
    initial = compare(data, state)
    assert initial["status"] == "initial"
    assert initial["offers"][KEY]["普通"]["折扣"] == "8折"
    assert "private-" not in state.read_text(encoding="utf-8")
    data["checked_at"] += 1
    data["expires_at"] += 1
    assert compare(data, state) == {"status": "unchanged"}
    data["notices"].clear()
    changed = compare(data, state)["changes"][KEY]
    assert "不计价" in changed["before"] and "不计价" not in changed["after"]
    rate = data["discounts"][MODEL]["720p"]
    rate["ends_at"] += 3600
    assert compare(data, state)["status"] == "changed"
    rate["discount"] = 0.4
    assert compare(data, state)["changes"][KEY]["after"]["普通"]["折扣"] == "4折"
    rate["ends_at"] = data["checked_at"]
    assert compare(data, state)["changes"][KEY]["after"] is None
    assert compare(data, state)["status"] == "unchanged"


def test_monitor_preserves_last_known_rates_and_warns_once_per_outage(tmp_path):
    state = tmp_path / "offers.json"
    data = snapshot()
    compare(data, state)
    saved = state.read_bytes()
    outage = {"status": "unavailable", "message": "account unavailable"}
    assert [compare(outage, state)["notify"] for _ in range(3)] == [False, True, False]
    assert state.read_bytes() == saved
    assert compare(data, state)["status"] == "unchanged"
    assert compare(outage, state)["consecutive_failures"] == 1
    assert compare({"status": "inactive", "checked_at": data["checked_at"]}, state)["changes"][KEY]["after"] is None


def test_partial_schema_failure_does_not_hide_other_live_changes(tmp_path):
    state = tmp_path / "offers.json"
    data = snapshot()
    offer = {"discount": 0.5, "ends_at": data["checked_at"] + 3600, "reference_seconds": 2}
    data["reference_offers"] = {"magi_2": {"1080p": offer}}
    compare(data, state)
    data["reference_offers"].clear()
    data["unverified_reference_models"] = ["magi_2"]
    assert compare(data, state)["status"] == "unchanged"
    data["discounts"][MODEL]["720p"]["discount"] = 0.7
    assert list(compare(data, state)["changes"]) == [KEY]
    data["unverified_reference_models"].clear()
    assert compare(data, state)["changes"]["MAGI-2 1080P"]["after"] is None
