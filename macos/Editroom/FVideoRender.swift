// Appended to Engine/MediaStore.swift by prepare.py. The render-only store
// needs access to the decoded assets, without running the library's background
// transcription, scene search, poster or waveform jobs.
import Darwin

private extension MediaStore {
    func loadForRender(_ asset: MediaAsset) async throws {
        let file = asset.url
        if asset.kind == .image {
            let image = await Task.detached(priority: .userInitiated) { () -> CGImage? in
                let options: [CFString: Any] = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: 3840
                ]
                guard let source = CGImageSourceCreateWithURL(file as CFURL, nil) else { return nil }
                return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
            }.value
            guard let image else { throw FVideoRender.Failure("图片缺失或无法读取，\(file.lastPathComponent)") }
            stills[asset.id] = image
            return
        }

        var decoded = await Self.probe(file)
        if decoded == nil, asset.playablePath != nil {
            // A converted copy may not have travelled with the project.
            let original = URL(fileURLWithPath: asset.path)
            if FileManager.default.fileExists(atPath: original.path) {
                decoded = await Self.probe(original)
                if decoded == nil, let converted = await FFmpeg.makePlayable(original) {
                    decoded = await Self.probe(converted)
                }
            }
        }
        guard let (runtime, _) = decoded else {
            throw FVideoRender.Failure("素材缺失或无法解码，\((asset.path as NSString).lastPathComponent)")
        }
        runtimes[asset.id] = runtime
    }
}

@MainActor
enum FVideoRender {
    struct Failure: LocalizedError {
        let message: String
        init(_ message: String) { self.message = message }
        var errorDescription: String? { message }
    }

    static func runIfRequested(_ args: [String]) -> Bool {
        guard args.dropFirst().first == "--fvideo-render" else { return false }
        guard args.count == 4, (args[2] as NSString).pathExtension.lowercased() == "room" else {
            fail("用法 Editroom --fvideo-render <工程.room> <新成片.mp4>", code: 64)
        }
        let input = URL(fileURLWithPath: args[2])
        let output = URL(fileURLWithPath: args[3])
        Task { @MainActor in
            do {
                var doc = try JSONDecoder().decode(SavedDocument.self, from: Data(contentsOf: input))
                guard doc.version == 1 else { throw Failure("无法识别该工程版本") }
                doc.project.resolveMovedMedia(projectDir: input.deletingLastPathComponent())
                doc.project.restoreFVideoSubtitleSizes()
                try await render(doc.project, to: output)
                FileHandle.standardOutput.write(Data((output.path + "\n").utf8))
                exit(0)
            } catch {
                fail(error.localizedDescription, code: 1)
            }
        }
        // Keep AVFoundation and the main-actor callbacks alive without starting the app.
        RunLoop.main.run(until: Date().addingTimeInterval(6 * 3600))
        fail("成片渲染已超时", code: 75)
    }

    private static func fail(_ message: String, code: Int32) -> Never {
        FileHandle.standardError.write(Data(("Editroom · " + message + "\n").utf8))
        exit(code)
    }

    /// Both the CLI and the toolbar export a snapshot, never the live editor state.
    static func render(_ project: Project, to url: URL) async throws {
        let fm = FileManager.default
        guard url.isFileURL, url.pathExtension.lowercased() == "mp4" else {
            throw Failure("请指定本地 MP4 文件")
        }
        guard !fm.fileExists(atPath: url.path) else { throw Failure("成片已存在，请换一个文件名") }
        guard project.width > 0, project.height > 0, project.fps >= 1,
              project.duration.isFinite, project.duration > 0,
              project.clips.contains(where: { $0.kind != .audio && project.track($0.trackID)?.hidden == false })
        else { throw Failure("请先在时间轴上放置可见的画面") }

        await BaseVideo.load()
        guard BaseVideo.track != nil else { throw Failure("剪辑器缺少基础视频资源") }
        let media = MediaStore()
        var audible = false
        for clip in project.clips {
            try Task.checkCancellation()
            guard let track = project.track(clip.trackID), track.kind == clip.kind.trackKind,
                  clip.duration > 0, clip.start >= 0, clip.speed > 0 else { throw Failure("工程中有无效的轨道或片段") }
            if clip.kind == .solid || clip.kind == .text { continue }
            guard let asset = project.asset(clip.assetID) else { throw Failure("时间轴片段缺少对应素材") }
            if media.isOffline(asset) { try await media.loadForRender(asset) }
            let runtime = media.runtimes[asset.id]
            if (clip.kind == .video && runtime?.videoTrack == nil) ||
               (clip.kind == .audio && runtime?.audioTrack == nil) ||
               (clip.kind == .image && media.still(asset.id) == nil) {
                throw Failure("素材缺少所需的画面或音轨，\(asset.name)")
            }
            if clip.kind == .audio, project.isAudible(track) { audible = true }
            if clip.captioned == true, project.captions?.hidden == false, media.transcript(asset.id) == nil {
                throw Failure("缺少字幕识别结果，请先在工程内完成识别")
            }
        }
        // Prepare once and fail explicitly instead of retrying an unavailable effect.
        await media.prepareReversedAudio(for: project)
        await media.prepareEnhancedAudio(for: project)
        guard !media.needsReversedAudio(project), !media.needsEnhancedAudio(project) else {
            throw Failure("倒放或人声分离音轨尚未准备好")
        }

        // ExportJob removes its destination on startup. Give it a private path,
        // then publish with an exclusive rename even if another writer raced us.
        let stage = url.deletingLastPathComponent().appendingPathComponent(".render-" + UUID().uuidString)
        try fm.createDirectory(at: stage, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: stage) }
        let temporary = stage.appendingPathComponent("output.mp4")
        let exporter = Exporter()
        try Task.checkCancellation()
        exporter.start(project: project, media: media, settings: ExportSettings(), url: temporary)
        defer { if exporter.state == .running { exporter.cancel() } }
        while exporter.state == .running { try await Task.sleep(nanoseconds: 100_000_000) }
        if case .failed(let reason) = exporter.state { throw Failure("渲染失败，\(reason)") }
        guard case .done = exporter.state else { throw Failure("渲染已取消") }
        guard let (result, info) = await MediaStore.probe(temporary), result.videoTrack != nil,
              !audible || result.audioTrack != nil,
              abs(info.duration - project.duration) <= max(0.1, 2 / project.fps)
        else { throw Failure("成片缺少画面、音轨或时长异常") }
        try Task.checkCancellation()
        guard renamex_np(temporary.path, url.path, UInt32(RENAME_EXCL)) == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
    }
}
