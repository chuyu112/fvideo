import AVFoundation
import AVKit
import AppKit
import SwiftUI

struct VideoTasksView: View {
    @ObservedObject var vm: AppViewModel
    @AppStorage("FVideo.taskTableLayout") private var showTable = false
    @State private var selectedTask: String?
    @State private var deleting: TaskRow?
    @State private var confirmingSave: TaskRow?
    @State private var edits: [String: TaskEdit] = [:]

    private struct TaskRow: Identifiable {
        let run: BatchRecord
        let job: BatchJob
        var id: String { job.id }
        var canStop: Bool { run.independentTask == true && run.isActive }
    }

    private struct TaskEdit {
        let original: BatchJob
        let updated: BatchJob

        var copyChanged: Bool {
            original.copywriting.trimmingCharacters(in: .whitespacesAndNewlines)
                != updated.copywriting.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        var promptChanged: Bool {
            original.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
                != updated.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        var hasChanges: Bool {
            original.title != updated.title
                || original.copywriting != updated.copywriting
                || original.videoPrompt != updated.videoPrompt
                || original.duration != updated.duration
        }

        func applies(to job: BatchJob) -> Bool {
            original.title == job.title
                && original.copywriting == job.copywriting
                && original.videoPrompt == job.videoPrompt
                && original.duration == job.duration
        }
    }

    private var tasks: [TaskRow] {
        vm.batches.flatMap { run in run.jobs.map { TaskRow(run: run, job: $0) } }.sorted { left, right in
            if left.run.createdAt != right.run.createdAt { return left.run.createdAt > right.run.createdAt }
            return left.job.index == right.job.index ? left.id < right.id : left.job.index < right.job.index
        }
    }

    var body: some View {
        let rows = tasks
        let hasActiveTasks = vm.batches.contains(where: \.isActive)
        VStack(spacing: 10) {
            HStack {
                Text("视频任务").font(.headline)
                Spacer()
                Picker("显示方式", selection: $showTable) {
                    Label("表格", systemImage: "tablecells").tag(true)
                    Label("卡片", systemImage: "rectangle.grid.1x2").tag(false)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 160)
            }
            HStack(alignment: .top, spacing: 12) {
                if rows.isEmpty {
                    Text("创建任务后，选题、文案和分镜会在这里逐条显示。")
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if showTable {
                    taskTable(rows)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 10) {
                            ForEach(rows) { row in taskCard(row) }
                        }
                        .padding(.vertical, 2)
                    }
                }
                previewPane
            }
        }
        .task(id: hasActiveTasks) {
            guard hasActiveTasks else { return }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 8_000_000_000)
                guard !Task.isCancelled else { return }
                await vm.loadBatches()
            }
        }
        .alert(
            "删除这条任务？",
            isPresented: Binding(
                get: { deleting != nil },
                set: { if !$0 { deleting = nil } }
            )
        ) {
            Button("取消", role: .cancel) {}
            Button("删除", role: .destructive) {
                if let row = deleting {
                    edits.removeValue(forKey: row.id)
                    if selectedTask == row.id { selectedTask = nil }
                    vm.deleteJob(runId: row.run.id, jobId: row.id)
                }
                deleting = nil
            }
        } message: {
            Text("任务本身会被删除，已导出的成片仍保留在输出目录。")
        }
        .alert(
            "保存修改",
            isPresented: Binding(
                get: { confirmingSave != nil },
                set: { if !$0 { confirmingSave = nil } }
            )
        ) {
            Button("取消", role: .cancel) {}
            if let row = confirmingSave, hasPromptEdits(row) {
                Button("仅保存当前内容") {
                    let target = row
                    confirmingSave = nil
                    commitSave(target, syncPrompt: false)
                }
            }
            Button("确定") {
                if let row = confirmingSave {
                    let target = row
                    confirmingSave = nil
                    commitSave(target, syncPrompt: true)
                }
            }
        } message: {
            Text("口播文案已修改，确定后将保存并同步更新视频提示词。")
        }
        .sheet(
            isPresented: Binding(
                get: { vm.postEditJobId != nil },
                set: { if !$0 { vm.closePostEditSheet() } }
            )
        ) {
            if let jobId = vm.postEditJobId { VideoPostEditSheet(vm: vm, jobId: jobId) }
        }
    }

    private func canDelete(_ row: TaskRow) -> Bool {
        !vm.isPostEditing && (row.run.independentTask == true || row.run.jobs.count <= 1 || (!row.run.isActive && !row.job.isDrafting))
    }

    private func canReview(_ row: TaskRow) -> Bool {
        let cur = editableJob(row)
        return !cur.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !cur.copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !cur.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func taskTable(_ rows: [TaskRow]) -> some View {
        VStack(spacing: 8) {
            Table(rows, selection: $selectedTask) {
                TableColumn("序号") { row in Text("\(row.job.index)").monospacedDigit() }.width(36)
                TableColumn("地区") { row in Text(row.job.region) }.width(54)
                TableColumn("选题") { row in
                    let curTitle = editableJob(row).title
                    Text(curTitle.isEmpty ? "正在选题" : curTitle)
                        .lineLimit(1)
                        .help(curTitle)
                }.width(min: 112, ideal: 210)
                TableColumn("状态") { row in
                    HStack(spacing: 4) {
                        Text(row.run.runStatus == "CANCELLED" ? "已停止" : row.job.displayStatus)
                        if row.job.isScored {
                            Text("🎵已配乐")
                                .font(.system(size: 9.5, weight: .bold))
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Color.pink.opacity(0.16))
                                .foregroundColor(.pink)
                                .clipShape(Capsule())
                        }
                    }
                    .help(row.job.error ?? row.job.detail)
                }.width(min: 88, ideal: 120)
                TableColumn("时长") { row in
                    Text(editableJob(row).duration.map { "\($0)s" } ?? "—").monospacedDigit()
                }.width(42)
                TableColumn("操作") { row in
                    HStack(spacing: 7) {
                        if vm.canSubmitSingleVideo(row.job, in: row.run) {
                            Button(row.job.status == "failed" ? "重试视频" : "生视频") {
                                activate(row)
                                vm.runCurrentBatchVideos(onlyJobId: row.id)
                            }
                        } else if row.canStop {
                            Button("停止") { vm.stopVideoTask(row.run.id) }
                        } else if let path = row.job.outputPath {
                            Button("播放") { activate(row); vm.playPreviewVideo(path: path) }
                            if let scored = row.job.scoredVideoPath,
                               !scored.isEmpty,
                               FileManager.default.fileExists(atPath: scored) {
                                Button("播放配乐版") {
                                    activate(row)
                                    vm.playPreviewVideo(path: scored)
                                }
                                .foregroundColor(.pink)
                            }
                        }
                        Button("编辑") {
                            selectedTask = selectedTask == row.id ? nil : row.id
                            vm.expandedJobIds.insert(row.id)
                        }
                        if canReview(row) {
                            Button("审核") {
                                vm.sendJobToDirectorReview(run: row.run, job: editableJob(row))
                            }
                            .foregroundColor(.purple)
                            .disabled(vm.isPiThinking)
                        }
                        if canDelete(row) {
                            Button(action: { deleting = row }) {
                                Image(systemName: "trash")
                                    .foregroundColor(.red.opacity(0.85))
                            }
                            .help("删除这条任务")
                        }
                    }
                    .buttonStyle(.borderless)
                }.width(min: 196, ideal: 240)
            }
            if let row = rows.first(where: { $0.id == selectedTask }) {
                ScrollView { taskCard(row) }
                    .frame(maxHeight: 340)
            }
        }
    }

    private func editableJob(_ row: TaskRow) -> BatchJob {
        guard let edit = edits[row.id], edit.applies(to: row.job) else { return row.job }
        var job = row.job
        job.title = edit.updated.title
        job.copywriting = edit.updated.copywriting
        job.videoPrompt = edit.updated.videoPrompt
        job.duration = edit.updated.duration
        return job
    }

    private func hasUnsavedEdits(_ row: TaskRow) -> Bool {
        guard let edit = edits[row.id], edit.applies(to: row.job) else { return false }
        return edit.hasChanges
    }

    private func hasCopyEdits(_ row: TaskRow) -> Bool {
        guard let edit = edits[row.id], edit.applies(to: row.job) else { return false }
        return edit.copyChanged
    }

    private func hasPromptEdits(_ row: TaskRow) -> Bool {
        guard let edit = edits[row.id], edit.applies(to: row.job) else { return false }
        return edit.promptChanged
    }

    private func commitSave(_ row: TaskRow, syncPrompt: Bool) {
        let draft = editableJob(row)
        Task {
            let ok = await vm.saveJobEdits(runId: row.run.id, job: draft, syncPrompt: syncPrompt)
            if ok {
                edits.removeValue(forKey: row.id)
            }
        }
    }

    private func activate(_ row: TaskRow) {
        guard var run = vm.batches.first(where: { $0.id == row.run.id }),
              let index = run.jobs.firstIndex(where: { $0.id == row.id }) else { return }
        run.jobs[index] = editableJob(TaskRow(run: run, job: run.jobs[index]))
        vm.currentBatch = run
    }

    private func taskCard(_ row: TaskRow) -> some View {
        let spec = vm.models.first(where: { $0.id == row.run.modelId }) ?? vm.currentModelSpec
        return JobCardView(
            job: Binding(
                get: { editableJob(row) },
                set: { edits[row.id] = TaskEdit(original: row.job, updated: $0) }
            ),
            fallbackDuration: row.run.duration,
            minDuration: spec.minDuration,
            maxDuration: spec.maxDuration,
            wardrobeOutfits: vm.wardrobeOutfits,
            isOutfitBlocked: { vm.wardrobeOutfitIsBlocked($0.path) },
            skeletons: vm.enabledSkeletons,
            isRegenerating: vm.regeneratingCopyJobIds.contains(row.id),
            isSaving: vm.savingJobIds.contains(row.id),
            hasUnsavedChanges: hasUnsavedEdits(row),
            hasCopyChanges: hasCopyEdits(row),
            isOutfitPinned: vm.manuallyPinnedOutfitJobIds.contains(row.id),
            isExpanded: vm.expandedJobIds.contains(row.id),
            isBusy: row.run.isActive || vm.isPostEditing,
            canDelete: canDelete(row),
            canReview: canReview(row),
            isDirectorBusy: vm.isPiThinking,
            canStartVideo: vm.canSubmitSingleVideo(row.job, in: row.run),
            isStopped: row.run.runStatus == "CANCELLED",
            onStop: row.canStop ? { vm.stopVideoTask(row.run.id) } : nil,
            onToggleExpand: {
                if vm.expandedJobIds.contains(row.id) {
                    vm.expandedJobIds.remove(row.id)
                } else {
                    vm.expandedJobIds.insert(row.id)
                }
            },
            onSaveEdits: {
                if hasCopyEdits(row) {
                    confirmingSave = row
                } else {
                    commitSave(row, syncPrompt: false)
                }
            },
            onDiscardEdits: {
                edits.removeValue(forKey: row.id)
            },
            onReviewInDirector: {
                vm.sendJobToDirectorReview(run: row.run, job: editableJob(row))
            },
            onSelectOutfit: { activate(row); vm.assignManualOutfit(jobId: row.id, outfit: $0) },
            onPlay: { activate(row); vm.playPreviewVideo(path: $0) },
            onReveal: { vm.revealInFinder(path: $0) },
            onRetrySingle: { activate(row); vm.runCurrentBatchVideos(onlyJobId: row.id) },
            onDeleteSingle: { deleting = row },
            onOpenPostEdit: { activate(row); vm.openPostEditSheet(for: row.id) },
            onRegenerateCopy: { id, onlyStage2 in
                activate(row)
                vm.regenerateJobWithSkeleton(jobId: row.id, skeletonId: id, onlyStage2: onlyStage2)
            }
        )
    }

    @ViewBuilder private var previewPane: some View {
        if let videoPath = vm.previewVideoPath, FileManager.default.fileExists(atPath: videoPath) {
            let vidURL = URL(fileURLWithPath: videoPath)
            let aspect = videoNaturalAspectRatio(for: vidURL)
            let isPortrait = aspect < 0.95
            let stageW: CGFloat = isPortrait ? 284 : 330
            let stageH: CGFloat = isPortrait
                ? min(490, max(340, stageW / aspect))
                : min(240, max(160, stageW / aspect))
            let matchedRow = tasks.first(where: { $0.job.outputPath == videoPath })
            let matchedJob = matchedRow?.job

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

                NativeVideoPlayer(
                    url: vidURL,
                    playToken: vm.previewPlayToken,
                    stageWidth: stageW,
                    stageHeight: stageH
                )
                .id(vidURL.path)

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
                        Button(action: { if let matchedRow { activate(matchedRow); vm.openPostEditSheet(for: j.id) } }) {
                            HStack(spacing: 4) {
                                Image(systemName: "slider.horizontal.3")
                                    .font(.system(size: 11, weight: .medium))
                                Text("后期 / 配音")
                                    .font(.system(size: 12, weight: .medium))
                                    .lineLimit(1)
                            }
                            .foregroundColor(.white)
                            .frame(maxWidth: .infinity)
                            .frame(height: 30)
                            .background(RoundedRectangle(cornerRadius: 7).fill(Color.indigo))
                            .contentShape(RoundedRectangle(cornerRadius: 7))
                        }
                        .buttonStyle(.plain)
                    }

                    Button(action: { vm.revealInFinder(path: videoPath) }) {
                        HStack(spacing: 4) {
                            Image(systemName: "folder")
                                .font(.system(size: 11, weight: .medium))
                            Text("目录")
                                .font(.system(size: 12, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.primary)
                        .padding(.horizontal, 10)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.primary.opacity(0.08)))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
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

private struct JobCardView: View {
    @Binding var job: BatchJob
    let fallbackDuration: Int
    let minDuration: Int
    let maxDuration: Int
    let wardrobeOutfits: [WardrobeOutfit]
    let isOutfitBlocked: (WardrobeOutfit) -> Bool
    let skeletons: [NarrativeSkeleton]
    let isRegenerating: Bool
    let isSaving: Bool
    let hasUnsavedChanges: Bool
    let hasCopyChanges: Bool
    let isOutfitPinned: Bool
    let isExpanded: Bool
    let isBusy: Bool
    let canDelete: Bool
    let canReview: Bool
    let isDirectorBusy: Bool
    let canStartVideo: Bool
    let isStopped: Bool
    let onStop: (() -> Void)?
    let onToggleExpand: () -> Void
    let onSaveEdits: () -> Void
    let onDiscardEdits: () -> Void
    let onReviewInDirector: () -> Void
    let onSelectOutfit: (WardrobeOutfit?) -> Void
    let onPlay: (String) -> Void
    let onReveal: (String) -> Void
    let onRetrySingle: () -> Void
    let onDeleteSingle: () -> Void
    let onOpenPostEdit: () -> Void
    let onRegenerateCopy: (String?, Bool) -> Void

    @ViewBuilder private var skeletonMenu: some View {
        let title = job.skeletonId.map {
            "\(job.skeletonFamily ?? "")·\($0) \(job.skeletonShortTag ?? job.skeletonName ?? "")"
        } ?? "选用叙事骨架"
        if job.status == "done" || job.isDrafting || isBusy {
            if let family = job.skeletonFamily { SkeletonChip(text: title, family: family) }
        } else if job.skeletonId != nil || !skeletons.isEmpty {
            Menu {
                if !skeletons.isEmpty {
                    Button("随机换骨架重写") { onRegenerateCopy(nil, false) }
                    Menu("指定骨架重写") {
                        ForEach(skeletons) { skeleton in
                            Button(skeleton.chipTitle) { onRegenerateCopy(skeleton.id, false) }
                        }
                    }
                }
                if job.guestCopy != nil {
                    Button("按当前口播仅重出分镜") { onRegenerateCopy(nil, true) }
                }
            } label: {
                SkeletonChip(text: title, family: job.skeletonFamily ?? "")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .disabled(isRegenerating)
        }
    }

    private func copySegment(_ label: String, _ copy: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(label).font(.caption2.bold()).foregroundStyle(.secondary)
            Text(copy).font(.caption)
        }
    }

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
        case "planned", "drafting": return .purple
        case "escalated", "failed": return .red
        default: return .secondary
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
                if !job.isDrafting || job.duration != nil {
                    Text("\(effectiveDuration)s")
                        .font(.caption2.bold().monospacedDigit())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.purple.opacity(0.14))
                        .foregroundColor(.purple)
                        .clipShape(Capsule())
                }
                Text(job.title.isEmpty ? "正在选题" : job.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                if job.isScored {
                    Label("已配乐", systemImage: "music.note")
                        .font(.caption2.bold())
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Color.pink.opacity(0.16))
                        .foregroundColor(.pink)
                        .clipShape(Capsule())
                        .help(job.scoredVideoPath ?? job.outputPath ?? "已通过 Seed Audio 1.5 配乐")
                }
                Text(isStopped ? "已停止" : job.displayStatus)
                    .font(.caption2.bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(statusColor.opacity(0.16))
                    .foregroundColor(statusColor)
                    .clipShape(Capsule())
                if let onStop {
                    Button("停止", action: onStop).buttonStyle(.link)
                }
            }

            if job.status == "running" {
                ProgressView(value: Double(job.progress), total: 100)
                    .progressViewStyle(.linear)
            }

            HStack(spacing: 6) {
                if !job.isDrafting && ((job.outfitName?.isEmpty == false) || wardrobeOutfits.count > 1) {
                    if let oPath = job.outfitPath,
                       FileManager.default.fileExists(atPath: oPath),
                       let thumb = AppViewModel.cachedThumbnail(path: oPath, maxPixel: 120) {
                        Image(nsImage: thumb)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 34, height: 20)
                            .background(Color(NSColor.windowBackgroundColor))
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
                                    if isOutfitBlocked(outfit) {
                                        Text("#\(idx + 1) \(outfit.name) · 需重新生成")
                                    } else if job.outfitId == outfit.id {
                                        Label("#\(idx + 1) \(outfit.name)", systemImage: "checkmark")
                                    } else {
                                        Text("#\(idx + 1) \(outfit.name)")
                                    }
                                }
                                .disabled(isOutfitBlocked(outfit))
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
                }
                skeletonMenu
                Spacer(minLength: 0)
            }

            if !job.copywriting.isEmpty {
                Text(job.copywriting)
                    .font(.callout)
                    .lineLimit(isExpanded ? nil : 2)
            } else if let topic = job.topicSummary, !topic.isEmpty {
                Text(topic)
                    .font(.callout)
                    .lineLimit(2)
            }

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

            if job.isScored,
               let scoredPath = job.scoredVideoPath,
               !scoredPath.isEmpty,
               FileManager.default.fileExists(atPath: scoredPath) {
                HStack(spacing: 6) {
                    Image(systemName: "music.note.tv.fill")
                        .font(.system(size: 11))
                        .foregroundColor(.pink)
                    Text("配乐版：\(URL(fileURLWithPath: scoredPath).lastPathComponent)")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundColor(.pink)
                        .lineLimit(1)
                    Spacer()
                    Button("播放配乐版") {
                        onPlay(scoredPath)
                    }
                    .controlSize(.mini)
                    .buttonStyle(.borderedProminent)
                    .tint(.pink)
                    Button("Finder 定位") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: scoredPath)])
                    }
                    .controlSize(.mini)
                    .buttonStyle(.borderless)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(Color.pink.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }

            let errText = (job.error ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let hasGateWarning = job.gateCheck?.passed == false
            if !errText.isEmpty || hasGateWarning {
                HStack(spacing: 8) {
                    if !errText.isEmpty {
                        Text(errText)
                            .font(.caption)
                            .foregroundColor(.red)
                            .lineLimit(2)
                    }
                    Spacer()
                    if hasGateWarning {
                        Label("体检警告", systemImage: "exclamationmark.triangle.fill")
                            .font(.caption2)
                            .foregroundColor(.orange)
                    }
                }
            }

            HStack(spacing: 7) {
                let canOpenEditor = (!isBusy && (!job.isDrafting || isStopped)) || !job.copywriting.isEmpty || !job.videoPrompt.isEmpty
                if canOpenEditor {
                    let expandTitle = (!isBusy && (!job.isDrafting || isStopped)) ? "编辑" : (job.videoPrompt.isEmpty ? "查看文案" : "查看详情")
                    Button(action: onToggleExpand) {
                        HStack(spacing: 3) {
                            Image(systemName: isExpanded ? "chevron.up" : "square.and.pencil")
                                .font(.system(size: 10.5, weight: .medium))
                            Text(isExpanded ? "收起" : (hasUnsavedChanges ? "\(expandTitle)·未保存" : expandTitle))
                                .font(.system(size: 11.5, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(hasUnsavedChanges && !isExpanded ? .orange : .accentColor)
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    .buttonStyle(.link)
                }

                if canReview {
                    Button(action: onReviewInDirector) {
                        HStack(spacing: 3) {
                            Image(systemName: "checkmark.bubble")
                                .font(.system(size: 10.5, weight: .medium))
                            Text("导演审核")
                                .font(.system(size: 11.5, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.purple)
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    .buttonStyle(.link)
                    .disabled(isDirectorBusy)
                    .help("把本条任务的标题、文案和提示词发到右侧导演台审核，可给建议或直接修改")
                }

                if !job.videoPrompt.isEmpty {
                    Button(action: {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(job.videoPrompt, forType: .string)
                    }) {
                        HStack(spacing: 3) {
                            Image(systemName: "doc.on.doc")
                                .font(.system(size: 10.5, weight: .medium))
                            Text(job.isDrafting ? "复制提示词" : "复制")
                                .font(.system(size: 11.5, weight: .medium))
                                .lineLimit(1)
                        }
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    .buttonStyle(.link)
                }

                if canDelete {
                    Button(action: onDeleteSingle) {
                        HStack(spacing: 3) {
                            Image(systemName: "trash")
                                .font(.system(size: 10.5, weight: .medium))
                            Text("删除")
                                .font(.system(size: 11.5, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.red.opacity(0.85))
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    .buttonStyle(.link)
                }

                Spacer(minLength: 4)

                if let out = job.outputPath, FileManager.default.fileExists(atPath: out) {
                    Button(action: { onPlay(out) }) {
                        HStack(spacing: 4) {
                            Image(systemName: "play.circle")
                                .font(.system(size: 11, weight: .medium))
                            Text("播放")
                                .font(.system(size: 12, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.white)
                        .padding(.horizontal, 10)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.blue))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)

                    Button(action: onOpenPostEdit) {
                        HStack(spacing: 4) {
                            Image(systemName: "slider.horizontal.3")
                                .font(.system(size: 11, weight: .medium))
                            Text("后期/配音")
                                .font(.system(size: 12, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.indigo)
                        .padding(.horizontal, 10)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.indigo.opacity(0.14)))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)
                    .disabled(isBusy)

                    Button(action: { onReveal(out) }) {
                        HStack(spacing: 4) {
                            Image(systemName: "folder")
                                .font(.system(size: 11, weight: .medium))
                            Text("目录")
                                .font(.system(size: 12, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.primary)
                        .padding(.horizontal, 10)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.primary.opacity(0.08)))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)
                } else if canStartVideo {
                    if !isBusy && !job.isDrafting {
                        Button(action: onOpenPostEdit) {
                            HStack(spacing: 4) {
                                Image(systemName: "waveform")
                                    .font(.system(size: 11, weight: .medium))
                                Text("配音")
                                    .font(.system(size: 12, weight: .medium))
                                    .lineLimit(1)
                            }
                            .foregroundColor(.purple)
                            .padding(.horizontal, 10)
                            .frame(height: 30)
                            .background(RoundedRectangle(cornerRadius: 7).fill(Color.purple.opacity(0.12)))
                            .contentShape(RoundedRectangle(cornerRadius: 7))
                            .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(.plain)
                    }

                    let isNewVideo = job.isDrafting || job.status == "planned"
                    Button(action: onRetrySingle) {
                        HStack(spacing: 4) {
                            Image(systemName: isNewVideo ? "video" : "arrow.clockwise")
                                .font(.system(size: 11, weight: .medium))
                            Text(isNewVideo ? "生视频" : "重试")
                                .font(.system(size: 12, weight: .medium))
                                .lineLimit(1)
                        }
                        .foregroundColor(.white)
                        .padding(.horizontal, 11)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.blue))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)
                }
            }

            if isExpanded && !isBusy && (!job.isDrafting || isStopped) {
                Divider()
                VStack(alignment: .leading, spacing: 8) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("任务标题")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        TextField("输入任务标题", text: $job.title)
                            .textFieldStyle(.roundedBorder)
                            .font(.callout)
                    }

                    HStack {
                        Text("口播文案（可直接修改）")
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
                    if let guest = job.guestCopy, let pivot = job.pivotLine, let spokesperson = job.spokespersonCopy {
                        VStack(alignment: .leading, spacing: 4) {
                            copySegment("第一段 · 开场", guest)
                            copySegment("第二段 · 实力与货品", pivot)
                            copySegment("第三段 · 收口", spokesperson)
                        }
                    }
                    TextEditor(text: $job.copywriting)
                        .help("直接编辑完整口播文案")
                        .font(.callout)
                        .frame(height: 76)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    Text("视频提示词（\(job.videoPrompt.count) 字 · 可直接修改）")
                        .font(.caption.bold())
                        .foregroundColor(.secondary)
                    TextEditor(text: $job.videoPrompt)
                        .font(.caption.monospaced())
                        .frame(height: 220)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    HStack(spacing: 8) {
                        Button(action: onSaveEdits) {
                            HStack(spacing: 4) {
                                if isSaving {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "checkmark.circle.fill")
                                        .font(.system(size: 11, weight: .semibold))
                                }
                                Text(isSaving ? (hasCopyChanges ? "保存并更新提示词中…" : "保存中…") : "保存修改")
                                    .font(.caption.bold())
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .disabled(!hasUnsavedChanges || isSaving)

                        if hasUnsavedChanges {
                            Button("还原", action: onDiscardEdits)
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                                .disabled(isSaving)
                        }

                        Spacer()

                        if canReview {
                            Button(action: onReviewInDirector) {
                                Label("发给右侧导演台审核", systemImage: "checkmark.bubble")
                                    .font(.caption.bold())
                            }
                            .buttonStyle(.bordered)
                            .tint(.purple)
                            .controlSize(.small)
                            .disabled(isDirectorBusy)
                        }
                    }
                }
            } else if isExpanded && !job.videoPrompt.isEmpty {
                Divider()
                Text("视频提示词")
                    .font(.caption.bold())
                    .foregroundColor(.secondary)
                ScrollView {
                    Text(job.videoPrompt)
                        .font(.caption.monospaced())
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(8)
                }
                .frame(height: 220)
                .background(Color(NSColor.textBackgroundColor))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(
                    job.status == "done" ? Color.green.opacity(0.3) : Color.primary.opacity(0.08),
                    lineWidth: 1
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
                            .id(vidURL.path)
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
                            Text("正在处理中（FFmpeg 为秒级完成，AI 去字幕 / Seed Audio 1.5 约需 1–3 分钟）…")
                                .font(.caption)
                                .foregroundColor(.accentColor)
                            Spacer()
                        }
                        .padding(8)
                        .background(Color.accentColor.opacity(0.1))
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    }

                    Picker("", selection: $vm.postActiveTab) {
                        Text("剪裁·合并·静音").tag(0)
                        Text("去字幕 & 双字幕").tag(1)
                        Text("配音（Seed 1.5 / 2.0）").tag(2)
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
            GroupBox(label: Label("剪掉 AI 穿帮 / Bug 片段（中间抠除并无缝缝合 · FFmpeg）", systemImage: "wand.and.rays")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("发现某几秒画面手部/人脸/翡翠穿帮？填入穿帮起止秒数（支持多段，如 4.2-5.8, 10.0-11.2），一键剪掉并无缝拼接前后画面与音轨。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    HStack(spacing: 8) {
                        Text("开始")
                            .font(.caption)
                        TextField("4.2", value: $vm.postCutStartSec, format: .number)
                            .textFieldStyle(.roundedBorder)
                            .frame(width: 64)
                        Text("到")
                            .font(.caption)
                        TextField("5.8", value: $vm.postCutEndSec, format: .number)
                            .textFieldStyle(.roundedBorder)
                            .frame(width: 64)
                        Text("秒")
                            .font(.caption)
                        Button("+ 加入待剪段") {
                            guard vm.postCutEndSec > vm.postCutStartSec else { return }
                            let seg = String(format: "%.2f-%.2f", vm.postCutStartSec, vm.postCutEndSec)
                            if vm.postCutRangesText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                vm.postCutRangesText = seg
                            } else {
                                vm.postCutRangesText += ", " + seg
                            }
                        }
                        .controlSize(.small)
                        .disabled(vm.postCutEndSec <= vm.postCutStartSec)
                        Spacer()
                    }
                    HStack(spacing: 8) {
                        TextField("待剪除区间，例如：4.2-5.8 或 2.0-3.1, 8.5-9.4", text: $vm.postCutRangesText)
                            .textFieldStyle(.roundedBorder)
                            .font(.caption.monospaced())
                        Button(action: {
                            Task {
                                let trimmed = vm.postCutRangesText.trimmingCharacters(in: .whitespacesAndNewlines)
                                var params: [String: Any] = [:]
                                if !trimmed.isEmpty {
                                    params["cut_ranges_text"] = trimmed
                                } else if vm.postCutEndSec > vm.postCutStartSec {
                                    params["cut_ranges"] = [[vm.postCutStartSec, vm.postCutEndSec]]
                                }
                                let ok = await vm.postEditJob(jobId: jobId, operation: "cut_ranges", extraParams: params)
                                if ok {
                                    vm.postCutRangesText = ""
                                }
                            }
                        }) {
                            Label("剪掉穿帮段并缝合", systemImage: "scissors.badge.ellipsis")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.red)
                        .disabled(
                            !hasVideo
                                || vm.isPostEditing
                                || (vm.postCutRangesText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                    && vm.postCutEndSec <= vm.postCutStartSec)
                        )
                    }
                }
                .padding(8)
            }

            GroupBox(label: Label("合并多段视频（同批次片段 / 本地文件 · FFmpeg 自动对齐分辨率）", systemImage: "film.stack")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("支持将本条视频与同批次其他已生成视频或本地视频按顺序合并为一条，自动统一分辨率、帧率与 48kHz 立体声音轨。")
                        .font(.caption)
                        .foregroundColor(.secondary)

                    HStack(spacing: 8) {
                        Button(action: { vm.pickLocalVideosForMerge() }) {
                            Label("添加本地视频", systemImage: "plus.rectangle.on.folder")
                                .font(.caption)
                        }
                        .controlSize(.small)

                        if let batchJobs = vm.currentBatch?.jobs {
                            let validPeers = batchJobs.filter {
                                ($0.outputPath.map { FileManager.default.fileExists(atPath: $0) } ?? false)
                            }
                            if !validPeers.isEmpty {
                                Menu {
                                    ForEach(validPeers) { peer in
                                        if let p = peer.outputPath {
                                            Button("#\(peer.index) \(peer.region) · \(URL(fileURLWithPath: p).lastPathComponent)") {
                                                vm.postMergeClips.append(p)
                                            }
                                        }
                                    }
                                } label: {
                                    Label("添加本批次视频", systemImage: "plus.circle")
                                        .font(.caption)
                                }
                                .controlSize(.small)
                            }
                        }

                        Spacer()

                        Button(action: {
                            Task {
                                let ok = await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "merge_videos",
                                    extraParams: ["clip_paths": vm.postMergeClips]
                                )
                                if ok, let newPath = vm.currentBatch?.jobs.first(where: { $0.id == jobId })?.outputPath {
                                    vm.postMergeClips = [newPath]
                                }
                            }
                        }) {
                            Label("FFmpeg 合并（\(vm.postMergeClips.count) 段）", systemImage: "arrow.triangle.merge")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(vm.postMergeClips.count < 2 || vm.isPostEditing)
                    }

                    if !vm.postMergeClips.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(Array(vm.postMergeClips.enumerated()), id: \.offset) { idx, path in
                                HStack(spacing: 6) {
                                    Text("\(idx + 1).")
                                        .font(.caption.monospacedDigit().bold())
                                        .foregroundColor(.secondary)
                                        .frame(width: 20, alignment: .trailing)
                                    Text(URL(fileURLWithPath: path).lastPathComponent)
                                        .font(.caption)
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                    Spacer()
                                    Button(action: {
                                        guard idx > 0 else { return }
                                        vm.postMergeClips.swapAt(idx, idx - 1)
                                    }) {
                                        Image(systemName: "arrow.up")
                                    }
                                    .buttonStyle(.borderless)
                                    .disabled(idx == 0)
                                    Button(action: {
                                        guard idx + 1 < vm.postMergeClips.count else { return }
                                        vm.postMergeClips.swapAt(idx, idx + 1)
                                    }) {
                                        Image(systemName: "arrow.down")
                                    }
                                    .buttonStyle(.borderless)
                                    .disabled(idx + 1 >= vm.postMergeClips.count)
                                    Button(action: {
                                        vm.postMergeClips.remove(at: idx)
                                    }) {
                                        Image(systemName: "xmark.circle.fill")
                                            .foregroundColor(.secondary)
                                    }
                                    .buttonStyle(.borderless)
                                }
                                .padding(.horizontal, 6)
                                .padding(.vertical, 3)
                                .background(Color.secondary.opacity(0.08))
                                .clipShape(RoundedRectangle(cornerRadius: 5))
                            }
                        }
                    }
                }
                .padding(8)
            }

            GroupBox(label: Label("掐头去尾 & 画面底部裁切（本地 FFmpeg · 零成本）", systemImage: "scissors")) {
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
            GroupBox(label: Label("去字幕（AI 无痕擦除 / FFmpeg 零成本模糊）", systemImage: "text.badge.xmark")) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("AI 智能去字幕（Seedance 2.5 Flash 重绘背景）")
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
                            Label("AI 智能去字幕", systemImage: "sparkles")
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

            GroupBox(label: Label("配字幕（FFmpeg libass 自动分句 · 支持简繁与中英双字幕）", systemImage: "captions.bubble.fill")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("自动按标点与字数比例同步时间轴，支持一键简繁转换及中英双语硬字幕（中文在上、英文在下）。")
                        .font(.caption)
                        .foregroundColor(.secondary)

                    HStack(spacing: 12) {
                        Text("中文格式")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        Picker("", selection: $vm.postSubtitleZhScript) {
                            Text("原样").tag("original")
                            Text("简体中文").tag("zh_hans")
                            Text("繁体中文").tag("zh_hant")
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .frame(width: 210)
                        .controlSize(.small)

                        Toggle("中英双字幕（中文 + English）", isOn: $vm.postSubtitleBilingual)
                            .font(.caption.bold())
                            .toggleStyle(.checkbox)

                        Spacer()

                        Button(action: {
                            Task {
                                await vm.transcribeJobAudio(jobId: jobId)
                            }
                        }) {
                            Label("语音识别提取", systemImage: "waveform.badge.mic")
                                .font(.caption)
                        }
                        .controlSize(.small)
                        .disabled(!hasVideo || vm.isPostEditing)
                        .help("针对无原始文案的视频，调用本机 mlx-whisper 听音提取文字")
                    }

                    TextEditor(text: $vm.postSubtitleText)
                        .font(.callout)
                        .frame(height: 82)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    if vm.postSubtitleBilingual {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("英文字幕（留空将自动按中文分句 1 对 1 翻译；也可手动粘贴，每行对应一句）")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                            TextEditor(text: $vm.postSubtitleEnglishText)
                                .font(.callout)
                                .frame(height: 64)
                                .padding(4)
                                .background(Color(NSColor.textBackgroundColor))
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    HStack(spacing: 10) {
                        Stepper("中文字号：\(vm.postSubtitleFontSize)", value: $vm.postSubtitleFontSize, in: 24...56, step: 2)
                            .font(.caption)
                            .controlSize(.small)
                        if vm.postSubtitleBilingual {
                            Stepper("英文字号：\(vm.postSubtitleEnFontSize)", value: $vm.postSubtitleEnFontSize, in: 16...40, step: 2)
                                .font(.caption)
                                .controlSize(.small)
                        }
                        Toggle("底部遮罩", isOn: $vm.postSubtitleMaskBottom)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                        Toggle("听音卡点对齐", isOn: $vm.postSubtitleAlignASR)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                            .help("关闭时直接按文案快速压制（推荐）；开启后用 mlx-whisper 锁定真实人声停顿时间戳，不改文案一字")
                        Spacer()
                        Button(action: {
                            Task {
                                var params: [String: Any] = [
                                    "subtitle_text": vm.postSubtitleText,
                                    "zh_script": vm.postSubtitleZhScript,
                                    "bilingual": vm.postSubtitleBilingual,
                                    "align_with_asr": vm.postSubtitleAlignASR,
                                    "font_size": vm.postSubtitleFontSize,
                                    "en_font_size": vm.postSubtitleEnFontSize,
                                    "mask_bottom_ratio": vm.postSubtitleMaskBottom ? 0.14 : 0.0
                                ]
                                let enTrim = vm.postSubtitleEnglishText.trimmingCharacters(in: .whitespacesAndNewlines)
                                if vm.postSubtitleBilingual && !enTrim.isEmpty {
                                    params["english_subtitle_text"] = enTrim
                                }
                                await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "add_subtitles",
                                    extraParams: params
                                )
                            }
                        }) {
                            Label(
                                vm.postSubtitleBilingual ? "FFmpeg 压制中英双字幕" : "FFmpeg 一键压制字幕",
                                systemImage: "captions.bubble.fill"
                            )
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

    private var isCommercialAudioMode: Bool {
        ["dual_pass", "bgm_only", "single_pass", "full_dub"].contains(vm.postAudioMode)
    }

    private var seedAudioPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            GroupBox(label: Label("fvideo FMcore × 即梦 CLI · Seed Audio 1.5 自动化音频台", systemImage: "waveform.circle.fill")) {
                VStack(alignment: .leading, spacing: 10) {
                    // Audio Provider selector + inline auth status
                    HStack(spacing: 10) {
                        Picker("执行器", selection: $vm.postAudioProvider) {
                            Text("即梦 CLI · Seed Audio 1.5（推荐）").tag("jimeng.seed_audio_15")
                            Text("云端 · Seed Audio 1.5（备用）").tag("libtv.cli")
                        }
                        .frame(maxWidth: 280)

                        if vm.postAudioProvider == "jimeng.seed_audio_15" && !vm.health.jimengLoggedIn {
                            Button(vm.isLoggingInJimeng ? "授权中…" : "先登录即梦") {
                                vm.triggerJimengLogin()
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.purple)
                            .controlSize(.small)
                        }
                        Spacer()
                    }

                    // Commercial 5-Stage SOP modes (top row) + legacy direct modes (second row)
                    VStack(alignment: .leading, spacing: 6) {
                        Picker("路由模式", selection: $vm.postAudioMode) {
                            Text("双轨精修 DUAL_PASS").tag("dual_pass")
                            Text("纯 BGM 跑量").tag("bgm_only")
                            Text("氛围快测").tag("single_pass")
                            Text("全量翻配").tag("full_dub")
                        }
                        .pickerStyle(.segmented)

                        HStack(spacing: 6) {
                            Text("单轨直出:")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                            ForEach(
                                [
                                    ("dialogue", "重配对白"),
                                    ("sfx", "重配音效"),
                                    ("music", "纯音乐"),
                                    ("dialogue_and_sfx", "对白+音效")
                                ],
                                id: \.0
                            ) { tag, title in
                                Button(title) {
                                    vm.postAudioMode = tag
                                    if tag == "dialogue" || tag == "dialogue_and_sfx" {
                                        if vm.postAudioPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                                           let copy = job?.copywriting {
                                            vm.postAudioPrompt = copy
                                        }
                                    }
                                }
                                .buttonStyle(.bordered)
                                .tint(vm.postAudioMode == tag ? .accentColor : .secondary)
                                .controlSize(.mini)
                            }
                        }
                    }

                    if isCommercialAudioMode {
                        Text(
                            vm.postAudioMode == "dual_pass"
                                ? "5-Stage SOP：抽离原人声 + 导出 720p 静音代理 → 并发即梦生成纯 BGM + 纯 SFX → QA 防空轨/爆音 → 三轨侧链闪避 -c:v copy 无损合轨。"
                                : (vm.postAudioMode == "bgm_only"
                                    ? "5-Stage SOP：保留原人声 + 720p 静音代理调即梦 1 次生成纯 BGM → QA → 两轨侧链闪避无损合轨。"
                                    : (vm.postAudioMode == "single_pass"
                                        ? "5-Stage SOP：720p 静音代理 1 次同出 BGM+SFX，适合无口播空镜或快速打样。"
                                        : "5-Stage SOP：720p 静音代理 + 干声参考音频 1 次重配全部配音与配乐（内置防乱读画面字幕护栏）。"))
                        )
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    }

                    if vm.postAudioMode == "dual_pass" || vm.postAudioMode == "bgm_only" {
                        HStack(spacing: 12) {
                            Text("BGM \(Int(vm.postBgmVolumeDb))dB")
                                .font(.caption.monospacedDigit())
                                .frame(width: 72, alignment: .leading)
                            Slider(value: $vm.postBgmVolumeDb, in: -20...(-8), step: 1)

                            if vm.postAudioMode == "dual_pass" {
                                Text("SFX \(Int(vm.postSfxVolumeDb))dB")
                                    .font(.caption.monospacedDigit())
                                    .frame(width: 68, alignment: .leading)
                                Slider(value: $vm.postSfxVolumeDb, in: -14...(-2), step: 1)
                            }

                            Toggle("闪避", isOn: $vm.postEnableDucking)
                                .font(.caption)
                                .toggleStyle(.checkbox)
                                .help("开启人声闪避（说话时压低 BGM、空镜自动推起）")
                            if vm.postEnableDucking {
                                Text("\(Int(vm.postDuckRatio)):1")
                                    .font(.caption.monospacedDigit())
                                    .frame(width: 28, alignment: .leading)
                                Slider(value: $vm.postDuckRatio, in: 2...8, step: 1)
                                    .frame(width: 72)
                            }
                        }
                    }

                    if vm.postAudioMode == "dialogue" || vm.postAudioMode == "dialogue_and_sfx" || vm.postAudioMode == "full_dub" {
                        if vm.postAudioMode != "full_dub" {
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
                        }

                        HStack(spacing: 14) {
                            Toggle("克隆左侧「花花参考音频」音色 (@音频1)", isOn: $vm.postUseRefVoice)
                                .font(.caption)
                                .toggleStyle(.checkbox)
                            if hasVideo && vm.postAudioMode == "dialogue" {
                                Toggle("同步参考 720p 静音代理视频画面", isOn: $vm.postUseVideoRef)
                                    .font(.caption)
                                    .toggleStyle(.checkbox)
                            }
                        }
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        Text(
                            vm.postAudioMode == "dual_pass" || vm.postAudioMode == "bgm_only" || vm.postAudioMode == "single_pass"
                                ? "BGM 曲风与情绪设定（留空自动套用轻奢商业纯器乐三层时间轴模板，严格禁人声）"
                                : (vm.postAudioMode == "sfx"
                                    ? "音效画面描述（留空默认按展厅珠宝氛围与翻画册拟音生成）"
                                    : (vm.postAudioMode == "music" ? "BGM 音乐风格描述" : "对白口播台词（默认带入本条文案，可直接修改）"))
                        )
                        .font(.caption)
                        .foregroundColor(.secondary)
                        TextEditor(text: $vm.postAudioPrompt)
                            .font(.callout)
                            .frame(height: 68)
                            .padding(4)
                            .background(Color(NSColor.textBackgroundColor))
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                    }

                    if vm.postAudioMode == "dual_pass" || vm.postAudioMode == "dialogue_and_sfx" || vm.postAudioMode == "single_pass" {
                        TextField("物理动作音效点提示（可选，商业片建议 2–4 个强动作点，留空自动套用极简 SFX 模板）", text: $vm.postSfxPrompt)
                            .textFieldStyle(.roundedBorder)
                            .font(.caption)
                    }

                    if hasVideo && !isCommercialAudioMode {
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
                                    replaceVideoAudio: hasVideo && (isCommercialAudioMode || vm.postReplaceVideoAudio),
                                    mixWithOriginal: vm.postMixWithOriginal,
                                    audioProvider: vm.postAudioProvider,
                                    bgmVolumeDb: vm.postBgmVolumeDb,
                                    sfxVolumeDb: vm.postSfxVolumeDb,
                                    enableDucking: vm.postEnableDucking,
                                    duckRatio: vm.postDuckRatio
                                )
                            }
                        }) {
                            let engineTag = vm.postAudioProvider == "jimeng.seed_audio_15" ? "即梦" : "云端"
                            Label(
                                isCommercialAudioMode
                                    ? "\(engineTag) Seed Audio 1.5 执行 \(vm.postAudioMode.uppercased()) 合轨"
                                    : (hasVideo && vm.postReplaceVideoAudio
                                        ? "\(engineTag) Seed Audio 1.5 生成并合成到视频"
                                        : "\(engineTag) Seed Audio 1.5 生成配音"),
                                systemImage: "waveform.badge.plus"
                            )
                            .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(vm.isPostEditing || (isCommercialAudioMode && !hasVideo))
                    }
                }
                .padding(8)
            }

            GroupBox(label: Label("豆包语音 2.0（Seed-TTS 2.0 · 对白/旁白重录与局部补录）", systemImage: "mic.badge.plus")) {
                VStack(alignment: .leading, spacing: 9) {
                    HStack(spacing: 8) {
                        Label(
                            vm.postDoubaoConfigured ? "火山引擎密钥已就绪" : "尚未配置火山引擎密钥",
                            systemImage: vm.postDoubaoConfigured ? "checkmark.seal.fill" : "exclamationmark.triangle.fill"
                        )
                        .font(.caption.bold())
                        .foregroundColor(vm.postDoubaoConfigured ? .green : .orange)
                        Spacer()
                        Button(vm.postDoubaoShowConfig ? "收起密钥设置" : "密钥设置") {
                            vm.postDoubaoShowConfig.toggle()
                        }
                        .controlSize(.small)
                    }

                    if vm.postDoubaoShowConfig {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("支持火山引擎新版单 API Key（推荐），或旧版 App ID + Access Token；保存到本地 workspace，不进代码仓库。")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                            SecureField("火山引擎 API Key（X-Api-Key，推荐）", text: $vm.postDoubaoApiKey)
                                .textFieldStyle(.roundedBorder)
                                .font(.caption)
                            HStack(spacing: 8) {
                                TextField("或 App ID（可选）", text: $vm.postDoubaoAppId)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.caption)
                                SecureField("Access Token（可选）", text: $vm.postDoubaoAccessKey)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.caption)
                                Button("保存密钥") {
                                    Task { await vm.saveDoubaoTTSConfig() }
                                }
                                .buttonStyle(.borderedProminent)
                                .controlSize(.small)
                            }
                        }
                        .padding(8)
                        .background(Color.secondary.opacity(0.08))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                    }

                    HStack(spacing: 10) {
                        Picker("2.0 音色", selection: $vm.postDoubaoSpeaker) {
                            Text("Vivi 2.0（自然女声）").tag("zh_female_vv_uranus_bigtts")
                            Text("小何 2.0（亲切顾问）").tag("zh_female_xiaohe_uranus_bigtts")
                            Text("知性灿灿 2.0（高级讲解）").tag("zh_female_cancan_uranus_bigtts")
                            Text("清新女声 2.0").tag("zh_female_qingxinnvsheng_uranus_bigtts")
                            Text("爽快思思 2.0").tag("zh_female_shuangkuaisisi_uranus_bigtts")
                            Text("邻家女孩 2.0").tag("zh_female_linjianvhai_uranus_bigtts")
                            Text("暖阳女声 2.0（旁白）").tag("zh_female_kefunvsheng_uranus_bigtts")
                            Text("云舟 2.0（沉稳男声）").tag("zh_male_m191_uranus_bigtts")
                            Text("小天 2.0（青年男声）").tag("zh_male_taocheng_uranus_bigtts")
                            Text("刘飞 2.0（大气男声）").tag("zh_male_liufei_uranus_bigtts")
                            Text("Dacey 2.0（英文女声）").tag("en_female_dacey_uranus_bigtts")
                            Text("Tim 2.0（英文男声）").tag("en_male_tim_uranus_bigtts")
                        }
                        .frame(maxWidth: 230)
                        .controlSize(.small)

                        TextField("或填声音复刻 2.0 ID（S_xxx）", text: $vm.postDoubaoCustomSpeaker)
                            .textFieldStyle(.roundedBorder)
                            .font(.caption)
                    }

                    Picker("应用方式", selection: $vm.postDoubaoApplyMode) {
                        Text("局部补录替换几秒").tag("patch_range")
                        Text("整条重配音轨").tag("replace_full")
                        Text("叠加旁白到原音").tag("mix_full")
                        Text("仅试听纯音频").tag("preview_only")
                    }
                    .pickerStyle(.segmented)
                    .controlSize(.small)

                    if vm.postDoubaoApplyMode == "patch_range" || vm.postDoubaoApplyMode == "mix_full" {
                        HStack(spacing: 12) {
                            HStack(spacing: 4) {
                                Text("插入起始秒")
                                    .font(.caption)
                                TextField("0", value: $vm.postDoubaoStartSec, format: .number)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 64)
                            }
                            if vm.postDoubaoApplyMode == "patch_range" {
                                HStack(spacing: 4) {
                                    Text("静音原声到（0=自动按录音时长）")
                                        .font(.caption)
                                    TextField("0", value: $vm.postDoubaoEndSec, format: .number)
                                        .textFieldStyle(.roundedBorder)
                                        .frame(width: 64)
                                }
                            }
                            Spacer()
                        }
                    }

                    TextEditor(text: $vm.postDoubaoText)
                        .font(.callout)
                        .frame(height: 62)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    HStack(spacing: 10) {
                        TextField("语气指令（可选，例：亲切自然、语速柔和）", text: $vm.postDoubaoContext)
                            .textFieldStyle(.roundedBorder)
                            .font(.caption)
                        Text("语速 \(Int(vm.postDoubaoSpeechRate))")
                            .font(.caption.monospacedDigit())
                            .frame(width: 58)
                        Slider(value: $vm.postDoubaoSpeechRate, in: -40...60, step: 5)
                            .frame(width: 110)
                    }

                    HStack {
                        if let aud = job?.audioPath, !aud.isEmpty {
                            Button(action: { vm.playGeneratedAudioPreview(path: aud) }) {
                                Label("试听最近录音", systemImage: "play.circle")
                                    .font(.caption)
                            }
                            .controlSize(.small)
                        }
                        Spacer()
                        Button(action: {
                            Task { await vm.runDoubaoTTS(jobId: jobId) }
                        }) {
                            Label(
                                vm.postDoubaoApplyMode == "preview_only"
                                    ? "豆包语音 2.0 录制试听"
                                    : (vm.postDoubaoApplyMode == "patch_range"
                                        ? "豆包语音 2.0 局部补录替换"
                                        : "豆包语音 2.0 录制并合成"),
                                systemImage: "mic.fill"
                            )
                            .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.teal)
                        .disabled(
                            vm.isPostEditing
                                || vm.postDoubaoText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                || (vm.postDoubaoApplyMode != "preview_only" && !hasVideo)
                        )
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

/// Pure AppKit AVPlayerView surface (no cramped native floating bar; paired with full-width scrubber below).
private struct RawAVPlayerSurface: NSViewRepresentable {
    let player: AVPlayer

    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .none
        view.videoGravity = .resizeAspect
        view.player = player
        return view
    }

    func updateNSView(_ nsView: AVPlayerView, context: Context) {
        if nsView.player !== player {
            nsView.player?.pause()
            nsView.player = player
        }
    }

    static func dismantleNSView(_ nsView: AVPlayerView, coordinator: ()) {
        nsView.player?.pause()
        nsView.player = nil
    }
}

/// Video preview player with a full-width scrubber bar, time readout, play/pause, ±1s step, and mute controls.
private struct NativeVideoPlayer: View {
    let url: URL
    var playToken: Int = 0
    var stageWidth: CGFloat? = nil
    var stageHeight: CGFloat? = nil

    @State private var player: AVPlayer = AVPlayer()
    @State private var loadedURL: URL? = nil
    @State private var isPlaying: Bool = false
    @State private var isMuted: Bool = false
    @State private var currentSec: Double = 0
    @State private var durationSec: Double = 0
    @State private var isScrubbing: Bool = false
    @State private var timeObserver: Any? = nil

    private func formatClock(_ sec: Double) -> String {
        guard sec.isFinite && sec >= 0 else { return "00:00" }
        let total = Int(sec.rounded(.down))
        return String(format: "%02d:%02d", total / 60, total % 60)
    }

    private func load(url newURL: URL, autoPlay: Bool = false) {
        let sameURL = (loadedURL?.standardizedFileURL.path == newURL.standardizedFileURL.path)
        if !sameURL {
            cleanupObserver()
            player.pause()
            player.replaceCurrentItem(with: nil)

            let fresh = AVPlayer(url: newURL)
            fresh.isMuted = isMuted
            player = fresh
            loadedURL = newURL
            isPlaying = false
            currentSec = 0
            let assetDur = CMTimeGetSeconds(AVURLAsset(url: newURL).duration)
            durationSec = (assetDur.isFinite && assetDur > 0) ? assetDur : 0

            let interval = CMTime(seconds: 0.25, preferredTimescale: 600)
            timeObserver = fresh.addPeriodicTimeObserver(forInterval: interval, queue: .main) { time in
                if !isScrubbing {
                    let s = CMTimeGetSeconds(time)
                    if s.isFinite && s >= 0 { currentSec = s }
                }
                if let dur = fresh.currentItem?.duration {
                    let d = CMTimeGetSeconds(dur)
                    if d.isFinite && d > 0 { durationSec = d }
                }
                isPlaying = fresh.timeControlStatus == .playing
            }
        }
        if autoPlay {
            if durationSec > 0 && currentSec >= durationSec - 0.2 {
                seek(to: 0)
            }
            player.play()
            isPlaying = true
        }
    }

    private func cleanupObserver() {
        if let obs = timeObserver {
            player.removeTimeObserver(obs)
            timeObserver = nil
        }
    }

    private func togglePlay() {
        if isPlaying {
            player.pause()
            isPlaying = false
        } else {
            if durationSec > 0 && currentSec >= durationSec - 0.15 {
                seek(to: 0)
            }
            player.play()
            isPlaying = true
        }
    }

    private func seek(to sec: Double) {
        let clamped = max(0, min(durationSec > 0 ? durationSec : sec, sec))
        currentSec = clamped
        let cm = CMTime(seconds: clamped, preferredTimescale: 600)
        player.seek(to: cm, toleranceBefore: .zero, toleranceAfter: .zero)
    }

    var body: some View {
        VStack(spacing: 6) {
            ZStack {
                RawAVPlayerSurface(player: player)
                    .contentShape(Rectangle())
                    .onTapGesture { togglePlay() }
            }
            .frame(width: stageWidth, height: stageHeight)
            .background(Color.black)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .stroke(Color.primary.opacity(0.16), lineWidth: 1.2)
            )
            .shadow(color: Color.black.opacity(0.16), radius: 6, y: 2)

            // Full-width scrubber bar spanning the entire player width
            VStack(spacing: 4) {
                Slider(
                    value: Binding(
                        get: { min(currentSec, max(0.01, durationSec)) },
                        set: { newVal in
                            currentSec = newVal
                            seek(to: newVal)
                        }
                    ),
                    in: 0...max(0.01, durationSec),
                    onEditingChanged: { editing in
                        isScrubbing = editing
                    }
                )
                .controlSize(.small)

                HStack(spacing: 8) {
                    Button(action: togglePlay) {
                        Image(systemName: isPlaying ? "pause.fill" : "play.fill")
                            .font(.system(size: 11, weight: .semibold))
                            .frame(width: 22, height: 22)
                            .background(Color.accentColor.opacity(0.14))
                            .foregroundColor(.accentColor)
                            .clipShape(Circle())
                    }
                    .buttonStyle(.plain)
                    .help(isPlaying ? "暂停" : "播放")

                    Button(action: { seek(to: currentSec - 1.0) }) {
                        Image(systemName: "gobackward.5")
                            .font(.system(size: 10.5))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("后退 1 秒")

                    Button(action: { seek(to: currentSec + 1.0) }) {
                        Image(systemName: "goforward.5")
                            .font(.system(size: 10.5))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("前进 1 秒")

                    Spacer()

                    Text("\(formatClock(currentSec)) / \(formatClock(durationSec))")
                        .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                        .foregroundColor(.secondary)

                    Button(action: {
                        isMuted.toggle()
                        player.isMuted = isMuted
                    }) {
                        Image(systemName: isMuted ? "speaker.slash.fill" : "speaker.wave.2.fill")
                            .font(.system(size: 10.5))
                            .foregroundColor(isMuted ? .orange : .secondary)
                    }
                    .buttonStyle(.plain)
                    .help(isMuted ? "取消静音" : "静音")
                }
            }
            .padding(.horizontal, 4)
            .frame(width: stageWidth)
        }
        .onAppear { load(url: url, autoPlay: playToken > 0) }
        .onChange(of: "\(url.standardizedFileURL.path)#\(playToken)") { _ in
            load(url: url, autoPlay: true)
        }
        .onDisappear {
            player.pause()
            cleanupObserver()
            player.replaceCurrentItem(with: nil)
        }
    }
}
