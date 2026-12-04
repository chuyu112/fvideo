import AVFoundation
import AVKit
import AppKit
import SwiftUI

struct BatchQueueView: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(spacing: 10) {
            // Header + Batch selector
            HStack(spacing: 10) {
                Label("微内核量产队列", systemImage: "square.stack.3d.up.fill")
                    .font(.headline)

                if !vm.batches.isEmpty {
                    Picker("历史批次", selection: Binding(
                        get: { vm.currentBatch?.id ?? "" },
                        set: { newId in
                            if let found = vm.batches.first(where: { $0.id == newId }) {
                                vm.currentBatch = found
                                vm.previewVideoPath = found.jobs.first(where: { $0.outputPath != nil })?.outputPath
                            }
                        }
                    )) {
                        ForEach(vm.batches) { b in
                            Text("\(b.name) (\(b.jobs.count)条)").tag(b.id)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 230)
                }

                Spacer()

                if let batch = vm.currentBatch, !vm.isRunningADK {
                    let hasUnfinished = batch.jobs.contains { $0.status != "done" }
                    if hasUnfinished {
                        Button(action: { vm.runCurrentBatchVideos() }) {
                            Label(batch.status == "planned" ? "一键批量生视频" : "续跑/重试未完成项", systemImage: "play.fill")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                    }
                }
            }

            // Live ADK Stage Trace strip
            if !vm.adkStageLog.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    if let last = vm.adkStageLog.last {
                        HStack(spacing: 6) {
                            Image(systemName: "cpu.fill")
                                .foregroundColor(.purple)
                                .font(.caption)
                            Text("[\(last.agent)]")
                                .font(.caption.monospaced().bold())
                                .foregroundColor(.purple)
                            Text(last.message)
                                .font(.caption)
                                .lineLimit(2)
                            Spacer()
                        }
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(Color.purple.opacity(0.09))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            // Embedded Native Video Player Preview
            if let videoPath = vm.previewVideoPath, FileManager.default.fileExists(atPath: videoPath) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Label("成片预览：\(URL(fileURLWithPath: videoPath).lastPathComponent)", systemImage: "film.fill")
                            .font(.caption.bold())
                            .lineLimit(1)
                        Spacer()
                        Button("在 Finder 中显示") { vm.revealInFinder(path: videoPath) }
                            .font(.caption)
                            .buttonStyle(.link)
                        Button("收起") { vm.previewVideoPath = nil }
                            .font(.caption)
                            .buttonStyle(.link)
                    }
                    NativeVideoPlayer(url: URL(fileURLWithPath: videoPath))
                        .frame(height: 220)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                }
                .padding(10)
                .background(Color(NSColor.controlBackgroundColor))
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
            }

            // Job Cards List
            if let batch = vm.currentBatch, !batch.jobs.isEmpty {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        HStack {
                            Text("流水线：\(batch.adkPipeline ?? "自研微内核")")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                            Spacer()
                            let durDesc: String = {
                                if batch.autoDuration ?? true {
                                    if let lo = batch.minDuration {
                                        return "随文案定秒(\(lo)–\(batch.duration)s)"
                                    }
                                    return "随文案定秒(≤\(batch.duration)s)"
                                }
                                return "固定\(batch.duration)s"
                            }()
                            Text("\(batch.modelName) · \(batch.ratio) · \(durDesc) · \(batch.resolution)")
                                .font(.caption2.monospacedDigit())
                                .foregroundColor(.secondary)
                        }
                        .padding(.horizontal, 2)

                        ForEach(batch.jobs) { job in
                            JobCardView(
                                job: Binding(
                                    get: { vm.currentBatch?.jobs.first(where: { $0.id == job.id }) ?? job },
                                    set: { updated in
                                        if var b = vm.currentBatch,
                                           let idx = b.jobs.firstIndex(where: { $0.id == job.id }) {
                                            b.jobs[idx] = updated
                                            vm.currentBatch = b
                                        }
                                    }
                                ),
                                fallbackDuration: batch.duration,
                                minDuration: vm.currentModelSpec.minDuration,
                                maxDuration: vm.currentModelSpec.maxDuration,
                                isExpanded: vm.expandedJobIds.contains(job.id),
                                isBusy: vm.isRunningADK,
                                onToggleExpand: {
                                    if vm.expandedJobIds.contains(job.id) {
                                        vm.expandedJobIds.remove(job.id)
                                    } else {
                                        vm.expandedJobIds.insert(job.id)
                                    }
                                },
                                onPlay: { path in vm.previewVideoPath = path },
                                onReveal: { path in vm.revealInFinder(path: path) },
                                onRetrySingle: { vm.runCurrentBatchVideos(onlyJobId: job.id) }
                            )
                        }
                    }
                    .padding(.vertical, 2)
                }
            } else {
                Spacer()
                VStack(spacing: 12) {
                    Image(systemName: "wand.and.stars")
                        .font(.system(size: 42))
                        .foregroundColor(.secondary.opacity(0.6))
                    Text("上传左侧 4 份参考并锁定后，选择目标地区点击「一键批量导演 & 生视频」")
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                        .multilineTextAlignment(.center)
                    Text("自研多模态微内核将并行生成各地区活人口播与分镜、执行 2.1 SOP 硬门控，并通过热切路由批量出片（内置 SHA-256 防重缓存、熔断降级与 FFmpeg 交付体检）。")
                        .font(.caption)
                        .foregroundColor(.secondary.opacity(0.85))
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: 420)
                }
                .padding(24)
                Spacer()
            }
        }
    }
}

private struct JobCardView: View {
    @Binding var job: BatchJob
    let fallbackDuration: Int
    let minDuration: Int
    let maxDuration: Int
    let isExpanded: Bool
    let isBusy: Bool
    let onToggleExpand: () -> Void
    let onPlay: (String) -> Void
    let onReveal: (String) -> Void
    let onRetrySingle: () -> Void

    private var effectiveDuration: Int {
        job.duration ?? fallbackDuration
    }

    private func syncDurationLineInPrompt(_ prompt: String, duration: Int) -> String {
        let speakEnd = max(2, duration - 2)
        let header = "【本条视频总时长：\(duration)秒｜全部口播台词在\(speakEnd).0秒前自然说完，最后1.5至2秒闭唇微笑定格】"
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("【本条视频总时长："), let nlIdx = trimmed.firstIndex(of: "\n") {
            let rest = trimmed[trimmed.index(after: nlIdx)...]
            return "\(header)\n\(rest)"
        }
        return trimmed.isEmpty ? header : "\(header)\n\(trimmed)"
    }

    private var statusColor: Color {
        switch job.status {
        case "done": return .green
        case "running", "pending": return .blue
        case "planned": return .purple
        case "escalated", "failed": return .red
        default: return .secondary
        }
    }

    private var statusLabel: String {
        switch job.status {
        case "done": return job.cached ? "已命中缓存" : "已完成"
        case "running": return "生成中 \(job.progress)%"
        case "pending": return "排队中"
        case "planned": return "文案就绪"
        case "escalated": return "已达重试上限"
        case "failed": return "失败"
        default: return job.status
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 8) {
                Text("#\(job.index)")
                    .font(.caption.monospacedDigit().bold())
                    .foregroundColor(.secondary)
                Text(job.region)
                    .font(.caption.bold())
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Color.accentColor.opacity(0.15))
                    .foregroundColor(.accentColor)
                    .clipShape(Capsule())
                Text("\(effectiveDuration)s")
                    .font(.caption2.bold().monospacedDigit())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.purple.opacity(0.14))
                    .foregroundColor(.purple)
                    .clipShape(Capsule())
                Text(job.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                Text(statusLabel)
                    .font(.caption2.bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(statusColor.opacity(0.16))
                    .foregroundColor(statusColor)
                    .clipShape(Capsule())
            }

            if job.status == "running" {
                ProgressView(value: Double(job.progress), total: 100)
                    .progressViewStyle(.linear)
            }

            Text(job.copywriting)
                .font(.callout)
                .foregroundColor(.primary)
                .lineLimit(isExpanded ? nil : 2)

            HStack(spacing: 8) {
                Text(job.detail)
                    .font(.caption)
                    .foregroundColor(job.error != nil ? .red : .secondary)
                    .lineLimit(2)
                Spacer()
                if let gate = job.gateCheck {
                    Label(
                        gate.passed ? "体检通过" : "体检警告",
                        systemImage: gate.passed ? "checkmark.seal.fill" : "exclamationmark.triangle.fill"
                    )
                    .font(.caption2)
                    .foregroundColor(gate.passed ? .green : .orange)
                }
            }

            HStack(spacing: 8) {
                Button(isExpanded ? "收起文案与提示词" : "查看/编辑文案与提示词") {
                    onToggleExpand()
                }
                .font(.caption)
                .buttonStyle(.link)

                Button("复制提示词") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(job.videoPrompt, forType: .string)
                }
                .font(.caption)
                .buttonStyle(.link)

                Spacer()

                if let out = job.outputPath, FileManager.default.fileExists(atPath: out) {
                    Button(action: { onPlay(out) }) {
                        Label("播放", systemImage: "play.circle.fill")
                            .font(.caption.bold())
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)

                    Button("Finder") { onReveal(out) }
                        .controlSize(.small)
                } else if !isBusy && ["planned", "failed", "pending"].contains(job.status) {
                    Button(job.status == "planned" ? "生成此条" : "重试/核对") {
                        onRetrySingle()
                    }
                    .controlSize(.small)
                }
            }

            if isExpanded {
                Divider()
                VStack(alignment: .leading, spacing: 6) {
                    if let q = job.qualityNotes, !q.isEmpty {
                        Text("ADK 质检：\(q)")
                            .font(.caption2)
                            .foregroundColor(.purple)
                    }
                    HStack {
                        Text("地区口播文案（可直接微调）")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        Spacer()
                        Stepper(
                            "本条时长：\(effectiveDuration)s（写入提示词）",
                            value: Binding(
                                get: { job.duration ?? fallbackDuration },
                                set: { newVal in
                                    let clamped = min(maxDuration, max(minDuration, newVal))
                                    job.duration = clamped
                                    job.videoPrompt = syncDurationLineInPrompt(job.videoPrompt, duration: clamped)
                                }
                            ),
                            in: minDuration...maxDuration
                        )
                        .font(.caption2.monospacedDigit())
                        .controlSize(.small)
                    }
                    TextEditor(text: $job.copywriting)
                        .font(.callout)
                        .frame(height: 58)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    Text("全能参考视频提示词（\(job.videoPrompt.count) 字 · 拾花集 2.1 SOP，已绑定 @图片1花花 / @图片2门头 / @图片3展厅 / @音频1声线）")
                        .font(.caption.bold())
                        .foregroundColor(.secondary)
                    TextEditor(text: $job.videoPrompt)
                        .font(.caption.monospaced())
                        .frame(height: 220)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                }
            }
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(job.status == "done" ? Color.green.opacity(0.3) : Color.primary.opacity(0.08), lineWidth: 1)
        )
    }
}

/// Pure AppKit AVPlayerView wrapper (avoids SwiftPM `_AVKit_SwiftUI` metadata crash on newer macOS).
private struct NativeVideoPlayer: NSViewRepresentable {
    let url: URL

    final class Coordinator {
        var currentURL: URL?
        var player: AVPlayer?
    }

    func makeCoordinator() -> Coordinator {
        Coordinator()
    }

    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .inline
        view.showsFullScreenToggleButton = true
        let player = AVPlayer(url: url)
        view.player = player
        context.coordinator.currentURL = url
        context.coordinator.player = player
        return view
    }

    func updateNSView(_ nsView: AVPlayerView, context: Context) {
        if context.coordinator.currentURL != url {
            context.coordinator.player?.pause()
            let player = AVPlayer(url: url)
            nsView.player = player
            context.coordinator.currentURL = url
            context.coordinator.player = player
        }
    }

    static func dismantleNSView(_ nsView: AVPlayerView, coordinator: Coordinator) {
        coordinator.player?.pause()
        nsView.player = nil
        coordinator.player = nil
        coordinator.currentURL = nil
    }
}
