"""Compile task-local timeline layers without modifying the source or intermediate job records."""
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from kernel.models import CapabilityRequest, CapabilityType


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    material_path: str
    material_kind: Literal["image", "audio", "video"]
    material_mode: Literal["cover", "mix", "insert"]
    material_duration: float = Field(gt=0, le=3600)
    start_sec: float = Field(ge=0)
    material_in_sec: float = Field(0, ge=0)
    material_gain_db: float = Field(0, ge=-60, le=12)
    material_scale: float = Field(1, ge=0.1, le=10)
    material_sound: StrictBool = False


async def compose(executor, run_id: str, source: Path, output: Path, layers: list[Layer], mute: bool):
    # Every position refers to the original ruler. Composite in layer order,
    # then insert from right to left so earlier insertions shift the entire stack.
    overlays, inserts = [], []
    for clip in layers:
        if not Path(clip.material_path).is_file():
            raise HTTPException(400, f"找不到素材 {Path(clip.material_path).name}")
        if (clip.material_mode == "mix") != (clip.material_kind == "audio"):
            raise HTTPException(422, "音频请选择混音，视频或图片请选择叠加或插入")
        if clip.material_mode == "insert":
            inserts.append(clip)
        else:
            overlays.append(clip)
            if clip.material_kind == "video" and clip.material_sound:
                overlays.append(clip.model_copy(update=dict(material_kind="audio", material_mode="mix",
                                                            material_sound=False, material_scale=1.0)))
    ordered = overlays + list(reversed(sorted(inserts, key=lambda clip: clip.start_sec)))
    operations = []
    if mute and not any(c.material_mode == "mix" for c in ordered):
        operations.append(dict(operation="mute_video", keep_silent_track=True))
    for clip in ordered:
        silence = mute and clip.material_mode == "mix"
        operations.append(dict(operation="add_material", **clip.model_dump(), material_mute_original=silence))
        if silence:
            mute = False
    shifts = []
    with TemporaryDirectory(prefix=".layers-", dir=output.parent) as tmp:
        current = source
        for i, fields in enumerate(operations):
            dest = Path(tmp) / f"{i}.mp4"
            result = await executor.execute(CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS, run_id=run_id, node_name=f"post.material.{i}",
                payload=dict(file_path=str(current), output_path=str(dest), **fields),
                input_files=[str(current)] + ([fields["material_path"]] if "material_path" in fields else []),
                timeout_sec=600, idempotent=False,
            ), budget_state={})
            if not dest.is_file() or not dest.stat().st_size:
                raise HTTPException(502, "素材合成失败，已保留原片")
            if fields.get("material_mode") == "insert":
                shifts.append([result.data["start_sec"], result.data["material_duration"]])
            if current != source:
                current.unlink(missing_ok=True)
            current = dest
        if current == source:
            raise HTTPException(400, "请先在时间轴加入素材")
        current.replace(output)
    return shifts


def shift_captions(job: dict, state: dict, destination: Path, shifts: list) -> None:
    from transports.media_pool import MediaProcessPool
    from workflows.studio_subtitles import read_subtitle_sidecar

    for lang in ("zh", "en"):
        key = f"subtitle_{lang}_path"
        raw = read_subtitle_sidecar(job, state, lang)
        if not raw:
            continue
        cues = MediaProcessPool._read_srt_segments(raw)
        for at, length in shifts:
            moved = []
            for a, b, text in cues:
                if a < at:
                    moved.append((a, min(b, at), text))
                if b > at:
                    moved.append((max(a, at) + length, b + length, text))
            cues = moved
        if cues:
            entries = [{"start_sec": a, "end_sec": b, lang: text} for a, b, text in cues]
            path = destination.with_name(f"{destination.stem}_{lang}.srt")
            path.write_text(MediaProcessPool._render_srt_entries(entries, field=lang), encoding="utf-8")
            job[key] = str(path)
    job["subtitle_ass_path"] = None
