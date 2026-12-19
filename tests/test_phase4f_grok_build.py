"""Phase 4F: official Grok Build CLI (`grok`) headless provider and Studio wiring."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom.grok_auth import check_grok_auth, run_grok_login
from server.app import create_control_plane_app
from transports.base import NonRetryableTransportError, RetryableTransportError
from transports.cli_runner import (
    CliRawOutput,
    CliSubprocessProvider,
    parse_grok_print_output,
    resolve_cli_binary,
)
from workflows.shihuaji_assets import list_llm_models, resolve_llm_route

_LIVE_UNAUTH = (
    '{"type":"error","message":"Not signed in. To authenticate without a browser, run:\\n  '
    'grok login --device-code\\n\\nAlternatively, set the XAI_API_KEY environment variable '
    'or run `grok login` on a machine with a browser."}'
)


def _req(**payload: object) -> CapabilityRequest:
    schema = payload.pop("output_schema", None)
    files = payload.pop("input_files", None)
    return CapabilityRequest(
        capability=CapabilityType.LLM_STRUCTURED,
        run_id="p4f",
        node_name="grok",
        payload=dict(payload),
        output_schema=schema if isinstance(schema, dict) else None,
        input_files=list(files) if isinstance(files, list) else [],
    )


def _write_exec(path: Path, script: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_resolve_cli_binary_grok_prefers_env_then_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_bin = _write_exec(tmp_path / "from-env" / "grok", "#!/bin/sh\n")
    monkeypatch.setenv("FVIDEO_GROK_BIN", str(env_bin))
    assert resolve_cli_binary("grok") == str(env_bin)

    monkeypatch.delenv("FVIDEO_GROK_BIN", raising=False)
    home = tmp_path / "home-grok"
    canonical = _write_exec(home / ".grok" / "bin" / "grok", "#!/bin/sh\n")
    local = _write_exec(home / ".local" / "bin" / "grok", "#!/bin/sh\n")
    monkeypatch.setattr("transports.cli_runner._home_dir", lambda: home)
    assert resolve_cli_binary("grok") == str(canonical)

    canonical.unlink()
    assert resolve_cli_binary("grok") == str(local)


def test_parse_grok_print_json_fence_envelope_and_errors() -> None:
    plain = parse_grok_print_output(
        CliRawOutput(exit_code=0, stdout='{"ok": true, "echo": "plain"}', stderr=""),
        _req(),
    )
    assert plain == {"ok": True, "echo": "plain"}

    fenced = parse_grok_print_output(
        CliRawOutput(
            exit_code=0,
            stdout='note\n```json\n{"ok": true, "echo": "fenced"}\n```\n',
            stderr="",
        ),
        _req(),
    )
    assert fenced == {"ok": True, "echo": "fenced"}

    enveloped = parse_grok_print_output(
        CliRawOutput(
            exit_code=0,
            stdout=json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": "ignored",
                    "structured_output": {"ok": True, "n": 1},
                }
            ),
            stderr="",
        ),
        _req(output_schema={"type": "object"}),
    )
    assert enveloped == {"ok": True, "n": 1}

    fenced_result = parse_grok_print_output(
        CliRawOutput(
            exit_code=0,
            stdout=json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": '```json\n{"ok": true, "echo": "inner"}\n```',
                }
            ),
            stderr="",
        ),
        _req(),
    )
    assert fenced_result == {"ok": True, "echo": "inner"}

    with pytest.raises(NonRetryableTransportError, match="Not signed in"):
        parse_grok_print_output(
            CliRawOutput(exit_code=1, stdout=_LIVE_UNAUTH, stderr="Error: Not signed in"),
            _req(),
        )

    with pytest.raises(NonRetryableTransportError, match="quota"):
        parse_grok_print_output(
            CliRawOutput(exit_code=1, stdout="", stderr="subscription quota exceeded"),
            _req(),
        )

    with pytest.raises(NonRetryableTransportError, match="401"):
        parse_grok_print_output(
            CliRawOutput(exit_code=1, stdout='{"type":"error","message":"HTTP 401 unauthorized"}', stderr=""),
            _req(),
        )

    with pytest.raises(NonRetryableTransportError, match="Cursor-managed"):
        parse_grok_print_output(
            CliRawOutput(
                exit_code=1,
                stdout=json.dumps(
                    {
                        "type": "error",
                        "message": (
                            "outputSchema (--json-schema) does not apply to Cursor-managed inference, "
                            "which cannot hold a reply to a JSON Schema"
                        ),
                        "cwd": "/Users/Admin",
                    }
                ),
                stderr="Error: outputSchema (--json-schema) does not apply to Cursor-managed inference",
            ),
            _req(output_schema={"type": "object"}),
        )

    with pytest.raises(NonRetryableTransportError, match="prompt is empty"):
        parse_grok_print_output(
            CliRawOutput(exit_code=1, stdout="", stderr="grok: -p -: prompt is empty"),
            _req(),
        )

    with pytest.raises(RetryableTransportError, match="429"):
        parse_grok_print_output(
            CliRawOutput(exit_code=1, stdout="", stderr="429 rate limit"),
            _req(),
        )

    with pytest.raises(RetryableTransportError, match="JSON object"):
        parse_grok_print_output(
            CliRawOutput(exit_code=0, stdout="sure, here you go", stderr=""),
            _req(output_schema={"type": "object"}),
        )

    with pytest.raises(RetryableTransportError, match="schema mismatch"):
        parse_grok_print_output(
            CliRawOutput(
                exit_code=0,
                stdout=json.dumps(
                    {
                        "type": "result",
                        "subtype": "error_max_structured_output_retries",
                        "is_error": True,
                        "errors": ["schema mismatch"],
                        "structured_output": None,
                    }
                ),
                stderr="",
            ),
            _req(output_schema={"type": "object"}),
        )

    # Signed-in Cursor-managed success (Mac mini, grok-4.6, no --json-schema).
    # `result` and `text` are JSON strings. Trailing "Finishing session…" is ignored.
    live_stdout = json.dumps(
        {
            "text": '{"ok": true}',
            "stopReason": "end_turn",
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": '{"ok": true}',
            "session_id": "bd44508e-1591-499e-bbf8-44ba396a8f68",
        },
        indent=2,
    )
    live = parse_grok_print_output(
        CliRawOutput(
            exit_code=0,
            stdout=live_stdout + "\nFinishing session…\n",
            stderr="Finishing session…",
        ),
        _req(output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}),
    )
    assert live == {"ok": True}

    with pytest.raises(NonRetryableTransportError, match="denied"):
        parse_grok_print_output(
            CliRawOutput(
                exit_code=0,
                stdout=json.dumps({"type": "result", "denied_actions": ["bash"], "structured_output": {"ok": True}}),
                stderr="",
            ),
            _req(),
        )


def _fake_grok_py() -> str:
    return """
import json, os, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
if prompt.startswith("AUTH"):
    print(json.dumps({"type": "error", "message": "Not signed in. run grok login"}))
    raise SystemExit(1)
if prompt.startswith("RATE"):
    print("429 rate limit", file=sys.stderr)
    raise SystemExit(1)
if prompt.startswith("BAD"):
    print("not-json")
    raise SystemExit(0)
model = args[args.index("-m") + 1] if "-m" in args else ""
schema_type = ""
if "--json-schema" in args:
    schema_type = json.loads(args[args.index("--json-schema") + 1]).get("type", "")
print(json.dumps({
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "structured_output": {
        "ok": True,
        "echo": prompt,
        "model": model,
        "schema_type": schema_type,
        "saw_schema": "--json-schema" in args,
        "effort": args[args.index("--reasoning-effort") + 1] if "--reasoning-effort" in args else "",
        "cwd": os.getcwd(),
        "cwd_entries": sorted(os.listdir(os.getcwd())),
        "p_is_last": args[-1] in {"-p", "--single"},
        "no_auto_update": "--no-auto-update" in args,
        "always_approve": "--always-approve" in args,
    },
}))
"""


async def test_grok_print_runtime_model_schema_and_clean_cwd(tmp_path: Path) -> None:
    fake = tmp_path / "fake_grok.py"
    fake.write_text(_fake_grok_py(), encoding="utf-8")
    preset = CliSubprocessProvider.for_grok_print(name="grok.build", binary="grok", model="grok-4.6")
    assert preset.command[-1] == "-p"
    assert preset.stdin_field == "prompt"
    assert "--output-format" in preset.command
    assert preset.command[preset.command.index("--output-format") + 1] == "json"
    assert "--no-auto-update" not in preset.command
    assert "--always-approve" not in preset.command
    assert "--permission-mode" in preset.command
    assert preset.command[preset.command.index("--permission-mode") + 1] == "dontAsk"
    assert preset.command[preset.command.index("--max-turns") + 1] == "8"
    assert "--tools" not in preset.command
    assert "look things up" in preset.command[preset.command.index("--rules") + 1]

    runner = CliSubprocessProvider(
        name="grok.mock",
        command=[sys.executable, str(fake), *preset.command[1:]],
        parser="grok_print",
        stdin_field="prompt",
        timeout_sec=30.0,
    )
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    res = await runner.invoke(
        _req(
            prompt="ping-grok",
            model="grok-4.7",
            reasoning_effort="high",
            output_schema=schema,
        )
    )
    data = res.data
    assert data["ok"] is True
    assert data["echo"].startswith("ping-grok")
    assert "STRICT OUTPUT REQUIREMENT" in data["echo"]
    assert '"type": "object"' in data["echo"]
    assert data["model"] == "grok-4.7"
    assert data["effort"] == "high"
    assert data["saw_schema"] is False
    assert data["schema_type"] == ""
    assert data["p_is_last"] is True
    assert data["no_auto_update"] is False
    assert data["always_approve"] is False
    assert data["cwd_entries"] == []
    assert "agent_cli_cwd_" in data["cwd"]

    chat = await runner.invoke(_req(prompt="hello-chat"))
    assert chat.data["saw_schema"] is False
    assert chat.data["echo"] == "hello-chat"
    assert "STRICT OUTPUT REQUIREMENT" not in chat.data["echo"]

    rooted = await runner.invoke(_req(prompt="with-files", input_files=[str(fake)]))
    assert "agent_cli_cwd_" not in rooted.data["cwd"]

    with pytest.raises(NonRetryableTransportError, match="Not signed in"):
        await runner.invoke(_req(prompt="AUTH please"))
    with pytest.raises(RetryableTransportError, match="429"):
        await runner.invoke(_req(prompt="RATE please"))
    with pytest.raises(RetryableTransportError, match="JSON object"):
        await runner.invoke(_req(prompt="BAD please", output_schema={"type": "object"}))


def test_resolve_llm_route_and_catalog_keep_cloud_grok_distinct() -> None:
    prov, slug, eff, label = resolve_llm_route("grok:grok-4.7", "high")
    assert prov == "grok.build"
    assert slug == "grok-4.7"
    assert eff == "high"
    assert "Grok Build" in label

    prov_default, slug_default, eff_max, _ = resolve_llm_route("grok.build", "ultra")
    assert prov_default == "grok.build"
    assert slug_default == "grok-4.7"
    assert resolve_llm_route("grok:grok-4.6", "low")[:3] == ("grok.build", "grok-4.6", "low")
    assert resolve_llm_route("grok.build")[:3] == ("grok.build", "grok-4.7", "high")
    assert eff_max == "xhigh"

    cloud_prov, cloud_model, _, cloud_label = resolve_llm_route("grok.3")
    assert cloud_prov == "grok.3"
    assert cloud_model is None
    assert cloud_label.startswith("Cloud")

    codex_prov, _, _, _ = resolve_llm_route("gpt-6.2-sol", "xhigh")
    assert codex_prov == "codex.local"

    listed = list_llm_models()
    grok_ids = {item["id"] for item in listed if item["provider"] == "grok_build"}
    assert {"grok:grok-4.6", "grok:grok-4.5", "grok:grok-4.7"}.issubset(grok_ids)

    hidden = list_llm_models(active_router_providers={"kimi.k2"})
    assert all(item["provider"] != "grok_build" for item in hidden)


def test_grok_sources_do_not_read_credential_files() -> None:
    root = Path(__file__).resolve().parent.parent
    for rel in ("plugins/custom/grok_auth.py", "transports/cli_runner.py"):
        text = (root / rel).read_text(encoding="utf-8").lower()
        assert "auth.json" not in text
        assert "credentials" not in text
        assert ".grok/auth" not in text


def _make_fake_grok_binary(path: Path) -> Path:
    script = """#!/usr/bin/env python3
import sys
from pathlib import Path
args = sys.argv[1:]
root = Path(sys.argv[0]).resolve().parent
with (root / "args_log.txt").open("a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\\n")
session = root / "session"
if "--version" in args or args[:1] == ["version"]:
    print("grok 1.0.104 (c886b8920efa)")
    raise SystemExit(0)
if args[:1] == ["models"]:
    if session.exists():
        print("Default model: grok-4.6\\n\\nAvailable models:\\n  * grok-4.6 (default)\\n")
    else:
        print("You are not authenticated.\\n\\nDefault model: grok-4.6\\n")
    raise SystemExit(0)
if args[:1] == ["login"]:
    session.write_text("ok", encoding="utf-8")
    print("Open https://accounts.x.ai/device?user_code=ABCD-1234")
    raise SystemExit(0)
print('{"type":"error","message":"unsupported"}')
raise SystemExit(1)
"""
    return _write_exec(path, script)


def test_check_grok_auth_and_login_use_official_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FVIDEO_GROK_BIN", raising=False)
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    monkeypatch.setattr("transports.cli_runner._home_dir", lambda: empty_home)
    monkeypatch.setattr("transports.cli_runner.shutil.which", lambda *_args, **_kwargs: None)
    missing = check_grok_auth()
    assert missing["installed"] is False
    assert missing["logged_in"] is False

    exe = _make_fake_grok_binary(tmp_path / "grok")
    monkeypatch.setenv("FVIDEO_GROK_BIN", str(exe))
    info = check_grok_auth()
    assert info["installed"] is True
    assert info["logged_in"] is False
    assert info["version"].startswith("grok 1.0.104")

    logged = run_grok_login(device_auth=True)
    assert logged["ok"] is True
    assert logged["auth_url"].startswith("https://accounts.x.ai/")
    assert logged["grok"]["logged_in"] is True
    assert "--device-auth" in (tmp_path / "args_log.txt").read_text(encoding="utf-8")


def test_studio_bootstrap_exposes_grok_and_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = _make_fake_grok_binary(tmp_path / "grok")
    monkeypatch.setenv("FVIDEO_GROK_BIN", str(exe))
    app = create_control_plane_app(
        db_path=tmp_path / "grok_studio.db",
        registry_path="plugins/registry.yaml",
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        boot = client.get("/api/v1/studio/bootstrap")
        assert boot.status_code == 200
        body = boot.json()
        assert body["tools"]["grok"]["installed"] is True
        assert body["tools"]["grok"]["logged_in"] is False
        grok_models = [m for m in body["llm_models"] if m["provider"] == "grok_build"]
        assert grok_models[0]["id"] == "grok:grok-4.7"
        assert grok_models[0]["default_effort"] == "high"
        assert any(m["id"] == "grok:grok-4.6" for m in grok_models)
        assert body["router_version"] >= 1

        logged = client.post("/api/v1/studio/grok/login", params={"device_auth": "true"})
        assert logged.status_code == 200
        assert logged.json()["ok"] is True
        again = client.get("/api/v1/studio/bootstrap").json()
        assert again["tools"]["grok"]["logged_in"] is True


async def test_grok_turn_limit_asks_once_more_without_tools(tmp_path: Path) -> None:
    fake = tmp_path / "grok_turns.py"
    fake.write_text(
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "prompt = sys.stdin.read()\n"
        "if '--tools' in args:\n"
        "    print(json.dumps({'type':'result','subtype':'success','is_error':False,"
        "'structured_output':{'ok':True,'echo':'final','saw_notes':'looked up' in prompt}}))\n"
        "else:\n"
        "    print(json.dumps({'type':'result','subtype':'error_max_turns','is_error':True,"
        "'stopReason':'max_turn_requests','text':'looked up the masters'}))\n"
        "    raise SystemExit(1)\n",
        encoding="utf-8",
    )
    preset = CliSubprocessProvider.for_grok_print(name="grok.build", model="grok-4.7", max_turns=8)
    runner = CliSubprocessProvider(
        name="grok.build",
        command=[sys.executable, str(fake), *preset.command[1:]],
        parser="grok_print",
        stdin_field="prompt",
        timeout_sec=30.0,
    )
    res = await runner.invoke(
        CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id="p4f_turns",
            node_name="draft",
            payload={"prompt": "write the copy", "model": "grok-4.7", "reasoning_effort": "xhigh"},
            output_schema={"type": "object"},
            preferred_provider="grok.build",
        )
    )
    assert res.data["ok"] is True
    assert res.data["echo"] == "final"
    assert res.data["saw_notes"] is True


async def test_director_chat_caps_grok_turns(tmp_path: Path) -> None:
    seen = tmp_path / "args.txt"
    fake = tmp_path / "grok_chat.py"
    fake.write_text(
        "import json, sys\n"
        f"open({str(seen)!r}, 'w', encoding='utf-8').write('\\n'.join(sys.argv[1:]))\n"
        "print(json.dumps({'type':'result','subtype':'success','is_error':False,"
        "'structured_output':{'ok':True}}))\n",
        encoding="utf-8",
    )
    preset = CliSubprocessProvider.for_grok_print(name="grok.build", model="grok-4.7", max_turns=8)
    assert preset.command[preset.command.index("--max-turns") + 1] == "8"
    runner = CliSubprocessProvider(
        name="grok.build",
        command=[sys.executable, str(fake), *preset.command[1:]],
        parser="grok_print",
        stdin_field="prompt",
        timeout_sec=30.0,
    )
    await runner.invoke(
        CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id="p4f_chat",
            node_name="studio.director_chat",
            payload={"prompt": "现在用的什么模型？", "reasoning_effort": "xhigh", "grok_max_turns": 2},
            preferred_provider="grok.build",
        )
    )
    recorded = seen.read_text(encoding="utf-8").splitlines()
    assert recorded[recorded.index("--max-turns") + 1] == "2"
    assert "Answer the user directly" in recorded[recorded.index("--rules") + 1]
    assert recorded[recorded.index("--reasoning-effort") + 1] == "xhigh"


async def test_restart_marks_inflight_batch_interrupted(tmp_path: Path) -> None:
    from kernel.models import RunStatus
    from kernel.store import StateStore

    db = tmp_path / "restart.db"
    store = StateStore(db_path=db)
    await store.init()
    rid = await store.create_run(
        "shihuaji",
        "draft_and_gate_regions",
        {
            "batch_status": "running",
            "regions": ["泰国"],
            "jobs": [{"id": "j1", "status": "running", "region": "泰国"}],
        },
        {},
    )
    rec = await store.get_run(rid)
    assert rec is not None
    await store.update_run(
        rid,
        status=RunStatus.RUNNING,
        current_node="draft_and_gate_regions",
        state=rec["state"],
        budget=rec["budget"],
    )
    app = create_control_plane_app(
        db_path=db,
        registry_path="plugins/registry.yaml",
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        body = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
        assert body["run_status"] == "ESCALATED"
        assert body["status"] == "failed"
        assert "中断" in body["last_error"]["error"]
        assert body["jobs"][0]["status"] == "failed"


def test_fallback_providers_keep_their_own_model() -> None:
    req = CapabilityRequest(
        capability=CapabilityType.LLM_STRUCTURED,
        run_id="p4f_fallback",
        node_name="draft",
        payload={"prompt": "write copy", "model": "grok-4.7", "reasoning_effort": "xhigh"},
        preferred_provider="grok.build",
    )
    agy = CliSubprocessProvider.for_agy_print(name="agy.claude_opus", model="claude-opus-5-5-high")
    agy_cmd = agy._apply_runtime_overrides(agy.command, req)
    assert "grok-4.7" not in agy_cmd
    assert "claude-opus-5-5-high" in agy_cmd

    codex = CliSubprocessProvider.for_codex_exec(name="codex.local", model="gpt-6.2-sol")
    codex_cmd = codex._apply_runtime_overrides(codex.command, req)
    assert "grok-4.7" not in codex_cmd
    assert "gpt-6.2-sol" in codex_cmd
    assert "read-only" in codex_cmd

    grok = CliSubprocessProvider.for_grok_print(name="grok.build", model="grok-4.6")
    grok_cmd = grok._apply_runtime_overrides(grok.command, req)
    assert grok_cmd[grok_cmd.index("-m") + 1] == "grok-4.7"
    assert grok_cmd[grok_cmd.index("--reasoning-effort") + 1] == "xhigh"


def _daemon_module():
    path = Path(__file__).resolve().parent.parent / "scripts" / "start_microkernel_daemon.py"
    spec = importlib.util.spec_from_file_location("start_microkernel_daemon", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_descendant_pids_walks_children() -> None:
    daemon = _daemon_module()
    table = {10: 1, 11: 10, 12: 11, 20: 1}
    assert daemon._descendant_pids({10}, table) == {11, 12}


def test_replace_existing_kills_daemon_and_child(tmp_path: Path) -> None:
    daemon = _daemon_module()
    child_code = "import time; time.sleep(30)"
    parent_code = (
        "import subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert parent.stdout is not None
    child_pid = int(parent.stdout.readline().strip())
    pid_path = tmp_path / "server.pid"
    pid_path.write_text(str(parent.pid), encoding="utf-8")
    try:
        daemon._terminate_existing_server(59991, pid_path)
        parent.wait(timeout=3)
        assert parent.returncode is not None
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and _alive(child_pid):
            time.sleep(0.05)
        assert not _alive(child_pid)
    finally:
        for pid in (child_pid, parent.pid):
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
