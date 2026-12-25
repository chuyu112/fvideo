// Compiled only in the optional Editroom helper, using its actual project codec.
import SwiftUI

@main
enum FVideoEntry {
    @MainActor
    static func main() {
        let args = CommandLine.arguments
        if FVideoRender.runIfRequested(args) { return }
        guard args.dropFirst().first == "--fvideo-project" else {
            EditroomApp.main()
            return
        }
        guard args.count >= 4, args.count.isMultiple(of: 2) else { exit(64) }
        var options: [String: URL] = [:]
        for i in stride(from: 4, to: args.count, by: 2) {
            let key = args[i]
            guard ["--srt", "--srt-en", "--splits"].contains(key), options[key] == nil,
                  !args[i + 1].isEmpty else { exit(64) }
            options[key] = URL(fileURLWithPath: args[i + 1])
        }
        let source = URL(fileURLWithPath: args[2])
        let output = URL(fileURLWithPath: args[3])
        Task { @MainActor in
            do {
                try await prepare(source: source, output: output, subtitles: options["--srt"],
                                  english: options["--srt-en"], splits: options["--splits"])
                exit(0)
            } catch {
                FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
                if error is SplitError { exit(66) }
                exit(error is SubtitleError ? 65 : 1)
            }
        }
        RunLoop.main.run(until: Date().addingTimeInterval(90))
        exit(75)
    }

    @MainActor
    private static func prepare(source: URL, output: URL, subtitles: URL?, english: URL?, splits: URL?) async throws {
        let store = MediaStore()
        guard let asset = await store.importFile(source), asset.kind == .video,
              asset.width > 0, asset.height > 0, asset.duration.isFinite, asset.duration > 0 else {
            throw CocoaError(.fileReadCorruptFile)
        }
        var project = Project()
        project.assets = [asset]
        project.width = asset.width
        project.height = asset.height
        project.fps = EditorModel.standardFPS(asset.fps)
        project.settingsLocked = true
        let duration = max(1, floor(asset.duration * project.fps + 1e-6)) / project.fps
        let cuts = try splits.map { try SplitPoints.read($0) }
        var video = segments(track: project.videoTracks[0].id, kind: .video, assetID: asset.id,
                             cuts: cuts?.video ?? [], duration: duration)
        if asset.hasAudio {
            var audio = segments(track: project.audioTracks[0].id, kind: .audio, assetID: asset.id,
                                 cuts: cuts?.audio ?? [], duration: duration)
            // Link only complete matching spans. A picture-only cut must not subdivide the voice.
            let starts = Dictionary(uniqueKeysWithValues: audio.indices.map { (audio[$0].start, $0) })
            for i in video.indices {
                guard let j = starts[video[i].start], audio[j].duration == video[i].duration else { continue }
                let link = UUID()
                video[i].linkID = link
                audio[j].linkID = link
            }
            project.clips = video + audio
        } else {
            project.clips = video
        }
        let bilingual = subtitles != nil && english != nil
        if let subtitles {
            try addSubtitles(from: subtitles, to: &project, duration: duration, english: false, bilingual: bilingual)
        }
        if let english {
            try addSubtitles(from: english, to: &project, duration: duration, english: true, bilingual: bilingual)
        }
        project.exportName = output.deletingPathExtension().lastPathComponent + "-成片"
        project.stampRelativePaths(projectDir: output.deletingLastPathComponent())
        let data = try JSONEncoder().encode(SavedDocument(project: project))
        try data.write(to: output, options: .withoutOverwriting)
    }

    private struct SplitError: LocalizedError {
        var errorDescription: String? { "无法读取音视频分割点，请检查 JSON 格式。" }
    }

    private struct SplitPoints: Decodable {
        let video: [Double]
        let audio: [Double]

        static func read(_ url: URL) throws -> Self {
            guard let data = try? Data(contentsOf: url),
                  let points = try? JSONDecoder().decode(Self.self, from: data) else { throw SplitError() }
            return points
        }
    }

    private static func segments(track: UUID, kind: ClipKind, assetID: UUID,
                                 cuts: [Double], duration: Double) -> [Clip] {
        var starts = [0.0]
        for t in cuts.sorted() where t > starts.last! + 1e-6 && t < duration - 1e-6 {
            starts.append(t)
        }
        starts.append(duration)
        return zip(starts, starts.dropFirst()).map { start, end in
            Clip(trackID: track, kind: kind, assetID: assetID, start: start, duration: end - start, sourceStart: start)
        }
    }

    private struct SubtitleError: LocalizedError {
        let message: String
        init(_ message: String) { self.message = message }
        var errorDescription: String? { "SRT 字幕导入失败，" + message }
    }

    @MainActor
    private static func addSubtitles(from file: URL, to project: inout Project, duration: Double,
                                     english: Bool, bilingual: Bool) throws {
        let name = english ? "英文字幕" : (bilingual ? "中文字幕" : "字幕")
        do {
            try importTrack(from: file, to: &project, duration: duration, name: name,
                            english: english, bilingual: bilingual)
        } catch let error as SubtitleError {
            throw bilingual ? SubtitleError(error.message + "（" + name + "）") : error
        }
    }

    @MainActor
    private static func importTrack(from file: URL, to project: inout Project, duration: Double,
                                    name: String, english: Bool, bilingual: Bool) throws {
        let data: Data
        do { data = try Data(contentsOf: file) }
        catch { throw SubtitleError(error.localizedDescription) }
        let utf16 = data.starts(with: [0xff, 0xfe]) || data.starts(with: [0xfe, 0xff])
        guard var srt = String(data: data, encoding: utf16 ? .utf16 : .utf8) else {
            throw SubtitleError("请使用 UTF-8 或带字节序标记的 UTF-16 编码")
        }
        if srt.first == "\u{feff}" { srt.removeFirst() }
        let lines = srt.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n").components(separatedBy: "\n")
        let blocks = lines.split { $0.trimmingCharacters(in: .whitespaces).isEmpty }
        let timestamp = #"([0-9]{2,8}):([0-5][0-9]):([0-5][0-9])[,\.]([0-9]{3})"#
        let timing = try NSRegularExpression(pattern: #"^\s*"# + timestamp + #"\s*-->\s*"# + timestamp + #"\s*$"#)
        // Editroom creates V2 above the source on V1. Native titles stay editable and transparent.
        let trackIndex = english && bilingual ? 2 : 1
        if project.videoTracks.count == trackIndex { project.videoTracks.append(Track(kind: .video)) }
        let track = project.videoTracks[trackIndex].id
        let width = Double(project.width), height = Double(project.height)
        let scale = height / 1080
        let size = min(48 * scale, width * 0.06) * (english && bilingual ? 0.78 : 1)
        var captions: [Clip] = []
        for (index, block) in blocks.enumerated() {
            var lines = block
            if let first = lines.first, Int(first.trimmingCharacters(in: .whitespaces)) != nil {
                lines = lines.dropFirst()
            }
            let invalid = SubtitleError("第 \(index + 1) 段的时间或正文格式有误")
            guard let header = lines.first, lines.count > 1,
                  let match = timing.firstMatch(in: header, range: NSRange(header.startIndex..., in: header))
            else { throw invalid }
            func seconds(_ offset: Int) -> Double {
                func number(_ field: Int) -> Double {
                    let digits = (header as NSString).substring(with: match.range(at: offset + field))
                    return (digits as NSString).doubleValue
                }
                return number(0) * 3600 + number(1) * 60 + number(2) + number(3) / 1000
            }
            let start = seconds(1), end = seconds(5)
            let body = lines.dropFirst()
            guard end > start, !body.contains(where: {
                timing.firstMatch(in: $0, range: NSRange($0.startIndex..., in: $0)) != nil
            }) else { throw invalid }
            guard start < duration else { continue }
            var clip = Clip(trackID: track, kind: .text, start: start, duration: min(duration, end) - start)
            clip.text.string = body.joined(separator: "\n")
            clip.text.fontName = ""
            clip.text.y = bilingual ? (english ? 0.88 : 0.745) : 0.82
            // Both tracks use fixed sizes. TextRenderer word-wraps the
            // attributed string inside the canvas for both playback and export.
            // Keep the editable string (including explicit SRT breaks) intact.
            clip.text.size = size / scale
            clip.text.outline = TextOutline(width: clip.text.size * 0.06)
            captions.append(clip)
        }
        guard !captions.isEmpty else { throw SubtitleError("视频时长内没有可用字幕") }
        captions.sort { $0.start < $1.start }
        for (a, b) in zip(captions, captions.dropFirst()) where a.start + a.duration > b.start + 1e-6 {
            throw SubtitleError("字幕时间重叠，无法放在同一条文字轨道")
        }
        project.videoTracks[trackIndex].rename(name)
        project.clips.append(contentsOf: captions)
    }

    @MainActor
    static func legacyFittedSize(_ style: TextStyle, size: Double, width: Double, maxHeight: Double, scale: Double) -> Double {
        let font = TextRenderer.font(style, size: size)
        let bounds = (style.string as NSString).boundingRect(
            with: CGSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading], attributes: [.font: font])
        let fit = min(1, width * 0.88 / max(1, bounds.width), maxHeight / max(1, bounds.height))
        return size * fit / scale
    }
}

extension Project {
    /// Older FVideo rooms stored a different auto-fit size for every cue.
    /// Only repair a match to the old importer, never a user-selected size.
    @MainActor
    mutating func restoreFVideoSubtitleSizes() {
        guard width > 0, height > 0 else { return }
        let w = Double(width), h = Double(height), scale = h / 1080
        for i in clips.indices where clips[i].kind == .text {
            let style = clips[i].text
            guard style.fontName.isEmpty, style.bold, style.x == 0.5,
                  let outline = style.outline, abs(outline.width - style.size * 0.06) < 0.000001,
                  let track = videoTracks.first(where: { $0.id == clips[i].trackID }) else { continue }
            switch (track.name, style.y) {
            case ("英文字幕", 0.88), ("英文字幕", 0.82), ("中文字幕", 0.745), ("字幕", 0.82): break
            default: continue
            }
            let dual = style.y != 0.82
            let size = min(48 * scale, w * 0.06) * (style.y == 0.88 ? 0.78 : 1)
            guard style.size < size / scale - 0.000001 else { continue }
            let oldSize = FVideoEntry.legacyFittedSize(style, size: size, width: w,
                                                 maxHeight: h * (dual ? 0.10 : 0.20), scale: scale)
            guard abs(oldSize - style.size) < 0.000001 else { continue }
            clips[i].text.size = size / scale
            clips[i].text.outline?.width = size / scale * 0.06
        }
    }
}
