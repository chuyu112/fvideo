"""Single-link bridge to wx-downloader. Login and all credentials stay with the CLI."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

_LINK = re.compile(r"(https://weixin\.qq\.com/sph/[A-Za-z0-9_-]{1,256})/?(?:[?#][^\s\x00-\x1f\x7f]*)?")
_BUSY = threading.Lock()
_DOWNLOAD_TIMEOUT = 240
# Isolate the file-size limit in a child. preexec_fn is unsafe in the threaded HTTP server.
_LIMIT_EXEC = (
    "import os, resource, sys\n"
    "limit = int(sys.argv[1])\n"
    "resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))\n"
    "os.execv(sys.argv[2], sys.argv[2:])"
)


class DownloadError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Download:
    path: Path
    title: str
    author: str
    source_url: str
    cached: bool


@contextmanager
def _exclusive():
    if not _BUSY.acquire(blocking=False):
        raise DownloadError("busy", "正在下载视频或登录元宝，请稍后再试。")
    try:
        yield
    finally:
        _BUSY.release()


def _tool():
    exe = shutil.which("wx-downloader") or str(Path.home() / ".local/bin/wx-downloader")
    if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
        raise DownloadError("missing_tool", "未找到 wx-downloader，请在终端运行 uv tool install wx-downloader。")
    return exe


def _run(args, timeout, limit=None):
    cmd = [_tool(), *args]
    if limit is not None:
        cmd = [sys.executable, "-I", "-S", "-B", "-c", _LIMIT_EXEC, str(limit), *cmd]
    try:
        with subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
        ) as process:
            try:
                out, err = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise DownloadError("timeout", "操作超时，请检查网络后重试。") from None
            rc = process.returncode
    except OSError:
        raise DownloadError("missing_tool", "无法启动 wx-downloader，请检查安装。") from None
    if rc:
        if args[0] == "login":
            raise DownloadError("login_failed", "元宝登录未完成，请检查 Chrome 和网络后重试。")
        log = err.decode("utf-8", errors="replace")
        with suppress(ValueError, KeyError, IndexError, TypeError, RecursionError):
            log += str(json.loads(out)["results"][0]["error"])
        if rc == -signal.SIGXFSZ or "[Errno 27]" in log:
            raise DownloadError("too_large", "视频超过大小限制，请换一个较小的视频。")
        if "wx-downloader login" in log or "重新登录" in log:
            raise DownloadError("login_required", "请先登录腾讯元宝，再点击下载并拆解。")
        if "图集或直播" in log:
            raise DownloadError("unsupported", "仅支持视频号普通视频，暂不支持图集或直播。")
        raise DownloadError("download_failed", "视频下载失败，请检查链接是否公开可用及网络连接。")
    return out


def login() -> None:
    """Only call after the user explicitly requests a Yuanbao login."""
    with _exclusive():
        _run(["login", "--timeout", "300"], 370)


def _invalid():
    return DownloadError("invalid_result", "下载结果无效，请检查视频文件或更新 wx-downloader。")


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _validate(record, source, path, limit, cached):
    if record.get("source_url") != source or path.suffix.lower() != ".mp4":
        raise _invalid()
    if path.is_symlink() or not path.is_file():
        raise _invalid()
    size = path.stat().st_size
    if size > limit:
        raise DownloadError("too_large", "视频超过大小限制，请换一个较小的视频。")
    if size <= 0 or type(record.get("bytes")) is not int or size != record["bytes"]:
        raise _invalid()
    with path.open("rb") as stream:
        if stream.read(8)[4:] not in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
            raise _invalid()
    title = _text(record.get("description")).split("#", 1)[0].strip() or path.stem
    return Download(path, title[:90], _text(record.get("author"))[:60], source, cached)


def _cached(receipt, source, limit):
    # CLI receipts can move with the library. Never trust their absolute 'path'.
    if receipt.is_symlink():
        raise _invalid()
    if not receipt.exists():
        return None
    if not receipt.is_file() or receipt.stat().st_size > 1024 * 1024:
        raise _invalid()
    record = json.loads(receipt.read_bytes())
    if not isinstance(record, dict) or record.get("source_url") != source:
        raise _invalid()
    if record.get("status", "downloaded") not in ("downloaded", "skipped"):
        raise _invalid()
    name = record.get("filename")
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise _invalid()
    path = receipt.parent / name
    if not path.exists() and not path.is_symlink():
        return None
    return _validate(record, source, path, limit, True)


def _fetch(source, receipt, limit):
    # Keep partial files, stale receipts and interrupted downloads out of the persistent cache.
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        args = ["download", source, "--output", tmp, "--cache-dir", tmp, "--quality", "h264", "--no-login", "--json"]
        payload = json.loads(_run(args, _DOWNLOAD_TIMEOUT, limit))
        rows = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise _invalid()
        row = rows[0]
        if row.get("status") not in ("downloaded", "skipped") or not isinstance(row.get("path"), str):
            raise _invalid()
        path = Path(row["path"])
        if path.parent != Path(tmp) or row.get("filename", path.name) != path.name:
            raise _invalid()
        result = _validate(row, source, path, limit, row["status"] == "skipped")
        target = receipt.parent / path.name
        record = dict(
            status="downloaded", source_url=source, filename=path.name, path=str(target), bytes=row["bytes"],
            description=result.title, author=result.author,
        )
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=tmp, delete=False) as stream:
            json.dump(record, stream, ensure_ascii=False)
            saved = Path(stream.name)
        os.link(path, target)  # Same filesystem, exclusive creation. Never overwrite a user's file.
        try:
            os.replace(saved, receipt)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return Download(target, result.title, result.author, source, result.cached)


def download(url: str, directory: Path, max_bytes: int) -> Download:
    if type(max_bytes) is not int or max_bytes <= 0:
        raise DownloadError("invalid_limit", "视频下载大小上限须为正整数。")
    link = url.strip() if isinstance(url, str) else ""
    match = _LINK.fullmatch(link)
    if not match or len(link) > 4096 or link.count("://") != 1:
        raise DownloadError("invalid_url", "请粘贴单条 https://weixin.qq.com/sph/... 视频号分享链接。")
    source = match[1]
    key = hashlib.sha256(source.encode()).hexdigest()[:12]
    with _exclusive():
        try:
            directory = Path(directory)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.is_symlink():
                raise _invalid()
            receipt = directory.resolve() / f".wx-{key}.json"
            return _cached(receipt, source, max_bytes) or _fetch(source, receipt, max_bytes)
        except DownloadError:
            raise
        except (ValueError, RecursionError):
            raise _invalid() from None
        except OSError:
            raise DownloadError("storage_error", "视频无法保存，请检查可用空间、目录权限或同名文件。") from None
