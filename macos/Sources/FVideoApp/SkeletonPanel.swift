import SwiftUI

private let skeletonFamilies = [
    ("A", "亲历发现"), ("B", "他人背书"), ("C", "认知缺口"), ("D", "情感价值"), ("E", "理性决策")
]
private let skeletonPivots = [
    ("anchor", "点名定锚"), ("reveal", "揭晓答案"), ("causal", "因果反转"),
    ("endorse", "亲测背书"), ("handover", "信息移交"), ("elevate", "价值升华"), ("entrust", "心意托付")
]
private let skeletonCTAs = [
    ("brochure", "要画册"), ("location", "要地址"), ("quote", "要报价"),
    ("guide", "帮挑选"), ("city", "留城市"), ("category", "留品类")
]
private let roleModeOptions = [
    ("host", "主理人"),
    ("visitor", "访客"),
    ("any", "通用（随滑杆）"),
]

struct SkeletonChip: View {
    let text: String
    let family: String

    private var tint: Color {
        switch family {
        case "A": return .teal
        case "B": return .blue
        case "C": return .orange
        case "D": return .pink
        default: return .purple
        }
    }

    var body: some View {
        Label(text, systemImage: "film")
            .font(.system(size: 11, weight: .semibold))
            .lineLimit(1)
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .foregroundStyle(tint)
            .background(tint.opacity(0.12), in: Capsule())
    }
}

struct SkeletonPanelCard: View {
    @ObservedObject var vm: AppViewModel
    @State private var showRunway = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Label("内容模板库", systemImage: "film.stack")
                    .font(.subheadline.bold())
                Spacer(minLength: 4)
                Text("\(vm.enabledSkeletons.count) 套启用")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                Button("管理") { vm.openSkeletonManager() }
                Button { vm.addCustomSkeleton() } label: { Label("新增", systemImage: "plus") }
            }
            if !vm.contentThemes.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
                        ForEach(vm.contentThemes) { theme in
                            let allInTheme = vm.narrativeSkeletons.filter { ($0.themeId ?? "showroom") == theme.id }
                            let enabledCount = allInTheme.filter(\.enabled).count
                            let active = enabledCount > 0
                            HStack(spacing: 4) {
                                if theme.id == "tvc" {
                                    Button { showRunway = true } label: {
                                        Label(theme.name, systemImage: "film.stack")
                                            .foregroundStyle(.teal)
                                    }
                                    .help("打开新中式高定汉服珠宝翡翠走秀，单条走秀 TVC，默认 26 秒")
                                    Divider().frame(height: 11)
                                }
                                Button {
                                    vm.setThemeEnabled(theme.id, enabled: !active)
                                } label: {
                                    Text((theme.id == "tvc" ? "" : "\(theme.name) ") + "\(enabledCount)/\(allInTheme.count)")
                                        .foregroundStyle(active ? Color.accentColor : .secondary)
                                }
                                .help("一键启用或停用【\(theme.name)】常规模板")
                                .accessibilityLabel("\(theme.name)常规模板，已启用 \(enabledCount) 套，点击全部\(active ? "停用" : "启用")")
                            }
                            .buttonStyle(.plain)
                            .font(.system(size: 10.5, weight: .medium))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(
                                (active ? Color.accentColor.opacity(0.14) : Color.secondary.opacity(0.1)),
                                in: Capsule()
                            )
                        }
                    }
                }
            }
            HStack(spacing: 7) {
                Picker("模板调度", selection: Binding(get: { vm.skeletonMode }, set: vm.setSkeletonMode)) {
                    ForEach(SkeletonMode.allCases) { mode in Text(mode.title).tag(mode) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .disabled(vm.isSavingSkeletons || vm.narrativeSkeletons.isEmpty)
                if vm.skeletonMode == .sequential, !vm.enabledSkeletons.isEmpty {
                    Text("下套#\(vm.skeletonNextIndex + 1)")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            if vm.enabledSkeletons.isEmpty {
                Text("启用至少一套内容模板即可批量创作")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
                        ForEach(vm.enabledSkeletons) { skeleton in
                            Button { vm.openSkeletonManager() } label: {
                                SkeletonChip(text: skeleton.chipTitle, family: skeleton.family)
                            }
                            .buttonStyle(.plain)
                            .help(skeleton.mechanism)
                        }
                    }
                }
            }
        }
        .controlSize(.small)
        .padding(11)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.primary.opacity(0.08)))
        .sheet(isPresented: $vm.showSkeletonManager, onDismiss: { vm.skeletonDraft = nil }) {
            SkeletonManagerSheet(vm: vm)
        }
        .sheet(isPresented: $showRunway) { JadeRunwaySheet(vm: vm) }
    }
}

private struct SkeletonManagerSheet: View {
    @ObservedObject var vm: AppViewModel
    @State private var showRunway = false
    @State private var selectedThemeId: String = "all"
    @State private var showAddTheme = false
    @State private var newThemeName = ""
    @State private var newThemeDesc = ""
    @State private var newThemeSlotsText = ""
    @State private var addSubThemeParentId: String? = nil
    @State private var newSubThemeName = ""
    @State private var newSubThemeRole = "any"

    private var visibleThemes: [ContentTheme] {
        if selectedThemeId == "all" { return vm.contentThemes }
        return vm.contentThemes.filter { $0.id == selectedThemeId }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("三级内容模板库").font(.title3.bold())
                Text("一级母题 → 二级母题 → 可批量制作模板")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                if vm.isSavingSkeletons { ProgressView().controlSize(.small) }
                Button("完成") { vm.showSkeletonManager = false }
                    .keyboardShortcut(.defaultAction)
            }
            Divider()
            if let draft = Binding($vm.skeletonDraft) {
                SkeletonEditor(
                    skeleton: draft,
                    themes: vm.contentThemes,
                    subThemes: vm.contentSubThemes,
                    onCancel: { vm.skeletonDraft = nil }
                ) {
                    vm.updateSkeleton(draft.wrappedValue)
                }
                .disabled(vm.isSavingSkeletons)
            } else {
                HStack(spacing: 8) {
                    Text("启用 \(vm.enabledSkeletons.count) / \(vm.narrativeSkeletons.count) 套")
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button {
                        showAddTheme = true
                    } label: {
                        Label("新增一级母题", systemImage: "folder.badge.plus")
                    }
                    Button {
                        vm.addCustomSkeleton()
                    } label: {
                        Label("新增模板", systemImage: "plus")
                    }
                }
                // Level-1 Theme Filter Bar
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        themeFilterPill(id: "all", label: "全部母题")
                        ForEach(vm.contentThemes) { theme in
                            let allIn = vm.narrativeSkeletons.filter { ($0.themeId ?? "showroom") == theme.id }
                            let onIn = allIn.filter(\.enabled).count
                            themeFilterPill(id: theme.id, label: "\(theme.name) (\(onIn)/\(allIn.count))")
                        }
                    }
                }
                ScrollView {
                    if vm.skeletonMode == .sequential {
                        VStack(alignment: .leading, spacing: 6) {
                            if visibleThemes.contains(where: { $0.id == "tvc" }) { runwayEntry }
                            Text("顺序轮换模式：按下方 #1 → #\(vm.narrativeSkeletons.count) 顺序轮换（点击 ↑ / ↓ 调整顺序）")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            ForEach(vm.narrativeSkeletons) { skeleton in
                                row(skeleton)
                            }
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 16) {
                            ForEach(visibleThemes) { theme in
                                themeSection(theme)
                            }
                        }
                    }
                }
                .disabled(vm.isSavingSkeletons)
            }
        }
        .padding(18)
        .frame(width: 780, height: 610)
        .sheet(isPresented: $showRunway) { JadeRunwaySheet(vm: vm) }
        .sheet(isPresented: $showAddTheme) {
            VStack(alignment: .leading, spacing: 12) {
                Text("新增一级母题").font(.headline)
                TextField("母题名称（如：科普测评类 / 巡展预告类）", text: $newThemeName)
                TextField("简短说明（可选）", text: $newThemeDesc)
                Text("本母题专属 4 段结构名称（每行 1 段，留空用默认 4 段）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                TextEditor(text: $newThemeSlotsText)
                    .font(.caption)
                    .frame(height: 82)
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Color.primary.opacity(0.15)))
                HStack {
                    Spacer()
                    Button("取消") { showAddTheme = false }
                    Button("添加") {
                        let slotLabels = newThemeSlotsText.split(separator: "\n").map(String.init)
                        vm.addCustomTheme(name: newThemeName, description: newThemeDesc, slotLabels: slotLabels)
                        newThemeName = ""
                        newThemeDesc = ""
                        newThemeSlotsText = ""
                        showAddTheme = false
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(newThemeName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(18)
            .frame(width: 410)
        }
        .sheet(isPresented: Binding(
            get: { addSubThemeParentId != nil },
            set: { if !$0 { addSubThemeParentId = nil } }
        )) {
            VStack(alignment: .leading, spacing: 12) {
                Text("新增二级母题").font(.headline)
                TextField("二级母题名称（如：顾问带逛类 / 闺蜜对戏类）", text: $newSubThemeName)
                Picker("默认视角", selection: $newSubThemeRole) {
                    ForEach(roleModeOptions, id: \.0) { id, label in Text(label).tag(id) }
                }
                HStack {
                    Spacer()
                    Button("取消") { addSubThemeParentId = nil }
                    Button("添加") {
                        if let pid = addSubThemeParentId {
                            vm.addCustomSubTheme(themeId: pid, name: newSubThemeName, roleMode: newSubThemeRole)
                        }
                        newSubThemeName = ""
                        newSubThemeRole = "any"
                        addSubThemeParentId = nil
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(newSubThemeName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(18)
            .frame(width: 380)
        }
        .confirmationDialog(
            "删除自定义模板？",
            isPresented: Binding(
                get: { vm.skeletonPendingDeleteId != nil },
                set: { if !$0 { vm.skeletonPendingDeleteId = nil } }
            ),
            titleVisibility: .visible
        ) {
            if let id = vm.skeletonPendingDeleteId {
                Button("删除 \(id)", role: .destructive) { vm.deleteCustomSkeleton(id) }
            }
        }
    }

    private func themeFilterPill(id: String, label: String) -> some View {
        let selected = selectedThemeId == id
        return Button {
            selectedThemeId = id
        } label: {
            Text(label)
                .font(.caption.weight(selected ? .semibold : .regular))
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .foregroundStyle(selected ? .white : .primary)
                .background(selected ? Color.accentColor : Color(nsColor: .controlBackgroundColor), in: Capsule())
        }
        .buttonStyle(.plain)
    }

    private var runwayEntry: some View {
        Button { showRunway = true } label: {
            HStack {
                Label("TVC · 新中式高定汉服珠宝翡翠走秀", systemImage: "film.stack")
                    .fontWeight(.semibold)
                Text("自选画幅与时长  ·  随机或手动排序").foregroundStyle(.secondary)
                Spacer()
                Text("打开制作").foregroundStyle(.teal)
                Image(systemName: "chevron.right")
            }
            .padding(9)
            .background(.teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 7))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func themeSection(_ theme: ContentTheme) -> some View {
        let themeTemplates = vm.narrativeSkeletons.filter { ($0.themeId ?? "showroom") == theme.id }
        let subs = vm.contentSubThemes.filter { $0.themeId == theme.id }
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("一级母题 · \(theme.name)").font(.headline)
                if !theme.description.isEmpty {
                    Text(theme.description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                Spacer()
                Button("全选") { vm.setThemeEnabled(theme.id, enabled: true) }
                Button("全停") { vm.setThemeEnabled(theme.id, enabled: false) }
                Button {
                    addSubThemeParentId = theme.id
                } label: {
                    Label("新增二级", systemImage: "plus")
                }
            }
            if theme.id == "tvc" { runwayEntry }
            ForEach(subs) { sub in
                let members = themeTemplates.filter { ($0.subThemeId ?? "") == sub.id }
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 6) {
                        Text("└ \(sub.name)")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.primary)
                        Text("(\(members.filter(\.enabled).count)/\(members.count))")
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                        Spacer()
                        if !members.isEmpty {
                            Button("全选子类") { vm.setSubThemeEnabled(sub.id, enabled: true) }
                                .font(.caption2)
                            Button("全停子类") { vm.setSubThemeEnabled(sub.id, enabled: false) }
                                .font(.caption2)
                        }
                    }
                    if members.isEmpty {
                        Text("暂无模板，可点击右上角「新增模板」归入此二级母题")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                            .padding(.leading, 14)
                    } else {
                        ForEach(members) { skeleton in row(skeleton) }
                    }
                }
                .padding(.leading, 8)
            }
            // Catch any templates under this theme whose subThemeId wasn't listed above
            let knownSubIds = Set(subs.map(\.id))
            let uncategorized = themeTemplates.filter { !knownSubIds.contains($0.subThemeId ?? "") }
            if !uncategorized.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    Text("└ 其他模板").font(.subheadline.weight(.semibold))
                    ForEach(uncategorized) { skeleton in row(skeleton) }
                }
                .padding(.leading, 8)
            }
        }
        .padding(10)
        .background(Color(nsColor: .windowBackgroundColor).opacity(0.6), in: RoundedRectangle(cornerRadius: 9))
        .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(Color.primary.opacity(0.06)))
    }

    private func row(_ skeleton: NarrativeSkeleton) -> some View {
        let index = vm.narrativeSkeletons.firstIndex(of: skeleton) ?? 0
        let enabledIndex = vm.enabledSkeletons.firstIndex(of: skeleton)
        let isNext = vm.skeletonMode == .sequential && enabledIndex == vm.skeletonNextIndex
        return HStack(spacing: 8) {
            Toggle("启用 \(skeleton.name)", isOn: Binding(
                get: { skeleton.enabled },
                set: { _ in vm.toggleSkeletonEnabled(skeleton.id) }
            ))
            .toggleStyle(.checkbox)
            .labelsHidden()
            SkeletonChip(text: "\(skeleton.id) \(skeleton.name)", family: skeleton.family)
            Text(skeleton.copyBlueprint?.slot_1.isEmpty == false ? (skeleton.copyBlueprint?.slot_1 ?? skeleton.mechanism) : skeleton.mechanism)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .help(skeleton.mechanism)
            Spacer(minLength: 0)
            if vm.skeletonMode == .sequential {
                Button { vm.moveSkeleton(skeleton.id, by: -1) } label: {
                    Image(systemName: "arrow.up").accessibilityLabel("上移")
                }
                .disabled(index == 0)
                Button { vm.moveSkeleton(skeleton.id, by: 1) } label: {
                    Image(systemName: "arrow.down").accessibilityLabel("下移")
                }
                .disabled(index >= vm.narrativeSkeletons.count - 1)
                Button(isNext ? "下条" : "下条用这套") {
                    if let enabledIndex { vm.setSkeletonStartIndex(enabledIndex) }
                }
                .disabled(enabledIndex == nil || isNext)
            }
            Button("编辑") { vm.skeletonDraft = skeleton }
            if skeleton.isCustom {
                Button(role: .destructive) { vm.skeletonPendingDeleteId = skeleton.id } label: {
                    Image(systemName: "trash").accessibilityLabel("删除 \(skeleton.name)")
                }
            }
        }
        .controlSize(.small)
        .padding(7)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 7))
    }
}

private struct SkeletonEditor: View {
    @Binding var skeleton: NarrativeSkeleton
    let themes: [ContentTheme]
    let subThemes: [ContentSubTheme]
    let onCancel: () -> Void
    let onSave: () -> Void

    private var activeThemeId: String { skeleton.themeId ?? themes.first?.id ?? "showroom" }
    private var activeTheme: ContentTheme? { themes.first { $0.id == activeThemeId } }
    private var matchingSubThemes: [ContentSubTheme] {
        subThemes.filter { $0.themeId == activeThemeId }
    }
    private var slotLabels: [String] {
        if let defs = activeTheme?.blueprintSlots, defs.count >= 4 {
            return defs.prefix(4).map(\.label)
        }
        switch activeThemeId {
        case "drama":
            return ["第一幕 · 人物关系与冲突起势", "第二幕 · 矛盾升级与剧情推进", "第三幕 · 核心反转或情感爆发", "第四幕 · 爽点余韵与软带品牌"]
        case "tvc":
            return ["第一镜 · 开篇视觉意象与氛围定调", "第二镜 · 光影质感与情绪递进", "第三镜 · 单品/品牌高光主张", "第四镜 · 克制落版与品牌印记"]
        default:
            return ["0–3s 抓停钩子", "3–10s 破题反差", "10–20s 展厅/实拍证据", "结尾获客收口"]
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(skeleton.id) · \(skeleton.name.isEmpty ? "新增批量内容模板" : skeleton.name)")
                .font(.headline)
            Form {
                Section("母题归属与基本设置") {
                    TextField("模板名称", text: $skeleton.name)
                    TextField("短标签", text: $skeleton.shortTag)
                    Picker("一级母题", selection: Binding(
                        get: { activeThemeId },
                        set: { newTheme in
                            skeleton.themeId = newTheme
                            if let firstSub = subThemes.first(where: { $0.themeId == newTheme }) {
                                skeleton.subThemeId = firstSub.id
                                skeleton.roleMode = firstSub.roleMode
                            }
                        }
                    )) {
                        ForEach(themes) { t in Text(t.name).tag(t.id) }
                    }
                    Picker("二级母题", selection: Binding(
                        get: { skeleton.subThemeId ?? matchingSubThemes.first?.id ?? "" },
                        set: { newSub in
                            skeleton.subThemeId = newSub
                            if let sub = subThemes.first(where: { $0.id == newSub }) {
                                skeleton.roleMode = sub.roleMode
                            }
                        }
                    )) {
                        ForEach(matchingSubThemes) { st in Text(st.name).tag(st.id) }
                    }
                    Picker("角色视角", selection: Binding(
                        get: { skeleton.roleMode ?? "any" },
                        set: { skeleton.roleMode = $0 }
                    )) {
                        ForEach(roleModeOptions, id: \.0) { id, label in Text(label).tag(id) }
                    }
                    Picker("标签色系", selection: $skeleton.family) {
                        ForEach(skeletonFamilies, id: \.0) { id, title in Text("\(id) · \(title)").tag(id) }
                    }
                }
                Section("【\(activeTheme?.name ?? "当前母题")】专属结构公式（支持 {地区大名}）") {
                    TextField("核心机制简介", text: $skeleton.mechanism, axis: .vertical)
                    TextField(slotLabels[0], text: blueprintBinding(\.slot_1), axis: .vertical)
                    TextField(slotLabels[1], text: blueprintBinding(\.slot_2), axis: .vertical)
                    TextField(slotLabels[2], text: blueprintBinding(\.slot_3), axis: .vertical)
                    TextField(slotLabels[3], text: blueprintBinding(\.slot_4), axis: .vertical)
                }
                Section("配套分镜镜头公式（Stage-2 自动联动）") {
                    TextField("镜头节奏与切镜公式", text: visualBinding(\.shotFormula), axis: .vertical)
                    TextField("货品参考图展示重点", text: visualBinding(\.productFocus), axis: .vertical)
                }
                Section("兼容底层字段（高级）") {
                    TextField("客人动机", text: $skeleton.guestLogic.motive, axis: .vertical)
                    TextField("客人张力", text: $skeleton.guestLogic.tension, axis: .vertical)
                    TextField("亲眼证据", text: $skeleton.guestLogic.evidence, axis: .vertical)
                    TextField("情绪变化", text: $skeleton.guestLogic.emotionArc, axis: .vertical)
                    TextField("转身理由", text: $skeleton.pivotLogic.turningReason, axis: .vertical)
                    choices("转身手法", options: skeletonPivots, selection: $skeleton.pivotLogic.preferredDevices)
                    TextField("代言承诺", text: $skeleton.spokespersonLogic.promise, axis: .vertical)
                    TextField("信任杠杆（每行一条）", text: lines($skeleton.spokespersonLogic.preferredTrustLevers), axis: .vertical)
                    choices("行动意图", options: skeletonCTAs, selection: $skeleton.spokespersonLogic.ctaIntent)
                    TextField("编剧发问（每行一条）", text: lines($skeleton.generatorQuestions), axis: .vertical)
                }
            }
            .formStyle(.grouped)
            HStack {
                Spacer()
                Button("取消", action: onCancel)
                Button("保存模板", action: onSave)
                    .buttonStyle(.borderedProminent)
                    .disabled(skeleton.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    private func blueprintBinding(_ keyPath: WritableKeyPath<NarrativeSkeleton.CopyBlueprint, String>) -> Binding<String> {
        Binding(
            get: { (skeleton.copyBlueprint ?? NarrativeSkeleton.CopyBlueprint())[keyPath: keyPath] },
            set: { newVal in
                var bp = skeleton.copyBlueprint ?? NarrativeSkeleton.CopyBlueprint()
                bp[keyPath: keyPath] = newVal
                skeleton.copyBlueprint = bp
            }
        )
    }

    private func visualBinding(_ keyPath: WritableKeyPath<NarrativeSkeleton.VisualBlueprint, String>) -> Binding<String> {
        Binding(
            get: { (skeleton.visualBlueprint ?? NarrativeSkeleton.VisualBlueprint())[keyPath: keyPath] },
            set: { newVal in
                var vb = skeleton.visualBlueprint ?? NarrativeSkeleton.VisualBlueprint()
                vb[keyPath: keyPath] = newVal
                skeleton.visualBlueprint = vb
            }
        )
    }

    private func lines(_ values: Binding<[String]>) -> Binding<String> {
        Binding(
            get: { values.wrappedValue.joined(separator: "\n") },
            set: { values.wrappedValue = $0.split(separator: "\n", omittingEmptySubsequences: false).map(String.init) }
        )
    }

    private func choices(_ title: String, options: [(String, String)], selection: Binding<[String]>) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 95), spacing: 5)], alignment: .leading, spacing: 5) {
                ForEach(options, id: \.0) { id, label in
                    Toggle(label, isOn: Binding(
                        get: { selection.wrappedValue.contains(id) },
                        set: { enabled in
                            if enabled, !selection.wrappedValue.contains(id) {
                                selection.wrappedValue.append(id)
                            } else if !enabled, selection.wrappedValue.count > 1 {
                                selection.wrappedValue.removeAll { $0 == id }
                            }
                        }
                    ))
                    .toggleStyle(.checkbox)
                }
            }
        }
    }
}
