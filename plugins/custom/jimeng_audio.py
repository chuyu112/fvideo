from __future__ import annotations

import asyncio
import json
import os
import re
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)
from transports.cli_runner import resolve_cli_binary

CommandRunner = Callable[[list[str], float], Awaitable[tuple[int, str, str]]]

DEFAULT_AUDIO_MODEL = "seed_audio_v1_5"
DEFAULT_MUSIC_MODEL = "seed_music_1.0"
DEFAULT_TTS_SCENARIO = "omni-dubbing"
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _is_uuid(val: str) -> bool:
    return bool(_UUID_RE.match(val.strip()))


async def check_jimeng_auth(
    *,
    binary: str = "dreamina-canvas",
    profile: str = "default",
    region: str = "cn",
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Read-only health/account check via official `dreamina-canvas auth account --format json`."""
    bin_path = resolve_cli_binary(binary)
    if not bin_path or not Path(bin_path).is_file():
        return {
            "installed": False,
            "logged_in": False,
            "path": None,
            "detail": "未安装即梦 CLI（dreamina-canvas）",
        }
    exec_fn = runner or _default_run_subprocess
    cmd = [
        bin_path,
        "--profile",
        profile,
        "--region",
        region,
        "--non-interactive",
        "--format",
        "json",
        "auth",
        "account",
    ]
    try:
        code, stdout, stderr = await exec_fn(cmd, 15.0)
        parsed = json.loads(stdout.strip()) if stdout.strip() else {}
        if code == 0 and isinstance(parsed, dict) and parsed.get("ok") is True:
            data = parsed.get("data") or {}
            name = str(data.get("displayName") or "").strip()
            credits = str(data.get("availableCredits") or "")
            is_vip = bool(data.get("isVip", False))
            detail = f"已登录即梦（{name} · 积分 {credits}）" if name else "已登录即梦 CLI"
            return {
                "installed": True,
                "logged_in": True,
                "path": bin_path,
                "display_name": name,
                "credits": credits,
                "is_vip": is_vip,
                "detail": detail,
            }
        err_msg = (
            (parsed.get("error") or {}).get("message")
            if isinstance(parsed, dict)
            else None
        ) or stderr.strip() or f"exit {code}"
        return {
            "installed": True,
            "logged_in": False,
            "path": bin_path,
            "detail": f"即梦 CLI 未登录：{err_msg}",
        }
    except Exception as exc:
        return {
            "installed": True,
            "logged_in": False,
            "path": bin_path,
            "detail": f"即梦 CLI 状态检查失败：{exc}",
        }


def _format_seed_audio_prompt(
    *,
    audio_tool: str,
    prompt: str,
    expression: str = "自然",
    speed: int = 0,
    language: str = "zh",
    has_audio_ref: bool = False,
    has_video_ref: bool = False,
) -> str:
    clean = prompt.strip()
    if audio_tool == "music":
        return clean
    if audio_tool == "soundEffect":
        if has_video_ref:
            return f"请结合参考视频画面节奏生成匹配的沉浸式音效与环境氛围音（不含无关背景音乐）：{clean}"
        return f"请生成高质感音效与环境氛围音：{clean}"
    hints: list[str] = []
    if has_audio_ref:
        hints.append("严格克隆参考音频的人声声线与咬字质感")
    if has_video_ref:
        hints.append("节奏紧密对齐参考视频画面口型与切换")
    if expression and expression != "自然":
        hints.append(f"情绪表现力：{expression}")
    if speed:
        speed_desc = f"语速加快约{speed}%" if speed > 0 else f"语速放缓约{abs(speed)}%"
        hints.append(speed_desc)
    if language and language.lower() not in {"zh", "zh-cn", "zh-tw"}:
        hints.append(f"语言：{language}")
    if not hints:
        return clean
    return f"【{'；'.join(hints)}】\n{clean}"


async def _default_run_subprocess(cmd: list[str], timeout_sec: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except TimeoutError as exc:
        if proc.returncode is None and proc.pid:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await proc.communicate()
        raise RetryableTransportError(f"dreamina-canvas timed out after {timeout_sec}s") from exc
    return (
        proc.returncode if proc.returncode is not None else -1,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


class JimengAudioProvider(BaseProvider):
    """
    Thin adapter over the official Jimeng CLI (`dreamina-canvas`, v1.5.1+) for Seed Audio 1.5.
    Supports zero-cost read-only discovery, `--dry-run` validation, TTS/omni-dubbing/music
    creation, video multi-language translation, and async `operation status` polling.
    Never calls raw HTTP endpoints or extracts local credentials.
    """

    name = "jimeng.seed_audio_15"

    def __init__(
        self,
        name: str = "jimeng.seed_audio_15",
        *,
        binary: str = "dreamina-canvas",
        profile: str = "default",
        region: str = "cn",
        timeout_sec: float = 180.0,
        runner: CommandRunner | None = None,
    ) -> None:
        self.name = name
        self.binary = binary
        self.profile = profile
        self.region = region
        self.timeout_sec = timeout_sec
        self._runner = runner or _default_run_subprocess

    def _base_cmd(self) -> list[str]:
        return [
            resolve_cli_binary(self.binary),
            "--profile",
            self.profile,
            "--region",
            self.region,
            "--non-interactive",
            "--format",
            "json",
        ]

    @staticmethod
    def _parse_cli_envelope(exit_code: int, stdout: str, stderr: str) -> dict[str, Any]:
        payload: dict[str, Any] | None = None
        raw = stdout.strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    payload = parsed
            except json.JSONDecodeError:
                payload = None

        if exit_code == 11:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or "Authentication is required"
            raise NonRetryableTransportError(f"dreamina-canvas auth required (exit 11): {msg}", status_code=401)

        if exit_code in {2, 13}:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or raw[:300]
            raise NonRetryableTransportError(f"dreamina-canvas rejected request (exit {exit_code}): {msg}")

        if exit_code == 10:
            # Server requires explicit credit confirmation (HITL)
            return {
                "awaiting_confirmation": True,
                "exit_code": 10,
                "envelope": payload or {"raw": raw},
            }

        if exit_code in {1, 20} or exit_code != 0:
            msg = (payload or {}).get("error", {}).get("message") or stderr.strip() or raw[:300]
            raise RetryableTransportError(f"dreamina-canvas exited with code {exit_code}: {msg}")

        if payload is None:
            raise RetryableTransportError(f"dreamina-canvas returned non-JSON stdout: {raw[:300]}")

        if payload.get("ok") is False:
            err = payload.get("error") or {}
            raise RetryableTransportError(f"dreamina-canvas returned ok=false: {err}")

        return payload

    def build_command(self, req: CapabilityRequest) -> list[str]:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()

        if action in {"health", "account"}:
            return [*self._base_cmd(), "auth", "account"]
        if action == "briefing":
            return [*self._base_cmd(), "briefing"]
        if action == "canvas_current":
            return [*self._base_cmd(), "canvas", "current"]
        if action == "list_models":
            mtype = str(payload.get("model_type") or "audio")
            return [*self._base_cmd(), "model", "ls", "--type", mtype]
        if action == "list_voices":
            cmd = [*self._base_cmd(), "voice", "ls"]
            if payload.get("model"):
                cmd.extend(["--model", str(payload["model"])])
            return cmd
        if action == "translate_inspect":
            node_id = str(payload.get("node_id") or "").strip()
            if not node_id:
                raise NonRetryableTransportError("translate_inspect requires payload.node_id")
            cmd = [*self._base_cmd(), "node", "translate", "video", "inspect", "--node-id", node_id]
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])
            return cmd

        if req.capability == CapabilityType.AUDIO_SEPARATE:
            raise NonRetryableTransportError(
                "dreamina-canvas v1.5.1 does not expose a stem-separation (`separate`/`stem`) subcommand; "
                "route audio.separate to a dedicated local stem-separator plugin."
            )

        if req.capability == CapabilityType.AUDIO_DUB and str(payload.get("mode") or "") == "video_translate":
            node_id = str(payload.get("node_id") or "").strip()
            target_lang = str(payload.get("target_language") or "zh").strip()
            if not node_id:
                raise NonRetryableTransportError("video_translate requires payload.node_id")
            if payload.get("inspect_only"):
                cmd = [*self._base_cmd(), "node", "translate", "video", "inspect", "--node-id", node_id]
            else:
                cmd = [
                    *self._base_cmd(),
                    "node",
                    "translate",
                    "video",
                    "--node-id",
                    node_id,
                    "--target-language",
                    target_lang,
                ]
                if payload.get("dry_run"):
                    cmd.append("--dry-run")
                if payload.get("wait"):
                    cmd.append("--wait")
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])
            return cmd

        if req.capability in {CapabilityType.AUDIO_GENERATE, CapabilityType.AUDIO_DUB}:
            mode = str(payload.get("mode") or "tts").strip().lower()
            prompt = str(payload.get("prompt") or "").strip()
            if not prompt:
                raise NonRetryableTransportError(f"{self.name}: payload.prompt is required for audio generation")

            cmd = [*self._base_cmd(), "node", "create", "audio", "--mode", mode]
            if payload.get("project_id"):
                cmd.extend(["--project-id", str(payload["project_id"])])

            if mode == "music":
                model = str(payload.get("model") or DEFAULT_MUSIC_MODEL)
                duration = int(payload.get("duration", 30))
                cmd.extend(["--model", model, "--duration", str(duration), "--prompt", prompt])
            else:
                model = str(payload.get("model") or DEFAULT_AUDIO_MODEL)
                scenario = str(payload.get("scenario") or DEFAULT_TTS_SCENARIO)
                cmd.extend(["--model", model, "--scenario", scenario, "--prompt", prompt])
                if payload.get("voice_id"):
                    cmd.extend(["--voice-id", str(payload["voice_id"])])

            for ref in payload.get("refs") or []:
                cmd.extend(["--ref", str(ref)])
            if payload.get("title"):
                cmd.extend(["--title", str(payload["title"])])
            if payload.get("dry_run"):
                cmd.append("--dry-run")
            elif payload.get("run"):
                cmd.append("--run")
            return cmd

        raise NonRetryableTransportError(f"{self.name}: unsupported capability {req.capability.value}")

    async def _exec_json(self, sub_args: list[str], timeout: float) -> dict[str, Any]:
        cmd = [*self._base_cmd(), *sub_args]
        exit_code, stdout, stderr = await self._runner(cmd, timeout)
        return self._parse_cli_envelope(exit_code, stdout, stderr)

    async def _ensure_canvas(self, project_id: str, timeout: float) -> tuple[str, str]:
        """Resolve an existing Jimeng canvas UUID or create & bind a dedicated FVideo audio canvas."""
        if _is_uuid(project_id):
            return project_id.strip(), ""
        cur = await self._exec_json(["canvas", "current"], min(timeout, 30.0))
        cur_data = cur.get("data") if isinstance(cur.get("data"), dict) else {}
        cur_canvas = cur_data.get("currentCanvas")
        if isinstance(cur_canvas, dict):
            canvas_obj = cur_canvas.get("canvas") if isinstance(cur_canvas.get("canvas"), dict) else cur_canvas
            cid = str(canvas_obj.get("projectId") or "").strip()
            if _is_uuid(cid):
                return cid, str(canvas_obj.get("webUrl") or "")

        created = await self._exec_json(
            ["canvas", "create", "FVideo · Seed Audio 1.5", "--use"],
            min(timeout, 45.0),
        )
        proj = (created.get("data") or {}).get("project") or {}
        cid = str(proj.get("projectId") or "").strip()
        if not _is_uuid(cid):
            raise RetryableTransportError("即梦 CLI 创建画布未返回有效 projectId")
        return cid, str(proj.get("webUrl") or "")

    async def _upload_resource(
        self,
        *,
        file_path: str,
        media_type: str,
        project_id: str,
        timeout: float,
    ) -> str:
        res = await self._exec_json(
            [
                "resource",
                "upload",
                "--file",
                file_path,
                "--type",
                media_type,
                "--project-id",
                project_id,
            ],
            min(timeout, 120.0),
        )
        rid = str((res.get("data") or {}).get("resourceId") or "").strip()
        if not rid:
            raise RetryableTransportError(f"即梦 CLI 上传 {media_type} 参考素材未返回 resourceId")
        return rid

    async def _invoke_seed_audio_15(self, req: CapabilityRequest) -> CapabilityResult:
        """
        Full end-to-end Seed Audio 1.5 execution via official `dreamina-canvas` CLI:
          canvas ensure -> resource upload (audio/video refs) -> node create audio --run
          -> operation wait -> resource download -> return local audio path.
        """
        payload = req.payload
        timeout = float(req.timeout_sec or max(self.timeout_sec, 360.0))
        audio_tool = str(payload.get("audio_tool") or "speech").strip()
        raw_prompt = str(payload.get("prompt") or "").strip()
        if not raw_prompt:
            raise NonRetryableTransportError(f"{self.name}: payload.prompt 不能为空")

        work_dir = Path(str(payload.get("work_dir") or Path.cwd()))
        work_dir.mkdir(parents=True, exist_ok=True)
        dest_path = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}.mp3")))
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        project_id, canvas_url = await self._ensure_canvas(str(payload.get("project_id") or ""), timeout)

        refs: list[str] = []
        ref_audio_path = str(payload.get("ref_audio_path") or "").strip()
        video_path = str(payload.get("video_path") or "").strip()
        has_audio_ref = False
        has_video_ref = False

        if audio_tool != "music":
            if ref_audio_path and Path(ref_audio_path).is_file():
                aud_rid = await self._upload_resource(
                    file_path=ref_audio_path,
                    media_type="audio",
                    project_id=project_id,
                    timeout=timeout,
                )
                refs.append(f"res:{aud_rid}")
                has_audio_ref = True
            if video_path and Path(video_path).is_file():
                vid_rid = await self._upload_resource(
                    file_path=video_path,
                    media_type="video",
                    project_id=project_id,
                    timeout=timeout,
                )
                refs.append(f"res:{vid_rid}")
                has_video_ref = True

        formatted_prompt = _format_seed_audio_prompt(
            audio_tool=audio_tool,
            prompt=raw_prompt,
            expression=str(payload.get("expression") or "自然"),
            speed=int(payload.get("speed") or 0),
            language=str(payload.get("language") or "zh"),
            has_audio_ref=has_audio_ref,
            has_video_ref=has_video_ref,
        )

        title = str(payload.get("node_name") or f"FVideo-SA15-{req.node_name}")[:120]
        if audio_tool == "music":
            model_id = str(payload.get("model") or DEFAULT_MUSIC_MODEL)
            dur = max(30, min(360, int(payload.get("duration") or 30)))
            create_args = [
                "node",
                "create",
                "audio",
                "--project-id",
                project_id,
                "--mode",
                "music",
                "--model",
                model_id,
                "--duration",
                str(dur),
                "--prompt",
                formatted_prompt,
                "--title",
                title,
                "--run",
            ]
        else:
            model_id = str(payload.get("model") or DEFAULT_AUDIO_MODEL)
            scenario = str(payload.get("scenario") or DEFAULT_TTS_SCENARIO)
            create_args = [
                "node",
                "create",
                "audio",
                "--project-id",
                project_id,
                "--mode",
                "tts",
                "--model",
                model_id,
                "--scenario",
                scenario,
                "--prompt",
                formatted_prompt,
                "--title",
                title,
                "--run",
            ]
            if payload.get("voice_id"):
                create_args.extend(["--voice-id", str(payload["voice_id"])])
            for r in refs:
                create_args.extend(["--ref", r])

        if payload.get("credit_ceiling") is not None:
            create_args.extend(["--credit-ceiling", str(max(0, int(payload["credit_ceiling"])))])

        created = await self._exec_json(create_args, min(timeout, 90.0))
        if created.get("awaiting_confirmation"):
            env = created.get("envelope") or {}
            cc = env.get("creditConfirmation") or {}
            min_cc = cc.get("minimumCreditCeiling")
            items = (env.get("partialData") or {}).get("items") or []
            item0 = items[0] if items and isinstance(items[0], dict) else {}
            raise NonRetryableTransportError(
                f"即梦 Seed Audio 1.5 需要确认本次积分上限（建议上限：{min_cc} 积分，"
                f"nodeId={item0.get('nodeId', '')}，submitId={item0.get('submitId', '')}）。"
                "请确认后传入 credit_ceiling 续跑。"
            )

        data_obj = created.get("data") if isinstance(created.get("data"), dict) else {}
        node_obj = data_obj.get("node") if isinstance(data_obj.get("node"), dict) else {}
        node_id = str(node_obj.get("nodeId") or data_obj.get("nodeId") or "")
        submission = data_obj.get("submission") if isinstance(data_obj.get("submission"), dict) else {}
        submit_id = str(
            submission.get("submitId")
            or data_obj.get("submitId")
            or data_obj.get("operationRef")
            or ""
        ).strip()
        if not submit_id:
            raise RetryableTransportError("即梦 Seed Audio 1.5 未返回有效 submitId")

        wait_sec = max(60, int(timeout))
        wait_res = await self._exec_json(
            [
                "operation",
                "wait",
                submit_id,
                "--project-id",
                project_id,
                "--timeout",
                f"{wait_sec}s",
                "--interval",
                "4s",
            ],
            float(wait_sec + 30),
        )
        wait_data = wait_res.get("data") if isinstance(wait_res.get("data"), dict) else {}
        op_state = str(wait_data.get("state") or "").lower()
        resources = wait_data.get("resources") if isinstance(wait_data.get("resources"), list) else []
        if op_state in {"failed", "error", "cancelled", "rejected"}:
            err_detail = wait_data.get("submissionError") or wait_data
            raise RetryableTransportError(f"即梦 Seed Audio 1.5 生成失败（{op_state}）：{err_detail}")

        resource_id = ""
        for item in resources:
            if not isinstance(item, dict):
                continue
            r_state = str(item.get("state") or "").lower()
            rid = str(item.get("resourceId") or "").strip()
            if rid and r_state in {"succeeded", "completed", "done", "success", ""}:
                resource_id = rid
                break
        if not resource_id and resources and isinstance(resources[0], dict):
            resource_id = str(resources[0].get("resourceId") or "").strip()
        if not resource_id:
            raise RetryableTransportError(f"即梦 Seed Audio 1.5 未返回可下载的 resourceId（state={op_state}）")

        dl_res = await self._exec_json(
            [
                "resource",
                "download",
                resource_id,
                "--project-id",
                project_id,
                "--output",
                str(dest_path),
            ],
            min(timeout, 120.0),
        )
        dl_data = dl_res.get("data") if isinstance(dl_res.get("data"), dict) else {}
        final_path = Path(str(dl_data.get("path") or dest_path))
        if not final_path.is_file() or final_path.stat().st_size <= 0:
            raise RetryableTransportError(f"即梦 Seed Audio 1.5 下载文件为空或不存在：{final_path}")

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(final_path),
                "project_id": project_id,
                "canvas_url": canvas_url,
                "node_id": node_id,
                "submit_id": submit_id,
                "resource_id": resource_id,
                "model": model_id,
                "audio_tool": audio_tool,
                "refs_used": refs,
            },
            artifact_uri=str(final_path),
        )

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if str(req.payload.get("action") or "").strip().lower() == "seed_audio_15":
            return await self._invoke_seed_audio_15(req)

        cmd = self.build_command(req)
        timeout = float(req.timeout_sec or self.timeout_sec)
        exit_code, stdout, stderr = await self._runner(cmd, timeout)
        parsed = self._parse_cli_envelope(exit_code, stdout, stderr)

        data_obj = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        submission = data_obj.get("submission") if isinstance(data_obj, dict) else None
        submit_id = submission.get("submitId") if isinstance(submission, dict) else None
        if isinstance(submit_id, str) and submit_id.strip():
            return CapabilityResult(
                status="pending_poll",
                provider=self.name,
                data=data_obj,
                external_task_id=submit_id.strip(),
                poll_after_sec=5,
            )

        return CapabilityResult(status="completed", provider=self.name, data=data_obj)

    async def poll_status(
        self,
        external_task_id: str,
        *,
        project_id: str | None = None,
    ) -> CapabilityResult | None:
        cmd = [*self._base_cmd(), "operation", "status", external_task_id]
        if project_id:
            cmd.extend(["--project-id", project_id])
        exit_code, stdout, stderr = await self._runner(cmd, min(self.timeout_sec, 60.0))
        parsed = self._parse_cli_envelope(exit_code, stdout, stderr)
        data_obj = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
        state = str(data_obj.get("state") or data_obj.get("status") or "").lower()

        if state in {"succeeded", "completed", "done", "success"}:
            return CapabilityResult(status="completed", provider=self.name, data=data_obj)
        if state in {"failed", "error", "cancelled", "rejected"}:
            raise NonRetryableTransportError(
                f"{self.name}: async operation {external_task_id} ended in state '{state}'"
            )
        return None


def build_providers() -> list[BaseProvider]:
    return [JimengAudioProvider()]
