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

private struct RunwayTimings: Decodable {
    let starts, lengths: [Double]
    let interlude: Double

    static func seconds(_ value: Double) -> String {
        let decimals = abs(value * 10 - (value * 10).rounded()) < 0.0001 ? 1 : 2
        return String(format: "%.*f 秒", decimals, value)
    }
}

private enum RunwayTitleMode: String, CaseIterable {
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

private struct RunwayProject: Decodable {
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
    var needsGrayVideo: Bool { model == "seedance_2_5_flash" }
    var hasGrayVideo: Bool {
        guard needsGrayVideo, let path = grayVideoPath, !path.isEmpty else { return false }
        return FileManager.default.isReadableFile(atPath: path)
    }
    var format: String { "\(duration) 秒  ·  \(runwayRatio(ratio))  ·  \(resolution)" }
    var parameters: [String: Any] {
        ["model": model, "ratio": ratio, "resolution": resolution, "duration": duration,
         "native_audio": nativeAudio, "silent_audio": silentAudio, "model_titles": modelTitles == true]
    }
    var movableCount: Int { order.count - (pinGreen ? 1 : 0) }
    var running: Bool { status == "running" }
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
        !prompt.isEmpty && (!needsGrayVideo || hasGrayVideo) && ((nativeAudio || silentAudio) ? [referencePath] : [referencePath, musicPath]).allSatisfy {
            !$0.isEmpty && FileManager.default.isReadableFile(atPath: $0)
        }
    }
}

private struct RunwayShot: Decodable, Identifiable {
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
private struct RunwayApproval: Identifiable {
    let id = UUID()
    let project: RunwayProject
    let titleMode: RunwayTitleMode
    let count: Int
    var extendFrom: Int {
        let existing = project.takeCount ?? 1
        return (project.running || project.ready) && count > existing ? existing : 0
    }
    var newCount: Int { count - extendFrom }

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

struct JadeRunwaySheet: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var project: RunwayProject?
    @State private var postTitles = true
    @State private var switchedFromModelTitles = false
    @State private var approval: RunwayApproval?
    @State private var takeCount = 1
    @State private var refreshID = 0
    @State private var activity = ""
    @State private var dropTarget: Int?
    @State private var dragToken = UUID().uuidString
    @State private var problem = ""
    @State private var copied = false
    @State private var keywords = ""
    @State private var styleProblem = ""
    @State private var writer = ""
    @State private var pendingWrite: Task<Void, Never>?
    @State private var writeProblem = ""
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
            if !problem.isEmpty {
                HStack {
                    Image(systemName: "exclamationmark.triangle")
                    Text(problem).lineLimit(3).textSelection(.enabled).help(problem)
                    Spacer()
                    Button("刷新状态") { refreshID += 1 }.disabled(!activity.isEmpty)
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
                if problem.isEmpty { ProgressView("正在载入八套造型…") }
                Spacer()
            }
        }
        .frame(width: 946, height: min(672, (NSScreen.main?.visibleFrame.height ?? 780) - 68))
        .interactiveDismissDisabled(!activity.isEmpty)
        .task(id: refreshID) { await refresh() }
        .onDisappear { cancelPending() }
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
        .sheet(item: $approval) { job in approvalCard(job) }
        .sheet(isPresented: $showScoring) {
            if let scoringSession { SeedScoringPluginView(vm: scoringSession) }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Text("TVC").font(.headline).foregroundStyle(.teal)
            Text(project?.name ?? "新中式高定汉服珠宝翡翠走秀").font(.title3.weight(.semibold))
            if let project {
                Text(project.format).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if !activity.isEmpty {
                ProgressView().controlSize(.small)
                Text(activity)
            }
            if let path = project?.outputDir, !path.isEmpty {
                Button("输出目录") { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
                    .help(path)
            }
            Button {
                refreshID += 1
                if project?.spec?.platform == "libtv" && !vm.refreshingLibTVPricing {
                    vm.refreshLibTVPricing(force: true)
                }
            } label: { Label("刷新", systemImage: "arrow.clockwise") }
            Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
        }
        .disabled(!activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 11)
    }

    private func settings(_ project: RunwayProject, _ spec: VideoModelSpec) -> some View {
        HStack(spacing: 12) {
            Group {
                VStack(alignment: .leading, spacing: 5) {
                    Text("平台")
                    Picker("平台", selection: Binding(get: { spec.platform }, set: { platform in
                        let options = project.models.filter { $0.platform == platform }
                        if let model = options.first(where: { $0.name == spec.name }) ?? options.first {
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
            .disabled(project.running)
            VStack(alignment: .leading, spacing: 5) {
                Text("生成条数")
                Picker("生成条数", selection: $takeCount) {
                    ForEach((project.running ? (project.takeCount ?? 1) : 1)...10, id: \.self) { count in
                        Text("\(count) 条").tag(count)
                    }
                }
                .disabled(project.takeCount == nil || isLocalExport(project))
                .help("每条使用同一份提示词独立生成。已有成片会复用，切换后期字幕时保留原条数。")
            }
            .frame(width: 80)
        }
        .font(.callout)
        .labelsHidden()
        .disabled(!activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.secondary.opacity(0.03))
    }

    private func setting<Value: Hashable>(_ project: RunwayProject, _ key: String, _ value: Value) -> Binding<Value> {
        Binding(get: { value }, set: { next in
            if next != value { change(project, key, next) }
        })
    }

    private func change(_ project: RunwayProject, _ key: String, _ value: Any) {
        var fields = project.parameters
        fields[key] = value
        submit("/settings", fields)
    }

    private func applyColor(_ snapshot: RunwayProject, _ jade: String, _ costume: String, _ color: String,
                            _ replaced: Int?, pin: Bool) {
        guard snapshot.promptRevision == project?.promptRevision, snapshot.order == project?.order else {
            problem = "颜色已更新，请刷新后重新选择。"
            return
        }
        if let shot = snapshot.shots.first(where: { $0.jade == jade }) {
            var ids = snapshot.order
            if let replaced, let index = ids.firstIndex(of: replaced) {
                ids[index] = shot.id
            } else if ids.count < 8 {
                ids.append(shot.id)
            } else { return }
            submit("/order", ["order": ids, "shuffle": false, "pin_green": pin || snapshot.pinGreen])
        } else {
            var fields: [String: Any] = ["jade": jade, "costume": costume, "color": color,
                                         "prompt_revision": snapshot.promptRevision]
            if let replaced { fields["replace_id"] = replaced }
            submit("/color", fields)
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
        .disabled(project.running || !activity.isEmpty)
    }

    private var hasKeywords: Bool { !keywords.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    private var library: [RunwayStyle] {
        (try? JSONDecoder().decode([RunwayStyle].self, from: libraryData)) ?? []
    }

    private func saveLibrary(_ items: [RunwayStyle]) {
        do { libraryData = try JSONEncoder().encode(items) }
        catch { styleProblem = "本机风格保存失败，\(error.localizedDescription)" }
    }

    private func useStyle(_ item: RunwayStyle, in snapshot: RunwayProject) {
        if snapshot.styles.map(\.precomposedStringWithCompatibilityMapping) == [item.keyword.precomposedStringWithCompatibilityMapping] {
            keywords = ""
            styleProblem = ""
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
                Button { styleDraft = RunwayStyle(name: keywords) } label: {
                    Image(systemName: "plus").fontWeight(.bold).foregroundStyle(.white)
                        .frame(width: 29, height: 24)
                        .background(Color(red: 0, green: 0.50, blue: 0.53), in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("新建风格").help("保存自定义风格，之后可以重复选用")
                TextField("自由描述风格，按回车应用", text: $keywords)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { addKeywords(project, alone: true) }
                    .onChange(of: keywords) { _ in styleProblem = "" }
                Button("应用") { addKeywords(project, alone: true) }
                    .disabled(!hasKeywords)
                    .help("只用这次输入的风格，每项最长 120 字")
                Button("混搭") { addKeywords(project, alone: false) }
                    .disabled(project.isOriginal || !hasKeywords)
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
                Text("当前").foregroundStyle(.secondary)
                Text(active).lineLimit(1).truncationMode(.tail).help(active)
                Spacer(minLength: 6)
                if !project.isOriginal {
                    Button("带入修改") { keywords = active }.disabled(hasKeywords)
                    if project.styles.count > 1 {
                        Menu("移除") {
                            ForEach(project.styles, id: \.self) { name in
                                Button(name) { removeKeywords(project, [name]) }
                            }
                        }.fixedSize()
                    }
                }
            }.font(.callout).controlSize(.small)
            if !styleProblem.isEmpty { Text(styleProblem).font(.caption).foregroundStyle(.red) }
        }
        .disabled(project.running || !activity.isEmpty || !problem.isEmpty)
    }

    private func addKeywords(_ project: RunwayProject, alone: Bool) {
        let separators = CharacterSet(charactersIn: ",，、;；").union(.newlines)
        let words = keywords.precomposedStringWithCompatibilityMapping.components(separatedBy: separators)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        guard !words.isEmpty else { styleProblem = "请输入服装关键词。"; return }
        guard words.allSatisfy({ $0.unicodeScalars.count <= 120 }) else {
            styleProblem = "每个关键词最多 120 字，请用逗号或顿号分开。"
            return
        }
        let blocked = CharacterSet(charactersIn: "@{}【】|").union(.controlCharacters)
        guard words.allSatisfy({ $0.rangeOfCharacter(from: .alphanumerics) != nil &&
            $0.rangeOfCharacter(from: blocked) == nil }) else {
            styleProblem = "请使用文字或数字，移除 @、{}、【】 和 | 等符号。"
            return
        }
        if let original = project.originalStyle, words.contains(original) {
            guard Set(words) == [original] else { styleProblem = "原版汉服单独使用，请移除其他关键词。"; return }
            if project.isOriginal { keywords = "" } else {
                changeStyle(project, styles: [original], clearKeywords: true)
            }
            return
        }
        var next = alone || project.isOriginal ? [] : project.styles
        for word in words where !next.contains(word) { next.append(word) }
        guard Set(next) != Set(project.styles) else { keywords = ""; styleProblem = ""; return }
        changeStyle(project, styles: next, clearKeywords: true)
    }

    private func removeKeywords(_ project: RunwayProject, _ removed: [String]) {
        let next = project.styles.filter { !removed.contains($0) }
        changeStyle(project, styles: next.isEmpty ? project.styleKeywords : next)
    }

    private var writers: [LLMModelSpec] {
        vm.llmModels.filter { $0.provider == "codex" || $0.provider == "agy" }
    }

    private func currentDraft(_ snapshot: RunwayProject) -> Bool {
        pendingWrite == nil && writeProblem.isEmpty && writer == snapshot.writer && !hasKeywords
    }

    private func writerControls(_ snapshot: RunwayProject) -> some View {
        let missing = !writer.isEmpty && !writers.contains { $0.id == writer }
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text("提示词模型")
                Picker("提示词模型", selection: Binding(get: { writer }, set: { next in
                    guard next != writer else { return }
                    cancelPending()
                    writer = next
                    writeProblem = ""
                    if next.isEmpty && !snapshot.writer.isEmpty { write(snapshot) }
                })) {
                    Text("原始模板").tag("")
                    ForEach(writers) { model in Text(model.displayName).tag(model.id) }
                    if missing { Text("当前型号不可用").tag(writer) }
                }
                .labelsHidden().pickerStyle(.menu)
                Button(writeProblem.isEmpty ? (writer == snapshot.writer && !writer.isEmpty ? "重新撰写" : "撰写提示词") : "重试写稿") {
                    write(snapshot)
                }
                .disabled(missing || hasKeywords || (writer.isEmpty && snapshot.writer.isEmpty))
                .help("只撰写整片提示词，不提交视频生成")
            }
            .disabled(snapshot.running || !activity.isEmpty || snapshot.status == "disconnected")
            if !writeProblem.isEmpty {
                Text(writeProblem).foregroundStyle(.red).lineLimit(2).textSelection(.enabled).help(writeProblem)
            } else if hasKeywords {
                Text("请先应用输入的风格，或清空输入框。").foregroundStyle(.orange)
            } else if !writer.isEmpty {
                Text(pendingWrite != nil ? "组合已更新，即将撰写…" :
                    snapshot.writer != writer ? "点击撰写后核对新稿。换色或换款会自动写稿。" : "换色或换款自动写稿，拖动排序沿用当前稿件。")
                    .foregroundStyle(.secondary)
            }
        }.font(.callout)
    }

    private func cancelPending() {
        pendingWrite?.cancel()
        pendingWrite = nil
    }

    private func write(_ snapshot: RunwayProject, completion: ((RunwayProject) -> Void)? = nil) {
        cancelPending()
        guard activity.isEmpty, !snapshot.running, snapshot.status != "disconnected",
              snapshot.promptRevision == project?.promptRevision, snapshot.order == project?.order else { return }
        guard writer.isEmpty || writers.contains(where: { $0.id == writer }) else {
            writeProblem = "当前写稿型号不可用，请重新选择。"
            return
        }
        writeProblem = ""
        submit("/write", ["writer": writer, "style_revision": snapshot.styleRevision,
                          "order": snapshot.order, "prompt_revision": snapshot.promptRevision], completion: completion)
    }

    private func scheduleWrite(_ snapshot: RunwayProject, completion: ((RunwayProject) -> Void)?) {
        cancelPending()
        let target = writer
        pendingWrite = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(750))
            guard !Task.isCancelled, writer == target else { return }
            pendingWrite = nil
            write(snapshot, completion: completion)
        }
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
                    submit("/order", ["order": project.order, "shuffle": false, "pin_green": pin])
                }))
                .help("开启后自动选中帝王绿，并锁在最后一位")
                .disabled(project.running || !activity.isEmpty)
                Button { shuffle(project.order) } label: { Label("重新随机", systemImage: "shuffle") }
                    .disabled(project.movableCount < 2 || project.running || !activity.isEmpty)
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
                            .disabled(project.isOriginal || project.running || !activity.isEmpty || !problem.isEmpty)
                            .help(project.isOriginal ? "原版汉服固定造型，选择其他模板后可换款。" : "只更新服装设计，保留衣色、四件翡翠的玉色和出场顺序，不提交视频生成。")
                        Button(copied ? "已复制" : "复制提示词") {
                            NSPasteboard.general.clearContents()
                            copied = NSPasteboard.general.setString(project.prompt, forType: .string)
                        }.disabled(!currentDraft(project) || !activity.isEmpty)
                    }
                    writerControls(project)
                    prompt(project)
                }
            }
            if !project.error.isEmpty {
                Text(project.error).foregroundStyle(.red).lineLimit(3).textSelection(.enabled).help(project.error)
            } else if project.needsGrayVideo && !project.hasGrayVideo {
                Text("缺少 2 秒灰卡，无法提交 LibTV Flash。").foregroundStyle(.red)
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
        if pinned || project.running || !activity.isEmpty || project.movableCount < 2 {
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
              activity.isEmpty, project?.running == false, project?.order == snapshot.order,
              project?.pinGreen == snapshot.pinGreen else { return false }
        var order = snapshot.order
        let moving = order.remove(at: source)
        order.insert(moving, at: target)
        submit("/order", ["order": order, "shuffle": false])
        return true
    }

    private func assetPanel(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("花花基准TVC").font(.headline)
            reference(project)
            Text("第 4 格正脸和第 5 格侧脸参考五官与轮廓，左侧三格参考身材比例。")
                .foregroundStyle(.secondary).font(.callout).fixedSize(horizontal: false, vertical: true)
            if project.hasGrayVideo {
                grayCard(project)
            }
            Divider()
            Picker("声音", selection: Binding(get: { project.silentAudio ? 2 : project.nativeAudio ? 1 : 0 }, set: { mode in
                var fields = project.parameters
                fields["native_audio"] = mode == 1
                fields["silent_audio"] = mode == 2
                submit("/settings", fields)
            })) {
                Text("原版音乐").tag(0)
                Text("模型原声").tag(1)
                Text("静音").tag(2)
            }
            .labelsHidden().pickerStyle(.segmented).controlSize(.small)
            .disabled(project.running || !activity.isEmpty)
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
                    .disabled(!activity.isEmpty)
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

    private func grayCard(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Label("自动附加 2 秒灰卡", systemImage: "film").fontWeight(.medium)
            Text("灰卡不占成片时长").foregroundStyle(.secondary)
        }
        .font(.callout)
        .help(project.grayVideoPath ?? "")
    }

    private func estimate(_ project: RunwayProject, count: Int) -> String {
        guard let spec = project.spec else { return "" }
        if vm.waitingForPrice(spec.id) { return "正在同步报价…" }
        let key = project.resolution.lowercased()
        guard let rate = vm.studioSettings.modelCreditRates[spec.id]?[key] ?? spec.creditsPerSec?[key] else {
            return "费用以\(spec.platformLabel)结算为准"
        }
        func amount(_ discount: VideoDiscount, _ extra: Double = 0) -> String {
            let credits = discount.credits(rate: rate, duration: Double(project.duration) + extra, count: count)
            return String(format: "%g 积分", credits)
        }
        if project.needsGrayVideo {
            guard project.hasGrayVideo else { return "缺少 2 秒灰卡" }
            // Do not apply a no-video offer or a 4-second offer to the mandatory 2-second clip.
            if let offer = vm.referenceOffer(modelId: spec.id, resolution: project.resolution),
               offer.referenceSeconds == 2 {
                let base = amount(VideoDiscount(offer: offer, beforeDiscount: true), 2)
                let discounted = amount(VideoDiscount(offer: offer), 2)
                return "符合优惠时 \(discounted) · 原价 \(base)（含 2 秒参考）"
            }
            if vm.libtvPricing == nil || vm.libtvPricing?.status == "unavailable" {
                return "优惠未同步 · 含 2 秒参考本地估算 " + amount(.base, 2)
            }
            return "含 2 秒参考本地估算 " + amount(.base, 2)
        }
        let discount = vm.modelDiscount(modelId: spec.id, resolution: project.resolution)
        if spec.platform == "libtv" {
            if let offer = vm.libtvPricing?.offer(modelId: spec.id, resolution: key) {
                let original = amount(VideoDiscount(offer: offer, beforeDiscount: true))
                return "预计 \(amount(discount)) · \(offer.label) · 原价 \(original)"
            }
            if vm.libtvPricing?.status != "synced" && vm.libtvPricing?.status != "inactive" {
                return "原价预估 \(amount(.base)) · 会员优惠未核实"
            }
        }
        return "本地预估 " + amount(discount)
    }

    private func changeStyle(_ snapshot: RunwayProject, styles: [String]? = nil,
                             clearKeywords: Bool = false, review: Bool = false) {
        guard !snapshot.isOriginal || styles != nil else { return }
        if let styles, styles.count > 20 {
            styleProblem = "模板和自定义关键词合计最多 20 项，请先移除部分选择。"
            return
        }
        styleProblem = ""
        var payload: [String: Any] = ["style_revision": snapshot.styleRevision]
        if let styles { payload["styles"] = styles }
        submit("/styles", payload, clearKeywords: clearKeywords) { next in
            guard review else { return }
            guard next.styleRevision != snapshot.styleRevision, next.order == snapshot.order,
                  next.model == snapshot.model, next.format == snapshot.format,
                  next.nativeAudio == snapshot.nativeAudio, next.silentAudio == snapshot.silentAudio, next.modelTitles == snapshot.modelTitles,
                  next.canGenerate else {
                problem = "换款预览已变更，请刷新并核对当前款式。"
                return
            }
            approval = RunwayApproval(project: next, titleMode: titleMode(next), count: takeCount)
        }
    }

    private func titleMode(_ project: RunwayProject) -> RunwayTitleMode {
        project.modelTitles == true ? .model : (postTitles ? .post : .clean)
    }

    private func selectTitles(_ mode: RunwayTitleMode, for project: RunwayProject) {
        guard mode != titleMode(project), !project.running, activity.isEmpty else { return }
        let direct = mode == .model
        // Post and clean exports share a source. Crossing into or out of direct titles
        // changes the generation prompt, so wait for a fresh preview before enabling approval.
        if direct == (project.modelTitles == true) {
            postTitles = mode == .post
            if isLocalExport(project) { takeCount = project.takeCount ?? 1 }
            return
        }
        var fields = project.parameters
        fields["model_titles"] = direct
        submit("/settings", fields) { state in
            guard (state.modelTitles == true) == direct else {
                problem = "字幕模式未同步，请刷新后重新选择。"
                return
            }
            if !direct && project.ready { switchedFromModelTitles = true }
            postTitles = mode == .post
        }
    }

    private func isLocalExport(_ project: RunwayProject) -> Bool {
        project.ready && project.modelTitles != true && project.titles != postTitles
    }

    private func titlePicker(_ project: RunwayProject) -> some View {
        let mode = titleMode(project)
        return VStack(alignment: .leading, spacing: 4) {
            Picker("字幕", selection: Binding(get: { mode }, set: { selectTitles($0, for: project) })) {
                ForEach(RunwayTitleMode.allCases, id: \.self) { item in
                    Text(item.rawValue).tag(item)
                }
            }
            .pickerStyle(.segmented).labelsHidden().frame(width: 286)
            if mode == .model {
                Text("汉字可能出错，无法直接去字。切换模式可能重新计费。").foregroundStyle(.orange)
            } else if switchedFromModelTitles {
                Text("原片字幕无法直接去除，重新生成可能收费。").foregroundStyle(.orange)
            } else {
                Text(mode == .post ? mode.summary : "不加字幕和角标，与后期字幕版共用底片")
                    .foregroundStyle(.secondary)
            }
        }
        .font(.caption)
    }

    private func extending(_ project: RunwayProject) -> Bool {
        (project.running || project.ready) && !isLocalExport(project) && takeCount > (project.takeCount ?? 1)
    }

    private func actionLabel(_ project: RunwayProject) -> String {
        if project.ready {
            if isLocalExport(project) { return postTitles ? "导出杂志版" : "导出无字版" }
            if extending(project) { return "同款补到 \(takeCount) 条" }
            return takeCount > 1 ? "换款拍 \(takeCount) 条" : "换款再拍"
        }
        if project.status == "failed" { return "按原款重试" }
        return takeCount > 1 ? "生成 \(takeCount) 条整片" : "生成 \(project.duration) 秒整片"
    }

    private func controls(_ project: RunwayProject) -> some View {
        HStack(spacing: 14) {
            titlePicker(project).disabled(project.running)
            Spacer()
            if (!project.running || extending(project)) && project.status != "disconnected" && !isLocalExport(project) {
                Text(estimate(project, count: extending(project) ? takeCount - (project.takeCount ?? 1) : takeCount))
                    .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    .multilineTextAlignment(.trailing).lineLimit(2)
            }
            if project.running {
                ProgressView().controlSize(.small)
                Text("已完成 \(project.completedCount ?? 0)/\(project.takeCount ?? 1) 条")
                if extending(project) {
                    Button("追加 \(takeCount - (project.takeCount ?? 1)) 条") {
                        approval = RunwayApproval(project: project, titleMode: titleMode(project), count: takeCount)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!currentDraft(project) || vm.waitingForPrice(project.model))
                }
            } else if project.status == "disconnected" {
                Button("重新连接原任务") { submit("/reconnect", [:]) }
                    .buttonStyle(.borderedProminent)
            } else {
                if !project.finalPath.isEmpty {
                    Button("查看成片") { reveal(project.finalPath) }.help(project.finalPath)
                }
                if !project.isOriginal || !project.ready || isLocalExport(project) || extending(project) {
                    Button(actionLabel(project)) {
                        if project.ready && !isLocalExport(project) && !extending(project) {
                            changeStyle(project, review: true)
                        } else {
                            approval = RunwayApproval(project: project, titleMode: titleMode(project), count: takeCount)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!project.canGenerate || !problem.isEmpty || !currentDraft(project) || vm.waitingForPrice(project.model))
                }
            }
        }
        .disabled(!activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 7)
    }

    private func approvalCard(_ job: RunwayApproval) -> some View {
        let project = job.project
        let provider = project.spec?.platformLabel ?? ""
        return VStack(alignment: .leading, spacing: 15) {
            HStack {
                Text(job.extendFrom > 0 ? "确认追加 \(job.newCount) 条，共 \(job.count) 条"
                     : "确认生成 \(job.count) 条 \(project.duration) 秒走秀视频").font(.title2.weight(.semibold))
                Text(project.styleLabel).font(.headline).foregroundStyle(.secondary)
            }
            Text(project.ordered.map(\.jade).joined(separator: "  →  ")).font(.headline)
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 7) {
                    reference(project)
                    Text("人物参考 · 花花基准TVC").foregroundStyle(.secondary).font(.callout)
                    if project.hasGrayVideo { grayCard(project) }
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
            if job.titleMode == .model || switchedFromModelTitles {
                Label(RunwayTitleMode.warning, systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.orange)
            }
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(estimate(project, count: job.newCount)).fontWeight(.medium)
                    if job.extendFrom > 0 {
                        Text("已有 \(job.extendFrom) 条，费用只估算本次追加的 \(job.newCount) 条。").font(.callout)
                    } else if job.count > 1 {
                        Text("同一提示词，独立出片。费用按全部 \(job.count) 条估算。").font(.callout)
                    }
                    Text("命中缓存会复用，费用以 \(provider) 实际扣费为准。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("取消") { approval = nil }.keyboardShortcut(.cancelAction)
                Button("确认付费生成") {
                    approval = nil
                    submit("/generate", job.payload)
                }
                .disabled(!project.canGenerate || (project.running && job.extendFrom == 0)
                          || !activity.isEmpty || self.project?.order != project.order
                          || self.project?.model != project.model || self.project?.format != project.format
                          || self.project?.styleRevision != project.styleRevision || self.project?.prompt != project.prompt
                          || self.project?.promptRevision != project.promptRevision || !currentDraft(project)
                          || self.project?.modelTitles != project.modelTitles || titleMode(project) != job.titleMode
                          || vm.waitingForPrice(project.model))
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
        submit("/order", ["order": ids, "shuffle": true])
    }

    private func request(_ suffix: String, _ payload: [String: Any]? = nil) async throws -> RunwayProject {
        let raw = try await vm.apiRequest(method: payload == nil ? "GET" : "POST",
                                          path: "/api/v1/studio/tvc/runway" + suffix, body: payload, timeout: suffix == "/write" ? 390 : 30)
        let decoder = JSONDecoder()
        let state = try decoder.decode(RunwayProject.self, from: JSONSerialization.data(withJSONObject: raw))
        guard let spec = state.spec, spec.ratios.contains(state.ratio),
              spec.resolutions.contains(state.resolution),
              state.duration >= spec.minDuration, state.duration <= spec.maxDuration,
              Set(state.shots.map(\.id)).isSuperset(of: 1...8), Set(state.shots.map(\.id)).count == state.shots.count,
              (1...8).contains(state.order.count), state.promptRevision >= 0,
              state.ordered.count == state.order.count, Set(state.order).count == state.order.count,
              !state.styles.isEmpty, state.styles.count <= 20, Set(state.styles).count == state.styles.count,
              !state.pinGreen || state.order.last == 8,
              state.slotTimings.starts.count == state.order.count, state.slotTimings.lengths.count == state.order.count,
              state.beatFrames.count == state.order.count + 1 else { throw URLError(.cannotParseResponse) }
        return state
    }

    private func refresh() async {
        guard activity.isEmpty, pendingWrite == nil else { return }
        problem = ""
        var retried = false
        do {
            repeat {
                let state: RunwayProject
                do {
                    state = try await request("")
                    retried = false
                } catch is URLError where !retried && !Task.isCancelled {
                    retried = true
                    try await Task.sleep(nanoseconds: 2_000_000_000)
                    continue
                }
                guard !Task.isCancelled, activity.isEmpty else { return }
                if project == nil {
                    takeCount = state.takeCount ?? 1
                } else if state.running {
                    takeCount = max(takeCount, state.takeCount ?? 1)
                }
                if project == nil || project?.modelTitles != state.modelTitles || state.running {
                    postTitles = state.titles
                }
                if project?.prompt != state.prompt { copied = false }
                let finished = project?.running == true && (!state.running || project?.completedCount != state.completedCount)
                writer = state.writer
                writeProblem = ""
                project = state
                if finished { await vm.loadBatches() }
                if !state.running { return }
                try await Task.sleep(nanoseconds: 3_000_000_000)
            } while !Task.isCancelled
        } catch {
            if !Task.isCancelled { problem = "状态读取失败，\(error.localizedDescription)" }
        }
    }

    private func submit(_ suffix: String, _ payload: [String: Any], clearKeywords: Bool = false,
                        completion: ((RunwayProject) -> Void)? = nil) {
        guard activity.isEmpty, let previous = project,
              !previous.running || (suffix == "/generate" && payload["extend_from"] != nil) else { return }
        let wasPending = pendingWrite != nil
        cancelPending()
        switch suffix {
        case "/write": activity = writer.isEmpty ? "恢复模板…" : "撰写提示词…"
        case "/color": activity = "正在加色…"
        case "/order": activity = "正在排列…"
        case "/settings": activity = "更新参数…"
        case "/styles": activity = "更新款式…"
        case "/reconnect": activity = "正在重连…"
        default: activity = "正在提交…"
        }
        problem = ""
        refreshID += 1
        Task {
            defer {
                activity = ""
                // A job may already exist even if this client timed out waiting for the response.
                if suffix == "/generate" || suffix == "/reconnect" { Task { await vm.loadBatches() } }
            }
            do {
                let state = try await request(suffix, payload)
                if suffix == "/generate" { switchedFromModelTitles = false }
                if clearKeywords { keywords = "" }
                project = state
                copied = false
                if suffix == "/write" && state.writer != writer {
                    writeProblem = "稿件与所选型号不一致，请刷新后重试。"
                    return
                }
                let changed = state.styleRevision != previous.styleRevision || Set(state.order) != Set(previous.order)
                if (changed || wasPending) && ["/styles", "/order", "/color", "/settings"].contains(suffix)
                    && !writer.isEmpty && !state.running && state.status != "disconnected" {
                    scheduleWrite(state, completion: completion)
                } else {
                    completion?(state)
                }
                if state.running { refreshID += 1 }
            } catch is URLError where suffix == "/generate" || suffix == "/reconnect" {
                // The server may have accepted the request. Only repeat the status read.
                refreshID += 1
            } catch {
                if suffix == "/write" {
                    writeProblem = "写稿失败，\(error.localizedDescription) 请重试或切换原始模板。"
                } else {
                    problem = "\(error.localizedDescription)  请先刷新状态。"
                }
            }
        }
    }
}
