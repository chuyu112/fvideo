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
    let scoringPrompt, sourcePrompt: String?
    let pinGreen: Bool
    let styleRevision: Int
    let styleKeywords, styles: [String]
    let originalStyle: String?

    enum CodingKeys: String, CodingKey {
        case name, order, shots, prompt, status, error, model, titles, models, ratio, resolution, duration
        case referencePath = "reference_path", musicPath = "music_path", outputDir = "output_dir"
        case nativeAudio = "native_audio", modelTitles = "model_titles"
        case pinGreen = "pin_green", styleRevision = "style_revision", slotTimings = "slot_timings"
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
         "native_audio": nativeAudio, "model_titles": modelTitles == true]
    }
    var movableCount: Int { order.count - (pinGreen ? 1 : 0) }
    var running: Bool { status == "running" }
    var ready: Bool { status == "ready" && !finalPath.isEmpty }
    var isOriginal: Bool { originalStyle.map { styles == [$0] } ?? false }
    var customStyles: [String] { styles.filter { $0 != originalStyle && !styleKeywords.contains($0) } }
    var defaultStyles: Bool { Set(styles) == Set(styleKeywords) }
    var styleLabel: String { isOriginal ? (originalStyle ?? "") : "款式 " + String(styleRevision + 1) }
    var ordered: [RunwayShot] { order.compactMap { id in shots.first { $0.id == id } } }
    var musicName: String {
        if nativeAudio { return "模型原声" }
        return musicPath.isEmpty ? "缺少 look2 音轨" : URL(fileURLWithPath: musicPath).lastPathComponent
    }
    var canGenerate: Bool {
        !prompt.isEmpty && !running && (!needsGrayVideo || hasGrayVideo) && (nativeAudio ? [referencePath] : [referencePath, musicPath]).allSatisfy {
            !$0.isEmpty && FileManager.default.isReadableFile(atPath: $0)
        }
    }
}

private struct RunwayShot: Decodable, Identifiable {
    let id: Int
    let costume, jade, color, style: String

    // The visual swatch follows the look ID, never the shuffled slot.
    var tint: Color {
        switch id {
        case 1: return Color(.sRGB, red: 128 / 255, green: 201 / 255, blue: 174 / 255)
        case 2: return Color(red: 0.82, green: 0.12, blue: 0.15)
        case 3: return Color(red: 0.94, green: 0.97, blue: 1)
        case 4: return Color(red: 0.13, green: 0.13, blue: 0.15)
        case 5: return Color(red: 0.65, green: 0.46, blue: 0.83)
        case 6: return Color(.sRGB, red: 121 / 255, green: 178 / 255, blue: 202 / 255)
        case 7: return Color(red: 0.98, green: 0.72, blue: 0.15)
        default: return Color(red: 0.02, green: 0.53, blue: 0.31)
        }
    }
}

// Keep the approved color order and model independent of any later refresh.
private struct RunwayApproval: Identifiable {
    let id = UUID()
    let project: RunwayProject
    let titleMode: RunwayTitleMode

    var payload: [String: Any] {
        var payload = project.parameters
        payload["order"] = project.order
        payload["style_revision"] = project.styleRevision
        payload["titles"] = titleMode == .post
        payload["confirmed"] = true
        return payload
    }
}

struct JadeRunwaySheet: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var project: RunwayProject?
    @State private var postTitles = true
    @State private var switchedFromModelTitles = false
    @State private var approval: RunwayApproval?
    @State private var refreshID = 0
    @State private var activity = ""
    @State private var dropTarget: Int?
    @State private var dragToken = UUID().uuidString
    @State private var problem = ""
    @State private var copied = false
    @State private var keywords = ""
    @State private var styleProblem = ""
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
        HStack(spacing: 16) {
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
        .font(.callout)
        .labelsHidden()
        .disabled(project.running || !activity.isEmpty)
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

    private func palette(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("选择颜色  \(project.order.count)/8").font(.headline)
                Spacer()
                Button("全选") { shuffle(project.shots.map(\.id)) }
                    .controlSize(.small).disabled(project.order.count == project.shots.count)
            }
            .padding(.horizontal, 14).padding(.top, 14)
            ScrollView {
                VStack(spacing: 3) {
                    ForEach(project.shots) { shot in
                        let selected = project.order.contains(shot.id)
                        let last = selected && project.order.count == 1
                        let pinned = project.pinGreen && shot.id == 8
                        Toggle(isOn: Binding(get: { selected }, set: { include in
                            guard !last, !pinned else { return }
                            let ids = project.order.filter { $0 != shot.id }
                            shuffle(include ? ids + [shot.id] : ids)
                        })) {
                            HStack(spacing: 11) {
                                Circle().fill(shot.tint).frame(width: 22, height: 22)
                                    .overlay(Circle().stroke(.primary.opacity(0.13)))
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("\(shot.costume) × \(shot.jade)").fontWeight(.medium)
                                    Text(shot.color).foregroundStyle(.secondary).font(.caption)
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

    private func stylePicker(_ project: RunwayProject) -> some View {
        let custom = project.customStyles
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 4) {
                Text("服装模板").font(.headline).fixedSize()
                if let original = project.originalStyle {
                    styleButton(project, original)
                    Divider().frame(height: 17).padding(.horizontal, 2)
                }
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(project.styleKeywords, id: \.self) { name in
                            styleButton(project, name)
                        }
                    }
                    .padding(1)
                }
                Button("全选混搭") { changeStyle(project, styles: project.styleKeywords + custom) }
                    .controlSize(.small).fixedSize()
                    .disabled(project.styleKeywords.allSatisfy(project.styles.contains))
                    .help("选中全部混搭模板，保留自定义关键词，退出原版汉服")
            }
            HStack(spacing: 6) {
                Text("自定义").font(.headline).frame(width: 52, alignment: .leading)
                TextField("关键词可用逗号、顿号分隔", text: $keywords)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 210)
                    .onSubmit { addKeywords(project) }
                    .onChange(of: keywords) { _ in styleProblem = "" }
                Button("添加") { addKeywords(project) }
                    .disabled(keywords.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .help("每个关键词最多 24 字，连同模板最多选 20 项")
                if custom.isEmpty {
                    Text(project.isOriginal ? "添加关键词将切换到自定义" : project.defaultStyles ? "添加后只用自定义，可再点模板组合" : "添加后与所选模板组合")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                } else {
                    customTags(project, custom)
                }
            }
            if !styleProblem.isEmpty {
                Text(styleProblem).font(.caption).foregroundStyle(.red)
            }
        }
        .disabled(project.running || !activity.isEmpty || !problem.isEmpty)
    }

    private func styleButton(_ project: RunwayProject, _ name: String) -> some View {
        let active = project.styles.contains(name)
        let single = active && project.styles.count == 1
        let original = name == project.originalStyle
        let exclusive = original || project.isOriginal
        let toggled = active ? project.styles.filter { $0 != name } : project.styles + [name]
        let tip = original ? "只用原版八套汉服，保留已选颜色和顺序" :
            project.isOriginal ? "切换到" + name :
            project.defaultStyles ? "单击只选" + name + "，右键可移除" :
            single ? "至少保留一种风格" : (active ? "移除" : "加入") + name
        return Button {
            if !single { changeStyle(project, styles: exclusive || project.defaultStyles ? [name] : toggled) }
        } label: {
            Text(name)
                .font(.callout.weight(active ? .semibold : .regular))
                .fixedSize()
                .frame(minWidth: 26)
                .padding(.horizontal, 4).padding(.vertical, 4)
                .background(active ? Color.teal.opacity(0.12) : .clear, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(active ? Color.teal : .primary.opacity(0.16)))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu {
            Button("只选\(name)") { changeStyle(project, styles: [name]) }.disabled(single)
            if !exclusive {
                Button(active ? "移除\(name)" : "加入\(name)") { changeStyle(project, styles: toggled) }.disabled(single)
            }
        }
        .accessibilityAddTraits(active ? .isSelected : [])
        .help(tip)
    }

    private func customTags(_ project: RunwayProject, _ custom: [String]) -> some View {
        HStack(spacing: 6) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(custom, id: \.self) { word in
                        Button { removeKeywords(project, [word]) } label: {
                            HStack(spacing: 4) {
                                Text(word).lineLimit(1)
                                Image(systemName: "xmark").font(.caption2)
                            }
                            .font(.callout)
                            .padding(.horizontal, 7).padding(.vertical, 4)
                            .background(Color.teal.opacity(0.12), in: Capsule())
                        }
                        .fixedSize()
                        .buttonStyle(.plain)
                        .accessibilityLabel("移除\(word)")
                        .help("移除“\(word)”")
                    }
                }
            }
            Menu("已加 \(custom.count) 项") {
                Button("只用自定义") { changeStyle(project, styles: custom) }
                    .disabled(custom.count == project.styles.count)
                Button("移除全部自定义") { removeKeywords(project, custom) }
                Divider()
                ForEach(custom, id: \.self) { word in
                    Button("移除“\(word)”") { removeKeywords(project, [word]) }
                }
            }
            .fixedSize()
            .controlSize(.small)
        }
    }

    private func addKeywords(_ project: RunwayProject) {
        let separators = CharacterSet(charactersIn: ",，、;；").union(.newlines)
        let words = keywords.precomposedStringWithCompatibilityMapping.components(separatedBy: separators)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        guard !words.isEmpty else { styleProblem = "请输入服装关键词。"; return }
        guard words.allSatisfy({ $0.unicodeScalars.count <= 24 }) else {
            styleProblem = "每个关键词最多 24 字，请用逗号或顿号分开。"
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
        var next = project.defaultStyles || project.isOriginal ? [] : project.styles
        for word in words where !next.contains(word) { next.append(word) }
        guard Set(next) != Set(project.styles) else { styleProblem = "这些关键词已经选中。"; return }
        changeStyle(project, styles: next, clearKeywords: true)
    }

    private func removeKeywords(_ project: RunwayProject, _ removed: [String]) {
        let next = project.styles.filter { !removed.contains($0) }
        changeStyle(project, styles: next.isEmpty ? project.styleKeywords : next)
    }

    private func detail(_ project: RunwayProject) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("出场顺序").font(.headline)
                Text("拖拽排序 · 中场三格另计 " + RunwayTimings.seconds(project.slotTimings.interlude)).font(.callout).foregroundStyle(.secondary)
                Spacer()
                Toggle("帝王绿压轴", isOn: Binding(get: { project.pinGreen }, set: { pin in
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
                        }
                    }
                    Text(project.isOriginal ? "每种玉色对应固定的原版汉服。选择其他模板即可切换风格。" :
                         "选一个统一风格，选多个自动组合。换款保留衣玉配色和顺序，不生成视频。")
                        .font(.caption).foregroundStyle(.secondary)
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
                Text(shot.jade).fontWeight(.medium)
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
            let prefix = "\(dragToken)-\(project.order.map(String.init).joined())-"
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
            Picker("声音", selection: setting(project, "native_audio", project.nativeAudio)) {
                Text("原版音乐").tag(false)
                Text("模型原声").tag(true)
            }
            .labelsHidden().pickerStyle(.segmented)
            .disabled(project.running || !activity.isEmpty)
            if project.nativeAudio {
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

    private func estimate(_ project: RunwayProject) -> String {
        guard let spec = project.spec else { return "" }
        if vm.waitingForPrice(spec.id) { return "正在同步报价…" }
        let key = project.resolution.lowercased()
        guard let rate = vm.studioSettings.modelCreditRates[spec.id]?[key] ?? spec.creditsPerSec?[key] else {
            return "费用以\(spec.platformLabel)结算为准"
        }
        func amount(_ discount: VideoDiscount, _ extra: Double = 0) -> String {
            let credits = discount.credits(rate: rate, duration: Double(project.duration) + extra, count: 1)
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
        return "本地预估 " + amount(vm.modelDiscount(modelId: spec.id, resolution: project.resolution))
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
        submit("/styles", payload) { next in
            if clearKeywords { keywords = "" }
            guard review else { return }
            guard next.styleRevision != snapshot.styleRevision, next.order == snapshot.order,
                  next.model == snapshot.model, next.format == snapshot.format,
                  next.nativeAudio == snapshot.nativeAudio, next.modelTitles == snapshot.modelTitles,
                  next.canGenerate else {
                problem = "换款预览已变更，请刷新并核对当前款式。"
                return
            }
            approval = RunwayApproval(project: next, titleMode: titleMode(next))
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

    private func actionLabel(_ project: RunwayProject) -> String {
        if project.ready {
            if isLocalExport(project) { return postTitles ? "导出杂志版" : "导出无字版" }
            return "换款再拍"
        }
        if project.status == "failed" { return "按原款重试" }
        return "生成 \(project.duration) 秒整片"
    }

    private func controls(_ project: RunwayProject) -> some View {
        HStack(spacing: 14) {
            titlePicker(project)
            Spacer()
            if project.status != "disconnected" {
                Text(estimate(project)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
            if project.running {
                ProgressView().controlSize(.small)
                Text("生成中，可在「视频任务」查看进度")
            } else if project.status == "disconnected" {
                Button("重新连接原任务") { submit("/reconnect", [:]) }
                    .buttonStyle(.borderedProminent)
            } else {
                if !project.finalPath.isEmpty {
                    Button("查看成片") { reveal(project.finalPath) }.help(project.finalPath)
                }
                if !project.isOriginal || !project.ready || isLocalExport(project) {
                    Button(actionLabel(project)) {
                        if project.ready && !isLocalExport(project) {
                            changeStyle(project, review: true)
                        } else {
                            approval = RunwayApproval(project: project, titleMode: titleMode(project))
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!project.canGenerate || !problem.isEmpty || vm.waitingForPrice(project.model))
                }
            }
        }
        .disabled(project.running || !activity.isEmpty)
        .padding(.horizontal, 16).padding(.vertical, 7)
    }

    private func approvalCard(_ job: RunwayApproval) -> some View {
        let project = job.project
        let provider = project.spec?.platformLabel ?? ""
        return VStack(alignment: .leading, spacing: 15) {
            HStack {
                Text("确认生成 1 条 \(project.duration) 秒走秀视频").font(.title2.weight(.semibold))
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
                    Text(estimate(project)).fontWeight(.medium)
                    Text("命中缓存会复用，费用以 \(provider) 实际扣费为准。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("取消") { approval = nil }.keyboardShortcut(.cancelAction)
                Button("确认付费生成") {
                    approval = nil
                    submit("/generate", job.payload)
                }
                .disabled(!project.canGenerate || !activity.isEmpty || self.project?.order != project.order
                          || self.project?.model != project.model || self.project?.format != project.format
                          || self.project?.styleRevision != project.styleRevision || self.project?.prompt != project.prompt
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
        guard !ids.isEmpty else { return }
        submit("/order", ["order": ids, "shuffle": true])
    }

    private func request(_ suffix: String, _ payload: [String: Any]? = nil) async throws -> RunwayProject {
        let raw = try await vm.apiRequest(method: payload == nil ? "GET" : "POST",
                                          path: "/api/v1/studio/tvc/runway" + suffix, body: payload, timeout: 30)
        let decoder = JSONDecoder()
        let state = try decoder.decode(RunwayProject.self, from: JSONSerialization.data(withJSONObject: raw))
        guard let spec = state.spec, spec.ratios.contains(state.ratio),
              spec.resolutions.contains(state.resolution),
              state.duration >= spec.minDuration, state.duration <= spec.maxDuration,
              state.shots.map(\.id).sorted() == Array(1...8), !state.order.isEmpty,
              state.ordered.count == state.order.count, Set(state.order).count == state.order.count,
              !state.styles.isEmpty, state.styles.count <= 20, Set(state.styles).count == state.styles.count,
              !state.pinGreen || state.order.last == 8,
              state.slotTimings.starts.count == state.order.count, state.slotTimings.lengths.count == state.order.count,
              state.beatFrames.count == state.order.count + 1 else { throw URLError(.cannotParseResponse) }
        return state
    }

    private func refresh() async {
        guard activity.isEmpty else { return }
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
                if project == nil || project?.modelTitles != state.modelTitles || state.running {
                    postTitles = state.titles
                }
                if project?.prompt != state.prompt { copied = false }
                let finished = project?.running == true && !state.running
                project = state
                if finished { await vm.loadBatches() }
                if !state.running { return }
                try await Task.sleep(nanoseconds: 3_000_000_000)
            } while !Task.isCancelled
        } catch {
            if !Task.isCancelled { problem = "状态读取失败，\(error.localizedDescription)" }
        }
    }

    private func submit(_ suffix: String, _ payload: [String: Any], completion: ((RunwayProject) -> Void)? = nil) {
        guard activity.isEmpty, project?.running == false else { return }
        switch suffix {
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
                project = state
                copied = false
                completion?(state)
                if state.running { refreshID += 1 }
            } catch is URLError where suffix == "/generate" || suffix == "/reconnect" {
                // The server may have accepted the request. Only repeat the status read.
                refreshID += 1
            } catch {
                problem = "\(error.localizedDescription)  请先刷新状态。"
            }
        }
    }
}
