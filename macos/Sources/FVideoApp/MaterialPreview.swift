import AVFoundation
import Foundation

/// An immutable snapshot of the layers used by both playback and export.
struct MaterialPreview: Equatable {
    let clips: [MaterialClip]
    let muted: Bool

    static let empty = MaterialPreview(clips: [], muted: false)
    var changed: Bool { muted || !clips.isEmpty }
    var needsRender: Bool { clips.contains { !$0.item.isAudio } }
    var params: [String: Any] { ["materials": clips.map(\.params), "mute_original": muted] }

    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.muted == rhs.muted && lhs.clips.elementsEqual(rhs.clips) { a, b in
            a.id == b.id && a.start == b.start && a.length == b.length && a.inPoint == b.inPoint &&
            a.mode == b.mode && a.gain == b.gain && a.sound == b.sound && a.scale == b.scale && a.x == b.x && a.y == b.y
        }
    }

    // Keep the video and added audio on one playback clock, even during scrubbing.
    @MainActor func audioItem(source: URL) async throws -> AVPlayerItem {
        let movie = AVURLAsset(url: source)
        let result = AVMutableComposition()
        guard let input = try await movie.loadTracks(withMediaType: .video).first,
              let video = result.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { throw URLError(.cannotDecodeContentData) }
        let range = try await input.load(.timeRange)
        try video.insertTimeRange(range, of: input, at: .zero)
        video.preferredTransform = try await input.load(.preferredTransform)
        let fps = Double(try await input.load(.nominalFrameRate))
        func snapped(_ seconds: Double) -> Double {
            fps > 0 ? (seconds * fps).rounded(.toNearestOrEven) / fps : seconds
        }
        var volumes = [AVAudioMixInputParameters]()
        func audio(_ asset: AVURLAsset, start: Double, offset: Double, length: Double, gain: Double) async throws {
            try Task.checkCancellation()
            guard let track = try await asset.loadTracks(withMediaType: .audio).first else {
                if asset === movie { return }
                throw URLError(.cannotDecodeContentData)
            }
            let available = try await track.load(.timeRange)
            let begin = max(offset, available.start.seconds)
            let end = min(available.end.seconds, offset + length, offset + range.duration.seconds - start)
            guard end > begin else { return }
            guard let layer = result.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)
            else { throw URLError(.cannotDecodeContentData) }
            func time(_ value: Double) -> CMTime { CMTime(seconds: value, preferredTimescale: 48000) }
            try layer.insertTimeRange(CMTimeRange(start: time(begin), end: time(end)), of: track,
                                      at: time(start + begin - offset))
            let volume = AVMutableAudioMixInputParameters(track: layer)
            volume.setVolume(Float(pow(10, gain / 20)), at: .zero)
            volumes.append(volume)
        }
        if !muted {
            try await audio(movie, start: 0, offset: 0, length: range.duration.seconds, gain: 0)
        }
        for clip in clips {
            try await audio(AVURLAsset(url: clip.item.url), start: snapped(clip.start), offset: clip.inPoint,
                            length: snapped(clip.length), gain: clip.gain)
        }
        let mix = AVMutableAudioMix()
        mix.inputParameters = volumes
        let item = AVPlayerItem(asset: result)
        item.audioMix = mix
        return item
    }
}

/// Insertions extend playback, but editing coordinates always refer to the base movie.
struct MaterialPlaybackMap {
    var shifts: [[Double]] = []
    func original(_ time: Double) -> Double {
        shifts.reversed().reduce(time) { t, shift in
            guard shift.count == 2, t > shift[0] else { return t }
            return max(shift[0], t - shift[1])
        }
    }
    func playback(_ time: Double) -> Double {
        shifts.reduce(time) { t, shift in
            guard shift.count == 2, t > shift[0] else { return t }
            return t + shift[1]
        }
    }
}

/// Only one local render may hold a job lock. Superseded renders never enter the player.
@MainActor
final class MaterialPlayback: ObservableObject {
    private var plan = MaterialPreview.empty
    @Published private(set) var rendering = false
    @Published private(set) var error = ""
    private(set) var map = MaterialPlaybackMap()
    private var temporary: URL?
    private weak var player: AVPlayer?
    private var revision = 0
    private var resumeToken: UInt64?
    private var worker: Task<Void, Never>?

    private func clearFile() {
        if let temporary, temporary.deletingLastPathComponent().lastPathComponent == ".material_previews" {
            try? FileManager.default.removeItem(at: temporary)
        }
        temporary = nil
    }

    func detach(_ current: AVPlayer) {
        guard current === player else { return }
        revision += 1
        resumeToken = nil
        player = nil
        clearFile()
        map = MaterialPlaybackMap()
        plan = .empty
    }

    func update(_ next: MaterialPreview, player: AVPlayer, source: URL, vm: AppViewModel) {
        guard self.player !== player || next != plan else { return }
        self.player = player
        revision += 1
        plan = next
        error = ""
        // Silence the old item immediately, even while a render is in flight.
        if next.clips.isEmpty {
            if player.currentItem?.asset is AVComposition || temporary != nil {
                replace(AVPlayerItem(url: source), file: nil, shifts: [], muted: next.muted)
            } else {
                player.isMuted = next.muted
                resumeIfNeeded()
            }
            return
        }
        player.isMuted = true
        if player.rate > 0 {
            resumeToken = PreviewPlayback.revision
            player.pause()
        }
        guard worker == nil else { return }
        rendering = true
        worker = Task {
            defer { rendering = false; worker = nil }
            while let current = self.player, !plan.clips.isEmpty {
                let id = revision, snapshot = plan
                guard let path = vm.postEditBatch?.jobs.first(where: { $0.id == vm.postEditJobId })?.outputPath,
                      let batch = vm.postEditBatch, let job = vm.postEditJobId else { return }
                let base = URL(fileURLWithPath: path)
                do {
                    if snapshot.needsRender {
                        // Coalesce slider and drag events before invoking the same renderer as export.
                        try await Task.sleep(nanoseconds: 180_000_000)
                        guard id == revision else { continue }
                        var body = snapshot.params
                        body["operation"] = "compose_materials"
                        body["expected_output_path"] = path
                        body["preview_only"] = true
                        let data = try await vm.apiRequest(method: "POST",
                            path: "/api/v1/studio/batches/\(batch.id)/jobs/\(job)/post-edit", body: body, timeout: 900)
                        guard let name = data["preview_path"] as? String else { throw URLError(.cannotParseResponse) }
                        let file = URL(fileURLWithPath: name)
                        guard id == revision, current === self.player else {
                            if file.deletingLastPathComponent().lastPathComponent == ".material_previews" {
                                try? FileManager.default.removeItem(at: file)
                            }
                            continue
                        }
                        replace(AVPlayerItem(url: file), file: file, shifts: data["insertions"] as? [[Double]] ?? [])
                    } else {
                        let item = try await snapshot.audioItem(source: base)
                        guard id == revision, current === self.player else { continue }
                        replace(item, file: nil, shifts: [])
                    }
                } catch {
                    guard id == revision else { continue }
                    self.error = "预览更新失败，" + error.localizedDescription
                    resumeToken = nil
                }
                break
            }
        }
    }

    private func replace(_ item: AVPlayerItem, file: URL?, shifts: [[Double]], muted: Bool = false) {
        guard let player else { return }
        let now = player.currentTime().seconds
        let original = now.isFinite ? map.original(now) : 0
        map = MaterialPlaybackMap(shifts: shifts)
        player.replaceCurrentItem(with: item)
        player.isMuted = muted
        clearFile()
        temporary = file
        player.seek(to: CMTime(seconds: map.playback(original), preferredTimescale: 48000),
                    toleranceBefore: .zero, toleranceAfter: .zero)
        resumeIfNeeded()
    }

    private func resumeIfNeeded() {
        defer { resumeToken = nil }
        if let player, resumeToken == PreviewPlayback.revision { PreviewPlayback.play(player) }
    }

    func deferPlayIfRendering() -> Bool {
        guard rendering && !plan.clips.isEmpty else { return false }
        PreviewPlayback.stop()
        resumeToken = PreviewPlayback.revision
        return true
    }

    func cancelResume() { resumeToken = nil }
}
