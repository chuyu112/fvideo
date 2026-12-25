import AppKit
import Foundation

struct SubtitleRemovalSettings: Equatable {
    var mode = "white"
    var rect = CGRect(x: 0.05, y: 0.67, width: 0.90, height: 0.21)
    var strength = 12

    var parameters: [String: Any] {
        ["mode": mode, "rect": [Double(rect.minX), Double(rect.minY), Double(rect.width), Double(rect.height)],
         "blur_strength": strength]
    }
}

struct SubtitleRemovalSource: Identifiable {
    let id = UUID()
    let path: String
    let runID: String?
    let jobID: String?
    let usesOriginal: Bool
    var canApply: Bool { runID != nil && jobID != nil }

    static func local(path: String) -> Self {
        Self(path: path, runID: nil, jobID: nil, usesOriginal: false)
    }

    static func task(_ row: TaskRowItem) -> Self {
        guard let path = row.availableVideo else { return .local(path: row.availableScoredVideo ?? "") }
        return Self(path: path, runID: row.run.isActive ? nil : row.run.id,
                    jobID: row.run.isActive ? nil : row.job.id, usesOriginal: row.job.bilingualPlaybackPath != nil)
    }
}

struct SubtitleRemovalFrame {
    let image: NSImage
    let duration: Double
    let hasSubtitles: Bool
    let seconds: Double
}

extension AppViewModel {
    func openSubtitleRemoval(row: TaskRowItem? = nil) {
        guard !isPostEditing, !preparingEditroom, postEditJobId == nil else { return }
        if let row {
            subtitleRemovalSource = .task(row)
            return
        }
        let path = previewVideoPath ?? ""
        // A shared source or a music version cannot unambiguously identify a task.
        let matches: [TaskRowItem] = path.isEmpty ? [] : batches.flatMap { run in
            run.jobs.compactMap { job -> TaskRowItem? in
                guard job.matchesPreviewPath(path), path != job.scoredVideoPath else { return nil }
                return TaskRowItem(run: run, job: job)
            }
        }
        subtitleRemovalSource = matches.count == 1 ? .task(matches[0]) : .local(path: path)
    }

    func subtitleFrame(source: SubtitleRemovalSource, settings: SubtitleRemovalSettings?,
                       seconds: Double) async throws -> SubtitleRemovalFrame {
        var body: [String: Any] = ["video_path": source.path, "seconds": seconds]
        if let settings { body["subtitle_removal"] = settings.parameters }
        let data = try await apiRequest(method: "POST", path: "/api/v1/studio/subtitle-removal/preview",
                                        body: body, timeout: 75)
        try Task.checkCancellation()
        guard let encoded = data["frame_png_b64"] as? String, let png = Data(base64Encoded: encoded),
              let image = NSImage(data: png), let duration = data["duration"] as? Double,
              let hasSubtitles = data["has_subtitles"] as? Bool, let position = data["seconds"] as? Double
        else { throw URLError(.cannotParseResponse) }
        return SubtitleRemovalFrame(image: image, duration: duration, hasSubtitles: hasSubtitles, seconds: position)
    }

    func exportSubtitleRemoval(source: SubtitleRemovalSource, settings: SubtitleRemovalSettings,
                               apply: Bool) async throws -> String {
        func problem(_ message: String) -> NSError {
            NSError(domain: "FVideo.SubtitleRemoval", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
        }
        guard !isPostEditing else { throw problem("正在处理其他剪辑，请稍后再试") }
        var body: [String: Any] = ["subtitle_removal": settings.parameters]
        if !apply {
            body["video_path"] = source.path
            let result = try await apiRequest(method: "POST", path: "/api/v1/studio/subtitle-removal/export",
                                              body: body, timeout: 900)
            guard let path = result["output_path"] as? String, path != source.path,
                  DeliveryFiles.existing(URL(fileURLWithPath: path)) != nil
            else { throw problem("没有找到导出的去字幕视频") }
            return path
        }

        let changed = problem("任务已变化，请重新打开去字幕工具")
        guard let run = source.runID, let job = source.jobID else { throw changed }
        if postEditJobId != nil {
            // Let the existing editor keep its timeline, undo history and local caption tracks.
            guard postEditJobId == job, postEditBatch?.id == run,
                  postEditBatch?.jobs.first(where: { $0.id == job })?.outputPath == source.path else { throw changed }
            guard await postEditJob(jobId: job, operation: "remove_subtitles_ffmpeg", extraParams: body),
                  let path = postEditBatch?.jobs.first(where: { $0.id == job })?.outputPath, path != source.path
            else { throw problem(postEditError.isEmpty ? "未能应用去字幕版本" : postEditError) }
            return path
        }

        isPostEditing = true
        defer { isPostEditing = false }
        body["operation"] = "remove_subtitles_ffmpeg"
        body["expected_output_path"] = source.path
        let result = try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(run)/jobs/\(job)/post-edit",
                                          body: body, timeout: 900)
        guard let batch = result["batch"], let path = result["output_path"] as? String, path != source.path,
              let decoded = try? JSONDecoder().decode(BatchRecord.self, from: JSONSerialization.data(withJSONObject: batch)),
              decoded.id == run, decoded.jobs.contains(where: { $0.id == job && $0.outputPath == path }),
              DeliveryFiles.existing(URL(fileURLWithPath: path)) != nil else { throw changed }
        upsertBatch(decoded)
        if currentBatch?.id == run { currentBatch = decoded }
        previewVideoPath = path
        showNotice("去字幕版本已应用，原视频已保留", isError: false)
        return path
    }
}
