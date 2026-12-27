import SwiftUI

/// The selected source guides writing only. Production settings stay in the existing panels.
struct CreationModePanel: View {
    @ObservedObject var vm: AppViewModel
    let openLibrary: () -> Void
    @State private var expanded = false

    private static let axes = ["hook", "pace", "conversion"]

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Label("创作模式", systemImage: "wand.and.stars")
                .font(.headline)
            Picker("创作模式", selection: $vm.creationMode) {
                Text("自由文案").tag(CreationMode.free)
                Text("模板创作").tag(CreationMode.template)
                Text("爆款仿创").tag(CreationMode.remix)
            }
            .labelsHidden()
            .pickerStyle(.segmented)

            if vm.creationMode == .free {
                Label("只选地点，自动选题写文案", systemImage: "lightbulb")
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(Color.accentColor)
                Text("写稿前会多调用一轮模型，结合参考案例、当地时节和近期选题挑选新角度。可在任务里查看选题依据。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if vm.creationMode == .remix {
                Divider()
                source
                if !vm.jadeReferenceError.isEmpty {
                    Label(vm.jadeReferenceError, systemImage: "exclamationmark.triangle")
                        .font(.caption)
                        .foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                }
                options
            }
        }
        .onChange(of: vm.jadeReference?.id) { _ in expanded = false }
        .padding(12)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.primary.opacity(0.08)))
    }

    @ViewBuilder
    private var source: some View {
        if vm.jadeReferenceLoading {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("正在读取参考片…").font(.caption).foregroundStyle(.secondary)
            }
        } else if let reference = vm.jadeReference {
            referenceInfo(reference)
        } else {
            Button(action: openLibrary) {
                Label("选择爆款模板", systemImage: "film.stack")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .tint(.teal)
            .help("打开视频拆解库，选中原片后点“用这条仿创”")
        }

        if vm.jadeReference == nil || ["P04", "N04"].contains(vm.jadeReference?.id ?? "") {
            HStack(spacing: 7) {
                Label("蜜雪冰城", systemImage: "star.fill")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.secondary)
                Spacer(minLength: 0)
                shortcut("P04", name: "长版")
                shortcut("N04", name: "短版")
            }
            .disabled(vm.jadeReferenceLoading)
        }
    }

    @ViewBuilder
    private func shortcut(_ id: String, name: String) -> some View {
        let active = vm.jadeReference?.id == id && vm.jadeReferenceError.isEmpty
        if active {
            Label("\(id) \(name)", systemImage: "checkmark")
                .font(.caption.weight(.medium).monospacedDigit())
                .foregroundStyle(.teal)
                .frame(width: 88, height: 20)
                .background(.teal.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                .accessibilityAddTraits(.isSelected)
        } else {
            Button {
                vm.useJadeReference(id: id)
            } label: {
                Text("\(id) \(name)")
                    .font(.caption.weight(.medium).monospacedDigit())
                    .frame(minWidth: 68)
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .accessibilityLabel("蜜雪冰城\(name) \(id)")
            .help("使用「翡翠界蜜雪冰城」\(name)作为仿创参考")
        }
    }

    private func referenceInfo(_ ref: JadeReference) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 9) {
                JadeCover(path: ref.cover)
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .top, spacing: 5) {
                        Text(ref.title.isEmpty ? ref.id : ref.title)
                            .font(.subheadline.bold())
                            .lineLimit(expanded ? nil : 2)
                            .fixedSize(horizontal: false, vertical: true)
                            .help(ref.title)
                        Spacer(minLength: 0)
                        Button("换片", action: openLibrary)
                            .buttonStyle(.link)
                            .font(.caption)
                            .fixedSize()
                    }
                    HStack(spacing: 4) {
                        if ref.featured {
                            Image(systemName: "star.fill").foregroundStyle(.orange)
                        }
                        Text([ref.id, ref.author, ref.region, ref.versionLabel].filter { !$0.isEmpty }.joined(separator: " · "))
                            .lineLimit(1)
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    HStack(spacing: 6) {
                        Text(String(format: "%.1f 秒 · %d 镜", ref.duration, ref.shotCount))
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                        Spacer(minLength: 0)
                        Button {
                            expanded.toggle()
                        } label: {
                            HStack(spacing: 3) {
                                Text(expanded ? "收起" : "展开拆解")
                                Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            }
                        }
                        .buttonStyle(.link)
                    }
                    .font(.caption)
                }
            }
            if expanded { excerpt("开场", text: ref.opening) }
            excerpt("结构", text: ref.structure)
            if expanded { excerpt("收口", text: ref.cta) }
        }
    }

    @ViewBuilder
    private func excerpt(_ title: String, text: String) -> some View {
        if !text.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                Text(title).foregroundStyle(.secondary).fixedSize()
                Text(text)
                    .lineLimit(expanded ? nil : 2)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            .font(.caption)
        }
    }

    private var options: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 5) {
                Text("借鉴维度").foregroundStyle(.secondary)
                Spacer(minLength: 0)
                axis("hook", label: "开场钩子")
                Spacer(minLength: 0)
                axis("pace", label: "镜头节奏")
                Spacer(minLength: 0)
                axis("conversion", label: "转化引导")
            }
            HStack(spacing: 12) {
                Text("转化目标").foregroundStyle(.secondary)
                Spacer(minLength: 0)
                Picker("转化目标", selection: $vm.jadeGoal) {
                    ForEach(["评论", "询价", "到店"], id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .pickerStyle(.segmented)
            }
        }
        .font(.caption)
        .controlSize(.small)
        .onAppear {
            if vm.jadeAxes.isDisjoint(with: Self.axes) { vm.jadeAxes.insert("hook") }
        }
    }

    private func axis(_ id: String, label: String) -> some View {
        let last = vm.jadeAxes.contains(id) && vm.jadeAxes.intersection(Self.axes).count == 1
        return Toggle(label, isOn: Binding(
            get: { vm.jadeAxes.contains(id) },
            set: { enabled in
                if enabled { vm.jadeAxes.insert(id) }
                else if vm.jadeAxes.intersection(Self.axes).count > 1 { vm.jadeAxes.remove(id) }
            }
        ))
        .toggleStyle(.checkbox)
        .fixedSize()
        .disabled(last)
        .help(last ? "请至少保留一个借鉴维度" : "借鉴参考片的\(label)")
    }
}

private struct JadeCover: View {
    let path: String
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            if let image {
                Image(nsImage: image).resizable().scaledToFill()
            } else {
                Color.teal.opacity(0.1)
                Image(systemName: "film").foregroundStyle(.teal)
            }
        }
        .frame(width: 44, height: 72)
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .accessibilityHidden(true)
        .task(id: path) {
            image = nil
            guard path.hasPrefix("/frame/"),
                  let url = URL(string: path, relativeTo: VideoLabService.base)?.absoluteURL,
                  url.path.hasPrefix("/frame/"), VideoLabService.isLocal(url),
                  let data = try? await VideoLabService.get(url, timeout: 6), !Task.isCancelled else { return }
            image = NSImage(data: data)
        }
    }
}
