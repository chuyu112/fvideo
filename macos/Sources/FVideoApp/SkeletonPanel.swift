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

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Label("叙事骨架库", systemImage: "film.stack")
                    .font(.subheadline.bold())
                Spacer(minLength: 4)
                Text("\(vm.enabledSkeletons.count) 套启用")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                Button("管理") { vm.openSkeletonManager() }
                Button { vm.addCustomSkeleton() } label: { Label("新增", systemImage: "plus") }
            }
            HStack(spacing: 7) {
                Picker("骨架调度", selection: Binding(get: { vm.skeletonMode }, set: vm.setSkeletonMode)) {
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
                Text("启用一套骨架后即可创作文案")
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
    }
}

private struct SkeletonManagerSheet: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("叙事骨架库").font(.title3.bold())
                Spacer()
                if vm.isSavingSkeletons { ProgressView().controlSize(.small) }
                Button("完成") { vm.showSkeletonManager = false }
                    .keyboardShortcut(.defaultAction)
            }
            Divider()
            if let draft = Binding($vm.skeletonDraft) {
                SkeletonEditor(skeleton: draft, onCancel: { vm.skeletonDraft = nil }) {
                    vm.updateSkeleton(draft.wrappedValue)
                }
                .disabled(vm.isSavingSkeletons)
            } else {
                HStack {
                    Text("启用 \(vm.enabledSkeletons.count) / \(vm.narrativeSkeletons.count) 套")
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button {
                        vm.addCustomSkeleton()
                    } label: {
                        Label("新增骨架", systemImage: "plus")
                    }
                }
                ScrollView {
                    if vm.skeletonMode == .sequential {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("按下方 #1 → #\(vm.narrativeSkeletons.count) 顺序轮换（点击 ↑ / ↓ 实时调整先后顺序）")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            ForEach(vm.narrativeSkeletons) { skeleton in
                                row(skeleton)
                            }
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 15) {
                            ForEach(skeletonFamilies, id: \.0) { family, title in
                                let members = vm.narrativeSkeletons.filter { $0.family == family }
                                if !members.isEmpty {
                                    VStack(alignment: .leading, spacing: 5) {
                                        Text("\(family) · \(title)").font(.headline)
                                        ForEach(members) { skeleton in row(skeleton) }
                                    }
                                }
                            }
                        }
                    }
                }
                .disabled(vm.isSavingSkeletons)
            }
        }
        .padding(18)
        .frame(width: 705, height: 570)
        .confirmationDialog(
            "删除自定义骨架？",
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

    private func row(_ skeleton: NarrativeSkeleton) -> some View {
        let index = vm.narrativeSkeletons.firstIndex(of: skeleton) ?? 0
        let enabledIndex = vm.enabledSkeletons.firstIndex(of: skeleton)
        let isNext = vm.skeletonMode == .sequential && enabledIndex == vm.skeletonNextIndex
        return HStack(spacing: 9) {
            Toggle("启用 \(skeleton.name)", isOn: Binding(
                get: { skeleton.enabled },
                set: { _ in vm.toggleSkeletonEnabled(skeleton.id) }
            ))
            .toggleStyle(.checkbox)
            .labelsHidden()
            Text("#\(index + 1)")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
                .frame(width: 28, alignment: .trailing)
            SkeletonChip(text: "\(skeleton.id) \(skeleton.name)", family: skeleton.family)
            Text(skeleton.mechanism)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .help(skeleton.mechanism)
            Spacer(minLength: 0)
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
    let onCancel: () -> Void
    let onSave: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(skeleton.id) · \(skeleton.name.isEmpty ? "新增骨架" : skeleton.name)")
                .font(.headline)
            Form {
                Section("基本信息") {
                    TextField("名称", text: $skeleton.name)
                    TextField("短标签", text: $skeleton.shortTag)
                    Picker("心理家族", selection: $skeleton.family) {
                        ForEach(skeletonFamilies, id: \.0) { id, title in Text("\(id) · \(title)").tag(id) }
                    }
                    Picker("品牌露出", selection: $skeleton.brandRevealPolicy) {
                        Text("客人段早露").tag("early")
                        Text("转身揭晓").tag("pivot")
                        Text("皆可").tag("either")
                    }
                    Toggle("允许本市场超级代号", isOn: $skeleton.allowSuperCodename)
                }
                Section("叙事逻辑") {
                    TextField("心理机制", text: $skeleton.mechanism, axis: .vertical)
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
                Button("保存骨架", action: onSave)
                    .buttonStyle(.borderedProminent)
                    .disabled(skeleton.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    private func lines(_ array: Binding<[String]>) -> Binding<String> {
        Binding(get: { array.wrappedValue.joined(separator: "\n") }, set: { value in
            array.wrappedValue = value.components(separatedBy: .newlines)
        })
    }

    private func choices(_ title: String, options: [(String, String)], selection: Binding<[String]>) -> some View {
        Menu(title) {
            ForEach(options, id: \.0) { id, name in
                Toggle(name, isOn: Binding(
                    get: { selection.wrappedValue.contains(id) },
                    set: { enabled in
                        if enabled { selection.wrappedValue.append(id) }
                        else { selection.wrappedValue.removeAll { $0 == id } }
                    }
                ))
            }
        }
    }
}
