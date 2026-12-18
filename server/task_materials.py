"""Compile task-local timeline layers without modifying the source or intermediate job records."""
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from kernel.models import CapabilityRequest, CapabilityType


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    material_path: str
    material_kind: Literal["image", "audio", "video", "effect"]
    material_mode: Literal["cover", "mix", "insert", "insert_picture"]
    material_duration: float = Field(gt=0, le=3600)
    start_sec: float = Field(ge=0)
    material_in_sec: float = Field(0, ge=0)
    material_gain_db: float = Field(0, ge=-60, le=12)
    material_scale: float = Field(1, ge=0.1, le=10)
    material_sound: StrictBool = False
    material_effect: Literal["mono", "warm", "cool", "blur", "vignette"] | None = None
    material_x: float = Field(0, ge=-0.5, le=0.5)
    material_y: float = Field(0, ge=-0.5, le=0.5)

    @model_validator(mode="after")
    def check_effect_and_position(self):
        if self.material_kind == "effect":
            if self.material_path or self.material_mode != "cover" or not self.material_effect:
                raise ValueError("特效仅支持选段叠加，请选择有效特效")
        elif self.material_effect is not None:
            raise ValueError("只有特效片段可以指定特效名称")
        if (self.material_x or self.material_y) and (self.material_kind != "image" or self.material_mode != "cover"):
            raise ValueError("仅叠加图片可以调整位置")
        return self


async def _render_effects(source: Path, dest: Path, effects: list[tuple[str, float, float]]) -> None:
    from transports.base import NonRetryableTransportError
    from transports.media_pool import MediaProcessPool
    from transports.task_material import effect_options

    pool = MediaProcessPool()
    src, meta = await pool._edit_input(source, "video")
    try:
        options = effect_options(meta, effects)
    except NonRetryableTransportError as exc:
        raise HTTPException(422, str(exc)) from exc
    await pool._render_edit([src], options, dest, video=meta, audio=meta["has_audio"])


async def compose(executor, run_id: str, source: Path, output: Path, layers: list[Layer], mute: bool):
    # Every position refers to the original ruler. Composite in layer order,
    # then insert from right to left so earlier insertions shift the entire stack.
    overlays, inserts = [], []
    for clip in layers:
        if clip.material_kind == "effect":
            overlays.append(clip)
            continue
        if not Path(clip.material_path).is_file():
            raise HTTPException(400, f"找不到素材 {Path(clip.material_path).name}")
        if clip.material_mode in {"insert", "insert_picture"}:
            if clip.material_mode == "insert_picture" and clip.material_kind == "audio":
                raise HTTPException(422, "仅插入画面需要视频或图片")
            inserts.append(clip)
        else:
            if (clip.material_mode == "mix") != (clip.material_kind == "audio"):
                raise HTTPException(422, "音频请选择混音或插入，视频或图片请选择叠加或插入")
            overlays.append(clip)
            if clip.material_kind == "video" and clip.material_sound:
                overlays.append(clip.model_copy(update=dict(material_kind="audio", material_mode="mix",
                                                            material_sound=False, material_scale=1.0)))
    ordered = overlays + list(reversed(sorted(inserts, key=lambda clip: clip.start_sec)))
    operations = []
    if mute and not any(c.material_mode == "mix" for c in ordered):
        operations.append(dict(operation="mute_video", keep_silent_track=True))
    for clip in ordered:
        if clip.material_kind == "effect":
            # Consecutive effects share an encode without crossing a sticker or video layer.
            if not operations or "effects" not in operations[-1]:
                operations.append({"effects": []})
            operations[-1]["effects"].append((clip.material_effect, clip.start_sec, clip.material_duration))
            continue
        silence = mute and clip.material_mode == "mix"
        fields = clip.model_dump(exclude={"material_effect", "material_x", "material_y"})
        if clip.material_x or clip.material_y:
            fields.update(material_x=clip.material_x, material_y=clip.material_y)
        operations.append(dict(operation="add_material", **fields, material_mute_original=silence))
        if silence:
            mute = False
    shifts = []
    with TemporaryDirectory(prefix=".layers-", dir=output.parent) as tmp:
        current = source
        for i, fields in enumerate(operations):
            dest = Path(tmp) / f"{i}.mp4"
            if "effects" in fields:
                await _render_effects(current, dest, fields["effects"])
            else:
                result = await executor.execute(CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS, run_id=run_id, node_name=f"post.material.{i}",
                    payload=dict(file_path=str(current), output_path=str(dest), **fields),
                    input_files=[str(current)] + ([fields["material_path"]] if "material_path" in fields else []),
                    timeout_sec=600, idempotent=False,
                ), budget_state={})
            if not dest.is_file() or not dest.stat().st_size:
                raise HTTPException(502, "素材合成失败，已保留原片")
            if fields.get("material_mode") in {"insert", "insert_picture"}:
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
