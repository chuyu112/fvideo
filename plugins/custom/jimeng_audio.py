from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import Awaitable, Callable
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

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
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
