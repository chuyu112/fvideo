"""Deterministic backend source fingerprint for auto-updating FMcore build version.

Both the Python backend (`server/app.py`) and the macOS client (`EngineBridge.swift`)
compute the exact same `YYYY.MM.DD·<6-hex>` fingerprint over backend source files.
Whenever any backend `.py`/`.yaml`/`.yml` file changes, the running daemon's startup
fingerprint no longer matches the on-disk fingerprint, so FVideo.app automatically
restarts the local daemon with `--replace-existing` and displays the fresh build tag.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path

BACKEND_WATCH_DIRS: tuple[str, ...] = (
    "server",
    "workflows",
    "transports",
    "kernel",
    "plugins",
    "showroom_copy",
)
BACKEND_WATCH_EXTS: frozenset[str] = frozenset({".py", ".yaml", ".yml"})


def default_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def compute_backend_build(project_root: str | Path | None = None) -> str:
    """Return `YYYY.MM.DD·<sha256[:6]>` from all tracked backend source files."""
    override = os.environ.get("FVIDEO_API_BUILD_OVERRIDE", "").strip()
    if override:
        return override

    root = Path(project_root).resolve() if project_root is not None else default_project_root()
    entries: list[tuple[str, Path]] = []

    for sub in BACKEND_WATCH_DIRS:
        base = root / sub
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and d != "__pycache__"
            )
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() not in BACKEND_WATCH_EXTS:
                    continue
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(root).as_posix()
                entries.append((rel, fpath))

    entries.sort(key=lambda item: item[0].encode("utf-8"))

    hasher = hashlib.sha256()
    max_mtime = 0
    for rel, fpath in entries:
        try:
            st = fpath.stat()
            data = fpath.read_bytes()
        except OSError:
            continue
        mtime_sec = int(st.st_mtime)
        if mtime_sec > max_mtime:
            max_mtime = mtime_sec
        hasher.update((rel + "\n").encode("utf-8"))
        hasher.update(data)
        hasher.update(b"\n")

    dt = datetime.fromtimestamp(max_mtime) if max_mtime > 0 else datetime.now()
    return f"{dt.strftime('%Y.%m.%d')}·{hasher.hexdigest()[:6]}"
