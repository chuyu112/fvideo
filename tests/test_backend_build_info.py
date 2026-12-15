"""Tests for automatic deterministic FMcore backend build fingerprinting."""

from __future__ import annotations

import os
import re
from pathlib import Path

from server.build_info import BACKEND_WATCH_DIRS, compute_backend_build


def test_compute_backend_build_format_and_determinism(tmp_path: Path):
    (tmp_path / "server").mkdir()
    (tmp_path / "plugins").mkdir()
    py_file = tmp_path / "server" / "app.py"
    yaml_file = tmp_path / "plugins" / "registry.yaml"
    py_file.write_text("x = 1\n", encoding="utf-8")
    yaml_file.write_text("providers: {}\n", encoding="utf-8")

    b1 = compute_backend_build(tmp_path)
    b2 = compute_backend_build(tmp_path)
    assert b1 == b2
    assert re.match(r"^\d{4}\.\d{2}\.\d{2}·[0-9a-f]{6}$", b1), b1

    # Ignored files (__pycache__, hidden files, non-code files) must NOT change build tag
    cache_dir = tmp_path / "server" / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "app.cpython-312.pyc").write_bytes(b"\x00\x01\x02")
    (tmp_path / "server" / ".DS_Store").write_bytes(b"junk")
    (tmp_path / "server" / "notes.txt").write_text("ignored", encoding="utf-8")
    assert compute_backend_build(tmp_path) == b1

    # Editing a watched backend .py file must immediately change the fingerprint
    py_file.write_text("x = 2\n", encoding="utf-8")
    b3 = compute_backend_build(tmp_path)
    assert b3 != b1
    assert re.match(r"^\d{4}\.\d{2}\.\d{2}·[0-9a-f]{6}$", b3), b3


def test_compute_backend_build_uses_repo_and_respects_override(monkeypatch):
    repo_build = compute_backend_build()
    assert re.match(r"^\d{4}\.\d{2}\.\d{2}·[0-9a-f]{6}$", repo_build), repo_build

    monkeypatch.setenv("FVIDEO_API_BUILD_OVERRIDE", "custom.999")
    assert compute_backend_build() == "custom.999"
    monkeypatch.delenv("FVIDEO_API_BUILD_OVERRIDE", raising=False)
    assert os.environ.get("FVIDEO_API_BUILD_OVERRIDE") is None


def test_shared_copy_rules_trigger_desktop_and_backend_reload(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("FVIDEO_API_BUILD_OVERRIDE", raising=False)
    rules = tmp_path / "showroom_copy" / "wording.py"
    rules.parent.mkdir()
    rules.write_text("MIN_OPENING_CHARS = 20\n", encoding="utf-8")
    before = compute_backend_build(tmp_path)
    rules.write_text("MIN_OPENING_CHARS = 25\n", encoding="utf-8")
    assert compute_backend_build(tmp_path) != before

    bridge = Path(__file__).resolve().parents[1] / "macos/Sources/FVideoApp/EngineBridge.swift"
    dirs = re.search(r"static let backendWatchDirs\s*=\s*\[([^\]]+)\]", bridge.read_text(encoding="utf-8"))
    assert dirs is not None
    assert set(re.findall(r'"([^"]+)"', dirs[1])) == set(BACKEND_WATCH_DIRS)
