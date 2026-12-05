#!/usr/bin/env python3
"""Spawn the local FVideo microkernel uvicorn daemon in its own detached session.

Detaching (`start_new_session=True`, stdin=DEVNULL) ensures that quitting FVideo.app
(⌘Q or window close) NEVER sends SIGHUP/SIGTERM to the backend control plane or to
any in-flight LibTV / LLM / FFmpeg subprocesses. Reopening FVideo.app reconnects
immediately to the running daemon.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def _process_parents() -> dict[int, int]:
    """pid -> ppid from `ps`. Used to reap CLI children that called setsid."""
    try:
        out = subprocess.check_output(["ps", "-ax", "-o", "pid=,ppid="], text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return {}
    table: dict[int, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = int(parts[1])
    return table


def _descendant_pids(roots: set[int], table: dict[int, int] | None = None) -> set[int]:
    parents = _process_parents() if table is None else table
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        children.setdefault(ppid, []).append(pid)
    found: set[int] = set()
    stack = [pid for root in roots for pid in children.get(root, [])]
    while stack:
        pid = stack.pop()
        if pid in found or pid in roots or pid <= 1:
            continue
        found.add(pid)
        stack.extend(children.get(pid, []))
    return found


def _signal_pid(pid: int, sig: int) -> None:
    if pid <= 1 or pid == os.getpid():
        return
    try:
        os.kill(pid, sig)
    except OSError:
        pass
    # Session leaders (the detached uvicorn, and grok's own group) need killpg
    # or their children survive `--replace-existing`.
    if pid != os.getpgrp():
        try:
            os.killpg(pid, sig)
        except OSError:
            pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _terminate_existing_server(port: int, pid_path: Path) -> None:
    roots: set[int] = set()
    if pid_path.exists():
        try:
            raw = pid_path.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                roots.add(int(raw))
        except OSError:
            pass
    try:
        out = subprocess.check_output(
            ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                roots.add(int(line))
    except Exception:
        pass

    my_pid = os.getpid()
    roots.discard(my_pid)
    roots.discard(0)
    if not roots:
        return

    # Snapshot before signalling: grok is start_new_session, but its ppid is still uvicorn.
    targets = set(roots) | _descendant_pids(roots)
    for pid in sorted(targets, reverse=True):
        _signal_pid(pid, signal.SIGTERM)

    deadline = time.monotonic() + 4.0
    while targets and time.monotonic() < deadline:
        targets = {pid for pid in targets if _alive(pid)}
        if not targets:
            break
        time.sleep(0.15)

    for pid in list(targets):
        _signal_pid(pid, signal.SIGKILL)


def main() -> int:
    parser = argparse.ArgumentParser(description="Start detached FVideo microkernel daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--project-root", default="")
    parser.add_argument("--log-file", default="")
    parser.add_argument("--pid-file", default="")
    parser.add_argument("--replace-existing", action="store_true")
    args = parser.parse_args()

    project_root = Path(args.project_root).resolve() if args.project_root else Path(__file__).resolve().parent.parent
    workspace_dir = project_root / "workspace" / "fvideo_app"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    log_path = Path(args.log_file) if args.log_file else (workspace_dir / "microkernel_server.log")
    pid_path = Path(args.pid_file) if args.pid_file else (workspace_dir / "microkernel_server.pid")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.parent.mkdir(parents=True, exist_ok=True)

    if args.replace_existing:
        _terminate_existing_server(args.port, pid_path)

    env = dict(os.environ)
    home = str(Path.home())
    extra_path = f"{home}/.local/bin:{home}/.libtv:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra_path}:{env.get('PATH', '/usr/bin:/bin')}"
    env["PYTHONUNBUFFERED"] = "1"

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "server.app:app",
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--log-level",
        "warning",
    ]
    with open(log_path, "ab") as log_fh:
        proc = subprocess.Popen(
            cmd,
            cwd=str(project_root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    pid_path.write_text(str(proc.pid), encoding="utf-8")
    print(proc.pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
