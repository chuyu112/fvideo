import AppKit
import CryptoKit

/// The optional helper never receives the task database or an editable path to the original.
enum EditroomBridge {
    // Capture before any editor is opened. A bundle replaced under a running
    // ad-hoc signed process can launch a helper with a different host identity.
    static let launchExecutableID = executableID()
    private static func executableID() -> UInt64? {
        guard let path = Bundle.main.executablePath,
              let attrs = try? FileManager.default.attributesOfItem(atPath: path) else { return nil }
        return (attrs[.systemFileNumber] as? NSNumber)?.uint64Value
    }

    static func checkInstallation() throws {
        if let launchExecutableID, launchExecutableID != executableID() {
            throw EditroomProjects.Failure.updated
        }
    }

    static let application: URL? = {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/Editroom.app")
        guard #available(macOS 14, *), Bundle(url: url)?.bundleIdentifier == "com.fvideo.studio.editroom" else {
            return nil
        }
        return url
    }()

    @MainActor
    static func edit(source: URL, run: String, job: String, workspace: URL,
                     subtitle: URL? = nil, labels: EditroomLabels? = nil) async throws {
        guard let application else { throw EditroomProjects.Failure.helper }
        let project = try await EditroomProjects.shared.prepare(
            source: source, run: run, job: job, root: workspace.appendingPathComponent("editroom"),
            helper: application.appendingPathComponent("Contents/MacOS/Editroom"), subtitle: subtitle, labels: labels)
        try await open(project, with: application)
    }

    @MainActor
    static func open(_ project: URL, with application: URL) async throws {
        try checkInstallation()
        guard EditroomFiles.size(URL(fileURLWithPath: project.path)) != nil else {
            throw EditroomProjects.Failure.incomplete
        }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        let editors = NSRunningApplication.runningApplications(withBundleIdentifier: "com.fvideo.studio.editroom")
        if !editors.isEmpty && !editors.contains(where: { $0.bundleURL?.standardizedFileURL.path == application.standardizedFileURL.path }) {
            config.createsNewApplicationInstance = true
        }
        _ = try await NSWorkspace.shared.open([project], withApplicationAt: application, configuration: config)
    }
}

struct EditroomSplits: Codable {
    var video: [Double] = []
    var audio: [Double] = []
    var empty: Bool { video.isEmpty && audio.isEmpty }
}

actor EditroomProjects {
    static let shared = EditroomProjects()

    enum Failure: String, LocalizedError {
        case updated = "FVideo 已更新，请保存剪辑并退出 Editroom 和 FVideo，重新打开后继续。"
        case helper = "找不到 Editroom 编辑器，请检查 FVideo 安装。"
        case unavailable = "本地视频不存在或不可读。"
        case incomplete = "工程或素材副本异常，已保留原文件。请在工程目录检查。"
        case changed = "视频正在更新，请等保存完成后再试。"
        case preparation = "无法创建 Editroom 工程，请检查视频格式或磁盘空间。"
        case subtitle = "请检查 SRT 格式、编码及时间范围，字幕不能重叠，文件最大 8 MB。"
        var errorDescription: String? { rawValue }
    }

    struct SubtitleFailure: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    private func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// Preserve the original revision key for all videos opened without a subtitle.
    func prepare(source: URL, run: String, job: String, root: URL, helper: URL,
                 subtitle: URL? = nil, labels: EditroomLabels? = nil,
                 english: URL? = nil, splits: EditroomSplits = .init()) throws -> URL {
        try EditroomBridge.checkInstallation()
        let fm = FileManager.default
        func caption(_ subtitle: URL?) throws -> Data? {
            guard let subtitle else { return nil }
            guard subtitle.pathExtension.lowercased() == "srt",
                  let size = EditroomFiles.size(URL(fileURLWithPath: subtitle.path)), size <= 8 * 1024 * 1024,
                  let data = try? Data(contentsOf: subtitle), data.count == size else { throw Failure.subtitle }
            return data
        }
        let srt = try caption(subtitle)
        let second = try caption(english)
        let splitEncoder = JSONEncoder()
        splitEncoder.outputFormatting = .sortedKeys
        let cuts = splits.empty ? nil : try splitEncoder.encode(splits)
        let keys = [srt.map { "srt-v1:" + digest($0) }, second.map { "srt-en-v1:" + digest($0) },
                    cuts.map { "cuts-v1:" + digest($0) }].compactMap { $0 }
        func revision() throws -> (id: String, bytes: Int) {
            // Use a fresh URL so previously fetched resource values never mask a replacement.
            let file = URL(fileURLWithPath: source.path)
            guard let size = EditroomFiles.size(file),
                  let date = try file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate else {
                throw Failure.unavailable
            }
            var fields = [run, job, source.standardizedFileURL.path, String(size), String(date.timeIntervalSince1970)]
            fields += keys
            return (digest(try JSONEncoder().encode(fields)), size)
        }

        let (id, bytes) = try revision()
        let dir = root.appendingPathComponent(id, isDirectory: true)
        let copy = dir.appendingPathComponent("素材").appendingPathExtension(source.pathExtension)
        let name = String(source.deletingPathExtension().lastPathComponent.prefix(40))
        let project = dir.appendingPathComponent(name + "-" + id.prefix(6) + ".room")
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        guard EditroomFiles.directory(root) else { throw Failure.incomplete }
        func existing() throws -> URL {
            guard EditroomFiles.directory(dir), EditroomFiles.size(project) != nil,
                  EditroomFiles.size(copy) == bytes else { throw Failure.incomplete }
            return project
        }
        if fm.fileExists(atPath: dir.path) { return try existing() }

        // Publish in one rename. The editor resolves relative paths after staging.
        let stage = root.appendingPathComponent(".prepare-" + UUID().uuidString)
        let stagedCopy = stage.appendingPathComponent(copy.lastPathComponent)
        let stagedProject = stage.appendingPathComponent(project.lastPathComponent)
        try fm.createDirectory(at: stage, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: stage) }
        try fm.copyItem(at: source, to: stagedCopy)
        guard try revision().id == id, EditroomFiles.size(stagedCopy) == bytes else { throw Failure.changed }
        var arguments = ["--fvideo-project", stagedCopy.path, stagedProject.path]
        if let srt {
            let stagedSRT = stage.appendingPathComponent("字幕.srt")
            try srt.write(to: stagedSRT, options: .withoutOverwriting)
            arguments += ["--srt", stagedSRT.path]
        }
        if let second {
            let englishFile = stage.appendingPathComponent("英文字幕.srt")
            try second.write(to: englishFile, options: .withoutOverwriting)
            arguments += ["--srt-en", englishFile.path]
        }
        if let cuts {
            let cutsFile = stage.appendingPathComponent("分割点.json")
            try cuts.write(to: cutsFile, options: .withoutOverwriting)
            arguments += ["--splits", cutsFile.path]
        }
        let process = Process()
        process.executableURL = helper
        process.arguments = arguments
        let errors = Pipe()
        process.standardError = errors
        try process.run()
        // Drain before waiting. Pass only the helper's localized SRT diagnostic
        // to the UI, never the video decoder's full log.
        let diagnostics = errors.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        if process.terminationStatus == 65 {
            let line = String(decoding: diagnostics, as: UTF8.self).split(whereSeparator: \.isNewline)
                .last { $0.hasPrefix("SRT 字幕导入失败") }
            throw SubtitleFailure(message: line.map(String.init) ?? Failure.subtitle.rawValue)
        }
        guard process.terminationStatus == 0, EditroomFiles.size(stagedProject) != nil else {
            throw Failure.preparation
        }
        var info = labels ?? EditroomLabels(title: name, region: "", version: "本地视频", filename: source.lastPathComponent)
        let captions = [subtitle, english].compactMap { $0?.lastPathComponent }
        info.subtitle = captions.isEmpty ? nil : captions.joined(separator: " + ")
        try JSONEncoder().encode(info).write(to: stage.appendingPathComponent("FVideo.json"), options: .withoutOverwriting)
        do {
            try fm.moveItem(at: stage, to: dir)
        } catch {
            // Another window may already have published this exact revision.
            if fm.fileExists(atPath: dir.path) { return try existing() }
            throw error
        }
        return project
    }
}
