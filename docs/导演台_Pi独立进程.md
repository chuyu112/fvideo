# 导演台：独立 Pi 对话进程

右侧对话框不再走 `studio_chat_send`。它是一个单独的 Node 进程，用 Pi 1.8.0（`@earendil-works/pi-coding-agent`、`pi-agent-core`、`pi-ai`）守住同一段对话。Studio 后台重启、重新编译，都不会把这段对话清掉。

## 在 Mac 上怎么跑

需要 Node.js 22 或更新版本。

```bash
# 第一次会安装 director/ 里的依赖，并保证只有一个进程
bash scripts/start_director.sh

# 停掉进程。会话文件还留在 workspace/fvideo_app/director_pi/
bash scripts/cleanup_director.sh

# 编译 App。打开后会自己调用 start_director.sh
bash scripts/build_macos_app.sh
```

导演台听 `127.0.0.1:18766`。左侧 Studio 仍是 `127.0.0.1:18765`。

界面上的「导演模型 / 推理档」就是 Pi 这一轮用的模型。推理档原样传给本机 CLI，`xhigh` 不会被改成 `high`。左侧文案模型仍写在 `copy_model_selection.json`，右侧写在 `director_model_selection.json`。换模型时只保留通用的角色、正文和工具调用，不把上一家的思考签名或私有会话号交给新模型。

## 和左侧的关系

平时没有任何关系。Pi 不读左侧的文件，也没有随时可调用的只读工具。

模型用工具调用决定这一轮是不是任务：

- 纯聊天：直接回答。问种水、问规则，不会打到 18765。
- 问导演台自己现在用什么模型：只看本进程里的选择。
- 问左侧（文案模型、最近一批、队列）：`query_left`，一次 HTTP，答完即止。
- 改设置：`update_settings`，马上改，并在右侧说明改了什么。不会藏在闲聊里。
- 按拾花集 SOP 批量出片：`propose_dispatch`。只带用户明确说的市场、条数、衣柜。没说的字段用左侧 `left_panel_defaults.json` 和当前选择文件补上。条数对应每条独立成片的 `variants_per_region`，不把左侧的抽样次数一起改掉。
- 单张图、一条视频、一段音频：`propose_media`。这是导演台自己的工具，调用现有的 LibTV、即梦、Flova，不进入左侧批次。

拿不准就在右侧问一句，不派单。例如「再给我跑 3 条」没有市场，就先问市场。

## 确认卡和排队

批量出片和单次媒体都会先在右侧放确认卡。用户点确认之后才执行。

如果左侧已经有一批在跑，新的一批会排队，不会并行再开一批。确认卡上写了这句话。左侧用 `director_hold` 把后来的批次按住，当前批次结束后再放行。

任务的进度、日志和结果是右侧单独的状态消息，不写进 Pi 的对话。结束时最多补一行「系统记录」，方便接着问；细节要再问左侧。

## 旧文件

`pi_session.json` 和 `pi_chat_payload.json` 是 ADK 时期留下的，不再读取。启动脚本如果在 `workspace/fvideo_app/` 里发现它们，会挪到 `archive/pi_legacy/`。代码里不再写、也不再读这两个文件。当前模型只看界面选择文件和这一轮的选择，不从历史批次推断。

## 测试

```bash
node --test director/test/director.test.mjs
.venv-platform/bin/pytest tests/test_director_tasks.py -q
```

Swift 界面要在 macOS 上用 `bash scripts/build_macos_app.sh` 编译。只有 Command Line Tools、没有 Xcode 时，macOS 27 SDK 会把 SwiftUI 的 `@State` 编成宏，而命令行工具没有 SwiftUIMacros 插件。脚本会自动改用已安装的最新 MacOSX26.x SDK，并打一行说明。本仓库的检查环境没有 Mac SDK，所以 App 的点击路径没有在这里实机点过。
