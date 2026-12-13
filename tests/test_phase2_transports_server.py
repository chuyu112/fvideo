from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from kernel.graph import ExecutionContext, WorkflowGraph
from kernel.models import CapabilityRequest, CapabilityType, NodeOutcome, RunStatus
from kernel.router import CapabilityRouter
from server.app import create_control_plane_app
from server.edge_agent import create_edge_agent_app
from tests.mock_providers import MockSuccessProvider
from transports.base import NonRetryableTransportError, RetryableTransportError
from transports.cli_runner import CliSubprocessProvider
from transports.custom_loader import load_custom_providers
from transports.mcp_client import McpClientProvider
from transports.media_pool import GateCheckFailedError, MediaPoolProvider, resolve_media_binary
from transports.openai_compat import OpenAICompatProvider
from transports.registry_loader import sync_router_from_registry


# =============================================================================
# 1. OpenAI-Compatible Transport：严格 JSON 校验、Token/成本统计、可重试 vs 不可重试错误
# =============================================================================
async def test_openai_compat_structured_output_cost_and_error_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_OAI_KEY", "sk-env-injected-test-key")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-env-injected-test-key"
        body = json.loads(request.content.decode("utf-8"))
        scenario = body["messages"][-1]["content"]

        if scenario == "ok_structured":
            assert body["response_format"]["type"] == "json_schema"
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"title": "OpenAI OK", "score": 9})}}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
                },
            )
        if scenario == "bad_json_schema":
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"wrong": 123})}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )
        if scenario == "err_429":
            return httpx.Response(429, text="rate limit exceeded")
        if scenario == "err_503":
            return httpx.Response(503, text="service unavailable")
        if scenario == "err_400":
            return httpx.Response(400, text="invalid parameter")
        if scenario == "err_401":
            return httpx.Response(401, text="invalid api key")
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated read timeout")
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}], "usage": {}})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAICompatProvider(
        name="test.oai",
        model="test-gpt",
        base_url="https://mock.api.local/v1",
        api_key_env="TEST_OAI_KEY",
        input_cost_per_1m=2.0,   # 1000 tokens -> $0.002
        output_cost_per_1m=6.0,  # 500 tokens  -> $0.003  => total $0.005
        http_client=mock_client,
    )
    schema = {
        "type": "object",
        "required": ["title", "score"],
        "properties": {"title": {"type": "string"}, "score": {"type": "integer"}},
    }

    try:
        # 1) 正常结构化 JSON 输出 + 精确 token/USD 成本统计
        res = await provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id="r1",
                node_name="n1",
                payload={"prompt": "ok_structured"},
                output_schema=schema,
            )
        )
        assert res.data == {"title": "OpenAI OK", "score": 9}
        assert res.usage == {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}
        assert res.cost_usd == pytest.approx(0.005)

        # 2) Schema 不合法 -> RetryableTransportError
        with pytest.raises(RetryableTransportError):
            await provider.invoke(
                CapabilityRequest(
                    capability=CapabilityType.LLM_STRUCTURED,
                    run_id="r1",
                    node_name="n1",
                    payload={"prompt": "bad_json_schema"},
                    output_schema=schema,
                )
            )

        # 3) 可重试错误：429 / 503 / 超时
        for transient_case in ("err_429", "err_503", "timeout"):
            with pytest.raises(RetryableTransportError) as exc_info:
                await provider.invoke(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_CHAT,
                        run_id="r1",
                        node_name="n1",
                        payload={"prompt": transient_case},
                    )
                )
            assert exc_info.value.retryable is True

        # 4) 不可重试错误：400 / 401 / 缺失环境变量 Key
        for fatal_case in ("err_400", "err_401"):
            with pytest.raises(NonRetryableTransportError) as exc_info:
                await provider.invoke(
                    CapabilityRequest(
                        capability=CapabilityType.LLM_CHAT,
                        run_id="r1",
                        node_name="n1",
                        payload={"prompt": fatal_case},
                    )
                )
            assert exc_info.value.retryable is False

        monkeypatch.delenv("TEST_OAI_KEY")
        with pytest.raises(NonRetryableTransportError):
            await provider.invoke(
                CapabilityRequest(
                    capability=CapabilityType.LLM_CHAT,
                    run_id="r1",
                    node_name="n1",
                    payload={"prompt": "hello"},
                )
            )
    finally:
        await mock_client.aclose()


# =============================================================================
# 2. MCP Client Transport：本地 Mock Stdio & Streamable HTTP 工具发现、调用、超时与清理
# =============================================================================
async def test_mcp_client_stdio_and_streamable_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # --- A. 本地 Mock Stdio MCP Server ---
    stdio_server_script = tmp_path / "mock_stdio_mcp.py"
    stdio_server_script.write_text(
        textwrap.dedent(
            """
            import asyncio
            from mcp.server.mcpserver import MCPServer

            mcp = MCPServer("mock-stdio-server")

            @mcp.tool(description="Generate mock image asset")
            async def generate_image(prompt: str, ratio: str = "16:9") -> dict:
                return {"artifact_uri": f"mock://img/{ratio.replace(':', 'x')}.png", "prompt": prompt}

            @mcp.tool(description="Slow tool for timeout test")
            async def slow_op() -> dict:
                await asyncio.sleep(5)
                return {"ok": True}

            if __name__ == "__main__":
                mcp.run(transport="stdio")
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )

    stdio_provider = McpClientProvider(
        name="mcp.stdio_mock",
        transport="stdio",
        command=sys.executable,
        args=[str(stdio_server_script)],
        default_tool="generate_image",
        connect_timeout_sec=10.0,
        call_timeout_sec=10.0,
    )

    tools = await stdio_provider.list_tools()
    tool_names = {t["name"] for t in tools}
    assert {"generate_image", "slow_op"}.issubset(tool_names)

    res_stdio = await stdio_provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.IMAGE_GENERATE,
            run_id="mcp_r1",
            node_name="gen_img",
            payload={"arguments": {"prompt": "neon alley", "ratio": "9:16"}},
        )
    )
    assert res_stdio.status == "completed"
    assert res_stdio.artifact_uri == "mock://img/9x16.png"
    assert res_stdio.data["prompt"] == "neon alley"

    # 验证独立调用超时与清理
    with pytest.raises(RetryableTransportError):
        await stdio_provider.call_tool("slow_op", {}, timeout_sec=0.35)

    # --- B. 本地 Mock Streamable HTTP MCP Server ---
    http_mcp = MCPServer("mock-http-mcp")

    @http_mcp.tool(description="Submit mock video generation")
    async def submit_video(prompt: str, duration: int = 5) -> dict[str, Any]:
        return {
            "external_task_id": f"vid_task_{duration}s",
            "echo_prompt": prompt,
        }

    # 分配空闲本地端口并启动真实 ASGI Streamable HTTP 服务
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    asgi_app = http_mcp.streamable_http_app()
    uv_config = uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="error")
    uv_server = uvicorn.Server(uv_config)
    server_task = asyncio.create_task(uv_server.serve())
    while not uv_server.started:
        await asyncio.sleep(0.02)

    monkeypatch.setenv("MOCK_MCP_BEARER", "mcp-secret-token")
    try:
        http_provider = McpClientProvider(
            name="mcp.http_mock",
            transport="streamable_http",
            url=f"http://127.0.0.1:{port}/mcp",
            auth_token_env="MOCK_MCP_BEARER",
            default_tool="submit_video",
            connect_timeout_sec=10.0,
            call_timeout_sec=10.0,
        )
        http_tools = await http_provider.list_tools()
        assert any(t["name"] == "submit_video" for t in http_tools)

        res_http = await http_provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.VIDEO_GENERATE,
                run_id="mcp_r2",
                node_name="gen_vid",
                payload={"arguments": {"prompt": "ocean sunrise", "duration": 10}},
            )
        )
        assert res_http.status == "pending_poll"
        assert res_http.external_task_id == "vid_task_10s"
        assert res_http.data["echo_prompt"] == "ocean sunrise"
    finally:
        uv_server.should_exit = True
        await server_task


# =============================================================================
# 3. CLI Subprocess & Edge Runner：stdin 超长传参、超时防僵尸进程组清理、agy/codex 解析钩子
# =============================================================================
async def test_cli_runner_stdin_zombie_cleanup_hooks_and_edge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # --- A. agy -p 钩子 + stdin 超长文本无截断验证 ---
    mock_agy = tmp_path / "mock_agy.py"
    mock_agy.write_text(
        textwrap.dedent(
            """
            import json, sys
            stdin_text = sys.stdin.read()
            if "TRIGGER_DENIED" in stdin_text:
                print(json.dumps({"denied_actions": ["run_shell"], "structured_output": {"ok": False}}))
            elif "TRIGGER_EMPTY" in stdin_text:
                print(json.dumps({"denied_actions": [], "structured_output": None}))
            else:
                print(json.dumps({
                    "denied_actions": [],
                    "structured_output": {"stdin_len": len(stdin_text), "status": "verified"}
                }))
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )

    agy_runner = CliSubprocessProvider(
        name="cli.mock_agy",
        command=[sys.executable, str(mock_agy), "--schema", "{schema_json}"],
        parser="agy_print",
        stdin_field="prompt",
    )
    huge_prompt = "长文本防截断测试_" * 12_000  # > 100KB via stdin
    res_ok = await agy_runner.invoke(
        CapabilityRequest(
            capability=CapabilityType.VISION_ANALYZE,
            run_id="cli_1",
            node_name="analyze",
            payload={"prompt": huge_prompt},
        )
    )
    assert res_ok.data["stdin_len"] == len(huge_prompt)

    # denied_actions 非空 -> NonRetryableTransportError
    with pytest.raises(NonRetryableTransportError):
        await agy_runner.invoke(
            CapabilityRequest(
                capability=CapabilityType.VISION_ANALYZE,
                run_id="cli_2",
                node_name="analyze",
                payload={"prompt": "TRIGGER_DENIED"},
            )
        )

    # structured_output 为空 -> RetryableTransportError
    with pytest.raises(RetryableTransportError):
        await agy_runner.invoke(
            CapabilityRequest(
                capability=CapabilityType.VISION_ANALYZE,
                run_id="cli_3",
                node_name="analyze",
                payload={"prompt": "TRIGGER_EMPTY"},
            )
        )

    # --- B. codex exec 只读参数与 -o 临时文件落盘解析 ---
    mock_codex = tmp_path / "mock_codex.py"
    mock_codex.write_text(
        textwrap.dedent(
            """
            import json, pathlib, sys
            args = sys.argv[1:]
            assert "--ephemeral" in args and "read-only" in args and "never" in args
            out_idx = args.index("-o") + 1
            out_path = pathlib.Path(args[out_idx])
            prompt = sys.stdin.read()
            out_path.write_text(json.dumps({"codex_readonly": True, "chars": len(prompt)}), encoding="utf-8")
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    codex_runner = CliSubprocessProvider(
        name="cli.mock_codex",
        command=[
            sys.executable,
            str(mock_codex),
            "exec",
            "--ephemeral",
            "-s",
            "read-only",
            "-a",
            "never",
            "-o",
            "{output_file}",
            "-",
        ],
        parser="codex_exec",
        stdin_field="prompt",
        use_output_file=True,
    )
    res_codex = await codex_runner.invoke(
        CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id="cli_4",
            node_name="plan",
            payload={"prompt": "split storyboard scenes"},
        )
    )
    assert res_codex.data == {"codex_readonly": True, "chars": len("split storyboard scenes")}

    # --- C. 超时强制清理整个子进程组（防孙进程残留僵尸） ---
    pid_file = tmp_path / "grandchild.pid"
    hang_script = tmp_path / "hang_tree.py"
    hang_script.write_text(
        textwrap.dedent(
            f"""
            import pathlib, subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            pathlib.Path({str(pid_file)!r}).write_text(str(child.pid), encoding="utf-8")
            time.sleep(60)
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    hang_runner = CliSubprocessProvider(
        name="cli.hang",
        command=[sys.executable, str(hang_script)],
        stdin_field=None,
        timeout_sec=0.35,
    )
    with pytest.raises(RetryableTransportError):
        await hang_runner.invoke(
            CapabilityRequest(
                capability=CapabilityType.LLM_CHAT,
                run_id="cli_timeout",
                node_name="hang",
                payload={},
                timeout_sec=0,
            )
        )

    assert pid_file.exists()
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())
    await asyncio.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild_pid, 0)

    # --- D. Remote Edge Agent 骨架鉴权、白名单与 HTTP/WebSocket 协议验证 ---
    monkeypatch.setenv("EDGE_AUTH_TOKEN", "edge-secret-token-2026")
    edge_fastapi = create_edge_agent_app(
        token_env="EDGE_AUTH_TOKEN",
        allowed_binaries={Path(sys.executable).name, sys.executable},
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=edge_fastapi),
        base_url="http://edge.local",
    ) as edge_http:
        edge_runner = CliSubprocessProvider(
            name="cli.edge_agy",
            command=[sys.executable, str(mock_agy)],
            parser="agy_print",
            stdin_field="prompt",
            mode="edge",
            edge_url="http://edge.local",
            edge_token_env="EDGE_AUTH_TOKEN",
            http_client=edge_http,
        )
        edge_res = await edge_runner.invoke(
            CapabilityRequest(
                capability=CapabilityType.VISION_ANALYZE,
                run_id="edge_1",
                node_name="remote_cli",
                payload={"prompt": "hello edge"},
            )
        )
        assert edge_res.data["status"] == "verified"

        # 非白名单命令被 Edge 节点拦截 -> 403 NonRetryableTransportError
        blocked_runner = CliSubprocessProvider(
            name="cli.blocked",
            command=["/bin/rm", "-rf", "/tmp/nonexistent"],
            mode="edge",
            edge_url="http://edge.local",
            edge_token_env="EDGE_AUTH_TOKEN",
            http_client=edge_http,
        )
        with pytest.raises(NonRetryableTransportError) as exc_info:
            await blocked_runner.invoke(
                CapabilityRequest(
                    capability=CapabilityType.LLM_CHAT,
                    run_id="edge_2",
                    node_name="bad",
                    payload={"prompt": "x"},
                )
            )
        assert exc_info.value.status_code == 403

    # 验证 Edge WebSocket 反向通道协议
    with TestClient(edge_fastapi) as tc:
        with tc.websocket_connect(
            "/api/v1/edge/ws",
            headers={"Authorization": "Bearer edge-secret-token-2026"},
        ) as ws:
            ws.send_json(
                {
                    "request_id": "ws_req_01",
                    "payload": {
                        "provider_name": "cli.ws_agy",
                        "command": [sys.executable, str(mock_agy)],
                        "parser": "agy_print",
                        "stdin_field": "prompt",
                        "use_output_file": False,
                        "request": CapabilityRequest(
                            capability=CapabilityType.VISION_ANALYZE,
                            run_id="ws_1",
                            node_name="ws_node",
                            payload={"prompt": "ws ping"},
                        ).model_dump(mode="json"),
                    },
                }
            )
            ws_reply = ws.receive_json()
            assert ws_reply["ok"] is True
            assert ws_reply["result"]["data"]["status"] == "verified"


# =============================================================================
# 4. MediaPoolProvider：本机真实 ffmpeg/ffprobe 合成 2 秒视频实跑（并发池 + 静音 + 响度 + gate_check）
# =============================================================================
async def test_real_ffmpeg_media_pool_probe_silence_ebur128_and_gate_check(tmp_path: Path) -> None:
    ffmpeg = resolve_media_binary("ffmpeg")

    # 1) 真实合成 2 秒合规测试视频（lavfi testsrc + 440Hz 正弦波经 loudnorm 校准至 -14 LUFS）
    good_mp4 = tmp_path / "synth_good_2s.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=7",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(good_mp4),
        ],
        check=True,
        capture_output=True,
    )

    # 2) 真实合成 2 秒异常全静音测试视频（testsrc + anullsrc 静音轨）
    silent_mp4 = tmp_path / "synth_silent_2s.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(silent_mp4),
        ],
        check=True,
        capture_output=True,
    )

    media_provider = MediaPoolProvider(name="local.ffmpeg_pool", max_workers=2)

    # 3) 并发提交 6 个真实 ffprobe 任务，验证独立并发池严格限流 <= 2
    probe_results = await asyncio.gather(
        *[
            media_provider.invoke(
                CapabilityRequest(
                    capability=CapabilityType.MEDIA_PROCESS,
                    run_id=f"m_probe_{i}",
                    node_name="probe",
                    payload={"operation": "probe", "file_path": str(good_mp4)},
                )
            )
            for i in range(6)
        ]
    )
    assert media_provider.pool.peak_workers <= 2
    meta = probe_results[0].data
    assert 1.85 <= meta["duration_sec"] <= 2.15
    assert meta["width"] == 320 and meta["height"] == 240
    assert meta["has_video"] is True and meta["has_audio"] is True

    # 4) 合规视频实跑响度检测（ebur128）与 gate_check 放行
    loudness = await media_provider.pool.measure_loudness(good_mp4)
    assert -16.0 <= loudness["integrated_lufs"] <= -12.0
    assert loudness["true_peak_dbtp"] is not None and loudness["true_peak_dbtp"] <= -1.0

    gate_ok = await media_provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS,
            run_id="m_gate_ok",
            node_name="gate",
            payload={"operation": "gate_check", "file_path": str(good_mp4), "enforce": True},
        )
    )
    assert gate_ok.data["passed"] is True
    assert gate_ok.data["blocking_issues"] == []

    quiet_mp4 = tmp_path / "quiet.mp4"
    subprocess.run(
        [ffmpeg, "-i", str(good_mp4), "-c:v", "copy", "-af", "volume=-7dB", str(quiet_mp4)],
        check=True, capture_output=True,
    )
    failed = await media_provider.pool.gate_check(quiet_mp4)
    assert not failed["passed"]
    repaired = await media_provider.invoke(
        CapabilityRequest(
            capability=CapabilityType.MEDIA_PROCESS, run_id="repair_quiet", node_name="gate",
            payload={"operation": "gate_check", "file_path": str(quiet_mp4), "repair_loudness": True},
        ),
    )
    output = Path(repaired.data["probe"]["path"])
    assert output != quiet_mp4 and output.is_file() and quiet_mp4.is_file()
    assert repaired.data["passed"] and repaired.data["loudness_repair"]["original_path"] == str(quiet_mp4)
    assert (await media_provider.pool.gate_check(output))["passed"]

    # 5) 静音视频实跑 silencedetect 与 gate_check 硬拦截（抛出 GateCheckFailedError）
    sil = await media_provider.pool.detect_silence(silent_mp4, min_duration_sec=0.5)
    assert sil["max_silence_sec"] >= 1.8

    with pytest.raises(GateCheckFailedError) as exc_info:
        await media_provider.invoke(
            CapabilityRequest(
                capability=CapabilityType.MEDIA_PROCESS,
                run_id="m_gate_fail",
                node_name="gate",
                payload={
                    "operation": "gate_check",
                    "file_path": str(silent_mp4),
                    "max_silence_sec": 1.0,
                    "enforce": True,
                    "repair_loudness": True,
                },
            )
        )
    issues_joined = ";".join(exc_info.value.report["blocking_issues"])
    assert "abnormal_silence" in issues_joined
    assert "loudness_out_of_range" in issues_joined


# =============================================================================
# 5. FastAPI 控制面 + registry.yaml 热加载（禁明文 Key）+ 自定义插件扫描 + SSE 实时流
# =============================================================================
async def test_fastapi_control_plane_batch_approvals_hot_reload_and_sse(tmp_path: Path) -> None:
    # 准备自定义插件目录 plugins/custom/demo_plugin.py
    custom_dir = tmp_path / "custom_plugins"
    custom_dir.mkdir(parents=True)
    (custom_dir / "demo_plugin.py").write_text(
        textwrap.dedent(
            """
            from kernel.models import CapabilityRequest, CapabilityResult
            from transports.base import BaseProvider

            class CustomDemoProvider(BaseProvider):
                name = "custom.demo"
                async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
                    return CapabilityResult(status="completed", provider=self.name, data={"custom": True})
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )

    loaded_custom = load_custom_providers(custom_dir)
    assert "custom.demo" in loaded_custom

    # 验证生产仓库自带的 plugins/registry.yaml 无明文密钥且可正常解析挂载
    repo_registry = Path(__file__).resolve().parent.parent / "plugins" / "registry.yaml"
    prod_router = CapabilityRouter(registry_path=repo_registry)
    ver_prod = sync_router_from_registry(prod_router, custom_dir=None)
    assert ver_prod == 1
    assert "local.ffmpeg_pool" in prod_router.get_status()["providers"]

    # 创建隔离的测试 registry.yaml 与控制面 App
    reg_file = tmp_path / "registry.yaml"
    reg_file.write_text(
        textwrap.dedent(
            """
            providers:
              local.ffmpeg_pool:
                type: media_pool
                max_workers: 2
            routes:
              llm.chat:
                - custom.demo
              media.process:
                - local.ffmpeg_pool
            concurrency_limits:
              custom.demo: 5
              local.ffmpeg_pool: 2
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )

    cp_app = create_control_plane_app(
        db_path=tmp_path / "cp.db",
        registry_path=reg_file,
        memory_dir=tmp_path / "mem",
        custom_plugins_dir=custom_dir,
    )
    rt = cp_app.state.runtime
    rt.router.register_provider("mock.fast", MockSuccessProvider("mock.fast"))

    # 注册两条测试工作流：1) 批量直通工作流  2) 带人工审批断点工作流
    batch_graph = WorkflowGraph("batch_demo", entry_node="step1")

    @batch_graph.node("step1")
    async def step1(ctx: ExecutionContext) -> NodeOutcome:
        res = await ctx.executor.execute(
            CapabilityRequest(
                capability=CapabilityType.LLM_CHAT,
                run_id=ctx.run_id,
                node_name="step1",
                payload={"idx": ctx.state["idx"]},
                idempotent=False,
            ),
            ctx.budget,
        )
        ctx.state["used_provider"] = res.provider
        return NodeOutcome(next_node=None)

    approval_graph = WorkflowGraph("gated_demo", entry_node="gate_step")

    @approval_graph.node("gate_step")
    async def gate_step(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["gated"] = True
        return NodeOutcome(
            next_node="after_gate",
            pause_for_approval=True,
            approval_reason="请确认放行高成本视频生成",
            approval_payload={"cost_estimate": 2.5},
        )

    @approval_graph.node("after_gate")
    async def after_gate(ctx: ExecutionContext) -> NodeOutcome:
        ctx.state["finished"] = True
        return NodeOutcome(next_node=None)

    rt.scheduler.register_graph(batch_graph)
    rt.scheduler.register_graph(approval_graph)

    async with cp_app.router.lifespan_context(cp_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cp_app),
            base_url="http://controlplane.local",
        ) as client:
            # 1) 健康检查与初始路由状态
            r_health = await client.get("/api/v1/health")
            assert r_health.status_code == 200
            assert r_health.json()["status"] == "ok"
            assert r_health.json()["router"]["routes"]["llm.chat"] == ["custom.demo"]

            # 2) SSE 实时事件流订阅（并发订阅并在批量提交时实时收到事件）
            async def consume_two_sse_events() -> list[dict[str, Any]]:
                received: list[dict[str, Any]] = []
                async with client.stream("GET", "/api/v1/events/stream?max_events=2") as resp:
                    assert resp.status_code == 200
                    async for line in resp.aiter_lines():
                        if line.startswith("data: "):
                            received.append(json.loads(line.removeprefix("data: ")))
                return received

            sse_task = asyncio.create_task(consume_two_sse_events())
            await asyncio.sleep(0.02)

            # 3) 批量提交任务接口 POST /api/v1/runs/batch
            r_batch = await client.post(
                "/api/v1/runs/batch",
                json={"workflow": "batch_demo", "items": [{"idx": 1}, {"idx": 2}, {"idx": 3}]},
            )
            assert r_batch.status_code == 200
            batch_body = r_batch.json()
            assert batch_body["submitted"] == 3
            await rt.scheduler.wait_all()

            sse_events = await asyncio.wait_for(sse_task, timeout=5.0)
            assert len(sse_events) == 2
            assert all("run_id" in ev and "event_type" in ev for ev in sse_events)

            for item in batch_body["runs"]:
                detail = (await client.get(f"/api/v1/runs/{item['run_id']}")).json()
                assert detail["status"] == RunStatus.DONE.value
                assert detail["state"]["used_provider"] == "custom.demo"
                traces = (await client.get(f"/api/v1/runs/{item['run_id']}/traces")).json()
                assert any(t["event_type"] == "run_completed" for t in traces)

            # 4) 在线热切路由 API PATCH /api/v1/plugins/routing -> 下次任务立即切换到 mock.fast
            r_patch = await client.patch(
                "/api/v1/plugins/routing",
                json={"capability": "llm.chat", "provider_chain": ["mock.fast"]},
            )
            assert r_patch.status_code == 200
            r_single = await client.post(
                "/api/v1/runs",
                json={"workflow": "batch_demo", "initial_state": {"idx": 99}},
            )
            await rt.scheduler.wait_all()
            single_detail = (await client.get(f"/api/v1/runs/{r_single.json()['run_id']}")).json()
            assert single_detail["state"]["used_provider"] == "mock.fast"

            # 5) 审批放行与审批驳回闭环
            r_apr_pass = await client.post("/api/v1/runs", json={"workflow": "gated_demo"})
            await rt.scheduler.wait_all()
            apr_run_1 = r_apr_pass.json()["run_id"]
            assert (await client.get(f"/api/v1/runs/{apr_run_1}")).json()["status"] == "WAITING_APPROVAL"

            pending = (await client.get("/api/v1/approvals?status=PENDING")).json()
            apr_id_1 = next(a["approval_id"] for a in pending if a["run_id"] == apr_run_1)
            r_decide_ok = await client.post(
                f"/api/v1/approvals/{apr_id_1}",
                json={"approved": True, "note": "批准生成"},
            )
            assert r_decide_ok.status_code == 200
            await rt.scheduler.wait_all()
            assert (await client.get(f"/api/v1/runs/{apr_run_1}")).json()["status"] == "DONE"

            r_apr_reject = await client.post("/api/v1/runs", json={"workflow": "gated_demo"})
            await rt.scheduler.wait_all()
            apr_run_2 = r_apr_reject.json()["run_id"]
            pending_2 = (await client.get("/api/v1/approvals?status=PENDING")).json()
            apr_id_2 = next(a["approval_id"] for a in pending_2 if a["run_id"] == apr_run_2)
            await client.post(
                f"/api/v1/approvals/{apr_id_2}",
                json={"approved": False, "note": "预算驳回"},
            )
            assert (await client.get(f"/api/v1/runs/{apr_run_2}")).json()["status"] == "CANCELLED"

            # 6) 跨模型会话热切换 API
            r_sess = await client.patch(
                "/api/v1/sessions/sess_ui_01/model",
                json={"active_model": "grok.3"},
            )
            assert r_sess.status_code == 200
            assert (await client.get("/api/v1/sessions/sess_ui_01")).json()["active_model"] == "grok.3"

            # 7) registry.yaml 明文密钥安全门控拦截测试（写入明文 api_key 必须返回 400）
            reg_file.write_text(
                textwrap.dedent(
                    """
                    providers:
                      bad.leaked:
                        type: openai_compat
                        model: test
                        base_url: https://example.com/v1
                        api_key: sk-plaintext-forbidden
                    routes: {}
                    """
                ).strip()
                + "\n",
                encoding="utf-8",
            )
            r_bad_reload = await client.post("/api/v1/plugins/reload")
            assert r_bad_reload.status_code == 400
            assert "plaintext field 'api_key' is forbidden" in r_bad_reload.json()["detail"]
