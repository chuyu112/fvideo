import AppKit
import AVKit
import SwiftUI

struct SeedScoringVisionModelOption: Identifiable, Hashable {
    let id: String
    let provider: String
    let name: String
    let efforts: [String]
    let defaultEffort: String
}

struct SeedScoringTimelineItem: Identifiable {
    let id = UUID()
    let startSec: Double
    let endSec: Double
    let visualAction: String
    let emotion: String
    let sfxCue: String
    let bgmCue: String
}

struct SeedScoringHistoryItem: Identifiable {
    let id: String
    let createdAt: String
    let sourceVideo: String
    let outputVideo: String
    let mode: String
    let durationSec: Double
    let bgmPrompt: String
    let sfxPrompt: String
}

/// Standalone Seed Audio 1.5 Video Scoring & SFX Mini-Tool:
/// Step 1: Vision LLM analyzes video -> extracts timestamped BGM & SFX prompts
/// Step 2: FFmpeg separates original voice & builds silent 720p proxy video
/// Step 3: Silent video + timestamped prompts -> Seed Audio 1.5 generates music & foley
/// Step 4: FFmpeg sidechain-ducking mixes original voice back with lossless `-c:v copy`
struct SeedScoringPluginView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var rightTab: Int = 0 // 0 = 配置与流程, 1 = 历史成片
    @State private var showKimiApiSheet: Bool = false

    private func scoringEffortLabel(_ effort: String, isKimi: Bool) -> String {
        if isKimi {
            return effort == "low" ? "low（瞬时模式 · 快速直出）" : "high（深度思考 · Thinking）"
        }
        switch effort {
        case "low": return "low（低 · 极速）"
        case "medium": return "medium（中 · 均衡）"
        case "high": return "high（高 · 推荐）"
        case "xhigh": return "xhigh（超高 · 深思）"
        default: return effort
        }
    }

    private var currentVisionBadge: String {
        let spec = vm.currentSeedScoringVisionSpec
        let shortName = spec.name
            .replacingOccurrences(of: "（推荐）", with: "")
            .replacingOccurrences(of: "（轻量快速）", with: "")
            .replacingOccurrences(of: "（多模态看片）", with: "")
        if spec.efforts.isEmpty {
            return shortName
        }
        return "\(shortName) · \(vm.seedScoringReasoningEffort)"
    }

    @ViewBuilder var body: some View {
        if vm.runwayScoringOnly {
            runwayEditor
        } else {
            standardEditor
        }
    }

    private var runwayEditor: some View {
        let source = URL(fileURLWithPath: vm.seedScoringVideoPath)
        let available = FileManager.default.isReadableFile(atPath: source.path)
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("即梦 Seed Audio 1.5", systemImage: "waveform").font(.title2.bold())
                Text("TVC 换配乐").foregroundStyle(.secondary)
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
                    .disabled(vm.isRenderingSeedScoring)
            }
            HStack {
                Label(source.lastPathComponent, systemImage: "film")
                    .lineLimit(1).truncationMode(.middle).help(source.path)
                Spacer()
                Button("播放原版") { NSWorkspace.shared.open(source) }.disabled(!available)
            }
            Divider()
            HStack(alignment: .top, spacing: 18) {
                VStack(alignment: .leading, spacing: 7) {
                    Text("原片分镜提示词").font(.headline)
                    Text("用于核对造型顺序与动作").foregroundStyle(.secondary).font(.callout)
                    ScrollView {
                        Text(vm.seedScoringStyleHint.isEmpty ? "未找到原始分镜" : vm.seedScoringStyleHint)
                            .textSelection(.enabled).lineSpacing(3)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(10)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
                }
                VStack(alignment: .leading, spacing: 7) {
                    Text("配乐提示词").font(.headline)
                    Text("随静音画面提交给即梦，可直接编辑").foregroundStyle(.secondary).font(.callout)
                    TextEditor(text: $vm.seedScoringBgmPrompt)
                        .font(.body).lineSpacing(3).scrollContentBackground(.hidden)
                        .disabled(vm.isRenderingSeedScoring)
                        .padding(8)
                        .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(.secondary.opacity(0.25)))
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            if !vm.seedScoringStatusMessage.isEmpty {
                Text(vm.seedScoringStatusMessage).textSelection(.enabled).lineLimit(3)
                    .foregroundColor(vm.seedScoringStatusIsError ? .red : .secondary)
            }
            HStack {
                if !vm.seedScoringOutputPath.isEmpty {
                    let result = URL(fileURLWithPath: vm.seedScoringOutputPath)
                    Button("播放配乐版") { NSWorkspace.shared.open(result) }
                    Button("在访达中显示") { NSWorkspace.shared.activateFileViewerSelecting([result]) }
                } else {
                    Text("保留原版，另存新配乐版。费用以即梦结算为准。").font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                if !vm.health.jimengLoggedIn {
                    Button("登录即梦") { vm.triggerJimengLogin() }.disabled(vm.isLoggingInJimeng)
                }
                if vm.isRenderingSeedScoring { ProgressView().controlSize(.small) }
                Button(vm.isRenderingSeedScoring ? "生成中…" : "确认生成配乐版") {
                    Task { await vm.renderSeedScoringVideo() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!available || vm.isRenderingSeedScoring ||
                          vm.seedScoringBgmPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 850, height: min(580, (NSScreen.main?.visibleFrame.height ?? 768) - 80))
        .interactiveDismissDisabled(vm.isRenderingSeedScoring)
    }

    private var standardEditor: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            HStack(spacing: 0) {
                leftPipelineColumn
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                Divider()
                rightConfigOrHistory
                    .frame(width: 340)
                    .frame(maxHeight: .infinity)
                    .background(Color(NSColor.controlBackgroundColor).opacity(0.45))
            }
        }
        .frame(width: 980, height: 670)
        .onAppear {
            Task { await vm.loadSeedScoringBootstrap() }
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack(spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "music.note.tv.fill")
                    .font(.title2)
                    .foregroundStyle(LinearGradient(colors: [.purple, .pink], startPoint: .topLeading, endPoint: .bottomTrailing))
                VStack(alignment: .leading, spacing: 1) {
                    Text("Seed Audio 1.5 视频配乐 & 音效工具")
                        .font(.headline.bold())
                    Text("① 大模型拆解带时间戳提示词 → ② 声画分离 → ③ 静音视频+提示词送 Seed Audio 1.5 → ④ 自动合回原语音")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
            }
            Spacer()
            HStack(spacing: 5) {
                Image(systemName: "brain.head.profile")
                    .font(.caption2)
                    .foregroundColor(.purple)
                Text(currentVisionBadge)
                    .font(.caption2.bold())
                    .lineLimit(1)
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(Color.purple.opacity(0.10))
            .clipShape(Capsule())

            if !vm.health.jimengLoggedIn && vm.seedScoringProvider == "jimeng.seed_audio_15" {
                Button(vm.isLoggingInJimeng ? "授权中…" : "先登录即梦") {
                    vm.triggerJimengLogin()
                }
                .buttonStyle(.borderedProminent)
                .tint(.purple)
                .controlSize(.small)
            }
            Button(action: { dismiss() }) {
                Image(systemName: "xmark.circle.fill")
                    .font(.title3)
                    .foregroundColor(.secondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color(NSColor.windowBackgroundColor))
    }

    // MARK: - Left 4-Step Pipeline Column

    private var leftPipelineColumn: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                // Step 0: Pick Video
                GroupBox(label: Label("选择待配乐视频（本地任意视频 / 当前批次成片）", systemImage: "film")) {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 10) {
                            Button(action: { vm.pickLocalVideoForSeedScoring() }) {
                                Label("选择本地视频…", systemImage: "folder.badge.plus")
                                    .font(.callout.bold())
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.large)

                            let allValidJobs: [(run: BatchRecord, job: BatchJob, videoPath: String)] = vm.batches
                                .sorted { $0.createdAt > $1.createdAt }
                                .flatMap { run in
                                    run.jobs.compactMap { j -> (BatchRecord, BatchJob, String)? in
                                        guard let out = j.outputPath,
                                              !out.isEmpty,
                                              FileManager.default.fileExists(atPath: out) else {
                                            return nil
                                        }
                                        return (run, j, out)
                                    }
                                }
                            if !allValidJobs.isEmpty {
                                Menu {
                                    ForEach(Array(allValidJobs.enumerated()), id: \.offset) { _, item in
                                        let j = item.job
                                        let fileName = URL(fileURLWithPath: item.videoPath).lastPathComponent
                                        let shortTitle = j.title.isEmpty ? fileName : String(j.title.prefix(16))
                                        let scoredTag = j.isScored ? " [🎵已配乐]" : ""
                                        Button("\(j.region) · \(shortTitle)\(scoredTag) — \(fileName)") {
                                            vm.seedScoringVideoPath = item.videoPath
                                            // Use the TVC export as a local file, without updating a script batch.
                                            vm.seedScoringRunId = item.run.isRunway ? "" : item.run.id
                                            vm.seedScoringJobId = item.run.isRunway ? "" : j.id
                                            vm.seedScoringOutputPath = ""
                                        }
                                    }
                                } label: {
                                    Label("从任务列表选择（\(allValidJobs.count)）", systemImage: "list.bullet.rectangle")
                                        .font(.callout)
                                }
                                .controlSize(.large)
                            }
                            Spacer()
                            if !vm.seedScoringVideoPath.isEmpty {
                                Text(URL(fileURLWithPath: vm.seedScoringVideoPath).lastPathComponent)
                                    .font(.caption.monospaced())
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                            }
                        }

                        HStack(spacing: 10) {
                            TextField("补充风格偏好（可选，例：东方新中式轻奢古筝钢琴，人声处克制柔和）", text: $vm.seedScoringStyleHint)
                                .textFieldStyle(.roundedBorder)
                                .font(.callout)
                                .controlSize(.large)
                            Button(action: {
                                Task { await vm.analyzeVideoForSeedScoring() }
                            }) {
                                HStack(spacing: 8) {
                                    if vm.isAnalyzingSeedScoring {
                                        ProgressView().controlSize(.small).tint(.white)
                                    } else {
                                        Image(systemName: "eye.fill")
                                    }
                                    Text(vm.isAnalyzingSeedScoring ? "拆解中…" : "① 大模型拆解时间戳提示词")
                                        .font(.callout.bold())
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 4)
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.purple)
                            .controlSize(.large)
                            .disabled(vm.seedScoringVideoPath.isEmpty || vm.isAnalyzingSeedScoring || vm.isRenderingSeedScoring)
                        }
                    }
                    .padding(8)
                }

                // Step 1 Output: Timeline Breakdown + Editable Timestamped Prompts
                if !vm.seedScoringTimeline.isEmpty {
                    GroupBox(label: Label("大模型拆解时间轴（\(vm.seedScoringOverallMood.isEmpty ? "已解析 \(vm.seedScoringTimeline.count) 段" : vm.seedScoringOverallMood)）", systemImage: "timeline.selection")) {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(vm.seedScoringTimeline) { seg in
                                HStack(alignment: .top, spacing: 8) {
                                    Text(String(format: "%.1f–%.1fs", seg.startSec, seg.endSec))
                                        .font(.caption2.monospacedDigit().bold())
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(Color.purple.opacity(0.14))
                                        .foregroundColor(.purple)
                                        .clipShape(Capsule())
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("\(seg.visualAction)（\(seg.emotion)）")
                                            .font(.caption.bold())
                                        Text("配乐：\(seg.bgmCue)  |  拟音：\(seg.sfxCue)")
                                            .font(.caption2)
                                            .foregroundColor(.secondary)
                                    }
                                    Spacer()
                                }
                            }
                        }
                        .padding(6)
                    }
                }

                GroupBox(label: Label("时间戳配乐 / 音效提示词（送入 Seed Audio 1.5，支持手动微调）", systemImage: "text.quote")) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("BGM 纯配乐提示词（带时间戳 · 严禁人声）")
                            .font(.caption2.bold())
                            .foregroundColor(.secondary)
                        TextEditor(text: $vm.seedScoringBgmPrompt)
                            .font(.callout)
                            .frame(height: 84)
                            .padding(4)
                            .background(Color(NSColor.textBackgroundColor))
                            .clipShape(RoundedRectangle(cornerRadius: 6))

                        if vm.seedScoringMode != "bgm_only" {
                            Text("SFX 物理拟音/音效提示词（带时间戳 · 仅环境与物理动作声）")
                                .font(.caption2.bold())
                                .foregroundColor(.secondary)
                            TextEditor(text: $vm.seedScoringSfxPrompt)
                                .font(.callout)
                                .frame(height: 68)
                                .padding(4)
                                .background(Color(NSColor.textBackgroundColor))
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                        }

                        VStack(alignment: .leading, spacing: 8) {
                            if !vm.seedScoringStatusMessage.isEmpty {
                                Text(vm.seedScoringStatusMessage)
                                    .font(.caption)
                                    .foregroundColor(vm.seedScoringStatusIsError ? .red : .secondary)
                                    .lineLimit(2)
                            }
                            Button(action: {
                                Task { await vm.renderSeedScoringVideo() }
                            }) {
                                HStack(spacing: 8) {
                                    if vm.isRenderingSeedScoring {
                                        ProgressView().controlSize(.small).tint(.white)
                                    } else {
                                        Image(systemName: "wand.and.stars")
                                    }
                                    Text(vm.isRenderingSeedScoring ? "声画分离 + Seed Audio 1.5 生成合轨中…" : "②③④ 声画分离 → Seed Audio 1.5 配乐 → 合回原语音")
                                        .font(.callout.bold())
                                }
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6)
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.pink)
                            .controlSize(.large)
                            .disabled(
                                vm.seedScoringVideoPath.isEmpty
                                    || vm.isAnalyzingSeedScoring
                                    || vm.isRenderingSeedScoring
                                    || (vm.seedScoringBgmPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                        && vm.seedScoringSfxPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                            )
                        }
                    }
                    .padding(8)
                }

                // Output Result Card
                if !vm.seedScoringOutputPath.isEmpty && FileManager.default.fileExists(atPath: vm.seedScoringOutputPath) {
                    GroupBox(label: Label("配乐合成终版视频（已无损合回原语音）", systemImage: "checkmark.seal.fill")) {
                        HStack(spacing: 10) {
                            Image(systemName: "play.rectangle.fill")
                                .font(.title2)
                                .foregroundColor(.pink)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(URL(fileURLWithPath: vm.seedScoringOutputPath).lastPathComponent)
                                    .font(.caption.bold())
                                Text(vm.seedScoringOutputPath)
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                            }
                            Spacer()
                            Button("预览播放") {
                                vm.previewVideoPath = vm.seedScoringOutputPath
                                NSWorkspace.shared.open(URL(fileURLWithPath: vm.seedScoringOutputPath))
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                            Button("Finder 定位") {
                                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: vm.seedScoringOutputPath)])
                            }
                            .controlSize(.small)
                        }
                        .padding(8)
                    }
                }
            }
            .padding(14)
        }
    }

    // MARK: - Right Config / History Column

    private var rightConfigOrHistory: some View {
        VStack(spacing: 0) {
            Picker("", selection: $rightTab) {
                Text("参数配置").tag(0)
                Text("配乐历史（\(vm.seedScoringHistory.count)）").tag(1)
            }
            .pickerStyle(.segmented)
            .padding(12)

            Divider()

            if rightTab == 0 {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        // 看片拆解大模型 & 推理深度（单独选择）
                        VStack(alignment: .leading, spacing: 8) {
                            Text("看片拆解大模型（第 ① 步）")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)
                            Picker("", selection: $vm.seedScoringVisionModel) {
                                Section("Google · Gemini 4 多模态") {
                                    ForEach(vm.seedScoringVisionModels.filter { $0.provider == "google" }) { m in
                                        Text(m.name).tag(m.id)
                                    }
                                }
                                Section("Kimi · Moonshot 多模态") {
                                    ForEach(vm.seedScoringVisionModels.filter { $0.provider == "kimi" }) { m in
                                        Text(m.name).tag(m.id)
                                    }
                                }
                            }
                            .labelsHidden()
                            .onChange(of: vm.seedScoringVisionModel) { _ in
                                vm.syncSeedScoringReasoningEffort()
                            }

                            let spec = vm.currentSeedScoringVisionSpec
                            let isKimi = spec.provider == "kimi"
                            if !spec.efforts.isEmpty {
                                HStack {
                                    Text("推理深度（Reasoning Effort）")
                                        .font(.caption2.bold())
                                        .foregroundColor(.secondary)
                                    Spacer()
                                    Text(vm.seedScoringReasoningEffort)
                                        .font(.caption2.bold().monospaced())
                                        .foregroundColor(.purple)
                                }
                                Picker("", selection: $vm.seedScoringReasoningEffort) {
                                    ForEach(spec.efforts, id: \.self) { eff in
                                        Text(scoringEffortLabel(eff, isKimi: isKimi)).tag(eff)
                                    }
                                }
                                .labelsHidden()
                            } else {
                                Text("当前 Orchestrator Neon 使用内置推理档位")
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                            }

                            if isKimi {
                                HStack(spacing: 8) {
                                    HStack(spacing: 4) {
                                        Circle()
                                            .fill(vm.seedScoringKimiConfigured ? Color.green : Color.orange)
                                            .frame(width: 7, height: 7)
                                        Text(vm.seedScoringKimiConfigured ? "Kimi 已配密钥" : "未配 Kimi 密钥")
                                            .font(.caption2.bold())
                                    }
                                    Spacer()
                                    Button(action: { showKimiApiSheet.toggle() }) {
                                        Label("Kimi 密钥", systemImage: "key.fill")
                                            .font(.caption2)
                                    }
                                    .controlSize(.small)
                                    .popover(isPresented: $showKimiApiSheet, arrowEdge: .bottom) {
                                        kimiApiPopover
                                    }
                                }
                            }
                        }

                        Divider()

                        VStack(alignment: .leading, spacing: 6) {
                            Text("配乐出轨模式")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)
                            Picker("", selection: $vm.seedScoringMode) {
                                Text("双轨精修（BGM + 音效分别生成）").tag("dual_pass")
                                Text("纯配乐（仅 BGM · 最快）").tag("bgm_only")
                                Text("单次同出（适合无口播空镜）").tag("single_pass")
                            }
                            .labelsHidden()
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("Seed Audio 1.5 执行器")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)
                            Picker("", selection: $vm.seedScoringProvider) {
                                Text("即梦 CLI · Seed Audio 1.5（推荐）").tag("jimeng.seed_audio_15")
                                Text("云端 · Seed Audio 1.5（备用）").tag("libtv.cli")
                            }
                            .labelsHidden()
                        }

                        Divider()

                        VStack(alignment: .leading, spacing: 10) {
                            Text("混音与人声闪避（FFmpeg）")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)

                            HStack {
                                Text("配乐音量 \(Int(vm.seedScoringBgmDb)) dB")
                                    .font(.caption.monospacedDigit())
                                Spacer()
                            }
                            Slider(value: $vm.seedScoringBgmDb, in: -22...(-6), step: 1)

                            if vm.seedScoringMode == "dual_pass" {
                                HStack {
                                    Text("音效音量 \(Int(vm.seedScoringSfxDb)) dB")
                                        .font(.caption.monospacedDigit())
                                    Spacer()
                                }
                                Slider(value: $vm.seedScoringSfxDb, in: -18...(-2), step: 1)
                            }

                            Toggle("人声闪避（说话压低 BGM · 空镜推起）", isOn: $vm.seedScoringEnableDucking)
                                .font(.caption)
                                .toggleStyle(.switch)
                                .controlSize(.small)

                            if vm.seedScoringEnableDucking {
                                HStack {
                                    Text("人声闪避压低倍率 \(String(format: "%.1f", vm.seedScoringDuckRatio)):1")
                                        .font(.caption.monospacedDigit())
                                    Spacer()
                                }
                                Slider(value: $vm.seedScoringDuckRatio, in: 2...8, step: 0.5)
                            } else {
                                Text("已关闭人声闪避：BGM 按上方音量全程平稳铺底，不做自动压低/推起。")
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }

                        Divider()

                        VStack(alignment: .leading, spacing: 4) {
                            Text("自动流水线说明")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)
                            Text(
                                vm.seedScoringEnableDucking
                                    ? "1. 大模型看视频，按时间段拆解镜头情绪与动作拟音，组装带时间戳提示词。\n2. FFmpeg 提取原视频人声轨（无损 WAV），并导出 720p 纯静音视频代理。\n3. 仅把静音视频 + 时间戳提示词送入 Seed Audio 1.5，彻底避免模型抢读/破坏原人声。\n4. FFmpeg 自动侧链闪避（人声开口时配乐压低、空镜处推起）+ `-c:v copy` 无损合成终版。"
                                    : "1. 大模型看视频，按时间段拆解镜头情绪与动作拟音，组装带时间戳提示词。\n2. FFmpeg 提取原视频人声轨（无损 WAV），并导出 720p 纯静音视频代理。\n3. 仅把静音视频 + 时间戳提示词送入 Seed Audio 1.5，彻底避免模型抢读/破坏原人声。\n4. FFmpeg 按设定配乐音量平稳混音合回原人声（已关闭闪避）+ `-c:v copy` 无损合成终版。"
                            )
                                .font(.caption2)
                                .foregroundColor(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(14)
                }
            } else {
                if vm.seedScoringHistory.isEmpty {
                    VStack(spacing: 8) {
                        Spacer()
                        Image(systemName: "music.note.list")
                            .font(.largeTitle)
                            .foregroundColor(.secondary.opacity(0.6))
                        Text("还没有配乐记录")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Spacer()
                    }
                } else {
                    ScrollView {
                        LazyVStack(spacing: 8) {
                            ForEach(vm.seedScoringHistory) { item in
                                VStack(alignment: .leading, spacing: 6) {
                                    HStack {
                                        Text(item.mode.uppercased())
                                            .font(.caption2.bold())
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Color.pink.opacity(0.14))
                                            .foregroundColor(.pink)
                                            .clipShape(Capsule())
                                        Spacer()
                                        Text(String(format: "%.1fs", item.durationSec))
                                            .font(.caption2.monospacedDigit())
                                            .foregroundColor(.secondary)
                                    }
                                    Text(URL(fileURLWithPath: item.outputVideo).lastPathComponent)
                                        .font(.caption.bold())
                                        .lineLimit(1)
                                    if !item.bgmPrompt.isEmpty {
                                        Text(item.bgmPrompt)
                                            .font(.caption2)
                                            .foregroundColor(.secondary)
                                            .lineLimit(2)
                                    }
                                    HStack(spacing: 8) {
                                        Button("打开播放") {
                                            NSWorkspace.shared.open(URL(fileURLWithPath: item.outputVideo))
                                        }
                                        .controlSize(.mini)
                                        .buttonStyle(.bordered)
                                        Button("Finder") {
                                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.outputVideo)])
                                        }
                                        .controlSize(.mini)
                                        .buttonStyle(.borderless)
                                        Spacer()
                                        Button(action: {
                                            Task { await vm.deleteSeedScoringHistory(entryId: item.id) }
                                        }) {
                                            Image(systemName: "trash")
                                                .font(.caption2)
                                                .foregroundColor(.secondary)
                                        }
                                        .buttonStyle(.borderless)
                                    }
                                }
                                .padding(9)
                                .background(Color(NSColor.textBackgroundColor))
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 1))
                            }
                        }
                        .padding(12)
                    }
                }
            }
        }
    }

    private var kimiApiPopover: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Moonshot Kimi K2.5 API 配置")
                .font(.subheadline.bold())
            Text("填入 Moonshot 平台（platform.moonshot.cn）的 API Key。密钥仅保存在本地 workspace，不会被提交到 GitHub。")
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            SecureField("sk-xxxxxxxxxxxxxxxx（Kimi API Key）", text: $vm.seedScoringKimiApiKey)
                .textFieldStyle(.roundedBorder)
                .font(.caption)
            TextField("Base URL（默认 https://api.moonshot.cn/v1）", text: $vm.seedScoringKimiBaseUrl)
                .textFieldStyle(.roundedBorder)
                .font(.caption)
            HStack {
                Spacer()
                Button("保存密钥") {
                    Task {
                        await vm.saveSeedScoringKimiConfig()
                        showKimiApiSheet = false
                    }
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }
        }
        .padding(14)
        .frame(width: 340)
    }
}
