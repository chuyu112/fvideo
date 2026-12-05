# Grok Build (`grok` CLI) 接入 `fvideo` 微内核平台执行指南

> **适用执行者**：Codex (`GPT-6.2-Sol`) 或本地开发 Agent  
> **目标**：将 xAI 官方 **Grok Build CLI (`grok`)** 以**合规官方子进程**方式接入 `fvideo` 微内核平台（与现有 `codex.local`、`agy.*` 完全同构），支持在 `FVideo.app` 左上角大模型下拉框热切换 Grok 模型，并保持跨模型上下文零丢失（由 `ContextCompiler` 动态编译）。

---

## 0. 必须严格遵守的工程与合规红线

1. **微内核冻结原则**：严禁修改 `kernel/` 下任何文件写入 `grok` / `xai` 等厂商硬编码（`tests/test_phase1_kernel.py::test_kernel_freeze_rule_no_vendor_hardcoding` 会强制拦截）。
2. **合规红线**：
   - 仅允许以子进程调用官方 `grok` 二进制；
   - **严禁**读取/解析/打印 `~/.grok/` 中的任何凭证或 token 文件；
   - **严禁**接入任何第三方逆向封装（如 `grok-bot-cli`）或非公开网页协议。
3. **先实测、后写码**：不同版本 `grok` CLI 的无头参数、JSON 输出包络与模型名可能微调。**必须先完成阶段 1 的实机探针并核对真实 `--help` 与真实 stdout JSON 结构**，再编写解析器。
4. **保持向后兼容**：`plugins/registry.yaml` 中 `llm.structured` 与 `llm.chat` 的首位路由保持 `codex.local`，将 `grok.build` 挂在备用链中，并可通过 `preferred_provider="grok.build"` 按需显式路由。


> **阶段一实测勘误（2026-12-05）**：官方安装脚本在本环境装到 `grok 1.0.104 (c886b8920efa)`。`--help` 没有 `--no-auto-update`。默认模型按未登录 `grok models` 取 `grok-4.6`。`grok.3` 继续作为关闭的云端 OpenAI 兼容预留，不并入 `grok.build`。成功补全的 JSON 包络还没有登录后的实样，见 [docs/cli_commands.md](cli_commands.md)。

---

## 1. 阶段一：安装 `grok` CLI、核对真实参数与登录授权

### 1.1 安装与 PATH 检查
```bash
which grok || ls -la ~/.grok/bin/grok
```
如未安装，执行官方安装脚本：
```bash
curl -fsSL https://x.ai/cli/install.sh | bash
```
安装完成后确认二进制路径（通常在 `~/.grok/bin/grok`）：
```bash
export PATH="$HOME/.grok/bin:$PATH"
grok --version
```

### 1.2 探查真实命令与参数（必做，禁止猜参数）
依次运行并记录真实输出：
```bash
grok --help
grok login --help
grok auth --help 2>/dev/null || true
```
重点确认以下 5 项真实参数（已用官方 `grok 1.0.104`，commit `c886b8920efa`，核对；所有者 Mac 上同一 commit 显示为 `grok 2.0.13`）：
1. **无头单次模式参数**：是 `-p` / `--single [PROMPT]`。省略 prompt 时从 stdin 读取；空 stdin 立刻失败：`grok: -p -: prompt is empty`。
2. **禁用自动更新参数**：`--help` **没有** `--no-auto-update`。接入命令不要传这个 flag。
3. **结构化输出参数**：`--output-format json`。`--json-schema <SCHEMA>` 收的是内联 JSON，不是文件路径。
4. **模型指定参数**：`-m` / `--model`。未登录 `grok models` 的默认模型是 `grok-4.6`，并列出 `grok-4.5`。`grok-4.7` 只出现在帮助文本里，登录后还要再跑一次 `grok models`。
5. **只读 / 禁写护栏**：不要传 `--always-approve`。纯文本预设使用 `--max-turns 1 --no-memory --no-subagents --no-plan --disable-web-search --permission-mode dontAsk`，并在空临时目录执行。登录后仍需确认 `dontAsk` 不会改答案形态。

### 1.3 登录状态检查与人工授权暂停点
检查当前登录状态（如无独立 `status` 子命令，可用一次极简只读探针验证）：
```bash
printf 'Reply with ONLY valid JSON: {"ok": true}' | grok --output-format json --max-turns 1 -p
```
未登录时 exit 1，stdout 为 `{"type":"error","message":"Not signed in..."}`。没有独立的 `grok auth` 子命令；登录态用 `grok models`（未登录会打印 `You are not authenticated.`，不读 `~/.grok` 凭证）。
- **若返回未登录 / 401 / 需授权**：**必须暂停并提示用户**在终端执行 `grok login`（无浏览器环境执行 `grok login --device-auth`）完成授权，确认通过后再继续阶段二。
- 实测结论写入 [docs/cli_commands.md](cli_commands.md)。成功 JSON 包络仍缺一条已登录 stdout，解析器按 CLI 文档里的 `structured_output` / `result` 做了兼容。

---

## 2. 阶段二：传输层接入（`transports/`）

### 2.1 修改 [transports/cli_runner.py](../transports/cli_runner.py)

1. **`resolve_cli_binary(binary: str)`**（约第 24–47 行）：
   - 增加 `grok` 专属解析逻辑（`FVIDEO_GROK_BIN`、`~/.grok/bin/grok`、`~/.local/bin/grok`）：
     ```python
     if binary == "grok":
         preferred = [
             os.environ.get("FVIDEO_GROK_BIN"),
             str(Path.home() / ".grok" / "bin" / "grok"),
             str(Path.home() / ".local" / "bin" / "grok"),
         ]
         for p in preferred:
             if p and _safe_executable(p):
                 return p
     ```
   - 注意所有 `Path.is_file()` 调用保持 `OSError` 防护（兼容沙箱环境）。

2. **新增解析器 `parse_grok_print_output(raw: CliRawOutput, req: CapabilityRequest) -> dict[str, Any]`** 并注册到 `BUILTIN_PARSERS["grok_print"]`（约第 147–151 行）：
   - 按阶段一实测得到的真实 `grok --output-format json` 包络结构解析：
     - `raw.exit_code != 0`：
       - 若 stderr / stdout 含认证、登录、订阅、额度耗尽等关键字（`unauthorized` / `login` / `auth` / `quota` / `subscription` / `401` / `403`）→ 抛 `NonRetryableTransportError`；
       - 其余瞬时错误（超时、网络波动、429 限流）→ 抛 `RetryableTransportError`。
     - 兼容两种常见 JSON 输出形态：
       1. 外层 CLI 包络（如 `{"result": "...", "content": "...", "structured_output": {...}}`）：优先提取 `structured_output`，否则提取最终文本字段再做 `json.loads`（兼容去除 ```` ```json ... ``` ```` 代码块围栏）；
       2. 若外层直接就是目标 JSON dict：直接返回。
     - 当 `req.output_schema` 存在但解析不到合法 JSON dict 时，抛 `RetryableTransportError`（交由 `GuardedExecutor` 最多重试 2 次）。
     - 若包络中存在非空拒绝/失败字段（如 `error`、`denied_actions`），按错误类型抛出 `NonRetryableTransportError` 或 `RetryableTransportError`。

3. **新增工厂方法 `CliSubprocessProvider.for_grok_print(...)`**（仿照 `for_agy_print` / `for_codex_exec`，约第 240–280 行）：
   ```python
   @classmethod
   def for_grok_print(
       cls,
       *,
       name: str = "grok.build",
       binary: str = "grok",
       model: str | None = None,
       timeout_sec: float = 360.0,
   ) -> CliSubprocessProvider:
       cmd = [
           binary,
           "--output-format", "json",
           "--max-turns", "1",
           "--no-memory",
           "--no-subagents",
           "--no-plan",
           "--disable-web-search",
           "--permission-mode", "dontAsk",
       ]
       if model:
           cmd.extend(["-m", model])
       # 实测：`-p` 不带参数时从 stdin 读 prompt。不要把 prompt 拼进 argv，也不要传不存在的 `--no-auto-update`。
       cmd.append("-p")
       return cls(
           name=name,
           command=cmd,
           parser="grok_print",
           stdin_field="prompt",
           use_output_file=False,
           timeout_sec=timeout_sec,
       )
   ```
   > **长提示词**：拾花集 2.1 导演提示词经常超过 8KB–20KB。实测 `-p` 省略参数时读取 stdin（命令行上的 prompt 不会再拼接 stdin），因此 `stdin_field="prompt"`，避免 ARG_MAX。`--prompt-file` 同样可用，当前预设没有用它。

4. **运行时模型热覆写 `_apply_runtime_overrides(...)`**（约第 292–326 行）：
   - 当 `self.parser_name == "grok_print"` 且 `override_model` 非空时，动态替换或插入 `["-m", override_model]`。

5. **纯净空目录隔离（防止读入仓库架构文档污染上下文）**（约第 358 行）：
   - 将 `if effective_cwd is None and self.parser_name in {"agy_print", "codex_exec"} and not req.input_files:`
     扩展为 `{"agy_print", "codex_exec", "grok_print"}`。
   - 这样纯文本/结构化文案生成时，`grok` 不会读取整个仓库的 `AGENTS.md` / `GEMINI.md`，首字节延迟和 Token 消耗大幅下降。

6. **不要传 `--json-schema`**：
   - 这个 flag 在 `--help` 里存在，但已登录的 Cursor 托管会话会直接拒绝：`outputSchema (--json-schema) does not apply to Cursor-managed inference`。
   - `output_schema` 非空时，把 JSON Schema 追加到 prompt 末尾。最终仍由 `kernel/guard.py` 做严格的 `jsonschema` 校验。

### 2.2 修改 [transports/registry_loader.py](../transports/registry_loader.py)
在 `if kind == "cli":` 分支（约第 63–94 行）新增：
```python
elif preset == "grok_print":
    prov = CliSubprocessProvider.for_grok_print(
        name=name,
        binary=str(spec.get("binary", "grok")),
        model=spec.get("model"),
        timeout_sec=float(spec.get("timeout_sec", 360.0)),
    )
```

---

## 3. 阶段三：声明式路由与模型目录接入

### 3.1 修改 [plugins/registry.yaml](../plugins/registry.yaml)
1. 在 `providers:` 的本地官方 CLI 区块新增：
   ```yaml
   grok.build:
     type: cli
     enabled: true
     preset: grok_print
     binary: grok
     model: grok-4.6 # 未登录 `grok models` 的默认模型；grok-4.7 仍可在下拉框显式选择
     timeout_sec: 360
   ```
2. 在 `routes:` 下：
   - `llm.structured`: 将 `grok.build` 追加到 `agy.neon4` 之后、`kimi.k2` 之前（保持 `codex.local` 为第 1 项）；
   - `llm.chat`: 同样将 `grok.build` 追加到 `agy.neon4` 之后、`kimi.k2` 之前。
3. 在 `concurrency_limits:` 下新增：
   ```yaml
   grok.build: 3
   ```

### 3.2 修改 [workflows/shihuaji_assets.py](../workflows/shihuaji_assets.py)
1. 新增 `GROK_BUILD_MODEL_CATALOG`（按阶段一实测的真实模型 slug 填写，例如 `grok-4.7`、`grok-4.6`）：
   ```python
   GROK_BUILD_MODEL_CATALOG: list[dict[str, Any]] = [
       {
           "id": "grok:grok-4.7",
           "slug": "grok-4.7",
           "provider": "grok_build",
           "name": "Grok 4.7 (Grok Build)",
           "efforts": ["medium", "high"],
           "default_effort": "high",
       },
   ]
   ```
2. 在 `resolve_llm_route(...)`（约第 560–588 行）中新增分支：
   ```python
   if raw.startswith("grok:") or raw == "grok.build":
       grok_slug = raw.removeprefix("grok:")
       if grok_slug == "grok.build" or not grok_slug:
           grok_slug = GROK_BUILD_MODEL_CATALOG[0]["slug"]
       return "grok.build", grok_slug, eff, f"Grok Build · {grok_slug}"
   ```
3. 在 `list_llm_models(active_router_providers=...)`（约第 591 行）中：当 `active_router_providers is None or "grok.build" in active_router_providers` 时，将 `GROK_BUILD_MODEL_CATALOG` 合并进返回列表，让 `FVideo.app` 左上角大模型下拉框自动出现 Grok Build 模型并支持热切换。

---

## 4. 阶段四：Studio 控制面 API 与 `FVideo.app` UI 接入

### 4.1 后端状态检测与登录路由（[server/studio_api.py](../server/studio_api.py) & [server/app.py](../server/app.py)）
1. 在 `transports/cli_runner.py`（或新建轻量辅助模块 `plugins/custom/grok_auth.py`）提供两个函数：
   - `check_grok_auth() -> dict[str, Any]`：检查 `resolve_cli_binary("grok")`、`grok --version` 以及官方登录态查询命令（绝不读 `~/.grok` 密钥文件！），返回 `{installed, logged_in, binary, version, detail}`；
   - `run_grok_login(device_auth: bool = False) -> dict[str, Any]`：调用 `grok login`（或 `--device-auth`）唤起浏览器授权并返回最新 `check_grok_auth()` 结果。
2. 在 `GET /api/v1/studio/bootstrap`（[server/studio_api.py](../server/studio_api.py)）的 `tools` 字段中并行检查并加入 `"grok": grok_info`。
3. 新增 `POST /api/v1/studio/grok/login` 端点（参考 `/flova/login` 写法）。
4. 升级 `STUDIO_API_BUILD`（[server/app.py](../server/app.py) 与 [EngineBridge.swift](../macos/Sources/FVideoApp/EngineBridge.swift) 同步 +1，例如 `"2026.12.05.5"`），确保重开 `FVideo.app` 时自动热重启旧后台。

### 4.2 `FVideo.app` 轻量前端接入（保持 0% 后台 CPU 占用）
- [macos/Sources/FVideoApp/Models.swift](../macos/Sources/FVideoApp/Models.swift)：
  - `ToolHealth` 新增 `grokInstalled: Bool = false`、`grokLoggedIn: Bool = false`、`grokDetail: String = "检查中…"`。
- [macos/Sources/FVideoApp/EngineBridge.swift](../macos/Sources/FVideoApp/EngineBridge.swift)：
  - 新增 `@Published var isLoggingInGrok: Bool = false`；
  - `refreshEnvironment()` 解析 `tools["grok"]`；
  - 新增 `triggerGrokLogin()` 调用 `POST /api/v1/studio/grok/login`；
  - `activeLLMBadgeText` 支持识别 `provider == "grok_build"` 显示简洁徽标（如 `Grok 4.7`）。
- [macos/Sources/FVideoApp/ContentView.swift](../macos/Sources/FVideoApp/ContentView.swift)：
  - 顶部状态栏在 `Flova` 旁边新增 `Grok 已登录` 胶囊 / `登录 Grok` 按钮（仅在 `grokInstalled` 或未登录时显示，保持简洁）。
- [scripts/setup_new_mac.sh](../scripts/setup_new_mac.sh)：
  - 第 3 步可选 CLI 检查中追加 `grok` 检测行与官方安装命令提示。

---

## 5. 阶段五：单测、回归校验与交付验收

### 5.1 新增单测文件 `tests/test_phase4f_grok_build.py`
使用伪造的可执行 `grok` 脚本（参考 [tests/test_phase4e_flova_cli.py](../tests/test_phase4e_flova_cli.py)），必须覆盖以下 6 项：
1. `resolve_cli_binary("grok")` 优先识别 `FVIDEO_GROK_BIN`；
2. `grok_print` 正常返回结构化 JSON（含纯 JSON 与 Markdown 代码块包裹 JSON 两种情况）；
3. `grok_print` 运行时 `-m` 模型热覆写生效，且纯文本任务自动隔离到空临时 `cwd`；
4. 认证/订阅/额度报错（401 / unauthorized / quota）抛出 `NonRetryableTransportError`；非法 JSON 或瞬时错误抛出 `RetryableTransportError`；
5. `resolve_llm_route("grok:grok-4.7")` 与 `list_llm_models()` 正确路由到 `grok.build`；
6. Studio API `/api/v1/studio/bootstrap` 正确暴露 `tools.grok` 与 `llm_models` 中的 Grok 条目。

同时更新 [tests/test_phase4a_plugin_wiring.py](../tests/test_phase4a_plugin_wiring.py) 中关于 `grok.build` 已挂载的断言。

### 5.2 验收命令清单（全部通过才算完成）
```bash
# 1. 代码规范检查（必须 0 错误）
.venv-platform/bin/ruff check transports plugins/custom workflows server tests/test_phase4a_plugin_wiring.py tests/test_phase4f_grok_build.py

# 2. 全量回归测试（含微内核冻结校验，必须 100% 通过）
.venv-platform/bin/pytest \
  tests/test_phase1_kernel.py \
  tests/test_phase4a_plugin_wiring.py \
  tests/test_phase4c_studio_microkernel.py \
  tests/test_phase4d_jimeng_seed_audio.py \
  tests/test_phase4e_flova_cli.py \
  tests/test_phase4f_grok_build.py \
  -k "not test_unified_microkernel_studio_api_end_to_end" -vv

# 3. 重编原生 FVideo.app
bash scripts/build_macos_app.sh

# 4. 热重启后台守护进程并校验新版本与路由
.venv-platform/bin/python scripts/start_microkernel_daemon.py --replace-existing
sleep 2
curl -s http://127.0.0.1:18765/api/v1/health | python3 -m json.tool
```

---

## 6. 可选二期扩展：ACP 长连接（当前默认不做）

仅当未来出现「需要长会话流式工具审批回调」或「桌面端多步交互式编码代理」需求时，再在 `transports/` 新增独立 `acp_client.py` 挂载 `grok agent stdio`（JSON-RPC over stdio）。对于 `fvideo` 当前的文案生成、拉片分析与独立质检，第一档 `grok_print` 无头子进程已完全满足需求，且进程隔离更干净、不会常驻占用内存。
