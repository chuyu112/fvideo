"""FVideo TVC. One approved video, with local typography and soundtrack."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import unicodedata
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from plugins.custom.libtv_cli import LIBTV_MODELS, normalize_ratio, normalize_resolution
from server.runway_tasks import INTERRUPTED, RunwayTasks
from workflows import libtv_reference
from workflows.runway_libtv import PendingLibTV, generate, recover_libtv
from workflows.runway_media import finish
from workflows.runway_template import (
    IDENTITY_SHA256,
    LOOKS,
    MUSIC_SHA256,
    NAME,
    ORIGINAL_STYLE,
    STYLE_KEYWORDS,
    beat_frames,
    dress_design,
    runway_prompt,
    scoring_prompt,
    slot_timings,
)

log = logging.getLogger(__name__)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: list[Annotated[StrictInt, Field(ge=1, le=8)]] = Field(min_length=1, max_length=8)

    @field_validator("order")
    @classmethod
    def unique(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("颜色不能重复")
        return value


class Arrangement(Selection):
    shuffle: StrictBool = True
    pin_green: StrictBool | None = None


class VideoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    ratio: str = "9:16"
    resolution: str = "480p"
    duration: StrictInt = 26
    native_audio: StrictBool = False
    model_titles: StrictBool = False

    @field_validator("model")
    @classmethod
    def known_model(cls, model: str) -> str:
        if model not in LIBTV_MODELS:
            raise ValueError("请选择制作台中的视频模型。")
        return model

    def compatible(self) -> dict:
        spec = LIBTV_MODELS[self.model]
        return {
            "model_titles": self.model_titles,
            "model": self.model, "native_audio": self.native_audio, "ratio": normalize_ratio(self.model, self.ratio),
            "resolution": normalize_resolution(self.model, self.resolution),
            "duration": min(max(self.duration, spec["min_duration"]), spec["max_duration"]),
        }


class StyleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style_revision: Annotated[StrictInt, Field(ge=0)]
    styles: list[str] | None = None

    @field_validator("styles")
    @classmethod
    def validate_styles(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        names = [unicodedata.normalize("NFKC", name).strip() for name in value]
        if not 1 <= len(names) <= 20 or len(set(names)) != len(names):
            raise ValueError("请选择或输入 1–20 个不重复的服装风格。")
        for name in names:
            if (not 1 <= len(name) <= 24 or not name.isprintable() or not any(c.isalnum() for c in name)
                    or any(c in name for c in "@{}【】|")):
                raise ValueError("风格关键词限 1–24 字，请去掉素材引用和分镜符号。")
        if ORIGINAL_STYLE in names and len(names) != 1:
            raise ValueError("原版汉服是独立模板，请单独选择。")
        presets = [name for name in STYLE_KEYWORDS if name in names]
        return presets + [name for name in names if name not in STYLE_KEYWORDS]


class Approval(Selection, VideoSettings):
    style_revision: Annotated[StrictInt, Field(ge=0)]
    titles: StrictBool
    confirmed: StrictBool


def _shuffle(selected: list[int], previous: list[int]) -> list[int]:
    order = selected.copy()
    secrets.SystemRandom().shuffle(order)
    if order == previous and len(order) > 1:
        order.append(order.pop(0))
    return order


def _settings(state: dict) -> dict:
    return {field: state[field] for field in VideoSettings.model_fields}


def _gray_video(model: str, ratio: str) -> dict | None:
    if model != "seedance_2_5_flash":
        return None
    orientation = "9:16" if ratio in ("9:16", "3:4") else "16:9"
    return libtv_reference.preset(orientation, 2)


def _find(files: list[Path], digest: str) -> str:
    for path in files:
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return str(path.resolve())
    return ""


def _save(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _source_prompt(output: Path, file: str) -> str:
    """Only import the text saved with this take, never a later preview."""
    if not file:
        return ""
    match = re.fullmatch(r"东方霓裳_([0-9a-f]{12})_(?:杂志版(?:_校时|_封面版)?|无字版|直出版)\.mp4", Path(file).name)
    if not match:
        return ""
    jobs = output / "jobs"
    paths = list(jobs.glob(match[1] + "*/prompt.txt"))
    if len(paths) == 1 and paths[0].resolve().is_relative_to(jobs.resolve()):
        return paths[0].read_text(encoding="utf-8")
    return ""


def build_runway_router(root: Path, output: Path, tasks: RunwayTasks | None = None) -> APIRouter:
    tasks = tasks or RunwayTasks(output)
    manifest = output / "manifest.json"
    library = root / "assets_library"
    references = [library / "refs/花花基准TVC.png"]
    music = [root / "workspace/fvideo_app/tvc/look2_音轨.wav", Path.home() / "Downloads/look2_音轨.wav"]
    state: dict = {}
    task: asyncio.Task | None = None

    @asynccontextmanager
    async def lifespan(_app):
        if manifest.is_file():
            try:
                load()
            except (OSError, ValueError, KeyError, TypeError):
                log.exception("Could not restore the TVC manifest")
        try:
            yield
        finally:
            if task and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    router = APIRouter(prefix="/tvc/runway", lifespan=lifespan)

    async def resume(row: dict, prompt: str) -> None:
        key = row["key"]
        work = output / "jobs" / key
        dest = tasks.destination(key, row["titles"], row.get("model_titles", False))
        try:
            source = await recover_libtv(work, prompt, key)
            bgm = None if row["native_audio"] else _find(music, MUSIC_SHA256)
            if bgm == "":
                raise RuntimeError("已保留原片，请检查原始 look2_音轨.wav。")
            await asyncio.to_thread(
                finish, source, dest, bgm=Path(bgm) if bgm else None, titles=row["titles"], order=state["order"],
                ratio=row["ratio"], resolution=row["resolution"], duration=row["duration"],
                verse_seed=state["verse_seed"],
            )
            state["failures"].pop(key, None)
            state.update(status="ready", final_path=str(dest), error="")
        except asyncio.CancelledError:
            # Leave the durable record attached to the same submitted task.
            raise
        except PendingLibTV:
            state.update(status="disconnected", error="")
        except Exception as exc:
            log.exception("Failed to recover original TVC node")
            reason = str(exc)[:400] if isinstance(exc, RuntimeError) else "原节点恢复失败，请核对 LibTV 画布。"
            state.update(status="failed", error=reason)
        tasks.finish(row["run_id"], state)
        _save(manifest, state)

    def reconnect() -> None:
        nonlocal task
        # Older previews lacked a run ID. Only recover an unambiguous matching take,
        # using its saved prompt even if templates or title settings have since changed.
        rows = []
        for row in tasks.records.values():
            if row.get("hidden") or state.get("run_id", row["run_id"]) != row["run_id"]:
                continue
            if any(row.get(k, False) != state[k] for k in (*VideoSettings.model_fields, "titles")):
                continue
            if not state.get("run_id") and row.get("error") not in (
                INTERRUPTED, "任务已中断，可恢复原任务。", state.get("error") or INTERRUPTED,
            ):
                continue
            work = output / "jobs" / row["key"]
            if not (work / "libtv.json").is_file() or not (work / "prompt.txt").is_file():
                continue
            prompt = (work / "prompt.txt").read_text(encoding="utf-8")
            order = re.findall(r"｜LOOK [0-9]+｜[^｜]+ × ([^｜]+)｜", prompt)
            if order != [LOOKS[i - 1].jade for i in state["order"]]:
                continue
            rows.append((row, prompt))
        if len(rows) == 1:
            row, prompt = rows[0]
            work = output / "jobs" / row["key"]
            record = json.loads((work / "libtv.json").read_text(encoding="utf-8"))
            inputs = record.get("inputs") or {}
            if (inputs.get("reference_sha256") == IDENTITY_SHA256 and inputs.get("model_id") == row["model"]
                    and record.get("status") in ("submitted", "completed")):
                dest = tasks.destination(row["key"], row["titles"], row.get("model_titles", False))
                state.update(run_id=row["run_id"], error="")
                if dest.is_file() and dest.stat().st_size:
                    state.update(status="ready", final_path=str(dest))
                    tasks.finish(row["run_id"], state)
                    return
                state.update(status="running", final_path="")
                tasks.resume(row["run_id"])
                task = asyncio.create_task(resume(row, prompt), name=f"recover-{row['run_id']}")
                return
        state.update(status="failed", error="未找到唯一匹配的已提交节点，请先核对原任务。")

    def load() -> None:
        if state:
            return
        output.mkdir(parents=True, exist_ok=True)
        if manifest.exists():
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            Selection(order=saved["order"])
            if saved.get("identity_sha256") != IDENTITY_SHA256:
                # Keep the chosen palette and previous files, but never present an old face as the new result.
                saved.update(status="idle", error="", final_path="")
            state.update(saved)
        else:
            state.update(
                order=_shuffle(list(range(1, 9)), []), status="idle", final_path="", error="",
                model="seedance_2_5", titles=True, failures={},
            )
        # Preserve old exports and retries. New or unsubmitted previews open with in-camera lettering.
        state.setdefault("model_titles", state["status"] == "idle")
        if state["model_titles"]:
            state["titles"] = False
        state.setdefault("pin_green", False)
        state.setdefault("style_revision", 0)
        if "verse_seed" not in state:
            state["verse_seed"] = secrets.randbits(32)
        state.setdefault("styles", list(STYLE_KEYWORDS))
        settings = VideoSettings(**{k: state[k] for k in VideoSettings.model_fields if k in state})
        state.update(settings.compatible())
        state["identity_sha256"] = IDENTITY_SHA256
        if state["status"] in ("running", "disconnected") or (
            state["status"] == "failed" and state.get("error") in (
                "上次任务中断。确认后将优先恢复原任务。", "任务已中断，可恢复原任务。",
                "LibTV 任务结果未确认，已阻止重复提交。请核对原任务状态。",
                "原节点查询连续失败，已保留任务，未重新提交。",
                "LibTV 云端仍未返回成片，已保留原节点，未重新提交。",
            )
        ):
            reconnect()
        _save(manifest, state)

    def snapshot(response: Response, *, for_submit: bool = False) -> dict:
        response.headers["Cache-Control"] = "no-store"
        load()
        reference = _find(references, IDENTITY_SHA256)
        bgm = "" if state["native_audio"] else _find(music, MUSIC_SHA256)
        problem = "" if reference else "未找到匹配的花花基准TVC.png。"
        if not bgm and not state["native_audio"]:
            problem += "未找到原始 look2_音轨.wav。"
        settings = _settings(state)
        try:
            gray = _gray_video(settings["model"], settings["ratio"])
        except ValueError as exc:
            gray = None
            problem += f"2 秒灰卡不可用，{exc}"
        if for_submit and problem:
            raise HTTPException(422, problem)
        styles = tuple(state["styles"])
        revision = state["style_revision"]
        prompt = runway_prompt(
            state["order"], duration=settings["duration"], ratio=settings["ratio"], resolution=settings["resolution"],
            styles=styles, style_revision=revision, native_audio=state["native_audio"],
            model_titles=state["model_titles"], verse_seed=state["verse_seed"],
        )
        prompt = libtv_reference.bind_reference(prompt, selected=gray is not None)
        if state["final_path"] and not Path(state["final_path"]).is_file():
            state.update(final_path="", status="idle")
        if state["final_path"] and state["titles"] and not state["model_titles"]:
            base = Path(state["final_path"])
            cover = base.with_stem(base.stem.removesuffix("_校时") + "_封面版")
            if cover.is_file() and cover.stat().st_size:
                state["final_path"] = str(cover)
        source_prompt = _source_prompt(output, state["final_path"])
        # A local title toggle must keep the approved generation key after template upgrades.
        if state["status"] in ("running", "disconnected") and state.get("run_id") in tasks.records:
            saved_work = output / "jobs" / tasks.records[state["run_id"]]["key"]
            prompt = (saved_work / "prompt.txt").read_text(encoding="utf-8")
        if source_prompt and state["status"] == "ready":
            prompt = source_prompt
        return {
            "source_prompt": source_prompt,
            "scoring_prompt": scoring_prompt(source_prompt, settings["duration"]) if source_prompt else "",
            **{k: state[k] for k in ("order", "status", "final_path", "pin_green", "titles")},
            **settings, "models": list(LIBTV_MODELS.values()),
            "gray_video_path": gray["path"] if gray else "",
            **({"_gray": gray} if for_submit else {}),
            "name": NAME, "reference_path": reference, "music_path": bgm, "output_dir": str(output),
            "original_style": ORIGINAL_STYLE,
            "style_keywords": list(STYLE_KEYWORDS), "styles": styles, "style_revision": revision,
            "shots": [
                {"id": i, "costume": look.costume, "jade": look.jade, "color": look.color,
                 "style": dress_design(i, styles, revision).label}
                for i, look in enumerate(LOOKS, 1)
            ],
            "slot_timings": slot_timings(len(state["order"]), settings["duration"]),
            "prompt": prompt, "beat_frames": beat_frames(len(state["order"]), settings["duration"]),
            "error": problem or state["error"],
        }

    def ensure_idle() -> None:
        load()
        if task is not None and not task.done():
            raise HTTPException(409, "整片正在生成，请勿重复提交或调整顺序。")

    @router.get("")
    async def preview(response: Response) -> dict:
        return snapshot(response)

    @router.post("/reconnect")
    async def reattach(response: Response) -> dict:
        # The desktop may have closed while the daemon stayed alive. Polling
        # the task list never starts another attempt after a network outage.
        if not state and not manifest.is_file():
            return {"status": "idle"}
        load()
        if state["status"] == "disconnected" and (task is None or task.done()):
            reconnect()
            _save(manifest, state)
        return snapshot(response)

    @router.post("/settings")
    async def settings(req: VideoSettings, response: Response) -> dict:
        ensure_idle()
        new = req.compatible()
        if new != _settings(state):
            state.update(new, status="idle", error="", final_path="")
            if new["model_titles"]:
                state["titles"] = False
            _save(manifest, state)
        return snapshot(response)

    @router.post("/order")
    async def arrange(req: Arrangement, response: Response) -> dict:
        ensure_idle()
        pin = state["pin_green"] if req.pin_green is None else req.pin_green
        # Pinning the whole look keeps the matching jewellery, titles and costume together.
        movable = [i for i in req.order if not (pin and i == 8)]
        previous = [i for i in state["order"] if not (pin and i == 8)]
        order = _shuffle(movable, previous) if req.shuffle else movable
        if pin:
            order.append(8)
        if order != state["order"]:
            if req.shuffle:
                state["verse_seed"] = secrets.randbits(32)
            state.update(order=order, status="idle", error="", final_path="")
        state["pin_green"] = pin
        _save(manifest, state)
        return snapshot(response)

    @router.post("/styles")
    async def change_styles(req: StyleChange, response: Response) -> dict:
        ensure_idle()
        if req.style_revision != state["style_revision"]:
            raise HTTPException(409, "服装款式已更新，请刷新后再换款。")
        if state["styles"] == [ORIGINAL_STYLE] and req.styles in (None, [ORIGINAL_STYLE]):
            return snapshot(response)
        state.update(styles=req.styles or state["styles"], style_revision=req.style_revision + 1,
                     verse_seed=secrets.randbits(32), status="idle", error="", final_path="")
        _save(manifest, state)
        return snapshot(response)

    @router.post("/generate")
    async def submit(req: Approval, request: Request, response: Response) -> dict:
        nonlocal task
        if not req.confirmed:
            raise HTTPException(403, f"请确认本次付费生成一条 {req.duration} 秒视频。")
        ensure_idle()
        if state["status"] == "disconnected":
            raise HTTPException(409, "原任务仍在等待连接，请先重新连接。")
        if req.style_revision != state["style_revision"]:
            raise HTTPException(409, "服装款式已改变，请刷新预览后再确认。")
        if req.order != state["order"]:
            raise HTTPException(409, "预览顺序已改变，请刷新后再确认。")
        if req.compatible() != req.model_dump(include=set(VideoSettings.model_fields)):
            raise HTTPException(422, "画幅、分辨率或时长与所选模型不匹配。")
        if req.compatible() != _settings(state):
            raise HTTPException(409, "模型或视频参数已变更，请刷新预览后再确认。")
        if req.model_titles and req.titles:
            raise HTTPException(422, "模型直出字幕时不能再叠加后期字幕。")
        data = snapshot(response, for_submit=True)
        gray = data["_gray"]
        params = {"ratio": req.ratio, "resolution": req.resolution, "duration": req.duration}
        # Local titles do not change the paid video cache key.
        provider = LIBTV_MODELS[req.model]["provider"]
        signature = [provider, req.model, req.ratio, req.resolution, req.duration, req.native_audio,
                     IDENTITY_SHA256, data["prompt"]]
        if gray:
            signature.append(gray["sha256"])
        key = hashlib.sha256(json.dumps(signature, ensure_ascii=False).encode()).hexdigest()
        work = output / "jobs" / key
        dest = tasks.destination(key, req.titles, req.model_titles)
        if dest.is_file() and dest.stat().st_size:
            state["run_id"] = tasks.start(key, data, req.titles, cached=True)
            state.update(model=req.model, titles=req.titles, status="ready", error="", final_path=str(dest))
            _save(manifest, state)
            return snapshot(response)
        failures = state["failures"]
        if failures.get(key, 0) >= 2:
            raise HTTPException(409, "同一生成任务已连续失败两次，请先检查 LibTV 画布。")
        executor = request.app.state.runtime.executor

        async def produce() -> None:
            try:
                source = await generate(
                    executor, model=req.model, prompt=data["prompt"], reference=Path(data["reference_path"]),
                    work_dir=work, cache_key=key, gray_video=gray, enable_sound=req.native_audio, **params,
                )
                await asyncio.to_thread(
                    finish, source, dest, bgm=None if req.native_audio else Path(data["music_path"]),
                    titles=req.titles, order=req.order, verse_seed=state["verse_seed"], **params,
                )
                failures.pop(key, None)
                state.update(status="ready", final_path=str(dest))
            except asyncio.CancelledError:
                state.update(status="failed", error="任务已中断，可恢复原任务。")
                raise
            except PendingLibTV:
                state.update(status="disconnected", error="")
            except Exception as exc:
                log.exception("Runway production failed")
                failures[key] = failures.get(key, 0) + 1
                reason = str(exc)[:400] if isinstance(exc, (ValueError, RuntimeError)) else "任务失败，请检查本地日志。"
                state.update(status="failed", error=reason)
            finally:
                _save(manifest, state)
                tasks.finish(run_id, state)

        run_id = tasks.start(key, data, req.titles, cached=False)
        state.update(run_id=run_id, model=req.model, titles=req.titles, status="running", error="", final_path="")
        _save(manifest, state)
        task = asyncio.create_task(produce(), name=f"runway-{key[:12]}")
        return snapshot(response)

    return router
