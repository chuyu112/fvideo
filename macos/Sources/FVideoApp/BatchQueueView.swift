import AVFoundation
import AVKit
import AppKit
import SwiftUI

struct BatchQueueView: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(spacing: 10) {
            // Header + Batch selector + Delete Batch
            HStack(spacing: 8) {
                Label("微内核量产队列", systemImage: "square.stack.3d.up.fill")
                    .font(.headline)

                if !vm.batches.isEmpty {
                    Picker("历史批次", selection: Binding(
                        get: { vm.currentBatch?.id ?? "" },
                        set: { newId in
                            if let found = vm.batches.first(where: { $0.id == newId }) {
                                vm.currentBatch = found
                                vm.clearJobSelection()
                                vm.previewVideoPath = found.jobs.first(where: { $0.outputPath != nil })?.outputPath
                            }
                        }
                    )) {
                        ForEach(vm.batches) { b in
                            Text("\(b.formattedCreatedAt) · \(b.name) (\(b.jobs.count)条·\(b.shortStatusLabel))")
                                .tag(b.id)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .font(.system(size: 12))
                    .frame(maxWidth: 380)

                    if vm.currentBatch != nil && !vm.isRunningADK && !vm.isPostEditing {
                        Button(action: { vm.confirmDeleteBatch = true }) {
                            Image(systemName: "trash")
                                .font(.caption)
                                .foregroundColor(.red.opacity(0.85))
                        }
                        .buttonStyle(.borderless)
                        .help("删除当前历史批次")
                    }
                }

                Spacer()

                if let batch = vm.currentBatch, !vm.isRunningADK && !vm.isPostEditing {
                    let hasUnfinished = batch.jobs.contains { $0.status != "done" }
                    if hasUnfinished {
                        Button(action: { vm.runCurrentBatchVideos() }) {
                            HStack(spacing: 6) {
                                Image(systemName: "play.fill")
                                    .font(.system(size: 13, weight: .bold))
                                Text(batch.status == "planned" ? "全部生视频" : "继续生视频")
                                    .font(.system(size: 14, weight: .bold))
                            }
                            .foregroundColor(.white)
                            .padding(.horizontal, 18)
                            .frame(height: 38)
                            .background(RoundedRectangle(cornerRadius: 9).fill(Color.blue))
                            .contentShape(RoundedRectangle(cornerRadius: 9))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            // Multi-Select Action Bar (select single or multiple copywriting items to delete or generate videos)
            if let batch = vm.currentBatch, !batch.jobs.isEmpty {
                let selectedCount = vm.selectedJobsInCurrentBatch.count
                let producibleIds = vm.selectedProducibleJobIds
                let hasDone = batch.jobs.contains { $0.status == "done" }
                let hasUnfinished = batch.jobs.contains { $0.status != "done" }

                HStack(spacing: 8) {
                    Button(action: { vm.toggleSelectAllCurrentJobs() }) {
                        HStack(spacing: 5) {
                            Image(systemName: vm.allCurrentJobsSelected ? "checkmark.square.fill" : "square")
                                .foregroundColor(vm.allCurrentJobsSelected ? .accentColor : .secondary)
                            Text(vm.allCurrentJobsSelected ? "取消全选" : "全选")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.plain)
                    .disabled(vm.isRunningADK || vm.isPostEditing)

                    Text("已选 \(selectedCount)/\(batch.jobs.count) 条")
                        .font(.caption.monospacedDigit())
                        .foregroundColor(selectedCount > 0 ? .accentColor : .secondary)

                    if hasDone && hasUnfinished {
                        Button("仅选未生成") { vm.selectUnfinishedCurrentJobs() }
                            .font(.caption)
                            .buttonStyle(.link)
                            .disabled(vm.isRunningADK || vm.isPostEditing)
                    }

                    if selectedCount > 0 {
                        Button("清空") { vm.clearJobSelection() }
                            .font(.caption)
                            .buttonStyle(.link)
                            .disabled(vm.isRunningADK || vm.isPostEditing)
                    }

                    Spacer()

                    if selectedCount > 0 {
                        let batchDisabled = vm.isRunningADK
                            || vm.isPostEditing
                            || producibleIds.isEmpty
                            || !vm.coreThreeReferencesLocked
                        Button(action: {
                            vm.runCurrentBatchVideos(jobIds: producibleIds)
                        }) {
                            HStack(spacing: 5) {
                                Image(systemName: "sparkles.tv.fill")
                                    .font(.system(size: 12, weight: .bold))
                                Text("生视频 (\(producibleIds.count))")
                                    .font(.system(size: 13, weight: .bold))
                            }
                            .foregroundColor(.white)
                            .padding(.horizontal, 14)
                            .frame(height: 32)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.blue.opacity(batchDisabled ? 0.38 : 1.0)))
                            .contentShape(RoundedRectangle(cornerRadius: 8))
                        }
                        .buttonStyle(.plain)
                        .disabled(batchDisabled)

                        let delDisabled = vm.isRunningADK || vm.isPostEditing
                        Button(action: {
                            vm.confirmDeleteJobIds = vm.selectedJobsInCurrentBatch.map(\.id)
                        }) {
                            HStack(spacing: 4) {
                                Image(systemName: "trash")
                                    .font(.system(size: 12, weight: .semibold))
                                Text("删除 (\(selectedCount))")
                                    .font(.system(size: 13, weight: .semibold))
                            }
                            .foregroundColor(.red)
                            .padding(.horizontal, 12)
                            .frame(height: 32)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.red.opacity(0.12)))
                            .contentShape(RoundedRectangle(cornerRadius: 8))
                        }
                        .buttonStyle(.plain)
                        .disabled(delDisabled)
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Color(NSColor.controlBackgroundColor))
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .stroke(selectedCount > 0 ? Color.accentColor.opacity(0.35) : Color.primary.opacity(0.06), lineWidth: 1)
                )
            }

            // Live Stage Trace strip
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

            // Main Queue Area: Left Job Cards List | Right Side Vertical 9:16 Preview Dock (zero black bars!)
            HStack(alignment: .top, spacing: 12) {
                // Job Cards List
                if let batch = vm.currentBatch, !batch.jobs.isEmpty {
                    ScrollView {
                        LazyVStack(spacing: 10) {
                            HStack {
                                Text("创建：\(batch.fullCreatedAt) · \(batch.adkPipeline ?? "自研微内核")")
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
                                let wardrobeDesc: String = {
                                    if let wc = batch.wardrobeCount, wc > 1 {
                                        let m = (batch.wardrobeMode == "random") ? "随机" : "顺序"
                                        return " · 衣柜\(wc)套(\(m))"
                                    }
                                    return ""
                                }()
                                Text("\(batch.modelName) · \(batch.ratio) · \(durDesc) · \(batch.resolution)\(wardrobeDesc)")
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
                                    wardrobeOutfits: vm.wardrobeOutfits,
                                    isOutfitPinned: vm.manuallyPinnedOutfitJobIds.contains(job.id),
                                    isSelected: vm.selectedJobIds.contains(job.id),
                                    isExpanded: vm.expandedJobIds.contains(job.id),
                                    isBusy: vm.isRunningADK || vm.isPostEditing,
                                    onToggleSelect: { vm.toggleJobSelection(job.id) },
                                    onToggleExpand: {
                                        if vm.expandedJobIds.contains(job.id) {
                                            vm.expandedJobIds.remove(job.id)
                                        } else {
                                            vm.expandedJobIds.insert(job.id)
                                        }
                                    },
                                    onSelectOutfit: { outfit in vm.assignManualOutfit(jobId: job.id, outfit: outfit) },
                                    onPlay: { path in vm.previewVideoPath = path },
                                    onReveal: { path in vm.revealInFinder(path: path) },
                                    onRetrySingle: { vm.runCurrentBatchVideos(onlyJobId: job.id) },
                                    onDeleteSingle: { vm.confirmDeleteJobIds = [job.id] },
                                    onOpenPostEdit: { vm.openPostEditSheet(for: job.id) }
                                )
                            }
                        }
                        .padding(.vertical, 2)
                    }
                    .frame(maxWidth: .infinity)
                } else {
                    VStack(spacing: 12) {
                        Spacer()
                        Image(systemName: "wand.and.stars")
                            .font(.system(size: 42))
                            .foregroundColor(.secondary.opacity(0.6))
                        Text("上传左侧参考并锁定后，可先生成文案，再勾选单条/多条删除或生视频")
                            .font(.subheadline)
                            .foregroundColor(.secondary)
                            .multilineTextAlignment(.center)
                        Text("默认按低成本配置（Wan 3.0 · 9:16 · 480P · 音频开启）出片；成片支持 FFmpeg 剪裁/静音/压字幕、LibTV AI 智能去字幕，以及 Seed Audio 1.5 重配对白与音效。")
                            .font(.caption)
                            .foregroundColor(.secondary.opacity(0.85))
                            .multilineTextAlignment(.center)
                            .frame(maxWidth: 440)
                        Spacer()
                    }
                    .padding(24)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }

                // Side Vertical 9:16 Video Preview Dock (sits cleanly on the right side of the queue!)
                if let videoPath = vm.previewVideoPath, FileManager.default.fileExists(atPath: videoPath) {
                    let vidURL = URL(fileURLWithPath: videoPath)
                    let aspect = videoNaturalAspectRatio(for: vidURL)
                    let isPortrait = aspect < 0.95
                    let stageW: CGFloat = isPortrait ? 248 : 300
                    let stageH: CGFloat = isPortrait
                        ? min(460, max(320, stageW / aspect))
                        : min(240, max(160, stageW / aspect))
                    let matchedJob = vm.currentBatch?.jobs.first(where: { $0.outputPath == videoPath })

                    VStack(spacing: 10) {
                        HStack {
                            Label("竖屏预览", systemImage: "iphone")
                                .font(.caption.bold())
                            Spacer()
                            Button(action: { vm.previewVideoPath = nil }) {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.system(size: 15))
                                    .foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                            .help("收起预览")
                        }

                        NativeVideoPlayer(url: vidURL)
                            .frame(width: stageW, height: stageH)
                            .clipShape(RoundedRectangle(cornerRadius: 14))
                            .overlay(
                                RoundedRectangle(cornerRadius: 14)
                                    .stroke(Color.primary.opacity(0.16), lineWidth: 1.5)
                            )
                            .shadow(color: Color.black.opacity(0.18), radius: 8, y: 3)

                        if let j = matchedJob {
                            Text("#\(j.index) · \(j.region) · \(j.title)")
                                .font(.caption.bold())
                                .lineLimit(2)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }

                        Text(vidURL.lastPathComponent)
                            .font(.caption2.monospaced())
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)

                        HStack(spacing: 8) {
                            if let j = matchedJob {
                                Button(action: { vm.openPostEditSheet(for: j.id) }) {
                                    HStack(spacing: 5) {
                                        Image(systemName: "slider.horizontal.3")
                                            .font(.system(size: 12, weight: .bold))
                                        Text("后期 / 配音")
                                            .font(.system(size: 13, weight: .bold))
                                    }
                                    .foregroundColor(.white)
                                    .frame(maxWidth: .infinity)
                                    .frame(height: 34)
                                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.indigo))
                                    .contentShape(RoundedRectangle(cornerRadius: 8))
                                }
                                .buttonStyle(.plain)
                            }

                            Button(action: { vm.revealInFinder(path: videoPath) }) {
                                Text("目录")
                                    .font(.system(size: 12.5, weight: .semibold))
                                    .foregroundColor(.primary)
                                    .padding(.horizontal, 12)
                                    .frame(height: 34)
                                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.08)))
                                    .contentShape(RoundedRectangle(cornerRadius: 8))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(10)
                    .frame(width: stageW + 20)
                    .background(Color(NSColor.controlBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.primary.opacity(0.10), lineWidth: 1))
                }
            }
        }
        .alert("确认删除当前批次？", isPresented: $vm.confirmDeleteBatch) {
            Button("取消", role: .cancel) {}
            Button("删除整个批次", role: .destructive) {
                vm.deleteCurrentBatch()
            }
        } message: {
            Text("将从历史队列删除批次「\(vm.currentBatch?.name ?? "")」及其文案记录（已保存到输出目录的 MP4 成片不会删除）。")
        }
        .alert(
            "确认删除所选文案？",
            isPresented: Binding(
                get: { vm.confirmDeleteJobIds != nil },
                set: { if !$0 { vm.confirmDeleteJobIds = nil } }
            )
        ) {
            Button("取消", role: .cancel) { vm.confirmDeleteJobIds = nil }
            Button("确认删除", role: .destructive) {
                if let ids = vm.confirmDeleteJobIds {
                    vm.deleteJobs(jobIds: ids)
                }
                vm.confirmDeleteJobIds = nil
            }
        } message: {
            let count = vm.confirmDeleteJobIds?.count ?? 0
            Text("将从当前批次中删除选中的 \(count) 条文案/任务记录（已导出的 MP4 成片文件保留在输出目录中）。")
        }
        .sheet(
            isPresented: Binding(
                get: { vm.postEditJobId != nil },
                set: { if !$0 { vm.closePostEditSheet() } }
            )
        ) {
            if let jid = vm.postEditJobId {
                VideoPostEditSheet(vm: vm, jobId: jid)
            }
        }
    }
}

private struct JobCardView: View {
    @Binding var job: BatchJob
    let fallbackDuration: Int
    let minDuration: Int
    let maxDuration: Int
    let wardrobeOutfits: [WardrobeOutfit]
    let isOutfitPinned: Bool
    let isSelected: Bool
    let isExpanded: Bool
    let isBusy: Bool
    let onToggleSelect: () -> Void
    let onToggleExpand: () -> Void
    let onSelectOutfit: (WardrobeOutfit?) -> Void
    let onPlay: (String) -> Void
    let onReveal: (String) -> Void
    let onRetrySingle: () -> Void
    let onDeleteSingle: () -> Void
    let onOpenPostEdit: () -> Void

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
        case "running": return job.progress > 0 ? "生成中 \(job.progress)%" : "生成中"
        case "pending": return "生成中"
        case "planned": return "文案就绪"
        case "escalated": return "已达重试上限"
        case "failed": return "失败"
        default: return job.status
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 8) {
                Button(action: onToggleSelect) {
                    Image(systemName: isSelected ? "checkmark.square.fill" : "square")
                        .font(.system(size: 15))
                        .foregroundColor(isSelected ? .accentColor : .secondary)
                }
                .buttonStyle(.plain)
                .disabled(isBusy)
                .help("勾选此条文案，用于批量删除或批量生视频")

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

            if (job.outfitName != nil && !(job.outfitName?.isEmpty ?? true)) || wardrobeOutfits.count > 1 {
                HStack(spacing: 6) {
                    if let oPath = job.outfitPath,
                       FileManager.default.fileExists(atPath: oPath),
                       let thumb = NSImage(contentsOfFile: oPath) {
                        Image(nsImage: thumb)
                            .resizable()
                            .scaledToFill()
                            .frame(width: 20, height: 20)
                            .clipped()
                            .clipShape(RoundedRectangle(cornerRadius: 4))
                    } else {
                        Image(systemName: "tshirt.fill")
                            .font(.system(size: 10))
                            .foregroundColor(.pink)
                    }

                    let displayOutfitName = job.outfitName ?? "自动分配穿搭"
                    if !isBusy && job.status != "done" && wardrobeOutfits.count > 1 {
                        Menu {
                            ForEach(Array(wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                                Button(action: { onSelectOutfit(outfit) }) {
                                    if job.outfitId == outfit.id {
                                        Label("#\(idx + 1) \(outfit.name)", systemImage: "checkmark")
                                    } else {
                                        Text("#\(idx + 1) \(outfit.name)")
                                    }
                                }
                            }
                            if isOutfitPinned {
                                Divider()
                                Button("恢复按衣柜规则自动分配") {
                                    onSelectOutfit(nil)
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text("花花穿搭：\(displayOutfitName)")
                                    .font(.system(size: 11, weight: .semibold))
                                    .lineLimit(1)
                                if isOutfitPinned {
                                    Image(systemName: "pin.fill")
                                        .font(.system(size: 8.5))
                                }
                                Image(systemName: "chevron.up.chevron.down")
                                    .font(.system(size: 8.5))
                                    .foregroundColor(.secondary)
                            }
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2.5)
                            .background(Color.pink.opacity(0.11))
                            .foregroundColor(.pink)
                            .clipShape(Capsule())
                        }
                        .menuStyle(.borderlessButton)
                        .fixedSize()
                        .help("点击为本条视频单独指定花花衣服")
                    } else {
                        Text("花花穿搭：\(displayOutfitName)")
                            .font(.system(size: 11, weight: .medium))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Color.pink.opacity(0.10))
                            .foregroundColor(.pink)
                            .clipShape(Capsule())
                            .lineLimit(1)
                    }
                    Spacer()
                }
            }

            Text(job.copywriting)
                .font(.callout)
                .foregroundColor(.primary)
                .lineLimit(isExpanded ? nil : 2)

            if let hist = job.postHistory, !hist.isEmpty {
                HStack(spacing: 4) {
                    Image(systemName: "wand.and.rays")
                        .font(.system(size: 10))
                        .foregroundColor(.indigo)
                    Text("已做后期：\(hist.suffix(3).joined(separator: " → "))")
                        .font(.system(size: 10))
                        .foregroundColor(.indigo)
                        .lineLimit(1)
                }
            }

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

            HStack(spacing: 10) {
                Button(isExpanded ? "收起" : "编辑文案") {
                    onToggleExpand()
                }
                .font(.caption)
                .buttonStyle(.link)

                Button("复制") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(job.videoPrompt, forType: .string)
                }
                .font(.caption)
                .buttonStyle(.link)

                if !isBusy {
                    Button(action: onDeleteSingle) {
                        Label("删除", systemImage: "trash")
                            .font(.caption)
                            .foregroundColor(.red.opacity(0.85))
                    }
                    .buttonStyle(.link)
                }

                Spacer()

                if let out = job.outputPath, FileManager.default.fileExists(atPath: out) {
                    Button(action: { onPlay(out) }) {
                        HStack(spacing: 5) {
                            Image(systemName: "play.circle.fill")
                                .font(.system(size: 13, weight: .bold))
                            Text("播放")
                                .font(.system(size: 13.5, weight: .bold))
                        }
                        .foregroundColor(.white)
                        .padding(.horizontal, 14)
                        .frame(height: 34)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.blue))
                        .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)

                    Button(action: onOpenPostEdit) {
                        HStack(spacing: 5) {
                            Image(systemName: "slider.horizontal.3")
                                .font(.system(size: 12, weight: .semibold))
                            Text("后期/配音")
                                .font(.system(size: 13.5, weight: .semibold))
                        }
                        .foregroundColor(.indigo)
                        .padding(.horizontal, 13)
                        .frame(height: 34)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.indigo.opacity(0.14)))
                        .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)
                    .disabled(isBusy)

                    Button(action: { onReveal(out) }) {
                        Text("目录")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundColor(.primary)
                            .padding(.horizontal, 11)
                            .frame(height: 34)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.08)))
                            .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)
                } else if !isBusy && ["planned", "failed", "pending"].contains(job.status) {
                    Button(action: onOpenPostEdit) {
                        HStack(spacing: 5) {
                            Image(systemName: "waveform")
                                .font(.system(size: 12, weight: .semibold))
                            Text("配音")
                                .font(.system(size: 13.5, weight: .semibold))
                        }
                        .foregroundColor(.purple)
                        .padding(.horizontal, 13)
                        .frame(height: 34)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.purple.opacity(0.12)))
                        .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)

                    Button(action: onRetrySingle) {
                        Text(job.status == "planned" ? "生视频" : "重试")
                            .font(.system(size: 13.5, weight: .bold))
                            .foregroundColor(.white)
                            .padding(.horizontal, 16)
                            .frame(height: 34)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.blue))
                            .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)
                }
            }

            if isExpanded {
                Divider()
                VStack(alignment: .leading, spacing: 6) {
                    if let q = job.qualityNotes, !q.isEmpty {
                        Text("微内核质检：\(q)")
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

                    Text("全能参考视频提示词（\(job.videoPrompt.count) 字 · 拾花集 2.1 SOP）")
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
        .background(isSelected ? Color.accentColor.opacity(0.06) : Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(
                    isSelected
                        ? Color.accentColor.opacity(0.65)
                        : (job.status == "done" ? Color.green.opacity(0.3) : Color.primary.opacity(0.08)),
                    lineWidth: isSelected ? 1.5 : 1
                )
        )
    }
}

// MARK: - Video Post-Production & Seed Audio 1.5 Sheet

private struct VideoPostEditSheet: View {
    @ObservedObject var vm: AppViewModel
    let jobId: String

    private var job: BatchJob? {
        vm.currentBatch?.jobs.first(where: { $0.id == jobId })
    }

    private var hasVideo: Bool {
        if let path = job?.outputPath {
            return FileManager.default.fileExists(atPath: path)
        }
        return false
    }

    var body: some View {
        VStack(spacing: 12) {
            // Sheet Header
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("成片后期精修 & Seed Audio 1.5 配音台")
                        .font(.headline.bold())
                    if let j = job {
                        Text("#\(j.index) · \(j.region) · \(j.title)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer()
                if let j = job,
                   let orig = j.originalOutputPath,
                   orig != j.outputPath,
                   FileManager.default.fileExists(atPath: orig) {
                    Button(action: {
                        Task { await vm.postEditJob(jobId: jobId, operation: "restore_original") }
                    }) {
                        Text("恢复原片")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundColor(.orange)
                            .padding(.horizontal, 12)
                            .frame(height: 32)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Color.orange.opacity(0.14)))
                            .contentShape(RoundedRectangle(cornerRadius: 8))
                    }
                    .buttonStyle(.plain)
                    .disabled(vm.isPostEditing)
                }
                Button(action: { vm.closePostEditSheet() }) {
                    Text("完成")
                        .font(.system(size: 13.5, weight: .bold))
                        .foregroundColor(.white)
                        .padding(.horizontal, 18)
                        .frame(height: 32)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.blue))
                        .contentShape(RoundedRectangle(cornerRadius: 8))
                }
                .buttonStyle(.plain)
            }

            Divider()

            // Pro Vertical Studio Split: Left tight 9:16 portrait video stage (zero black bars!) | Right editing panel
            HStack(alignment: .top, spacing: 18) {
                if let path = job?.outputPath, FileManager.default.fileExists(atPath: path) {
                    let vidURL = URL(fileURLWithPath: path)
                    let aspect = videoNaturalAspectRatio(for: vidURL)
                    let isPortrait = aspect < 0.95
                    let stageH: CGFloat = isPortrait ? 500 : 210
                    let stageW: CGFloat = isPortrait ? min(320, max(240, stageH * aspect)) : 340

                    VStack(spacing: 8) {
                        NativeVideoPlayer(url: vidURL)
                            .frame(width: stageW, height: stageH)
                            .clipShape(RoundedRectangle(cornerRadius: 16))
                            .overlay(
                                RoundedRectangle(cornerRadius: 16)
                                    .stroke(Color.primary.opacity(0.16), lineWidth: 1.5)
                            )
                            .shadow(color: Color.black.opacity(0.20), radius: 10, y: 3)

                        HStack {
                            Text(vidURL.lastPathComponent)
                                .font(.caption2.monospaced())
                                .foregroundColor(.secondary)
                                .lineLimit(1)
                            Spacer()
                            Button("Finder") { vm.revealInFinder(path: path) }
                                .font(.caption2.bold())
                                .buttonStyle(.link)
                        }
                        .frame(width: stageW)
                    }
                } else {
                    VStack(spacing: 12) {
                        Image(systemName: "waveform.badge.mic")
                            .font(.system(size: 38))
                            .foregroundColor(.purple)
                        Text("尚未生成视频")
                            .font(.subheadline.bold())
                        Text("可先用右侧「Seed Audio 1.5」试配对白/音效，生成视频后再做剪裁、静音与字幕。")
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(18)
                    .frame(width: 240, height: 420)
                    .background(Color.purple.opacity(0.07))
                    .clipShape(RoundedRectangle(cornerRadius: 16))
                    .overlay(
                        RoundedRectangle(cornerRadius: 16)
                            .stroke(Color.purple.opacity(0.18), lineWidth: 1)
                    )
                }

                // Right Editing Column
                VStack(alignment: .leading, spacing: 12) {
                    if vm.isPostEditing {
                        HStack(spacing: 8) {
                            ProgressView().controlSize(.small)
                            Text("正在处理中（FFmpeg 为秒级完成，LibTV AI 去字幕 / Seed Audio 1.5 约需 1–3 分钟）…")
                                .font(.caption)
                                .foregroundColor(.accentColor)
                            Spacer()
                        }
                        .padding(8)
                        .background(Color.accentColor.opacity(0.1))
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    }

                    Picker("", selection: $vm.postActiveTab) {
                        Text("剪裁 & 静音").tag(0)
                        Text("去字幕 & 配字幕").tag(1)
                        Text("Seed Audio 1.5 配音").tag(2)
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()

                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) {
                            if vm.postActiveTab == 0 {
                                trimAndMutePanel
                            } else if vm.postActiveTab == 1 {
                                subtitlesPanel
                            } else {
                                seedAudioPanel
                            }
                        }
                        .padding(2)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding(18)
        .frame(width: 920, height: 630)
    }

    private var trimAndMutePanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            GroupBox(label: Label("时间剪裁 & 画面底部裁切（本地 FFmpeg · 零成本）", systemImage: "scissors")) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 14) {
                        HStack {
                            Text("开始秒数")
                                .font(.caption)
                            TextField("0", value: $vm.postStartSec, format: .number)
                                .textFieldStyle(.roundedBorder)
                                .frame(width: 72)
                        }
                        HStack {
                            Text("结束秒数（0=不截尾）")
                                .font(.caption)
                            TextField("0", value: $vm.postEndSec, format: .number)
                                .textFieldStyle(.roundedBorder)
                                .frame(width: 72)
                        }
                        Spacer()
                    }
                    HStack {
                        Text("底部画面裁切比例：\(Int(vm.postCropBottomPct))%")
                            .font(.caption)
                        Slider(value: $vm.postCropBottomPct, in: 0...30, step: 1)
                    }
                    Button(action: {
                        Task {
                            var params: [String: Any] = [
                                "start_sec": max(0.0, vm.postStartSec),
                                "crop_bottom_ratio": vm.postCropBottomPct / 100.0
                            ]
                            if vm.postEndSec > 0 {
                                params["end_sec"] = vm.postEndSec
                            }
                            await vm.postEditJob(jobId: jobId, operation: "trim_crop", extraParams: params)
                        }
                    }) {
                        Label("执行剪裁（FFmpeg）", systemImage: "scissors")
                            .font(.caption.bold())
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!hasVideo || vm.isPostEditing)
                }
                .padding(8)
            }

            GroupBox(label: Label("声音屏蔽（本地 FFmpeg · 零成本）", systemImage: "speaker.slash.fill")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("一键静音原视频声轨（保留兼容静音音轨，后续可再叠加 Seed Audio 1.5 重新配音或配音效）。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Button(action: {
                        Task {
                            await vm.postEditJob(
                                jobId: jobId,
                                operation: "mute",
                                extraParams: ["keep_silent_track": true]
                            )
                        }
                    }) {
                        Label("一键屏蔽声音（静音）", systemImage: "speaker.slash.fill")
                            .font(.caption.bold())
                    }
                    .buttonStyle(.bordered)
                    .tint(.orange)
                    .disabled(!hasVideo || vm.isPostEditing)
                }
                .padding(8)
            }
        }
    }

    private var subtitlesPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            GroupBox(label: Label("去字幕（LibTV AI 无痕擦除 / FFmpeg 零成本模糊）", systemImage: "text.badge.xmark")) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("LibTV AI 智能去字幕（Seedance 2.5 Flash 重绘背景）")
                            .font(.caption.bold())
                        Spacer()
                        Picker("", selection: $vm.postCleanSubResolution) {
                            Text("480P（省积分）").tag("480p")
                            Text("720P").tag("720p")
                        }
                        .labelsHidden()
                        .frame(width: 130)
                        Button(action: {
                            Task {
                                await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "remove_subtitles_libtv",
                                    extraParams: [
                                        "resolution": vm.postCleanSubResolution,
                                        "enable_sound": true,
                                        "model_id": "seedance_2_5_flash"
                                    ]
                                )
                            }
                        }) {
                            Label("LibTV 智能去字幕", systemImage: "sparkles")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!hasVideo || vm.isPostEditing)
                    }

                    Divider()

                    HStack {
                        Text("FFmpeg 零成本底部模糊高度：\(Int(vm.postBlurBottomPct))%")
                            .font(.caption)
                        Slider(value: $vm.postBlurBottomPct, in: 8...30, step: 1)
                        Button("底部模糊去字幕") {
                            Task {
                                await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "remove_subtitles_ffmpeg",
                                    extraParams: [
                                        "bottom_ratio": vm.postBlurBottomPct / 100.0,
                                        "blur_strength": 14
                                    ]
                                )
                            }
                        }
                        .controlSize(.small)
                        .disabled(!hasVideo || vm.isPostEditing)
                    }
                }
                .padding(8)
            }

            GroupBox(label: Label("配字幕（FFmpeg libass 自动分句压制 · 零成本）", systemImage: "captions.bubble.fill")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("自动按标点与发声字数比例切分时间轴，使用粗体白字黑描边样式硬压制到视频底部。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    TextEditor(text: $vm.postSubtitleText)
                        .font(.callout)
                        .frame(height: 82)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                    HStack {
                        Stepper("字号：\(vm.postSubtitleFontSize)", value: $vm.postSubtitleFontSize, in: 24...56, step: 2)
                            .font(.caption)
                            .controlSize(.small)
                        Toggle("先加底部暗色遮罩", isOn: $vm.postSubtitleMaskBottom)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                        Spacer()
                        Button(action: {
                            Task {
                                await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "add_subtitles",
                                    extraParams: [
                                        "subtitle_text": vm.postSubtitleText,
                                        "font_size": vm.postSubtitleFontSize,
                                        "mask_bottom_ratio": vm.postSubtitleMaskBottom ? 0.14 : 0.0
                                    ]
                                )
                            }
                        }) {
                            Label("FFmpeg 一键压制字幕", systemImage: "captions.bubble.fill")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(
                            !hasVideo
                                || vm.isPostEditing
                                || vm.postSubtitleText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        )
                    }
                }
                .padding(8)
            }
        }
    }

    private var seedAudioPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            GroupBox(label: Label("Seed Audio 1.5 重新配对白 / 音效 / BGM（已直连即梦 CLI）", systemImage: "waveform.circle.fill")) {
                VStack(alignment: .leading, spacing: 10) {
                    Picker("音频模式", selection: $vm.postAudioMode) {
                        Text("重配对白").tag("dialogue")
                        Text("重配音效").tag("sfx")
                        Text("配 BGM").tag("music")
                        Text("对白+音效混音").tag("dialogue_and_sfx")
                    }
                    .pickerStyle(.segmented)

                    if vm.postAudioMode == "dialogue" || vm.postAudioMode == "dialogue_and_sfx" {
                        HStack(spacing: 12) {
                            Picker("表现力", selection: $vm.postAudioExpression) {
                                Text("平静").tag("平静")
                                Text("自然").tag("自然")
                                Text("丰富").tag("丰富")
                            }
                            .frame(width: 150)

                            Text("语速 \(Int(vm.postAudioSpeed))")
                                .font(.caption.monospacedDigit())
                            Slider(value: $vm.postAudioSpeed, in: -40...50, step: 5)
                        }

                        HStack(spacing: 14) {
                            Toggle("克隆左侧「花花参考音频」音色", isOn: $vm.postUseRefVoice)
                                .font(.caption)
                                .toggleStyle(.checkbox)
                            if hasVideo && vm.postAudioMode == "dialogue" {
                                Toggle("同步参考当前视频画面（可与花花音色叠加）", isOn: $vm.postUseVideoRef)
                                    .font(.caption)
                                    .toggleStyle(.checkbox)
                            }
                        }
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(
                            vm.postAudioMode == "sfx"
                                ? "音效画面描述（留空默认按展厅珠宝氛围与翻画册拟音生成）"
                                : (vm.postAudioMode == "music" ? "BGM 音乐风格描述" : "对白口播台词（默认带入本条文案，可直接修改）")
                        )
                        .font(.caption)
                        .foregroundColor(.secondary)
                        TextEditor(text: $vm.postAudioPrompt)
                            .font(.callout)
                            .frame(height: 76)
                            .padding(4)
                            .background(Color(NSColor.textBackgroundColor))
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                    }

                    if vm.postAudioMode == "dialogue_and_sfx" {
                        TextField("音效/环境音描述（可选，留空自动生成展厅氛围+翡翠轻碰拟音）", text: $vm.postSfxPrompt)
                            .textFieldStyle(.roundedBorder)
                            .font(.caption)
                    }

                    if hasVideo {
                        HStack(spacing: 14) {
                            Toggle("生成后自动合成到当前视频（FFmpeg -14 LUFS）", isOn: $vm.postReplaceVideoAudio)
                                .font(.caption)
                                .toggleStyle(.checkbox)
                            if vm.postAudioMode == "sfx" || vm.postAudioMode == "music" {
                                Toggle("与原视频人声闪避混音（保留原对白）", isOn: $vm.postMixWithOriginal)
                                    .font(.caption)
                                    .toggleStyle(.checkbox)
                            }
                        }
                    }

                    HStack {
                        if let audioPath = job?.audioPath, FileManager.default.fileExists(atPath: audioPath) {
                            Button("试听最新生成音频") {
                                vm.playGeneratedAudioPreview(path: audioPath)
                            }
                            .controlSize(.small)
                            Button("音频位置") { vm.revealInFinder(path: audioPath) }
                                .font(.caption)
                                .buttonStyle(.link)
                        }
                        Spacer()
                        Button(action: {
                            Task {
                                await vm.redubJobWithSeedAudio(
                                    jobId: jobId,
                                    mode: vm.postAudioMode,
                                    prompt: vm.postAudioPrompt,
                                    sfxPrompt: vm.postSfxPrompt,
                                    useRefVoice: vm.postUseRefVoice,
                                    useVideoRef: vm.postUseVideoRef,
                                    expression: vm.postAudioExpression,
                                    speed: Int(vm.postAudioSpeed),
                                    replaceVideoAudio: hasVideo && vm.postReplaceVideoAudio,
                                    mixWithOriginal: vm.postMixWithOriginal
                                )
                            }
                        }) {
                            Label(
                                hasVideo && vm.postReplaceVideoAudio
                                    ? "即梦 Seed Audio 1.5 生成并合成到视频"
                                    : "即梦 Seed Audio 1.5 生成配音",
                                systemImage: "waveform.badge.plus"
                            )
                            .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(vm.isPostEditing)
                    }
                }
                .padding(8)
            }
        }
    }
}

/// Read the video's true display aspect ratio (width / height) so 9:16 portrait videos render edge-to-edge without black bars.
private func videoNaturalAspectRatio(for url: URL) -> CGFloat {
    let asset = AVAsset(url: url)
    if let track = asset.tracks(withMediaType: .video).first {
        let transformed = track.naturalSize.applying(track.preferredTransform)
        let w = abs(transformed.width)
        let h = abs(transformed.height)
        if w > 1 && h > 1 {
            return min(2.4, max(0.45, w / h))
        }
    }
    return 9.0 / 16.0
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
        view.videoGravity = .resizeAspect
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
