"""On-demand local speech separation for the task editor. No media leaves this Mac."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx
from fastapi import HTTPException

from transports.media_pool import resolve_media_binary

_BASE = Path.home() / "Library/Application Support/FVideo"
_HOME = _BASE / f"demucs-{sys.version_info.major}.{sys.version_info.minor}-v1"
_PYTHON = _HOME / "bin/python"
_MODEL = "955717e8-8726e21a.th"
_DIGEST = "8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4"
_WEIGHTS = _HOME / "models" / _MODEL
_READY = _HOME / "installed"
_WORKER = Path(__file__).with_name("demucs_worker.py")
_LOCK = asyncio.Lock()


def separator_status() -> dict:
    return {"ready": _PYTHON.is_file() and _WEIGHTS.is_file() and _READY.is_file()}


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def _run(*args: str | Path, timeout: int = 600) -> None:
    process = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE, env={**os.environ, "PIP_RETRIES": "1", "PIP_RESUME_RETRIES": "1",
                                            "PYTHONNOUSERSITE": "1"},
    )
    try:
        _, err = await asyncio.wait_for(process.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode:
        if b"No module named" in err or b"ImportError" in err:
            _READY.unlink(missing_ok=True)
        raise RuntimeError("local separator command failed")


async def _install_weights() -> None:
    _WEIGHTS.parent.mkdir(exist_ok=True, parents=True)
    if _WEIGHTS.exists() and await asyncio.to_thread(_digest, _WEIGHTS) == _DIGEST:
        return
    cached = Path.home() / ".cache/torch/hub/checkpoints" / _MODEL
    with tempfile.TemporaryDirectory(dir=_HOME) as work:
        staged = Path(work) / _MODEL
        if cached.is_file() and await asyncio.to_thread(_digest, cached) == _DIGEST:
            await asyncio.to_thread(shutil.copyfile, cached, staged)
        else:
            url = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/" + _MODEL
            async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client, client.stream("GET", url) as r:
                r.raise_for_status()
                with staged.open("wb") as stream:
                    async for chunk in r.aiter_bytes():
                        stream.write(chunk)
        if await asyncio.to_thread(_digest, staged) != _DIGEST:
            raise RuntimeError("invalid weights")
        staged.replace(_WEIGHTS)


async def install_separator() -> dict:
    """Only called after an explicit user action. Keep torch out of the server environment."""
    async with _LOCK:
        try:
            if not _PYTHON.exists():
                await _run(sys.executable, "-m", "venv", _HOME)
            await _run(_PYTHON, "-m", "pip", "--disable-pip-version-check", "install", "--retries", "1",
                       "demucs==4.0.1", "torch==2.5.1", "torchaudio==2.5.1", "soundfile>=0.12", "numpy<2", timeout=2400)
            await _install_weights()
            await _run(_PYTHON, _WORKER, _WEIGHTS)
            _READY.write_text(_DIGEST)
        except (OSError, RuntimeError, httpx.HTTPError) as exc:
            raise HTTPException(503, "人声分离安装失败，请检查网络和 Python 环境。仍可导入背景音。") from exc
        return separator_status()


async def separate_task_voice(source: Path, output_dir: Path) -> dict:
    async with _LOCK:
        root = output_dir / "voice_stems"
        key = await asyncio.to_thread(_digest, source)
        folder = root / f"htdemucs-v2-{key}"
        paths = {"voice_path": str(folder / "voice.wav"), "background_path": str(folder / "background.wav")}
        if all(Path(p).is_file() and Path(p).stat().st_size > 44 for p in paths.values()):
            return {**paths, "cached": True}
        if not separator_status()["ready"]:
            raise HTTPException(409, "请先安装本机人声分离组件，或导入已分离的背景音。")
        if await asyncio.to_thread(_digest, _WEIGHTS) != _DIGEST:
            _READY.unlink(missing_ok=True)
            raise HTTPException(409, "模型校验失败，请重新安装人声分离组件。")
        root.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                mixed = Path(tmp) / "mix.wav"
                await _run(resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-i", source,
                           "-map", "0:a:0", "-vn", "-af", "aresample=44100:first_pts=0",
                           "-ac", "2", "-c:a", "pcm_f32le", mixed)
                result = Path(tmp) / "result"
                result.mkdir()
                await _run(_PYTHON, _WORKER, _WEIGHTS, mixed, result)
                folder.mkdir(exist_ok=True)
                for path in paths.values():
                    (result / Path(path).name).replace(path)
        except (OSError, RuntimeError) as exc:
            raise HTTPException(422, "分离失败，请确认原片含有效音轨。也可导入背景音。") from exc
        return {**paths, "cached": False}
