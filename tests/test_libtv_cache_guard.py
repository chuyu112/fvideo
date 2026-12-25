import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from scripts.cache_guard import check_cache, check_video_quota, make_key, record_attempt, reserve_video


def test_content_key_and_valid_cache(tmp_path):
    a, b, copy = (tmp_path / name for name in ("a", "b", "copy"))
    a.write_bytes(b"alpha")
    b.write_bytes(b"beta")
    copy.write_bytes(a.read_bytes())

    def key(*refs):
        return make_key("libtv", "Seedance 2.6", '{"duration":5}', refs)

    original = key(a, b)
    assert original == key(copy, b) != key(b, a)
    a.write_bytes(b"new")
    assert original != key(a, b)
    assert check_cache(tmp_path, "task", original) is None
    record_attempt(tmp_path, "task", "success", "copy", tool="libtv", cache_key=original)
    assert check_cache(tmp_path, "different-name", original) == copy.resolve()
    with pytest.raises(RuntimeError):
        reserve_video(tmp_path, "task", original, approved=True)
    copy.write_bytes(b"")
    assert check_cache(tmp_path, "task", original) is None
    with pytest.raises(ValueError):
        record_attempt(tmp_path, "task", "success", copy, cache_key=original)
    copy.unlink()
    assert check_cache(tmp_path, "task", original) is None


def test_reserve_concurrently_and_preserve_existing_fields(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"budget": {"max_hero_shots": 2}, "projectId": "existing"}))
    with pytest.raises(PermissionError):
        reserve_video(tmp_path, "task", "key")
    with pytest.raises(PermissionError):
        reserve_video(tmp_path, "task", "key", approved="false")

    def reserve(index):
        try:
            reserve_video(tmp_path, f"task-{index}", "key", approved=True)
        except RuntimeError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(16))) == 1
    check_video_quota(tmp_path)
    reserve_video(tmp_path, "second", "other", approved=True)
    with pytest.raises(RuntimeError):
        check_video_quota(tmp_path)
    with pytest.raises(RuntimeError):
        reserve_video(tmp_path, "third", "extra", approved=True)
    data = json.loads(manifest.read_text())
    assert data["budget"] == {"used_hero_shots": 2, "max_hero_shots": 2}
    assert data["projectId"] == "existing"


def test_escalation_is_durable(tmp_path):
    reserve_video(tmp_path, "first", "key", approved=True)
    record_attempt(tmp_path, "first", "failed", error="lost response", cache_key="key")
    with pytest.raises(RuntimeError, match="already"):
        reserve_video(tmp_path, "first", "key", approved=True)
    record_attempt(tmp_path, "other", "failed", error="other")
    with pytest.raises(RuntimeError, match="escalated"):
        record_attempt(tmp_path, "first", "failed", error="second")
    data = json.loads((tmp_path / "manifest.json").read_text())
    assert data["status"] == "escalated"
    assert data["attempts"] == {"first": 2, "other": 1}
    assert len(data["errors"]) == 3
    with pytest.raises(RuntimeError, match="Escalated"):
        reserve_video(tmp_path, "next", "another-key", approved=True)


def test_corrupt_manifest_fails_closed(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{")
    with pytest.raises(json.JSONDecodeError):
        reserve_video(tmp_path, "task", "key", approved=True)
    assert manifest.read_text() == "{"
