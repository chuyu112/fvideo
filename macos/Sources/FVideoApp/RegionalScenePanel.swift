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
                RegionSceneCell(
                    choices: vm.sceneChoices(regionID: region.id, slot: slot),
                    label: "\(region.name) · \(slot == .lobby ? "展厅" : "门头")",
                    expanded: expanded
                )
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
                    Text("固定首选 · 无次选")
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
