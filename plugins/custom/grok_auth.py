"""Official Grok Build CLI login probe.

Compliance:
- Invokes only the official `grok` binary resolved by `resolve_cli_binary`.
- Never reads, parses, or prints credential files under `~/.grok/`.
- Login state comes from `grok models` / `grok login`, not from token files.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from transports.cli_runner import _safe_executable, resolve_cli_binary

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_INSTALL_HINT = "curl -fsSL https://x.ai/cli/install.sh | bash"


def _grok_env() -> dict[str, str]:
    env = dict(os.environ)
    try:
        home = str(Path.home())
    except OSError:
        home = ""
    extra = ":".join(
        part
        for part in (
            f"{home}/.grok/bin" if home else "",
            f"{home}/.local/bin" if home else "",
            "/opt/homebrew/bin",
            "/usr/local/bin",
        )
        if part
    )
    env["PATH"] = f"{extra}:{env.get('PATH', '/usr/bin:/bin')}" if extra else env.get("PATH", "/usr/bin:/bin")
    return env


def _run_grok(args: list[str], *, timeout_sec: float) -> tuple[int, str, str]:
    exe = resolve_cli_binary("grok")
    if not _safe_executable(exe):
        return 127, "", "Grok CLI 未安装"
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=_grok_env(),
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout or "", (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"命令超时（>{int(timeout_sec)}s）"
    except OSError as exc:
        return 1, "", str(exc)


def _parse_version(text: str) -> str:
    line = (text or "").strip().splitlines()
    if not line:
        return ""
    return line[0].strip()


def check_grok_auth() -> dict[str, Any]:
    """Return `{installed, logged_in, binary, version, detail}` without touching credential files.

    `grok models` exits 0 even when logged out and prints `You are not authenticated.`
    A logged-in probe is the same command without that sentence. This does not bill a completion.
    """
    exe = resolve_cli_binary("grok")
    if not _safe_executable(exe):
        return {
            "installed": False,
            "logged_in": False,
            "binary": "",
            "version": "",
            "detail": f"未安装 Grok CLI（运行 {_INSTALL_HINT}）",
        }

    rc_v, out_v, err_v = _run_grok(["--version"], timeout_sec=10.0)
    version = _parse_version(out_v if rc_v == 0 else (out_v or err_v))
    rc_m, out_m, err_m = _run_grok(["models"], timeout_sec=15.0)
    blob = f"{out_m}\n{err_m}".lower()
    logged_out = "not authenticated" in blob or "not signed in" in blob
    logged_in = rc_m == 0 and not logged_out
    if logged_in:
        detail = f"Grok {version or 'CLI'} 已登录"
    elif logged_out:
        detail = f"Grok {version or 'CLI'} 未登录，请点击登录 Grok 或在终端运行 grok login"
    else:
        detail = f"Grok {version or 'CLI'} 登录态未知（{err_m or out_m or f'exit {rc_m}'}）"[:240]

    return {
        "installed": True,
        "logged_in": logged_in,
        "binary": exe,
        "version": version,
        "detail": detail,
    }


def run_grok_login(*, device_auth: bool = False, timeout_sec: float = 180.0) -> dict[str, Any]:
    """Run official `grok login` (add `--device-auth` for a headless device code)."""
    exe = resolve_cli_binary("grok")
    if not _safe_executable(exe):
        return {
            "ok": False,
            "error": f"未找到 Grok CLI，请先安装：{_INSTALL_HINT}",
            "grok": check_grok_auth(),
        }

    args = ["login"]
    if device_auth:
        args.append("--device-auth")
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=_grok_env(),
            stdin=subprocess.DEVNULL,
        )
        combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
        urls = _URL_RE.findall(combined)
        status = check_grok_auth()
        ok = bool(status.get("logged_in"))
        return {
            "ok": ok,
            "auth_url": urls[0] if urls else "",
            "grok": status,
            "error": "" if ok else (status.get("detail") or combined[:240] or "Grok 登录未完成"),
        }
    except subprocess.TimeoutExpired:
        status = check_grok_auth()
        return {
            "ok": bool(status.get("logged_in")),
            "grok": status,
            "error": "" if status.get("logged_in") else "Grok 登录等待超时，请在终端运行 grok login 后重试",
        }
    except OSError as exc:
        return {"ok": False, "error": str(exc), "grok": check_grok_auth()}
