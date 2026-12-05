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
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Start detached FVideo microkernel daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--project-root", default="")
    parser.add_argument("--log-file", default="")
    parser.add_argument("--pid-file", default="")
    args = parser.parse_args()

    project_root = Path(args.project_root).resolve() if args.project_root else Path(__file__).resolve().parent.parent
    workspace_dir = project_root / "workspace" / "fvideo_app"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    log_path = Path(args.log_file) if args.log_file else (workspace_dir / "microkernel_server.log")
    pid_path = Path(args.pid_file) if args.pid_file else (workspace_dir / "microkernel_server.pid")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.parent.mkdir(parents=True, exist_ok=True)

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
