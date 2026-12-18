import AVFoundation
import SwiftUI

struct VoiceClip {
    let url: URL
    let duration: Double
    let peaks: [CGFloat]
    var anchor: Double
    var offset = 0.0
    var inPoint = 0.0
    var outPoint: Double
    var speed = 1.0
    var gain = 0.0

    var start: Double { anchor + offset }
    var length: Double { (outPoint - inPoint) / speed }

    // FilmstripMedia displays square-root peaks. Estimate only the two outside
    // margins, retaining 30 ms of space around the first and last audible bins.
    var suggested: Range<Double>? {
        guard let a = peaks.firstIndex(where: { $0 > 0.16 }),
              let b = peaks.lastIndex(where: { $0 > 0.16 }) else { return nil }
        let step = duration / Double(peaks.count)
        let lo = max(0, Double(a) * step - 0.030)
        let hi = min(duration, Double(b + 1) * step + 0.030)
        return hi - lo >= 0.03 ? lo..<hi : nil
    }

    var parameters: [String: Any] {
        var params: [String: Any] = ["audio_path": url.path, "voice_in_sec": inPoint,
                                     "voice_offset_sec": offset, "voice_speed": speed, "voice_gain_db": gain]
        if outPoint < duration { params["voice_out_sec"] = outPoint }
        return params
    }
}

extension AppViewModel {
    func moveVoiceClip(to time: Double) {
        guard var clip = postVoiceClip, time.isFinite else { return }
        clip.offset = max(0, (time * 1000).rounded() / 1000) - postCutStartSec
        postVoiceClip = clip
    }

    func voiceUtility(_ operation: String, jobId: String) async throws -> [String: Any] {
        guard let batch = postEditBatch, jobId == postEditJobId,
              let path = batch.jobs.first(where: { $0.id == jobId })?.outputPath else {
            throw URLError(.fileDoesNotExist)
        }
        return try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/post-edit",
                                    body: ["operation": operation, "expected_output_path": path], timeout: operation == "install_voice_separator" ? 2700 : 1250)
    }
}

struct VoiceSourceEditor: View {
    @Binding var clip: VoiceClip
    let available: Double
    @State private var dragLeft: Bool?

    private var waveform: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            let x0 = w * clip.inPoint / clip.duration
            let x1 = w * clip.outPoint / clip.duration
            func block(_ x: Double, _ width: Double) -> Path {
                Path(CGRect(x: x, y: 0, width: width, height: h))
            }
            ctx.fill(block(0, w), with: .color(Color(red: 0.07, green: 0.11, blue: 0.17)))
            ctx.fill(block(x0, x1-x0), with: .color(Color(red: 0.05, green: 0.32, blue: 0.68)))
            var bars = Path()
            let n = clip.peaks.count
            for i in 0..<max(1, Int(w)) where n > 0 {
                let left = min(n-1, Int(Double(i) * Double(n) / w))
                let right = min(n, max(left+1, Int(Double(i+1) * Double(n) / w)))
                let amp = max(0.5, (clip.peaks[left..<right].max() ?? 0) * (h/2-3))
                bars.addRect(CGRect(x: Double(i), y: h/2-amp, width: 1, height: amp*2))
            }
            ctx.fill(bars, with: .color(.cyan))
            for x in [x0, x1] {
                ctx.fill(block(max(0, min(w-4, x-2)), 4), with: .color(.white))
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 5))
        .overlay {
            GeometryReader { geo in
                Color.clear.contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onChanged { drag in
                        func seconds(_ x: CGFloat) -> Double {
                            let raw = x / max(1, geo.size.width) * clip.duration
                            return min(clip.duration, max(0, (raw*1000).rounded()/1000))
                        }
                        let t = seconds(drag.location.x)
                        if dragLeft == nil {
                            dragLeft = seconds(drag.startLocation.x) < (clip.inPoint + clip.outPoint)/2
                        }
                        if dragLeft == true { clip.inPoint = min(t, clip.outPoint - 0.01) }
                        else { clip.outPoint = max(t, clip.inPoint + 0.01) }
                    }.onEnded { _ in dragLeft = nil })
            }
        }
        .frame(height: 60)
        .help("拖动左右白线裁掉录音前后的空白，原文件保持不变")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(String(format: "补录 %.3f 秒   取用 %.3f 秒", clip.duration, clip.length)).monospacedDigit()
                Spacer()
                Button("去首尾空白") {
                    if let range = clip.suggested { clip.inPoint = range.lowerBound; clip.outPoint = range.upperBound }
                }.disabled(clip.suggested == nil)
                Button("全段") { clip.inPoint = 0; clip.outPoint = clip.duration }
            }
            waveform
            HStack {
                Text(String(format: "入 %.3f", clip.inPoint))
                Spacer()
                Text("拖两端白线裁录音").foregroundStyle(.secondary)
                Spacer()
                Text(String(format: "出 %.3f", clip.outPoint))
            }.font(.caption.monospacedDigit())
            HStack {
                Text(String(format: "语速 %.2f×", clip.speed)).frame(width: 78, alignment: .leading)
                Slider(value: Binding(get: { clip.speed }, set: { clip.speed = ($0 * 100).rounded() / 100 }), in: 0.5...2)
                Button("匹配选区") {
                    clip.speed = (clip.outPoint - clip.inPoint) / available
                }.disabled(available <= 0 || !(0.5...2.0).contains((clip.outPoint - clip.inPoint) / available))
                Button("原速") { clip.speed = 1 }
            }
            HStack {
                Text(String(format: "音量 %+.1f dB", clip.gain)).frame(width: 90, alignment: .leading)
                Slider(value: Binding(get: { clip.gain }, set: { clip.gain = ($0 * 2).rounded() / 2 }), in: -18...12)
                Button("原音量") { clip.gain = 0 }
                Stepper(String(format: "偏移 %+.3f 秒", clip.offset), value: $clip.offset,
                        in: -clip.anchor...max(0.001, max(clip.offset, available + clip.offset)), step: 0.01)
                Button("对齐入点") { clip.offset = 0 }
            }
        }.controlSize(.small).monospacedDigit()
    }
}

/// Listen to a temporary local audio mix, including the words on both sides of the edit.
@MainActor final class VoiceAudition: ObservableObject {
    private var player: AVPlayer?
    func stop() { player?.pause(); player = nil }

    func play(source: URL, start: Double, end: Double, duration: Double, clip: VoiceClip?,
              bed: URL?, bedStart: Double) throws {
        stop()
        let mix = AVMutableComposition()
        var volumes: [AVMutableAudioMixInputParameters] = []
        func time(_ s: Double) -> CMTime { CMTime(seconds: s, preferredTimescale: 48000) }
        func insert(_ file: URL, from: Double, length: Double, at: Double,
                    speed: Double = 1, gain: Double = 0) throws {
            guard length > 0 else { return }
            let asset = AVURLAsset(url: file)
            guard let input = asset.tracks(withMediaType: .audio).first,
                  let track = mix.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)
            else { throw URLError(.cannotDecodeContentData) }
            let available = input.timeRange.duration.seconds - from
            if available < length - 0.05 { throw URLError(.cannotDecodeContentData) }
            let range = CMTimeRange(start: input.timeRange.start + time(from), duration: time(min(available, length)))
            try track.insertTimeRange(range, of: input, at: time(at))
            if speed != 1 {
                track.scaleTimeRange(CMTimeRange(start: time(at), duration: range.duration),
                                     toDuration: time(range.duration.seconds / speed))
            }
            let volume = AVMutableAudioMixInputParameters(track: track)
            volume.setVolume(Float(pow(10.0, gain / 20)), at: time(at))
            volumes.append(volume)
        }
        let lead = min(start, 0.55), tail = min(duration - end, 0.55)
        let original = AVURLAsset(url: source).tracks(withMediaType: .audio).first != nil
        if original { try insert(source, from: start-lead, length: lead, at: 0) }
        if let bed { try insert(bed, from: bedStart, length: end-start, at: lead) }
        if let clip {
            try insert(clip.url, from: clip.inPoint, length: min(clip.length, end-clip.start) * clip.speed,
                       at: lead+clip.offset, speed: clip.speed, gain: clip.gain)
        }
        if original { try insert(source, from: end, length: tail, at: lead+end-start) }
        let item = AVPlayerItem(asset: mix)
        let audio = AVMutableAudioMix()
        audio.inputParameters = volumes
        item.audioMix = audio
        item.audioTimePitchAlgorithm = .timeDomain
        let audition = AVPlayer(playerItem: item)
        player = audition
        PreviewPlayback.play(audition)
    }
}
