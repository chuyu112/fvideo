import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ReferencePanel: View {
    @ObservedObject var vm: AppViewModel

    private let imageColumns = [
        GridItem(.flexible(), spacing: 10),
        GridItem(.flexible(), spacing: 10)
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("参考资产与花花衣柜", systemImage: "lock.shield.fill")
                    .font(.headline)
                Spacer()
                Text("\(vm.lockedSlotCount)/4")
                    .font(.caption.monospacedDigit().bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(vm.allFourReferencesLocked ? Color.green.opacity(0.18) : Color.orange.opacity(0.18))
                    .foregroundColor(vm.allFourReferencesLocked ? .green : .orange)
                    .clipShape(Capsule())
            }

            // 1. Protagonist Wardrobe (花花衣柜 — multi-outfit + Seedream AI Try-On + sequential/random)
            WardrobePanelCard(vm: vm)

            // 2. Shared Scene Image Slots (门头 + 大厅)
            LazyVGrid(columns: imageColumns, spacing: 10) {
                ReferenceSlotCard(slot: .storefront, vm: vm)
                ReferenceSlotCard(slot: .lobby, vm: vm)
            }

            // 3. Shared Reference Audio Slot (full-width compact row)
            AudioReferenceCard(vm: vm)
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .sheet(isPresented: $vm.showWardrobeManager) {
            WardrobeManagerSheet(vm: vm)
        }
    }
}

private struct WardrobePanelCard: View {
    @ObservedObject var vm: AppViewModel

    private var hasOutfits: Bool { !vm.wardrobeOutfits.isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            // Title Row
            HStack(spacing: 5) {
                Image(systemName: "tshirt.fill")
                    .foregroundColor(hasOutfits ? .accentColor : .secondary)
                    .font(.caption)
                Text("花花衣柜")
                    .font(.subheadline.bold())
                Text("\(vm.wardrobeOutfits.count) 套")
                    .font(.system(size: 10, weight: .bold).monospacedDigit())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 1.5)
                    .background(hasOutfits ? Color.green.opacity(0.16) : Color.orange.opacity(0.16))
                    .foregroundColor(hasOutfits ? .green : .orange)
                    .clipShape(Capsule())

                Spacer()

                Button(action: { vm.openWardrobeTryOnStudio() }) {
                    HStack(spacing: 3) {
                        Image(systemName: "sparkles")
                            .font(.system(size: 9.5, weight: .bold))
                        Text("AI换装")
                            .font(.system(size: 10, weight: .bold))
                    }
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2.5)
                    .background(Color.purple.opacity(0.15))
                    .foregroundColor(.purple)
                    .clipShape(Capsule())
                }
                .buttonStyle(.plain)
                .help("上传衣服图并用 Seedream 等模型生成花花新穿搭角色图")

                Button(action: openWardrobePicker) {
                    Text("+导入")
                        .font(.system(size: 10.5, weight: .medium))
                }
                .buttonStyle(.link)

                if hasOutfits {
                    Button("管理") {
                        vm.openWardrobeManagerList()
                    }
                    .font(.system(size: 10.5))
                    .buttonStyle(.link)
                }
            }

            // Mode Switcher Row: 顺序轮换 vs 随机穿搭
            HStack(spacing: 6) {
                Picker("", selection: Binding(
                    get: { vm.wardrobeMode },
                    set: { vm.setWardrobeMode($0) }
                )) {
                    ForEach(WardrobeMode.allCases) { mode in
                        Text(mode.title).tag(mode)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .controlSize(.small)

                if vm.wardrobeOutfits.count >= 2 {
                    if vm.wardrobeMode == .random {
                        Button(action: { vm.reshuffleWardrobeForCurrentBatch() }) {
                            HStack(spacing: 3) {
                                Image(systemName: "shuffle")
                                    .font(.system(size: 10, weight: .bold))
                                Text("重抽")
                                    .font(.system(size: 10, weight: .semibold))
                            }
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3.5)
                            .background(Color.purple.opacity(0.14))
                            .foregroundColor(.purple)
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                        }
                        .buttonStyle(.plain)
                        .disabled(vm.isRunningADK)
                        .help("为当前未生成队列重新随机分配花花穿搭")
                    } else {
                        Button(action: {
                            if vm.wardrobeNextIndex != 0 {
                                vm.setWardrobeStartIndex(0)
                            } else {
                                vm.openWardrobeManagerList()
                            }
                        }) {
                            Text("下套#\(vm.wardrobeNextIndex + 1)")
                                .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                .padding(.horizontal, 6)
                                .padding(.vertical, 3.5)
                                .background(Color.accentColor.opacity(0.13))
                                .foregroundColor(.accentColor)
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                        }
                        .buttonStyle(.plain)
                        .help(vm.wardrobeNextIndex != 0 ? "点击重置顺序从 #1 开始" : "点击管理穿搭顺序")
                    }
                }
            }

            // Outfit Strip / Multi-file Drop Zone
            ZStack {
                RoundedRectangle(cornerRadius: 8)
                    .fill(vm.isWardrobeTargeted ? Color.accentColor.opacity(0.14) : Color(NSColor.windowBackgroundColor))
                    .overlay(
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(
                                vm.isWardrobeTargeted
                                    ? Color.accentColor
                                    : (hasOutfits ? Color.green.opacity(0.45) : Color.secondary.opacity(0.25)),
                                style: StrokeStyle(lineWidth: vm.isWardrobeTargeted ? 2 : 1, dash: hasOutfits ? [] : [4])
                            )
                    )

                if vm.wardrobeOutfits.isEmpty {
                    VStack(spacing: 4) {
                        Image(systemName: "photo.stack.fill")
                            .font(.title3)
                            .foregroundColor(.secondary)
                        Text("拖拽花花角色图，或点「✨AI换装」上传衣服生图")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(.horizontal, 8)
                    .frame(maxWidth: .infinity)
                    .frame(height: 82)
                    .contentShape(Rectangle())
                    .onTapGesture { openWardrobePicker() }
                } else {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                                let isNext = vm.wardrobeMode == .sequential
                                    && vm.wardrobeOutfits.count > 1
                                    && idx == vm.wardrobeNextIndex
                                WardrobeThumbTile(
                                    index: idx + 1,
                                    outfit: outfit,
                                    isNextSequential: isNext,
                                    onTap: { vm.openWardrobeManagerList() },
                                    onDelete: { vm.removeWardrobeOutfit(id: outfit.id) }
                                )
                            }

                            Button(action: { vm.openWardrobeTryOnStudio() }) {
                                VStack(spacing: 4) {
                                    Image(systemName: "sparkles")
                                        .font(.system(size: 16, weight: .bold))
                                        .foregroundColor(.purple)
                                    Text("AI换装")
                                        .font(.system(size: 9.5, weight: .semibold))
                                        .foregroundColor(.purple)
                                }
                                .frame(width: 52, height: 86)
                                .background(Color.purple.opacity(0.08))
                                .clipShape(RoundedRectangle(cornerRadius: 7))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 7)
                                        .strokeBorder(Color.purple.opacity(0.35), style: StrokeStyle(lineWidth: 1, dash: [3]))
                                )
                            }
                            .buttonStyle(.plain)
                            .help("上传衣服图，用 Seedream 等模型生成新穿搭角色图")
                        }
                        .padding(6)
                    }
                    .frame(height: 98)
                }
            }
            .onDrop(
                of: [UTType.fileURL],
                isTargeted: $vm.isWardrobeTargeted
            ) { providers in
                handleMultiImageDrop(providers) { urls in
                    vm.addWardrobeOutfits(urls: urls)
                }
            }

            HStack {
                Text("图1 · 每条视频自动切换 1 套穿搭 · 支持 Seedream AI 换装")
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                Spacer()
            }
        }
        .padding(8)
        .background(Color(NSColor.textBackgroundColor).opacity(0.55))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private func openWardrobePicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.title = "导入已有花花穿搭角色图（可多选）"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, !panel.urls.isEmpty {
            vm.addWardrobeOutfits(urls: panel.urls)
        }
    }
}

private func handleMultiImageDrop(
    _ providers: [NSItemProvider],
    onComplete: @escaping @MainActor ([URL]) -> Void
) -> Bool {
    let fileProviders = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
    guard !fileProviders.isEmpty else { return false }

    let group = DispatchGroup()
    let lock = NSLock()
    var collected: [URL] = []

    for provider in fileProviders {
        group.enter()
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            defer { group.leave() }
            if let data = item as? Data,
               let url = URL(dataRepresentation: data, relativeTo: nil) {
                lock.lock()
                collected.append(url)
                lock.unlock()
            }
        }
    }

    group.notify(queue: .main) {
        let sorted = collected.sorted {
            $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending
        }
        Task { @MainActor in
            onComplete(sorted)
        }
    }
    return true
}

private struct WardrobeThumbTile: View {
    let index: Int
    let outfit: WardrobeOutfit
    let isNextSequential: Bool
    let onTap: () -> Void
    let onDelete: () -> Void

    var body: some View {
        VStack(spacing: 3) {
            ZStack(alignment: .top) {
                if let nsImg = NSImage(contentsOfFile: outfit.path) {
                    Image(nsImage: nsImg)
                        .resizable()
                        .scaledToFill()
                        .frame(width: 62, height: 68)
                        .clipped()
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                } else {
                    RoundedRectangle(cornerRadius: 7)
                        .fill(Color.secondary.opacity(0.15))
                        .frame(width: 62, height: 68)
                        .overlay(Image(systemName: "photo").foregroundColor(.secondary))
                }

                VStack {
                    HStack {
                        Text("\(index)")
                            .font(.system(size: 9, weight: .bold).monospacedDigit())
                            .foregroundColor(.white)
                            .padding(.horizontal, 4.5)
                            .padding(.vertical, 1)
                            .background(isNextSequential ? Color.accentColor : Color.black.opacity(0.62))
                            .clipShape(Capsule())

                        Spacer()

                        Button(action: onDelete) {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 13))
                                .foregroundStyle(.white, Color.black.opacity(0.65))
                        }
                        .buttonStyle(.plain)
                        .help("删除此穿搭")
                    }
                    Spacer()
                    if outfit.generatedByModel != nil {
                        HStack {
                            Spacer()
                            Image(systemName: "sparkles")
                                .font(.system(size: 8.5, weight: .bold))
                                .foregroundColor(.white)
                                .padding(3)
                                .background(Color.purple.opacity(0.85))
                                .clipShape(Circle())
                        }
                    }
                }
                .padding(3)
            }
            .frame(width: 62, height: 68)
            .overlay(
                RoundedRectangle(cornerRadius: 7)
                    .stroke(isNextSequential ? Color.accentColor : Color.primary.opacity(0.10), lineWidth: isNextSequential ? 1.5 : 0.8)
            )
            .contentShape(Rectangle())
            .onTapGesture(perform: onTap)

            Text(outfit.name)
                .font(.system(size: 9.5))
                .foregroundColor(.primary)
                .lineLimit(1)
                .frame(width: 62)
        }
    }
}

private struct WardrobeManagerSheet: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Sheet Header + Tab Switcher
            HStack(spacing: 10) {
                Label("花花衣柜 & AI 虚拟试衣间", systemImage: "tshirt.fill")
                    .font(.headline)

                Spacer()

                Picker("", selection: $vm.wardrobeSheetTab) {
                    Text("衣柜列表 (\(vm.wardrobeOutfits.count))").tag(0)
                    Text("✨ AI 换装生图").tag(1)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 240)

                Button("完成") {
                    dismiss()
                }
                .controlSize(.small)
            }

            if vm.wardrobeSheetTab == 0 {
                WardrobeListTabView(vm: vm)
            } else {
                WardrobeTryOnTabView(vm: vm)
            }
        }
        .padding(16)
        .frame(width: 680, height: 600)
    }
}

private struct WardrobeListTabView: View {
    @ObservedObject var vm: AppViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            // Mode & Action Bar
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 10) {
                    Text("换装规则")
                        .font(.caption.bold())
                        .foregroundColor(.secondary)
                    Picker("", selection: Binding(
                        get: { vm.wardrobeMode },
                        set: { vm.setWardrobeMode($0) }
                    )) {
                        ForEach(WardrobeMode.allCases) { mode in
                            Text(mode.title).tag(mode)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .frame(width: 200)

                    if vm.wardrobeMode == .sequential && vm.wardrobeOutfits.count > 1 {
                        Text("下套 #\(vm.wardrobeNextIndex + 1)")
                            .font(.caption.monospacedDigit())
                            .foregroundColor(.accentColor)
                        if vm.wardrobeNextIndex != 0 {
                            Button("重置#1") {
                                vm.setWardrobeStartIndex(0)
                            }
                            .font(.caption)
                            .buttonStyle(.link)
                        }
                    } else if vm.wardrobeMode == .random && vm.wardrobeOutfits.count > 1 {
                        Button(action: { vm.reshuffleWardrobeForCurrentBatch() }) {
                            Label("重抽队列", systemImage: "shuffle")
                                .font(.caption)
                        }
                        .controlSize(.small)
                        .disabled(vm.isRunningADK)
                    }

                    Spacer()

                    Button(action: { vm.wardrobeSheetTab = 1 }) {
                        Label("AI 换装生图", systemImage: "sparkles")
                            .font(.caption.bold())
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.purple)
                    .controlSize(.small)

                    Button(action: openWardrobePicker) {
                        Label("导入角色图", systemImage: "plus")
                            .font(.caption)
                    }
                    .controlSize(.small)
                }

                Text(
                    vm.wardrobeMode == .sequential
                        ? "顺序轮换：按列表从上到下逐条视频换装，轮完自动循环；单条视频也可在队列卡片单独改穿任意一套。"
                        : "随机穿搭：采用均衡洗牌抽取，确保每套衣服都能均匀出场且相邻两条视频不会连穿同一套。"
                )
                .font(.caption2)
                .foregroundColor(.secondary)
            }
            .padding(10)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))

            if !vm.wardrobeGenStatus.isEmpty {
                HStack(spacing: 6) {
                    if vm.isGeneratingWardrobe {
                        ProgressView().controlSize(.small)
                    } else {
                        Image(systemName: "sparkles")
                            .foregroundColor(.purple)
                            .font(.caption)
                    }
                    Text(vm.wardrobeGenStatus)
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Color.purple.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            if vm.wardrobeOutfits.isEmpty {
                VStack(spacing: 12) {
                    Spacer()
                    Image(systemName: "tshirt")
                        .font(.system(size: 38))
                        .foregroundColor(.secondary.opacity(0.6))
                    Text("衣柜里还没有花花穿搭角色图")
                        .font(.subheadline)
                        .foregroundColor(.secondary)
                    HStack(spacing: 10) {
                        Button("✨ 去 AI 换装生图（上传衣服自动生成）") {
                            vm.wardrobeSheetTab = 1
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.purple)

                        Button("直接导入已有角色图", action: openWardrobePicker)
                    }
                    Spacer()
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                            let isNext = vm.wardrobeMode == .sequential && idx == vm.wardrobeNextIndex
                            HStack(spacing: 10) {
                                Text("#\(idx + 1)")
                                    .font(.caption.bold().monospacedDigit())
                                    .foregroundColor(isNext ? .white : .secondary)
                                    .frame(width: 28, height: 22)
                                    .background(isNext ? Color.accentColor : Color.primary.opacity(0.07))
                                    .clipShape(RoundedRectangle(cornerRadius: 6))

                                if let nsImg = NSImage(contentsOfFile: outfit.path) {
                                    Image(nsImage: nsImg)
                                        .resizable()
                                        .scaledToFill()
                                        .frame(width: 52, height: 68)
                                        .clipped()
                                        .clipShape(RoundedRectangle(cornerRadius: 8))
                                } else {
                                    RoundedRectangle(cornerRadius: 8)
                                        .fill(Color.secondary.opacity(0.15))
                                        .frame(width: 52, height: 68)
                                }

                                VStack(alignment: .leading, spacing: 4) {
                                    HStack(spacing: 6) {
                                        TextField(
                                            "穿搭名称",
                                            text: Binding(
                                                get: {
                                                    vm.wardrobeOutfits.first(where: { $0.id == outfit.id })?.name ?? outfit.name
                                                },
                                                set: { newVal in
                                                    vm.renameWardrobeOutfit(id: outfit.id, newName: newVal)
                                                }
                                            )
                                        )
                                        .textFieldStyle(.roundedBorder)
                                        .font(.subheadline.bold())

                                        if let genModel = outfit.generatedByModel {
                                            Text("✨ \(genModel)")
                                                .font(.system(size: 10, weight: .semibold))
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Color.purple.opacity(0.14))
                                                .foregroundColor(.purple)
                                                .clipShape(Capsule())
                                        }

                                        if isNext && vm.wardrobeOutfits.count > 1 {
                                            Text("下一套")
                                                .font(.system(size: 10, weight: .bold))
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Color.green.opacity(0.16))
                                                .foregroundColor(.green)
                                                .clipShape(Capsule())
                                        }
                                    }

                                    HStack(spacing: 6) {
                                        if let gp = outfit.sourceGarmentPath,
                                           FileManager.default.fileExists(atPath: gp),
                                           let gImg = NSImage(contentsOfFile: gp) {
                                            Image(nsImage: gImg)
                                                .resizable()
                                                .scaledToFill()
                                                .frame(width: 16, height: 16)
                                                .clipped()
                                                .clipShape(RoundedRectangle(cornerRadius: 3))
                                            Text("由衣服图换装生成")
                                                .font(.caption2)
                                                .foregroundColor(.secondary)
                                        } else {
                                            Text(outfit.filename)
                                                .font(.caption2.monospaced())
                                                .foregroundColor(.secondary)
                                                .lineLimit(1)
                                        }
                                    }
                                }

                                Spacer()

                                if (outfit.sourceGarmentPath != nil || (outfit.sourceDesc != nil && !(outfit.sourceDesc?.isEmpty ?? true))) {
                                    Button("重生成") {
                                        vm.regenerateOutfitWithCurrentModel(outfit)
                                    }
                                    .font(.caption2)
                                    .controlSize(.small)
                                    .disabled(vm.isGeneratingWardrobe)
                                    .help("用当前选中的生图模型（\(vm.currentImageModelSpec.name)）重新生成该套穿搭")
                                }

                                if vm.wardrobeMode == .sequential && !isNext && vm.wardrobeOutfits.count > 1 {
                                    Button("设为下套") {
                                        vm.setWardrobeStartIndex(idx)
                                    }
                                    .font(.caption2)
                                    .controlSize(.small)
                                }

                                HStack(spacing: 4) {
                                    Button(action: { vm.moveWardrobeOutfit(id: outfit.id, offset: -1) }) {
                                        Image(systemName: "arrow.up").font(.caption)
                                    }
                                    .disabled(idx == 0)
                                    .controlSize(.small)

                                    Button(action: { vm.moveWardrobeOutfit(id: outfit.id, offset: 1) }) {
                                        Image(systemName: "arrow.down").font(.caption)
                                    }
                                    .disabled(idx == vm.wardrobeOutfits.count - 1)
                                    .controlSize(.small)

                                    Button(action: { vm.removeWardrobeOutfit(id: outfit.id) }) {
                                        Image(systemName: "trash").font(.caption).foregroundColor(.red)
                                    }
                                    .controlSize(.small)
                                }
                            }
                            .padding(8)
                            .background(Color(NSColor.controlBackgroundColor))
                            .clipShape(RoundedRectangle(cornerRadius: 10))
                            .overlay(
                                RoundedRectangle(cornerRadius: 10)
                                    .stroke(isNext ? Color.accentColor.opacity(0.45) : Color.primary.opacity(0.08), lineWidth: 1)
                            )
                        }
                    }
                }
            }
        }
    }

    private func openWardrobePicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.title = "导入已有花花穿搭角色图（可多选）"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, !panel.urls.isEmpty {
            vm.addWardrobeOutfits(urls: panel.urls)
        }
    }
}

private struct WardrobeTryOnTabView: View {
    @ObservedObject var vm: AppViewModel

    private let stylePresets: [String] = [
        "浅绿真丝新中式旗袍，温婉显白",
        "香槟米白小香风套装，精致大气",
        "珍珠白温柔针织开衫配米色半裙",
        "柔雾紫法式雪纺茶歇连衣裙",
        "杏色桑蚕丝衬衫配浅卡其西装裤",
        "淡青暗纹新中式立领真丝上衣"
    ]

    private var pendingCount: Int {
        if vm.wardrobeTryOnInputMode == 1 {
            return vm.wardrobeTextStylesInput
                .split(whereSeparator: \.isNewline)
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
                .count
        }
        if vm.wardrobeTryOnInputMode == 2 {
            return vm.wardrobeGridCells.filter(\.enabled).count
        }
        return vm.wardrobeGarmentQueue.count
    }

    private var gridPreviewColumns: [GridItem] {
        let cellCount = vm.wardrobeGridCells.count
        let colCount: Int
        if cellCount <= 2 {
            colCount = 2
        } else if cellCount == 4 {
            colCount = 2
        } else if cellCount == 8 {
            colCount = 4
        } else {
            colCount = 3
        }
        return Array(repeating: GridItem(.flexible(), spacing: 8), count: colCount)
    }

    private func gridLayoutOptions(for count: Int) -> [(String, String)] {
        switch count {
        case 2:
            return [("auto", "自动识别"), ("2x1", "左右 2×1"), ("1x2", "上下 1×2")]
        case 3:
            return [
                ("auto", "自动识别"),
                ("3x1", "横排 3×1"),
                ("1x3", "竖排 1×3"),
                ("2+1", "上2下1"),
                ("1+2", "上1下2"),
                ("1|2", "左1右2"),
                ("2|1", "左2右1")
            ]
        case 5:
            return [
                ("auto", "自动识别"),
                ("2+3", "上2下3"),
                ("3+2", "上3下2"),
                ("2|3", "左2右3"),
                ("3|2", "左3右2")
            ]
        case 6:
            return [("auto", "自动识别"), ("3x2", "横版 3×2"), ("2x3", "竖版 2×3")]
        case 8:
            return [("auto", "自动识别"), ("4x2", "横版 4×2"), ("2x4", "竖版 2×4")]
        default:
            return []
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            // 1. Base Portrait Anchor + Image Model Settings
            HStack(alignment: .top, spacing: 12) {
                // Base Character Portrait (五官与身材锚点)
                VStack(spacing: 6) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 10)
                            .fill(Color(NSColor.windowBackgroundColor))
                            .frame(width: 78, height: 100)
                            .overlay(
                                RoundedRectangle(cornerRadius: 10)
                                    .strokeBorder(
                                        vm.effectiveBasePortraitPath != nil ? Color.green.opacity(0.5) : Color.orange.opacity(0.6),
                                        style: StrokeStyle(lineWidth: 1.2, dash: vm.effectiveBasePortraitPath == nil ? [4] : [])
                                    )
                            )

                        if let basePath = vm.effectiveBasePortraitPath,
                           let nsImg = NSImage(contentsOfFile: basePath) {
                            Image(nsImage: nsImg)
                                .resizable()
                                .scaledToFill()
                                .frame(width: 78, height: 100)
                                .clipped()
                                .clipShape(RoundedRectangle(cornerRadius: 10))
                        } else {
                            VStack(spacing: 4) {
                                Image(systemName: "person.crop.rectangle.badge.plus")
                                    .font(.title3)
                                    .foregroundColor(.orange)
                                Text("花花基准图")
                                    .font(.system(size: 10))
                                    .foregroundColor(.secondary)
                            }
                        }
                    }
                    .contentShape(Rectangle())
                    .onTapGesture { openBasePortraitPicker() }

                    Button(vm.effectiveBasePortraitPath == nil ? "上传基准图" : "更换基准图") {
                        openBasePortraitPicker()
                    }
                    .font(.caption2)
                    .buttonStyle(.link)
                }
                .frame(width: 84)

                // Model, Ratio, Quality, Count controls
                VStack(alignment: .leading, spacing: 7) {
                    HStack {
                        Text("生图模型（LibTV 实时直连）")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        Spacer()
                        Text("已内置 SHA-256 缓存防重扣费")
                            .font(.system(size: 10))
                            .foregroundColor(.green)
                    }

                    Picker("", selection: $vm.wardrobeSelectedImageModelId) {
                        ForEach(vm.imageModels) { m in
                            Text(m.label).tag(m.id)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .onChange(of: vm.wardrobeSelectedImageModelId) { _ in
                        vm.syncImageParamsForSelectedModel()
                    }

                    HStack(spacing: 12) {
                        HStack(spacing: 4) {
                            Text("画幅").font(.caption).foregroundColor(.secondary)
                            Picker("", selection: $vm.wardrobeImageRatio) {
                                ForEach(vm.currentImageModelSpec.ratios, id: \.self) { r in
                                    Text(r == "auto" ? "自动" : r).tag(r)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 78)
                        }

                        HStack(spacing: 4) {
                            Text("分辨率").font(.caption).foregroundColor(.secondary)
                            Picker("", selection: $vm.wardrobeImageQuality) {
                                ForEach(vm.currentImageModelSpec.qualities, id: \.self) { q in
                                    Text(q.uppercased()).tag(q)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 78)
                        }

                        HStack(spacing: 4) {
                            Text("每件出图").font(.caption).foregroundColor(.secondary)
                            Picker("", selection: $vm.wardrobeImageCountPerItem) {
                                ForEach(vm.currentImageModelSpec.counts, id: \.self) { c in
                                    Text("\(c) 张").tag(c)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 68)
                        }
                    }

                    Toggle("锁定花花颈间满绿翡翠吊坠 & 展厅柔光背景（推荐，适配 2.1 SOP）", isOn: $vm.wardrobeKeepEmeraldPendant)
                        .font(.caption)
                        .toggleStyle(.checkbox)
                }
            }
            .padding(10)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))

            // 2. Garment Input Mode Switcher (3 AI generation modes + direct character upload in Tab 0 = all 4 modes!)
            HStack {
                Picker("", selection: $vm.wardrobeTryOnInputMode) {
                    Text("单/多件服装图").tag(0)
                    Text("服装文字描述").tag(1)
                    Text("宫格自动切格批量").tag(2)
                }
                .pickerStyle(.segmented)
                .labelsHidden()

                if vm.wardrobeTryOnInputMode == 0 {
                    Button(action: openGarmentPicker) {
                        Label("批量上传服装图", systemImage: "plus.circle.fill")
                            .font(.caption.bold())
                    }
                    .controlSize(.small)
                } else if vm.wardrobeTryOnInputMode == 2 {
                    Button(action: openGridPicker) {
                        Label(vm.wardrobeGridImagePath == nil ? "上传宫格拼图" : "更换宫格图", systemImage: "square.grid.3x2.fill")
                            .font(.caption.bold())
                    }
                    .controlSize(.small)
                }
            }

            // 3. Input Body
            if vm.wardrobeTryOnInputMode == 0 {
                ZStack {
                    RoundedRectangle(cornerRadius: 10)
                        .fill(vm.isGarmentDropTargeted ? Color.purple.opacity(0.12) : Color(NSColor.controlBackgroundColor))
                        .overlay(
                            RoundedRectangle(cornerRadius: 10)
                                .strokeBorder(
                                    vm.isGarmentDropTargeted ? Color.purple : Color.primary.opacity(0.10),
                                    style: StrokeStyle(lineWidth: vm.isGarmentDropTargeted ? 2 : 1, dash: vm.wardrobeGarmentQueue.isEmpty ? [5] : [])
                                )
                        )

                    if vm.wardrobeGarmentQueue.isEmpty {
                        VStack(spacing: 8) {
                            Image(systemName: "tshirt.fill")
                                .font(.system(size: 32))
                                .foregroundColor(.purple.opacity(0.7))
                            Text("拖拽或点击上传各种衣服图片（平铺图 / 挂拍 / 电商穿搭图均可，支持多选）")
                                .font(.subheadline)
                                .foregroundColor(.secondary)
                                .multilineTextAlignment(.center)
                            Button("选择 1 张或多张衣服图片", action: openGarmentPicker)
                                .buttonStyle(.borderedProminent)
                                .tint(.purple)
                                .controlSize(.small)
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .contentShape(Rectangle())
                        .onTapGesture { openGarmentPicker() }
                    } else {
                        ScrollView {
                            LazyVStack(spacing: 8) {
                                ForEach($vm.wardrobeGarmentQueue) { $item in
                                    HStack(spacing: 10) {
                                        if let nsImg = NSImage(contentsOfFile: item.garmentPath) {
                                            Image(nsImage: nsImg)
                                                .resizable()
                                                .scaledToFill()
                                                .frame(width: 48, height: 56)
                                                .clipped()
                                                .clipShape(RoundedRectangle(cornerRadius: 7))
                                        } else {
                                            RoundedRectangle(cornerRadius: 7)
                                                .fill(Color.secondary.opacity(0.15))
                                                .frame(width: 48, height: 56)
                                        }

                                        VStack(alignment: .leading, spacing: 4) {
                                            TextField("穿搭名称（会显示在衣柜与视频卡片上）", text: $item.name)
                                                .textFieldStyle(.roundedBorder)
                                                .font(.caption.bold())
                                            TextField("可选微调说明（如：改成七分袖、配白色长裤）", text: $item.note)
                                                .textFieldStyle(.roundedBorder)
                                                .font(.caption2)
                                        }

                                        Button(action: { vm.removeGarmentFromQueue(id: item.id) }) {
                                            Image(systemName: "xmark.circle.fill")
                                                .foregroundColor(.secondary)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                    .padding(7)
                                    .background(Color(NSColor.windowBackgroundColor))
                                    .clipShape(RoundedRectangle(cornerRadius: 8))
                                }
                            }
                            .padding(8)
                        }
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .onDrop(of: [UTType.fileURL], isTargeted: $vm.isGarmentDropTargeted) { providers in
                    handleMultiImageDrop(providers) { urls in
                        vm.addGarmentsToQueue(urls: urls)
                    }
                }
            } else if vm.wardrobeTryOnInputMode == 1 {
                VStack(alignment: .leading, spacing: 8) {
                    Text("每行写 1 套穿搭描述（一次可写多行批量生成，也可点下方快捷风格追加）：")
                        .font(.caption)
                        .foregroundColor(.secondary)

                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(stylePresets, id: \.self) { preset in
                                Button("+ \(preset)") {
                                    if vm.wardrobeTextStylesInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                        vm.wardrobeTextStylesInput = preset
                                    } else {
                                        vm.wardrobeTextStylesInput += "\n\(preset)"
                                    }
                                }
                                .font(.caption2)
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                            }
                        }
                    }

                    TextEditor(text: $vm.wardrobeTextStylesInput)
                        .font(.callout)
                        .padding(6)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12), lineWidth: 1))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                // Mode 2: 2 / 3 / 4 / 5 / 6 / 8 / 9-Grid Clothing Collage Auto-Detect, Auto-Split & Batch Try-On
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 5) {
                        ForEach([0, 2, 3, 4, 5, 6, 8, 9], id: \.self) { cnt in
                            let active = vm.wardrobeGridCount == cnt
                            Button(cnt == 0 ? "自动识别" : "\(cnt)宫") {
                                vm.wardrobeGridCount = cnt
                                vm.wardrobeGridLayout = "auto"
                                vm.resplitWardrobeGrid()
                            }
                            .buttonStyle(.plain)
                            .font(.system(size: 10.5, weight: active ? .bold : .medium))
                            .padding(.horizontal, cnt == 0 ? 8 : 6.5)
                            .padding(.vertical, 3.5)
                            .background(active ? Color.purple : Color(NSColor.windowBackgroundColor))
                            .foregroundColor(active ? .white : .primary)
                            .clipShape(Capsule())
                            .overlay(Capsule().stroke(active ? Color.purple : Color.primary.opacity(0.14), lineWidth: 1))
                        }

                        let opts = gridLayoutOptions(for: vm.wardrobeGridCount)
                        if !opts.isEmpty {
                            Picker("", selection: Binding(
                                get: { vm.wardrobeGridLayout },
                                set: { newVal in
                                    vm.wardrobeGridLayout = newVal
                                    vm.resplitWardrobeGrid()
                                }
                            )) {
                                ForEach(opts, id: \.0) { opt in
                                    Text(opt.1).tag(opt.0)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 84)
                        }

                        Spacer()

                        Stepper(
                            "去白边 \(vm.wardrobeGridTrimPct)%",
                            value: Binding(
                                get: { vm.wardrobeGridTrimPct },
                                set: { newVal in
                                    vm.wardrobeGridTrimPct = min(8, max(0, newVal))
                                    vm.resplitWardrobeGrid()
                                }
                            ),
                            in: 0...8
                        )
                        .font(.caption2.monospacedDigit())
                        .controlSize(.small)
                    }

                    ZStack {
                        RoundedRectangle(cornerRadius: 10)
                            .fill(vm.isGridDropTargeted ? Color.purple.opacity(0.12) : Color(NSColor.controlBackgroundColor))
                            .overlay(
                                RoundedRectangle(cornerRadius: 10)
                                    .strokeBorder(
                                        vm.isGridDropTargeted ? Color.purple : Color.primary.opacity(0.10),
                                        style: StrokeStyle(lineWidth: vm.isGridDropTargeted ? 2 : 1, dash: vm.wardrobeGridCells.isEmpty ? [5] : [])
                                    )
                            )

                        if vm.isSplittingWardrobeGrid {
                            VStack(spacing: 8) {
                                ProgressView()
                                Text(
                                    vm.wardrobeGridCount == 0
                                        ? "正在自动识别 2/3/4/5/6/8/9 宫格布局并切分…"
                                        : "正在按 \(vm.wardrobeGridCount) 宫格切分服装图…"
                                )
                                .font(.caption)
                                .foregroundColor(.secondary)
                            }
                        } else if vm.wardrobeGridCells.isEmpty {
                            VStack(spacing: 8) {
                                Image(systemName: "square.grid.3x2.fill")
                                    .font(.system(size: 32))
                                    .foregroundColor(.purple.opacity(0.75))
                                Text("拖拽或点击上传 2 / 3 / 4 / 5 / 6 / 8 / 9 宫格服装拼图")
                                    .font(.subheadline.bold())
                                Text("默认自动识别宫格数与横竖/不规则排版（如上2下3）并切格预览，一键批量生成对应套数花花角色图")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                                    .multilineTextAlignment(.center)
                                Button("选择宫格服装拼图", action: openGridPicker)
                                    .buttonStyle(.borderedProminent)
                                    .tint(.purple)
                                    .controlSize(.small)
                            }
                            .padding(16)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                            .contentShape(Rectangle())
                            .onTapGesture { openGridPicker() }
                        } else {
                            VStack(spacing: 6) {
                                HStack {
                                    let autoTag = (vm.wardrobeGridCount == 0 && vm.wardrobeGridAutoDetected) ? "✨ 自动识别为 " : ""
                                    Text("\(autoTag)\(vm.wardrobeGridCells.count) 宫格（\(vm.wardrobeGridResolvedLayout)）· 已选 \(vm.wardrobeGridCells.filter(\.enabled).count)/\(vm.wardrobeGridCells.count) 套")
                                        .font(.caption2.bold())
                                        .foregroundColor(.purple)
                                    Spacer()
                                    Button("清空重选") { vm.clearWardrobeGrid() }
                                        .font(.caption2)
                                        .buttonStyle(.link)
                                }
                                .padding(.horizontal, 8)
                                .padding(.top, 6)

                                ScrollView {
                                    LazyVGrid(columns: gridPreviewColumns, spacing: 8) {
                                        ForEach($vm.wardrobeGridCells) { $cell in
                                            VStack(spacing: 4) {
                                                ZStack(alignment: .topLeading) {
                                                    if let nsImg = NSImage(contentsOfFile: cell.garmentPath) {
                                                        Image(nsImage: nsImg)
                                                            .resizable()
                                                            .scaledToFill()
                                                            .frame(height: 82)
                                                            .frame(maxWidth: .infinity)
                                                            .clipped()
                                                            .clipShape(RoundedRectangle(cornerRadius: 6))
                                                            .opacity(cell.enabled ? 1.0 : 0.35)
                                                    }
                                                    Button(action: { cell.enabled.toggle() }) {
                                                        Image(systemName: cell.enabled ? "checkmark.circle.fill" : "circle")
                                                            .font(.system(size: 15))
                                                            .foregroundStyle(cell.enabled ? .white : .secondary, cell.enabled ? Color.purple : Color.black.opacity(0.45))
                                                    }
                                                    .buttonStyle(.plain)
                                                    .padding(4)
                                                }
                                                TextField("名称", text: $cell.name)
                                                    .textFieldStyle(.roundedBorder)
                                                    .font(.system(size: 10))
                                            }
                                            .padding(5)
                                            .background(Color(NSColor.windowBackgroundColor))
                                            .clipShape(RoundedRectangle(cornerRadius: 8))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 8)
                                                    .stroke(cell.enabled ? Color.purple.opacity(0.35) : Color.primary.opacity(0.08), lineWidth: 1)
                                            )
                                        }
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.bottom, 8)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .onDrop(of: [UTType.fileURL], isTargeted: $vm.isGridDropTargeted) { providers in
                        handleMultiImageDrop(providers) { urls in
                            if let first = urls.first {
                                vm.setWardrobeGridImage(url: first)
                            }
                        }
                    }
                }
            }

            // 4. Optional Global Prompt Tweak
            HStack(spacing: 6) {
                Text("全局补充")
                    .font(.caption)
                    .foregroundColor(.secondary)
                TextField("可选（如：改为自然日光窗边背景 / 保持盘发 / 全身站姿）", text: $vm.wardrobeExtraPrompt)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
            }

            if !vm.wardrobeGenStatus.isEmpty {
                Text(vm.wardrobeGenStatus)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(2)
            }

            // 5. Primary Generate Button
            let totalImages = pendingCount * vm.wardrobeImageCountPerItem
            let genDisabled = vm.isGeneratingWardrobe || vm.effectiveBasePortraitPath == nil || pendingCount == 0
            Button(action: { vm.generateWardrobeOutfits() }) {
                HStack(spacing: 8) {
                    if vm.isGeneratingWardrobe {
                        ProgressView().controlSize(.small)
                        Text("正在用 \(vm.currentImageModelSpec.name) 生成花花角色图…")
                            .font(.system(size: 14.5, weight: .bold))
                    } else {
                        Image(systemName: "sparkles")
                            .font(.system(size: 14, weight: .bold))
                        Text(
                            pendingCount > 0
                                ? "用 \(vm.currentImageModelSpec.name) 生成 \(totalImages) 张花花角色图并自动入柜"
                                : "请先上传衣服图或输入穿搭描述"
                        )
                        .font(.system(size: 14.5, weight: .bold))
                    }
                }
                .foregroundColor(.white)
                .frame(maxWidth: .infinity)
                .frame(height: 44)
                .background(
                    RoundedRectangle(cornerRadius: 10)
                        .fill(Color.purple.opacity(genDisabled ? 0.42 : 1.0))
                )
                .contentShape(RoundedRectangle(cornerRadius: 10))
            }
            .buttonStyle(.plain)
            .disabled(genDisabled)
        }
    }

    private func openBasePortraitPicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.title = "选择「花花基准角色图」（锁定五官与身份）"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, let url = panel.url {
            vm.setWardrobeBasePortrait(url: url)
        }
    }

    private func openGarmentPicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.title = "选择衣服图片（可一次多选持续添加）"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, !panel.urls.isEmpty {
            vm.addGarmentsToQueue(urls: panel.urls)
        }
    }

    private func openGridPicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.title = "选择 2/3/4/5/6/8/9 宫格服装拼图"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, let url = panel.url {
            vm.setWardrobeGridImage(url: url)
        }
    }
}

private struct ReferenceSlotCard: View {
    let slot: ReferenceSlot
    @ObservedObject var vm: AppViewModel

    private var locked: LockedReference? { vm.lockedRefs[slot] }
    private var isTargeted: Bool { vm.targetedSlot == slot }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 4) {
                Image(systemName: slot.sfSymbol)
                    .foregroundColor(locked != nil ? .accentColor : .secondary)
                    .font(.caption)
                Text(slot.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                if locked != nil {
                    Image(systemName: "lock.fill")
                        .font(.caption2)
                        .foregroundColor(.green)
                }
            }

            ZStack {
                RoundedRectangle(cornerRadius: 8)
                    .fill(isTargeted ? Color.accentColor.opacity(0.14) : Color(NSColor.windowBackgroundColor))
                    .frame(height: 76)
                    .overlay(
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(
                                isTargeted ? Color.accentColor : (locked != nil ? Color.green.opacity(0.45) : Color.secondary.opacity(0.25)),
                                style: StrokeStyle(lineWidth: isTargeted ? 2 : 1, dash: locked == nil ? [4] : [])
                            )
                    )

                if let ref = locked {
                    if let nsImg = NSImage(contentsOfFile: ref.path) {
                        Image(nsImage: nsImg)
                            .resizable()
                            .scaledToFill()
                            .frame(height: 76)
                            .clipped()
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                    } else {
                        Text(ref.filename)
                            .font(.caption2)
                            .padding(6)
                    }
                } else {
                    VStack(spacing: 4) {
                        Image(systemName: "photo.badge.plus")
                            .font(.title3)
                            .foregroundColor(.secondary)
                        Text("拖拽或点击上传")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture { openFilePicker() }
            .onDrop(
                of: [UTType.fileURL],
                isTargeted: Binding(
                    get: { vm.targetedSlot == slot },
                    set: { active in
                        if active {
                            vm.targetedSlot = slot
                        } else if vm.targetedSlot == slot {
                            vm.targetedSlot = nil
                        }
                    }
                )
            ) { providers in
                handleDrop(providers)
            }

            HStack {
                Text(slot.subtitle)
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                Spacer()
                if locked != nil {
                    Button("更换") { openFilePicker() }
                        .font(.system(size: 10))
                        .buttonStyle(.link)
                }
            }
        }
        .padding(8)
        .background(Color(NSColor.textBackgroundColor).opacity(0.55))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private func openFilePicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.title = "选择「\(slot.title)」参考文件"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, let url = panel.url {
            vm.setReference(slot: slot, sourceURL: url)
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        guard let provider = providers.first else { return false }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            guard let data = item as? Data,
                  let url = URL(dataRepresentation: data, relativeTo: nil) else { return }
            Task { @MainActor in
                vm.setReference(slot: slot, sourceURL: url)
            }
        }
        return true
    }
}

private struct AudioReferenceCard: View {
    @ObservedObject var vm: AppViewModel

    private let slot: ReferenceSlot = .referenceAudio
    private var locked: LockedReference? { vm.lockedRefs[slot] }
    private var isTargeted: Bool { vm.targetedSlot == slot }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 5) {
                Image(systemName: slot.sfSymbol)
                    .foregroundColor(locked != nil ? .accentColor : .secondary)
                    .font(.caption)
                Text(slot.title)
                    .font(.subheadline.bold())
                Text("音频1 · 花花干声 2–30s")
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
                Spacer()
                if locked != nil {
                    Image(systemName: "lock.fill")
                        .font(.caption2)
                        .foregroundColor(.green)
                    Button("更换") { openAudioPicker() }
                        .font(.system(size: 10))
                        .buttonStyle(.link)
                }
            }

            ZStack {
                RoundedRectangle(cornerRadius: 8)
                    .fill(isTargeted ? Color.accentColor.opacity(0.14) : Color(NSColor.windowBackgroundColor))
                    .overlay(
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(
                                isTargeted ? Color.accentColor : (locked != nil ? Color.green.opacity(0.45) : Color.secondary.opacity(0.25)),
                                style: StrokeStyle(lineWidth: isTargeted ? 2 : 1, dash: locked == nil ? [4] : [])
                            )
                    )

                if let ref = locked {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 8) {
                            Button(action: { vm.toggleAudioPreview() }) {
                                Image(systemName: vm.isPlayingRefAudio ? "stop.circle.fill" : "play.circle.fill")
                                    .font(.title2)
                                    .foregroundColor(.accentColor)
                            }
                            .buttonStyle(.plain)

                            VStack(alignment: .leading, spacing: 1) {
                                Text(ref.filename)
                                    .font(.caption.bold())
                                    .lineLimit(1)
                                if let dur = ref.durationSec {
                                    Text(String(format: "%.1f 秒", dur))
                                        .font(.caption2.monospacedDigit())
                                        .foregroundColor(.secondary)
                                }
                            }
                            Spacer()
                        }
                        if let warning = ref.warning {
                            Text(warning)
                                .font(.system(size: 10))
                                .foregroundColor(.orange)
                                .lineLimit(2)
                        }
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                } else {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.up.doc.fill")
                            .font(.callout)
                            .foregroundColor(.secondary)
                        Text("拖拽或点击上传花花参考音频（mp3 / wav / m4a）")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .contentShape(Rectangle())
                    .onTapGesture { openAudioPicker() }
                }
            }
            .onDrop(
                of: [UTType.fileURL],
                isTargeted: Binding(
                    get: { vm.targetedSlot == slot },
                    set: { active in
                        if active {
                            vm.targetedSlot = slot
                        } else if vm.targetedSlot == slot {
                            vm.targetedSlot = nil
                        }
                    }
                )
            ) { providers in
                handleAudioDrop(providers)
            }
        }
        .padding(8)
        .background(Color(NSColor.textBackgroundColor).opacity(0.55))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private func openAudioPicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.title = "选择「参考音频」文件"
        panel.allowedContentTypes = [.mp3, .wav, .mpeg4Audio, .audio]
        if panel.runModal() == .OK, let url = panel.url {
            vm.setReference(slot: slot, sourceURL: url)
        }
    }

    private func handleAudioDrop(_ providers: [NSItemProvider]) -> Bool {
        guard let provider = providers.first else { return false }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            guard let data = item as? Data,
                  let url = URL(dataRepresentation: data, relativeTo: nil) else { return }
            Task { @MainActor in
                vm.setReference(slot: slot, sourceURL: url)
            }
        }
        return true
    }
}
