import AVFoundation
import Combine
import AVKit
import AppKit
import SwiftUI
import UniformTypeIdentifiers

// Keep the server-owned gray video instruction first during edits and comparisons.
func durationParts(_ prompt: String) -> (lead: String, body: String) {
    let parts = referenceParts(prompt.trimmingCharacters(in: .whitespacesAndNewlines))
    var body = parts.body.trimmingCharacters(in: .whitespacesAndNewlines)
    if body.hasPrefix("【本条视频总时长："), let end = body.firstIndex(of: "】") {
        body = String(body[body.index(after: end)...]).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return (parts.lead, body)
}

// An indexed lead from the job knows the actual ordering of its mixed media.
func referenceParts(_ prompt: String) -> (lead: String, body: String) {
    var body = prompt[...]
    var lead = ""
    while body.hasPrefix("完全忽略参考视频"),
          body.range(of: #"^完全忽略参考视频(?:[ \t]*@[0-9]+[ \t]*)?的画面内容"#, options: .regularExpression) != nil {
        let end = body.firstIndex(where: \.isNewline).map { body.index(after: $0) } ?? body.endIndex
        if lead.isEmpty || !lead.contains("@") { lead = String(body[..<end]) }
        body = body[end...]
    }
    return (lead, String(body))
}

func previewReference(_ prompt: String, prefix: String?) -> (lead: String, body: String) {
    guard let prefix else { return ("", prompt) }
    let parts = referenceParts(prompt)
    guard !prefix.isEmpty, !parts.body.isEmpty else { return ("", parts.body) }
    let lead = parts.lead.contains("@") ? parts.lead : prefix
    return (lead.trimmingCharacters(in: .newlines), parts.body)
}

func syncDurationLineInPrompt(_ prompt: String, duration: Int, freeCopy: Bool = false) -> String {
    let header = freeCopy
        ? "【本条视频总时长：\(duration)秒】"
        : "【本条视频总时长：\(duration)秒｜花花连续口播至\(duration).0秒，按全文均匀分配时间，最后一句随画面自然结束】"
    let parts = durationParts(prompt)
    return parts.body.isEmpty ? parts.lead : "\(parts.lead)\(header)\n\(parts.body)"
}

struct JobSpeechTiming: View {
    @Binding var job: BatchJob
    let seconds: Int
    let minimum: Int
    let maximum: Int

    private func setSeconds(_ value: Int) {
        var updated = job
        updated.duration = value
        updated.videoPrompt = syncDurationLineInPrompt(updated.videoPrompt, duration: value, freeCopy: updated.isFreeCopy)
        job = updated
    }

    var body: some View {
        let count = SpokenTiming.count(job.copywriting)
        let range = job.isFreeCopy ? SpokenTiming.freeRange(minimum: minimum, maximum: maximum) : minimum...maximum
        SpokenDurationPicker(seconds: Binding(get: { seconds }, set: setSeconds),
                             minimum: range.lowerBound, maximum: range.upperBound, characters: count, freeCopy: job.isFreeCopy)
            .onChange(of: count) { newCount in
                guard !job.isFreeCopy else { return }
                let required = SpokenTiming.minimumSeconds(newCount)
                if required > seconds && required <= maximum { setSeconds(required) }
            }
    }
}

enum TaskDisplayMode: String, CaseIterable, Identifiable {
    case table
    case gallery
    case deck

    var id: String { rawValue }
}

struct TaskRowItem: Identifiable {
    let run: BatchRecord
    let job: BatchJob
    var id: String { run.isHistory ? "\(run.id)/\(job.id)" : job.id }
    var canStop: Bool { run.isScriptBatch && run.independentTask == true && run.isActive }
    var statusLabel: String {
        if run.isRunway && run.isActive { return "生成中" }
        return run.runStatus == "CANCELLED" ? "已停止" : job.displayStatus
    }
    var availableScoredVideo: String? {
        guard let path = job.scoredVideoPath, !path.isEmpty,
              FileManager.default.fileExists(atPath: path) else { return nil }
        return path
    }
    var availableVideo: String? {
        guard let path = job.outputPath, !path.isEmpty,
              FileManager.default.fileExists(atPath: path) else { return nil }
        return path
    }
    var editableVideo: String? { availableVideo ?? (EditroomBridge.application == nil ? nil : availableScoredVideo) }
    func editableSource(forPreview path: String) -> String? {
        guard let source = job.editingSource(forPreview: path) else { return nil }
        if source == availableVideo { return source }
        return EditroomBridge.application != nil && source == availableScoredVideo ? source : nil
    }
    var previewKey: String { "\(run.id)/\(job.id)" }
    var historyLabel: String { availableVideo == nil ? "历史记录 · 本机无视频" : "历史记录 · 只读" }
}

struct JobPronunciationPicker: View {
    @ObservedObject var vm: AppViewModel
    let row: TaskRowItem
    let hasUnsavedEdits: Bool

    var body: some View {
        if let mode = row.run.editablePronunciationMode(for: row.job) {
            PronunciationPicker(
                vm: vm, selection: Binding(
                    get: { mode },
                    set: { choice in
                        Task {
                            await vm.setJobPronunciation(choice, runId: row.run.id, jobId: row.job.id)
                        }
                    }
                ),
                hint: hasUnsavedEdits ? "请先保存或还原当前修改，再切换注音。" : "切换后立即更新本条提示词，字幕保留原文。"
            )
            .disabled(hasUnsavedEdits || vm.savingJobIds.contains(row.job.id) || vm.regeneratingCopyJobIds.contains(row.job.id))
        }
    }
}

struct VideoTasksView: View {
    @ObservedObject var vm: AppViewModel
    @AppStorage("FVideo.taskDisplayMode") private var displayModeRaw = TaskDisplayMode.gallery.rawValue
    @AppStorage("FVideo.taskTableLayout") private var legacyShowTable = false
    @AppStorage("FVideo.taskDisplayModeMigrated") private var displayModeMigrated = false
    @State private var selectedTask: String?
    @State private var copiedDraftID: String?
    @State private var deleting: TaskRow?
    @State private var confirmingSave: TaskRow?
    @State private var zoomedVideoPath: String?
    @State private var edits: [String: TaskEdit] = [:]
    @State private var pendingZoomEdit: (row: TaskRow, path: String)?
    @State private var libraryPresented = false
    @State private var previewRowKey: String?

    private typealias TaskRow = TaskRowItem

    private var displayMode: TaskDisplayMode {
        TaskDisplayMode(rawValue: displayModeRaw) ?? .gallery
    }

    private var displayModeBinding: Binding<TaskDisplayMode> {
        Binding(
            get: { displayMode },
            set: { displayModeRaw = $0.rawValue }
        )
    }

    private struct TaskEdit {
        let original: BatchJob
        let updated: BatchJob

        var copyChanged: Bool {
            original.copywriting.trimmingCharacters(in: .whitespacesAndNewlines)
                != updated.copywriting.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        private static func stripDurationHeader(_ prompt: String) -> String {
            let parts = durationParts(prompt)
            return parts.lead + parts.body
        }

        var promptChanged: Bool {
            Self.stripDurationHeader(original.videoPrompt) != Self.stripDurationHeader(updated.videoPrompt)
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

        // Reapply only the fields edited while the request was in flight.
        func rebased(on saved: BatchJob, since submitted: BatchJob) -> TaskEdit? {
            var draft = saved
            if updated.title != submitted.title { draft.title = updated.title }
            if updated.copywriting != submitted.copywriting { draft.copywriting = updated.copywriting }
            if Self.stripDurationHeader(updated.videoPrompt) != Self.stripDurationHeader(submitted.videoPrompt) {
                draft.videoPrompt = updated.videoPrompt
            }
            if updated.duration != submitted.duration {
                draft.duration = updated.duration
                if let duration = updated.duration {
                    draft.videoPrompt = syncDurationLineInPrompt(draft.videoPrompt, duration: duration, freeCopy: draft.isFreeCopy)
                }
            }
            let pending = TaskEdit(original: saved, updated: draft)
            return pending.hasChanges ? pending : nil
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
            || rows.contains(where: { $0.job.videoReview?.status == "running" })
        VStack(spacing: 10) {
            HStack {
                Text("视频任务").font(.headline)
                Button {
                    Task { await vm.loadBatches(manual: true) }
                } label: {
                    Label(vm.isRefreshingTasks ? "刷新中…" : "刷新任务", systemImage: "arrow.clockwise")
                }
                .controlSize(.small)
                .fixedSize()
                .keyboardShortcut("r", modifiers: .command)
                .help("读取最新视频任务，包括 kkcircle 提交的任务（⌘R）")
                .disabled(vm.isRefreshingTasks || vm.isLoadingOlderBatches)
                if vm.hasOlderBatches {
                    Button(vm.isLoadingOlderBatches ? "加载中…" : "加载更早任务") {
                        Task { await vm.loadBatches(older: true) }
                    }
                    .controlSize(.small)
                    .disabled(vm.isLoadingOlderBatches || vm.isRefreshingTasks)
                }
                Spacer()
                if vm.preparingEditroom { ProgressView().controlSize(.small) }
                if EditroomBridge.application != nil {
                    Button { libraryPresented = true } label: {
                        Label("本地工程", systemImage: "film.stack")
                    }.controlSize(.small).help("打开 Editroom 工程和本地素材")
                }
                Picker("显示方式", selection: displayModeBinding) {
                    Label("表格", systemImage: "tablecells").tag(TaskDisplayMode.table)
                    Label("画廊", systemImage: "rectangle.grid.1x2").tag(TaskDisplayMode.gallery)
                    Label("卡片", systemImage: "rectangle.grid.2x2").tag(TaskDisplayMode.deck)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 240)
            }
            HStack(alignment: .top, spacing: 12) {
                if rows.isEmpty {
                    Text("创建任务后，选题、文案和分镜会在这里逐条显示。")
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    switch displayMode {
                    case .table:
                        taskTable(rows)
                    case .gallery:
                        ScrollViewReader { proxy in
                            ScrollView {
                                LazyVStack(spacing: 10) {
                                    ForEach(rows) { row in taskCard(row) }
                                }
                                .padding(.vertical, 2)
                            }
                            .onChange(of: copiedDraftID) { id in
                                if let id { proxy.scrollTo(id, anchor: .top) }
                            }
                        }
                    case .deck:
                        taskDeck(rows)
                    }
                }
                previewPane
            }
        }
        .onAppear {
            if !displayModeMigrated {
                if legacyShowTable {
                    displayModeRaw = TaskDisplayMode.table.rawValue
                }
                displayModeMigrated = true
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            guard vm.health.adkReady, !hasActiveTasks else { return }
            Task { await vm.loadBatches() }
        }
        .task(id: hasActiveTasks) {
            guard hasActiveTasks else { return }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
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
            Text(deleting?.run.isRunway == true ? "仅从列表移除这条 TVC 记录，保留成片和生成缓存。" : "任务本身会被删除，已导出的成片仍保留在输出目录。")
        }
        .alert(
            "保存并同步提示词",
            isPresented: Binding(
                get: { confirmingSave != nil },
                set: { if !$0 { confirmingSave = nil } }
            )
        ) {
            Button("秒同步台词到提示词（推荐）") {
                if let row = confirmingSave {
                    let target = row
                    confirmingSave = nil
                    commitSave(target, syncPrompt: true, syncMode: "inplace")
                }
            }
            Button("AI 重写整套分镜") {
                if let row = confirmingSave {
                    let target = row
                    confirmingSave = nil
                    commitSave(target, syncPrompt: true, syncMode: "rewrite")
                }
            }
            if let row = confirmingSave, hasPromptEdits(row) {
                Button("仅保存当前内容") {
                    let target = row
                    confirmingSave = nil
                    commitSave(target, syncPrompt: false)
                }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("口播文案已修改。「秒同步台词」会立刻把提示词里的台词和时长替换为最新文案并保留原镜头；如果画面剧情也大改，可选「AI 重写整套分镜」。")
        }
        .onReceive(DistributedNotificationCenter.default().publisher(for: EditroomLink.signal)) { note in
            Task { await vm.handleEditroom(note) }
        }
        .sheet(isPresented: $libraryPresented) {
            VStack(spacing: 0) {
                HStack {
                    Text("Editroom  ·  独立工程").font(.headline)
                    Spacer()
                    Button("关闭") { libraryPresented = false }.keyboardShortcut(.cancelAction)
                }.padding(.horizontal, 18).padding(.top, 14)
                EditroomTaskPicker(localOnly: true)
            }.frame(width: 840, height: 620)
        }
        .background(EditorWindowPresenter(jobID: vm.postEditJobId) { id, window in
            VideoPostEditSheet(vm: vm, jobId: id, editorWindow: window)
        })
        .sheet(
            isPresented: Binding(
                get: { zoomedVideoPath != nil },
                set: { if !$0 { zoomedVideoPath = nil } }
            ),
            onDismiss: {
                if let pending = pendingZoomEdit { openEditor(pending.row, path: pending.path) }
                pendingZoomEdit = nil
            }
        ) {
            if let zPath = zoomedVideoPath, FileManager.default.fileExists(atPath: zPath) {
                let matchedRow = previewRow(for: zPath)
                let isScoredPlay = (matchedRow?.job.scoredVideoPath == zPath)
                ExpandedVideoPlayerSheet(
                    url: URL(fileURLWithPath: zPath),
                    title: matchedRow.map { "#\($0.job.index) · \($0.job.region) · \($0.job.labeledTitle($0.job.title))" } ?? URL(fileURLWithPath: zPath).lastPathComponent,
                    videoParams: matchedRow.map { $0.run.videoParamSummary(durationOverride: $0.job.duration) } ?? "",
                    copyModel: matchedRow?.run.copyModelSummary ?? "",
                    isScoredVersion: isScoredPlay,
                    onReveal: { vm.revealInFinder(path: zPath) },
                    onEdit: matchedRow.flatMap { row -> (() -> Void)? in
                        guard let source = row.editableSource(forPreview: zPath),
                              !row.run.isActive, !vm.isPostEditing else { return nil }
                        return { pendingZoomEdit = (row, source); zoomedVideoPath = nil }
                    }
                )
            }
        }
    }

    private func previewRow(for path: String) -> TaskRow? {
        let matches = tasks.filter { $0.job.matchesPreviewPath(path) }
        return matches.first(where: { $0.previewKey == previewRowKey }) ?? (matches.count == 1 ? matches.first : nil)
    }

    private func play(_ row: TaskRow, path: String, preferCaptions: Bool = true) {
        if row.run.isScriptBatch { activate(row) }
        previewRowKey = row.previewKey
        let useDefault = preferCaptions && path == row.job.outputPath
        vm.playPreviewVideo(path: useDefault ? (row.job.preferredPlaybackPath ?? path) : path)
    }

    private func openEditor(_ row: TaskRow, path: String? = nil) {
        guard let file = path ?? row.editableVideo, !row.run.isActive, !vm.isPostEditing else { return }
        previewRowKey = row.previewKey
        Task { await vm.openTimeline(row, path: file) }
    }

    @ViewBuilder
    private func editButton(_ row: TaskRow, compact: Bool = false, path: String? = nil) -> some View {
        if row.editableVideo != nil {
            Button { openEditor(row, path: path) } label: {
                Label("视频剪辑", systemImage: "scissors")
                    .labelStyle(.titleAndIcon)
                    .font(.system(size: compact ? 11 : 13, weight: .semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, compact ? 8 : 12)
                    .frame(height: compact ? 21 : 32)
                    .background(Color.indigo, in: RoundedRectangle(cornerRadius: compact ? 6 : 9))
                    .fixedSize()
            }
            .buttonStyle(.plain)
            .disabled(row.run.isActive || vm.isPostEditing)
            .help(EditroomBridge.application == nil ? "画面剪辑、语音覆盖和智能字幕" : "用 Editroom 剪辑，保留原片")
            .accessibilityIdentifier("task.editVideo")
        }
    }

    @ViewBuilder
    private func editMenu(_ row: TaskRow) -> some View {
        if let path = row.editableVideo {
            Button("播放视频") { play(row, path: path) }
            Button("视频剪辑") { openEditor(row) }
                .disabled(row.run.isActive || vm.isPostEditing)
            SocialPostMenu(vm: vm, job: row.job)
            EditroomTaskOptions(vm: vm, row: row)
            Button("在 Finder 中显示") { vm.revealInFinder(path: path) }
        }
    }

    private func canDelete(_ row: TaskRow) -> Bool {
        !row.run.isHistory && (!row.run.isRunway || !row.run.isActive) && !vm.isPostEditing
            && !vm.regeneratingCopyJobIds.contains(row.id) && !vm.savingJobIds.contains(row.id)
            && !vm.exportingCleanMasters.contains("\(row.run.id)/\(row.job.id)")
            && (row.run.independentTask == true || row.run.jobs.count <= 1 || (!row.run.isActive && !row.job.isDrafting))
    }

    private func canReview(_ row: TaskRow) -> Bool {
        guard row.run.isScriptBatch else { return false }
        let cur = editableJob(row)
        return !cur.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !cur.copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !cur.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func taskTable(_ rows: [TaskRow]) -> some View {
        let hasRunway = rows.contains { $0.run.isRunway }
        return VStack(spacing: 8) {
            Table(rows, selection: $selectedTask) {
                TableColumn("序号") { row in Text("\(row.job.index)").monospacedDigit() }.width(36)
                TableColumn("地区") { row in Text(row.job.region) }.width(54)
                TableColumn("选题") { row in
                    let curTitle = editableJob(row).title
                    if row.run.isRunway {
                        Text("服装 \(row.run.runwayStyleSummary) · \(curTitle)")
                            .lineLimit(1)
                            .help("\(curTitle)\n服装风格  \(row.run.runwayStyleDetails)")
                    } else {
                        HStack(spacing: 3) {
                            if let plan = row.job.selectedTopic {
                                TopicPlanView(plan: plan, compact: true)
                            }
                            Text(row.job.labeledTitle(curTitle.isEmpty ? "正在选题" : curTitle))
                                .lineLimit(1)
                                .help(row.job.labeledTitle(curTitle))
                        }
                    }
                }.width(min: 112, ideal: 210)
                TableColumn("状态") { row in
                    HStack(spacing: 4) {
                        if row.run.isHistory {
                            Text(row.historyLabel).font(.caption2).foregroundColor(.secondary).lineLimit(1)
                        } else {
                            Text(row.statusLabel)
                        }
                        if !row.run.isHistory && row.job.isScored {
                            Text("🎵已配乐")
                                .font(.system(size: 9.5, weight: .bold))
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Color.pink.opacity(0.16))
                                .foregroundColor(.pink)
                                .clipShape(Capsule())
                        }
                        if let rev = row.job.videoReview, rev.isDone || rev.isError {
                            let c: Color = rev.verdict == "pass" ? .green : (rev.verdict == "fail" || rev.isError ? .red : .orange)
                            Text(rev.shortBadgeText)
                                .font(.system(size: 9.5, weight: .bold).monospacedDigit())
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(c.opacity(0.16))
                                .foregroundColor(c)
                                .clipShape(Capsule())
                        }
                    }
                    .help(row.run.isHistory ? row.historyLabel : (row.job.deliveryWarning ?? row.job.error ?? row.job.detail))
                }.width(min: 88, ideal: 118)
                TableColumn("模型 / 参数") { row in
                    taskTableModels(row)
                }.width(min: hasRunway ? 165 : 115, ideal: hasRunway ? 235 : 150)
                TableColumn("字数 / 时长") { row in
                    let job = editableJob(row)
                    let settings = vm.videoSettings(for: row.run, job: job)
                    Text(job.isDrafting && job.duration == nil ? "—" : SpokenTiming.summary(row.run.isRunway ? "" : job.copywriting, seconds: settings.duration))
                        .monospacedDigit()
                }.width(112)
                TableColumn("操作") { row in
                    HStack(spacing: 7) {
                        if row.run.isHistory {
                            if let path = row.availableVideo {
                                Button(row.job.playbackTitle) { play(row, path: path) }
                            }
                            recreateButton(row)
                        } else if vm.canSubmitSingleVideo(row.job, in: row.run) {
                            Button(row.job.status == "failed" ? "重试视频" : "生视频") {
                                submitSingleVideo(row)
                            }
                        } else if row.canStop {
                            Button("停止") { vm.stopVideoTask(row.run.id) }
                        } else if let path = row.run.isRunway ? row.availableVideo : row.job.outputPath {
                            if row.run.isRunway {
                                runwayPlayButton(row, path, compact: true)
                            } else {
                                Button(row.job.playbackTitle) { play(row, path: path) }
                            }
                            if let scored = row.availableScoredVideo {
                                Button("播放配乐版") {
                                    play(row, path: scored)
                                }
                                .foregroundColor(.pink)
                            }
                        }
                        editButton(row, compact: true)
                        Button(row.run.isScriptBatch ? "编辑" : "查看") {
                            selectedTask = selectedTask == row.id ? nil : row.id
                            vm.expandedJobIds.insert(row.id)
                        }
                        if row.run.isScriptBatch {
                            CleanMasterButton(vm: vm, runId: row.run.id, job: row.job, compact: true)
                        }
                        if !row.run.isRunway && row.job.canDownloadSubtitles {
                            SubtitleDownloadMenu(vm: vm, runId: row.run.id, job: row.job, compact: true)
                                .disabled(hasUnsavedEdits(row))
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
                }.width(min: 350, ideal: 418)
            }
            .contextMenu(forSelectionType: String.self) { ids in
                if ids.count == 1, let row = rows.first(where: { ids.contains($0.id) }) {
                    editMenu(row)
                }
            }
            if let row = rows.first(where: { $0.id == selectedTask }) {
                ScrollView { taskCard(row) }
                    .frame(maxHeight: 340)
            }
        }
    }

    @ViewBuilder
    private func taskTableModels(_ row: TaskRow) -> some View {
        let settings = vm.videoSettings(for: row.run, job: editableJob(row))
        let fullMeta = settings.videoParamSummary()
        let ref = vm.referenceSummary(for: row.job, in: settings)
        let attachment = [ref, vm.pricingNotice(for: settings, job: row.job)]
            .compactMap { $0 }.map { "\n" + $0 }.joined()
        if row.run.isRunway {
            Text("提示词 \(settings.runwayWriterLabel) · 视频 \(settings.shortModelDisplayName)")
                .font(.caption)
                .lineLimit(1)
                .help("提示词模型  \(settings.runwayWriterHelp)\n服装风格  \(settings.runwayStyleDetails)\n视频模型  \(fullMeta)\(attachment)")
        } else {
            let copyMeta = row.run.copyModelSummary
            Text((ref == nil ? "" : "有片 · ") + settings.compactVideoBadge)
                .font(.caption2.monospacedDigit())
                .foregroundColor(.secondary)
                .lineLimit(1)
                .help((copyMeta.isEmpty ? fullMeta : "\(fullMeta)\n文案模型：\(copyMeta)") + attachment)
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

    private func finishEdit(_ row: TaskRow, submitted: BatchJob, succeeded: Bool) {
        guard let edit = edits[row.id],
              let saved = vm.batches.first(where: { $0.id == row.run.id })?.jobs.first(where: { $0.id == row.id })
        else { return }
        if !succeeded && edit.applies(to: saved) { return }
        edits[row.id] = edit.rebased(on: saved, since: succeeded ? submitted : edit.original)
    }

    private func commitSave(_ row: TaskRow, syncPrompt: Bool, syncMode: String = "inplace") {
        let draft = editableJob(row)
        let sync = syncPrompt && (syncMode == "rewrite" || !draft.copyWithoutStoryboard)
        Task {
            let ok = await vm.saveJobEdits(runId: row.run.id, job: draft, syncPrompt: sync, syncMode: syncMode)
            finishEdit(row, submitted: draft, succeeded: ok)
        }
    }

    private func submitSingleVideo(_ row: TaskRow) {
        if hasUnsavedEdits(row) {
            let draft = editableJob(row)
            let shouldSyncPrompt = hasCopyEdits(row)
            Task {
                let ok = await vm.saveJobEdits(
                    runId: row.run.id,
                    job: draft,
                    syncPrompt: shouldSyncPrompt,
                    syncMode: "inplace"
                )
                finishEdit(row, submitted: draft, succeeded: ok)
                guard ok, edits[row.id] == nil,
                      let latestRun = vm.batches.first(where: { $0.id == row.run.id }) else { return }
                vm.currentBatch = latestRun
                vm.runCurrentBatchVideos(onlyJobId: row.id)
            }
            return
        }
        activate(row)
        vm.runCurrentBatchVideos(onlyJobId: row.id)
    }

    private func activate(_ row: TaskRow) {
        guard row.run.isScriptBatch, var run = vm.batches.first(where: { $0.id == row.run.id }),
              let index = run.jobs.firstIndex(where: { $0.id == row.id }) else { return }
        run.jobs[index] = editableJob(TaskRow(run: run, job: run.jobs[index]))
        vm.currentBatch = run
    }

    private func recreateButton(_ row: TaskRow) -> some View {
        let pending = vm.recreatingHistoryJobs.contains(row.id)
        return Button(pending ? "复制中…" : "重新生成") {
            Task {
                guard let id = await vm.recreateHistoryJob(runId: row.run.id, jobId: row.job.id) else { return }
                selectedTask = id
                copiedDraftID = id
            }
        }
        .disabled(pending || vm.isPostEditing)
        .help("先复制为本机草稿，确认报价后再生成。复制不扣费。")
    }

    private func copyHistoryText(_ label: String, _ text: String) -> some View {
        Button("复制\(label)") {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
        }
        .buttonStyle(.link)
    }

    private func runwayPlayButton(_ row: TaskRow, _ path: String, compact: Bool = false) -> some View {
        Button {
            play(row, path: path)
        } label: {
            Label("播放视频", systemImage: "play.fill")
                .labelStyle(.titleAndIcon)
                .font(.system(size: compact ? 11 : 13, weight: .semibold))
                .foregroundStyle(.white)
                .padding(.horizontal, compact ? 8 : 14)
                .frame(height: compact ? 21 : 32)
                .background(Color(.sRGB, red: 0.06, green: 0.36, blue: 0.85),
                            in: RoundedRectangle(cornerRadius: compact ? 6 : 9))
                .fixedSize()
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("tvc.playVideo")
        .help("在右侧播放视频")
    }

    private func runwayMetadata(_ run: BatchRecord, expanded: Bool) -> some View {
        let writer = runwayField("提示词模型", run.runwayWriterLabel).help(run.runwayWriterHelp)
        let video = runwayField("视频模型", run.shortModelDisplayName).help(run.modelName)
        return VStack(alignment: .leading, spacing: 5) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 22) { writer; video }
                    .fixedSize(horizontal: true, vertical: false)
                VStack(alignment: .leading, spacing: 5) { writer; video }
            }
            runwayField("服装风格", expanded ? run.runwayStyleDetails : run.runwayStyleSummary)
                .lineLimit(expanded ? nil : 2)
                .help(run.runwayStyleDetails)
        }
        .textSelection(.enabled)
    }

    private func runwayField(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 7) {
            Text(label).font(.callout).foregroundStyle(.secondary).fixedSize()
            Text(value).font(.callout.weight(.medium)).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func readOnlyCard(_ row: TaskRow) -> some View {
        let job = row.job
        let expanded = vm.expandedJobIds.contains(row.id)
        let video = row.availableVideo
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("#\(job.index) · \(job.region)").font(.caption.bold()).foregroundColor(.accentColor)
                Text(job.labeledTitle(job.title.isEmpty ? "未命名任务" : job.title)).font(.subheadline.bold()).lineLimit(1)
                Spacer()
                if row.run.isRunway, let video {
                    runwayPlayButton(row, video)
                }
                editButton(row)
                if row.run.isRunway {
                    if row.run.isActive { ProgressView().controlSize(.small) }
                    Text(row.run.isActive && !job.detail.isEmpty ? job.detail : row.statusLabel)
                        .font(.caption.bold()).fixedSize()
                        .foregroundColor(row.run.isActive ? .blue : (job.status == "done" ? .green : .red))
                    if canDelete(row) {
                        Button(role: .destructive) { deleting = row } label: { Image(systemName: "trash") }
                            .buttonStyle(.borderless).help("移除这条 TVC 记录")
                    }
                } else {
                    if job.canDownloadSubtitles {
                        SubtitleDownloadMenu(vm: vm, runId: row.run.id, job: job)
                    }
                    recreateButton(row).controlSize(.small)
                }
            }
            if row.run.isRunway {
                runwayMetadata(row.run, expanded: expanded)
            }
            HStack(spacing: 8) {
                if row.run.isHistory {
                    Label(row.historyLabel, systemImage: "clock.arrow.circlepath").fixedSize()
                }
                Text(row.run.formattedCreatedAt)
                let params = row.run.videoParamSummary(durationOverride: job.duration, includeModel: !row.run.isRunway)
                Text(params).lineLimit(row.run.isRunway ? 2 : 1).help(params)
            }
            .font(.caption)
            .foregroundColor(.secondary)
            if let plan = job.selectedTopic {
                TopicPlanView(plan: plan)
            }
            if row.run.isRunway {
                let note = job.status == "failed" ? (job.error ?? job.detail) : (row.run.adkPipeline ?? "")
                if !note.isEmpty {
                    Text(note).font(.callout).lineLimit(expanded ? nil : 3).textSelection(.enabled)
                        .foregroundColor(job.status == "failed" ? .red : .secondary)
                }
            } else if !job.copywriting.isEmpty {
                Text(job.copywriting).font(.callout).lineLimit(expanded ? nil : 3).textSelection(.enabled)
            }
            HStack(spacing: 12) {
                Button(expanded ? "收起" : "查看详情") {
                    if expanded { vm.expandedJobIds.remove(row.id) } else { vm.expandedJobIds.insert(row.id) }
                }.buttonStyle(.link)
                if !job.copywriting.isEmpty { copyHistoryText("文案", job.copywriting) }
                if !job.videoPrompt.isEmpty { copyHistoryText("提示词", job.videoPrompt) }
                SocialPostMenu(vm: vm, job: row.job)
                if let path = video {
                    if row.run.isRunway {
                        Button("Finder") { vm.revealInFinder(path: path) }.buttonStyle(.link)
                    } else {
                        Button("播放") { play(row, path: path) }.buttonStyle(.link)
                    }
                }
                if row.run.isRunway, let scored = row.availableScoredVideo {
                    Button("配乐版") { play(row, path: scored) }.buttonStyle(.link)
                }
            }
            .font(.caption)
            if expanded {
                Divider()
                if row.run.isRunway, let taskID = job.taskId, !taskID.isEmpty {
                    Text("平台任务 ID  \(taskID)").font(.caption.monospaced()).textSelection(.enabled)
                }
                if let en = job.englishCopywriting, !en.isEmpty {
                    Text(en).font(.callout).textSelection(.enabled)
                }
                if !job.videoPrompt.isEmpty {
                    Text("视频提示词").font(.caption.bold()).foregroundColor(.secondary)
                    Text(job.videoPrompt).font(.caption.monospaced()).textSelection(.enabled)
                }
                if !row.run.isRunway, let error = job.error, !error.isEmpty {
                    Text(error).font(.caption).foregroundColor(.orange).textSelection(.enabled)
                }
            }
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08)))
    }

    @ViewBuilder private func taskCard(_ row: TaskRow) -> some View {
        Group {
            if row.run.isScriptBatch { localTaskCard(row) } else { readOnlyCard(row) }
        }
        .contextMenu { editMenu(row) }
    }

    private func taskDeck(_ rows: [TaskRow]) -> some View {
        TaskDeckView(
            rows: rows,
            vm: vm,
            selectedTaskID: $selectedTask,
            copiedDraftID: copiedDraftID,
            editableJob: { editableJob($0) },
            jobBinding: { row in
                Binding(
                    get: { editableJob(row) },
                    set: { edits[row.id] = TaskEdit(original: row.job, updated: $0) }
                )
            },
            hasUnsavedEdits: { hasUnsavedEdits($0) },
            hasCopyEdits: { hasCopyEdits($0) },
            canDelete: { canDelete($0) },
            canReview: { canReview($0) },
            onSaveEdits: { row in
                if hasCopyEdits(row) && hasPromptEdits(row) {
                    confirmingSave = row
                } else if hasCopyEdits(row) {
                    commitSave(row, syncPrompt: true, syncMode: "inplace")
                } else {
                    commitSave(row, syncPrompt: false)
                }
            },
            onRewriteStoryboard: { row in
                commitSave(row, syncPrompt: true, syncMode: "rewrite")
            },
            onDiscardEdits: { row in
                edits.removeValue(forKey: row.id)
            },
            onReviewInDirector: { row in
                vm.sendJobToDirectorReview(run: row.run, job: editableJob(row))
            },
            onSelectOutfit: { row, outfit in
                activate(row)
                vm.assignManualOutfit(jobId: row.id, outfit: outfit)
            },
            onPlay: { row, path in
                play(row, path: path)
            },
            onZoomVideo: { row, path in
                previewRowKey = row.previewKey
                zoomedVideoPath = path == row.job.outputPath ? row.job.preferredPlaybackPath : path
            },
            onReveal: { path in
                vm.revealInFinder(path: path)
            },
            onRetrySingle: { row in
                submitSingleVideo(row)
            },
            onDeleteSingle: { row in
                deleting = row
            },
            onOpenPostEdit: { openEditor($0) },
            onRegenerateCopy: { row, skeletonId, onlyStage2 in
                let draft = editableJob(row)
                vm.currentBatch = row.run
                Task {
                    let ok = await vm.regenerateJobWithSkeleton(
                        runId: row.run.id, job: draft, skeletonId: skeletonId, onlyStage2: onlyStage2
                    )
                    finishEdit(row, submitted: draft, succeeded: ok)
                }
            },
            onRecreateHistory: { row in
                Task {
                    guard let id = await vm.recreateHistoryJob(runId: row.run.id, jobId: row.job.id) else { return }
                    selectedTask = id
                    copiedDraftID = id
                }
            }
        )
    }

    private func localTaskCard(_ row: TaskRow) -> some View {
        let job = editableJob(row)
        let settings = vm.videoSettings(for: row.run, job: job)
        let spec = vm.models.first(where: { $0.id == settings.modelId }) ?? vm.currentModelSpec
        let submitted = settings.submitted(job)
        let offer = submitted ? nil : vm.referenceOffer(modelId: settings.modelId, resolution: settings.resolution)
        return JobCardView(
            job: Binding(
                get: { editableJob(row) },
                set: { edits[row.id] = TaskEdit(original: row.job, updated: $0) }
            ),
            effectiveDuration: settings.duration,
            minDuration: spec.minDuration,
            maxDuration: spec.maxDuration,
            videoMetaBadge: settings.videoParamSummary(),
            copyMetaBadge: row.run.copyModelSummary,
            creditMetaBadge: vm.jobCreditBadge(job, in: row.run),
            pricingNotice: vm.pricingNotice(for: settings, job: job),
            pronunciationPicker: JobPronunciationPicker(vm: vm, row: row, hasUnsavedEdits: hasUnsavedEdits(row)),
            subtitleDownload: SubtitleDownloadMenu(vm: vm, runId: row.run.id, job: job),
            socialPostMenu: SocialPostMenu(vm: vm, job: row.job),
            cleanMasterButton: CleanMasterButton(vm: vm, runId: row.run.id, job: job),
            videoReviewButton: VideoReviewActionButton(vm: vm, runId: row.run.id, job: job),
            managedPrefix: submitted ? nil : vm.previewPrefix(for: settings),
            referenceSnapshot: submitted ? vm.referenceSummary(for: job, in: settings) : nil,
            referenceEstimate: offer.map {
                LibTVReferenceEstimate(
                    vm: vm, modelId: settings.modelId, resolution: settings.resolution, ratio: settings.ratio,
                    duration: settings.duration, count: settings.count ?? 1, groups: 1, offer: $0
                )
            },
            onOpenSettings: { vm.openSettings() },
            wardrobeOutfits: vm.wardrobeOutfits,
            isOutfitBlocked: { vm.wardrobeOutfitIsBlocked($0.path) },
            skeletons: vm.enabledSkeletons,
            freeRewrite: vm.creationMode == .free,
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
                if hasCopyEdits(row) && hasPromptEdits(row) {
                    confirmingSave = row
                } else if hasCopyEdits(row) {
                    commitSave(row, syncPrompt: true, syncMode: "inplace")
                } else {
                    commitSave(row, syncPrompt: false)
                }
            },
            onRewriteStoryboard: {
                commitSave(row, syncPrompt: true, syncMode: "rewrite")
            },
            onDiscardEdits: {
                edits.removeValue(forKey: row.id)
            },
            onReviewInDirector: {
                vm.sendJobToDirectorReview(run: row.run, job: editableJob(row))
            },
            onSelectOutfit: { activate(row); vm.assignManualOutfit(jobId: row.id, outfit: $0) },
            onPlay: { play(row, path: $0) },
            onReveal: { vm.revealInFinder(path: $0) },
            onRetrySingle: { submitSingleVideo(row) },
            onDeleteSingle: { deleting = row },
            onOpenPostEdit: { openEditor(row) },
            editOptions: EditroomTaskOptions(vm: vm, row: row),
            onRegenerateCopy: { id, onlyStage2 in
                let draft = editableJob(row)
                vm.currentBatch = row.run
                Task {
                    let ok = await vm.regenerateJobWithSkeleton(
                        runId: row.run.id, job: draft, skeletonId: id, onlyStage2: onlyStage2
                    )
                    finishEdit(row, submitted: draft, succeeded: ok)
                }
            }
        )
        .contextMenu { editMenu(row) }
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
            let matchedRow = previewRow(for: videoPath)
            let matchedJob = matchedRow?.job
            let isScoredPreview = (matchedJob?.scoredVideoPath == videoPath)

            VStack(spacing: 10) {
                HStack(spacing: 8) {
                    Label(isPortrait ? "竖屏预览" : "视频预览", systemImage: isPortrait ? "iphone" : "play.rectangle")
                        .font(.caption.bold())
                    if isScoredPreview {
                        Text("🎵配乐版")
                            .font(.system(size: 9.5, weight: .bold))
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1.5)
                            .background(Color.pink.opacity(0.16))
                            .foregroundColor(.pink)
                            .clipShape(Capsule())
                    }
                    Spacer()
                    Button(action: { zoomedVideoPath = videoPath }) {
                        Label("放大", systemImage: "arrow.up.left.and.arrow.down.right")
                            .font(.caption2.bold())
                    }
                    .controlSize(.small)
                    .buttonStyle(.bordered)
                    .help("大屏放大播放（支持 9:16 竖屏高清预览）")
                    Button(action: { vm.previewVideoPath = nil }) {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 15))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("收起预览")
                }

                if let row = matchedRow, !isScoredPreview,
                   let movie = row.job.bilingualPlaybackPath, let original = row.availableVideo {
                    Picker("播放版本", selection: Binding(
                        get: { videoPath },
                        set: { play(row, path: $0, preferCaptions: false) }
                    )) {
                        Text("中英字幕版").tag(movie)
                        Text("无字幕原片").tag(original)
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                }

                NativeVideoPlayer(
                    url: vidURL,
                    commands: vm.previewCommands,
                    stageWidth: stageW,
                    stageHeight: stageH,
                    isPausedExternally: zoomedVideoPath != nil || vm.postEditJobId != nil || vm.preparingEditroom || vm.showColorFixPlugin || vm.subtitleRemovalSource != nil,
                    onRequestZoom: { zoomedVideoPath = videoPath }
                )
                .id(vidURL.path)

                if let j = matchedJob {
                    Text("#\(j.index) · \(j.region) · \(j.title)")
                        .font(.caption.bold())
                        .lineLimit(2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }

                if let run = matchedRow?.run {
                    Text(run.videoParamSummary(durationOverride: matchedJob?.duration))
                        .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                        .foregroundColor(.teal)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.teal.opacity(0.10))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                }

                HStack {
                    Text(vidURL.lastPathComponent)
                        .font(.caption2.monospaced())
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .help(vidURL.lastPathComponent)
                    Button("FFmpeg 去字幕") {
                        vm.openSubtitleRemoval(row: isScoredPreview ? nil : matchedRow)
                    }
                    .controlSize(.small)
                    .disabled(vm.isPostEditing || vm.preparingEditroom || vm.postEditJobId != nil)
                }

                HStack(spacing: 8) {
                    if let matchedRow, let source = matchedRow.editableSource(forPreview: videoPath) {
                        editButton(matchedRow, path: source)
                    }

                    Button(action: {
                        vm.openColorFix(
                            videoPath: matchedJob?.editingSource(forPreview: videoPath) ?? videoPath,
                            runId: matchedRow?.run.id ?? "",
                            jobId: matchedRow?.job.id ?? "",
                            expectedOutputPath: matchedRow?.job.outputPath ?? videoPath
                        )
                    }) {
                        HStack(spacing: 4) {
                            Image(systemName: "eyedropper.halffull")
                                .font(.system(size: 11, weight: .semibold))
                            Text("改色")
                                .font(.system(size: 12, weight: .semibold))
                                .lineLimit(1)
                        }
                        .foregroundColor(.purple)
                        .padding(.horizontal, 10)
                        .frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color.purple.opacity(0.14)))
                        .contentShape(RoundedRectangle(cornerRadius: 7))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.plain)
                    .help("用本地「局部改色」工具修复视频中的偏色翡翠（零算力）")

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
                    .contextMenu {
                        DeliveryFileActions(vm: vm, videoPath: matchedJob?.editingSource(forPreview: videoPath) ?? videoPath)
                    }
                    .help("在 Finder 中显示，右键复制文件路径")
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
    let effectiveDuration: Int
    let minDuration: Int
    let maxDuration: Int
    let videoMetaBadge: String
    let copyMetaBadge: String
    let creditMetaBadge: String
    let pricingNotice: String?
    let pronunciationPicker: JobPronunciationPicker
    let subtitleDownload: SubtitleDownloadMenu
    let socialPostMenu: SocialPostMenu
    let cleanMasterButton: CleanMasterButton
    let videoReviewButton: VideoReviewActionButton
    // Keep historical prompts intact. On a draft, sync the read-only first line
    // with the current offer without marking the user's script as edited.
    let managedPrefix: String?
    private var promptParts: (lead: String, body: String) {
        previewReference(job.videoPrompt, prefix: managedPrefix)
    }
    private var previewPrompt: String {
        let parts = promptParts
        return parts.lead.isEmpty ? parts.body : parts.lead + "\n" + parts.body
    }
    let referenceSnapshot: String?
    let referenceEstimate: LibTVReferenceEstimate?
    let onOpenSettings: () -> Void
    let wardrobeOutfits: [WardrobeOutfit]
    let isOutfitBlocked: (WardrobeOutfit) -> Bool
    let skeletons: [NarrativeSkeleton]
    let freeRewrite: Bool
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
    let onRewriteStoryboard: () -> Void
    let onDiscardEdits: () -> Void
    let onReviewInDirector: () -> Void
    let onSelectOutfit: (WardrobeOutfit?) -> Void
    let onPlay: (String) -> Void
    let onReveal: (String) -> Void
    let onRetrySingle: () -> Void
    let onDeleteSingle: () -> Void
    let onOpenPostEdit: () -> Void
    let editOptions: EditroomTaskOptions
    let onRegenerateCopy: (String?, Bool) -> Void

    @ViewBuilder private var skeletonMenu: some View {
        let remix = job.isRemixCopy
        let title = job.copyStyleTitle ?? "选用叙事骨架"
        if job.status == "done" || job.isDrafting || isBusy {
            if job.isFreeCopy || remix || job.skeletonFamily != nil {
                SkeletonChip(text: title, family: job.skeletonFamily ?? "")
                    .fixedSize(horizontal: remix, vertical: false)
            }
        } else if remix || job.skeletonId != nil || !skeletons.isEmpty {
            Menu {
                if remix {
                    Button("按这条参考片重写") { onRegenerateCopy(job.skeletonId, false) }
                        .disabled(job.skeletonId?.isEmpty != false)
                } else if freeRewrite || !skeletons.isEmpty {
                    Button(freeRewrite ? "自由重写文案" : "随机换骨架重写") { onRegenerateCopy(nil, false) }
                }
                if !remix && !skeletons.isEmpty {
                    Menu("指定骨架重写") {
                        ForEach(skeletons) { skeleton in
                            Button(skeleton.chipTitle) { onRegenerateCopy(skeleton.id, false) }
                        }
                    }
                }
                if (job.guestCopy != nil || remix || job.isFreeCopy) && !job.copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Button("按当前口播仅重出分镜") { onRegenerateCopy(nil, true) }
                }
            } label: {
                SkeletonChip(text: title, family: job.skeletonFamily ?? "")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .disabled(isRegenerating || isSaving)
        }
    }

    private func copySegment(_ label: String, _ copy: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(label).font(.caption2.bold()).foregroundStyle(.secondary)
            Text(copy).font(.caption)
        }
    }

    private var statusColor: Color {
        switch job.status {
        case "done": return job.deliveryWarning == nil ? .green : .orange
        case "running", "pending": return .blue
        case "planned", "drafting": return .purple
        case "escalated", "failed": return .red
        default: return .secondary
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 8) {
                Text(isStopped ? "已停止" : job.displayStatus)
                    .font(.caption2.bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(statusColor.opacity(0.16))
                    .foregroundColor(statusColor)
                    .clipShape(Capsule())
                    .fixedSize()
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
                    Text(SpokenTiming.summary(job.copywriting, seconds: effectiveDuration))
                        .font(.caption2.bold().monospacedDigit())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.purple.opacity(0.14))
                        .foregroundColor(.purple)
                        .clipShape(Capsule())
                }
                Text(job.labeledTitle(job.title.isEmpty ? "正在选题" : job.title))
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                videoReviewButton
                cleanMasterButton
                if job.canDownloadSubtitles {
                    subtitleDownload
                        .disabled(hasUnsavedChanges || isSaving)
                        .help(hasUnsavedChanges ? "请先保存修改再下载字幕" : "下载带时间轴的中文或英文 SRT")
                }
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
                if let onStop {
                    Button("停止", action: onStop).buttonStyle(.link)
                }
            }

            if job.status == "running" && job.cloudCompleted == true {
                ProgressView().progressViewStyle(.linear)
            } else if job.status == "running" {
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
                socialPostMenu
            }

            // 视频模型与参数标识行（模型 / 分辨率 / 比例 / 时长 / 有无声 / 平台 + 文案模型）
            HStack(spacing: 6) {
                Label(videoMetaBadge, systemImage: "film.stack")
                    .font(.system(size: 10.5, weight: .semibold).monospacedDigit())
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2.5)
                    .background(Color.teal.opacity(0.12))
                    .foregroundColor(.teal)
                    .clipShape(Capsule())
                    .lineLimit(1)
                if !copyMetaBadge.isEmpty {
                    Label("文案：\(copyMetaBadge)", systemImage: "brain.head.profile")
                        .font(.system(size: 10.5, weight: .medium))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2.5)
                        .background(Color.purple.opacity(0.10))
                        .foregroundColor(.purple)
                        .clipShape(Capsule())
                        .lineLimit(1)
                }
                if !creditMetaBadge.isEmpty {
                    Button(action: onOpenSettings) {
                        Label(creditMetaBadge, systemImage: "bitcoinsign.circle")
                            .font(.system(size: 10.5, weight: .semibold).monospacedDigit())
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2.5)
                            .background(Color.orange.opacity(0.12))
                            .foregroundColor(.orange)
                            .clipShape(Capsule())
                            .lineLimit(1)
                    }
                    .buttonStyle(.plain)
                    .layoutPriority(1)
                    .help("\(creditMetaBadge) · 点击查看折扣和费率设置")
                }
                Spacer(minLength: 0)
            }

            PricingNotice(text: pricingNotice)
            if let referenceSnapshot {
                Label(referenceSnapshot, systemImage: "film").font(.caption).foregroundStyle(.secondary)
            }
            if let referenceEstimate { referenceEstimate }
            if let plan = job.selectedTopic {
                TopicPlanView(plan: plan)
            }
            if !job.copywriting.isEmpty {
                Text(job.copywriting)
                    .font(.callout)
                    .textSelection(.enabled)
                    .lineLimit(isExpanded ? nil : 2)
            } else if job.selectedTopic == nil, let topic = job.topicSummary, !topic.isEmpty {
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

            if let review = job.videoReview {
                VideoReviewReportBox(review: review, expanded: isExpanded)
            }

            if job.copyReviewPending == true, let reason = job.qualityNotes {
                Label(reason, systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundColor(.orange)
                    .lineLimit(isExpanded ? nil : 2)
                    .help(reason)
            }
            if let warning = job.deliveryWarning {
                Label(warning, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundColor(.orange)
                    .lineLimit(isExpanded ? nil : 2)
                    .help(warning)
            }
            let errText = job.failureMessage
            let hasGateWarning = job.gateCheck?.passed == false
            if !errText.isEmpty || hasGateWarning {
                HStack(spacing: 8) {
                    if !errText.isEmpty {
                        Text(errText)
                            .font(.caption)
                            .foregroundColor(.red)
                            .lineLimit(isExpanded ? nil : 2)
                            .help(errText)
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

                if !job.videoPrompt.isEmpty || job.copyWithoutStoryboard {
                    Button(action: {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(job.copyWithoutStoryboard ? job.copywriting : previewPrompt, forType: .string)
                    }) {
                        HStack(spacing: 3) {
                            Image(systemName: "doc.on.doc")
                                .font(.system(size: 10.5, weight: .medium))
                            Text(job.copyWithoutStoryboard ? "复制文案" : (job.isDrafting ? "复制提示词" : "复制"))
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

                if let out = editOptions.row.editableVideo {
                    Button(action: { onPlay(out) }) {
                        HStack(spacing: 4) {
                            Image(systemName: "play.circle")
                                .font(.system(size: 11, weight: .medium))
                            Text(job.playbackTitle)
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
                            Image(systemName: "scissors")
                                .font(.system(size: 11, weight: .medium))
                            Text("视频剪辑")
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

                    if EditroomBridge.application != nil {
                        Menu { editOptions } label: { Image(systemName: "ellipsis.circle") }
                            .menuStyle(.borderlessButton).fixedSize().help("FVideo 工具和剪辑版本")
                            .disabled(isBusy)
                    }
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
                    .contextMenu { DeliveryFileActions(vm: socialPostMenu.vm, videoPath: out) }
                    .help("在 Finder 中显示，右键复制文件路径")
                } else if canStartVideo {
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
                            .disabled(isSaving)
                            .textFieldStyle(.roundedBorder)
                            .font(.callout)
                    }

                    Text("口播文案（可直接修改）").font(.caption.bold()).foregroundColor(.secondary)
                    JobSpeechTiming(job: $job, seconds: effectiveDuration, minimum: minDuration, maximum: maxDuration)
                        .disabled(isSaving)
                    if !job.isFreeCopy, let guest = job.guestCopy, let pivot = job.pivotLine, let spokesperson = job.spokespersonCopy {
                        VStack(alignment: .leading, spacing: 4) {
                            copySegment("第一段 · 开场", guest)
                            copySegment("第二段 · 实力与货品", pivot)
                            copySegment("第三段 · 收口", spokesperson)
                        }
                    }
                    TextEditor(text: $job.copywriting)
                        .disabled(isSaving)
                        .help("直接编辑完整口播文案")
                        .font(.callout)
                        .frame(height: job.copyWithoutStoryboard ? 135 : 76)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    pronunciationPicker

                    HStack(spacing: 6) {
                        Text("视频提示词（\(previewPrompt.count) 字 · 可直接修改）")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        if hasCopyChanges && !job.copyWithoutStoryboard {
                            Text("文案已改 · 点保存或生视频自动同步")
                                .font(.system(size: 10, weight: .semibold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.orange.opacity(0.14))
                                .foregroundColor(.orange)
                                .clipShape(Capsule())
                        }
                    }
                    if !promptParts.lead.isEmpty {
                        Text(promptParts.lead).font(.caption.monospaced()).textSelection(.enabled)
                    }
                    TextEditor(text: Binding(get: { promptParts.body }, set: { body in
                        guard managedPrefix != nil else { job.videoPrompt = body; return }
                        let lead = referenceParts(job.videoPrompt).lead
                        job.videoPrompt = lead + referenceParts(body).body
                    }))
                        .disabled(isSaving)
                        .font(.caption.monospaced())
                        .frame(height: 220)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    let syncOnSave = hasCopyChanges && !job.copyWithoutStoryboard
                    HStack(spacing: 8) {
                        Button(action: onSaveEdits) {
                            HStack(spacing: 4) {
                                if isSaving {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "checkmark.circle.fill")
                                        .font(.system(size: 11, weight: .semibold))
                                }
                                Text(isSaving
                                     ? (syncOnSave ? "同步提示词中…" : "保存中…")
                                     : (syncOnSave ? "保存并同步提示词" : "保存修改"))
                                    .font(.caption.bold())
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .disabled(!hasUnsavedChanges || isSaving || isRegenerating)

                        if hasCopyChanges {
                            Button(action: onRewriteStoryboard) {
                                Label("AI 重写分镜", systemImage: "sparkles")
                                    .font(.caption.bold())
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .disabled(isSaving || isRegenerating)
                            .help("先保存当前文案，再调用大模型按新文案重新设计整套分镜与镜头")
                        }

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
                    Text(previewPrompt)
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
                    job.status == "done" ? statusColor.opacity(0.3) : Color.primary.opacity(0.08),
                    lineWidth: 1
                )
        )
    }
}

// MARK: - Independent Multimodal Video + Audio + Subtitle Review UI

struct VideoReviewActionButton: View {
    @ObservedObject var vm: AppViewModel
    let runId: String
    let job: BatchJob
    var compact = false

    var body: some View {
        let key = "\(runId)/\(job.id)"
        let reviewing = vm.reviewingVideoJobIds.contains(key) || job.videoReview?.status == "running"
        let repairing = vm.repairingDeliveryJobIds.contains(key)
        let choices = job.reviewVideoPaths
        if job.canRepairDelivery {
            Button(repairing ? "补齐中…" : "补齐交付文件") {
                Task { await vm.repairDelivery(runId: runId, job: job) }
            }
            .controlSize(.small)
            .disabled(reviewing || repairing)
            .help("只用本机原片补齐文件，保留已有文件，不重新生成视频")
        }
        if let first = choices.first {
            let title = (reviewing ? "审片中" : (job.videoReview?.isDone == true ? "重审" : "AI 审片"))
                + " · " + StudioAppSettings.reviewLabel
            let icon = job.videoReview?.isDone == true ? "checkmark.shield.fill" : "eye.circle"
            Group {
                if choices.count > 1 {
                    Menu {
                        ForEach(choices, id: \.self) { path in
                            Button(job.reviewTitle(for: path)) { review(path) }
                                .help(URL(fileURLWithPath: path).lastPathComponent)
                        }
                    } label: {
                        Label(title, systemImage: icon)
                    }
                } else {
                    Button { review(first) } label: { Label(title, systemImage: icon) }
                }
            }
            .font(compact ? .system(size: 10, weight: .semibold) : .caption.bold())
            .controlSize(.small)
            .fixedSize()
            .disabled(reviewing || repairing)
            .help("检查选定版本的抽帧、语音转写、音频指标及字幕。原声音色和口型需人工复核。")
        }
    }

    private func review(_ path: String) {
        Task { await vm.reviewJobVideo(runId: runId, jobId: job.id, videoPath: path) }
    }
}

struct VideoReviewReportBox: View {
    let review: VideoReviewReport
    var expanded: Bool = false

    private var tone: Color {
        if review.isError || review.verdict == "fail" { return .red }
        if review.verdict == "pass" { return .green }
        return .orange
    }

    var body: some View {
        if review.status == "running" {
            HStack(spacing: 6) {
                ProgressView().controlSize(.mini)
                Text("\(review.reviewerLabel ?? "AI") 正在审片…")
                    .font(.caption2.bold())
                    .foregroundColor(.purple)
                Spacer()
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.purple.opacity(0.08))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        } else {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                Label(review.verdictText, systemImage: review.verdict == "pass" ? "checkmark.seal.fill" : "exclamationmark.shield.fill")
                    .font(.caption.bold())
                    .foregroundColor(tone)
                if let total = review.overallScore {
                    Text("\(total)分")
                        .font(.caption.bold().monospacedDigit())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1.5)
                        .background(tone.opacity(0.16))
                        .foregroundColor(tone)
                        .clipShape(Capsule())
                }
                if let v = review.visualScore, let a = review.audioScore {
                    let subStr = review.subtitleScore.map { " · 字幕\($0)" } ?? ""
                    Text("画面\(v) · \(review.reviewerProvider == "codex.local" ? "音频检测" : "声音")\(a)\(subStr)")
                        .font(.caption2.monospacedDigit())
                        .foregroundColor(.secondary)
                }
                Spacer(minLength: 4)
                if let label = review.reviewerLabel, !label.isEmpty {
                    Text(label)
                        .font(.system(size: 9.5, weight: .medium))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }
            }

            if let path = review.videoPath {
                Text("\(review.videoVersion ?? "受审文件") · \(URL(fileURLWithPath: path).lastPathComponent)")
                    .font(.caption2).foregroundColor(.secondary).lineLimit(1)
                    .truncationMode(.middle).help(path).textSelection(.enabled)
            }

            if review.isError, let err = review.error, !err.isEmpty {
                Text("审片异常：\(err)")
                    .font(.caption2)
                    .foregroundColor(.red)
                    .lineLimit(expanded ? nil : 2)
            } else if let summary = review.summary, !summary.isEmpty {
                Text(summary)
                    .font(.caption)
                    .foregroundColor(.primary)
                    .lineLimit(expanded ? nil : 2)
                    .textSelection(.enabled)
            }

            let blockers = review.blockingIssues ?? []
            let visIssues = review.visualIssues ?? []
            let audIssues = review.audioIssues ?? []
            let subIssues = review.subtitleIssues ?? []
            let highlights = review.highlights ?? []

            if !blockers.isEmpty {
                ForEach(Array(blockers.prefix(expanded ? 8 : 2).enumerated()), id: \.offset) { _, issue in
                    Label(issue, systemImage: "xmark.octagon.fill")
                        .font(.caption2)
                        .foregroundColor(.red)
                        .lineLimit(expanded ? nil : 1)
                }
            }

            if expanded {
                if !visIssues.isEmpty {
                    Text("画面问题：" + visIssues.joined(separator: "；"))
                        .font(.caption2)
                        .foregroundColor(.orange)
                        .textSelection(.enabled)
                }
                if !audIssues.isEmpty {
                    Text("声音问题：" + audIssues.joined(separator: "；"))
                        .font(.caption2)
                        .foregroundColor(.orange)
                        .textSelection(.enabled)
                }
                if !subIssues.isEmpty {
                    Text("字幕问题：" + subIssues.joined(separator: "；"))
                        .font(.caption2)
                        .foregroundColor(.orange)
                        .textSelection(.enabled)
                }
                if !highlights.isEmpty {
                    Text("亮点：" + highlights.joined(separator: "；"))
                        .font(.caption2)
                        .foregroundColor(.green)
                }
            } else {
                let firstAny = visIssues.first.map { "画面：\($0)" }
                    ?? audIssues.first.map { "声音：\($0)" }
                    ?? subIssues.first.map { "字幕：\($0)" }
                if let firstAny, blockers.isEmpty {
                    Text(firstAny)
                        .font(.caption2)
                        .foregroundColor(.orange)
                        .lineLimit(1)
                }
            }
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tone.opacity(0.07))
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(tone.opacity(0.24), lineWidth: 1)
        )
        }
    }
}

// MARK: - Local video and subtitle files

struct CleanMasterButton: View {
    @ObservedObject var vm: AppViewModel
    let runId: String
    let job: BatchJob
    var compact = false

    var body: some View {
        let files = CleanMasterFiles(job: job)
        if job.status == "done" && (files.sourceCount > 0 || !files.masters.isEmpty) {
            let busy = vm.exportingCleanMasters.contains("\(runId)/\(job.id)")
            let title = busy ? "另存中…" : (files.isComplete ? "1080P 底片" : "另存 1080P")
            Button {
                Task {
                    await vm.showOrExportCleanMaster(runId: runId, jobId: job.id, allowExport: !files.isComplete)
                }
            } label: {
                HStack(spacing: 4) {
                    if busy {
                        ProgressView().controlSize(.mini)
                    } else if !compact {
                        Image(systemName: files.isComplete ? "film" : "square.and.arrow.down")
                    }
                    Text(title).font(.caption.bold())
                }
            }
            .controlSize(.small)
            .fixedSize()
            .disabled(busy)
            .help(files.isComplete ? "在 Finder 中显示已保存的 1080P 底片。右键可定位原片。" : "按原帧率另存 1080P 无字幕底片，保留原片。仅在本机转码。")
            .contextMenu {
                ForEach(files.masters, id: \.self) { file in
                    Button("1080P 无字幕底片 · \(file.lastPathComponent)") {
                        NSWorkspace.shared.activateFileViewerSelecting([file])
                    }
                }
                if !files.masters.isEmpty && !files.sources.isEmpty { Divider() }
                ForEach(files.sources, id: \.self) { file in
                    Button("原片 · \(file.lastPathComponent)") {
                        NSWorkspace.shared.activateFileViewerSelecting([file])
                    }
                }
            }
        }
    }
}

extension BatchJob {
    var canDownloadSubtitles: Bool {
        guard status != "done", outputPath?.isEmpty != false, outputPaths?.isEmpty != false else { return false }
        return !copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || subtitleZhPath != nil || subtitleAssPath != nil
    }
}

struct SubtitleDownloadMenu: View {
    let vm: AppViewModel
    let runId: String
    let job: BatchJob
    var editing = false
    var compact = false
    @State private var requesting = false
    @State private var message = ""

    var body: some View {
        Menu {
            Button("中文 SRT") { save("zh.srt") }
            Button("英文 SRT") { save("en.srt") }
        } label: {
            if compact {
                Image(systemName: "arrow.down.to.line").accessibilityLabel("下载字幕")
            } else {
                Label(requesting ? "准备中…" : "下载字幕", systemImage: "arrow.down.to.line")
                    .font(.caption.bold())
            }
        }
        .fixedSize()
        .controlSize(.small)
        .disabled(requesting || (editing && vm.isPostEditing))
        .help("剪映中分别导入两份 SRT。取消勾选「应用到全部字幕」，分轨选择中文和英文，独立调字体与位置。")
        .alert("无法下载字幕", isPresented: Binding(get: { !message.isEmpty }, set: { if !$0 { message = "" } })) {
            Button("好", role: .cancel) { message = "" }
        } message: { Text(message) }
    }

    private func save(_ key: String) {
        guard !requesting else { return }
        requesting = true
        Task { @MainActor in
            defer { requesting = false }
            do {
                let payload = try await vm.subtitleDownload(runId: runId, job: job, editing: editing)
                guard let files = payload["files"] as? [String: String], let text = files[key],
                      !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                    message = key != "zh.srt" ? "暂无英文字幕。请在字幕编辑器填入英文译文后再下载。" : "暂无字幕，请先完成口播文案。"
                    return
                }
                let panel = NSSavePanel()
                let stem = job.title.components(separatedBy: CharacterSet(charactersIn: "/:\\\n\r")).joined(separator: "_")
                panel.title = "下载字幕"
                panel.prompt = "保存"
                panel.canCreateDirectories = true
                let video = [job.outputPath, job.originalOutputPath].compactMap { $0 }
                    .first(where: { FileManager.default.fileExists(atPath: $0) }).map { URL(fileURLWithPath: $0) }
                panel.directoryURL = video?.deletingLastPathComponent()
                    ?? FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
                let base = video?.deletingPathExtension().lastPathComponent ?? (stem.isEmpty ? job.region : String(stem.prefix(65)))
                panel.nameFieldStringValue = "\(base)_\(key)"
                panel.allowedContentTypes = [UTType(filenameExtension: "srt") ?? .plainText]
                switch payload["timing"] as? String {
                case "aligned": panel.message = "已按成片语音对齐时间轴。"
                case "saved": panel.message = "沿用已有字幕文件的时间轴。"
                default: panel.message = "按分镜或口播时长预估时间轴，成片后可重新对齐。"
                }
                panel.message += " 剪映中取消勾选「应用到全部字幕」，仅选本轨。"
                panel.message += key == "en.srt"
                    ? " 英文用系统字体 10 号，白字黑边，位置 Y 建议 −560。"
                    : " 中文用兰亭黑-简 中黑（Lantinghei SC Demibold）13 号，白字黑边，位置 Y 建议 −430。"
                guard panel.runModal() == .OK, let url = panel.url else { return }
                let pair = vm.resolveCompanionSubtitlePaths(for: job.outputPath, job: job)
                let sources = [pair.zh, pair.en, job.subtitleAssPath, job.outputPath, job.originalOutputPath].compactMap { $0 }
                let destination = url.standardizedFileURL.resolvingSymlinksInPath()
                guard !sources.contains(where: { URL(fileURLWithPath: $0).standardizedFileURL.resolvingSymlinksInPath() == destination }) else {
                    message = "请选择其他文件名或目录，保留原片和原字幕。"
                    return
                }
                try text.write(to: url, atomically: true, encoding: .utf8)
                vm.showNotice("字幕已保存到 \(url.path)", isError: false)
            } catch {
                message = error.localizedDescription
            }
        }
    }
}

// MARK: - Video Post-Production & Seed Audio 1.5 Sheet

private struct EditorToolScrollAnchor: ViewModifier {
    @ViewBuilder func body(content: Content) -> some View {
        if #available(macOS 14, *) { content.defaultScrollAnchor(.topLeading) }
        else { content }
    }
}

private struct VideoPostEditSheet: View {
    @ObservedObject var vm: AppViewModel
    let jobId: String

    @StateObject private var materialPlayback = MaterialPlayback()
    @State private var materialPlan = MaterialPreview.empty
    @State private var discardLayers = false
    private var pendingLayers: Bool { materialPlan.changed }
    @State private var confirmSkipVoice = false
    @State private var captionStyle = CaptionStyle()
    @State private var saveCaptions = false
    @State private var removalSource: SubtitleRemovalSource?
    @State private var importingMaterials = false
    @State private var waitingForInsert: [MaterialClip] = []
    // Only EditFilmstrip observes playback ticks. Rebuilding the whole sheet
    // for every frame would synchronously reopen the media asset while scrubbing.
    @State private var playhead = EditPlayhead()
    @State private var placement = PicturePlacement()
    @State private var inspection = PicturePlacement()
    @State private var selectedOnly = false
    @ObservedObject var editorWindow: EditorFullScreen
    @AppStorage("FVideo.editorLayout") private var layout = "auto"
    private var enlarged: Bool { editorWindow.isFullScreen }
    private var centered: Bool { layout == "center" || (layout == "auto" && aspect >= 1) }
    private var layersVisible: Bool { [3, 4, 5].contains(vm.postActiveTab) || pendingLayers }
    @State private var discardFraming = false
    @State private var aspect: CGFloat = 9.0 / 16.0

    private var frameRange: Range<Double>? {
        guard selectedOnly, hasRange else { return nil }
        return vm.postCutStartSec..<vm.postCutEndSec
    }

    private func applyFraming(save: Bool) {
        guard placement.changed, !selectedOnly || hasRange else { return }
        var params = placement.payload(range: frameRange)
        params["save_final"] = save
        Task { await vm.postEditJob(jobId: jobId, operation: "reframe", extraParams: params) }
    }

    private var isLocalEdit: Bool { vm.postEditBatch?.isScriptBatch != true }
    private var needsEnglish: Bool {
        isLocalEdit && vm.postSubtitleBilingual
            && vm.postSubtitleEnglishText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    private var fontName: String {
        CaptionFonts.previewFontName(for: vm.postSubtitleFont, projectRoot: vm.projectRoot)
    }
    private func requestClose() {
        guard !vm.isPostEditing, waitingForInsert.isEmpty else { return }
        if enlarged { editorWindow.exit() }
        else if pendingLayers || saveCaptions { discardLayers = true }
        else if placement.changed { discardFraming = true }
        else { vm.closePostEditSheet() }
    }

    private var job: BatchJob? {
        vm.postEditBatch?.jobs.first(where: { $0.id == jobId })
    }

    private var hasVideo: Bool {
        if let path = job?.outputPath {
            return FileManager.default.fileExists(atPath: path)
        }
        return false
    }

    var body: some View {
        VStack(spacing: 8) {
            // Sheet Header
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("FVideo 后期工具")
                        .font(.headline.bold())
                    if let j = job {
                        Text("#\(j.index) · \(j.region) · \(j.title)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer()
                if enlarged && editorWindow.size.width > 1420 {
                    PictureZoomControls(placement: $inspection, inspecting: true).frame(maxWidth: 230)
                    Text("仅预览").font(.caption).foregroundStyle(.secondary)
                }
                Menu {
                    Picker("布局", selection: $layout) {
                        Text("自动跟随画幅").tag("auto")
                        Text("预览居左").tag("left")
                        Text("预览居中").tag("center")
                    }
                } label: {
                    Label("布局", systemImage: centered ? "rectangle.split.3x1" : "sidebar.left")
                }.fixedSize()
                if hasVideo {
                    Button {
                        vm.postActiveTab = 3
                        vm.materials.importFiles()
                    } label: { Label("导入素材", systemImage: "plus") }
                    .buttonStyle(.borderedProminent).tint(.teal)
                    .disabled(vm.isPostEditing || placement.changed || vm.postVoiceClip != nil)
                }
                if hasVideo {
                    Button {
                        editorWindow.toggle()
                        inspection = PicturePlacement()
                    } label: {
                        Label(enlarged ? "退出全屏" : "大屏精剪",
                              systemImage: enlarged ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                    }.help("放大预览区域，保留时间轴和分割操作")
                }
                if !enlarged, let batch = vm.postEditBatch, batch.isScriptBatch, let j = job, j.canDownloadSubtitles {
                    SubtitleDownloadMenu(vm: vm, runId: batch.id, job: j, editing: true)
                }
                if !pendingLayers, !placement.changed, let j = job,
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
                if !saveCaptions, !pendingLayers, !placement.changed, let path = job?.savedMoviePath, path == job?.outputPath {
                    ShareLink(item: URL(fileURLWithPath: path)) {
                        Label("传到手机", systemImage: "iphone")
                    }
                    .help("通过隔空投送或系统分享发送已保存的成片")
                }
                Button {
                    if vm.postVoiceClip != nil { confirmSkipVoice = true }
                    else { saveMovie() }
                } label: {
                    Label("保存成片", systemImage: "square.and.arrow.down")
                        .fontWeight(.semibold)
                }
                .buttonStyle(.borderedProminent)
                .tint(.blue)
                .disabled(!hasVideo || vm.isPostEditing || materialPlayback.rendering || importingMaterials || (placement.changed && selectedOnly && !hasRange))
                .help("保存到输出目录的「成片」文件夹，保留原片和之前的版本")
                .alert("补录尚未应用", isPresented: $confirmSkipVoice) {
                    Button("继续剪辑", role: .cancel) {}
                    Button("不含补录保存") { saveMovie() }
                } message: {
                    Text("如需保留补录，请先在语音覆盖页应用。")
                }
                if !enlarged { Button("关闭", action: requestClose).keyboardShortcut(.cancelAction) }
                else {
                    Button("退出全屏", action: requestClose).keyboardShortcut(.cancelAction)
                        .frame(width: 0, height: 0).opacity(0).accessibilityHidden(true)
                }
                Color.clear.frame(width: 0, height: 0)
                .alert("放弃未保存的时间轴修改？", isPresented: $discardLayers) {
                    Button("继续剪辑", role: .cancel) {}
                    Button("放弃并关闭", role: .destructive) { vm.closePostEditSheet() }
                }
                .alert("放弃未应用的构图？", isPresented: $discardFraming) {
                    Button("继续剪辑", role: .cancel) {}
                    Button("放弃并关闭", role: .destructive) { vm.closePostEditSheet() }
                }
            }
            .disabled(vm.isPostEditing)

            Divider()

            GeometryReader { geometry in
                workspace(geometry.size)
            }
            .onChange(of: job?.outputPath) { _ in
                placement = PicturePlacement()
                inspection = PicturePlacement()
                selectedOnly = false
            }
        }
        .padding(14)
        .frame(width: editorWindow.size.width, height: editorWindow.size.height)
        .sheet(item: $removalSource) { source in
            SubtitleRemovalView(vm: vm, source: source)
        }
        .onChange(of: enlarged) { _ in inspection = PicturePlacement() }
        .onChange(of: editorWindow.closeRequest) { _ in requestClose() }
        .onReceive(vm.materials.$importing) { importingMaterials = $0 }
        .onReceive(vm.materials.$clips.combineLatest(vm.materials.$muteOriginal)
            .map { MaterialPreview(clips: $0, muted: $1) }.removeDuplicates()) { materialPlan = $0 }
        .disabled(!waitingForInsert.isEmpty)
        .onReceive(vm.materials.mainInsert) { incoming in
            guard !vm.isPostEditing, !placement.changed, vm.postVoiceClip == nil else { return }
            PreviewPlayback.stop()
            waitingForInsert += incoming
            commitInsertion()
        }
        .onChange(of: materialPlayback.rendering) { busy in
            if !busy { commitInsertion() }
        }
    }

    private func materialsPanel(_ section: TaskMaterialsPanel.Section) -> some View {
        TaskMaterialsPanel(vm: vm, playhead: playhead, apply: { composeMaterials() },
                           rendering: materialPlayback.rendering, section: section)
    }

    private func workspace(_ size: CGSize) -> some View {
        let w = size.width, h = size.height
        let videoCount = materialPlan.clips.filter { !$0.item.isAudio }.count
        let tracks = max(1, videoCount) + max(1, materialPlan.clips.count - videoCount)
        let extra = min(CGFloat(max(0, tracks - 2)) * 50, max(0, h * 0.49 - 264))
        let timelineH: CGFloat = layersVisible ? 264 + extra : vm.postActiveTab == 2 ? 239 : 164
        let upper = max(200, h - timelineH - 12)
        let left = centered ? max(158, min(w * 0.25, w - 780)) : 0
        let playerW = centered ? max(250, min(w * 0.42, w-left-max(394, min(560, w-590)))) :
            min(max(260, (h-130)*aspect), max(265, min(w*0.46, w-540)))
        let playerH = centered ? upper : h
        let controlsW = w - playerW - left - (centered ? 24 : 12)
        let rulerW = centered ? w : controlsW
        return ZStack(alignment: .topLeading) {
            previewColumn(stageW: playerW, height: playerH)
                .frame(width: playerW, height: playerH, alignment: .center)
                .offset(x: centered ? left + 12 : 0)
            editorTools(width: controlsW)
                .frame(width: controlsW, height: upper)
                .offset(x: w-controlsW)
            if let path = job?.outputPath, hasVideo {
                EditFilmstrip(vm: vm, url: URL(fileURLWithPath: path), playhead: playhead,
                              acceptsMaterials: !placement.changed && !vm.isPostEditing && vm.postVoiceClip == nil,
                              extraTrackHeight: extra)
                    .id(path)
                    .frame(width: rulerW, height: timelineH)
                    .disabled(vm.isPostEditing)
                    .offset(x: w-rulerW, y: h-timelineH)
            }
            if centered {
                materialsPanel(.library)
                    .frame(width: left, height: upper, alignment: .top)
                    .disabled(vm.isPostEditing || placement.changed || vm.postVoiceClip != nil)
            }
        }
        .frame(width: w, height: h, alignment: .topLeading)
    }

    @ViewBuilder private func previewColumn(stageW: CGFloat, height: CGFloat) -> some View {
        if let path = job?.outputPath, FileManager.default.fileExists(atPath: path) {
            let vidURL = URL(fileURLWithPath: path)
            let stageH = max(90, min(height-130, stageW / max(0.1, aspect)))
            let companionSrt = vm.resolveCompanionSubtitlePaths(for: path, job: job)
            let showLiveSub = vm.postSubtitleLivePreview && (saveCaptions || vm.postActiveTab == 1 || vm.postActiveTab == 2)
            let subPreviewCfg = SubtitlePreviewConfig(
                enabled: showLiveSub,
                zhText: vm.postSubtitleText,
                zhScript: vm.postSubtitleZhScript,
                sourceScript: SubtitleScript.defaultScript(for: job?.region ?? ""),
                enText: vm.postSubtitleEnglishText,
                bilingual: vm.postSubtitleBilingual,
                zhFontSize: vm.postSubtitleFontSize,
                zhFontName: fontName,
                enFontSize: vm.postSubtitleEnFontSize,
                zhYPos: vm.postSubtitleZhY,
                enYPos: vm.postSubtitleEnY,
                maskBottom: vm.postActiveTab == 1 && vm.postSubtitleMaskBottom,
                zhSrtPath: companionSrt.zh,
                enSrtPath: companionSrt.en,
                recognized: vm.postRecognizedCues, previewFirstCue: vm.postActiveTab == 1, style: captionStyle
            )

            VStack(spacing: 8) {
                NativeVideoPlayer(url: vidURL, stageWidth: stageW, stageHeight: stageH,
                                  isPausedExternally: vm.isPostEditing || confirmSkipVoice,
                                  subtitleOverlay: subPreviewCfg, editor: vm, playhead: playhead,
                                  placement: $placement, inspection: $inspection, inspecting: enlarged && inspection.changed,
                                  pictureAspect: aspect, frameRange: frameRange,
                                  frameEnabled: !selectedOnly || hasRange,
                                  materialPlan: materialPlan, materialPlayback: materialPlayback)
                    .onAppear { aspect = videoNaturalAspectRatio(for: vidURL) }
                    .id(vidURL.path)
                    .disabled(vm.isPostEditing)

                HStack(spacing: 6) {
                    if materialPlayback.rendering {
                        ProgressView().controlSize(.small)
                        Text("正在更新预览…").font(.caption)
                    } else if !materialPlayback.error.isEmpty {
                        Text(materialPlayback.error).foregroundStyle(.red).font(.caption).lineLimit(2)
                    } else if pendingLayers {
                        Text(materialPlan.muted ? "视频已静音" : "时间轴预览").font(.caption).foregroundStyle(.secondary)
                    }
                    Text(vidURL.lastPathComponent)
                        .font(.caption2.monospaced())
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                    if companionSrt.zh != nil && companionSrt.en != nil {
                        Text("中/英SRT")
                            .font(.system(size: 9.5, weight: .bold))
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1.5)
                            .background(Color.green.opacity(0.16))
                            .foregroundColor(.green)
                            .clipShape(Capsule())
                            .help("同目录已生成中文和英文两份 SRT")
                    }
                    Spacer()
                    Button("目录") { vm.revealInFinder(path: path) }
                        .font(.caption2.bold())
                        .buttonStyle(.link)
                        .contextMenu { DeliveryFileActions(vm: vm, videoPath: path) }
                        .help("在 Finder 中显示视频及已有的字幕和发布文案，右键复制路径")
                }
                .frame(width: stageW)
            }
        } else {
            VStack(spacing: 12) {
                Image(systemName: "film.stack")
                    .font(.system(size: 38))
                    .foregroundColor(.indigo)
                Text("尚未生成视频")
                    .font(.subheadline.bold())
                Text("生成视频后可在此进行剪裁、合并、静音、去字幕与中英双语字幕压制。")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
            }
            .padding(18)
            .frame(width: 240, height: min(420, height))
            .background(Color.purple.opacity(0.07))
            .clipShape(RoundedRectangle(cornerRadius: 16))
            .overlay(
                RoundedRectangle(cornerRadius: 16)
                    .stroke(Color.purple.opacity(0.18), lineWidth: 1)
            )
        }

    }

    private func editorTools(width: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if vm.isPostEditing {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在处理当前视频…")
                        .font(.caption)
                        .foregroundColor(.accentColor)
                    Spacer()
                }
                .padding(8)
                .background(Color.accentColor.opacity(0.1))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            if !vm.postEditError.isEmpty {
                Text(vm.postEditError)
                    .font(.callout).foregroundStyle(.red).lineLimit(3)
                    .textSelection(.enabled).help(vm.postEditError)
            }
            if vm.postEditBatch?.isHistory == true {
                Text("编辑本地副本，保留原始历史记录。").font(.caption).foregroundStyle(.secondary)
            }
            Picker("工具", selection: $vm.postActiveTab) {
                Text("素材").tag(3)
                Text("画面").tag(0)
                Text("语音").tag(2)
                Text("字幕").tag(1)
                Text("贴纸").tag(4)
                Text("特效").tag(5)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .disabled(vm.isPostEditing || importingMaterials || placement.changed || vm.postVoiceClip != nil)

            ScrollView([0, 2].contains(vm.postActiveTab) ? [.vertical, .horizontal] : [.vertical]) {
                VStack(alignment: .leading, spacing: 12) {
                    if pendingLayers && [0, 1, 2].contains(vm.postActiveTab) {
                        Button("完成素材编辑并继续") { composeMaterials() }.disabled(materialPlayback.rendering)
                    }
                    switch vm.postActiveTab {
                    case 3:
                        materialsPanel(centered ? .inspector : .all)
                    case 4, 5:
                        TaskDecorationPanel(library: vm.materials, playhead: playhead,
                            start: vm.postCutStartSec, end: vm.postCutEndSec, stickers: vm.postActiveTab == 4)
                        materialsPanel(.inspector)
                    case 1: subtitlesPanel
                    case 2: TaskVoiceCorrectionView(vm: vm, jobId: jobId, playhead: playhead).disabled(pendingLayers)
                    default: trimAndMutePanel.disabled(pendingLayers)
                    }
                }
                .frame(width: max(width-20, [0, 2].contains(vm.postActiveTab) ? 510 : 312), alignment: .leading)
                .padding(3)
            }
            .modifier(EditorToolScrollAnchor())
            .id(vm.postActiveTab)
            .disabled(!hasVideo || vm.isPostEditing)
        }
    }

    private var hasRange: Bool {
        vm.postCutStartSec >= 0 && vm.postCutEndSec > vm.postCutStartSec
    }

    private var cutList: String { vm.postCutRangesText.trimmingCharacters(in: .whitespacesAndNewlines) }

    private func commitInsertion() {
        guard !waitingForInsert.isEmpty, !materialPlayback.rendering, !vm.isPostEditing else { return }
        let incoming = waitingForInsert
        waitingForInsert = []
        let movedIDs = Set(incoming.map(\.id))
        var layers = vm.materials.clips.filter { !movedIDs.contains($0.id) }
        for var clip in incoming {
            // A silent picture only opens a gap in the soundtrack at an explicit audio cut.
            let audioCut = vm.postAudioSplitPoints.contains { abs($0 - clip.start) < 0.002 }
            if !clip.item.isAudio && !clip.sound && !audioCut { clip.mode = "insert_picture" }
            layers.append(clip)
        }
        guard layers.count <= 32 else { vm.postEditError = "一次最多编排 32 段素材。"; return }
        vm.postActiveTab = 3
        let params = MaterialPreview(clips: layers, muted: vm.materials.muteOriginal).params
        Task { await vm.postEditJob(jobId: jobId, operation: "compose_materials", extraParams: params) }
    }

    private func applyCaptions(save: Bool) {
        guard !vm.postSubtitleText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !needsEnglish else {
            vm.postEditError = "请填写字幕内容，或关闭不需要的字幕选项。"
            vm.postActiveTab = 1
            return
        }
        var params: [String: Any] = [
            "subtitle_text": vm.postSubtitleText,
            "zh_script": vm.postSubtitleZhScript,
            "bilingual": vm.postSubtitleBilingual,
            "align_with_asr": vm.postSubtitleAlignASR,
            "font_family": vm.postSubtitleFont,
            "font_size": vm.postSubtitleFontSize,
            "en_font_size": vm.postSubtitleEnFontSize,
            "zh_y_pos": vm.postSubtitleZhY,
            "en_y_pos": vm.postSubtitleEnY,
            "upscale_1080p": vm.postSubtitleUpscale1080p,
            "target_fps": 30,
            "preset_style": "jianying_9x16",
            "export_srt_files": true,
            "mask_bottom_ratio": vm.postSubtitleMaskBottom ? 0.14 : 0.0
        ]
        let enTrim = vm.postSubtitleEnglishText.trimmingCharacters(in: .whitespacesAndNewlines)
        if vm.postSubtitleBilingual && !enTrim.isEmpty {
            params["english_subtitle_text"] = enTrim
        }
        params.merge(captionStyle.params) { _, value in value }
        params["save_final"] = save
        let layers = materialPlan
        let framing = placement.changed ? placement.payload(range: frameRange) : nil
        Task {
            if layers.changed {
                guard await vm.postEditJob(jobId: jobId, operation: "compose_materials", extraParams: layers.params)
                else { return }
            }
            if let framing {
                guard await vm.postEditJob(jobId: jobId, operation: "reframe", extraParams: framing) else { return }
            }
            if await vm.postEditJob(jobId: jobId, operation: "add_subtitles", extraParams: params) {
                saveCaptions = false
                vm.postSubtitleLivePreview = false
            }
        }
    }

    private func saveMovie() {
        PreviewPlayback.stop()
        if saveCaptions { applyCaptions(save: true) }
        else if pendingLayers { composeMaterials(save: true) }
        else if placement.changed { applyFraming(save: true) }
        else { Task { await vm.postEditJob(jobId: jobId, operation: "save_movie") } }
    }

    private func composeMaterials(save: Bool = false) {
        guard !vm.isPostEditing, !materialPlayback.rendering, pendingLayers else { return }
        var params = materialPlan.params
        params["save_final"] = save
        PreviewPlayback.stop()
        Task { await vm.postEditJob(jobId: jobId, operation: "compose_materials", extraParams: params) }
    }

    private func render(_ operation: String, _ params: [String: Any] = [:]) {
        Task { await vm.postEditJob(jobId: jobId, operation: operation, extraParams: params) }
    }

    private var picturePanel: some View {
        GroupBox(label: Label("选区剪辑", systemImage: "scissors")) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("入点")
                    TextField("0", value: $vm.postCutStartSec, format: .number.precision(.fractionLength(0...3)))
                        .frame(width: 76)
                    Text("出点")
                    TextField("0", value: $vm.postCutEndSec, format: .number.precision(.fractionLength(0...3)))
                        .frame(width: 76)
                    Text("秒")
                    Spacer()
                    if hasRange {
                        Text(String(format: "选中 %.3f 秒", vm.postCutEndSec - vm.postCutStartSec))
                            .monospacedDigit().foregroundStyle(.orange)
                    }
                }
                .textFieldStyle(.roundedBorder)
                if vm.postCutEndSec != 0 && !hasRange {
                    Text("出点应晚于入点，入点不能为负。").foregroundStyle(.red)
                } else {
                    Text("拖动下方时间线，用预览区的按钮设入点和出点，也可直接填写秒数。")
                        .font(.caption).foregroundStyle(.secondary)
                }
                HStack {
                    Button {
                        render("cut_ranges", ["cut_ranges": [[vm.postCutStartSec, vm.postCutEndSec]]])
                    } label: { Label("删除片段", systemImage: "trash") }
                    .buttonStyle(.borderedProminent)
                    .tint(.red)
                    Button { vm.postActiveTab = 2 } label: {
                        Label("语音覆盖", systemImage: "waveform")
                    }
                    Spacer()
                }
                .disabled(!hasRange)
                Text("删除会移除选区画面和声音。要保留视频声音并叠加其他画面，请用「导入素材」。")
                    .font(.caption).foregroundStyle(.secondary)
                Divider()
                HStack {
                    Button("加入待剪列表") {
                        let segment = String(format: "%.3f-%.3f", locale: Locale(identifier: "en_US_POSIX"),
                                             vm.postCutStartSec, vm.postCutEndSec)
                        vm.postCutRangesText = cutList.isEmpty ? segment : cutList + ", " + segment
                    }
                    .disabled(!hasRange)
                    TextField("待剪区间，如 4.2-5.8, 10.0-11.2", text: $vm.postCutRangesText)
                        .textFieldStyle(.roundedBorder).font(.caption.monospaced())
                    Button("剪掉列表中的区间") { render("cut_ranges", ["cut_ranges_text": cutList]) }
                        .disabled(cutList.isEmpty)
                }
                Divider()
                HStack {
                    Text("底部裁切 \(Int(vm.postCropBottomPct))%").monospacedDigit()
                    Slider(value: $vm.postCropBottomPct, in: 0...30, step: 1)
                    Button("只保留选区并裁切") {
                        var params: [String: Any] = ["start_sec": vm.postCutStartSec,
                                                     "crop_bottom_ratio": vm.postCropBottomPct / 100]
                        if hasRange { params["end_sec"] = vm.postCutEndSec }
                        render("trim_crop", params)
                    }
                    .disabled(vm.postCutStartSec < 0 || (vm.postCutEndSec != 0 && !hasRange)
                              || (!hasRange && vm.postCutStartSec == 0 && vm.postCropBottomPct == 0))
                }
                Text("仅保留选区时，出点为 0 表示保留至片尾。").font(.caption).foregroundStyle(.secondary)
            }
            .padding(8)
        }
    }

    private var audioPanel: some View {
        GroupBox(label: Label("整片音轨", systemImage: "waveform")) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Button { render("extract_audio") } label: {
                        Label("提取音频 WAV", systemImage: "arrow.down.doc")
                    }
                    Spacer()
                    if let path = vm.postEditAudioPath {
                        Button(vm.seedVoicePlayingPath == path ? "停止" : "试听") {
                            if vm.seedVoicePlayingPath == path { vm.stopSeedVoicePlayback() }
                            else { vm.playGeneratedAudioPreview(path: path) }
                        }
                        Button("显示音频文件") { vm.revealInFinder(path: path) }
                    }
                }
                Text("在「素材」中给视频静音或添加音轨，在「语音覆盖」中分离人声。").font(.caption).foregroundStyle(.secondary)
            }
            .padding(8)
        }
    }

    private var framingPanel: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Label("画面位置与缩放", systemImage: "viewfinder").fontWeight(.semibold)
                    Spacer()
                    Picker("应用范围", selection: $selectedOnly) {
                        Text("整片").tag(false)
                        Text("仅选区").tag(true)
                    }
                    .pickerStyle(.segmented).labelsHidden().frame(width: 144)
                    .onChange(of: selectedOnly) { enabled in
                        if enabled && hasRange { playhead.seek.send(vm.postCutStartSec) }
                    }
                    Button("应用构图") { applyFraming(save: false) }
                        .buttonStyle(.borderedProminent)
                        .disabled(!placement.changed || (selectedOnly && !hasRange))
                }
                PictureZoomControls(placement: $placement)
                    .disabled(selectedOnly && !hasRange)
                HStack {
                    if selectedOnly && !hasRange {
                        Text("先点击时间轴上的片段，或设置入点和出点。").foregroundStyle(.orange)
                    } else {
                        Text(placement.changed ? "构图待应用，空白处补黑。复位可取消修改。" : "在左侧拖动画面，双指捏合或拖动滑杆缩放。")
                            .foregroundStyle(.secondary)
                        if selectedOnly {
                            Button("跳至选区") { playhead.seek.send(vm.postCutStartSec) }.buttonStyle(.link)
                        }
                    }
                    Spacer()
                    Button("居中") { placement.x = 0; placement.y = 0 }
                        .buttonStyle(.link).disabled(placement.x == 0 && placement.y == 0)
                }.font(.caption)
            }.padding(6)
        }
    }

    private var trimAndMutePanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            framingPanel
            editOperations.disabled(placement.changed)
        }
    }

    private var editOperations: some View {
        VStack(alignment: .leading, spacing: 12) {
            picturePanel
            audioPanel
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

                        if let batchJobs = vm.postEditBatch?.jobs {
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
                                if ok, let newPath = vm.postEditBatch?.jobs.first(where: { $0.id == jobId })?.outputPath {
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

        }
    }

    private var subtitlesPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            GroupBox(label: Label("智能字幕", systemImage: "captions.bubble.fill")) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Picker("中文字体", selection: $vm.postSubtitleFont) {
                            ForEach(CaptionFonts.choices, id: \.self) { Text($0).tag($0) }
                        }
                        .frame(width: 178)
                        Spacer()
                        Button { Task {
                            if await vm.transcribeJobAudio(jobId: jobId) { saveCaptions = true }
                        } } label: {
                            Label("识别字幕", systemImage: "waveform.badge.mic")
                        }
                        .help("用本机 mlx-whisper 识别当前视频语音，填入字幕框")
                    }
                    HStack {
                        Stepper("中文字号 \(vm.postSubtitleFontSize)", value: $vm.postSubtitleFontSize, in: 8...24)
                        Stepper("中文位置 \(vm.postSubtitleZhY)", value: $vm.postSubtitleZhY, in: -800...200, step: 10)
                    }.controlSize(.small)
                    if vm.postSubtitleBilingual {
                        HStack {
                            Stepper("英文字号 \(vm.postSubtitleEnFontSize)", value: $vm.postSubtitleEnFontSize, in: 6...20)
                            Stepper("英文位置 \(vm.postSubtitleEnY)", value: $vm.postSubtitleEnY, in: -850...100, step: 10)
                        }.controlSize(.small)
                    }
                    Toggle("保存成片时加入字幕", isOn: $saveCaptions)
                    CaptionStyleControls(style: $captionStyle)
                        .onChange(of: captionStyle) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleFont) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleFontSize) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleEnFontSize) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleZhY) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleEnY) { _ in saveCaptions = true }
                        .onChange(of: vm.postSubtitleText) { _ in if !vm.isPostEditing { saveCaptions = true } }
                        .onChange(of: vm.postSubtitleEnglishText) { _ in if !vm.isPostEditing { saveCaptions = true } }
                    HStack(spacing: 10) {
                        Text("中文格式")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        if job?.usesTraditionalSubtitles == true {
                            Text("繁体中文")
                                .font(.caption.bold())
                                .help("台湾和香港的对白、旁白及字幕用繁体，标题和镜头说明用简体。")
                        } else {
                            Picker("", selection: $vm.postSubtitleZhScript) {
                                Text("原样").tag("original")
                                Text("简体中文").tag("zh_hans")
                                Text("繁体中文").tag("zh_hant")
                            }
                            .pickerStyle(.segmented)
                            .labelsHidden()
                            .frame(width: 196)
                            .controlSize(.small)
                        }

                    }
                    HStack(spacing: 10) {
                        Toggle("中英双字幕", isOn: $vm.postSubtitleBilingual)
                            .font(.caption.bold())
                            .toggleStyle(.checkbox)

                        Toggle("实时预览", isOn: $vm.postSubtitleLivePreview)
                            .font(.caption.bold())
                            .toggleStyle(.checkbox)
                            .help("在左侧视频画面按 -430 / -560 实时叠加预览双语字幕")

                        Spacer()
                    }

                    TextEditor(text: $vm.postSubtitleText)
                        .font(.callout)
                        .frame(height: 76)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))

                    if vm.postSubtitleBilingual {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 8) {
                                Text("英文字幕 · 逐行对应中文")
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                                Spacer()
                                if !isLocalEdit {
                                    Button(action: {
                                        Task {
                                            await vm.postEditJob(
                                                jobId: jobId,
                                                operation: "translate_subtitles",
                                                extraParams: [
                                                    "subtitle_text": vm.postSubtitleText,
                                                    "zh_script": vm.postSubtitleZhScript,
                                                    "bilingual": true,
                                                ]
                                            )
                                        }
                                    }) {
                                        Label(
                                            vm.postSubtitleEnglishText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                                ? "AI 生成英文字幕"
                                                : "重新生成英文",
                                            systemImage: "wand.and.stars"
                                        )
                                        .font(.caption2.bold())
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(.indigo)
                                    .controlSize(.small)
                                    .disabled(
                                        vm.isPostEditing
                                            || vm.postSubtitleText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                    )
                                    .help("按当前中文文案 1 对 1 翻译成英文字幕并立即在左侧预览")
                                }
                            }
                            if needsEnglish {
                                Text("请先填写英文字幕，或关闭中英双字幕。").font(.caption).foregroundStyle(.orange)
                            }
                            TextEditor(text: $vm.postSubtitleEnglishText)
                                .font(.callout)
                                .frame(height: 62)
                                .padding(4)
                                .background(Color(NSColor.textBackgroundColor))
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    HStack(spacing: 10) {
                        Toggle("1080p 导出", isOn: $vm.postSubtitleUpscale1080p)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                            .help("统一拉升至 1080×1920 30fps · H.264 yuv420p · CRF 23 · 6M 封顶 + faststart")
                        Toggle("听音卡点对齐", isOn: $vm.postSubtitleAlignASR)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                            .help("使用本机 mlx-whisper 锁定真实人声停顿时间戳，不改文案一字")
                        Toggle("底部遮罩", isOn: $vm.postSubtitleMaskBottom)
                            .font(.caption)
                            .toggleStyle(.checkbox)
                        Spacer()
                    }
                    HStack {
                        Spacer()
                        Button(action: {
                            Task {
                                var params: [String: Any] = [
                                    "subtitle_text": vm.postSubtitleText,
                                    "zh_script": vm.postSubtitleZhScript,
                                    "bilingual": vm.postSubtitleBilingual,
                                    "align_with_asr": vm.postSubtitleAlignASR,
                                ]
                                let enTrim = vm.postSubtitleEnglishText.trimmingCharacters(in: .whitespacesAndNewlines)
                                if vm.postSubtitleBilingual && !enTrim.isEmpty {
                                    params["english_subtitle_text"] = enTrim
                                }
                                await vm.postEditJob(
                                    jobId: jobId,
                                    operation: "export_subtitles_srt",
                                    extraParams: params
                                )
                            }
                        }) {
                            Label(vm.postSubtitleBilingual ? "导出双语 SRT" : "导出中文 SRT", systemImage: "doc.text")
                                .font(.caption.bold())
                        }
                        .controlSize(.small)
                        .disabled(
                            !hasVideo || needsEnglish
                                || vm.isPostEditing
                                || vm.postSubtitleText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        )
                        .help("视频目录下分别保存 _zh.srt 和 _en.srt，两条字幕可独立编辑。")

                        Button(action: {
                            applyCaptions(save: false)
                        }) {
                            Label(
                                vm.postSubtitleBilingual
                                    ? (vm.postSubtitleUpscale1080p ? "压制 1080p 双字幕" : "压制中英双字幕")
                                    : "压制字幕",
                                systemImage: "captions.bubble.fill"
                            )
                            .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .disabled(
                            !hasVideo || needsEnglish
                                || vm.isPostEditing
                                || vm.postSubtitleText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        )
                    }
                }
                .padding(8)
            }
            GroupBox(label: Label("去字幕", systemImage: "text.badge.xmark")) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Button("FFmpeg 去字幕…") {
                            guard let job, let run = vm.postEditBatch else { return }
                            PreviewPlayback.stop()
                            removalSource = .task(TaskRowItem(run: run, job: job))
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.teal)
                        .disabled(!hasVideo || vm.isPostEditing || pendingLayers || placement.changed || vm.postVoiceClip != nil)
                        .help("请先应用时间轴、构图和补录修改")
                        Text("框选白字或整块修补，也可移除字幕轨。仅在本机处理。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Divider()
                    if !isLocalEdit {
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

                    }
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
    var commands: TaskPreviewCommands?
    var autoPlay = false
    var stageWidth: CGFloat? = nil
    var stageHeight: CGFloat? = nil
    var isPausedExternally: Bool = false
    var onRequestZoom: (() -> Void)? = nil
    var subtitleOverlay: SubtitlePreviewConfig? = nil
    var editor: AppViewModel? = nil
    var playhead: EditPlayhead? = nil
    var placement: Binding<PicturePlacement>?
    var inspection: Binding<PicturePlacement>?
    var inspecting = false
    var pictureAspect: CGFloat = 1
    var frameRange: Range<Double>?
    var frameEnabled = true
    var materialPlan = MaterialPreview.empty
    var materialPlayback: MaterialPlayback?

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

    private func load(url newURL: URL) {
        let sameURL = (loadedURL?.standardizedFileURL.path == newURL.standardizedFileURL.path)
        if !sameURL {
            cleanupObserver()
            player.pause()
            player.replaceCurrentItem(with: nil)

            let fresh = AVPlayer(url: newURL)
            fresh.isMuted = isMuted || materialPlan.muted
            player = fresh
            loadedURL = newURL
            isPlaying = false
            currentSec = 0
            let assetDur = CMTimeGetSeconds(AVURLAsset(url: newURL).duration)
            durationSec = (assetDur.isFinite && assetDur > 0) ? assetDur : 0
            playhead?.duration = durationSec
            playhead?.position = 0
            playhead?.source = newURL

            if let editor {
                materialPlayback?.update(materialPlan, player: fresh, source: newURL, vm: editor)
                if editor.postInsertPosition > 0 { seek(to: editor.postInsertPosition) }
            }
            let interval = CMTime(seconds: editor == nil ? 0.1 : 1.0 / 30.0, preferredTimescale: 600)
            timeObserver = fresh.addPeriodicTimeObserver(forInterval: interval, queue: .main) { time in
                if !isScrubbing {
                    let s = CMTimeGetSeconds(time)
                    if s.isFinite && s >= 0 {
                        MainActor.assumeIsolated { currentSec = materialPlayback?.map.original(s) ?? s }
                    }
                }
                if editor == nil, let dur = fresh.currentItem?.duration {
                    let d = CMTimeGetSeconds(dur)
                    if d.isFinite && d > 0 { durationSec = d }
                }
                isPlaying = fresh.timeControlStatus == .playing
            }
        }
        if !isPausedExternally {
            attachTaskPreview()
            if autoPlay && !sameURL { resume() }
        }
    }

    private func attachTaskPreview() {
        commands?.attach(player, url: url) { [playing = $isPlaying] value in
            playing.wrappedValue = value
        }
    }

    private func cleanupObserver() {
        if let obs = timeObserver {
            player.removeTimeObserver(obs)
            timeObserver = nil
        }
    }

    private func pause() {
        materialPlayback?.cancelResume()
        player.pause()
        isPlaying = false
    }

    private func resume() {
        guard !isPausedExternally, materialPlayback?.error.isEmpty != false,
              materialPlayback?.deferPlayIfRendering() != true else { return }
        PreviewPlayback.play(player) { [playing = $isPlaying] in
            playing.wrappedValue = false
        }
        isPlaying = true
    }

    private func togglePlay() {
        if isPlaying {
            pause()
        } else {
            if durationSec > 0 && currentSec >= durationSec - 0.15 {
                seek(to: 0)
            }
            resume()
        }
    }

    private func seek(to sec: Double) {
        let clamped = max(0, min(durationSec > 0 ? durationSec : sec, sec))
        currentSec = clamped
        let cm = CMTime(seconds: materialPlayback?.map.playback(clamped) ?? clamped, preferredTimescale: 600)
        player.seek(to: cm, toleranceBefore: .zero, toleranceAfter: .zero)
    }

    var body: some View {
        VStack(spacing: 6) {
            ZStack(alignment: .topTrailing) {
                if let placement, let inspection, let editor {
                    let active = frameEnabled && (frameRange?.contains(currentSec) ?? true)
                    PictureCanvas(video: RawAVPlayerSurface(player: player), aspect: pictureAspect,
                                  placement: placement, inspection: inspection, inspecting: inspecting,
                                  active: active, interactive: editor.postActiveTab == 0,
                                  pause: pause, togglePlay: togglePlay)
                } else {
                    RawAVPlayerSurface(player: player)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 2) {
                        if let onRequestZoom {
                            player.pause()
                            isPlaying = false
                            onRequestZoom()
                        }
                    }
                    .onTapGesture(count: 1) { togglePlay() }
                }

                if let subCfg = subtitleOverlay, subCfg.enabled {
                    BilingualSubtitleOverlay(
                        config: subCfg,
                        currentSec: currentSec,
                        durationSec: max(1.0, durationSec)
                    )
                    .frame(width: inspecting ? min(stageWidth ?? 0, (stageHeight ?? 0) * pictureAspect) : nil,
                           height: inspecting ? min(stageHeight ?? 0, (stageWidth ?? 0) / pictureAspect) : nil)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .allowsHitTesting(false)
                }

                if let onRequestZoom {
                    Button(action: {
                        player.pause()
                        isPlaying = false
                        onRequestZoom()
                    }) {
                        Image(systemName: "arrow.up.left.and.arrow.down.right")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundColor(.white)
                            .padding(6)
                            .background(Color.black.opacity(0.55))
                            .clipShape(Circle())
                    }
                    .buttonStyle(.plain)
                    .padding(8)
                    .help("放大播放（双击画面也可放大）")
                }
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
                if let editor {
                    TaskEditTimeline(vm: editor, player: player, current: currentSec, duration: durationSec,
                                     pause: pause, seek: seek)
                } else {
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
                }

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

                    if editor == nil {
                        Text("\(formatClock(currentSec)) / \(formatClock(durationSec))")
                            .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                            .foregroundColor(.secondary)
                    } else if let editor, editor.postActiveTab == 0 {
                        VideoMuteButton(library: editor.materials) { editor.postActiveTab = 3 }
                            .controlSize(.small)
                            .disabled(placement?.wrappedValue.changed == true)
                    } else {
                        Text(isPlaying ? "播放中" : "已暂停").font(.caption).foregroundStyle(.secondary)
                    }

                    if editor == nil {
                        Button {
                            isMuted.toggle()
                            player.isMuted = isMuted
                        } label: {
                            Image(systemName: isMuted ? "speaker.slash.fill" : "speaker.wave.2.fill")
                                .font(.system(size: 10.5))
                                .foregroundColor(isMuted ? .orange : .secondary)
                        }
                        .buttonStyle(.plain)
                        .help(isMuted ? "取消静音" : "静音")
                    }

                    if let onRequestZoom {
                        Button(action: {
                            player.pause()
                            isPlaying = false
                            onRequestZoom()
                        }) {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundColor(.accentColor)
                        }
                        .buttonStyle(.plain)
                        .help("大屏放大播放")
                    }
                }
            }
            .padding(.horizontal, 4)
            .frame(width: stageWidth)
        }
        .onAppear { load(url: url) }
        .onChange(of: materialPlan) { plan in
            if let editor, loadedURL == url {
                materialPlayback?.update(plan, player: player, source: url, vm: editor)
            }
        }
        .onChange(of: durationSec) { value in playhead?.duration = value }
        .onChange(of: currentSec) { value in playhead?.position = value }
        .onReceive(playhead?.seek.eraseToAnyPublisher() ?? Empty<Double, Never>().eraseToAnyPublisher()) { value in
            pause()
            seek(to: value)
        }
        .onChange(of: url) { newURL in load(url: newURL) }
        .onChange(of: isPausedExternally) { paused in
            if paused {
                commands?.detach(player)
                pause()
            } else if loadedURL == url {
                attachTaskPreview()
            }
        }
        .onDisappear {
            commands?.detach(player)
            player.pause()
            materialPlayback?.detach(player)
            cleanupObserver()
            player.replaceCurrentItem(with: nil)
            loadedURL = nil
        }
    }
}

/// Large theater sheet for 9:16 portrait & 16:9 landscape video inspection with zoom levels and QuickTime launch.
private struct ExpandedVideoPlayerSheet: View {
    let url: URL
    let title: String
    let videoParams: String
    let copyModel: String
    let isScoredVersion: Bool
    let onReveal: () -> Void
    let onEdit: (() -> Void)?
    @Environment(\.dismiss) private var dismiss

    @State private var zoomScale: CGFloat = 1.0

    var body: some View {
        let aspect = videoNaturalAspectRatio(for: url)
        let isPortrait = aspect < 0.95
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let maxSheetH = max(620, min(screenFrame.height - 80, 920))
        let maxSheetW = max(560, min(screenFrame.width - 120, 1180))
        let baseStageH: CGFloat = isPortrait
            ? min(maxSheetH - 140, 760)
            : min(maxSheetH - 170, 560)
        let baseStageW: CGFloat = min(maxSheetW - 48, baseStageH * aspect)
        let fittedH = baseStageW / aspect
        let finalStageW = min(maxSheetW - 36, baseStageW * zoomScale)
        let finalStageH = min(maxSheetH - 125, fittedH * zoomScale)

        VStack(spacing: 10) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(title)
                            .font(.headline)
                            .lineLimit(1)
                        if isScoredVersion {
                            Text("🎵配乐版")
                                .font(.caption2.bold())
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.pink.opacity(0.16))
                                .foregroundColor(.pink)
                                .clipShape(Capsule())
                        }
                    }
                    HStack(spacing: 8) {
                        if !videoParams.isEmpty {
                            Text(videoParams)
                                .font(.caption.monospacedDigit())
                                .foregroundColor(.teal)
                        }
                        if !copyModel.isEmpty {
                            Text("文案：\(copyModel)")
                                .font(.caption)
                                .foregroundColor(.purple)
                        }
                    }
                }
                Spacer()

                Picker("缩放", selection: $zoomScale) {
                    Text("标准").tag(CGFloat(1.0))
                    Text("大屏").tag(CGFloat(1.2))
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 112)
                .controlSize(.small)

                if let onEdit {
                    Button(action: onEdit) { Label("视频剪辑", systemImage: "scissors") }
                        .buttonStyle(.borderedProminent)
                        .tint(.indigo)
                        .controlSize(.small)
                }
                Button(action: { PreviewPlayback.stop(); NSWorkspace.shared.open(url) }) {
                    Label("系统播放器", systemImage: "arrow.up.forward.square")
                        .font(.caption)
                }
                .controlSize(.small)

                Button(action: onReveal) {
                    Label("Finder", systemImage: "folder")
                        .font(.caption)
                }
                .controlSize(.small)

                Button(action: { dismiss() }) {
                    Image(systemName: "xmark.circle.fill")
                        .font(.title3)
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.escape, modifiers: [])
            }
            .padding(.horizontal, 16)
            .padding(.top, 12)

            Divider()

            NativeVideoPlayer(
                url: url,
                autoPlay: true,
                stageWidth: finalStageW,
                stageHeight: finalStageH
            )
            .id("zoom-\(url.path)")
            .padding(.bottom, 12)
        }
        .frame(
            minWidth: max(540, finalStageW + 48),
            minHeight: finalStageH + 125
        )
        .background(Color(NSColor.windowBackgroundColor))
    }
}

// MARK: - Live Bilingual Subtitle Preview (Jianying 9:16 -430 / -560 Coordinates)

struct SubtitlePreviewConfig: Equatable {
    var enabled: Bool
    var zhText: String
    var zhScript: String
    var sourceScript: String
    var enText: String
    var bilingual: Bool
    var zhFontSize: Int
    var zhFontName: String = "FZLTZHK--GBK1-0"
    var enFontSize: Int
    var zhYPos: Int
    var enYPos: Int
    var maskBottom: Bool
    var zhSrtPath: String?
    var enSrtPath: String?
    var recognized: [PreviewSubtitleCue] = []
    var previewFirstCue = false
    var style = CaptionStyle()
}

struct PreviewSubtitleCue: Hashable {
    let startSec: Double
    let endSec: Double
    let zh: String
    let en: String
}

enum SubtitlePreviewEngine {
    // Apply after timing and bilingual alignment, just like MediaProcessPool.subtitle_display_text.
    static func displayText(_ raw: String) -> String {
        let chars = Array(raw)
        var result = ""
        for (i, ch) in chars.enumerated() {
            if ch.isPunctuation || ch == "~" || ch == "～" {
                let prev: Character = i > 0 ? chars[i - 1] : " "
                let next: Character = i + 1 < chars.count ? chars[i + 1] : " "
                let number = prev.isNumber && (("%％".contains(ch)) ||
                    (next.isNumber && ".,:：/-–~～".contains(ch)))
                let word = prev.isASCII && prev.isLetter && next.isASCII && next.isLetter
                if !number && !(word && "'’-".contains(ch)) {
                    if word { result.append(" ") }
                    continue
                }
            }
            result.append(ch)
        }
        return result.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n")
    }

    static func cues(for cfg: SubtitlePreviewConfig, durationSec: Double) -> [PreviewSubtitleCue] {
        let dur = max(1.5, durationSec)
        // Compare the editor's unconverted copy. Even a traditional-to-traditional
        // transform can change 着 to 著 and invalidate timing for the entire movie.
        let curFlat = normalizeForCompare(cfg.zhText)
        let timedScript = cfg.zhScript == cfg.sourceScript ? "original" : cfg.zhScript
        // Preserve the actual in/out times returned by speech recognition, including pauses.
        if !cfg.recognized.isEmpty {
            if normalizeForCompare(cfg.recognized.map(\.zh).joined()) == curFlat {
                let en = alignSecondary(count: cfg.recognized.count, lines: cfg.enText.components(separatedBy: "\n"),
                                        rawText: cfg.enText)
                return cfg.recognized.enumerated().compactMap { i, cue in
                    let end = min(durationSec, cue.endSec)
                    guard cue.startSec < end else { return nil }
                    return PreviewSubtitleCue(startSec: cue.startSec, endSec: end,
                                              zh: SubtitleScript.preview(cue.zh, script: timedScript),
                                              en: cfg.bilingual && i < en.count ? en[i] : "")
                }
            }
        }
        // 1. Prefer exact ASR-aligned .srt on disk if it still matches current textbox copy
        if let zhPath = cfg.zhSrtPath,
           let zhSrt = parseSrt(path: zhPath),
           !zhSrt.isEmpty {
            let srtFlat = normalizeForCompare(zhSrt.map(\.text).joined())
            if curFlat.isEmpty || srtFlat == curFlat {
                let enSrt = cfg.enSrtPath.flatMap { parseSrt(path: $0) } ?? []
                let enEditLines = cfg.enText
                    .split(whereSeparator: \.isNewline)
                    .map { String($0).trimmingCharacters(in: .whitespaces) }
                    .filter { !$0.isEmpty }
                let enSrtFlat = normalizeForCompare(enSrt.map(\.text).joined())
                let enCurFlat = normalizeForCompare(cfg.enText)
                let useEnSrt = !enSrt.isEmpty && (enCurFlat.isEmpty || enSrtFlat == enCurFlat)
                let alignedEn = useEnSrt
                    ? enSrt.map(\.text)
                    : alignSecondary(count: zhSrt.count, lines: enEditLines, rawText: cfg.enText)
                return zhSrt.enumerated().map { idx, item in
                    PreviewSubtitleCue(
                        startSec: item.start,
                        endSec: item.end,
                        zh: SubtitleScript.preview(item.text, script: timedScript),
                        en: cfg.bilingual && idx < alignedEn.count ? alignedEn[idx] : ""
                    )
                }
            }
        }

        // 2. Real-time segmentation + proportional timeline matching backend MediaProcessPool
        let zhChunks = segmentChinese(SubtitleScript.preview(cfg.zhText, script: timedScript))
        guard !zhChunks.isEmpty else { return [] }
        let enLines = cfg.bilingual
            ? alignSecondary(
                count: zhChunks.count,
                lines: cfg.enText
                    .split(whereSeparator: \.isNewline)
                    .map { String($0).trimmingCharacters(in: .whitespaces) }
                    .filter { !$0.isEmpty },
                rawText: cfg.enText
            )
            : []

        let speakSpan = max(1.5, dur - (dur > 5.0 ? 1.4 : 0.2))
        let weights = zhChunks.map { max(2, countWordChars($0)) }
        let totalW = Double(max(1, weights.reduce(0, +)))
        var cursor = 0.0
        var out: [PreviewSubtitleCue] = []
        for (idx, seg) in zhChunks.enumerated() {
            let segDur = speakSpan * (Double(weights[idx]) / totalW)
            let t0 = cursor
            let t1 = min(dur, cursor + max(0.35, segDur))
            cursor = t1
            out.append(
                PreviewSubtitleCue(
                    startSec: t0,
                    endSec: t1,
                    zh: seg,
                    en: cfg.bilingual && idx < enLines.count ? enLines[idx] : ""
                )
            )
        }
        return out
    }

    static func activeCue(in cues: [PreviewSubtitleCue], at sec: Double, previewFirstCue: Bool = false) -> PreviewSubtitleCue? {
        guard !cues.isEmpty else { return nil }
        if let hit = cues.first(where: { sec >= $0.startSec && sec < $0.endSec }) {
            return hit
        }
        // When parked at 0s before playback starts, show the first cue so layout is immediately visible
        if previewFirstCue && sec <= 0.15 {
            return cues.first
        }
        return nil
    }

    private static func normalizeForCompare(_ s: String) -> String {
        let allowed = CharacterSet.alphanumerics
        return s.unicodeScalars.filter { allowed.contains($0) }.map(String.init).joined().lowercased()
    }

    private static func countWordChars(_ s: String) -> Int {
        let allowed = CharacterSet.alphanumerics
        return s.unicodeScalars.filter { allowed.contains($0) }.count
    }

    private static func segmentChinese(_ raw: String) -> [String] {
        let cleaned = raw
            .replacingOccurrences(of: "[ \\t]+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return [] }
        let delims: Set<Character> = ["。", "！", "？", "?", "!", "，", ",", "；", ";"]
        var rawChunks: [String] = []
        var buf = ""
        let characters = Array(cleaned)
        for (i, ch) in characters.enumerated() {
            buf.append(ch)
            if ch == ",", i > 0, i + 1 < characters.count,
               characters[i - 1].isNumber, characters[i + 1].isNumber { continue }
            if ch.isNewline || delims.contains(ch) {
                let t = buf.trimmingCharacters(in: .whitespacesAndNewlines)
                if !t.isEmpty { rawChunks.append(t) }
                buf = ""
            }
        }
        let rem = buf.trimmingCharacters(in: .whitespacesAndNewlines)
        if !rem.isEmpty { rawChunks.append(rem) }

        let stripTrailing: Set<Character> = ["，", ",", "；", ";"]
        var chunks: [String] = []
        for var seg in rawChunks {
            while let last = seg.last, stripTrailing.contains(last) {
                seg.removeLast()
            }
            seg = seg.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !seg.isEmpty else { continue }
            if seg.count <= 16 {
                chunks.append(seg)
            } else {
                let chars = Array(seg)
                var i = 0
                while i < chars.count {
                    let end = min(chars.count, i + 13)
                    let part = String(chars[i..<end]).trimmingCharacters(in: .whitespacesAndNewlines)
                    if !part.isEmpty { chunks.append(part) }
                    i = end
                }
            }
        }
        return chunks
    }

    private static func alignSecondary(count: Int, lines: [String], rawText: String) -> [String] {
        guard count > 0 else { return [] }
        if lines.count == count { return lines }
        var clauses = lines
        if clauses.count <= 1 {
            let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return [] }
            clauses = trimmed
                .replacingOccurrences(of: "([.!?;,])\\s+", with: "$1\n", options: .regularExpression)
                .split(separator: "\n")
                .map { String($0).trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }
        }
        if clauses.isEmpty { return [] }
        if clauses.count == count { return clauses }
        if clauses.count > count {
            return (0..<count).map { idx in
                let s = Int((Double(idx * clauses.count) / Double(count)).rounded())
                let e = Int((Double((idx + 1) * clauses.count) / Double(count)).rounded())
                let lo = min(clauses.count, max(0, s))
                let hi = min(clauses.count, max(lo, e))
                return clauses[lo..<hi].joined(separator: " ")
            }
        }
        var slots = clauses
        while slots.count < count {
            guard let longestIdx = slots.indices.max(by: {
                slots[$0].split(separator: " ").count < slots[$1].split(separator: " ").count
            }) else { break }
            let words = slots[longestIdx].split(separator: " ").map(String.init)
            if words.count >= 2 {
                let mid = words.count / 2
                slots.replaceSubrange(
                    longestIdx...longestIdx,
                    with: [words[0..<mid].joined(separator: " "), words[mid..<words.count].joined(separator: " ")]
                )
            } else {
                slots.append("")
            }
        }
        return Array(slots.prefix(count))
    }

    private static func parseSrt(path: String) -> [(start: Double, end: Double, text: String)]? {
        guard let raw = try? String(contentsOfFile: path, encoding: .utf8) else { return nil }
        let normalized = raw.replacingOccurrences(of: "\r\n", with: "\n")
        let blocks = normalized.components(separatedBy: "\n\n")
        var items: [(Double, Double, String)] = []
        for block in blocks {
            let lines = block
                .split(separator: "\n")
                .map { String($0).trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }
            guard lines.count >= 3, let arrow = lines[1].range(of: "-->") else { continue }
            let left = String(lines[1][..<arrow.lowerBound]).trimmingCharacters(in: .whitespaces)
            let right = String(lines[1][arrow.upperBound...]).trimmingCharacters(in: .whitespaces)
            guard let t0 = parseSrtTimestamp(left), let t1 = parseSrtTimestamp(right) else { continue }
            let body = lines.dropFirst(2).joined(separator: "\n")
            if !body.isEmpty {
                items.append((t0, t1, body))
            }
        }
        return items
    }

    private static func parseSrtTimestamp(_ ts: String) -> Double? {
        let parts = ts.replacingOccurrences(of: ",", with: ".").split(separator: ":")
        guard parts.count == 3,
              let h = Double(parts[0]),
              let m = Double(parts[1]),
              let s = Double(parts[2]) else { return nil }
        return h * 3600 + m * 60 + s
    }
}

private struct StrokedSubtitleText: View {
    let text: String
    let font: Font
    let strokeWidth: CGFloat
    let style: CaptionStyle

    var body: some View {
        let d = strokeWidth
        ZStack {
            if d > 0 {
                ForEach(0..<8, id: \.self) { n in
                    let angle = Double(n) * Double.pi / 4
                    Text(text).font(font).foregroundStyle(style.outline)
                        .offset(x: d * cos(angle), y: d * sin(angle))
                }
            }
            Text(text).font(font).foregroundStyle(style.text)
        }
        .padding(style.opacity > 0 ? d + 2 : 0)
        .background(style.backdrop.opacity(style.opacity))
        .multilineTextAlignment(.center)
        .lineSpacing(2)
    }
}

private struct BilingualSubtitleOverlay: View {
    let config: SubtitlePreviewConfig
    let currentSec: Double
    let durationSec: Double

    var body: some View {
        let cues = SubtitlePreviewEngine.cues(for: config, durationSec: durationSec)
        let active = SubtitlePreviewEngine.activeCue(in: cues, at: currentSec, previewFirstCue: config.previewFirstCue)

        GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let scale = w / 1080.0
            let safeSide = max(12, 140.0 * scale)
            let maxTextW = max(80, w - safeSide * 2)

            let zhPx1080: CGFloat = config.zhFontSize <= 24
                ? CGFloat(config.zhFontSize) * 5.23
                : CGFloat(config.zhFontSize) * 1.78
            let enPx1080: CGFloat = config.enFontSize <= 22
                ? CGFloat(config.enFontSize) * 4.73
                : CGFloat(config.enFontSize) * 1.80
            let zhPt = max(10, zhPx1080 * scale)
            let enPt = max(8, enPx1080 * scale)

            let zhY = max(20, min(h - 20, h * (960.0 - CGFloat(config.zhYPos)) / 1920.0))
            let enY = max(20, min(h - 20, h * (960.0 - CGFloat(config.enYPos)) / 1920.0))

            let zhFont = Font.custom(config.zhFontName, fixedSize: zhPt)
            let enFont: Font = .system(size: enPt)

            ZStack {
                if config.maskBottom {
                    VStack {
                        Spacer()
                        Rectangle()
                            .fill(Color.black.opacity(0.68))
                            .frame(height: h * 0.14)
                    }
                }

                if let cue = active {
                    let zh = SubtitlePreviewEngine.displayText(cue.zh)
                    let en = SubtitlePreviewEngine.displayText(cue.en)
                    if !zh.isEmpty {
                        StrokedSubtitleText(
                            text: zh,
                            font: zhFont,
                            strokeWidth: config.style.width * scale, style: config.style
                        )
                        .frame(width: maxTextW)
                        .position(x: w / 2, y: zhY)
                    }

                    if config.bilingual && !en.isEmpty {
                        StrokedSubtitleText(
                            text: en,
                            font: enFont,
                            strokeWidth: config.style.width * scale, style: config.style
                        )
                        .frame(width: maxTextW)
                        .position(x: w / 2, y: enY)
                    }
                }
            }
        }
    }
}
