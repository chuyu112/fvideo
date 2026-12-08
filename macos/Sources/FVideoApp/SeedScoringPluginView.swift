import AppKit
import AVKit
import SwiftUI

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

    var body: some View {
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
                        HStack(spacing: 8) {
                            Button(action: { vm.pickLocalVideoForSeedScoring() }) {
                                Label("选择本地视频…", systemImage: "folder.badge.plus")
                                    .font(.caption.bold())
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)

                            if let batchJobs = vm.currentBatch?.jobs {
                                let validJobs = batchJobs.filter {
                                    $0.outputPath.map { FileManager.default.fileExists(atPath: $0) } ?? false
                                }
                                if !validJobs.isEmpty {
                                    Menu {
                                        ForEach(validJobs) { j in
                                            if let p = j.outputPath {
                                                Button("#\(j.index) \(j.region) · \(URL(fileURLWithPath: p).lastPathComponent)") {
                                                    vm.seedScoringVideoPath = p
                                                    vm.seedScoringOutputPath = ""
                                                }
                                            }
                                        }
                                    } label: {
                                        Label("从当前批次选择", systemImage: "list.bullet.rectangle")
                                            .font(.caption)
                                    }
                                    .controlSize(.small)
                                }
                            }
                            Spacer()
                            if !vm.seedScoringVideoPath.isEmpty {
                                Text(URL(fileURLWithPath: vm.seedScoringVideoPath).lastPathComponent)
                                    .font(.caption.monospaced())
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                            }
                        }

                        HStack(spacing: 8) {
                            TextField("补充风格偏好（可选，例：东方新中式轻奢古筝钢琴，人声处克制柔和）", text: $vm.seedScoringStyleHint)
                                .textFieldStyle(.roundedBorder)
                                .font(.caption)
                            Button(action: {
                                Task { await vm.analyzeVideoForSeedScoring() }
                            }) {
                                HStack(spacing: 6) {
                                    if vm.isAnalyzingSeedScoring {
                                        ProgressView().controlSize(.mini).tint(.white)
                                    } else {
                                        Image(systemName: "eye.fill")
                                    }
                                    Text(vm.isAnalyzingSeedScoring ? "拆解中…" : "① 大模型拆解时间戳提示词")
                                        .font(.caption.bold())
                                }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.purple)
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

                        HStack {
                            if !vm.seedScoringStatusMessage.isEmpty {
                                Text(vm.seedScoringStatusMessage)
                                    .font(.caption)
                                    .foregroundColor(vm.seedScoringStatusIsError ? .red : .secondary)
                                    .lineLimit(2)
                            }
                            Spacer()
                            Button(action: {
                                Task { await vm.renderSeedScoringVideo() }
                            }) {
                                HStack(spacing: 6) {
                                    if vm.isRenderingSeedScoring {
                                        ProgressView().controlSize(.small).tint(.white)
                                    } else {
                                        Image(systemName: "wand.and.stars")
                                    }
                                    Text(vm.isRenderingSeedScoring ? "声画分离 + Seed Audio 1.5 生成合轨中…" : "②③④ 声画分离 → Seed Audio 1.5 配乐 → 合回原语音")
                                        .font(.caption.bold())
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 4)
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.pink)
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
                            Text("混音与人声闪避（FFmpeg 侧链压缩）")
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

                            HStack {
                                Text("人声闪避压低倍率 \(String(format: "%.1f", vm.seedScoringDuckRatio)):1")
                                    .font(.caption.monospacedDigit())
                                Spacer()
                            }
                            Slider(value: $vm.seedScoringDuckRatio, in: 2...8, step: 0.5)
                        }

                        Divider()

                        VStack(alignment: .leading, spacing: 4) {
                            Text("自动流水线说明")
                                .font(.caption.bold())
                                .foregroundColor(.secondary)
                            Text("1. 大模型看视频，按时间段拆解镜头情绪与动作拟音，组装带时间戳提示词。\n2. FFmpeg 提取原视频人声轨（无损 WAV），并导出 720p 纯静音视频代理。\n3. 仅把静音视频 + 时间戳提示词送入 Seed Audio 1.5，彻底避免模型抢读/破坏原人声。\n4. FFmpeg 自动侧链闪避（人声开口时配乐压低、空镜处推起）+ `-c:v copy` 无损合成终版。")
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
}
