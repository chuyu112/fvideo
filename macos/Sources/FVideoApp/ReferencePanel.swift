import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ReferencePanel: View {
    @ObservedObject var vm: AppViewModel

    @State private var showAllScenes = false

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

            RegionalScenePanel(vm: vm, showAll: $showAllScenes)

            ProductGalleryLauncher(root: vm.projectRoot)

            DisclosureGroup("公共默认图与备份") {
                VStack(alignment: .leading, spacing: 6) {
                    Text("未配置地区配图时使用公共默认图。备份需手动选用。")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    HStack(alignment: .top, spacing: 8) {
                        ReferenceSlotCard(slot: .storefront, vm: vm)
                        ReferenceSlotCard(slot: .lobby, vm: vm)
                    }
                }
            }
            .font(.subheadline)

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
        .sheet(isPresented: $showAllScenes) {
            RegionalSceneOverview(vm: vm)
        }
        .sheet(isPresented: $vm.showWardrobeManager) {
            WardrobeManagerSheet(vm: vm)
        }
        .sheet(item: $vm.referenceBackupSlot) { slot in
            ReferenceBackupSheet(slot: slot, vm: vm)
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
                            .lineLimit(1)
                    }
                    .fixedSize(horizontal: true, vertical: false)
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

                Button("打开衣柜") {
                    vm.openWardrobeManagerList()
                }
                .font(.system(size: 10.5))
                .buttonStyle(.link)
            }

            let counts = Dictionary(grouping: vm.wardrobeCatalog, by: \.category).mapValues(\.count)
            let summary = WardrobeAssetCategory.itemCategories.map { "\($0.displayName) \(counts[$0] ?? 0)" }
            Text(summary.joined(separator: " · "))
                .font(.caption2.monospacedDigit())
                .foregroundStyle(.secondary)
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(.quaternary, in: Capsule())

            if vm.creationMode == .free {
                Label("按地点和当地季节自动选穿搭，可在任务中更换。", systemImage: "tshirt")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                rotationControls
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
                    ScrollViewReader { proxy in
                        ScrollView(.horizontal, showsIndicators: false) {
                            LazyHStack(spacing: 8) {
                                ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                                    let isNext = vm.creationMode != .free && vm.wardrobeMode == .sequential
                                        && vm.wardrobeOutfits.count > 1
                                        && outfit.id == vm.nextWardrobeOutfitID
                                    WardrobeThumbTile(
                                        index: idx + 1,
                                        outfit: outfit,
                                        isNextSequential: isNext,
                                        onTap: { vm.openWardrobeManagerList() },
                                        onDownload: {
                                            downloadSingleImage(
                                                path: outfit.path,
                                                suggestedName: String(format: "%02d_%@", idx + 1, outfit.name),
                                                onNotice: { vm.showNotice($0, isError: $1) }
                                            )
                                        },
                                        onDelete: { vm.removeWardrobeOutfit(id: outfit.id) }
                                    )
                                    .id(outfit.id)
                                }

                                Button(action: { vm.openWardrobeTryOnStudio() }) {
                                    VStack(spacing: 4) {
                                        Image(systemName: "sparkles")
                                            .font(.system(size: 16, weight: .bold))
                                            .foregroundColor(.purple)
                                        Text("AI换装")
                                            .font(.system(size: 9.5, weight: .semibold))
                                            .foregroundColor(.purple)
                                            .lineLimit(1)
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
                        .onAppear {
                            if vm.creationMode != .free, vm.wardrobeMode == .sequential, let nextId = vm.nextWardrobeOutfitID {
                                proxy.scrollTo(nextId, anchor: .leading)
                            }
                        }
                        .onChange(of: vm.nextWardrobeOutfitID) { nextId in
                            if vm.creationMode != .free, vm.wardrobeMode == .sequential, let nextId {
                                withAnimation(.easeInOut(duration: 0.25)) {
                                    proxy.scrollTo(nextId, anchor: .leading)
                                }
                            }
                        }
                        .onChange(of: vm.wardrobeMode) { mode in
                            if vm.creationMode != .free, mode == .sequential, let nextId = vm.nextWardrobeOutfitID {
                                withAnimation(.easeInOut(duration: 0.25)) {
                                    proxy.scrollTo(nextId, anchor: .leading)
                                }
                            }
                        }
                    }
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
                Text(vm.creationMode == .free ? "图1 · 使用衣柜中现有的可用穿搭" : "图1 · 每条视频自动切换 1 套穿搭 · 支持 Seedream AI 换装")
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

    private var rotationControls: some View {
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
                        Text(vm.nextWardrobeDisplayIndex.map { "下套#\($0 + 1)" } ?? "暂无可用")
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

private func sanitizeExportFilename(_ raw: String, fallback: String) -> String {
    let cleaned = raw
        .trimmingCharacters(in: .whitespacesAndNewlines)
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: ":", with: "_")
        .replacingOccurrences(of: "\n", with: " ")
    return cleaned.isEmpty ? fallback : cleaned
}

private func downloadSingleImage(
    path: String,
    suggestedName: String,
    onNotice: ((String, Bool) -> Void)? = nil
) {
    let fm = FileManager.default
    guard fm.fileExists(atPath: path) else {
        onNotice?("图片文件不存在，无法下载", true)
        return
    }
    let srcURL = URL(fileURLWithPath: path)
    let ext = srcURL.pathExtension.isEmpty ? "png" : srcURL.pathExtension
    let base = sanitizeExportFilename(suggestedName, fallback: srcURL.deletingPathExtension().lastPathComponent)

    let panel = NSSavePanel()
    panel.title = "下载花花角色图"
    panel.prompt = "下载"
    panel.canCreateDirectories = true
    panel.nameFieldStringValue = "\(base).\(ext)"
    if let downloads = fm.urls(for: .downloadsDirectory, in: .userDomainMask).first {
        panel.directoryURL = downloads
    }
    guard panel.runModal() == .OK, let destURL = panel.url else { return }
    do {
        if fm.fileExists(atPath: destURL.path) {
            try fm.removeItem(at: destURL)
        }
        try fm.copyItem(at: srcURL, to: destURL)
        onNotice?("已下载角色图：\(destURL.lastPathComponent)", false)
    } catch {
        onNotice?("下载角色图失败：\(error.localizedDescription)", true)
    }
}

private func downloadAllWardrobeOutfits(
    _ outfits: [WardrobeOutfit],
    onNotice: ((String, Bool) -> Void)? = nil
) {
    let fm = FileManager.default
    let existing = outfits.enumerated().filter { fm.fileExists(atPath: $0.element.path) }
    guard !existing.isEmpty else {
        onNotice?("衣柜里没有可下载的角色图", true)
        return
    }
    let panel = NSOpenPanel()
    panel.title = "选择花花角色图批量下载目录"
    panel.prompt = "导出到此文件夹"
    panel.canChooseFiles = false
    panel.canChooseDirectories = true
    panel.canCreateDirectories = true
    panel.allowsMultipleSelection = false
    if let downloads = fm.urls(for: .downloadsDirectory, in: .userDomainMask).first {
        panel.directoryURL = downloads
    }
    guard panel.runModal() == .OK, let folderURL = panel.url else { return }

    var saved = 0
    var usedNames = Set<String>()
    for (idx, outfit) in existing {
        let srcURL = URL(fileURLWithPath: outfit.path)
        let ext = srcURL.pathExtension.isEmpty ? "png" : srcURL.pathExtension
        let rawBase = String(format: "%02d_%@", idx + 1, sanitizeExportFilename(outfit.name, fallback: "huahua"))
        var candidate = "\(rawBase).\(ext)"
        var suffix = 2
        while usedNames.contains(candidate.lowercased()) {
            candidate = "\(rawBase)_\(suffix).\(ext)"
            suffix += 1
        }
        usedNames.insert(candidate.lowercased())
        let destURL = folderURL.appendingPathComponent(candidate)
        do {
            if fm.fileExists(atPath: destURL.path) {
                try fm.removeItem(at: destURL)
            }
            try fm.copyItem(at: srcURL, to: destURL)
            saved += 1
        } catch {
            continue
        }
    }
    if saved > 0 {
        NSWorkspace.shared.open(folderURL)
        onNotice?("已批量下载 \(saved) 套花花角色图到「\(folderURL.lastPathComponent)」", false)
    } else {
        onNotice?("批量下载角色图失败，请检查目录权限", true)
    }
}

private struct WardrobeThumbTile: View {
    let index: Int
    let outfit: WardrobeOutfit
    let isNextSequential: Bool
    let onTap: () -> Void
    let onDownload: () -> Void
    let onDelete: () -> Void

    var body: some View {
        VStack(spacing: 3) {
            ZStack(alignment: .top) {
                if let nsImg = AppViewModel.cachedThumbnail(path: outfit.path, maxPixel: 240) {
                    Image(nsImage: nsImg)
                        .resizable()
                        .scaledToFit()
                        .frame(width: 96, height: 64)
                        .background(Color(NSColor.windowBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                } else {
                    RoundedRectangle(cornerRadius: 7)
                        .fill(Color.secondary.opacity(0.15))
                        .frame(width: 96, height: 64)
                        .overlay(Image(systemName: "photo").foregroundColor(.secondary))
                }

                VStack {
                    HStack {
                        Text(isNextSequential ? "下套#\(index)" : "\(index)")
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
            .frame(width: 96, height: 64)
            .overlay(
                RoundedRectangle(cornerRadius: 7)
                    .stroke(isNextSequential ? Color.accentColor : Color.primary.opacity(0.10), lineWidth: isNextSequential ? 1.5 : 0.8)
            )
            .contentShape(Rectangle())
            .onTapGesture(perform: onTap)
            .contextMenu {
                Button("下载角色图", action: onDownload)
                Button("在访达中显示") {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: outfit.path)])
                }
                Divider()
                Button("删除此穿搭", role: .destructive, action: onDelete)
            }

            Text(outfit.name)
                .font(.system(size: 9.5))
                .foregroundColor(.primary)
                .lineLimit(1)
                .frame(width: 96)
        }
    }
}

private struct PreviewImageItem: Identifiable {
    let id = UUID()
    let title: String
    let path: String
}

private struct FullImagePreviewOverlay: View {
    let item: PreviewImageItem
    let onClose: () -> Void

    var body: some View {
        ZStack {
            // Clicking anywhere outside the image card immediately closes the preview
            Color.black.opacity(0.52)
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture { onClose() }

            VStack(spacing: 10) {
                HStack {
                    Text(item.title)
                        .font(.headline)
                        .lineLimit(1)
                    if let info = AppViewModel.inspectImageInfo(path: item.path) {
                        Text(info.label)
                            .font(.caption.monospacedDigit())
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Color.accentColor.opacity(0.14))
                            .foregroundColor(.accentColor)
                            .clipShape(Capsule())
                    }
                    Spacer()
                    Button {
                        downloadSingleImage(path: item.path, suggestedName: item.title)
                    } label: {
                        Label("下载", systemImage: "arrow.down.circle")
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    Button("在访达中显示") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.path)])
                    }
                    .controlSize(.small)
                    Button("关闭") { onClose() }
                        .controlSize(.small)
                        .keyboardShortcut(.cancelAction)
                }

                if let nsImg = AppViewModel.cachedThumbnail(path: item.path, maxPixel: 1400) {
                    Image(nsImage: nsImg)
                        .resizable()
                        .scaledToFit()
                        .frame(maxWidth: 660, maxHeight: 480)
                        .background(Color(NSColor.windowBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                } else {
                    Text("图片文件不存在：\(item.path)")
                        .foregroundColor(.secondary)
                        .frame(width: 480, height: 320)
                }
            }
            .padding(14)
            .background(Color(NSColor.windowBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .shadow(color: Color.black.opacity(0.28), radius: 22, y: 8)
            .padding(24)
            // Intercept taps inside the card so clicking the image/buttons doesn't fall through to the backdrop
            .onTapGesture {}
        }
        .transition(.opacity)
    }
}

private struct WardrobeManagerSheet: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var previewItem: PreviewImageItem? = nil

    var body: some View {
        ZStack {
            VStack(alignment: .leading, spacing: 12) {
                // Sheet Header + Tab Switcher
                HStack(spacing: 10) {
                    Label("花花衣柜 & AI 虚拟试衣间", systemImage: "tshirt.fill")
                        .font(.headline)

                    Spacer()

                    Picker("", selection: $vm.wardrobeSheetTab) {
                        Text("衣柜资产").tag(0)
                        Text("组合换装台").tag(1)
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
                    Picker("资产分类", selection: $vm.wardrobeAssetCategory) {
                        ForEach(WardrobeAssetCategory.allCases) { category in
                            let count = category == .characters ? vm.wardrobeOutfits.count
                                : vm.wardrobeCatalog.filter { $0.category == category }.count
                            Label("\(category.displayName) (\(count))", systemImage: category.systemImage)
                                .tag(category)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()

                    if vm.wardrobeAssetCategory == .characters {
                        WardrobeListTabView(vm: vm, previewItem: $previewItem)
                    } else {
                        WardrobeCatalogView(category: vm.wardrobeAssetCategory, vm: vm, previewItem: $previewItem)
                            .id(vm.wardrobeAssetCategory)
                    }
                    Divider()
                    WardrobeComboBar(vm: vm, inCatalog: true)
                } else {
                    WardrobeTryOnTabView(vm: vm, previewItem: $previewItem)
                }
            }
            .padding(16)

            if let item = previewItem {
                FullImagePreviewOverlay(item: item) {
                    previewItem = nil
                }
            }
        }
        .frame(width: 850, height: 660)
    }
}

private struct WardrobeCatalogView: View {
    let category: WardrobeAssetCategory
    @ObservedObject var vm: AppViewModel
    @Binding var previewItem: PreviewImageItem?
    @State private var search = ""
    @State private var group: String?
    @State private var editingItem: WardrobeCatalogItem?
    @State private var pendingRemoval: WardrobeCatalogItem?

    private let columns = [GridItem(.adaptive(minimum: 140, maximum: 180), spacing: 12)]

    private var items: [WardrobeCatalogItem] { vm.wardrobeCatalog.filter { $0.category == category } }
    private var groups: [String] { Set(items.map(\.group).filter { !$0.isEmpty }).sorted() }

    private var visibleItems: [WardrobeCatalogItem] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return items.filter { item in
            (group == nil || item.group == group) && (query.isEmpty ||
                ([item.name, item.group] + item.tags).contains { $0.localizedCaseInsensitiveContains(query) })
        }
    }

    var body: some View {
        let selectedIDs = Set(vm.selectedWardrobeCatalogItems.map(\.id))
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                TextField("搜索名称、分组或标签", text: $search)
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 240)
                Picker("分组", selection: $group) {
                    Text("全部").tag(String?.none)
                    ForEach(groups, id: \.self) { Text($0).tag(Optional($0)) }
                }
                .fixedSize()
                Spacer()
                if vm.isLoadingWardrobeCatalog { ProgressView().controlSize(.small) }
                Button("导入图片") { openImportPanel() }
                    .disabled(vm.isLoadingWardrobeCatalog)
                Menu("宫格拆图入库") {
                    Button("自动识别") { openImportPanel(gridCount: 0) }
                    ForEach([2, 3, 4, 5, 6, 8, 9], id: \.self) { count in
                        Button("\(count) 宫格") { openImportPanel(gridCount: count) }
                    }
                }
                .fixedSize()
                .disabled(vm.isLoadingWardrobeCatalog)
            }
            if let error = vm.wardrobeCatalogError {
                HStack {
                    Text(error).font(.caption).foregroundStyle(.red)
                    Button("刷新") { Task { await vm.loadWardrobeCatalog() } }
                        .disabled(vm.isLoadingWardrobeCatalog)
                }
            }
            if visibleItems.isEmpty && !vm.isLoadingWardrobeCatalog {
                Text(items.isEmpty ? "暂无\(category.displayName)，可导入单图或宫格图。" : "当前筛选没有匹配的单品。")
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVGrid(columns: columns, alignment: .leading, spacing: 12) {
                        ForEach(visibleItems) { item in
                            catalogCard(item, selected: selectedIDs.contains(item.id))
                        }
                    }
                    .padding(.vertical, 2)
                    .padding(.horizontal, 1)
                }
                .frame(maxHeight: .infinity)
            }
        }
        .onChange(of: groups) { available in
            if let group, !available.contains(group) { self.group = nil }
        }
        .sheet(item: $editingItem) { item in
            WardrobeCatalogEditor(item: item) { name, group, tags, note, category in
                vm.renameWardrobeCatalogItem(id: item.id, name: name, group: group, tags: tags,
                                             note: note, category: category)
            }
        }
        .confirmationDialog("从衣柜移除单品？", isPresented: Binding(
            get: { pendingRemoval != nil }, set: { if !$0 { pendingRemoval = nil } }
        ), presenting: pendingRemoval) { item in
            Button("从衣柜移除", role: .destructive) { vm.deleteWardrobeCatalogItem(id: item.id) }
        } message: { item in
            Text("「\(item.name)」将从衣柜资产中移除，原图会保留。")
        }
    }

    private func catalogCard(_ item: WardrobeCatalogItem, selected: Bool) -> some View {
        let atJewelryLimit = category == .jewelry && !selected && vm.selectedJewelryIds.count >= 3
        return VStack(alignment: .leading, spacing: 7) {
            Button { preview(item) } label: {
                WardrobeCatalogThumbnail(item: item, height: 115)
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("预览\(item.name)")
            Text(item.name)
                .font(.caption.bold())
                .lineLimit(1)
                .help(item.name)
            if !item.group.isEmpty {
                Text(item.group)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Toggle("加入搭配", isOn: Binding(
                get: { selected }, set: { vm.setWardrobeCatalogItem(item, selected: $0) }
            ))
            .toggleStyle(.checkbox)
            .font(.caption)
            .disabled(atJewelryLimit)
            .help(atJewelryLimit ? "搭配最多选 3 件首饰" : item.name)
        }
        .padding(9)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
        .overlay {
            RoundedRectangle(cornerRadius: 10)
                .strokeBorder(selected ? Color.accentColor : Color.primary.opacity(0.10), lineWidth: selected ? 2 : 1)
                .allowsHitTesting(false)
        }
        .contextMenu {
            Button("预览大图") { preview(item) }
            Button("编辑单品") { editingItem = item }.disabled(vm.isLoadingWardrobeCatalog)
            Button("从衣柜移除", role: .destructive) { pendingRemoval = item }.disabled(vm.isLoadingWardrobeCatalog)
        }
    }

    private func preview(_ item: WardrobeCatalogItem) {
        previewItem = PreviewImageItem(title: item.name, path: item.absPath)
    }

    private func openImportPanel(gridCount: Int? = nil) {
        let panel = NSOpenPanel()
        panel.title = gridCount == nil ? "导入\(category.displayName)图片" : "选择\(category.displayName)宫格图"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = gridCount == nil
        guard panel.runModal() == .OK else { return }
        if let gridCount, let url = panel.url {
            vm.splitGridIntoWardrobeCatalog(category: category, imagePath: url.path, gridCount: gridCount,
                                            group: group ?? "", namePrefix: url.deletingPathExtension().lastPathComponent)
        } else {
            vm.importWardrobeCatalogImages(category: category, paths: panel.urls.map(\.path), group: group ?? "")
        }
    }
}

private struct WardrobeCatalogThumbnail: View {
    let item: WardrobeCatalogItem
    let height: CGFloat

    var body: some View {
        Group {
            if let image = AppViewModel.cachedThumbnail(path: item.absPath, maxPixel: 420) {
                Image(nsImage: image).resizable().scaledToFit()
            } else {
                Image(systemName: item.category.systemImage).foregroundStyle(.secondary)
            }
        }
        .frame(height: height)
        .clipShape(RoundedRectangle(cornerRadius: 6))
    }
}

private struct WardrobeComboBar: View {
    @ObservedObject var vm: AppViewModel
    let inCatalog: Bool

    var body: some View {
        let items = vm.selectedWardrobeCatalogItems
        HStack(spacing: 10) {
            if items.isEmpty {
                Text("还未选择搭配单品").font(.caption).foregroundStyle(.secondary)
                Spacer()
            } else {
                ScrollView(.horizontal) {
                    HStack(spacing: 6) {
                        ForEach(items) { item in
                            HStack(spacing: 4) {
                                WardrobeCatalogThumbnail(item: item, height: 28).frame(width: 28)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(item.category.displayName).font(.caption2).foregroundStyle(.secondary)
                                    Text(item.name).font(.caption).lineLimit(1)
                                }
                                .frame(maxWidth: 96, alignment: .leading)
                                Button { vm.setWardrobeCatalogItem(item, selected: false) } label: {
                                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("移除\(item.name)")
                            }
                            .padding(5)
                            .background(.quaternary, in: RoundedRectangle(cornerRadius: 7))
                        }
                    }
                }
                Button("清空搭配") { vm.clearWardrobeCombo() }
            }
            if inCatalog {
                Button("去生成角色图（\(vm.wardrobeComboCount) 套）") {
                    vm.wardrobeTryOnInputMode = 2
                    vm.wardrobeSheetTab = 1
                }
                .buttonStyle(.borderedProminent)
                .disabled(items.isEmpty)
            } else {
                Button("从衣柜选单品") {
                    vm.wardrobeAssetCategory = .garments
                    vm.wardrobeSheetTab = 0
                }
            }
        }
    }
}

private struct WardrobeCatalogEditor: View {
    @Environment(\.dismiss) private var dismiss
    @State private var name: String
    @State private var group: String
    @State private var tags: String
    @State private var note: String
    @State private var category: WardrobeAssetCategory
    let onSave: (String, String, [String], String, WardrobeAssetCategory) -> Void

    init(item: WardrobeCatalogItem, onSave: @escaping (String, String, [String], String, WardrobeAssetCategory) -> Void) {
        _name = State(initialValue: item.name)
        _group = State(initialValue: item.group)
        _tags = State(initialValue: item.tags.joined(separator: "、"))
        _note = State(initialValue: item.note)
        _category = State(initialValue: item.category)
        self.onSave = onSave
    }

    var body: some View {
        Form {
            TextField("名称", text: $name)
            TextField("分组", text: $group)
            TextField("标签（用顿号分隔）", text: $tags)
            TextField("备注", text: $note)
            Picker("分类", selection: $category) {
                ForEach(WardrobeAssetCategory.itemCategories) { Text($0.displayName).tag($0) }
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") {
                    let values = tags.split { "、，,".contains($0) }
                        .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
                    onSave(name.trimmingCharacters(in: .whitespacesAndNewlines), group, values, note, category)
                    dismiss()
                }
                .keyboardShortcut(.defaultAction)
                .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(18)
        .frame(width: 390)
    }
}

private struct WardrobeRecipeButton: View {
    let recipe: WardrobeRecipe
    let catalog: [WardrobeCatalogItem]
    @State private var showingRecipe = false

    var body: some View {
        Button("查看配方") { showingRecipe.toggle() }
            .buttonStyle(.link)
            .font(.caption2)
            .fixedSize()
            .popover(isPresented: $showingRecipe) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(recipe.assetIDs.enumerated()), id: \.offset) { _, id in
                        if let item = catalog.first(where: { $0.id == id }) {
                            Label("\(item.category.displayName) · \(item.name)", systemImage: item.category.systemImage)
                        } else {
                            Text("单品已移除 · \(id)").foregroundStyle(.secondary)
                        }
                    }
                }
                .padding(12)
            }
    }
}

private struct WardrobeListTabView: View {
    @ObservedObject var vm: AppViewModel
    @Binding var previewItem: PreviewImageItem?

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

                    if vm.wardrobeMode == .sequential && vm.wardrobeOutfits.count > 1,
                       let index = vm.nextWardrobeDisplayIndex {
                        Text("下套 #\(index + 1)")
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

                    if !vm.wardrobeOutfits.isEmpty {
                        Button(vm.isReviewingWardrobe ? "评分中…" : "补评角色图") { vm.reviewWardrobeQuality() }
                            .controlSize(.small)
                            .disabled(vm.isReviewingWardrobe)
                    }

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

                    if !vm.wardrobeOutfits.isEmpty {
                        Button {
                            downloadAllWardrobeOutfits(vm.wardrobeOutfits) { msg, isErr in
                                vm.showNotice(msg, isError: isErr)
                            }
                        } label: {
                            Label("批量下载", systemImage: "square.and.arrow.down.on.square")
                                .font(.caption)
                        }
                        .controlSize(.small)
                        .help("将衣柜里全部花花角色图一键导出到本地文件夹")
                    }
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
                let showsNextAction = vm.wardrobeMode == .sequential && vm.wardrobeOutfits.count > 1
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                            let isNext = vm.wardrobeMode == .sequential && outfit.id == vm.nextWardrobeOutfitID
                            let rating = vm.wardrobeQuality(for: outfit.path)
                            let canRegenerate = rating?.offersRegeneration == true || outfit.sourceGarmentPath != nil
                                || !(outfit.sourceDesc ?? "").isEmpty
                            let canChooseNext = !isNext && rating?.isBlocked != true
                            HStack(spacing: 10) {
                                Text("#\(idx + 1)")
                                    .font(.caption.bold().monospacedDigit())
                                    .foregroundColor(isNext ? .white : .secondary)
                                    .frame(width: 28, height: 22)
                                    .background(isNext ? Color.accentColor : Color.primary.opacity(0.07))
                                    .clipShape(RoundedRectangle(cornerRadius: 6))

                                if let nsImg = AppViewModel.cachedThumbnail(path: outfit.path, maxPixel: 260) {
                                    Image(nsImage: nsImg)
                                        .resizable()
                                        .scaledToFit()
                                        .frame(width: 104, height: 60)
                                        .background(Color(NSColor.windowBackgroundColor))
                                        .clipShape(RoundedRectangle(cornerRadius: 8))
                                        .contentShape(Rectangle())
                                        .onTapGesture {
                                            previewItem = PreviewImageItem(title: outfit.name, path: outfit.path)
                                        }
                                        .help("点击查看大图")
                                } else {
                                    RoundedRectangle(cornerRadius: 8)
                                        .fill(Color.secondary.opacity(0.15))
                                        .frame(width: 104, height: 60)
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

                                        if let recipe = outfit.recipe, !recipe.assetIDs.isEmpty {
                                            WardrobeRecipeButton(recipe: recipe, catalog: vm.wardrobeCatalog)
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

                                    wardrobeMetadata(for: outfit)
                                    wardrobeOccasion(for: outfit)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)

                                WardrobeQualityView(rating: rating)
                                    .frame(width: 118, alignment: .leading)

                                Button("重评") { vm.reviewWardrobeQuality(outfitID: outfit.id) }
                                    .font(.caption2)
                                    .controlSize(.small)
                                    .fixedSize()
                                    .disabled(vm.isReviewingWardrobe)

                                Button("重生成") {
                                    vm.regenerateOutfitWithCurrentModel(outfit)
                                }
                                .font(.caption2)
                                .controlSize(.small)
                                .fixedSize()
                                .opacity(canRegenerate ? 1 : 0)
                                .disabled(!canRegenerate || vm.isGeneratingWardrobe)
                                .accessibilityHidden(!canRegenerate)
                                .help("用当前选中的生图模型（\(vm.currentImageModelSpec.name)）重新生成该套穿搭")

                                if showsNextAction {
                                    Button("下条穿这套") {
                                        vm.setWardrobeStartIndex(idx)
                                    }
                                    .font(.caption2)
                                    .controlSize(.small)
                                    .fixedSize()
                                    .opacity(canChooseNext ? 1 : 0)
                                    .disabled(!canChooseNext)
                                    .accessibilityHidden(!canChooseNext)
                                    .help("在「顺序轮换」模式下，指定下一条生成的视频从这套衣服开始穿，之后继续按顺序往后轮换")
                                }

                                HStack(spacing: 4) {
                                    Button {
                                        downloadSingleImage(
                                            path: outfit.path,
                                            suggestedName: String(format: "%02d_%@", idx + 1, outfit.name),
                                            onNotice: { vm.showNotice($0, isError: $1) }
                                        )
                                    } label: {
                                        Image(systemName: "arrow.down.circle").font(.caption)
                                    }
                                    .controlSize(.small)
                                    .help("下载这套花花角色图到本地")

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
                                .fixedSize(horizontal: true, vertical: false)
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

    private func wardrobeMetadata(for outfit: WardrobeOutfit) -> some View {
        HStack(spacing: 6) {
            if let dim = AppViewModel.inspectImageInfo(path: outfit.path) {
                Text(dim.label)
                    .font(.system(size: 9.5, weight: .medium).monospacedDigit())
                    .lineLimit(1)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 2)
                    .background(Color.accentColor.opacity(0.12))
                    .foregroundColor(.accentColor)
                    .clipShape(Capsule())
                    .frame(width: 112, alignment: .leading)
                    .help(dim.label)
            } else {
                Color.clear.frame(width: 112, height: 0)
            }

            if let genModel = outfit.generatedByModel {
                Text("✨ \(genModel)")
                    .font(.system(size: 10, weight: .semibold))
                    .lineLimit(1)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.purple.opacity(0.14))
                    .foregroundColor(.purple)
                    .clipShape(Capsule())
                    .help(genModel)
            }
        }
    }

    private func wardrobeOccasion(for outfit: WardrobeOutfit) -> some View {
        HStack(spacing: 6) {
            if let gp = outfit.sourceGarmentPath,
               FileManager.default.fileExists(atPath: gp),
               let gImg = AppViewModel.cachedThumbnail(path: gp, maxPixel: 120) {
                Image(nsImage: gImg)
                    .resizable()
                    .scaledToFit()
                    .frame(width: 22, height: 18)
                    .background(Color(NSColor.windowBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 3))
                    .onTapGesture {
                        previewItem = PreviewImageItem(title: "\(outfit.name)（原衣服图）", path: gp)
                    }
                    .help("点击查看原服装图")
            } else {
                Image(systemName: "tag")
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
            }

            TextField(
                "添加服装场合简介（如：适合商务洽谈、展厅接待、高端品鉴）",
                text: Binding(
                    get: {
                        vm.wardrobeOutfits.first(where: { $0.id == outfit.id })?.occasion
                            ?? outfit.occasion
                            ?? ""
                    },
                    set: { newVal in
                        vm.updateWardrobeOutfitOccasion(id: outfit.id, newOccasion: newVal)
                    }
                )
            )
            .textFieldStyle(.plain)
            .font(.caption)
            .foregroundColor(.secondary)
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

private struct WardrobeQualityView: View {
    let rating: WardrobeQuality?

    var body: some View {
        let warning = warningColor(for: rating?.minimum)
        let status = rating?.status ?? "待评分"
        VStack(alignment: .leading, spacing: 3) {
            scoreLabel("服装适配度", score: rating?.outfitFit)
            scoreLabel("脸还原度", score: rating?.faceRestoration)
            if let warning {
                Text("低分 · \(status)")
                    .fontWeight(.semibold)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 2)
                    .background(warning.opacity(0.22), in: Capsule())
            } else {
                Text(status)
                    .foregroundStyle(rating?.isRecommended == true ? Color.green : Color.secondary)
            }
        }
        .font(.caption2.monospacedDigit())
        .fixedSize(horizontal: true, vertical: false)
        .help(rating?.note ?? "点击重评检查服装和脸部")
    }

    private func scoreLabel(_ label: String, score: Int?) -> some View {
        let warning = warningColor(for: score)
        return Text("\(label) \(score.map(String.init) ?? "—")")
            .fontWeight(warning == nil ? .regular : .semibold)
            .foregroundStyle(warning ?? Color.primary)
    }

    private func warningColor(for score: Int?) -> Color? {
        guard let score, (0..<WardrobeQuality.recommendationThreshold).contains(score) else { return nil }
        return score < WardrobeQuality.minimumUsableScore ? .red : .orange
    }
}

private struct WardrobeTryOnTabView: View {
    @ObservedObject var vm: AppViewModel
    @Binding var previewItem: PreviewImageItem?

    private let stylePresets: [String] = [
        "浅绿真丝新中式旗袍，温婉显白",
        "香槟米白小香风套装，精致大气",
        "珍珠白温柔针织开衫配米色半裙",
        "柔雾紫法式雪纺茶歇连衣裙",
        "杏色桑蚕丝衬衫配浅卡其西装裤",
        "淡青暗纹新中式立领真丝上衣"
    ]

    private var pendingCount: Int {
        if vm.wardrobeTryOnInputMode == 2 { return vm.wardrobeComboCount }
        if vm.wardrobeTryOnInputMode == 1 {
            return vm.wardrobeTextStylesInput
                .split(whereSeparator: \.isNewline)
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
                .count
        }
        return vm.wardrobeGarmentQueue.filter(\.enabled).count
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            // 1. Base Portrait Anchor + Image Model Settings
            HStack(alignment: .top, spacing: 12) {
                // Base Character Portrait (五官与身材锚点，完整适配 16:9 三视图/定妆照不裁切)
                VStack(spacing: 5) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 10)
                            .fill(Color(NSColor.windowBackgroundColor))
                            .frame(width: 136, height: 80)
                            .overlay(
                                RoundedRectangle(cornerRadius: 10)
                                    .strokeBorder(
                                        vm.effectiveBasePortraitPath != nil ? Color.green.opacity(0.5) : Color.orange.opacity(0.6),
                                        style: StrokeStyle(lineWidth: 1.2, dash: vm.effectiveBasePortraitPath == nil ? [4] : [])
                                    )
                            )

                        if let basePath = vm.effectiveBasePortraitPath,
                           let nsImg = AppViewModel.cachedThumbnail(path: basePath, maxPixel: 300) {
                            Image(nsImage: nsImg)
                                .resizable()
                                .scaledToFit()
                                .frame(width: 132, height: 76)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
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

                    if !vm.wardrobeBaseImageMeta.isEmpty {
                        Text(vm.wardrobeBaseImageMeta)
                            .font(.system(size: 9.5, weight: .semibold).monospacedDigit())
                            .foregroundColor(.green)
                            .lineLimit(1)
                    }

                    Button(vm.effectiveBasePortraitPath == nil ? "上传基准图" : "更换基准图") {
                        openBasePortraitPicker()
                    }
                    .font(.caption2)
                    .buttonStyle(.link)
                }
                .frame(width: 140)

                // Model, Ratio, Quality, Count controls
                VStack(alignment: .leading, spacing: 7) {
                    HStack {
                        Text("生图模型")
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

                    Text("保人脸建议：优先 General image Pro 或 Seedream 5.0 Pro（Seedream 5.5 易轻微美颜改脸）")
                        .font(.system(size: 9.5))
                        .foregroundColor(.secondary)
                        .lineLimit(1)

                    HStack(spacing: 12) {
                        HStack(spacing: 4) {
                            Text("画幅").font(.caption).foregroundColor(.secondary)
                            Picker("", selection: $vm.wardrobeImageRatio) {
                                ForEach(vm.wardrobeRatioOptions, id: \.self) { r in
                                    Text(r == "auto" ? "自动 (\(vm.wardrobeDetectedRatio))" : r).tag(r)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 106)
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

                    Toggle("保持原图多视图构图与背景，并锁定花花颈间满绿翡翠吊坠", isOn: $vm.wardrobeKeepEmeraldPendant)
                        .font(.caption)
                        .toggleStyle(.checkbox)
                }
            }
            .padding(10)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))

            // 2. Unified Input Mode Switcher (0 = 单件/宫格自动识别合并入口, 1 = 服装文字描述)
            HStack(spacing: 8) {
                Picker("", selection: $vm.wardrobeTryOnInputMode) {
                    Text("衣柜搭配").tag(2)
                    Text("服装图（单件/宫格自动识别）").tag(0)
                    Text("服装文字描述").tag(1)
                }
                .pickerStyle(.segmented)
                .labelsHidden()

                if vm.wardrobeTryOnInputMode == 0 {
                    Button(action: openGarmentPicker) {
                        Label("上传服装图", systemImage: "plus.circle.fill")
                            .font(.caption.bold())
                    }
                    .controlSize(.small)

                    if !vm.wardrobeGarmentQueue.isEmpty {
                        Button("清空") {
                            vm.clearGarmentQueue()
                        }
                        .font(.caption2)
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(vm.isSplittingWardrobeGrid || vm.isGeneratingWardrobe)
                    }
                }
            }

            // 3. Input Body
            if vm.wardrobeTryOnInputMode == 2 {
                VStack(alignment: .leading, spacing: 12) {
                    Text("当前搭配").font(.headline)
                    if vm.selectedWardrobeCatalogItems.isEmpty {
                        Text("从衣柜选服装、发型或配饰。多选服装时，每件服装生成一套独立搭配。")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                    WardrobeComboBar(vm: vm, inCatalog: false)
                    Spacer(minLength: 0)
                }
                .padding(12)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
            } else if vm.wardrobeTryOnInputMode == 0 {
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
                            Text("拖拽或点击上传单件衣服图或 2/3/4/5/6/8/9 宫格服装拼图")
                                .font(.subheadline.bold())
                                .multilineTextAlignment(.center)
                            Text("支持单件与多宫格混传多张，系统自动识别单件或自动切格展开为独立单品")
                                .font(.caption)
                                .foregroundColor(.secondary)
                                .multilineTextAlignment(.center)
                            Button("选择 1 张或多张服装图片", action: openGarmentPicker)
                                .buttonStyle(.borderedProminent)
                                .tint(.purple)
                                .controlSize(.small)
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .contentShape(Rectangle())
                        .onTapGesture { openGarmentPicker() }
                    } else {
                        VStack(spacing: 0) {
                            HStack(spacing: 8) {
                                if vm.isSplittingWardrobeGrid {
                                    ProgressView().controlSize(.mini)
                                    Text("正在自动识别单件 / 宫格并切分…")
                                        .font(.caption2.bold())
                                        .foregroundColor(.purple)
                                } else {
                                    Text("待生成单品：已选 \(vm.wardrobeGarmentQueue.filter(\.enabled).count) / \(vm.wardrobeGarmentQueue.count) 件（支持单件与宫格混传）")
                                        .font(.caption2.bold())
                                        .foregroundColor(.secondary)
                                }
                                Spacer()
                                let allSelected = vm.wardrobeGarmentQueue.allSatisfy(\.enabled)
                                Button(allSelected ? "全不选" : "全选") {
                                    vm.toggleAllGarmentsEnabled(!allSelected)
                                }
                                .font(.caption2)
                                .buttonStyle(.link)
                            }
                            .padding(.horizontal, 10)
                            .padding(.top, 7)
                            .padding(.bottom, 4)

                            ScrollView {
                                LazyVStack(spacing: 7) {
                                    ForEach($vm.wardrobeGarmentQueue) { $item in
                                        HStack(spacing: 8) {
                                            Toggle("", isOn: $item.enabled)
                                                .toggleStyle(.checkbox)
                                                .labelsHidden()

                                            if let nsImg = AppViewModel.cachedThumbnail(path: item.garmentPath, maxPixel: 220) {
                                                Image(nsImage: nsImg)
                                                    .resizable()
                                                    .scaledToFit()
                                                    .frame(width: 88, height: 68)
                                                    .padding(2)
                                                    .background(Color(NSColor.textBackgroundColor))
                                                    .clipShape(RoundedRectangle(cornerRadius: 7))
                                                    .overlay(
                                                        RoundedRectangle(cornerRadius: 7)
                                                            .stroke(Color.primary.opacity(0.10), lineWidth: 0.8)
                                                    )
                                                    .opacity(item.enabled ? 1.0 : 0.4)
                                                    .contentShape(Rectangle())
                                                    .onTapGesture {
                                                        previewItem = PreviewImageItem(title: item.name, path: item.garmentPath)
                                                    }
                                                    .help("点击查看完整原图")
                                            } else {
                                                RoundedRectangle(cornerRadius: 7)
                                                    .fill(Color.secondary.opacity(0.15))
                                                    .frame(width: 88, height: 68)
                                            }

                                            VStack(alignment: .leading, spacing: 4) {
                                                HStack(spacing: 5) {
                                                    TextField("穿搭名称（会显示在衣柜与视频卡片上）", text: $item.name)
                                                        .textFieldStyle(.roundedBorder)
                                                        .font(.caption.bold())

                                                    let isMulti = item.detectedLayout != "1x1" && item.detectedLayout != "识别中…"
                                                    Text(item.detectedLayout == "1x1" ? "单件" : (isMulti ? "自动切格 \(item.detectedLayout)" : item.detectedLayout))
                                                        .font(.system(size: 9.5, weight: .semibold))
                                                        .padding(.horizontal, 5)
                                                        .padding(.vertical, 1.5)
                                                        .background(isMulti ? Color.purple.opacity(0.15) : Color.green.opacity(0.14))
                                                        .foregroundColor(isMulti ? .purple : .green)
                                                        .clipShape(Capsule())

                                                    if let gDim = AppViewModel.inspectImageInfo(path: item.garmentPath) {
                                                        Text(gDim.label)
                                                            .font(.system(size: 9, weight: .medium).monospacedDigit())
                                                            .padding(.horizontal, 5)
                                                            .padding(.vertical, 1.5)
                                                            .background(Color.secondary.opacity(0.13))
                                                            .foregroundColor(.secondary)
                                                            .clipShape(Capsule())
                                                    }
                                                }
                                                TextField("可选微调说明（如：改成七分袖、配白色长裤）", text: $item.note)
                                                    .textFieldStyle(.roundedBorder)
                                                    .font(.caption2)
                                            }

                                            Menu("重切") {
                                                Button("还原为单件原图 (1×1)") {
                                                    vm.resplitGarmentItem(id: item.id, gridCount: 1)
                                                }
                                                Button("重新自动识别") {
                                                    vm.resplitGarmentItem(id: item.id, gridCount: 0)
                                                }
                                                Divider()
                                                ForEach([2, 3, 4, 5, 6, 8, 9], id: \.self) { cnt in
                                                    Button("强制按 \(cnt) 宫格切分") {
                                                        vm.resplitGarmentItem(id: item.id, gridCount: cnt)
                                                    }
                                                }
                                            }
                                            .font(.caption2)
                                            .menuStyle(.borderedButton)
                                            .controlSize(.mini)
                                            .frame(width: 52)
                                            .disabled(vm.isSplittingWardrobeGrid || vm.isGeneratingWardrobe)
                                            .help("如识别偏差，可一键还原单件原图或指定 2/3/4/5/6/8/9 宫格重切")

                                            Button(action: { vm.removeGarmentFromQueue(id: item.id) }) {
                                                Image(systemName: "xmark.circle.fill")
                                                    .foregroundColor(.secondary)
                                            }
                                            .buttonStyle(.plain)
                                        }
                                        .padding(7)
                                        .background(Color(NSColor.windowBackgroundColor))
                                        .clipShape(RoundedRectangle(cornerRadius: 8))
                                        .overlay(
                                            RoundedRectangle(cornerRadius: 8)
                                                .stroke(item.enabled ? Color.primary.opacity(0.08) : Color.clear, lineWidth: 0.8)
                                        )
                                    }
                                }
                                .padding(8)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .onDrop(of: [UTType.fileURL], isTargeted: $vm.isGarmentDropTargeted) { providers in
                    handleMultiImageDrop(providers) { urls in
                        vm.addGarmentsToQueue(urls: urls)
                    }
                }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Text("每行写 1 套穿搭描述（一次可写多行批量生成，也可点下方快捷风格追加）：")
                        .font(.caption)
                        .foregroundColor(.secondary)

                    ScrollView(.horizontal, showsIndicators: false) {
                        LazyHStack(spacing: 6) {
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
            }

            // 4. Optional Global Prompt Tweak (persisted across launches + 16:9 3-view preset)
            HStack(spacing: 6) {
                Text("全局补充")
                    .font(.caption)
                    .foregroundColor(.secondary)
                TextField("可选（如：生成16:9角色图，白底，1/3 半身大头照，2/3 全身三视图）", text: $vm.wardrobeExtraPrompt)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
                Button("16:9三视图预设") {
                    vm.wardrobeExtraPrompt = "生成16:9角色图，白底，1/3 半身大头照，2/3 全身三视图"
                }
                .font(.caption2)
                .buttonStyle(.bordered)
                .controlSize(.mini)
                .help("一键填入 16:9 白底（1/3 半身大头照 + 2/3 全身三视图）布局提示词")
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
            Button {
                if vm.wardrobeTryOnInputMode == 2 {
                    vm.generateOutfitsFromWardrobeCombo()
                } else {
                    vm.generateWardrobeOutfits()
                }
            } label: {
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
                                : (vm.wardrobeTryOnInputMode == 2 ? "请先选择衣柜单品" : "请先上传衣服图或输入穿搭描述")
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
        panel.title = "选择单件或宫格服装图片（支持混选多张，自动识别切格）"
        panel.allowedContentTypes = [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, !panel.urls.isEmpty {
            vm.addGarmentsToQueue(urls: panel.urls)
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
                    referenceImage(ref)
                        .accessibilityLabel(ref.filename)
                        .help(ref.filename)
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
                ReferenceBackupButton(slot: slot, vm: vm)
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

    @ViewBuilder
    private func referenceImage(_ ref: LockedReference) -> some View {
        if let thumbnail = AppViewModel.cachedThumbnail(path: ref.path, maxPixel: 320) {
            Image(nsImage: thumbnail)
                .resizable()
                .scaledToFit()
                .frame(maxWidth: .infinity, maxHeight: 74)
                .padding(1)
                .clipShape(RoundedRectangle(cornerRadius: 8))
        } else {
            Text(ref.filename).font(.caption2).padding(6)
        }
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
                ReferenceBackupButton(slot: slot, vm: vm)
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

private struct ReferenceBackupButton: View {
    let slot: ReferenceSlot
    @ObservedObject var vm: AppViewModel

    private var count: Int { vm.referenceBackups[slot]?.count ?? 0 }

    var body: some View {
        Button("备份 \(count)") { vm.openReferenceBackups(for: slot) }
            .font(.system(size: 10))
            .buttonStyle(.link)
            .accessibilityLabel("\(slot.title)备份 \(count) 项")
            .help("查看或更换\(slot.title)备份参考")
    }
}

private struct ReferenceBackupSheet: View {
    let slot: ReferenceSlot
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    private var backups: [ReferenceBackup] { vm.referenceBackups[slot] ?? [] }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("\(slot.title)备份参考（\(backups.count)）").font(.headline)
                Spacer()
                Button("导入备份", action: openBackupPicker)
                Button("完成") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            if let current = vm.lockedRefs[slot] {
                Text("当前使用 · \(current.filename)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Divider()
            if backups.isEmpty {
                Text(slot.isAudio ? "可导入 MP3、WAV 或 M4A 参考音频。" : "可导入图片作为备份参考。")
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(backups) { backup in
                            backupRow(backup)
                            Divider()
                        }
                    }
                }
            }
        }
        .padding(18)
        .frame(width: 640, height: 490)
        .onDisappear {
            if vm.playingReferenceBackupPath != nil { vm.stopAudioPreview() }
        }
    }

    private func backupRow(_ backup: ReferenceBackup) -> some View {
        HStack(spacing: 12) {
            if slot.isAudio {
                let isPlaying = vm.playingReferenceBackupPath == backup.id
                Button { vm.toggleReferenceBackupPreview(backup) } label: {
                    Image(systemName: isPlaying ? "stop.circle.fill" : "play.circle.fill")
                        .font(.title2)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(isPlaying ? "停止试听" : "试听 \(backup.filename)")
            } else if let image = AppViewModel.cachedThumbnail(path: backup.id, maxPixel: 250) {
                Image(nsImage: image)
                    .resizable()
                    .scaledToFit()
                    .frame(width: 134, height: 76)
                    .background(Color(NSColor.windowBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 6))
                    .accessibilityHidden(true)
            }
            Text(backup.filename)
                .lineLimit(2)
            Spacer()
            if vm.lockedRefs[slot]?.path == backup.id {
                Label("使用中", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.secondary)
            } else {
                Button("设为当前") { vm.useReferenceBackup(backup, slot: slot) }
                    .accessibilityLabel("设为当前 \(backup.filename)")
            }
        }
        .padding(.vertical, 8)
        .padding(.horizontal, 2)
    }

    private func openBackupPicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.title = "导入\(slot.title)备份参考"
        panel.allowedContentTypes = slot.isAudio ? [.mp3, .wav, .mpeg4Audio, .audio] : [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK {
            vm.importReferenceBackups(slot: slot, urls: panel.urls)
        }
    }
}
