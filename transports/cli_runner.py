from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from kernel.models import CapabilityRequest, CapabilityResult
from transports.base import (
    BaseProvider,
    NonRetryableTransportError,
    RetryableTransportError,
)


def _safe_executable(path: str | None) -> bool:
    """True when `path` is an executable file. `Path.is_file()` is OSError-guarded for sandboxes."""
    if not path or not str(path).strip():
        return False
    try:
        candidate = Path(path).expanduser()
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def _home_dir() -> Path | None:
    try:
        return Path.home()
    except OSError:
        return None


def resolve_cli_binary(binary: str) -> str:
    """Resolve a CLI binary across PATH and standard macOS user/homebrew bin directories."""
    if os.path.sep in binary:
        return binary
    home = _home_dir()
    if binary == "codex":
        preferred = [
            os.environ.get("FVIDEO_CODEX_BIN"),
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
        ]
        for p in preferred:
            if _safe_executable(p):
                return str(Path(p).expanduser())
    if binary == "grok":
        # Official Grok Build CLI only. Never inspect ~/.grok credential files.
        preferred = [os.environ.get("FVIDEO_GROK_BIN")]
        if home is not None:
            preferred.extend(
                [
                    str(home / ".grok" / "bin" / "grok"),
                    str(home / ".local" / "bin" / "grok"),
                ]
            )
        for p in preferred:
            if _safe_executable(p):
                return str(Path(p).expanduser())
    found = shutil.which(binary)
    if found:
        return found
    candidates = [
        Path("/opt/homebrew/bin") / binary,
        Path("/usr/local/bin") / binary,
    ]
    if home is not None:
        candidates.insert(0, home / ".local" / "bin" / binary)
    for candidate in candidates:
        if _safe_executable(str(candidate)):
            return str(candidate)
    return binary


def _render_messages_to_prompt(payload: dict[str, Any]) -> str:
    """Compile CanonicalMessage/OpenAI-style message lists into a single CLI prompt when needed."""
    raw_prompt = payload.get("prompt")
    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        parts: list[str] = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "user").upper()
            content = str(msg.get("content") or "").strip()
            if content:
                parts.append(f"[{role}]\n{content}")
        if raw_prompt and str(raw_prompt).strip() and str(raw_prompt).strip() not in parts[-1]:
            parts.append(f"[USER]\n{str(raw_prompt).strip()}")
        if parts:
            return "\n\n".join(parts)
    return str(raw_prompt or "")


@dataclass(frozen=True)
class CliRawOutput:
    exit_code: int
    stdout: str
    stderr: str
    output_file_content: str | None = None


CliParserHook = Callable[[CliRawOutput, CapabilityRequest], dict[str, Any]]


def parse_agy_print_output(raw: CliRawOutput, _req: CapabilityRequest) -> dict[str, Any]:
    """
    Defensive parser hook for headless `agy -p --output-format json --json-schema ...`:
    1. exit_code == 0
    2. denied_actions == [] (non-empty means sandbox/permission violation -> NonRetryable)
    3. structured_output is non-null dict
    """
    if raw.exit_code != 0:
        raise RetryableTransportError(
            f"agy CLI exited with code {raw.exit_code}: {raw.stderr.strip()[:300]}"
        )
    try:
        envelope = json.loads(raw.stdout)
    except json.JSONDecodeError as exc:
        raise RetryableTransportError(f"agy CLI returned invalid JSON: {raw.stdout[:300]}") from exc

    denied = envelope.get("denied_actions")
    if isinstance(denied, list) and len(denied) > 0:
        raise NonRetryableTransportError(f"agy CLI denied_actions non-empty: {denied}")

    status = str(envelope.get("status") or "").upper()
    err_msg = str(envelope.get("error") or "").strip()
    if status == "ERROR" or err_msg:
        lower_err = err_msg.lower()
        if any(tok in lower_err for tok in ("auth", "login", "credential", "permission", "empty prompt")):
            raise NonRetryableTransportError(f"agy CLI error: {err_msg or status}")
        raise RetryableTransportError(f"agy CLI returned error status ({status}): {err_msg}")

    structured = envelope.get("structured_output")
    if structured is None or (isinstance(structured, dict) and len(structured) == 0):
        raise RetryableTransportError("agy CLI returned empty structured_output")

    return structured if isinstance(structured, dict) else {"result": structured}


def parse_codex_exec_output(raw: CliRawOutput, _req: CapabilityRequest) -> dict[str, Any]:
    """
    Defensive parser hook for `codex exec --ephemeral -s read-only -a never -o <file>`:
    Reads deterministic output from `-o` output file first, falling back to stdout.
    """
    if raw.exit_code != 0:
        detail = raw.stderr.strip()
        for line in reversed(detail.splitlines()):
            if line.lower().startswith("error:"):
                detail = line.partition(":")[2].strip() or line
                break
        raise RetryableTransportError(f"codex exec exited with code {raw.exit_code}: {detail[:300]}")
    content = (raw.output_file_content if raw.output_file_content is not None else raw.stdout).strip()
    if not content:
        raise RetryableTransportError("codex exec produced empty output")
    try:
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        return {"content": content}


def parse_json_stdout(raw: CliRawOutput, _req: CapabilityRequest) -> dict[str, Any]:
    if raw.exit_code != 0:
        raise RetryableTransportError(
            f"CLI exited with code {raw.exit_code}: {raw.stderr.strip()[:300]}"
        )
    try:
        parsed = json.loads(raw.stdout)
    except json.JSONDecodeError as exc:
        raise RetryableTransportError(f"CLI stdout is not valid JSON: {raw.stdout[:300]}") from exc
    return parsed if isinstance(parsed, dict) else {"result": parsed}


_GROK_EFFORTS = ("low", "medium", "high", "xhigh")
_GROK_DEFAULT_MAX_TURNS = 8
_GROK_NONRETRY_MARKERS = (
    "unauthorized",
    "not signed in",
    "not authenticated",
    "authentication",
    "login",
    "quota",
    "subscription",
    "prompt is empty",
    "forbidden",
    "cursor-managed",
)
_GROK_ENVELOPE_TYPES = {"result", "error", "system", "assistant"}
_GROK_ENVELOPE_KEYS = {
    "structured_output",
    "structuredOutput",
    "structuredOutputError",
    "is_error",
    "session_id",
    "subtype",
    "duration_ms",
    "modelUsage",
    "denied_actions",
    "permission_denials",
}
_GROK_RESULT_META = {
    "duration_ms",
    "duration_api_ms",
    "num_turns",
    "stop_reason",
    "total_cost_usd",
    "usage",
    "modelUsage",
    "session_id",
    "model",
}
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _clamp_grok_effort(effort: str) -> str:
    """Keep the effort the user picked. max/ultra are not grok flags, so they map to xhigh."""
    eff = (effort or "").strip().lower()
    if eff in _GROK_EFFORTS:
        return eff
    if eff in {"max", "ultra"}:
        return "xhigh"
    return ""


def _grok_turn_limit_hit(raw: CliRawOutput) -> bool:
    blob = f"{raw.stdout}\n{raw.stderr}".lower()
    return any(
        token in blob
        for token in ("max turns", "max_turn_requests", "error_max_turns", "maximum number of turns")
    )


def _grok_research_notes(raw: CliRawOutput) -> str:
    parsed = _extract_json_dict(raw.stdout)
    parts: list[str] = []
    if isinstance(parsed, dict):
        for key in ("text", "result", "thought", "message"):
            val = parsed.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
    if not parts:
        leftover = (raw.stdout or raw.stderr or "").strip()
        if leftover:
            parts.append(leftover)
    return "\n".join(parts)[:8000]


def _set_cli_flag(cmd: list[str], flag: str, value: str) -> list[str]:
    out = list(cmd)
    if flag in out:
        idx = out.index(flag)
        if idx + 1 < len(out):
            out[idx + 1] = value
        else:
            out.append(value)
        return out
    _insert_before_grok_prompt(out, [flag, value])
    return out


def _insert_before_grok_prompt(cmd: list[str], tokens: list[str]) -> None:
    """Keep `-p` / `--prompt-file` last so later flags are not swallowed as the prompt."""
    for flag in ("-p", "--single", "--prompt-file"):
        if flag in cmd:
            idx = cmd.index(flag)
            cmd[idx:idx] = list(tokens)
            return
    cmd.extend(tokens)


def _loads_json_dict(text: str) -> dict[str, Any] | None:
    blob = (text or "").strip()
    if not blob:
        return None
    candidates = [blob]
    match = _FENCE_RE.search(blob)
    if match:
        candidates.append(match.group(1).strip())
    for cand in candidates:
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _extract_json_dict(text: str) -> dict[str, Any] | None:
    direct = _loads_json_dict(text)
    if direct is not None:
        return direct
    stripped = (text or "").strip()
    start = stripped.find("{")
    if start >= 0:
        try:
            parsed, _end = json.JSONDecoder().raw_decode(stripped[start:])
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    for line in reversed([ln.strip() for ln in stripped.splitlines() if ln.strip()]):
        parsed_line = _loads_json_dict(line)
        if parsed_line is not None:
            return parsed_line
    return None


def _grok_nonretryable(text: str) -> bool:
    low = text.lower()
    if any(tok in low for tok in _GROK_NONRETRY_MARKERS):
        return True
    return bool(re.search(r"\b401\b", low) or re.search(r"\b403\b", low))


def _raise_grok_failure(raw: CliRawOutput, detail: str) -> None:
    blob = "\n".join(part for part in (detail, raw.stderr, raw.stdout) if part).strip()
    if _grok_nonretryable(blob):
        raise NonRetryableTransportError(f"grok CLI auth or permanent error: {blob[:400]}")
    raise RetryableTransportError(f"grok CLI transient error: {blob[:400]}")


def _grok_is_envelope(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "") in _GROK_ENVELOPE_TYPES:
        return True
    return bool(_GROK_ENVELOPE_KEYS.intersection(obj.keys()))


def _grok_error_detail(obj: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("message", "error", "structuredOutputError", "subtype"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    errors = obj.get("errors")
    if isinstance(errors, list):
        for item in errors:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict) and item:
                parts.append(json.dumps(item, ensure_ascii=False))
    if obj.get("is_error"):
        parts.append("is_error=true")
    return " ".join(parts)


def _grok_has_failure(obj: dict[str, Any]) -> bool:
    if str(obj.get("type") or "") == "error" or bool(obj.get("is_error")):
        return True
    if str(obj.get("subtype") or "").startswith("error"):
        return True
    err_val = obj.get("error")
    if isinstance(err_val, str) and err_val.strip():
        return True
    if isinstance(err_val, dict) and err_val:
        return True
    errors = obj.get("errors")
    return isinstance(errors, list) and len(errors) > 0


def _grok_structured(obj: dict[str, Any]) -> Any:
    if "structured_output" in obj:
        return obj.get("structured_output")
    if "structuredOutput" in obj:
        return obj.get("structuredOutput")
    return None


def _grok_text_from_envelope(obj: dict[str, Any]) -> str:
    for key in ("result", "content", "text", "output", "response"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    message = obj.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            chunks: list[str] = []
            for block in content:
                if isinstance(block, str) and block.strip():
                    chunks.append(block.strip())
                elif isinstance(block, dict) and str(block.get("type") or "") == "text":
                    text = str(block.get("text") or "").strip()
                    if text:
                        chunks.append(text)
            if chunks:
                return "\n".join(chunks)
    return ""


def parse_grok_print_output(raw: CliRawOutput, req: CapabilityRequest) -> dict[str, Any]:
    """
    Defensive parser for headless `grok -p --output-format json`.

    Live unauthenticated shape (grok 1.0.104 / c886b8920efa, exit 1):
    stdout `{"type":"error","message":"Not signed in..."}`.
    Logged-in success still needs a live check; the same binary's docs put a
    schema answer in `structured_output` (and `structuredOutput`) and free text in `result`.
    Markdown fences around JSON are accepted. Auth / quota / 401 / 403 are not retried.
    """
    parsed = _extract_json_dict(raw.stdout)
    if raw.exit_code != 0:
        detail = _grok_error_detail(parsed) if isinstance(parsed, dict) else ""
        if not detail:
            detail = (raw.stderr or raw.stdout or f"exit {raw.exit_code}").strip()
        _raise_grok_failure(raw, detail)

    if not isinstance(parsed, dict):
        text = (raw.stdout or "").strip()
        if req.output_schema:
            raise RetryableTransportError(f"grok CLI did not return a JSON object: {text[:300]}")
        return {"content": text}

    if not _grok_is_envelope(parsed):
        return parsed

    denied = parsed.get("denied_actions")
    if not (isinstance(denied, list) and denied):
        denied = parsed.get("permission_denials")
    if isinstance(denied, list) and denied:
        raise NonRetryableTransportError(f"grok CLI denied actions: {denied}")

    if _grok_has_failure(parsed):
        _raise_grok_failure(raw, _grok_error_detail(parsed) or "grok error")

    structured = _grok_structured(parsed)
    if isinstance(structured, dict) and structured:
        return structured
    if isinstance(structured, str) and structured.strip():
        inner = _loads_json_dict(structured)
        if isinstance(inner, dict):
            return inner

    result_val = parsed.get("result")
    if isinstance(result_val, dict) and result_val and not set(result_val).issubset(_GROK_RESULT_META):
        return result_val

    text = _grok_text_from_envelope(parsed)
    if text:
        inner = _loads_json_dict(text)
        if isinstance(inner, dict):
            return inner
        if req.output_schema:
            raise RetryableTransportError(f"grok CLI text was not a JSON object: {text[:300]}")
        return {"content": text}

    if req.output_schema:
        raise RetryableTransportError("grok CLI returned no structured_output")
    return {"content": ""}


BUILTIN_PARSERS: dict[str, CliParserHook] = {
    "agy_print": parse_agy_print_output,
    "codex_exec": parse_codex_exec_output,
    "grok_print": parse_grok_print_output,
    "json_stdout": parse_json_stdout,
}


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Force-kill the entire POSIX process group so child/grandchild processes never become zombies."""
    if proc.returncode is not None:
        return
    try:
        if hasattr(os, "killpg") and proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass


class CliSubprocessProvider(BaseProvider):
    """
    Subprocess & Remote Edge CLI runner:
    - Supports passing long prompts/JSON via stdin (`stdin_field`) to avoid ARG_MAX truncation.
    - Spawns isolated process groups (`start_new_session=True`) and SIGKILLs the entire group on timeout.
    - Built-in parser hooks (`agy_print`, `codex_exec`, `grok_print`, `json_stdout`, or custom callable).
    - Supports `mode="edge"` forwarding to an authenticated Edge Agent endpoint.
    """

    def __init__(
        self,
        name: str,
        *,
        command: list[str],
        parser: Literal["agy_print", "codex_exec", "grok_print", "json_stdout"] | CliParserHook = "json_stdout",
        stdin_field: str | None = "prompt",
        use_output_file: bool = False,
        timeout_sec: float = 180.0,
        cwd: str | Path | None = None,
        env_passthrough: list[str] | None = None,
        mode: Literal["local", "edge"] = "local",
        edge_url: str | None = None,
        edge_token_env: str = "EDGE_AUTH_TOKEN",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = name
        self.command = list(command)
        self.parser_name = parser if isinstance(parser, str) else "custom"
        self.parser_fn: CliParserHook = BUILTIN_PARSERS[parser] if isinstance(parser, str) else parser
        self.stdin_field = stdin_field
        self.use_output_file = use_output_file
        self.timeout_sec = timeout_sec
        self.cwd = str(cwd) if cwd else None
        self.env_passthrough = env_passthrough
        self.mode = mode
        self.edge_url = edge_url
        self.edge_token_env = edge_token_env
        self._http_client = http_client

    @classmethod
    def for_agy_print(
        cls,
        name: str = "cli.agy",
        *,
        binary: str = "agy",
        model: str = "gemini-4-neon-medium",
        timeout_sec: float = 300.0,
    ) -> CliSubprocessProvider:
        return cls(
            name=name,
            command=[
                resolve_cli_binary(binary),
                "-p",
                "{prompt}",
                "--model",
                model,
                "--output-format",
                "json",
                "--json-schema",
                "{schema_file}",
                "--print-timeout",
                f"{int(timeout_sec)}s",
                "--disable-slash-commands",
            ],
            parser="agy_print",
            stdin_field=None,
            timeout_sec=timeout_sec,
        )

    @classmethod
    def for_codex_exec(
        cls,
        name: str = "cli.codex",
        *,
        binary: str = "codex",
        model: str | None = None,
        reasoning_effort: str | None = None,
        ignore_user_config: bool = True,
        timeout_sec: float = 300.0,
    ) -> CliSubprocessProvider:
        cmd = [
            resolve_cli_binary(binary),
            "-a",
            "never",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
        ]
        if ignore_user_config:
            cmd.append("--ignore-user-config")
        # ChatGPT.app's current Codex CLI defaults a thread to human approval.
        # `exec` then rejects the run. This override stays inside the command
        # and does not change the user's ~/.codex/config.toml. `-s read-only` stays.
        cmd.extend(["--config", 'approvals_reviewer="auto_review"'])
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
        cmd.extend(
            [
                "-s",
                "read-only",
                "--output-schema",
                "{schema_file}",
                "-o",
                "{output_file}",
                "-",
            ]
        )
        return cls(
            name=name,
            command=cmd,
            parser="codex_exec",
            stdin_field="prompt",
            use_output_file=True,
            timeout_sec=timeout_sec,
        )

    @classmethod
    def for_grok_print(
        cls,
        name: str = "grok.build",
        *,
        binary: str = "grok",
        model: str | None = None,
        timeout_sec: float = 360.0,
        max_turns: int = _GROK_DEFAULT_MAX_TURNS,
    ) -> CliSubprocessProvider:
        """
        Official `grok` headless print preset.

        Flags verified on grok 1.0.104 (c886b8920efa): there is no `--no-auto-update`.
        `-p` with no prompt argument reads stdin (empty stdin fails fast with
        `prompt is empty`). Do not pass `--json-schema`: a signed-in Cursor-managed
        session rejects it (`outputSchema does not apply to Cursor-managed inference`).
        When `output_schema` is set, the schema is appended to the prompt instead.
        Lookups are allowed. `--max-turns` is the research budget (default 8). If that
        budget ends before a final answer, one last no-tool call asks for the JSON.
        Do not pass `--always-approve`. The selected reasoning effort, including xhigh, is kept.
        """
        turns = max(2, int(max_turns))
        cmd = [
            resolve_cli_binary(binary),
            "--output-format",
            "json",
            "--max-turns",
            str(turns),
            "--no-memory",
            "--no-subagents",
            "--no-plan",
            "--disable-web-search",
            "--permission-mode",
            "dontAsk",
            "--rules",
            (
                "You may read references and use tools to look things up. "
                "Before the turn budget ends, output the final answer in the requested format. "
                "Do not stop after research."
            ),
        ]
        if model:
            cmd.extend(["-m", model])
        cmd.append("-p")
        return cls(
            name=name,
            command=cmd,
            parser="grok_print",
            stdin_field="prompt",
            use_output_file=False,
            timeout_sec=timeout_sec,
        )

    def _build_env(self) -> dict[str, str]:
        if self.env_passthrough is None:
            return dict(os.environ)
        base_keys = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER", *self.env_passthrough}
        return {k: v for k, v in os.environ.items() if k in base_keys}

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if self.mode == "edge":
            return await self._invoke_edge(req)
        return await self._invoke_local(req)

    def _runtime_override_for_this_provider(self, req: CapabilityRequest) -> bool:
        """UI model/effort belongs to the selected provider. Fallbacks keep their own model."""
        preferred = str(req.preferred_provider or "").strip()
        return not preferred or preferred == self.name

    def _apply_runtime_overrides(self, cmd: list[str], req: CapabilityRequest) -> list[str]:
        """Support optional per-request model / reasoning_effort overrides for Codex, AGY, and Grok."""
        out = list(cmd)
        if not self._runtime_override_for_this_provider(req):
            return out
        override_model = str(req.payload.get("model") or "").strip()
        override_effort = str(req.payload.get("reasoning_effort") or "").strip().lower()

        if self.parser_name == "agy_print":
            if req.payload.get("read_only_media") and "--mode" not in out:
                out[1:1] = ["--mode", "plan"]
            if override_model:
                if "--model" in out:
                    idx = out.index("--model")
                    if idx + 1 < len(out):
                        out[idx + 1] = override_model
                else:
                    out.extend(["--model", override_model])

        if self.parser_name == "codex_exec":
            if req.payload.get("image_inputs"):
                images = req.payload["image_inputs"]
                if not isinstance(images, list) or not all(
                    isinstance(p, str) and p in req.input_files and Path(p).suffix.lower() in {".jpg", ".jpeg", ".png"}
                    and Path(p).is_file() for p in images
                ):
                    raise NonRetryableTransportError("输入的参考图片无效")
                # Keep the stdin marker last. An option after --image terminates its file list.
                idx = out.index("exec") + 1
                out[idx:idx] = [v for p in images for v in ("--image", str(Path(p).resolve()))]
            if override_model:
                if "-m" in out:
                    idx = out.index("-m")
                    if idx + 1 < len(out):
                        out[idx + 1] = override_model
                elif "exec" in out:
                    idx = out.index("exec") + 1
                    out[idx:idx] = ["-m", override_model]
            if override_effort:
                cfg_val = f'model_reasoning_effort="{override_effort}"'
                replaced_cfg = False
                for i in range(len(out) - 1):
                    if out[i] == "-c" and out[i + 1].startswith("model_reasoning_effort="):
                        out[i + 1] = cfg_val
                        replaced_cfg = True
                        break
                if not replaced_cfg and "exec" in out:
                    idx = out.index("exec") + 1
                    out[idx:idx] = ["-c", cfg_val]

        if self.parser_name == "grok_print":
            if override_model:
                if "-m" in out:
                    idx = out.index("-m")
                    if idx + 1 < len(out):
                        out[idx + 1] = override_model
                elif "--model" in out:
                    idx = out.index("--model")
                    if idx + 1 < len(out):
                        out[idx + 1] = override_model
                else:
                    _insert_before_grok_prompt(out, ["-m", override_model])
            clamped_effort = _clamp_grok_effort(override_effort)
            if clamped_effort:
                replaced_effort = False
                for flag in ("--reasoning-effort", "--effort"):
                    if flag in out:
                        idx = out.index(flag)
                        if idx + 1 < len(out):
                            out[idx + 1] = clamped_effort
                            replaced_effort = True
                            break
                if not replaced_effort:
                    _insert_before_grok_prompt(out, ["--reasoning-effort", clamped_effort])
        return out

    async def _invoke_local(self, req: CapabilityRequest) -> CapabilityResult:
        timeout = float(req.timeout_sec or self.timeout_sec)
        schema_json = json.dumps(req.output_schema or {"type": "object"}, ensure_ascii=False)
        rendered_prompt = _render_messages_to_prompt(req.payload)
        if self.parser_name == "grok_print" and req.output_schema:
            # Cursor-managed `grok login` cannot honor `--json-schema`. Ask for the
            # object in the prompt; `kernel/guard.py` still validates the result.
            rendered_prompt = (
                f"{rendered_prompt}\n\n[STRICT OUTPUT REQUIREMENT]\n"
                "Output ONLY one valid JSON object matching this JSON Schema "
                "(no markdown fences, no commentary):\n"
                f"{schema_json}"
            )
        if self.parser_name == "grok_print" and req.payload.get("_grok_final_pass"):
            notes = str(req.payload.get("_grok_research_notes") or "").strip()
            rendered_prompt = (
                f"{rendered_prompt}\n\n[FINAL ANSWER ONLY]\n"
                "Do not use tools. Write the final answer now from the research notes below.\n"
                f"{notes}"
            )

        stdin_bytes: bytes | None = None
        if self.stdin_field == "__json__":
            stdin_bytes = json.dumps(req.payload, ensure_ascii=False).encode("utf-8")
        elif self.stdin_field:
            if self.stdin_field == "prompt" and rendered_prompt:
                stdin_bytes = rendered_prompt.encode("utf-8")
            elif self.stdin_field in req.payload:
                val = req.payload[self.stdin_field]
                stdin_bytes = (val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)).encode("utf-8")

        tmp_output_path: Path | None = None
        if self.use_output_file or any("{output_file}" in part for part in self.command):
            fd, tmp_name = tempfile.mkstemp(prefix="agent_cli_out_", suffix=".txt")
            os.close(fd)
            tmp_output_path = Path(tmp_name)

        tmp_schema_path: Path | None = None
        if any("{schema_file}" in part for part in self.command):
            sfd, tmp_sname = tempfile.mkstemp(prefix="agent_cli_schema_", suffix=".json")
            os.close(sfd)
            tmp_schema_path = Path(tmp_sname)
            tmp_schema_path.write_text(schema_json, encoding="utf-8")

        tmp_clean_cwd: Path | None = None
        effective_cwd = self.cwd
        isolate_cwd = self.parser_name in {"agy_print", "codex_exec", "grok_print"} and (
            not req.input_files or bool(req.payload.get("image_inputs"))
        )
        if effective_cwd is None and isolate_cwd:
            # Pure-text structured generation: run in an empty scratch dir so `agy`/`codex`/`grok`
            # never ingest tens of KB of repo GEMINI.md/AGENTS.md architecture docs.
            tmp_clean_cwd = Path(tempfile.mkdtemp(prefix="agent_cli_cwd_"))
            effective_cwd = str(tmp_clean_cwd)

        try:
            raw: CliRawOutput | None = None
            base_cmd = self._apply_runtime_overrides(self.command, req)
            rendered_cmd: list[str] = []
            for idx, token in enumerate(base_cmd):
                if idx == 0:
                    token = resolve_cli_binary(token)
                replaced = token.replace("{schema_json}", schema_json)
                if tmp_output_path is not None:
                    replaced = replaced.replace("{output_file}", str(tmp_output_path))
                if tmp_schema_path is not None:
                    replaced = replaced.replace("{schema_file}", str(tmp_schema_path))
                if "{prompt}" in replaced:
                    replaced = replaced.replace("{prompt}", rendered_prompt)
                rendered_cmd.append(replaced)

            if self.parser_name == "grok_print" and "--json-schema" in rendered_cmd:
                stripped: list[str] = []
                skip_value = False
                for token in rendered_cmd:
                    if skip_value:
                        skip_value = False
                        continue
                    if token == "--json-schema":
                        skip_value = True
                        continue
                    stripped.append(token)
                rendered_cmd = stripped

            if self.parser_name == "grok_print" and req.payload.get("_grok_final_pass"):
                rendered_cmd = _set_cli_flag(rendered_cmd, "--max-turns", "1")
                rendered_cmd = _set_cli_flag(rendered_cmd, "--tools", "")
            elif self.parser_name == "grok_print" and req.payload.get("grok_max_turns"):
                # Director chat answers directly. Copy generation keeps the registry turn budget.
                rendered_cmd = _set_cli_flag(rendered_cmd, "--max-turns", str(int(req.payload["grok_max_turns"])))
                rendered_cmd = _set_cli_flag(
                    rendered_cmd,
                    "--rules",
                    "Answer the user directly in this turn. Do not look things up unless they explicitly ask.",
                )

            proc = await asyncio.create_subprocess_exec(
                *rendered_cmd,
                stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=effective_cwd,
                env=self._build_env(),
                start_new_session=True,
            )

            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(input=stdin_bytes),
                    timeout=timeout,
                )
            except TimeoutError as exc:
                _kill_process_tree(proc)
                await proc.communicate()
                raise RetryableTransportError(
                    f"{self.name}: CLI process timed out after {timeout}s and process group was killed"
                ) from exc
            except asyncio.CancelledError:
                _kill_process_tree(proc)
                await proc.communicate()
                raise

            out_file_text: str | None = None
            if tmp_output_path is not None and tmp_output_path.exists():
                out_file_text = tmp_output_path.read_text(encoding="utf-8", errors="replace")

            raw = CliRawOutput(
                exit_code=proc.returncode if proc.returncode is not None else -1,
                stdout=stdout_b.decode("utf-8", errors="replace"),
                stderr=stderr_b.decode("utf-8", errors="replace"),
                output_file_content=out_file_text,
            )
            parsed_data = self.parser_fn(raw, req)
            return CapabilityResult(status="completed", provider=self.name, data=parsed_data)
        except RetryableTransportError:
            if (
                raw is not None
                and self.parser_name == "grok_print"
                and not req.payload.get("_grok_final_pass")
                and _grok_turn_limit_hit(raw)
            ):
                final_payload = dict(req.payload)
                final_payload["_grok_final_pass"] = True
                final_payload["_grok_research_notes"] = _grok_research_notes(raw)
                return await self._invoke_local(req.model_copy(update={"payload": final_payload}))
            raise
        finally:
            if tmp_output_path is not None and tmp_output_path.exists():
                tmp_output_path.unlink(missing_ok=True)
            if tmp_schema_path is not None and tmp_schema_path.exists():
                tmp_schema_path.unlink(missing_ok=True)
            if tmp_clean_cwd is not None and tmp_clean_cwd.exists():
                shutil.rmtree(tmp_clean_cwd, ignore_errors=True)

    async def _invoke_edge(self, req: CapabilityRequest) -> CapabilityResult:
        if not self.edge_url:
            raise NonRetryableTransportError(f"{self.name}: edge_url is required when mode='edge'")
        token = os.environ.get(self.edge_token_env, "").strip()
        if not token:
            raise NonRetryableTransportError(
                f"{self.name}: environment variable {self.edge_token_env} is not set",
                status_code=401,
            )
        timeout = float(req.timeout_sec or self.timeout_sec)
        client = self._http_client or httpx.AsyncClient(timeout=httpx.Timeout(timeout))
        try:
            resp = await client.post(
                f"{self.edge_url.rstrip('/')}/api/v1/edge/execute",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "provider_name": self.name,
                    "command": self.command,
                    "parser": self.parser_name if self.parser_name in BUILTIN_PARSERS else "json_stdout",
                    "stdin_field": self.stdin_field,
                    "use_output_file": self.use_output_file,
                    "request": req.model_dump(mode="json"),
                },
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise RetryableTransportError(f"{self.name}: edge worker timed out ({exc})") from exc
        except httpx.RequestError as exc:
            raise RetryableTransportError(f"{self.name}: edge worker unreachable ({exc})") from exc
        finally:
            if self._http_client is None:
                await client.aclose()

        if resp.status_code in {401, 403, 400, 422}:
            raise NonRetryableTransportError(
                f"{self.name}: edge worker rejected HTTP {resp.status_code}: {resp.text[:300]}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 500 or resp.status_code == 429:
            raise RetryableTransportError(
                f"{self.name}: edge worker transient HTTP {resp.status_code}: {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return CapabilityResult.model_validate(resp.json())
