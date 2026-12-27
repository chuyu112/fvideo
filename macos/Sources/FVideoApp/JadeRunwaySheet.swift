import AppKit
import SwiftUI

private func runwayRatio(_ ratio: String) -> String {
    switch ratio {
    case "adaptive": return "自适应"
    case "1:1": return "方形 1:1"
    case "9:16", "3:4": return "竖屏 " + ratio
    case "16:9", "4:3", "21:9": return "横屏 " + ratio
    default: return ratio
    }
}

struct RunwayTimings: Decodable {
    let starts, lengths: [Double]
    let interlude: Double

    static func seconds(_ value: Double) -> String {
        let decimals = abs(value * 10 - (value * 10).rounded()) < 0.0001 ? 1 : 2
        return String(format: "%.*f 秒", decimals, value)
    }
}

enum RunwayTitleMode: String, CaseIterable {
    case model = "模型直出字幕"
    case post = "后期字幕"
    case clean = "无字"

    var summary: String {
        switch self {
        case .post: return "后期加「东方霓裳」、罗衣何飘飘、品牌印章及衣玉名"
        case .model: return "模型直出字幕，后期不再叠字"
        case .clean: return "无字版"
        }
    }

    static let warning = "模型直出的汉字可能出错，成片无法直接去字。切换模式可能需要重新付费生成。"
}

struct RunwayProject: Decodable {
    let slotTimings: RunwayTimings
    let nativeAudio: Bool
    let silentAudio: Bool
    let name, referencePath, musicPath, outputDir: String
    let order, beatFrames: [Int]
    let shots: [RunwayShot]
    let prompt, status, error, finalPath, model: String
    let titles: Bool
    let modelTitles: Bool?
    let models: [VideoModelSpec]
    let ratio, resolution: String
    let duration: Int
    let grayVideoPath: String?
    let takeCount, completedCount: Int?
    let missingFiles: [String]?
    let scoringPrompt, sourcePrompt: String?
    let pinGreen: Bool
    let styleRevision: Int
    let writer: String
    let promptRevision: Int
    let styleKeywords, styles: [String]
    let originalStyle: String?

    enum CodingKeys: String, CodingKey {
        case name, order, shots, prompt, status, error, model, titles, models, ratio, resolution, duration
        case referencePath = "reference_path", musicPath = "music_path", outputDir = "output_dir"
        case silentAudio = "silent_audio", nativeAudio = "native_audio", modelTitles = "model_titles"
        case pinGreen = "pin_green", styleRevision = "style_revision", slotTimings = "slot_timings"
        case takeCount = "take_count", completedCount = "completed_count"
        case missingFiles = "missing_files"
        case writer, promptRevision = "prompt_revision"
        case styles, styleKeywords = "style_keywords", originalStyle = "original_style"
        case scoringPrompt = "scoring_prompt", sourcePrompt = "source_prompt"
        case beatFrames = "beat_frames", finalPath = "final_path", grayVideoPath = "gray_video_path"
    }

    var spec: VideoModelSpec? { models.first { $0.id == model } }
    var platforms: [VideoModelSpec] {
        var seen: Set<String> = []
        return models.filter { seen.insert($0.platform).inserted }
    }
    var staleReference: Bool {
        // A pre-upgrade backend must not attach billable footage to a new approval.
        grayVideoPath?.isEmpty == false
    }
    var format: String { "\(duration) 秒  ·  \(runwayRatio(ratio))  ·  \(resolution)" }
    var parameters: [String: Any] {
        ["model": model, "ratio": ratio, "resolution": resolution, "duration": duration,
         "native_audio": nativeAudio, "silent_audio": silentAudio, "model_titles": modelTitles == true]
    }
    var movableCount: Int { order.count - (pinGreen ? 1 : 0) }
    var running: Bool { status == "running" }
    var existingCount: Int { takeCount ?? 1 }
    var needsRestore: Bool { missingFiles?.isEmpty == false }
    var ready: Bool { status == "ready" && !finalPath.isEmpty }
    var isOriginal: Bool { originalStyle.map { styles == [$0] } ?? false }
    var customStyles: [String] { styles.filter { $0 != originalStyle && !styleKeywords.contains($0) } }
    var styleLabel: String { isOriginal ? (originalStyle ?? "") : "款式 " + String(styleRevision + 1) }
    var ordered: [RunwayShot] { order.compactMap { id in shots.first { $0.id == id } } }
    var musicName: String {
        if silentAudio { return "静音" }
        if nativeAudio { return "模型原声" }
        return musicPath.isEmpty ? "缺少 look2 音轨" : URL(fileURLWithPath: musicPath).lastPathComponent
    }
    var canGenerate: Bool {
        !needsRestore && !prompt.isEmpty && !staleReference && ((nativeAudio || silentAudio) ? [referencePath] : [referencePath, musicPath]).allSatisfy {
            !$0.isEmpty && FileManager.default.isReadableFile(atPath: $0)
        }
    }
}

struct RunwayShot: Decodable, Identifiable {
    let id: Int
    let costume, jade, color, style: String
    let hex: String?

    // The visual swatch follows the look ID, never the shuffled slot.
    var tint: Color {
        if let hex, hex.count == 6, let rgb = UInt32(hex, radix: 16) {
            return Color(.sRGB, red: Double(rgb >> 16) / 255,
                         green: Double(rgb >> 8 & 255) / 255, blue: Double(rgb & 255) / 255)
        }
        switch id {
        case 1: return Color(.sRGB, red: 128 / 255, green: 201 / 255, blue: 174 / 255)
        case 2: return Color(red: 0.82, green: 0.12, blue: 0.15)
        case 3: return Color(red: 0.94, green: 0.97, blue: 1)
        case 4: return Color(red: 0.13, green: 0.13, blue: 0.15)
        case 5: return Color(red: 0.65, green: 0.46, blue: 0.83)
        case 6: return Color(.sRGB, red: 121 / 255, green: 178 / 255, blue: 202 / 255)
        case 7: return Color(red: 0.98, green: 0.72, blue: 0.15)
        case 8: return Color(red: 0.02, green: 0.53, blue: 0.31)
        default: return .gray
        }
    }
}

// Keep the approved color order and model independent of any later refresh.
struct RunwayApproval: Identifiable {
    let id = UUID()
    let slot: Int
    let project: RunwayProject
    let titleMode: RunwayTitleMode
    let count: Int

    var localExport: Bool {
        project.ready && project.modelTitles != true && project.titles != (titleMode == .post)
    }

    var extendFrom: Int {
        guard let existing = project.takeCount, project.running || project.ready,
              !localExport, count > existing else { return 0 }
        return existing
    }

    var newCount: Int {
        project.status == "failed" ? max(0, count - (project.completedCount ?? 0)) : count - extendFrom
    }

    var payload: [String: Any] {
        var payload = project.parameters
        payload["order"] = project.order
        payload["style_revision"] = project.styleRevision
        payload["prompt_revision"] = project.promptRevision
        payload["titles"] = titleMode == .post
        if count > 1 { payload["count"] = count }
        if extendFrom > 0 { payload["extend_from"] = extendFrom }
        payload["confirmed"] = true
        return payload
    }
}

private struct RunwayStyle: Codable, Identifiable {
    var id = UUID()
    var name = ""
    var detail = ""
    var keyword: String { detail.isEmpty ? name : "\(name)：\(detail)" }
}

private struct RunwayStyleEditor: View {
    let library: [RunwayStyle]
    @State var style: RunwayStyle
    let save: (RunwayStyle, Bool) -> Void
    @Environment(\.dismiss) private var dismiss

    private var cleaned: RunwayStyle {
        RunwayStyle(id: style.id, name: style.name.trimmingCharacters(in: .whitespacesAndNewlines),
                     detail: style.detail.split(whereSeparator: { $0.isNewline }).joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines))
    }

    private var warning: String? {
        if library.contains(where: { $0.id != style.id && $0.name == cleaned.name }) { return "此名称已保存，请换个名字。" }
        if cleaned.keyword.unicodeScalars.count > 120 { return "名称和描述合计最多 120 字。" }
        if !cleaned.name.isEmpty && (cleaned.name.rangeOfCharacter(from: .alphanumerics) == nil ||
            cleaned.keyword.rangeOfCharacter(from: CharacterSet(charactersIn: "@{}【】|").union(.controlCharacters)) != nil) {
            return "名称须含文字或数字，移除换行、@、{}、【】 和 |。"
        }
        return nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(library.contains { $0.id == style.id } ? "编辑风格" : "新建风格").font(.title2.bold())
            Text("风格名称").fontWeight(.medium)
            TextField("为这套服装风格命名", text: $style.name).textFieldStyle(.roundedBorder)
            Text("风格描述（选填）").fontWeight(.medium)
            TextField("可描述服装剪裁、面料、配饰或时代特征", text: $style.detail, axis: .vertical)
                .lineLimit(3...6).textFieldStyle(.roundedBorder)
            HStack {
                if let warning { Text(warning).foregroundStyle(.red) }
                else { Text("保存到本机的「我的风格」").foregroundStyle(.secondary) }
                Spacer()
                Text("\(cleaned.keyword.unicodeScalars.count)/120").monospacedDigit()
            }.font(.callout)
            HStack {
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Group {
                    Button("仅保存") { save(cleaned, false) }
                    Button("保存并选用") { save(cleaned, true) }.keyboardShortcut(.defaultAction)
                }.disabled(cleaned.name.isEmpty || warning != nil)
            }
        }.frame(width: 432).padding(22)
    }
}

private struct RunwayColorDraft: Identifiable {
    let id = UUID()
    var shot: RunwayShot?
    var pin = false
}

private struct RunwayColorEditor: View {
    let project: RunwayProject
    let draft: RunwayColorDraft
    let apply: (String, String, String, Int?) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var jade = ""
    @State private var costume = ""
    @State private var color = ""
    @State private var replacement: Int?

    private var name: String { (draft.shot?.jade ?? jade).trimmingCharacters(in: .whitespacesAndNewlines) }
    private var outfit: String { costume.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var description: String { color.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var existing: RunwayShot? { project.shots.first { $0.jade == name } }
    private var full: Bool { project.order.count == 8 }
    private var warning: String? {
        if let existing {
            if project.order.contains(existing.id) { return "当前已选中这个颜色。" }
            if !outfit.isEmpty || !description.isEmpty { return "已有同名颜色，可清空衣名和描述直接选用，或换个玉名。" }
        }
        if !name.isEmpty && !Self.valid(name, max: 5) { return "玉名请填写一至五个汉字。" }
        if !outfit.isEmpty && !Self.valid(outfit, max: 3) { return "衣名请填写一至三个汉字。" }
        if description.count > 32 { return "玉色描述最多 32 字。" }
        if !description.unicodeScalars.allSatisfy({ (0x4E00...0x9FFF).contains($0.value)
            || "，、, ".unicodeScalars.contains($0) }) { return "请用汉字描述玉色，可用逗号、顿号分隔。" }
        return nil
    }

    private static func valid(_ value: String, max: Int) -> Bool {
        (1...max).contains(value.count) && value.unicodeScalars.allSatisfy { (0x4E00...0x9FFF).contains($0.value) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(draft.shot == nil ? "临时加色" : "选用\(name)").font(.title2.bold())
            if draft.shot == nil {
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 10) {
                    GridRow { Text("玉名"); TextField("只填玉名即可，最多 5 字", text: $jade) }
                    GridRow { Text("衣名"); TextField("选填，1–3 字", text: $costume) }
                    GridRow { Text("玉色描述"); TextField("选填，最多 32 字", text: $color) }
                }
                .textFieldStyle(.roundedBorder)
                if let warning { Text(warning).foregroundStyle(.red) }
                else if let existing {
                    Text("色库已有 \(existing.costume) × \(existing.jade)，将直接选用。").foregroundStyle(.secondary)
                }
            }
            if full {
                Picker("替换哪一套", selection: $replacement) {
                    Text("请选择").tag(nil as Int?)
                    ForEach(project.ordered.filter { !project.pinGreen || $0.id != 8 }) { shot in
                        Text("\(shot.costume) × \(shot.jade)").tag(Optional(shot.id))
                    }
                }
                Text("原色仍保留在色库中。" + (project.pinGreen ? "帝王绿已锁定压轴。" : ""))
                    .font(.callout).foregroundStyle(.secondary)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button(existing == nil ? "添加并选用" : "确认选用") {
                    apply(name, outfit, description, replacement)
                }.keyboardShortcut(.defaultAction)
                    .disabled(name.isEmpty || warning != nil || (full && replacement == nil))
            }
        }
        .padding(22)
        .frame(width: 406)
    }
}

@MainActor
struct JadeRunwaySheet: View {
    @ObservedObject var vm: AppViewModel
    @StateObject private var board: RunwayBoard
    @AppStorage("fvideo.runway.slots.v1") private var savedCount = 1
    @State private var selected = 1
    @State private var review: RunwayReview?

    init(vm: AppViewModel) {
        self.vm = vm
        _board = StateObject(wrappedValue: RunwayBoard(vm: vm))
    }

    private var count: Int { min(board.slots.count, max(1, savedCount)) }
    private var visible: [RunwaySlot] { Array(board.slots.prefix(count)) }
    private var editing: Bool { visible.contains { $0.busy } }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Picker("独立款式", selection: Binding(get: { count }, set: { value in
                    guard !visible.dropFirst(value).contains(where: { $0.busy || $0.project?.running == true }) else { return }
                    let old = count
                    savedCount = value
                    selected = value > old ? old + 1 : min(selected, value)
                })) {
                    ForEach(1...board.slots.count, id: \.self) { n in
                        Text("\(n) 组").tag(n)
                            .disabled(visible.dropFirst(n).contains { $0.busy || $0.project?.running == true })
                    }
                }
                .fixedSize()
                .help("每组独立设置款式、配色、出场顺序、模型和同款条数。减少组数会隐藏后面的草稿。")
                ForEach(visible) { slot in
                    tab(slot).task(id: slot.refreshID) { await slot.refresh() }
                }
                if count == 1 {
                    Button { savedCount = 2; selected = 2 } label: { Label("加一组", systemImage: "plus") }
                    Text("可单独选款，支持并行生成").font(.callout).foregroundStyle(.secondary)
                    Spacer()
                } else {
                    Button { review = RunwayReview(slots: visible) } label: {
                        Label("并行生成…", systemImage: "play.rectangle.on.rectangle")
                    }
                    .buttonStyle(.borderedProminent)
                    .fixedSize()
                    .help("核对每组的款式、提示词和费用，勾选后一起提交")
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 8)
            .background(.secondary.opacity(0.04))
            Divider()
            RunwaySlotEditor(vm: vm, slot: board.slots[selected - 1], canDismiss: !editing)
                .id(selected)
        }
        .frame(width: 946, height: min(718, (NSScreen.main?.visibleFrame.height ?? 780) - 68))
        .interactiveDismissDisabled(editing)
        .onDisappear { board.slots.forEach { $0.cancelPending() } }
        .sheet(item: $review) { snapshot in
            RunwayConfirmation(board: board, vm: vm, review: snapshot)
        }
    }

    private func tab(_ slot: RunwaySlot) -> some View {
        let active = selected == slot.id
        let project = slot.project
        let label = project?.shortStyle ?? "载入"
        let state = slot.batchIssue ?? "待生成"
        return Button { selected = slot.id } label: {
            HStack(spacing: 4) {
                Text("#\(slot.id)").monospacedDigit().bold()
                Text(label).lineLimit(1)
                if slot.busy || project?.running == true {
                    ProgressView().controlSize(.mini)
                } else if project?.ready == true {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                } else if slot.batchIssue != nil && (project != nil || !slot.problem.isEmpty) {
                    Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
                }
            }
            .font(.callout)
            .padding(.horizontal, 6)
            .frame(maxWidth: count == 1 ? 160 : .infinity, minHeight: 28)
            .background(active ? Color.accentColor.opacity(0.13) : .clear, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(active ? Color.accentColor : .secondary.opacity(0.2)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("第 \(slot.id) 组 · \(label) · \(state)")
        .accessibilityAddTraits(active ? .isSelected : [])
        .help("第 \(slot.id) 组 · \(project?.styles.joined(separator: "、") ?? label) · \(state)")
    }
}

private struct RunwayReview: Identifiable {
    struct Row: Identifiable {
        let id: Int
        let job: RunwayApproval?
        let reason: String?
    }
    let id = UUID()
    let rows: [Row]

    @MainActor init(slots: [RunwaySlot]) {
        rows = slots.map { slot in
            let reason = slot.batchIssue
            let job = slot.project.map { slot.plan($0) }
            return Row(id: slot.id, job: job, reason: reason)
        }
    }
}

@MainActor
private struct RunwayConfirmation: View {
    @ObservedObject var board: RunwayBoard
    @ObservedObject var vm: AppViewModel
    let review: RunwayReview
    @Environment(\.dismiss) private var dismiss
    @State private var included: Set<Int>

    init(board: RunwayBoard, vm: AppViewModel, review: RunwayReview) {
        self.board = board
        self.vm = vm
        self.review = review
        _included = State(initialValue: Set(review.rows.filter { $0.reason == nil }.map(\.id)))
    }

    var body: some View {
        let jobs = review.rows.filter { included.contains($0.id) }.compactMap(\.job)
        let total = jobs.reduce(0) { $0 + $1.newCount }
        let issue = board.issue(for: jobs)
        VStack(alignment: .leading, spacing: 12) {
            Text("确认并行生成").font(.title2.bold())
            Text("只提交已勾选的组，按平台并发上限分批运行。命中缓存会复用，费用以各平台结算为准。")
                .font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(review.rows) { row in
                        if let reason = row.reason {
                            Text("第 \(row.id) 组 · \(reason) · 本次不提交")
                                .font(.callout).foregroundStyle(.secondary)
                        } else if let job = row.job {
                            card(job)
                        }
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(2)
            }
            Divider()
            if let issue { Text(issue).foregroundStyle(.orange).font(.callout) }
            HStack {
                Text("已选 \(jobs.count) 组 · \(total) 条 · 共 \(jobs.reduce(0) { $0 + $1.project.duration * $1.newCount }) 秒")
                Spacer()
                Button("返回调整") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("确认付费生成 \(total) 条") {
                    if board.submit(jobs) { dismiss() }
                }.buttonStyle(.borderedProminent).disabled(issue != nil)
            }
        }
        .padding(18)
        .frame(width: 720, height: min(616, (NSScreen.main?.visibleFrame.height ?? 760) - 98))
    }

    private func card(_ job: RunwayApproval) -> some View {
        let project = job.project
        return VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: Binding(get: { included.contains(job.slot) }, set: { checked in
                if checked { included.insert(job.slot) } else { included.remove(job.slot) }
            })) {
                Text("第 \(job.slot) 组 · \(job.newCount) 条 · \(project.styles.joined(separator: "、"))").font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .toggleStyle(.checkbox)
            Text("\(project.spec?.platformLabel ?? "") · \(project.spec?.name ?? project.model) · \(project.format)")
            Text(project.ordered.map(\.jade).joined(separator: " → "))
            Text("\(project.musicName) · \(job.titleMode.rawValue)").foregroundStyle(.secondary)
            if job.titleMode == .model || board.slots[job.slot - 1].switchedFromModelTitles {
                Text(RunwayTitleMode.warning).foregroundStyle(.orange)
            }
            Text(vm.runwayEstimate(project, count: job.newCount)).fontWeight(.semibold)
            PricingNotice(text: vm.libtvPricing?.notice(modelId: project.model, resolution: project.resolution))
            DisclosureGroup("核对整片提示词") {
                Text(project.prompt).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true).padding(.top, 4)
            }
        }
        .font(.callout)
        .frame(maxWidth: .infinity, alignment: .leading).padding(12)
        .background(.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))
    }
}

@MainActor
private struct RunwaySlotEditor: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject var slot: RunwaySlot
    @Environment(\.dismiss) private var dismiss
    let canDismiss: Bool
    private var project: RunwayProject? { slot.project }
    @State private var dropTarget: Int?
    @State private var dragToken = UUID().uuidString
    @State private var colorDraft: RunwayColorDraft?
    @AppStorage("fvideo.runway.customStyles.v1") private var libraryData = Data()
    @State private var styleDraft: RunwayStyle?
    @State private var deletingStyle: RunwayStyle?
    @State private var scoringSession: AppViewModel?
    @State private var showScoring = false

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if !slot.problem.isEmpty {
                HStack {
                    Image(systemName: "exclamationmark.triangle")
                    Text(slot.problem).lineLimit(3).textSelection(.enabled).help(slot.problem)
                    Spacer()
                    Button("刷新状态") { slot.refreshID += 1 }.disabled(!slot.activity.isEmpty)
                }
                .foregroundStyle(.red).padding(10)
            }
            if let project, let spec = project.spec {
                settings(project, spec)
                Divider()
                HStack(spacing: 0) {
                    palette(project)
                    Divider()
                    detail(project)
                }
                Divider()
                controls(project)
            } else {
                Spacer()
                if slot.problem.isEmpty { ProgressView("正在载入八套造型…") }
                Spacer()
            }
        }
        .sheet(item: $styleDraft) { draft in
            RunwayStyleEditor(library: library, style: draft) { item, use in
                var next = library
                if let i = next.firstIndex(where: { $0.id == item.id }) { next[i] = item }
                else { next.append(item) }
                saveLibrary(next)
                styleDraft = nil
                if use, let project { useStyle(item, in: project) }
            }
        }
        .alert("删除已保存的风格？", isPresented: Binding(get: { deletingStyle != nil },
                                                 set: { if !$0 { deletingStyle = nil } }), presenting: deletingStyle) { item in
            Button("取消", role: .cancel) {}
            Button("删除", role: .destructive) { saveLibrary(library.filter { $0.id != item.id }) }
        } message: { item in
            Text("仅从本机移除「\(item.name)」，保留当前稿件。")
        }
        .sheet(item: $colorDraft) { draft in
            if let project {
                RunwayColorEditor(project: project, draft: draft) { jade, costume, color, replaced in
                    colorDraft = nil
                    applyColor(project, jade, costume, color, replaced, pin: draft.pin)
                }
            }
        }
        .sheet(item: $slot.approval) { job in approvalCard(job) }
        .sheet(isPresented: $showScoring) {
            if let scoringSession { SeedScoringPluginView(vm: scoringSession) }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Text("TVC · #\(slot.id)").font(.headline).foregroundStyle(.teal)
            Text(project?.name ?? "新中式高定汉服珠宝翡翠走秀").font(.title3.weight(.semibold))
            if let project {
                Text(project.format).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if !slot.activity.isEmpty {
                ProgressView().controlSize(.small)
                Text(slot.activity)
            }
            if let path = project?.outputDir, !path.isEmpty {
                Button("输出目录") { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
                    .help(path)
            }
            Button {
                slot.refreshID += 1
                if project?.spec?.platform == "libtv" && !vm.refreshingLibTVPricing {
                    vm.refreshLibTVPricing(force: true)
                }
            } label: { Label("刷新", systemImage: "arrow.clockwise") }
            Button("完成") { dismiss() }.keyboardShortcut(.cancelAction).disabled(!canDismiss)
        }
        .disabled(!slot.activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 11)
    }

    private func settings(_ project: RunwayProject, _ spec: VideoModelSpec) -> some View {
        HStack(spacing: 12) {
            modelSettings(project, spec).disabled(project.running)
            VStack(alignment: .leading, spacing: 5) {
                Text("同款条数")
                Picker("同款条数", selection: $slot.takeCount) {
                    ForEach((project.running ? project.existingCount : 1)...10, id: \.self) { count in
                        Text("\(count) 条").tag(count)
                    }
                }
                .disabled(project.takeCount == nil || slot.plan(project).localExport ||
                          project.status == "disconnected" || project.status == "failed")
                .help("同组各条用同一份提示词独立生成。调高条数可追加，切换后期字幕时保留原条数。")
            }
            .frame(width: 80)
        }
        .font(.callout)
        .labelsHidden()
        .disabled(!slot.activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.secondary.opacity(0.03))
    }

    private func modelSettings(_ project: RunwayProject, _ spec: VideoModelSpec) -> some View {
        Group {
            VStack(alignment: .leading, spacing: 5) {
                Text("平台")
                Picker("平台", selection: Binding(get: { spec.platform }, set: { platform in
                    let options = project.models.filter { $0.platform == platform }
                    if let model = options.first(where: { $0.id == VideoModelSpec.defaultLibTV.id })
                        ?? options.first(where: { $0.name == spec.name }) ?? options.first {
                        change(project, "model", model.id)
                    }
                })) {
                    ForEach(project.platforms) { option in
                        Text(option.platform == "dreamina" ? "即梦" : option.platformLabel).tag(option.platform)
                    }
                }
                .pickerStyle(.segmented)
            }
            .frame(width: 190)
            VStack(alignment: .leading, spacing: 5) {
                Text("视频模型")
                Picker("视频模型", selection: setting(project, "model", project.model)) {
                    ForEach(project.models.filter { $0.platform == spec.platform }) { candidate in
                        Text(candidate.name).tag(candidate.id)
                    }
                }
            }
            VStack(alignment: .leading, spacing: 5) {
                Text("画幅")
                Picker("画幅", selection: setting(project, "ratio", project.ratio)) {
                    ForEach(spec.ratios, id: \.self) { ratio in Text(runwayRatio(ratio)).tag(ratio) }
                }
            }
            .frame(width: 133)
            VStack(alignment: .leading, spacing: 5) {
                Text("分辨率")
                Picker("分辨率", selection: setting(project, "resolution", project.resolution)) {
                    ForEach(spec.resolutions, id: \.self) { value in Text(value).tag(value) }
                }
            }
            .frame(width: 102)
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 7) {
                    Text("时长")
                    Text("\(spec.minDuration)–\(spec.maxDuration) 秒")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Picker("时长", selection: setting(project, "duration", project.duration)) {
                    ForEach(spec.minDuration...spec.maxDuration, id: \.self) { value in
                        Text("\(value) 秒").tag(value)
                    }
                }
            }
            .frame(width: 117)
        }
    }

    private func setting<Value: Hashable>(_ project: RunwayProject, _ key: String, _ value: Value) -> Binding<Value> {
        Binding(get: { value }, set: { next in
            if next != value { change(project, key, next) }
        })
    }

    private func change(_ project: RunwayProject, _ key: String, _ value: Any) {
        var fields = project.parameters
        fields[key] = value
        slot.submit("/settings", fields)
    }

    private func applyColor(_ snapshot: RunwayProject, _ jade: String, _ costume: String, _ color: String,
                            _ replaced: Int?, pin: Bool) {
        guard snapshot.promptRevision == project?.promptRevision, snapshot.order == project?.order else {
            slot.problem = "颜色已更新，请刷新后重新选择。"
            return
        }
        if let shot = snapshot.shots.first(where: { $0.jade == jade }) {
            var ids = snapshot.order
            if let replaced, let index = ids.firstIndex(of: replaced) {
                ids[index] = shot.id
            } else if ids.count < 8 {
                ids.append(shot.id)
            } else { return }
            slot.submit("/order", ["order": ids, "shuffle": false, "pin_green": pin || snapshot.pinGreen])
        } else {
            var fields: [String: Any] = ["jade": jade, "costume": costume, "color": color,
                                         "prompt_revision": snapshot.promptRevision]
            if let replaced { fields["replace_id"] = replaced }
            slot.submit("/color", fields)
        }
    }

    private func palette(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text("选色 \(project.order.count)/8").font(.headline)
                Spacer()
                Button("原八色") { shuffle(Array(1...8)) }
                    .disabled(Set(project.order) == Set(1...8))
                    .help("选回原版八色，保留色库")
                Button { colorDraft = RunwayColorDraft() } label: { Label("加色", systemImage: "plus") }
                    .help("临时加色，只填玉名即可")
            }
            .controlSize(.small)
            .padding(.horizontal, 10).padding(.top, 14)
            ScrollView {
                VStack(spacing: 3) {
                    ForEach(project.shots) { shot in
                        let selected = project.order.contains(shot.id)
                        let last = selected && project.order.count == 1
                        let pinned = project.pinGreen && shot.id == 8
                        Toggle(isOn: Binding(get: { selected }, set: { include in
                            guard !last, !pinned else { return }
                            if include && project.order.count == 8 {
                                colorDraft = RunwayColorDraft(shot: shot)
                                return
                            }
                            let ids = project.order.filter { $0 != shot.id }
                            shuffle(include ? ids + [shot.id] : ids)
                        })) {
                            HStack(spacing: 11) {
                                Circle().fill(shot.tint).frame(width: 22, height: 22)
                                    .overlay(Circle().stroke(.primary.opacity(0.13)))
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("\(shot.costume) × \(shot.jade)").fontWeight(.medium).lineLimit(1).minimumScaleFactor(0.85)
                                    Text(shot.color).foregroundStyle(.secondary).font(.caption).lineLimit(1).help(shot.color)
                                }
                                Spacer()
                            }
                            .contentShape(Rectangle())
                        }
                        .toggleStyle(.checkbox)
                        .disabled(pinned)
                        .allowsHitTesting(!last && !pinned)
                        .padding(.horizontal, 9).frame(height: 48)
                        .background(selected ? Color.teal.opacity(0.08) : .clear,
                                    in: RoundedRectangle(cornerRadius: 7))
                        .help(pinned ? "关闭帝王绿压轴后可取消" : last ? "至少保留一种颜色" : "勾选或取消后自动随机排列")
                    }
                }
                .padding(8)
            }
        }
        .frame(width: 218)
        .background(.secondary.opacity(0.035))
        .disabled(project.running || !slot.activity.isEmpty)
    }

    private var library: [RunwayStyle] {
        (try? JSONDecoder().decode([RunwayStyle].self, from: libraryData)) ?? []
    }

    private func saveLibrary(_ items: [RunwayStyle]) {
        do { libraryData = try JSONEncoder().encode(items) }
        catch { slot.styleProblem = "本机风格保存失败，\(error.localizedDescription)" }
    }

    private func useStyle(_ item: RunwayStyle, in snapshot: RunwayProject) {
        if snapshot.styles.map(\.precomposedStringWithCompatibilityMapping) == [item.keyword.precomposedStringWithCompatibilityMapping] {
            slot.keywords = ""
            slot.styleProblem = ""
        } else {
            changeStyle(snapshot, styles: [item.keyword], clearKeywords: true)
        }
    }

    private func libraryMenu(_ project: RunwayProject) -> some View {
        Menu("我的风格") {
            ForEach(library) { item in
                Button(item.name) { useStyle(item, in: project) }
            }
            if !library.isEmpty {
                Divider()
                Menu("编辑风格") {
                    ForEach(library) { item in Button(item.name) { styleDraft = item } }
                }
                Menu("删除风格") {
                    ForEach(library) { item in Button(item.name) { deletingStyle = item } }
                }
            }
            Button("新建风格…") { styleDraft = RunwayStyle() }
        }.fixedSize()
    }

    private func stylePicker(_ project: RunwayProject) -> some View {
        let active = project.styles.joined(separator: "、")
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 7) {
                Text("服装风格").font(.headline)
                Button { styleDraft = RunwayStyle(name: slot.keywords) } label: {
                    Image(systemName: "plus").fontWeight(.bold).foregroundStyle(.white)
                        .frame(width: 29, height: 24)
                        .background(Color(red: 0, green: 0.50, blue: 0.53), in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("新建风格").help("保存自定义风格，之后可以重复选用")
                TextField("自由描述风格，按回车应用", text: $slot.keywords)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { addKeywords(project, alone: true) }
                    .onChange(of: slot.keywords) { _ in slot.styleProblem = "" }
                Button("应用") { addKeywords(project, alone: true) }
                    .disabled(!slot.hasKeywords)
                    .help("只用这次输入的风格，每项最长 120 字")
                Button("混搭") { addKeywords(project, alone: false) }
                    .disabled(project.isOriginal || !slot.hasKeywords)
                    .help("将输入内容加入当前组合")
                libraryMenu(project)
                Menu("预设") {
                    if let original = project.originalStyle {
                        Button(original) { changeStyle(project, styles: [original], clearKeywords: true) }
                        Divider()
                    }
                    ForEach(project.styleKeywords, id: \.self) { name in
                        Button(name) { changeStyle(project, styles: [name], clearKeywords: true) }
                    }
                    Divider()
                    Menu("混搭模板") {
                        ForEach(project.styleKeywords, id: \.self) { name in
                            Toggle(name, isOn: Binding(get: { project.styles.contains(name) }, set: { include in
                                if include {
                                    changeStyle(project, styles: project.isOriginal ? [name] : project.styles + [name])
                                } else { removeKeywords(project, [name]) }
                            })).disabled(project.styles == [name])
                        }
                        Button("全选混搭") { changeStyle(project, styles: project.styleKeywords + project.customStyles) }
                    }
                }.fixedSize()
            }
            HStack(spacing: 6) {
                ForEach(["复古", "新潮", "新生代"], id: \.self) { style in
                    Button(style) {
                        changeStyle(project, styles: [style], clearKeywords: true)
                    }
                    .disabled(project.styles == [style])
                    .help("将第 \(slot.id) 组设为\(style)风格")
                }
                Divider().frame(height: 14)
                Text("当前").foregroundStyle(.secondary)
                Text(active).lineLimit(1).truncationMode(.tail).help(active)
                Spacer(minLength: 6)
                if !project.isOriginal {
                    Button("带入修改") { slot.keywords = active }.disabled(slot.hasKeywords)
                    if project.styles.count > 1 {
                        Menu("移除") {
                            ForEach(project.styles, id: \.self) { name in
                                Button(name) { removeKeywords(project, [name]) }
                            }
                        }.fixedSize()
                    }
                }
            }.font(.callout).controlSize(.small)
            if !slot.styleProblem.isEmpty { Text(slot.styleProblem).font(.caption).foregroundStyle(.red) }
        }
        .disabled(project.running || !slot.activity.isEmpty || !slot.problem.isEmpty)
    }

    private func addKeywords(_ project: RunwayProject, alone: Bool) {
        let separators = CharacterSet(charactersIn: ",，、;；").union(.newlines)
        let words = slot.keywords.precomposedStringWithCompatibilityMapping.components(separatedBy: separators)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        guard !words.isEmpty else { slot.styleProblem = "请输入服装关键词。"; return }
        guard words.allSatisfy({ $0.unicodeScalars.count <= 120 }) else {
            slot.styleProblem = "每个关键词最多 120 字，请用逗号或顿号分开。"
            return
        }
        let blocked = CharacterSet(charactersIn: "@{}【】|").union(.controlCharacters)
        guard words.allSatisfy({ $0.rangeOfCharacter(from: .alphanumerics) != nil &&
            $0.rangeOfCharacter(from: blocked) == nil }) else {
            slot.styleProblem = "请使用文字或数字，移除 @、{}、【】 和 | 等符号。"
            return
        }
        if let original = project.originalStyle, words.contains(original) {
            guard Set(words) == [original] else { slot.styleProblem = "原版汉服单独使用，请移除其他关键词。"; return }
            if project.isOriginal { slot.keywords = "" } else {
                changeStyle(project, styles: [original], clearKeywords: true)
            }
            return
        }
        var next = alone || project.isOriginal ? [] : project.styles
        for word in words where !next.contains(word) { next.append(word) }
        guard Set(next) != Set(project.styles) else { slot.keywords = ""; slot.styleProblem = ""; return }
        changeStyle(project, styles: next, clearKeywords: true)
    }

    private func removeKeywords(_ project: RunwayProject, _ removed: [String]) {
        let next = project.styles.filter { !removed.contains($0) }
        changeStyle(project, styles: next.isEmpty ? project.styleKeywords : next)
    }

    private func writerControls(_ snapshot: RunwayProject) -> some View {
        let missing = !slot.writer.isEmpty && !slot.writers.contains { $0.id == slot.writer }
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text("提示词模型")
                Picker("提示词模型", selection: Binding(get: { slot.writer }, set: { next in
                    guard next != slot.writer else { return }
                    slot.cancelPending()
                    slot.writer = next
                    slot.writeProblem = ""
                    if next.isEmpty && !snapshot.writer.isEmpty { slot.write(snapshot) }
                })) {
                    Text("原始模板").tag("")
                    ForEach(slot.writers) { model in Text(model.displayName).tag(model.id) }
                    if missing { Text("当前型号不可用").tag(slot.writer) }
                }
                .labelsHidden().pickerStyle(.menu)
                Button(slot.writeProblem.isEmpty ? (slot.writer == snapshot.writer && !slot.writer.isEmpty ? "重新撰写" : "撰写提示词") : "重试写稿") {
                    slot.write(snapshot)
                }
                .disabled(missing || slot.hasKeywords || (slot.writer.isEmpty && snapshot.writer.isEmpty))
                .help("只撰写整片提示词，不提交视频生成")
            }
            .disabled(snapshot.running || !slot.activity.isEmpty || snapshot.status == "disconnected")
            if !slot.writeProblem.isEmpty {
                Text(slot.writeProblem).foregroundStyle(.red).lineLimit(2).textSelection(.enabled).help(slot.writeProblem)
            } else if slot.hasKeywords {
                Text("请先应用输入的风格，或清空输入框。").foregroundStyle(.orange)
            } else if !slot.writer.isEmpty {
                Text(slot.pendingWrite != nil ? "组合已更新，即将撰写…" :
                    snapshot.writer != slot.writer ? "点击撰写后核对新稿。换色或换款会自动写稿。" : "换色或换款自动写稿，拖动排序沿用当前稿件。")
                    .foregroundStyle(.secondary)
            }
        }.font(.callout)
    }

    private func detail(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("出场顺序").font(.headline)
                Text("拖拽排序 · 中场三格另计 " + RunwayTimings.seconds(project.slotTimings.interlude)).font(.callout).foregroundStyle(.secondary)
                Spacer()
                Toggle("帝王绿压轴", isOn: Binding(get: { project.pinGreen }, set: { pin in
                    if pin && project.order.count == 8 && !project.order.contains(8) {
                        colorDraft = RunwayColorDraft(shot: project.shots.first { $0.id == 8 }, pin: true)
                        return
                    }
                    slot.submit("/order", ["order": project.order, "shuffle": false, "pin_green": pin])
                }))
                .help("开启后自动选中帝王绿，并锁在最后一位")
                .disabled(project.running || !slot.activity.isEmpty)
                Button { shuffle(project.order) } label: { Label("重新随机", systemImage: "shuffle") }
                    .disabled(project.movableCount < 2 || project.running || !slot.activity.isEmpty)
            }
            HStack(spacing: 6) {
                ForEach(Array(project.ordered.enumerated()), id: \.element.id) { index, shot in
                    orderCard(project, shot, index)
                }
            }
            stylePicker(project)
            Divider()
            HStack(alignment: .top, spacing: 18) {
                ScrollView {
                    assetPanel(project)
                }
                .frame(width: 204)
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("整片提示词").font(.headline)
                        Text(project.styleLabel).font(.callout).foregroundStyle(.secondary)
                        Spacer()
                        Button("换款式") { changeStyle(project) }
                            .disabled(project.isOriginal || project.running || !slot.activity.isEmpty || !slot.problem.isEmpty)
                            .help(project.isOriginal ? "原版汉服固定造型，选择其他模板后可换款。" : "只更新服装设计，保留衣色、四件翡翠的玉色和出场顺序，不提交视频生成。")
                        Button(slot.copied ? "已复制" : "复制提示词") {
                            NSPasteboard.general.clearContents()
                            slot.copied = NSPasteboard.general.setString(project.prompt, forType: .string)
                        }.disabled(!slot.currentDraft(project) || !slot.activity.isEmpty)
                    }
                    writerControls(project)
                    prompt(project)
                }
            }
            if !project.error.isEmpty {
                Text(project.error).foregroundStyle(.red).lineLimit(3).textSelection(.enabled).help(project.error)
            } else if project.staleReference && !project.running && project.status != "disconnected" {
                Text("后台仍在附加旧活动参考片，请更新并重启 FVideo 后再提交。").foregroundStyle(.red)
            } else if project.status == "disconnected" {
                Text("连接中断，已保留原任务。恢复连接后可继续查询和下载。").foregroundStyle(.secondary)
            } else if !project.canGenerate && !project.running {
                Text("请检查人物基准、音频选项和提示词是否齐全。").foregroundStyle(.red)
            }
        }
        .padding(16)
    }

    @ViewBuilder
    private func orderCard(_ project: RunwayProject, _ shot: RunwayShot, _ index: Int) -> some View {
        let pinned = project.pinGreen && shot.id == 8
        let length = RunwayTimings.seconds(project.slotTimings.lengths[index])
        let start = RunwayTimings.seconds(project.slotTimings.starts[index])
        let timing = "入场 " + start + " · 展示 " + length
        let wrapStyles = project.ordered.contains { $0.style.count > (project.order.count >= 6 ? 6 : 10) }
        let style = wrapStyles ? shot.style.replacingOccurrences(of: "×", with: "\n×") : shot.style
        let card = VStack(spacing: 3) {
            Capsule().fill(shot.tint).frame(height: 5)
                .overlay(Capsule().stroke(.primary.opacity(0.12)))
            HStack(spacing: 3) {
                if pinned { Image(systemName: "lock.fill").font(.caption2).foregroundStyle(.secondary) }
                Text(shot.jade).fontWeight(.medium).lineLimit(1).minimumScaleFactor(0.78)
            }
            Text(style)
                .font(.caption).foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .lineLimit(wrapStyles ? 2 : 1, reservesSpace: true)
                .truncationMode(.tail)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityLabel(shot.style)
            Text(length)
                .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 3).padding(.bottom, 4)
        .contentShape(Rectangle())
        .background(dropTarget == shot.id ? Color.teal.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 5))
        .accessibilityElement(children: .combine)
        .accessibilityHint(timing)
        .help("第 \(index + 1) 套 · \(shot.costume) × \(shot.jade) · \(shot.style) · \(timing)\n"
              + (pinned ? "帝王绿已锁定压轴" : "拖拽或右键调整"))
        if pinned || project.running || !slot.activity.isEmpty || project.movableCount < 2 {
            card
        } else {
            let prefix = "\(dragToken)-\(project.order.map(String.init).joined(separator: ","))-"
            card
                .draggable(prefix + String(shot.id)) {
                    Label(shot.jade, systemImage: "circle.fill")
                        .foregroundStyle(.primary, shot.tint).padding(9).background(.regularMaterial)
                }
                .dropDestination(for: String.self) { items, _ in
                    dropTarget = nil
                    guard items.count == 1, let item = items.first, item.hasPrefix(prefix),
                          let id = Int(item.dropFirst(prefix.count)), let source = project.order.firstIndex(of: id)
                    else { return false }
                    return move(project, from: source, to: index)
                } isTargeted: { active in
                    if active { dropTarget = shot.id }
                    else if dropTarget == shot.id { dropTarget = nil }
                }
                .contextMenu {
                    Button("向左移动") { move(project, from: index, to: index - 1) }.disabled(index == 0)
                    Button("向右移动") { move(project, from: index, to: index + 1) }.disabled(index + 1 >= project.movableCount)
                }
                .accessibilityAction(named: "向左移动") { move(project, from: index, to: index - 1) }
                .accessibilityAction(named: "向右移动") { move(project, from: index, to: index + 1) }
        }
    }

    @discardableResult
    private func move(_ snapshot: RunwayProject, from source: Int, to target: Int) -> Bool {
        let range = 0..<snapshot.movableCount
        guard range.contains(source), range.contains(target), source != target,
              slot.activity.isEmpty, project?.running == false, project?.order == snapshot.order,
              project?.pinGreen == snapshot.pinGreen else { return false }
        var order = snapshot.order
        let moving = order.remove(at: source)
        order.insert(moving, at: target)
        slot.submit("/order", ["order": order, "shuffle": false])
        return true
    }

    private func assetPanel(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("花花基准TVC").font(.headline)
            reference(project)
            Text("第 4 格正脸和第 5 格侧脸参考五官与轮廓，左侧三格参考身材比例。")
                .foregroundStyle(.secondary).font(.callout).fixedSize(horizontal: false, vertical: true)
            Divider()
            Picker("声音", selection: Binding(get: { project.silentAudio ? 2 : project.nativeAudio ? 1 : 0 }, set: { mode in
                var fields = project.parameters
                fields["native_audio"] = mode == 1
                fields["silent_audio"] = mode == 2
                slot.submit("/settings", fields)
            })) {
                Text("原版音乐").tag(0)
                Text("模型原声").tag(1)
                Text("静音").tag(2)
            }
            .labelsHidden().pickerStyle(.segmented).controlSize(.small)
            .disabled(project.running || !slot.activity.isEmpty)
            if project.silentAudio {
                Text("只导出画面，不含音轨").font(.callout).foregroundStyle(.secondary)
            } else if project.nativeAudio {
                Text("随视频生成声音 · 无口播")
                    .foregroundStyle(.secondary).font(.callout)
                if project.spec?.supportsSoundToggle == false {
                    Text("此模型仅通过提示词请求声音，须以返回音轨为准。")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            } else {
                Text(project.musicName).lineLimit(1).truncationMode(.middle).help(project.musicPath)
                Text(project.duration > 26 ? "循环衔接 · 无口播" : project.duration < 26 ? "原曲截短 · 无口播" : "原曲卡点 · 无口播")
                    .foregroundStyle(.secondary).font(.callout)
            }
            if !project.finalPath.isEmpty && !project.running {
                Button("转到即梦 Seed Audio 1.5") { openScoring(project) }
                    .disabled(!slot.activity.isEmpty)
                    .help("用即梦 Seed Audio 1.5 打开本条成片，仅配乐，关闭人声闪避")
            }
        }
    }

    private func reference(_ project: RunwayProject) -> some View {
        Button { reveal(project.referencePath) } label: {
            if !project.referencePath.isEmpty,
               let image = AppViewModel.cachedThumbnail(path: project.referencePath, maxPixel: 720) {
                Image(nsImage: image).resizable().scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 6))
            } else {
                Label("无法读取参考图", systemImage: "photo").foregroundStyle(.secondary)
            }
        }
        .buttonStyle(.plain).help("在访达中查看花花基准TVC")
        .disabled(project.referencePath.isEmpty)
    }

    private func prompt(_ project: RunwayProject) -> some View {
        ScrollView {
            Text(project.prompt).textSelection(.enabled).lineSpacing(3)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(10)
        .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(.secondary.opacity(0.2)))
        .id(project.prompt)
    }

    private func changeStyle(_ snapshot: RunwayProject, styles: [String]? = nil,
                             clearKeywords: Bool = false, review: Bool = false) {
        guard !snapshot.isOriginal || styles != nil else { return }
        if let styles, styles.count > 20 {
            slot.styleProblem = "模板和自定义关键词合计最多 20 项，请先移除部分选择。"
            return
        }
        slot.styleProblem = ""
        var payload: [String: Any] = ["style_revision": snapshot.styleRevision]
        if let styles { payload["styles"] = styles }
        slot.submit("/styles", payload, clearKeywords: clearKeywords) { next in
            guard review else { return }
            guard next.styleRevision != snapshot.styleRevision, next.order == snapshot.order,
                  next.model == snapshot.model, next.format == snapshot.format,
                  next.nativeAudio == snapshot.nativeAudio, next.silentAudio == snapshot.silentAudio, next.modelTitles == snapshot.modelTitles,
                  next.canGenerate else {
                slot.problem = "换款预览已变更，请刷新并核对当前款式。"
                return
            }
            slot.approval = slot.plan(next)
        }
    }

    private func selectTitles(_ mode: RunwayTitleMode, for project: RunwayProject) {
        guard mode != slot.titleMode(project), !project.running, slot.activity.isEmpty else { return }
        let direct = mode == .model
        // Post and clean exports share a source. Crossing into or out of direct titles
        // changes the generation prompt, so wait for a fresh preview before enabling approval.
        if direct == (project.modelTitles == true) {
            slot.postTitles = mode == .post
            if slot.plan(project).localExport { slot.takeCount = project.existingCount }
            return
        }
        var fields = project.parameters
        fields["model_titles"] = direct
        slot.submit("/settings", fields) { state in
            guard (state.modelTitles == true) == direct else {
                slot.problem = "字幕模式未同步，请刷新后重新选择。"
                return
            }
            if !direct && project.ready { slot.switchedFromModelTitles = true }
            slot.postTitles = mode == .post
        }
    }

    private func titlePicker(_ project: RunwayProject) -> some View {
        let mode = slot.titleMode(project)
        return VStack(alignment: .leading, spacing: 4) {
            Picker("字幕", selection: Binding(get: { mode }, set: { selectTitles($0, for: project) })) {
                ForEach(RunwayTitleMode.allCases, id: \.self) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.segmented).labelsHidden().frame(width: 286)
            if mode == .model {
                Text("汉字可能出错，无法直接去字。切换模式可能重新计费。").foregroundStyle(.orange)
            } else if slot.switchedFromModelTitles {
                Text("原片字幕无法直接去除，重新生成可能收费。").foregroundStyle(.orange)
            } else {
                Text(mode == .post ? mode.summary : "不加字幕和角标，与后期字幕版共用底片")
                    .foregroundStyle(.secondary)
            }
        }
        .font(.caption)
    }

    private func actionLabel(_ job: RunwayApproval) -> String {
        let project = job.project
        if project.ready {
            if job.localExport { return slot.postTitles ? "导出杂志版" : "导出无字版" }
            if job.extendFrom > 0 { return "同款补到 \(job.count) 条" }
            return job.count > 1 ? "换款拍 \(job.count) 条" : "换款再拍"
        }
        if project.status == "failed" { return "按原款重试 \(job.newCount) 条" }
        return job.count > 1 ? "生成 \(job.count) 条整片" : "生成 \(project.duration) 秒整片"
    }

    private func controls(_ project: RunwayProject) -> some View {
        let job = slot.plan(project)
        return HStack(spacing: 14) {
            titlePicker(project).disabled(project.running || project.status == "failed")
            Spacer()
            if (!project.running || job.extendFrom > 0) && project.status != "disconnected" &&
                !project.needsRestore && !job.localExport {
                Text(vm.runwayEstimate(project, count: job.newCount))
                    .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    .multilineTextAlignment(.trailing).lineLimit(2)
            }
            if project.running {
                ProgressView().controlSize(.small)
                Text("已完成 \(project.completedCount ?? 0)/\(project.existingCount) 条")
                if job.extendFrom > 0 {
                    Button("追加 \(job.newCount) 条") { slot.approval = job }
                        .buttonStyle(.borderedProminent)
                        .disabled(!slot.matches(job))
                }
            } else if project.status == "disconnected" {
                Button("重新连接原任务") { slot.submit("/reconnect", [:]) }
                    .buttonStyle(.borderedProminent)
            } else if let paths = project.missingFiles, let first = paths.first {
                Text("可用 \(project.completedCount ?? 0)/\(project.existingCount) 条")
                Button("打开原目录") {
                    let folder = URL(fileURLWithPath: first).deletingLastPathComponent()
                    let root = URL(fileURLWithPath: project.outputDir)
                    NSWorkspace.shared.open(FileManager.default.fileExists(atPath: folder.path) ? folder : root)
                }.help(first)
                Button("复制原路径") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(paths.joined(separator: "\n"), forType: .string)
                }.help(paths.joined(separator: "\n"))
                Button("放回后复查") { slot.refreshID += 1 }
                    .buttonStyle(.borderedProminent)
            } else {
                if !project.finalPath.isEmpty {
                    Button("查看成片") { reveal(project.finalPath) }.help(project.finalPath)
                }
                if !project.isOriginal || !project.ready || job.localExport || job.extendFrom > 0 {
                    Button(actionLabel(job)) {
                        if project.ready && !job.localExport && job.extendFrom == 0 {
                            changeStyle(project, review: true)
                        } else {
                            slot.approval = job
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!slot.matches(job))
                }
            }
        }
        .disabled(!slot.activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 7)
    }

    private func approvalCard(_ job: RunwayApproval) -> some View {
        let project = job.project
        let provider = project.spec?.platformLabel ?? ""
        return VStack(alignment: .leading, spacing: 15) {
            HStack {
                Text(project.status == "failed" ? "第 \(job.slot) 组按原款重试 \(job.newCount) 条，共 \(job.count) 条"
                     : job.extendFrom > 0 ? "第 \(job.slot) 组追加 \(job.newCount) 条，共 \(job.count) 条"
                     : "第 \(job.slot) 组生成 \(job.count) 条 · 每条 \(project.duration) 秒").font(.title2.weight(.semibold))
                Text(project.styleLabel).font(.headline).foregroundStyle(.secondary)
            }
            Text(project.ordered.map(\.jade).joined(separator: "  →  ")).font(.headline)
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 7) {
                    reference(project)
                    Text("人物参考 · 花花基准TVC").foregroundStyle(.secondary).font(.callout)
                    Text("\(provider) · \(project.spec?.name ?? project.model)").font(.headline)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(project.format)
                    Text("\(project.musicName) · 无口播").font(.callout)
                    Text(job.titleMode.summary)
                }
                .frame(width: 226)
                prompt(project)
            }
            .frame(height: 345)
            if job.titleMode == .model || slot.switchedFromModelTitles {
                Label(RunwayTitleMode.warning, systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.orange)
            }
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(vm.runwayEstimate(project, count: job.newCount)).fontWeight(.medium)
                    if project.status == "failed" {
                        Text("保留已完成的 \(project.completedCount ?? 0) 条，仅估算待重试的 \(job.newCount) 条。").font(.callout)
                    } else if job.extendFrom > 0 {
                        Text("已有 \(job.extendFrom) 条，费用只估算本次追加的 \(job.newCount) 条。").font(.callout)
                    } else if job.count > 1 {
                        Text("同一提示词，独立出片。费用按全部 \(job.count) 条估算。").font(.callout)
                    }
                    PricingNotice(text: vm.libtvPricing?.notice(modelId: project.model, resolution: project.resolution))
                    Text("命中缓存会复用，费用以 \(provider) 实际扣费为准。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("取消") { slot.approval = nil }.keyboardShortcut(.cancelAction)
                Button("确认付费生成") {
                    guard slot.matches(job) else { return }
                    slot.approval = nil
                    slot.submit("/generate", job.payload)
                }
                .disabled(!slot.matches(job))
                .buttonStyle(.borderedProminent)
            }
        }
        .padding(20)
        .frame(width: 710)
    }

    private func reveal(_ path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }

    private func openScoring(_ project: RunwayProject) {
        if scoringSession?.seedScoringVideoPath != project.finalPath {
            // Only prefill a new session. Reopening the same take retains edits to this draft.
            let session = AppViewModel(runwayScoringOnly: true)
            session.health = vm.health
            session.seedScoringVideoPath = project.finalPath
            session.seedScoringBgmPrompt = project.scoringPrompt ?? ""
            session.seedScoringStyleHint = project.sourcePrompt ?? ""
            session.seedScoringMode = "bgm_only"
            session.seedScoringProvider = "jimeng.seed_audio_15"
            session.seedScoringEnableDucking = false
            scoringSession = session
        }
        showScoring = true
    }

    private func shuffle(_ ids: [Int]) {
        guard (1...8).contains(ids.count) else { return }
        slot.submit("/order", ["order": ids, "shuffle": true])
    }

}
