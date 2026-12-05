#!/usr/bin/env python3
"""导演台自己的单次图片、视频、音频。不进入左侧拾花集批次。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

from kernel.models import CapabilityRequest, CapabilityType


def _plan(kind: str, prompt: str, provider: str, out_dir: Path) -> dict[str, object]:
    chosen = provider or {"image": "libtv", "video": "flova", "audio": "jimeng"}[kind]
    return {
        "ok": True,
        "dry_run": True,
        "kind": kind,
        "provider": chosen,
        "prompt": prompt,
        "out_dir": str(out_dir),
    }


async def _run(kind: str, prompt: str, provider: str, out_dir: Path) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    chosen = provider or {"image": "libtv", "video": "flova", "audio": "jimeng"}[kind]
    run_id = f"director_media_{uuid.uuid4().hex[:8]}"
    if kind == "image":
        from plugins.custom.libtv_cli import LibTvCliProvider

        request = CapabilityRequest(
            capability=CapabilityType.IMAGE_GENERATE,
            run_id=run_id,
            node_name="director_image",
            payload={"prompt": prompt, "output_path": str(out_dir / "image.png"), "work_dir": str(out_dir)},
            timeout_sec=600,
        )
        result = await LibTvCliProvider().invoke(request)
    elif kind == "audio":
        from plugins.custom.jimeng_audio import JimengAudioProvider

        request = CapabilityRequest(
            capability=CapabilityType.AUDIO_GENERATE,
            run_id=run_id,
            node_name="director_audio",
            payload={"prompt": prompt, "mode": "tts", "output_path": str(out_dir / "audio.wav")},
            timeout_sec=600,
        )
        result = await JimengAudioProvider().invoke(request)
    else:
        from plugins.custom.flova_cli import FlovaCLIProvider

        request = CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id=run_id,
            node_name="director_video",
            payload={
                "prompt": prompt,
                "action": "video_generate",
                "work_dir": str(out_dir),
                "output_path": str(out_dir / "video.mp4"),
            },
            timeout_sec=900,
        )
        result = await FlovaCLIProvider().invoke(request)
    data = dict(result.data or {})
    return {
        "ok": True,
        "kind": kind,
        "provider": chosen,
        "output_path": data.get("output_path") or result.artifact_uri,
        "output_paths": data.get("output_paths") or [],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="导演台单次媒体生成")
    parser.add_argument("--kind", required=True, choices=["image", "video", "audio"])
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--provider", default="")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    try:
        if args.dry_run:
            payload = _plan(args.kind, args.prompt, args.provider, out_dir)
        else:
            payload = asyncio.run(_run(args.kind, args.prompt, args.provider, out_dir))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
