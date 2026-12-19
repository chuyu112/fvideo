import SwiftUI
import AVFoundation
import UniformTypeIdentifiers

/// Only read the task list. All file access, project creation and exports stay local.
private struct EditroomTask: Identifiable {
    let id: String
    let run: String
    let job: String
    let title: String
    let region: String
    let detail: String
    let videos: [EditroomFile]
    let subtitles: [EditroomFile]

    init?(_ batch: BatchRecord, _ item: BatchJob) {
        var candidates = [("当前成片", item.outputPath), ("配乐版", item.scoredVideoPath),
                          ("原始视频", item.originalOutputPath), ("高清底片", item.cleanMasterPath),
                          ("已保存版本", item.savedMoviePath)]
        for (name, paths) in [("成片", item.outputPaths), ("原片", item.sourceVideoPaths), ("底片", item.cleanMasterPaths)] {
            for (index, path) in (paths ?? []).enumerated() {
                candidates.append(("\(name) \(index + 1)", path))
            }
        }
        videos = EditroomFile.available(candidates)
        guard let first = videos.first else { return nil }
        subtitles = EditroomFile.available([("中文字幕", item.subtitleZhPath), ("英文字幕", item.subtitleEnPath)], srt: true)
        run = batch.id
        job = item.id
        id = "\(batch.id)/\(item.id)"
        title = item.title.isEmpty ? first.id.lastPathComponent : item.title
        region = item.region
        detail = "#\(item.index)  ·  \(item.duration ?? batch.duration) 秒  ·  \(batch.formattedCreatedAt)"
    }

    func matches(_ query: String) -> Bool {
        query.isEmpty || [title, region, detail].contains { $0.localizedCaseInsensitiveContains(query) }
            || videos.contains { $0.id.lastPathComponent.localizedCaseInsensitiveContains(query) }
    }

    func preferredVideo(for query: String, selected: URL? = nil) -> EditroomFile {
        if let selected, let file = videos.first(where: { $0.id == selected }) { return file }
        if !query.isEmpty, let match = videos.first(where: {
            $0.id.lastPathComponent.localizedCaseInsensitiveContains(query)
        }) { return match }
        return videos[0]
    }
}

private struct EditroomThumbnail: View {
    let url: URL?
    @State private var frame: CGImage?

    var body: some View {
        Color.black.opacity(0.92)
            .overlay {
                if let frame {
                    Image(decorative: frame, scale: 1).resizable().scaledToFit()
                } else {
                    Image(systemName: "film").foregroundStyle(.gray)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 7))
            .task(id: url) {
                frame = nil
                guard let url else { return }
                let generator = AVAssetImageGenerator(asset: AVURLAsset(url: url))
                generator.appliesPreferredTrackTransform = true
                generator.maximumSize = CGSize(width: 520, height: 520)
                let image = try? await generator.image(at: .zero)
                if !Task.isCancelled { frame = image?.image }
            }
    }
}

struct EditroomTaskPicker: View {
    private let localOnly: Bool
    @StateObject private var reader = AppViewModel(runwayScoringOnly: true)
    @State private var rows: [EditroomTask] = []
    @State private var projects: [EditroomDocument] = []
    @State private var nextOffset: Int?
    @State private var loading = false
    @State private var preparing = false
    @State private var offline = false
    @State private var message: String?
    @State private var query = ""
    @State private var local: Bool
    @State private var selection: String?
    @State private var version: URL?
    @State private var subtitle: URL?
    @State private var targeted = false
    @State private var libraryRequest = UUID()
    @State private var previewRevision = UUID()

    init(localOnly: Bool = false) {
        self.localOnly = localOnly
        _local = State(initialValue: localOnly)
    }

    private var root: URL { reader.workspaceDir.appendingPathComponent("editroom") }
    private var search: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var visible: [EditroomTask] { rows.filter { $0.matches(search) } }
    private var documents: [EditroomDocument] { projects.filter { $0.matches(search) } }

    var body: some View {
        VStack(spacing: 12) {
            HStack(spacing: 12) {
                if localOnly {
                    Text("本地工程  \(projects.count)").font(.headline)
                } else {
                    Picker("来源", selection: $local) {
                        Text("视频任务  \(rows.count)").tag(false)
                        Text("本地工程  \(projects.count)").tag(true)
                    }.pickerStyle(.segmented).labelsHidden().fixedSize()
                }
                if loading || preparing { ProgressView().controlSize(.small) }
                Spacer()
                Button("工程目录") { revealProjects() }
                Button { Task { await refresh() } } label: { Image(systemName: "arrow.clockwise") }
                    .help("刷新任务和工程").keyboardShortcut("r").disabled(loading)
                Button { chooseMedia() } label: { Label("打开本地文件…", systemImage: "folder") }
                    .buttonStyle(.borderedProminent).keyboardShortcut("o")
            }
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("搜索标题、地区或文件名", text: $query).textFieldStyle(.plain)
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary).help("清空搜索")
                }
            }.padding(8).background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))

            if let message {
                HStack {
                    Label(message, systemImage: "exclamationmark.triangle").textSelection(.enabled)
                    Spacer()
                    Button { self.message = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain)
                }.foregroundStyle(.orange)
            }

            HStack(spacing: 0) {
                results
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                Divider()
                inspector.frame(width: 280).padding(14)
            }
            .background(Color(nsColor: .controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(.quaternary))
            HStack {
                if preparing {
                    Text("正在打开工程，请稍候…")
                } else if offline {
                    Label("FVideo 服务未连接，仍可剪辑本地文件和已有工程", systemImage: "wifi.slash")
                } else {
                    Label("工程独立保存，不改 FVideo 原片", systemImage: "checkmark.shield")
                }
                Spacer()
                Text("可拖入视频、视频和 SRT，或 .room 工程")
            }.font(.caption).foregroundStyle(.secondary)
        }
        .padding(18)
        .frame(minWidth: 740, minHeight: 500)
        .disabled(preparing)
        .overlay {
            if targeted { RoundedRectangle(cornerRadius: 12).stroke(Color.accentColor, lineWidth: 3).padding(4) }
        }
        .dropDestination(for: URL.self) { urls, _ in
            guard !preparing else { return false }
            return importFiles(urls)
        } isTargeted: { targeted = $0 }
        .onChange(of: local) { _ in
            query = ""
            selection = local ? projects.first?.id.path : rows.first?.id
            resetOptions()
        }
        .onChange(of: selection) { _ in resetOptions() }
        .onChange(of: query) { _ in
            if local ? !documents.contains(where: { $0.id.path == selection }) : !visible.contains(where: { $0.id == selection }) {
                selection = nil
            }
        }
        .task { await refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await readLibrary() }
        }
    }

    @ViewBuilder private var results: some View {
        let tasks = visible
        let rooms = documents
        if (local ? rooms.isEmpty : tasks.isEmpty) && (local || nextOffset == nil) {
            VStack(spacing: 12) {
                Image(systemName: search.isEmpty ? "film.stack" : "magnifyingglass").font(.largeTitle)
                if !local && loading {
                    Text("正在读取任务…")
                } else if !search.isEmpty {
                    Text("没有匹配的结果")
                    Button("清空搜索") { query = "" }
                } else if local {
                    Text("还没有本地工程")
                    Text("首次剪辑后，工程会出现在这里。").font(.callout)
                } else {
                    Text(offline ? "暂时无法连接 FVideo" : "没有可剪辑的任务")
                    if !rooms.isEmpty { Button("查看本地工程") { local = true } }
                }
            }.foregroundStyle(.secondary)
        } else {
            List(selection: $selection) {
                if local {
                    ForEach(rooms) { doc in
                        entry(image: doc.snapshot, title: doc.labels.title, region: doc.labels.region,
                            detail: doc.modified.formatted(date: .abbreviated, time: .shortened),
                            caption: doc.labels.version + "  ·  " + (doc.labels.subtitle ?? doc.id.lastPathComponent))
                        .tag(doc.id.path)
                    }
                } else {
                    ForEach(tasks) { row in
                        entry(image: row.preferredVideo(for: search).id, title: row.title, region: row.region, detail: row.detail,
                            caption: row.videos.map(\.title).joined(separator: "  ·  "))
                        .tag(row.id)
                    }
                    if let nextOffset {
                        Button("加载更早任务") { Task { await load(offset: nextOffset) } }
                            .disabled(loading).padding(.vertical, 8)
                    }
                }
            }.listStyle(.inset)
            .contextMenu(forSelectionType: String.self) { keys in
                if let key = keys.first {
                    Button("打开剪辑") { openSelection(key) }
                }
            } primaryAction: { keys in
                if let key = keys.first { openSelection(key) }
            }
        }
    }

    private func entry(image: URL?, title: String, region: String, detail: String, caption: String) -> some View {
        HStack(spacing: 12) {
            // Only decode assets for visible list rows.
            EditroomThumbnail(url: image).frame(width: 68, height: 72).id(previewRevision)
            VStack(alignment: .leading, spacing: 5) {
                Text(title).fontWeight(.semibold).lineLimit(2)
                Text([region, detail].filter { !$0.isEmpty }.joined(separator: "  ·  ")).lineLimit(1)
                Text(caption).lineLimit(1).truncationMode(.middle).font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }.padding(.vertical, 5).contentShape(Rectangle())
    }

    @ViewBuilder private var inspector: some View {
        if local, let doc = documents.first(where: { $0.id.path == selection }) {
            VStack(alignment: .leading, spacing: 10) {
                EditroomThumbnail(url: doc.snapshot).frame(minHeight: 90).id(previewRevision)
                Text(doc.labels.title).font(.headline).lineLimit(2)
                Text(doc.labels.version + (doc.labels.subtitle == nil ? "" : "  ·  已导入 SRT")).foregroundStyle(.secondary)
                Text(doc.id.lastPathComponent).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                if !doc.readable {
                    Text("工程文件异常，请在目录中检查。").foregroundStyle(.orange)
                } else if doc.snapshot == nil {
                    Text("素材副本缺失，打开后可能需要重新定位。").foregroundStyle(.orange)
                }
                actions("继续剪辑", url: doc.id, disabled: !doc.readable) { edit(doc.id) }
            }
        } else if !local, let row = visible.first(where: { $0.id == selection }) {
            let chosen = row.preferredVideo(for: search, selected: version)
            VStack(alignment: .leading, spacing: 10) {
                EditroomThumbnail(url: chosen.id).frame(minHeight: 90).id(previewRevision)
                Text(chosen.id.lastPathComponent).font(.callout).lineLimit(1).truncationMode(.middle).help(chosen.id.path)
                Picker("素材", selection: Binding(get: { chosen.id }, set: { version = $0 })) {
                    ForEach(row.videos) { file in
                        Text(file.title).tag(file.id)
                    }
                }.disabled(row.videos.count == 1)
                HStack {
                    Text("字幕")
                    Menu {
                        Button("不导入") { subtitle = nil }
                        ForEach(row.subtitles) { file in
                            Button(file.title) { subtitle = file.id }
                        }
                        Divider()
                        Button("选择 SRT 文件…", action: chooseSubtitle)
                    } label: {
                        Text(row.subtitles.first(where: { $0.id == subtitle })?.title ?? subtitle?.lastPathComponent ?? "不导入")
                            .lineLimit(1).truncationMode(.middle)
                    }
                }
                Text(subtitle == nil ? "保留原视频画面和音轨。可选 SRT 添加可编辑字幕。" :
                    "使用独立字幕工程。原片已压入的字幕会与新字幕叠加。")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                actions("打开剪辑", url: chosen.id) { edit(chosen.id, row: row, version: chosen.title, srt: subtitle) }
            }
        } else {
            VStack(spacing: 12) {
                Spacer()
                Image(systemName: "rectangle.stack.badge.plus").font(.largeTitle).foregroundStyle(.secondary)
                Text(local ? "选择工程继续剪辑" : "选择任务预览素材").font(.headline)
                Text("本地导入时，可同时选中一个视频和一个 SRT 文件，字幕将单独放在文字轨道。")
                    .multilineTextAlignment(.center).font(.callout).foregroundStyle(.secondary)
                    .padding(.horizontal, 12)
                Button("选择本地文件…", action: chooseMedia)
                Spacer()
            }
        }
    }

    private func actions(_ title: String, url: URL, disabled: Bool = false, action: @escaping () -> Void) -> some View {
        HStack {
            Button { NSWorkspace.shared.activateFileViewerSelecting([url]) } label: { Image(systemName: "folder") }
                .help("在访达中显示")
            Button(action: action) { Text(title).frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent).disabled(disabled)
        }.controlSize(.large)
    }

    private func resetOptions() {
        version = nil
        subtitle = nil
    }

    private func openSelection(_ key: String) {
        if local {
            if let doc = projects.first(where: { $0.id.path == key }) { edit(doc.id) }
        } else if let row = rows.first(where: { $0.id == key }) {
            let chosen = row.preferredVideo(for: search, selected: selection == key ? version : nil)
            edit(chosen.id, row: row, version: chosen.title, srt: selection == key ? subtitle : nil)
        }
    }

    private func readLibrary() async {
        let request = UUID()
        libraryRequest = request
        let directory = root
        do {
            let list = try await Task.detached(priority: .utility) { try EditroomFiles.library(at: directory) }.value
            if request == libraryRequest {
                projects = list
                if local && selection == nil { selection = documents.first?.id.path }
            }
        } catch {
            if request == libraryRequest { message = error.localizedDescription }
        }
    }

    private func refresh() async {
        message = nil
        previewRevision = UUID()
        await readLibrary()
        if !localOnly { await load() }
    }

    private func load(offset: Int = 0) async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        do {
            let obj = try await reader.apiRequest(method: "GET", path: "/api/v1/studio/batches",
                query: [URLQueryItem(name: "limit", value: "100"), URLQueryItem(name: "offset", value: String(offset))],
                timeout: 6)
            guard let raw = obj["batches"] else { throw URLError(.cannotParseResponse) }
            let data = try JSONSerialization.data(withJSONObject: raw)
            let (newRows, count) = try await Task.detached(priority: .userInitiated) {
                let page = try JSONDecoder().decode([BatchRecord].self, from: data)
                return (page.filter { !$0.isActive }.flatMap { run in
                    run.jobs.compactMap { EditroomTask(run, $0) }
                }, page.count)
            }.value
            var result = offset == 0 ? [] : rows
            var seen = Set(result.map(\.id))
            result.append(contentsOf: newRows.filter { seen.insert($0.id).inserted })
            rows = result
            if !local && selection == nil { selection = visible.first?.id }
            nextOffset = obj["has_more"] as? Bool == true && count > 0 ? offset + count : nil
            offline = false
        } catch {
            offline = true
            if rows.isEmpty && !projects.isEmpty && query.isEmpty { local = true }
        }
    }

    private var subtitleType: UTType { UTType(filenameExtension: "srt") ?? .plainText }

    private func chooseSubtitle() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [subtitleType]
        if panel.runModal() == .OK, let url = panel.url { subtitle = url }
    }

    private func chooseMedia() {
        let panel = NSOpenPanel()
        panel.message = "选择一个视频，可同时选择一个 SRT 字幕文件。也可以单独打开 .room 工程。"
        panel.allowsMultipleSelection = true
        panel.allowedContentTypes = [.movie, subtitleType, UTType(filenameExtension: "room") ?? .data]
        if panel.runModal() == .OK { _ = importFiles(panel.urls) }
    }

    private func importFiles(_ urls: [URL]) -> Bool {
        let srt = urls.filter { $0.pathExtension.lowercased() == "srt" }
        let files = urls.filter { $0.pathExtension.lowercased() != "srt" }
        guard urls.allSatisfy(\.isFileURL), files.count == 1, let file = files.first, srt.count <= 1,
              (file.pathExtension.lowercased() == "room" && srt.isEmpty) ||
              UTType(filenameExtension: file.pathExtension)?.conforms(to: .movie) == true else {
            message = "请选择一个视频，可附一个 SRT 文件。已有 .room 工程请单独打开。"
            return false
        }
        edit(file, srt: srt.first)
        return true
    }

    private func edit(_ url: URL, row: EditroomTask? = nil, version: String = "", srt: URL? = nil) {
        guard !preparing else { return }
        preparing = true
        message = nil
        Task {
            defer { preparing = false }
            do {
                if url.pathExtension.lowercased() == "room" {
                    guard let app = EditroomBridge.application else { throw EditroomProjects.Failure.helper }
                    try await EditroomBridge.open(url, with: app)
                } else {
                    let info = row.map { EditroomLabels(title: $0.title, region: $0.region, version: version, filename: url.lastPathComponent) }
                    try await EditroomBridge.edit(source: url, run: row?.run ?? "local",
                        job: row?.job ?? url.path, workspace: reader.workspaceDir, subtitle: srt, labels: info)
                }
                await readLibrary()
            } catch { message = error.localizedDescription }
        }
    }

    private func revealProjects() {
        do {
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
            NSWorkspace.shared.open(root)
        } catch { message = error.localizedDescription }
    }
}
