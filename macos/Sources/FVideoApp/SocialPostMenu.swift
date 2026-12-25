import SwiftUI

/// A cut owns only its exact siblings. Never reuse a different candidate's captions or post.
struct DeliveryFiles {
    let video: URL
    let bilingualMovie: URL?
    let zh: URL?
    let en: URL?
    let post: URL?
    var folder: URL { video.deletingLastPathComponent() }
    var all: [URL] { [video, bilingualMovie, zh, en, post].compactMap { $0 } }
    var paths: String { all.map(\.path).joined(separator: "\n") }

    static func companionStem(_ video: URL) -> String {
        let parent = video.deletingLastPathComponent().lastPathComponent
        let stem = video.deletingPathExtension().lastPathComponent
        if stem == parent + "_原片_无字幕" || stem == parent + "_成片_中英字幕" { return parent }
        return stem
    }

    static func pairedMovie(for file: URL) -> URL? {
        let folder = file.deletingLastPathComponent()
        let stem = folder.lastPathComponent
        guard file.deletingPathExtension().lastPathComponent == stem + "_原片_无字幕" else { return nil }
        return folder.appendingPathComponent(stem + "_成片_中英字幕.mp4")
    }

    init?(videoPath: String?, savedMoviePath: String? = nil) {
        guard let videoPath, videoPath.hasPrefix("/") else { return nil }
        let file = URL(fileURLWithPath: videoPath).standardizedFileURL
        guard Self.existing(file) != nil else { return nil }
        let stem = Self.companionStem(file)
        let parent = file.deletingLastPathComponent()
        video = file
        if let movie = Self.pairedMovie(for: file) {
            bilingualMovie = Self.existing(movie)
        } else if let savedMoviePath, savedMoviePath.hasPrefix("/"),
                  savedMoviePath.hasSuffix("_成片_中英字幕.mp4"), savedMoviePath != file.path {
            bilingualMovie = Self.existing(URL(fileURLWithPath: savedMoviePath))
        } else {
            bilingualMovie = nil
        }
        zh = Self.existing(parent.appendingPathComponent("\(stem)_zh.srt"))
        en = Self.existing(parent.appendingPathComponent("\(stem)_en.srt"))
        post = Self.existing(parent.appendingPathComponent("\(stem)_发布文案.txt"))
    }

    static func existing(_ url: URL) -> URL? {
        guard let info = try? FileManager.default.attributesOfItem(atPath: url.path),
              info[.type] as? FileAttributeType == .typeRegular,
              let size = info[.size] as? NSNumber, size.int64Value > 0 else { return nil }
        return url
    }
}

extension BatchJob {
    // Only the automatic export for this exact take can replace the preview.
    // A separate manual save, another candidate or an old Editroom cut cannot.
    private var pairedPreviewURL: URL? {
        guard status == "done", let source = outputPath, source.hasPrefix("/"),
              originalOutputPath == nil || originalOutputPath == source else { return nil }
        let url = URL(fileURLWithPath: source, isDirectory: false)
        if let track = subtitleTracks?.first(where: { $0.videoPath == source }) {
            guard track.movieError == nil, track.subtitleError == nil else { return nil }
            if let saved = track.savedMoviePath, saved == url.deletingPathExtension().path + "_成片_中英字幕.mp4" {
                return URL(fileURLWithPath: saved, isDirectory: false)
            }
        }
        return DeliveryFiles.pairedMovie(for: url)
    }

    var bilingualPlaybackPath: String? {
        guard let movie = pairedPreviewURL else { return nil }
        return DeliveryFiles.existing(movie)?.path
    }

    var preferredPlaybackPath: String? { bilingualPlaybackPath ?? outputPath }
    var playbackTitle: String { bilingualPlaybackPath == nil ? "播放" : "播放字幕版" }

    func matchesPreviewPath(_ path: String) -> Bool {
        outputPath == path || scoredVideoPath == path ||
            (path.hasSuffix("_成片_中英字幕.mp4") && pairedPreviewURL?.path == path)
    }

    func editingSource(forPreview path: String) -> String? {
        if path == scoredVideoPath { return path }
        return matchesPreviewPath(path) ? outputPath : nil
    }
}

enum SocialPostFile {
    static func url(for videoPath: String?) -> URL? {
        DeliveryFiles(videoPath: videoPath)?.post
    }
}

struct SocialPostMenu: View {
    let vm: AppViewModel
    let job: BatchJob

    var body: some View {
        if job.status == "done", let files = DeliveryFiles(videoPath: job.outputPath) {
            Menu {
                DeliveryFileActions(vm: vm, videoPath: files.video.path,
                                    savedMoviePath: job.originalOutputPath == nil ? job.savedMoviePath : nil)
                ForEach(Array((job.outputPaths ?? []).enumerated()), id: \.offset) { index, path in
                    if path != job.outputPath, DeliveryFiles(videoPath: path) != nil {
                        Menu("原片 \(index + 1)") { DeliveryFileActions(vm: vm, videoPath: path) }
                    }
                }
                ForEach(Array((job.cleanMasterPaths ?? []).enumerated()), id: \.offset) { index, path in
                    if DeliveryFiles(videoPath: path) != nil {
                        Menu("1080P 底片 \(index + 1)") { DeliveryFileActions(vm: vm, videoPath: path) }
                    }
                }
            } label: {
                Label(files.post == nil ? "文件路径" : "发布文案与路径", systemImage: "doc.text")
                    .font(.caption.bold())
            }
            .controlSize(.small)
            .fixedSize()
            .help("复制当前视频及同名文件的本机路径")
        }
    }
}

struct DeliveryFileActions: View {
    let vm: AppViewModel
    let videoPath: String
    var savedMoviePath: String? = nil

    var body: some View {
        if let files = DeliveryFiles(videoPath: videoPath, savedMoviePath: savedMoviePath) {
            if files.bilingualMovie != nil {
                Button("在 Finder 中显示中英字幕版") {
                    withFiles { current in
                        if let url = current.bilingualMovie { NSWorkspace.shared.activateFileViewerSelecting([url]) }
                    }
                }
                pathButton("复制中英字幕版 MP4 路径", \.bilingualMovie)
                Divider()
            }
            if files.post != nil {
                Button("复制发布文案") {
                    withFiles { current in
                        guard let url = current.post,
                              let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize,
                              size <= 1_048_576, let text = try? String(contentsOf: url, encoding: .utf8),
                              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                            vm.showNotice("发布文案为空或无法读取", isError: true)
                            return
                        }
                        copy(text, success: "已复制发布文案")
                    }
                }
                Button("打开文案文件") {
                    withFiles { current in
                        guard let url = current.post, NSWorkspace.shared.open(url) else {
                            vm.showNotice("无法打开发布文案", isError: true)
                            return
                        }
                    }
                }
                Button("在 Finder 中显示文案") {
                    withFiles { current in
                        if let url = current.post { NSWorkspace.shared.activateFileViewerSelecting([url]) }
                    }
                }
                Divider()
            }
            Button("复制全部文件路径") {
                withFiles { copy($0.paths, success: "已复制 \($0.all.count) 个文件路径") }
            }
            pathButton(files.bilingualMovie == nil ? "复制视频路径" : "复制无字幕原片路径", \.video)
            if files.zh != nil { pathButton("复制中文 SRT 路径", \.zh) }
            if files.en != nil { pathButton("复制英文 SRT 路径", \.en) }
            if files.post != nil { pathButton("复制发布文案 TXT 路径", \.post) }
            pathButton("复制所在文件夹路径", \.folder)
        }
    }

    private func pathButton(_ title: String, _ path: @escaping (DeliveryFiles) -> URL?) -> some View {
        Button(title) {
            withFiles { current in
                guard let url = path(current) else {
                    vm.showNotice("找不到该文件", isError: true)
                    return
                }
                copy(url.path, success: "已复制路径  \(url.lastPathComponent)")
            }
        }
    }

    @MainActor
    private func withFiles(_ action: (DeliveryFiles) -> Void) {
        guard let current = DeliveryFiles(videoPath: videoPath, savedMoviePath: savedMoviePath) else {
            vm.showNotice("找不到当前视频", isError: true)
            return
        }
        action(current)
    }

    @MainActor
    private func copy(_ text: String, success: String) {
        NSPasteboard.general.clearContents()
        let copied = NSPasteboard.general.setString(text, forType: .string)
        vm.showNotice(copied ? success : "无法写入剪贴板", isError: !copied)
    }
}
