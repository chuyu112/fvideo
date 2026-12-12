import SwiftUI

enum RegionSceneChoices {
    case regional([URL])
    case sharedDefault(LockedReference?)
    case missing([String])
}

struct RegionalScenePanel: View {
    @ObservedObject var vm: AppViewModel
    @Binding var showAll: Bool

    var body: some View {
        let selected = vm.presetRegions.filter { vm.selectedRegions.contains($0.name) }
        let regions = selected.isEmpty ? vm.presetRegions : selected
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label("地区配图", systemImage: "photo.on.rectangle.angled")
                    .font(.subheadline.bold())
                Text(selected.isEmpty ? "全部预设地区" : "已选 \(selected.count) 个预设地区")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Spacer()
                Button("查看总览") {
                    vm.reloadRegionalSceneIndex()
                    showAll = true
                }
                .buttonStyle(.link)
            }
            RegionSceneTable(regions: regions, vm: vm, expanded: false)
                .id(regions.map(\.id))
        }
        .onAppear { vm.reloadRegionalSceneIndex() }
    }
}

struct RegionalSceneOverview: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("各地区门头与展厅").font(.title2.bold())
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            RegionSceneTable(regions: vm.presetRegions, vm: vm, expanded: true)
        }
        .padding(20)
        .frame(width: 740, height: 580)
    }
}

private struct RegionSceneTable: View {
    let regions: [RegionOption]
    @ObservedObject var vm: AppViewModel
    let expanded: Bool

    private var countryWidth: CGFloat { expanded ? 100 : 62 }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text("国家 / 地区").frame(width: countryWidth, alignment: .leading)
                Text("门头").frame(maxWidth: .infinity)
                Text("展厅").frame(maxWidth: .infinity)
            }
            .font(.caption.bold())
            .foregroundColor(.secondary)
            Divider()
            if !expanded && regions.count == 1, let region = regions.first {
                row(region)
            } else {
                ScrollView {
                    LazyVStack(spacing: 5) {
                        ForEach(regions) { region in
                            row(region)
                            Divider()
                        }
                    }
                }
                .frame(height: expanded ? nil : 162)
            }
        }
    }

    private func row(_ region: RegionOption) -> some View {
        HStack(alignment: .center, spacing: 6) {
            VStack(alignment: .leading, spacing: 3) {
                Text(region.flag).accessibilityHidden(true)
                Text(region.name).font(expanded ? .headline : .caption.bold())
            }
            .frame(width: countryWidth, alignment: .leading)

            ForEach([ReferenceSlot.storefront, .lobby]) { slot in
                SceneSelector(vm: vm, region: region, slot: slot, expanded: expanded)
                .frame(maxWidth: .infinity)
            }
        }
    }
}

private struct RegionSceneCell: View {
    let choices: RegionSceneChoices
    let label: String
    let expanded: Bool

    private var height: CGFloat { expanded ? 112 : 49 }

    var body: some View {
        VStack(spacing: 3) {
            switch choices {
            case .regional(let urls):
                if urls.count == 1, let url = urls.first {
                    thumbnail(url)
                    Text("使用中")
                } else {
                    ScrollView(.horizontal, showsIndicators: true) {
                        HStack(spacing: 4) {
                            ForEach(urls.indices, id: \.self) { index in
                                thumbnail(urls[index]).frame(width: height * 1.6)
                            }
                        }
                    }
                    Text("同级随机 · \(urls.count) 选 1")
                        .help("按批次和任务编号抽取。同一任务重试时，候选列表不变就沿用同一张。")
                }
            case .sharedDefault(let ref):
                if let ref {
                    thumbnail(URL(fileURLWithPath: ref.path))
                    Text("使用公共默认图")
                } else {
                    Text("未配图").foregroundColor(.secondary)
                }
            case .missing(let paths):
                Label("地区图缺失", systemImage: "exclamationmark.triangle")
                    .foregroundColor(.orange)
                    .help(paths.joined(separator: "\n"))
                Text("需补齐文件")
            }
        }
        .font(.caption2)
        .frame(minHeight: height + 15)
    }

    @ViewBuilder
    private func thumbnail(_ url: URL) -> some View {
        if let image = AppViewModel.cachedThumbnail(path: url.path, maxPixel: expanded ? 560 : 240) {
            Image(nsImage: image)
                .resizable()
                .scaledToFit()
                .frame(maxWidth: .infinity)
                .frame(height: height)
                .accessibilityLabel("\(label) · \(url.lastPathComponent)")
                .help(url.lastPathComponent)
        } else {
            Label("图片无法读取", systemImage: "photo")
                .frame(height: height)
                .help(url.lastPathComponent)
        }
    }
}

private struct SceneSelector: View {
    @ObservedObject var vm: AppViewModel
    let region: RegionOption
    let slot: ReferenceSlot
    let expanded: Bool
    @State private var selecting = false

    var body: some View {
        let title = region.name + " · " + (slot == .lobby ? "展厅" : "门头")
        VStack(spacing: 2) {
            RegionSceneCell(choices: vm.sceneChoices(regionID: region.id, slot: slot),
                            label: title, expanded: expanded)
            Button("更换") {
                vm.reloadReferenceBackups()
                vm.reloadRegionalSceneIndex()
                selecting = true
            }
            .buttonStyle(.link)
            .font(.caption)
            .accessibilityLabel("更换" + title)
        }
        .sheet(isPresented: $selecting) {
            RegionalBackupPicker(vm: vm, region: region, slot: slot, title: title)
        }
    }
}

private struct RegionalBackupPicker: View {
    @ObservedObject var vm: AppViewModel
    let region: RegionOption
    let slot: ReferenceSlot
    let title: String
    @Environment(\.dismiss) private var dismiss
    @State private var message = ""
    @State private var search = ""

    private var store: RegionSceneStore { RegionSceneStore(root: vm.projectRoot) }

    @State private var shared = false
    @State private var imported: [ReferenceBackup] = []

    private var directory: URL? {
        RegionSceneStore.folder(region: region.id, slot: slot.rawValue).map {
            vm.projectRoot.appendingPathComponent($0, isDirectory: true)
        }
    }

    private func reloadImported() {
        guard let directory else { return }
        imported = vm.referenceBackupFiles(for: slot, directory: directory)
    }

    private var backups: [ReferenceBackup] {
        // Keep the existing flat library accessible. New imports are scoped by folder, regardless of filename.
        let names = vm.presetRegions.map(\.name)
        let legacy = (vm.referenceBackups[slot] ?? []).filter { file in
            if shared { return !names.contains(where: { file.filename.contains($0) }) }
            return file.filename.contains(region.name) && !imported.contains(where: {
                $0.filename == file.filename && FileManager.default.contentsEqual(atPath: $0.id, andPath: file.id)
            })
        }
        return ((shared ? [] : imported) + legacy).filter {
            search.isEmpty || $0.filename.localizedCaseInsensitiveContains(search)
        }
    }

    private func importImages() {
        guard let directory else { return }
        let panel = NSOpenPanel()
        panel.title = "导入" + title + "备选图"
        panel.allowedContentTypes = [.image]
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return }
        vm.importReferenceBackups(slot: slot, urls: panel.urls, into: directory)
        shared = false
        search = ""
        message = ""
        reloadImported()
    }

    private var current: [URL] {
        switch vm.sceneChoices(regionID: region.id, slot: slot) {
        case .regional(let urls): return urls
        case .sharedDefault(let ref): return ref.map { [URL(fileURLWithPath: $0.path)] } ?? []
        case .missing: return []
        }
    }

    private func choose(_ url: URL?) {
        do {
            if let url, AppViewModel.cachedThumbnail(path: url.path, maxPixel: 560) == nil {
                throw CocoaError(.fileReadCorruptFile)
            }
            guard let directory else { throw CocoaError(.fileWriteInvalidFileName) }
            var selected = url
            if let url, url.deletingLastPathComponent().standardizedFileURL.path != directory.standardizedFileURL.path {
                selected = try vm.storeReferenceBackup(slot: slot, source: url, in: directory).url
            }
            try store.apply(region: region.id, slot: slot.rawValue, backup: selected)
            vm.reloadRegionalSceneIndex()
            vm.showNotice(title + (url == nil ? "已恢复默认" : "已更换"), isError: false)
            dismiss()
        } catch {
            message = "无法更换配图，" + error.localizedDescription
        }
    }

    var body: some View {
        let active = current
        let files = backups
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(title).font(.title2.bold())
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            HStack(spacing: 14) {
                RegionSceneCell(choices: vm.sceneChoices(regionID: region.id, slot: slot),
                                label: title, expanded: true).frame(width: 210)
                VStack(alignment: .leading, spacing: 6) {
                    Text(active.map(\.lastPathComponent).joined(separator: "、"))
                        .lineLimit(2).font(.callout.bold())
                    Text("可一次导入多张。点「设为当前」后，新任务固定使用这张图，原图保留。")
                        .font(.caption).foregroundColor(.secondary)
                    if store.canRestore(region.id, slot.rawValue) {
                        Button("恢复地区默认") { choose(nil) }
                    }
                }
                Spacer()
            }
            Divider()
            HStack {
                Picker("备选图库", selection: $shared) {
                    Text(region.name + "备选").tag(false)
                    Text("公共图库").tag(true)
                }.labelsHidden().pickerStyle(.segmented).frame(width: 225)
                Spacer()
                TextField("搜索文件名", text: $search).frame(width: 180)
                Button("导入到" + region.name + "备选") { importImages() }
                    .disabled(directory == nil)
            }
            if !message.isEmpty { Text(message).foregroundColor(.red) }
            ScrollView {
                if files.isEmpty { Text(search.isEmpty ? "暂无备选图，可一次导入多张" : "没有匹配的图片").foregroundColor(.secondary).padding() }
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14), count: 3), spacing: 16) {
                    ForEach(files) { file in
                        VStack(spacing: 6) {
                            if let image = AppViewModel.cachedThumbnail(path: file.url.path, maxPixel: 560) {
                                Image(nsImage: image).resizable().scaledToFit()
                                    .frame(maxWidth: .infinity).frame(height: 112)
                                    .background(Color.secondary.opacity(0.06)).cornerRadius(6)
                            } else {
                                Text("图片无法读取").frame(height: 112)
                            }
                            Text(file.url.deletingPathExtension().lastPathComponent)
                                .font(.caption).lineLimit(1).truncationMode(.middle).help(file.filename)
                            if active.count == 1 && active[0].standardizedFileURL.path == file.url.standardizedFileURL.path {
                                Label("使用中", systemImage: "checkmark.circle.fill").foregroundColor(.green)
                            } else {
                                Button("设为当前") { choose(file.url) }
                                    .accessibilityLabel("设为当前 · " + file.filename)
                            }
                        }
                    }
                }.padding(.trailing, 8)
            }
        }
        .padding(20).frame(width: 760, height: 610)
        .onAppear { reloadImported() }
    }
}
