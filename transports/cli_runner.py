from __future__ import annotations

import asyncio
import json
import os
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


def resolve_cli_binary(binary: str) -> str:
    """Resolve a CLI binary across PATH and standard macOS user/homebrew bin directories."""
    if os.path.sep in binary:
        return binary
    if binary == "codex":
        preferred = [
            os.environ.get("FVIDEO_CODEX_BIN"),
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
        ]
        for p in preferred:
            if p and Path(p).is_file() and os.access(p, os.X_OK):
                return p
    found = shutil.which(binary)
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / binary,
        Path("/opt/homebrew/bin") / binary,
        Path("/usr/local/bin") / binary,
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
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
        raise RetryableTransportError(
            f"codex exec exited with code {raw.exit_code}: {raw.stderr.strip()[:300]}"
        )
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


BUILTIN_PARSERS: dict[str, CliParserHook] = {
    "agy_print": parse_agy_print_output,
    "codex_exec": parse_codex_exec_output,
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
    - Built-in parser hooks (`agy_print`, `codex_exec`, `json_stdout`, or custom callable).
    - Supports `mode="edge"` forwarding to an authenticated Edge Agent endpoint.
    """

    def __init__(
        self,
        name: str,
        *,
        command: list[str],
        parser: Literal["agy_print", "codex_exec", "json_stdout"] | CliParserHook = "json_stdout",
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

    def _build_env(self) -> dict[str, str]:
        if self.env_passthrough is None:
            return dict(os.environ)
        base_keys = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER", *self.env_passthrough}
        return {k: v for k, v in os.environ.items() if k in base_keys}

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        if self.mode == "edge":
            return await self._invoke_edge(req)
        return await self._invoke_local(req)

    def _apply_runtime_overrides(self, cmd: list[str], req: CapabilityRequest) -> list[str]:
        """Support optional per-request model / reasoning_effort overrides for Codex and AG CLI."""
        out = list(cmd)
        override_model = str(req.payload.get("model") or "").strip()
        override_effort = str(req.payload.get("reasoning_effort") or "").strip().lower()

        if self.parser_name == "agy_print" and override_model:
            if "--model" in out:
                idx = out.index("--model")
                if idx + 1 < len(out):
                    out[idx + 1] = override_model
            else:
                out.extend(["--model", override_model])

        if self.parser_name == "codex_exec":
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
        return out

    async def _invoke_local(self, req: CapabilityRequest) -> CapabilityResult:
        timeout = float(req.timeout_sec or self.timeout_sec)
        schema_json = json.dumps(req.output_schema or {"type": "object"}, ensure_ascii=False)
        rendered_prompt = _render_messages_to_prompt(req.payload)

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
        if effective_cwd is None and self.parser_name in {"agy_print", "codex_exec"} and not req.input_files:
            # Pure-text structured generation: run in an empty scratch dir so `agy`/`codex`
            # never ingest tens of KB of repo GEMINI.md/AGENTS.md architecture docs.
            tmp_clean_cwd = Path(tempfile.mkdtemp(prefix="agent_cli_cwd_"))
            effective_cwd = str(tmp_clean_cwd)

        try:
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
