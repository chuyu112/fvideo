from __future__ import annotations

import importlib
import json
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from kernel.models import CapabilityRequest, CapabilityType
from kernel.router import CapabilityRouter
from plugins.custom.jimeng_audio import JimengAudioProvider
from plugins.custom.libtv_adapter import LibTvMcpAdapter
from transports.base import NonRetryableTransportError, RetryableTransportError
from transports.cli_runner import CliRawOutput, CliSubprocessProvider, parse_agy_print_output
from transports.registry_loader import sync_router_from_registry


# =============================================================================
# 1. 仓库真实 registry.yaml + plugins/custom/ 联合挂载与 enabled:false / 零明文校验
# =============================================================================
def test_real_registry_and_custom_plugins_wiring_and_disabled_gate(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    registry_path = repo_root / "plugins" / "registry.yaml"
    custom_dir = repo_root / "plugins" / "custom"

    router = CapabilityRouter(registry_path=registry_path)
    ver = sync_router_from_registry(router, custom_dir=custom_dir)
    assert ver == 1

    status = router.get_status()
    providers = status["providers"]

    # 已启用的核心插件与自定义薄适配器必须全部挂载就绪
    for expected in (
        "codex.local",
        "agy.neon4",
        "kimi.vision",
        "jimeng.seed_audio_15",
        "doubao.tts_2_0",
        "libtv.seedream",
        "libtv.seedance25",
        "libtv.magi2",
        "dreamina.video",
        "flova.cli",
        "local.ffmpeg_pool",
        "grok.build",
    ):
        assert expected in providers, f"missing expected wired provider: {expected}"

    # 未配置密钥的 LLM 插件以 enabled: false 预留，不进入已注册活跃池
    for disabled in ("kimi.k2", "glm.4", "grok.3"):
        assert disabled not in providers, f"disabled provider should not be active: {disabled}"

    # 验证关键能力路由完整：codex.local 保持首位，grok.build 挂在 agy.neon4 之后、云端预留之前
    routes = status["routes"]
    assert routes["llm.structured"][0] == "codex.local"
    structured = routes["llm.structured"]
    chat = routes["llm.chat"]
    assert chat[0] == "codex.local"
    assert structured.index("agy.neon4") < structured.index("grok.build") < structured.index("kimi.k2")
    assert chat.index("agy.neon4") < chat.index("grok.build") < chat.index("kimi.k2")
    assert chat.index("grok.build") < chat.index("grok.3")
    assert status["providers"]["grok.build"]["limit"] == 2
    grok = router._snapshot.providers["grok.build"]
    assert isinstance(grok, CliSubprocessProvider)
    assert grok.parser_name == "grok_print"
    assert grok.stdin_field == "prompt"
    assert grok.command[-1] == "-p"
    assert "--no-auto-update" not in grok.command
    assert "--always-approve" not in grok.command
    assert grok.command[grok.command.index("-m") + 1] == "grok-4.7"
    helium = router._snapshot.providers["agy.helium"]
    assert "agy.helium" in structured and "agy.helium" in chat
    assert helium.parser_name == "agy_print"
    assert helium.command[helium.command.index("--model") + 1] == "gemini-helium-high"
    assert routes["vision.analyze"] == [
        "agy.neon4", "agy.hydrogen", "agy.carbon", "agy.orchestrator", "kimi.vision",
    ]
    assert routes["image.generate"] == ["libtv.seedream", "flova.cli"]
    assert routes["video.generate"] == ["libtv.seedance25", "libtv.magi2", "dreamina.video", "flova.cli"]
    assert routes["audio.generate"] == ["jimeng.seed_audio_15", "doubao.tts_2_0", "libtv.cli"]
    assert routes["audio.dub"] == ["jimeng.seed_audio_15", "libtv.cli"]
    assert routes["media.process"] == ["local.ffmpeg_pool"]

    # 验证 .gitignore 与 .env.example 合规基线
    gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
    env_example = (repo_root / ".env.example").read_text(encoding="utf-8")
    for env_key in ("KIMI_API_KEY=", "GLM_API_KEY=", "GROK_API_KEY=", "LIBTV_MCP_TOKEN="):
        assert env_key in env_example
    # 确保 .env.example 不含任何看似真实密钥的值
    for line in env_example.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(("MEDIA_", "POSTGRES_")):
            continue
        assert stripped.endswith("="), f".env.example secret line must stay empty: {stripped}"

    # 验证禁用自定义插件时 enabled: false 同样生效且禁用项依然受明文密钥安全门控约束
    bad_reg = tmp_path / "bad_disabled_secret.yaml"
    bad_reg.write_text(
        textwrap.dedent(
            """
            providers:
              leaked.disabled:
                type: openai_compat
                enabled: false
                model: test
                base_url: https://example.com/v1
                api_key: sk-must-be-blocked-even-when-disabled
            routes: {}
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    bad_router = CapabilityRouter(registry_path=bad_reg)
    with pytest.raises(NonRetryableTransportError, match="plaintext field 'api_key' is forbidden"):
        sync_router_from_registry(bad_router, custom_dir=None)


# =============================================================================
# 2. transports 独立导入零循环依赖验证
# =============================================================================
def test_transports_import_without_circular_error() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from transports.mcp_client import McpClientProvider; "
            "from transports.cli_runner import CliSubprocessProvider; "
            "print('IMPORT_OK')",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.strip() == "IMPORT_OK"
    assert importlib.import_module("transports.base") is not None


# =============================================================================
# 3. CLI Runner 真实契约（agy_print 与 codex_exec 预设 + schema_file 临时文件清理 + 错误分类）
# =============================================================================
async def test_cli_runner_real_presets_schema_file_and_error_handling(tmp_path: Path) -> None:
    # --- A. 模拟真实 agy v1.5.22 参数形态 (-p <prompt> --json-schema <schema_file>) ---
    fake_agy = tmp_path / "fake_agy.py"
    fake_agy.write_text(
        textwrap.dedent(
            """
            import json, pathlib, sys
            args = sys.argv[1:]
            assert "-p" in args and "--json-schema" in args and "--disable-slash-commands" in args
            prompt = args[args.index("-p") + 1]
            schema_path = pathlib.Path(args[args.index("--json-schema") + 1])
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            assert schema["type"] == "object"
            if prompt == "AUTH_ERR":
                print(json.dumps({"status": "ERROR", "error": "authentication required"}))
            else:
                print(json.dumps({
                    "status": "SUCCESS",
                    "denied_actions": [],
                    "structured_output": {"ok": True, "echo": prompt}
                }))
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )

    agy_preset = CliSubprocessProvider.for_agy_print(name="agy.test", binary="agy")
    assert "-p" in agy_preset.command and "{prompt}" in agy_preset.command
    assert "{schema_file}" in agy_preset.command
    assert agy_preset.stdin_field is None

    # 用 fake_agy 替换可执行前缀但保留完整预设参数结构
    agy_runner = CliSubprocessProvider(
        name="agy.mock_real",
        command=[sys.executable, str(fake_agy), *agy_preset.command[1:]],
        parser="agy_print",
        stdin_field=agy_preset.stdin_field,
        timeout_sec=30.0,
    )
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "echo": {"type": "string"}},
        "required": ["ok", "echo"],
    }
    res_agy = await agy_runner.invoke(
        CapabilityRequest(
            capability=CapabilityType.VISION_ANALYZE,
            run_id="p4a_agy_1",
            node_name="ping",
            payload={"prompt": "ping_agy"},
            output_schema=schema,
        )
    )
    assert res_agy.data == {"ok": True, "echo": "ping_agy"}

    # agy exit 0 但 status=ERROR 且为认证错误 -> NonRetryableTransportError
    with pytest.raises(NonRetryableTransportError, match="authentication required"):
        await agy_runner.invoke(
            CapabilityRequest(
                capability=CapabilityType.VISION_ANALYZE,
                run_id="p4a_agy_2",
                node_name="ping",
                payload={"prompt": "AUTH_ERR"},
                output_schema=schema,
            )
        )

    # agy exit 0 但 status=ERROR 为瞬时故障 -> RetryableTransportError
    with pytest.raises(RetryableTransportError, match="upstream busy"):
        parse_agy_print_output(
            CliRawOutput(exit_code=0, stdout=json.dumps({"status": "ERROR", "error": "upstream busy"}), stderr=""),
            CapabilityRequest(capability=CapabilityType.VISION_ANALYZE, run_id="r", node_name="n", payload={}),
        )

    # --- B. 模拟真实 codex v0.145.0 参数形态 (codex -a never exec --ephemeral --skip-git-repo-check ...) ---
    codex_preset = CliSubprocessProvider.for_codex_exec(name="codex.test", binary="codex")
    idx_a = codex_preset.command.index("-a")
    idx_exec = codex_preset.command.index("exec")
    assert idx_a < idx_exec, "codex requires `-a never` BEFORE `exec`"
    assert "--skip-git-repo-check" in codex_preset.command
    assert "--ignore-user-config" in codex_preset.command
    assert "--config" in codex_preset.command
    assert 'approvals_reviewer="auto_review"' in codex_preset.command
    assert "read-only" in codex_preset.command
    assert "--output-schema" in codex_preset.command and "{schema_file}" in codex_preset.command

    fake_codex = tmp_path / "fake_codex.py"
    fake_codex.write_text(
        textwrap.dedent(
            """
            import json, pathlib, sys
            args = sys.argv[1:]
            assert args.index("-a") < args.index("exec")
            schema_path = pathlib.Path(args[args.index("--output-schema") + 1])
            out_path = pathlib.Path(args[args.index("-o") + 1])
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            prompt = sys.stdin.read()
            if prompt == "bad_schema":
                print("OpenAI Codex" + "\\n------------" * 40, file=sys.stderr)
                print("ERROR: Invalid schema for response_format: Missing 'creative_brief'.", file=sys.stderr)
                sys.exit(1)
            out_path.write_text(
                json.dumps({"ok": True, "pong": prompt, "schema_type": schema["type"]}),
                encoding="utf-8",
            )
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    codex_runner = CliSubprocessProvider(
        name="codex.mock_real",
        command=[sys.executable, str(fake_codex), *codex_preset.command[1:]],
        parser="codex_exec",
        stdin_field=codex_preset.stdin_field,
        use_output_file=codex_preset.use_output_file,
        timeout_sec=30.0,
    )
    codex_req = CapabilityRequest(
        capability=CapabilityType.LLM_STRUCTURED,
        run_id="p4a_codex_1",
        node_name="ping",
        payload={"prompt": "codex_ping"},
        output_schema=schema,
    )
    res_codex = await codex_runner.invoke(codex_req)
    assert res_codex.data == {"ok": True, "pong": "codex_ping", "schema_type": "object"}
    with pytest.raises(RetryableTransportError, match="Missing 'creative_brief'"):
        await codex_runner.invoke(codex_req.model_copy(update={"payload": {"prompt": "bad_schema"}}))


# =============================================================================
# 4. 即梦 CLI 薄适配器（JimengAudioProvider）：命令映射、干跑、异步轮询与退出码处理
# =============================================================================
async def test_jimeng_audio_adapter_commands_polling_and_errors() -> None:
    recorded_cmds: list[list[str]] = []

    async def fake_runner(cmd: list[str], _timeout: float) -> tuple[int, str, str]:
        recorded_cmds.append(cmd)
        if "account" in cmd:
            return 0, json.dumps({"ok": True, "data": {"displayName": "test_user", "isVip": True}}), ""
        if "node" in cmd and "create" in cmd and "--dry-run" in cmd:
            return 0, json.dumps({"ok": True, "data": {"dryRun": True, "valid": True}}), ""
        if "node" in cmd and "create" in cmd and "--run" in cmd:
            return 0, json.dumps({"ok": True, "data": {"submission": {"submitId": "sub_audio_001"}}}), ""
        if "operation" in cmd and "status" in cmd:
            body = {"ok": True, "data": {"state": "succeeded", "resources": [{"resourceId": "res_1"}]}}
            return 0, json.dumps(body), ""
        if "translate" in cmd and "inspect" in cmd:
            return 0, json.dumps({"ok": True, "data": {"eligible": True, "targetLanguages": ["zh", "en"]}}), ""
        return 11, json.dumps({"ok": False, "error": {"code": 3, "message": "Authentication is required."}}), ""

    provider = JimengAudioProvider(runner=fake_runner)

    # 1) 只读健康检查
    acc = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.AUDIO_GENERATE,
            run_id="jm_1",
            node_name="health",
            payload={"action": "account"},
        )
    )
    assert acc.status == "completed"
    assert acc.data["isVip"] is True

    # 2) Seed Audio 1.5 --dry-run 校验（不扣费）
    dry = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.AUDIO_GENERATE,
            run_id="jm_2",
            node_name="gen_dry",
            payload={
                "prompt": "[00:00-00:05] 紧张悬疑鼓点渐起",
                "refs": ["node:node_video_1"],
                "dry_run": True,
            },
        )
    )
    assert dry.status == "completed"
    assert dry.data["dryRun"] is True
    last_cmd = recorded_cmds[-1]
    assert "--model" in last_cmd and "seed_audio_v1_5" in last_cmd
    assert "--scenario" in last_cmd and "omni-dubbing" in last_cmd
    assert "--dry-run" in last_cmd and "--run" not in last_cmd

    # 3) --run 返回 pending_poll + operation status 轮询完成
    submitted = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.AUDIO_GENERATE,
            run_id="jm_3",
            node_name="gen_run",
            payload={"prompt": "旁白测试", "project_id": "proj-1", "run": True},
        )
    )
    assert submitted.status == "pending_poll"
    assert submitted.external_task_id == "sub_audio_001"

    polled = await provider.poll_status("sub_audio_001", project_id="proj-1")
    assert polled is not None and polled.status == "completed"
    assert polled.data["resources"][0]["resourceId"] == "res_1"

    # 4) 视频多语种翻译只读资格检查
    inspected = await provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.AUDIO_DUB,
            run_id="jm_4",
            node_name="dub_inspect",
            payload={"mode": "video_translate", "node_id": "node_src_1", "inspect_only": True},
        )
    )
    assert inspected.data["eligible"] is True

    # 5) 不支持的 audio.separate 明确抛出 NonRetryableTransportError
    with pytest.raises(NonRetryableTransportError, match="stem-separation"):
        await provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_SEPARATE,
                run_id="jm_5",
                node_name="sep",
                payload={"input_path": "clip.mp4"},
            )
        )

    # 6) 未登录退出码 11 -> 401 NonRetryableTransportError
    with pytest.raises(NonRetryableTransportError) as auth_exc:
        await provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.AUDIO_GENERATE,
                run_id="jm_6",
                node_name="briefing",
                payload={"action": "briefing"},
            )
        )
    assert auth_exc.value.status_code == 401


# =============================================================================
# 5. LibTV MCP 薄适配器（LibTvMcpAdapter）：Seedream / Seedance 2.5 / MAGI-2 工具映射与轮询
# =============================================================================
async def test_libtv_mcp_adapter_real_tool_mapping_and_auth_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class FakeMcpClient:
        call_timeout_sec = 60.0

        async def list_tools(self) -> list[dict[str, Any]]:
            return [{"name": "doctor"}, {"name": "create_node"}, {"name": "generate_video"}, {"name": "task_status"}]

        async def call_tool(
            self,
            tool_name: str,
            arguments: dict[str, Any] | None = None,
            *,
            timeout_sec: float | None = None,
        ) -> dict[str, Any]:
            args = dict(arguments or {})
            calls.append((tool_name, args))
            if tool_name == "doctor":
                return {"status": "ready", "executionAdmission": {"canvasRun": True}}
            if tool_name == "create_node":
                return {"nodeId": "node_img_01", "status": "prepared"}
            if tool_name == "generate_video":
                return {"task_id": "libtv_vid_999", "status": "queued"}
            if tool_name == "task_status":
                return {"task_id": args["task_id"], "status": "succeeded", "artifact_uri": "https://cdn.local/v.mp4"}
            return {}

    fake_mcp: Any = FakeMcpClient()
    seedream = LibTvMcpAdapter(
        "libtv.seedream",
        default_model="doubao-seedream-5-5",
        modality="image",
        mcp_client=fake_mcp,
    )
    seedance = LibTvMcpAdapter("libtv.seedance25", default_model="star-video2.5", modality="video", mcp_client=fake_mcp)
    magi2 = LibTvMcpAdapter("libtv.magi2", default_model="magi-2", modality="video", mcp_client=fake_mcp)

    # 1) 只读 doctor
    doc_res = await seedream.invoke(
        CapabilityRequest(
            capability=CapabilityType.IMAGE_GENERATE,
            run_id="lt_1",
            node_name="doc",
            payload={"action": "doctor"},
        )
    )
    assert doc_res.data["status"] == "ready"

    # 2) Seedream 生图 -> create_node (强制默认 count=1, run=False 预检)
    img_res = await seedream.invoke(
        CapabilityRequest(
            capability=CapabilityType.IMAGE_GENERATE,
            run_id="lt_2",
            node_name="char_sheet",
            payload={"prompt": "cyberpunk detective portrait", "ratio": "9:16"},
        )
    )
    assert img_res.status == "completed"
    tool_name, args = calls[-1]
    assert tool_name == "create_node"
    assert args["nodeType"] == "image"
    assert args["model"] == "doubao-seedream-5-5"
    assert args["params"]["count"] == 1
    assert args["params"]["ratio"] == "9:16"
    assert args["run"] is False

    # 3) Seedance 2.5 生视频 -> generate_video 返回 pending_poll + task_status 轮询完成
    vid_res = await seedance.invoke(
        CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id="lt_3",
            node_name="hero_shot",
            payload={"prompt": "rainy neon street dolly-in", "duration": 8, "run": True},
        )
    )
    assert vid_res.status == "pending_poll"
    assert vid_res.external_task_id == "libtv_vid_999"
    tool_name, args = calls[-1]
    assert tool_name == "generate_video"
    assert args["model"] == "star-video2.5"
    assert args["params"]["enableSound"] == "on"
    assert args["params"]["duration"] == 8

    done_vid = await seedance.poll_status("libtv_vid_999")
    assert done_vid is not None and done_vid.status == "completed"
    assert done_vid.artifact_uri == "https://cdn.local/v.mp4"

    # 4) MAGI-2 模型默认映射验证
    m_tool, m_args = magi2.build_mcp_call(
        CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id="lt_4",
            node_name="multi_char",
            payload={"prompt": "two characters dialogue shot", "intent": "reference"},
        )
    )
    assert m_tool == "generate_video"
    assert m_args["model"] == "magi-2"
    assert m_args["intent"] == "reference"

    # 5) 真实默认 McpClientProvider 在缺少 LIBTV_MCP_TOKEN 时明确抛 401 NonRetryableTransportError
    monkeypatch.delenv("LIBTV_MCP_TOKEN", raising=False)
    real_default = LibTvMcpAdapter("libtv.seedream", default_model="doubao-seedream-5-5", modality="image")
    with pytest.raises(NonRetryableTransportError) as token_exc:
        await real_default.invoke(
            CapabilityRequest(
                capability=CapabilityType.IMAGE_GENERATE,
                run_id="lt_5",
                node_name="no_token",
                payload={"action": "doctor"},
            )
        )
    assert token_exc.value.status_code == 401


@pytest.mark.asyncio
async def test_allow_fallback_false_surfaces_error_without_switching_provider(tmp_path: Path) -> None:
    """When allow_fallback=False, a failing preferred_provider must fail immediately and never invoke fallback providers."""
    from kernel.guard import GuardedExecutor
    from kernel.models import CapabilityResult
    from kernel.router import CapabilityRouter
    from kernel.store import StateStore
    from transports.base import BaseProvider

    class _FailProvider(BaseProvider):
        def __init__(self, name: str) -> None:
            self.name = name
            self.calls = 0

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            self.calls += 1
            raise RuntimeError("chosen model crashed")

    class _BackupProvider(BaseProvider):
        def __init__(self, name: str) -> None:
            self.name = name
            self.calls = 0

        async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
            self.calls += 1
            return CapabilityResult(status="completed", provider=self.name, data={"ok": True})

    reg_path = tmp_path / "registry.yaml"
    reg_path.write_text("routes:\n  llm.structured:\n    - primary.llm\n    - backup.llm\n", encoding="utf-8")
    store = StateStore(tmp_path / "runs.db")
    await store.init()
    router = CapabilityRouter(reg_path)
    primary = _FailProvider("primary.llm")
    backup = _BackupProvider("backup.llm")
    router.register_provider("primary.llm", primary)
    router.register_provider("backup.llm", backup)
    router.reload_from_yaml()

    executor = GuardedExecutor(store, router)
    with pytest.raises(RuntimeError, match="chosen model crashed"):
        await executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id="r_nofb",
                node_name="n1",
                payload={"prompt": "hi"},
                preferred_provider="primary.llm",
                allow_fallback=False,
                idempotent=False,
            ),
            budget_state={},
        )
    assert primary.calls == 1
    assert backup.calls == 0
