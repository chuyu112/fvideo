# FVideo 1.2.1 剪辑工作台

## 从任务进入

打开项目根目录的 `FVideo.app`。在任务的表格、画廊、卡片、右侧预览或放大播放页点「视频剪辑」，会直接打开随 FVideo 安装的 Editroom 窗口。FVideo 留在后台，负责管理任务和保存成片。打开预览中的配乐版会剪当前播放的版本。

首次打开时，FVideo 复制本地视频，继承画幅和帧率，载入原音轨和旧工具已保存的音画分割点，匹配任务 SRT 或同名的 `_zh.srt`、`_en.srt`。以输出路径、修改时间、文件大小、字幕内容和分割点区分版本。已知道原片带 ASS 压制字幕时会跳过自动导入。若画面本身已经压字，用任务旁的「…」或右键菜单选「从视频打开，不导入字幕」可以避免二次叠字。

- 单击 V1、A1 等轨道编号或选中一个片段，移动播放头，按 ⌘K。只分割选中的范围。选中片段后单独切画面，会选中新切出的右段，按 Delete 不会删除未切的原声。只选轨道编号时可以移动播放头连续切。双击轨道编号仍可改名。
- 选中视频轨道，使用时间轴加号菜单或轨道右键菜单插入 3 秒图片或同轨追加视频。插图会后移这一轨的后续画面。原音轨、字幕和其他轨道保持各自的时间位置，需自行检查片尾和字幕同步。
- Fit 菜单可选预览位置。默认竖屏靠左、横屏居中。
- 单语 SRT 导入可编辑文字轨，双语 SRT 分为「中文字幕」「英文字幕」两条轨道。允许两条轨道使用不同时间。每个 SRT 同一轨内不能重叠，支持 UTF-8 和带 BOM 的 UTF-16，每个文件上限 8 MB。超出片尾的字幕会裁切。
- 单独打开配乐版时，只读取这版视频同名的字幕文件。剪短主片后的时间码不会套用到另一版视频上。回传后审片使用当前任务成片，旧版审片结果不会覆盖新版。

## 保存和继续剪辑

| 操作 | 结果 |
| --- | --- |
| ⌘S | 保存当前可编辑工程，不切换 FVideo 任务播放文件 |
| 保存成片 | 保存工程，渲染新 MP4，返回 FVideo 并自动更新该任务播放路径。原片和旧成片保留 |
| Export | 按 Editroom 自选参数独立导出，不更新任务 |
| FVideo 任务菜单的「导入已导出的成片」 | 手动选择一个 MP4、MOV 或 M4V，作为独立的新成片。手动导入无法推断原剪辑工程 |
| 本地工程 | 按保存时间找回工程和素材副本，也可拖入本地视频、视频加 SRT 或单独的 .room |

任务绑定的「保存成片」保留工程路径。再次点同一任务的「视频剪辑」，会回到上次保存的多轨工程。保存时会读取名为「字幕」「中文字幕」「英文字幕」的可见文字轨，按成片时间保存 SRT。不要把品牌标题放到这些轨上。改名或隐藏后，这些轨道不会随成片生成字幕文件。

- 工程和素材副本在 `workspace/fvideo_app/editroom/`，成片在 `workspace/fvideo_app/outputs/成片/`。
- 保持 FVideo 运行。若已重启 FVideo，从任务列表再点一次「视频剪辑」重新连接。任务文件在另一个窗口发生变化时，旧工程回传会被拒绝。找到本地渲染文件后可按需手动导入。
- 每个受管工程只绑定一个任务。保存时校验工程内容，若渲染后又修改工程，请重新点「保存成片」。如提示没有收到回执，请先检查任务和成片目录，确认是否已经保存成功。
- 在任务里使用恢复原片、语音覆盖或其他会生成新版本的操作，之后剪辑会使用当前任务版本。原来的多轨工程仍在「本地工程」中。旧视频中已经烧录的字幕、已经混合的音轨或已经合成的图层无法直接还原成分轨素材。

## FVideo 工具

Editroom 顶栏的「FVideo 工具」可直接复制语音工作台的已有录音到工程素材库，拖到目标音轨即可使用。菜单也可打开原有的素材、画面调整、合并、智能字幕、双语翻译、去字幕、语音覆盖、人声分离、贴纸、特效、恢复原片及分享功能。任务右键和画廊的「…」也能进入这些工具。

这些工具处理 FVideo 当前成片。若要处理刚剪过的内容，先点「保存成片」。完成 FVideo 后期处理并关闭工具窗口后，再从任务列表打开新版本。历史任务和 TVC 仍遵守原有本地后期限制。未配置的付费功能不会因打开工程自动提交。

## 本地自动化

可直接使用打包的 Editroom 命令行创建和渲染工程。输出路径应不存在。指令不会启动模型、上传或发布。命令行工程引用给定视频，请保留素材。

```sh
editor="$PWD/FVideo.app/Contents/Helpers/Editroom.app/Contents/MacOS/Editroom"
"$editor" --fvideo-project input.mp4 cut.room --srt zh.srt --srt-en en.srt --splits cuts.json
"$editor" --fvideo-render cut.room final.mp4
```

三个选项均可省略。分割点文件使用秒数，例如 `{"video":[3,8,11],"audio":[3,11]}`。导入和渲染成功时退出码为 0。需要自动回传时，沿用本地 `POST /api/v1/studio/batches/{run_id}/jobs/{job_id}/post-edit`，指定 `operation=import_editroom`、`replacement_path`、`expected_output_path` 和 `save_final=true`。回传受管工程时，还应传入 `editroom_project_path` 和渲染开始时该工程文件的 SHA-256 小写十六进制值 `editroom_project_sha256`。这一步只更新指定任务，运行中或版本已变化的任务会拒绝保存。

## 构建和验证

在 Apple 芯片、macOS 14 以上、完整 Xcode、Python 3 和 FFmpeg 环境运行 `scripts/build_macos_app.sh`。打包使用 [Editroom 固定版本](https://github.com/robbietilton/Editroom/tree/d6427de6c4b187e712a49e058fef199cccad85e6)，校验压缩包 SHA-256 后在 `macos/.build` 中适配。上游 MIT 许可保存在助手的 `Contents/Resources/Editroom-LICENSE.txt`。不内置 Sparkle 和 FFmpeg，默认关闭 MCP 监听。部分界面沿用上游英文。旧系统没有助手时沿用原剪辑窗口。

安装前验证应用及助手签名，旧应用保留在 `workspace/fvideo-app-backups/`。也可通过 `scripts/package_editroom_preview.sh` 另存独立预览。预览版仅管理本地工程，不创建任务回传连接。应用为本地签名，未做 Apple 公证。

```sh
scripts/ensure_editroom.sh
swift test --package-path macos
.venv-platform/bin/python -m pytest -q tests/test_task_*.py tests/test_editroom*.py tests/test_studio_history.py tests/test_studio_subtitle_download.py
```
