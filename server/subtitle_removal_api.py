"""Local frame previews and standalone FFmpeg exports. Task writes use post-edit."""
from __future__ import annotations

import base64
import re
from collections.abc import Callable
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from transports.base import TransportError
from transports.media_pool import MediaProcessPool
from transports.subtitle_removal import remove_subtitles
from workflows.delivery_names import companion_stem, version_stem

Fraction = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
LABELS = {"white": "白字修补", "delogo": "区域修补", "blur": "局部模糊", "soft": "移除字幕轨"}


class RemovalOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["white", "delogo", "blur", "soft"]
    rect: tuple[Fraction, Fraction, Fraction, Fraction] = (0.05, 0.67, 0.9, 0.21)
    blur_strength: int = Field(12, ge=3, le=25, strict=True)

    @model_validator(mode="after")
    def check_region(self) -> RemovalOptions:
        x, y, w, h = self.rect
        if w <= 0 or h <= 0 or x + w > 1 + 1e-9 or y + h > 1 + 1e-9:
            raise ValueError("请在视频画面内框选字幕区域")
        return self


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_path: str = Field(min_length=1, max_length=4096)

    def file(self) -> Path:
        source = Path(self.video_path)
        if not source.is_absolute() or "\x00" in self.video_path:
            raise HTTPException(400, "请选择本机视频")
        try:
            src = source.resolve(strict=True)
            if src.is_file() and src.suffix.lower() in {
                ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".ts", ".mpg", ".mpeg",
            }:
                return src
        except (OSError, RuntimeError, ValueError):
            pass
        raise HTTPException(400, "视频不存在或格式不支持，请重新选择")


class _Preview(_Source):
    seconds: float = Field(0, ge=0, allow_inf_nan=False)
    subtitle_removal: RemovalOptions | None = None


class _Export(_Source):
    subtitle_removal: RemovalOptions


def _require_local_source(request: Request) -> None:
    # These two desktop endpoints read an absolute path chosen on this Mac.
    try:
        if request.client and ip_address(request.client.host).is_loopback:
            return
    except ValueError:
        pass
    raise HTTPException(403, "请从本机的 FVideo 打开去字幕工具")


def removal_router(outputs: Callable[[], Path]) -> APIRouter:
    router = APIRouter(prefix="/subtitle-removal", dependencies=[Depends(_require_local_source)])
    pool = MediaProcessPool(max_workers=2)

    @router.post("/preview")
    async def preview(req: _Preview) -> dict:
        src = req.file()
        try:
            options = req.subtitle_removal
            args = options.model_dump() if options else {"mode": "original", "rect": (0, 0, 1, 1)}
            with TemporaryDirectory(prefix="fvideo-sub-preview-") as tmp:
                frame = Path(tmp) / "frame.png"
                info = await remove_subtitles(pool, src, frame, preview_sec=req.seconds, **args)
                encoded = base64.b64encode(frame.read_bytes()).decode("ascii")
            return dict(ok=True, frame_png_b64=encoded, seconds=info["seconds"], duration=info["duration"],
                        has_subtitles=info["has_subtitles"])
        except (TransportError, ValueError, OSError) as exc:
            raise HTTPException(400, f"去字幕预览失败，{exc}") from exc

    @router.post("/export")
    async def export(req: _Export) -> dict:
        src = req.file()
        opts = req.subtitle_removal
        base = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", companion_stem(src)).strip(" ._")[:46] or "视频"
        root = outputs() / "去字幕"
        try:
            root.mkdir(exist_ok=True, parents=True)
            with TemporaryDirectory(dir=root, prefix=".subtitle-") as tmp:
                staged = Path(tmp) / "ready"
                staged.mkdir()
                # Each export has a private directory. Nothing is visible until FFmpeg verifies it.
                movie = staged / "render.mp4"
                await remove_subtitles(pool, src, movie, **opts.model_dump())
                name = version_stem(root, base, LABELS[opts.mode])
                dest = root / name / f"{name}.mp4"
                movie.rename(staged / dest.name)
                staged.rename(dest.parent)
            return dict(ok=True, output_path=str(dest))
        except (TransportError, ValueError, OSError) as exc:
            raise HTTPException(400, f"去字幕导出失败，{exc}") from exc

    return router
