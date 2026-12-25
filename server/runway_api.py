"""FVideo TVC. Independent previews and one explicitly approved generation per slot."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import shutil
import unicodedata
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from plugins.custom.libtv_cli import (
    DEFAULT_VIDEO_MODEL_ID,
    DEFAULT_VIDEO_RESOLUTION,
    LIBTV_MODELS,
    normalize_ratio,
    normalize_resolution,
)
from server.runway_tasks import INTERRUPTED, SLOT_COUNT, RunwayTasks
from server.runway_writer import InvalidDraft, write_directions
from workflows import libtv_reference
from workflows.runway_libtv import PendingLibTV, generate, recover_libtv
from workflows.runway_media import finish, verify_soundtrack
from workflows.runway_template import (
    DEFAULT_STYLES,
    IDENTITY_SHA256,
    MUSIC_SHA256,
    NAME,
    ORIGINAL_STYLE,
    PALETTE,
    STYLE_KEYWORDS,
    beat_frames,
    color_look,
    dress_design,
    runway_prompt,
    scoring_prompt,
    slot_timings,
)

log = logging.getLogger(__name__)
_DEFAULT_MODEL = DEFAULT_VIDEO_MODEL_ID
_DEFAULT_RESOLUTION = DEFAULT_VIDEO_RESOLUTION
_PREVIOUS_DEFAULTS = {"seedance_2_5"}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: list[Annotated[StrictInt, Field(ge=1)]] = Field(min_length=1, max_length=8)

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
    silent_audio: StrictBool = False
    model_titles: StrictBool = False

    @field_validator("model")
    @classmethod
    def known_model(cls, model: str) -> str:
        if model not in LIBTV_MODELS:
            raise ValueError("请选择制作台中的视频模型。")
        return model

    def model_post_init(self, __context: object) -> None:
        if self.model == _DEFAULT_MODEL and "resolution" not in self.model_fields_set:
            self.resolution = _DEFAULT_RESOLUTION

    def compatible(self) -> dict:
        if self.native_audio and self.silent_audio:
            raise HTTPException(422, "静音与模型原声不能同时选择。")
        spec = LIBTV_MODELS[self.model]
        return {
            "silent_audio": self.silent_audio,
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
            if (not 1 <= len(name) <= 120 or not name.isprintable() or not any(c.isalnum() for c in name)
                    or any(c in name for c in "@{}【】|")):
                raise ValueError("风格关键词限 1–120 字，请去掉素材引用和分镜符号。")
        if ORIGINAL_STYLE in names and len(names) != 1:
            raise ValueError("原版汉服是独立模板，请单独选择。")
        presets = [name for name in STYLE_KEYWORDS if name in names]
        return presets + [name for name in names if name not in STYLE_KEYWORDS]


class ColorChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    jade: str = Field(pattern=r"^[一-鿿]{1,5}$")
    costume: str = Field(default="", pattern=r"^[一-鿿]{0,3}$")
    color: str = Field(default="", pattern=r"^[一-鿿，、, ]{0,32}$")
    replace_id: StrictInt | None = None
    prompt_revision: Annotated[StrictInt, Field(ge=0)]


class WriteRequest(Selection):
    writer: str
    style_revision: StrictInt
    prompt_revision: StrictInt


class Approval(Selection, VideoSettings):
    prompt_revision: StrictInt | None = None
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


def _find(files: list[Path], digest: str) -> str:
    for path in files:
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return str(path.resolve())
    return ""


def _save(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _source_prompt(output: Path, file: str) -> tuple[str, str]:
    """Only import the text saved with this take, never a later preview."""
    if not file:
        return "", ""
    match = re.fullmatch(
        r"(?:00[1-8]_(?:TVC_)?)?东方霓裳_([0-9a-f]{12})_(?:杂志版(?:_校时|_封面版)?|无字版|直出版)"
        r"(?:_(?:原片_)?无字幕)?\.mp4",
        Path(file).name,
    )
    if not match:
        return "", ""
    jobs = output / "jobs"
    paths = list(jobs.glob(match[1] + "*/prompt.txt"))
    if (len(paths) == 1 and paths[0].resolve().is_relative_to(jobs.resolve())
            and re.fullmatch("[0-9a-f]{64}", paths[0].parent.name)):
        return paths[0].parent.name, paths[0].read_text(encoding="utf-8")
    return "", ""


def build_runway_router(root: Path, output: Path, tasks: RunwayTasks | None = None) -> APIRouter:
    tasks = tasks or RunwayTasks(output)
    recover_others: dict[int, Callable[[], None]] = {}
    router, first = _slot_router(root, output, tasks, 1, recover_others)
    for slot in range(2, SLOT_COUNT + 1):
        child, _ = _slot_router(root, output, tasks, slot, recover_others, first)
        router.include_router(child)
    return router


def _copy_export(source: Path, dest: Path) -> None:
    """Reuse the approved video while keeping each slot's editable files independent."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent, prefix=".copy-") as tmp:
        pending = Path(tmp) / dest.name
        shutil.copyfile(source, pending)
        pending.replace(dest)


def _slot_router(root: Path, output: Path, tasks: RunwayTasks, slot: int,
                 recover_others: dict[int, Callable[[], None]],
                 first: Callable[[], dict] | None = None) -> tuple[APIRouter, Callable[[], dict]]:
    manifest = output / ("manifest.json" if slot == 1 else f"manifest_{slot}.json")
    library = root / "assets_library"
    references = [library / "refs/花花基准TVC.png"]
    music = [
        library / "refs/look2_音轨.wav",
        root / "workspace/fvideo_app/tvc/look2_音轨.wav",
        Path.home() / "Downloads/look2_音轨.wav",
    ]
    state: dict = {}
    task: asyncio.Task | None = None

    writing = False
    checking_audio = False

    def palette() -> tuple:
        return PALETTE + tuple(color_look(**c) for c in state["custom_colors"])

    def render_options() -> dict:
        options = {"palette": palette()} if max(state["order"]) > 8 else {}
        if state["silent_audio"]:
            options["silent_audio"] = True
        return options

    def update_preview(*, clear_drafts: bool = False) -> None:
        if clear_drafts:
            state.update(writer="", drafts={})
        state.pop("writer_rejections", None)
        state.update(prompt_revision=state["prompt_revision"] + 1, status="idle", error="", final_path="")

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

    router = APIRouter(prefix="/tvc/runway" if slot == 1 else f"/slots/{slot}", lifespan=lifespan)

    async def resume(row: dict, prompt: str) -> None:
        key = row["key"]
        work = output / "jobs" / key
        dest = tasks.destination(key, row["titles"], row.get("model_titles", False), new=True, slot=slot)
        try:
            source = await recover_libtv(work, prompt, key)
            bgm = None if row["native_audio"] or row.get("silent_audio") else _find(music, MUSIC_SHA256)
            if bgm == "":
                raise RuntimeError("已保留原片，请检查原始 look2_音轨.wav。")
            dest.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(
                finish, source, dest, bgm=Path(bgm) if bgm else None, titles=row["titles"], order=state["order"],
                ratio=row["ratio"], resolution=row["resolution"], duration=row["duration"],
                verse_seed=state["verse_seed"], **render_options(),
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
            tasks.record_failure(key, state, on_reconnect=True)
        tasks.finish(row["run_id"], state)
        _save(manifest, state)

    def reconnect() -> None:
        nonlocal task
        # Older previews lacked a run ID. Only recover an unambiguous matching take,
        # using its saved prompt even if templates or title settings have since changed.
        rows = []
        for row in tasks.records.values():
            if row["slot"] != slot:
                continue
            if row.get("hidden") and not state.get("run_id"):
                continue
            if state.get("run_id", row["run_id"]) != row["run_id"]:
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
            if order != [palette()[i - 1].jade for i in state["order"]]:
                continue
            rows.append((row, prompt))
        if len(rows) == 1:
            row, prompt = rows[0]
            work = output / "jobs" / row["key"]
            record = json.loads((work / "libtv.json").read_text(encoding="utf-8"))
            inputs = record.get("inputs") or {}
            if (inputs.get("reference_sha256") == IDENTITY_SHA256 and inputs.get("model_id") == row["model"]
                    and record.get("status") in ("submitted", "completed")):
                dest = tasks.destination(row["key"], row["titles"], row.get("model_titles", False), slot=slot)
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

    def load() -> dict:
        if state:
            return state
        output.mkdir(parents=True, exist_ok=True)
        if manifest.exists():
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            Selection(order=saved["order"])
            if saved.get("run_id"):
                tasks.preserve_source(saved["run_id"])
            # Only upgrade unsubmitted drafts once. Never reinterpret a paid
            # take, a reconnect, or a later explicit choice of an older model.
            if (not saved.get("video_defaults_version") and saved.get("status") == "idle"
                    and not saved.get("final_path") and saved.get("model") in _PREVIOUS_DEFAULTS):
                saved.update(model=_DEFAULT_MODEL, resolution=_DEFAULT_RESOLUTION,
                             prompt_revision=saved.get("prompt_revision", 0) + 1)
            if saved.get("identity_sha256") != IDENTITY_SHA256:
                # Keep the chosen palette and previous files, but never present an old face as the new result.
                saved.update(status="idle", error="", final_path="")
            state.update(saved)
        elif first is not None:
            # Copy configuration just once, even when the first video is still
            # running. No task IDs, writer drafts or mutable palette are shared.
            template = first()
            fields = (*VideoSettings.model_fields, "titles", "pin_green", "styles", "style_revision",
                      "order", "custom_colors", "verse_seed")
            state.update({field: deepcopy(template[field]) for field in fields})
            if template["status"] != "idle" and template["model"] in _PREVIOUS_DEFAULTS | {"seedance_2_5_flash"}:
                state.update(model=_DEFAULT_MODEL, resolution=_DEFAULT_RESOLUTION)
            state.update(status="idle", final_path="", error="", failures={})
        else:
            state.update(
                order=_shuffle(list(range(1, 9)), []), status="idle", final_path="", error="",
                model=_DEFAULT_MODEL, resolution=_DEFAULT_RESOLUTION, titles=True, failures={},
            )
        state.setdefault("video_defaults_version", 2)
        # Preserve old exports and retries. New or unsubmitted previews open with in-camera lettering.
        state.setdefault("model_titles", state["status"] == "idle")
        state.setdefault("failures", {})
        if state["model_titles"]:
            state["titles"] = False
        state.setdefault("pin_green", False)
        state.setdefault("style_revision", 0)
        state.setdefault("writer", "")
        state.setdefault("prompt_revision", 0)
        state.setdefault("custom_colors", [])
        state.setdefault("drafts", {})
        if "verse_seed" not in state:
            state["verse_seed"] = secrets.randbits(32)
        state.setdefault("styles", list(DEFAULT_STYLES))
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
        return state

    def snapshot(response: Response, *, for_submit: bool = False) -> dict:
        response.headers["Cache-Control"] = "no-store"
        load()
        reference = _find(references, IDENTITY_SHA256)
        bgm = "" if state["native_audio"] or state["silent_audio"] else _find(music, MUSIC_SHA256)
        problem = "" if reference else "未找到匹配的花花基准TVC.png。"
        if not bgm and not state["native_audio"] and not state["silent_audio"]:
            problem += "未找到原始 look2_音轨.wav。"
        settings = _settings(state)
        if for_submit and problem:
            raise HTTPException(422, problem)
        styles = tuple(state["styles"])
        revision = state["style_revision"]
        prompt = runway_prompt(
            state["order"], duration=settings["duration"], ratio=settings["ratio"], resolution=settings["resolution"],
            styles=styles, style_revision=revision, native_audio=state["native_audio"],
            silent_audio=state["silent_audio"],
            model_titles=state["model_titles"], verse_seed=state["verse_seed"],
            palette=palette(), drafts=state["drafts"],
        )
        if state["final_path"] and not Path(state["final_path"]).is_file():
            state.update(final_path="", status="idle")
        if state["final_path"] and state["titles"] and not state["model_titles"]:
            base = Path(state["final_path"])
            cover = base.with_stem(base.stem.removesuffix("_校时") + "_封面版")
            if cover.is_file() and cover.stat().st_size:
                state["final_path"] = str(cover)
        source_key, source_prompt = _source_prompt(output, state["final_path"])
        # A local title toggle must keep the approved generation key after template upgrades.
        if state["status"] in ("running", "disconnected") and state.get("run_id") in tasks.records:
            saved_work = output / "jobs" / tasks.records[state["run_id"]]["key"]
            prompt = (saved_work / "prompt.txt").read_text(encoding="utf-8")
        if source_prompt and state["status"] == "ready":
            prompt = source_prompt
        return {
            "slot": slot,
            "source_prompt": source_prompt,
            "scoring_prompt": scoring_prompt(source_prompt, settings["duration"]) if source_prompt else "",
            **{k: state[k] for k in ("order", "status", "final_path", "pin_green", "titles")},
            **settings, "models": list(LIBTV_MODELS.values()),
            "gray_video_path": "",
            **({"_source_key": source_key} if for_submit else {}),
            "name": NAME, "reference_path": reference, "music_path": bgm, "output_dir": str(output),
            "original_style": ORIGINAL_STYLE,
            "style_keywords": list(STYLE_KEYWORDS), "styles": styles, "style_revision": revision,
            "writer": state["writer"], "prompt_revision": state["prompt_revision"],
            "shots": [
                {"id": i, "costume": look.costume, "jade": look.jade, "color": look.color,
                 "hex": look.hex or None, "style": dress_design(i, styles, revision).label.split(":", 1)[0]}
                for i, look in enumerate(palette(), 1)
            ],
            "slot_timings": slot_timings(len(state["order"]), settings["duration"]),
            "prompt": prompt, "beat_frames": beat_frames(len(state["order"]), settings["duration"]),
            "error": problem or state["error"],
        }

    def ensure_idle() -> None:
        load()
        if checking_audio:
            raise HTTPException(409, "正在核对或复用本地成片，请稍后再操作。")
        if writing:
            raise HTTPException(409, "正在撰写提示词，请稍后再调整。")
        if state["status"] == "disconnected":
            raise HTTPException(409, "原任务仍在等待连接，请先重新连接。")
        if task is not None and not task.done():
            raise HTTPException(409, "整片正在生成，请勿重复提交或调整顺序。")

    @router.get("")
    async def preview(response: Response) -> dict:
        return snapshot(response)

    def reconnect_existing() -> None:
        if not state and not manifest.is_file():
            return
        load()
        if state["status"] == "disconnected" and (task is None or task.done()):
            reconnect()
            _save(manifest, state)

    if slot != 1:
        recover_others[slot] = reconnect_existing

    @router.post("/reconnect")
    async def reattach(response: Response) -> dict:
        # The desktop makes one startup call even if the daemon stayed alive.
        # Reattach to submitted nodes only, without opening unused previews.
        if slot == 1:
            for index, recover in recover_others.items():
                try:
                    recover()
                except (OSError, ValueError, KeyError, TypeError, IndexError, HTTPException):
                    log.exception("Could not reconnect TVC slot %d", index)
        reconnect_existing()
        return snapshot(response) if state else {"status": "idle"}

    @router.post("/settings")
    async def settings(req: VideoSettings, response: Response) -> dict:
        ensure_idle()
        new = req.compatible()
        if new != _settings(state):
            update_preview()
            state.update(new)
            if new["model_titles"]:
                state["titles"] = False
            _save(manifest, state)
        return snapshot(response)

    @router.post("/order")
    async def arrange(req: Arrangement, response: Response) -> dict:
        ensure_idle()
        pin = state["pin_green"] if req.pin_green is None else req.pin_green
        if max(req.order) > len(palette()) or (pin and 8 not in req.order and len(req.order) >= 8):
            raise HTTPException(422, "请选择最多八种已有玉色，压轴需给帝王绿预留一个位置。")
        # Pinning the whole look keeps the matching jewellery, titles and costume together.
        movable = [i for i in req.order if not (pin and i == 8)]
        previous = [i for i in state["order"] if not (pin and i == 8)]
        order = _shuffle(movable, previous) if req.shuffle else movable
        if pin:
            order.append(8)
        if order != state["order"]:
            if req.shuffle:
                state["verse_seed"] = secrets.randbits(32)
            update_preview(clear_drafts=set(order) != set(state["order"]))
            state["order"] = order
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
        update_preview(clear_drafts=True)
        state.update(styles=req.styles or state["styles"], style_revision=req.style_revision + 1,
                     verse_seed=secrets.randbits(32))
        _save(manifest, state)
        return snapshot(response)

    @router.post("/color")
    async def add_color(req: ColorChange, response: Response) -> dict:
        ensure_idle()
        if req.prompt_revision != state["prompt_revision"]:
            raise HTTPException(409, "预览已改变，请刷新后再添加。")
        catalog = palette()
        if any(look.jade == req.jade for look in catalog):
            raise HTTPException(422, "此玉色已经在列表里了。")
        new_id = len(catalog) + 1
        order = state["order"].copy()
        if req.replace_id is not None:
            if req.replace_id not in order or (state["pin_green"] and req.replace_id == 8):
                raise HTTPException(422, "请选择当前没有锁定的出场玉色。")
            order[order.index(req.replace_id)] = new_id
        elif len(order) < 8:
            order.insert(len(order) - int(state["pin_green"]), new_id)
        else:
            raise HTTPException(422, "已选满八套，请先指定替换哪一种玉色。")
        state["custom_colors"].append(req.model_dump(include={"jade", "costume", "color"}))
        state["order"] = order
        update_preview(clear_drafts=True)
        _save(manifest, state)
        return snapshot(response)

    @router.post("/write")
    async def write(req: WriteRequest, request: Request, response: Response) -> dict:
        nonlocal writing
        ensure_idle()
        if (req.style_revision != state["style_revision"] or req.order != state["order"]
                or req.prompt_revision != state["prompt_revision"]):
            raise HTTPException(409, "当前选色、风格或预览已改变，请刷新后再写稿。")
        writing = True
        try:
            drafts = (await write_directions(request.app.state.runtime.executor, req.writer, state, palette())
                      if req.writer else {})
            state.update(writer=req.writer, drafts=drafts)
            update_preview()
            _save(manifest, state)
            return snapshot(response)
        except InvalidDraft:
            # Retry only by explicit request, without replaying a rejected cached design.
            counts = state.setdefault("writer_rejections", {})
            counts[req.writer] = counts.get(req.writer, 0) + 1
            _save(manifest, state)
            raise
        finally:
            writing = False

    @router.post("/generate")
    async def submit(req: Approval, request: Request, response: Response) -> dict:
        nonlocal task, checking_audio
        if not req.confirmed:
            raise HTTPException(403, f"请确认本次付费生成一条 {req.duration} 秒视频。")
        ensure_idle()
        if ((req.prompt_revision is not None or state["writer"] or max(state["order"]) > 8)
                and req.prompt_revision != state["prompt_revision"]):
            raise HTTPException(409, "提示词已更新，请重新确认当前预览。")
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
        limit = LIBTV_MODELS[req.model]["prompt_limit"]
        if len(data["prompt"]) > limit:
            raise HTTPException(422, f"提示词超过模型上限 {limit} 字，请精简风格描述。")
        params = {"ratio": req.ratio, "resolution": req.resolution, "duration": req.duration}
        # Local titles do not change the paid video cache key.
        provider = LIBTV_MODELS[req.model]["provider"]
        signature = [provider, req.model, req.ratio, req.resolution, req.duration, req.native_audio,
                     IDENTITY_SHA256, data["prompt"]]
        # A legacy Flash take included a second, grey reference in its paid
        # fingerprint. Reuse that exact take for local title changes, never
        # submit the old prompt or recompute its key without the reference.
        legacy = libtv_reference.clean_prompt(data["prompt"]) != data["prompt"]
        if legacy:
            key = data["_source_key"]
            if not key or data["source_prompt"] != data["prompt"] or req.model != "seedance_2_5_flash":
                raise HTTPException(409, "旧版参考视频任务缺少原始记录，已阻止重复提交。")
        else:
            key = hashlib.sha256(json.dumps(signature, ensure_ascii=False).encode()).hexdigest()
        work = output / "jobs" / key
        # The slot is deliberately excluded from the paid fingerprint. A
        # second slot must not submit the same prompt while its owner runs.
        if owner := tasks.active_slot(key):
            raise HTTPException(409, f"第 {owner} 条正使用相同提示词生成，请换款或等它完成后复用。")
        dest = tasks.destination(key, req.titles, req.model_titles, new=True, slot=slot)
        cached = tasks.cached_export(key, req.titles, req.model_titles, slot)
        if cached:
            source, row = cached
            checking_audio = True
            try:
                if not (req.native_audio or req.silent_audio):
                    await asyncio.to_thread(verify_soundtrack, source, Path(data["music_path"]), req.duration)
                if source != dest:
                    await asyncio.to_thread(_copy_export, source, dest)
            except ValueError as exc:
                raise HTTPException(409, f"原版音乐校验未通过，未重新提交。{exc}") from exc
            except OSError as exc:
                raise HTTPException(409, "无法复用本地成片，请检查文件和可用空间。未重新提交。") from exc
            finally:
                checking_audio = False
            state["run_id"] = tasks.start(key, data, req.titles, cached=True, source=row)
            state["failures"].pop(key, None)
            state.update(model=req.model, titles=req.titles, status="ready", error="", final_path=str(dest))
            tasks.finish(state["run_id"], state)
            _save(manifest, state)
            return snapshot(response)
        if tasks.failure_count(key) >= 2:
            raise HTTPException(409, "同一生成任务已连续失败两次，请先检查 LibTV 画布。")
        executor = request.app.state.runtime.executor

        async def produce() -> None:
            try:
                if legacy:
                    source = await recover_libtv(work, data["prompt"], key)
                else:
                    source = await generate(
                        executor, model=req.model, prompt=data["prompt"], reference=Path(data["reference_path"]),
                        work_dir=work, cache_key=key, enable_sound=req.native_audio, **params,
                    )
                dest.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(
                    finish, source, dest,
                    bgm=None if req.native_audio or req.silent_audio else Path(data["music_path"]),
                    titles=req.titles, order=req.order, verse_seed=state["verse_seed"], **render_options(), **params,
                )
                state["failures"].pop(key, None)
                state.update(status="ready", final_path=str(dest))
            except asyncio.CancelledError:
                state.update(status="failed", error="任务已中断，可恢复原任务。")
                raise
            except PendingLibTV:
                state.update(status="disconnected", error="")
            except Exception as exc:
                log.exception("Runway production failed")
                reason = str(exc)[:400] if isinstance(exc, (ValueError, RuntimeError)) else "任务失败，请检查本地日志。"
                state.update(status="failed", error=reason)
                tasks.record_failure(key, state)
            finally:
                _save(manifest, state)
                tasks.finish(run_id, state)

        run_id = tasks.start(key, data, req.titles, cached=False)
        state.update(run_id=run_id, model=req.model, titles=req.titles, status="running", error="", final_path="")
        _save(manifest, state)
        task = asyncio.create_task(produce(), name=f"runway-{key[:12]}")
        return snapshot(response)

    return router, load
