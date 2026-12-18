import AVFoundation
import SwiftUI

private enum FilmstripMedia {
    // Accumulate short PCM chunks rather than decoding an entire movie into memory.
    static func peaks(_ url: URL, duration: Double) async -> [CGFloat] {
        let asset = AVURLAsset(url: url)
        guard let track = try? await asset.loadTracks(withMediaType: .audio).first,
              let reader = try? AVAssetReader(asset: asset) else { return [] }
        let output = AVAssetReaderTrackOutput(track: track, outputSettings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false
        ])
        guard reader.canAdd(output) else { return [] }
        reader.add(output)
        guard reader.startReading() else { return [] }
        var levels = [CGFloat](repeating: 0, count: 960)
        while let buffer = output.copyNextSampleBuffer() {
            if Task.isCancelled { reader.cancelReading(); return [] }
            guard let data = CMSampleBufferGetDataBuffer(buffer) else { continue }
            let length = CMBlockBufferGetDataLength(data)
            var pcm = [Int16](repeating: 0, count: length / 2)
            guard length > 1, length.isMultiple(of: 2), pcm.withUnsafeMutableBytes({
                CMBlockBufferCopyDataBytes(data, atOffset: 0, dataLength: length, destination: $0.baseAddress!)
            }) == noErr else { continue }
            let start = CMSampleBufferGetPresentationTimeStamp(buffer).seconds
            let span = CMSampleBufferGetDuration(buffer).seconds
            guard start.isFinite, span.isFinite else { continue }
            for i in stride(from: 0, to: pcm.count, by: 5) {
                let time = start + span * Double(i) / Double(pcm.count)
                let index = max(0, min(levels.count - 1, Int(time / duration * Double(levels.count))))
                levels[index] = max(levels[index], abs(CGFloat(pcm[i])))
            }
        }
        let peak = max(1, levels.max() ?? 1)
        return levels.map { sqrt($0 / peak) }
    }
}

struct TaskFilmstrip: View {
    @ObservedObject var vm: AppViewModel
    let url: URL
    @Binding var position: Double
    let duration: Double
    @State private var pictures: [CGImage] = []
    @State private var waveform: [CGFloat] = []
    @State private var frameRate = 30.0
    @State private var cues: [PreviewSubtitleCue] = []
    @State private var undo: [[Double]] = []

    private var marks: [Double] { vm.postSplitPoints.sorted() }
    private var start: Double { vm.postCutStartSec }
    private var end: Double { vm.postCutEndSec }
    private var cursor: Double { min(duration, max(0, (position * frameRate).rounded() / frameRate)) }
    private var canSplit: Bool {
        cursor > 0 && cursor < duration - 0.5 / frameRate &&
            !marks.contains(where: { abs($0 - cursor) < 0.5 / frameRate })
    }

    private func split() {
        guard canSplit else { return }
        let point = cursor
        undo.append(marks)
        vm.postCutStartSec = marks.last(where: { $0 < point }) ?? 0
        vm.postCutEndSec = point
        vm.postSplitPoints.append(point)
        vm.rememberSplits(for: url.path)
        position = point
    }

    private func choose(_ seconds: Double) {
        position = seconds
        guard !marks.isEmpty else { return }
        vm.postCutStartSec = marks.last(where: { $0 <= seconds }) ?? 0
        vm.postCutEndSec = marks.first(where: { $0 > seconds }) ?? duration
    }

    private var tools: some View {
        VStack(spacing: 6) {
            Button(action: split) {
                Label("分割", systemImage: "scissors").fontWeight(.semibold).frame(width: 68, height: 22)
            }
            .keyboardShortcut("b", modifiers: .command)
            .buttonStyle(.borderedProminent)
            .disabled(!canSplit)
            .help("⌘B 在播放头分割，点击任意一段即可选中")
            Text("⌘ B").font(.caption.monospaced()).foregroundStyle(.secondary)
            Button("撤销分割") {
                if let last = undo.popLast() { vm.postSplitPoints = last }
                else { _ = vm.postSplitPoints.popLast() }
                vm.rememberSplits(for: url.path)
                vm.postCutStartSec = 0
                vm.postCutEndSec = 0
            }.controlSize(.small).disabled(marks.isEmpty)
            Text("\(marks.count + 1) 个片段").font(.caption).foregroundStyle(.secondary)
        }.frame(width: 94)
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let w = size.width
        func x(_ t: Double) -> CGFloat { w * min(1, max(0, t / duration)) }
        func rect(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat) -> Path {
            Path(CGRect(x: x, y: y, width: max(0, width), height: height))
        }
        let selected = end > start
        let label = Color.white.opacity(0.76)
        let accent = Color(red: 0.23, green: 0.87, blue: 0.84)
        let spacing = max(1, ceil(duration / max(1, w / 80)))
        for tick in stride(from: 0.0, to: duration, by: spacing) {
            let title = String(format: "%02d:%02d", Int(tick) / 60, Int(tick) % 60)
            ctx.draw(Text(title).font(.system(size: 10, design: .monospaced)).foregroundColor(label),
                     at: CGPoint(x: x(tick)+3, y: 10), anchor: .leading)
            ctx.fill(rect(x(tick), 12, 1, 6), with: .color(label))
        }
        let lines = vm.postSubtitleBilingual ? 2 : 1
        let top: CGFloat = cues.isEmpty ? 21 : CGFloat(21 + lines * 19)
        if !cues.isEmpty {
            for cue in cues {
                let width = x(cue.endSec) - x(cue.startSec) - 1
                guard width > 0 else { continue }
                for row in 0..<lines {
                    let text = row == 0 ? cue.zh : cue.en
                    guard !text.isEmpty else { continue }
                    let y = CGFloat(21 + row * 19)
                    let block = rect(x(cue.startSec), y, width, 17)
                    ctx.fill(block, with: .color(row == 0 ? Color(red: 0.55, green: 0.29, blue: 0.22) : .indigo))
                    var sub = ctx
                    sub.clip(to: block)
                    sub.draw(Text(text).font(.system(size: 10)).foregroundColor(.white),
                             at: CGPoint(x: x(cue.startSec)+3, y: y+8), anchor: .leading)
                }
            }
        }
        let stripHeight = size.height - top - 28
        if !pictures.isEmpty {
            let cell = w / CGFloat(pictures.count)
            for (i, image) in pictures.enumerated() {
                let scale = max(cell / CGFloat(image.width), stripHeight / CGFloat(image.height))
                let sw = scale * CGFloat(image.width), sh = scale * CGFloat(image.height)
                let left = cell * CGFloat(i)
                var slot = ctx
                slot.clip(to: rect(left, top, cell+0.5, stripHeight))
                slot.draw(Image(decorative: image, scale: 1), in: CGRect(
                    x: left+(cell-sw)/2, y: top+(stripHeight-sh)/2, width: sw, height: sh))
            }
        }
        let center = size.height - 14
        ctx.fill(rect(0, center-14, w, 28), with: .color(.teal.opacity(0.26)))
        let step = w / CGFloat(max(1, waveform.count))
        var bars = Path()
        for (i, value) in waveform.enumerated() {
            let amp = max(0.5, value * 13)
            bars.addRect(CGRect(x: CGFloat(i) * step, y: center-amp, width: max(0.6, step*0.82), height: amp*2))
        }
        ctx.fill(bars, with: .color(accent))
        for time in marks {
            ctx.fill(rect(x(time)-1.5, top, 3, size.height-top), with: .color(.black))
            ctx.fill(rect(x(time)-0.5, top, 1, size.height-top), with: .color(.white))
        }
        if selected {
            let box = rect(x(start), top+1, x(end)-x(start), size.height-top-2)
            ctx.fill(box, with: .color(.yellow.opacity(0.15)))
            ctx.stroke(box, with: .color(.yellow), lineWidth: 2)
        }
        let playX = min(w-1, max(1, x(position)))
        ctx.fill(rect(playX-1, 3, 2, size.height), with: .color(.white))
        ctx.fill(Path(roundedRect: CGRect(x: playX-5, y: 0, width: 10, height: 9), cornerRadius: 2),
                 with: .color(.white))
    }

    var body: some View {
        HStack(spacing: 10) {
            tools
            GeometryReader { geo in
                Canvas { ctx, size in draw(&ctx, size) }
                    .background(Color(red: 0.11, green: 0.12, blue: 0.14))
                    .clipShape(RoundedRectangle(cornerRadius: 6))
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0)
                        .onChanged { value in
                            position = min(1, max(0, value.location.x / max(1, geo.size.width))) * duration
                        }
                        .onEnded { value in
                            if abs(value.translation.width) < 3 {
                                choose(min(1, max(0, value.location.x / max(1, geo.size.width))) * duration)
                            }
                        })
                    .help("拖动播放头定位，按 ⌘B 分割，点击片段选中")
            }
        }
        .padding(.vertical, 3)
        .task(id: url) {
            let asset = AVURLAsset(url: url)
            if let track = try? await asset.loadTracks(withMediaType: .video).first,
               let fps = try? await track.load(.nominalFrameRate), fps > 0 { frameRate = Double(fps) }
            let generator = AVAssetImageGenerator(asset: asset)
            generator.appliesPreferredTrackTransform = true
            generator.requestedTimeToleranceBefore = CMTime(seconds: 0.1, preferredTimescale: 600)
            generator.requestedTimeToleranceAfter = generator.requestedTimeToleranceBefore
            generator.maximumSize = CGSize(width: 192, height: 192)
            let count = min(28, max(12, Int(duration.rounded())))
            var images: [CGImage] = []
            for i in 0..<count {
                guard !Task.isCancelled else { return }
                let time = CMTime(seconds: duration * (Double(i) + 0.5) / Double(count), preferredTimescale: 600)
                if let result = try? await generator.image(at: time) { images.append(result.image) }
            }
            pictures = images
        }
        .task(id: url) {
            let worker = Task.detached(priority: .utility) { [url, duration] in
                await FilmstripMedia.peaks(url, duration: duration)
            }
            waveform = await withTaskCancellationHandler(operation: { await worker.value }, onCancel: { worker.cancel() })
        }
        .task(id: [url.path, vm.postSubtitleText, vm.postSubtitleEnglishText, vm.postSubtitleZhScript,
                   String(vm.postSubtitleBilingual), String(duration)]) {
            let job = vm.postEditBatch?.jobs.first(where: { $0.id == vm.postEditJobId })
            let pair = vm.resolveCompanionSubtitlePaths(for: url.path, job: job)
            let cfg = SubtitlePreviewConfig(enabled: true, zhText: vm.postSubtitleText,
                zhScript: vm.postSubtitleZhScript, enText: vm.postSubtitleEnglishText,
                bilingual: vm.postSubtitleBilingual, zhFontSize: vm.postSubtitleFontSize,
                enFontSize: vm.postSubtitleEnFontSize, zhYPos: vm.postSubtitleZhY, enYPos: vm.postSubtitleEnY,
                maskBottom: false, zhSrtPath: pair.zh, enSrtPath: pair.en)
            cues = SubtitlePreviewEngine.cues(for: cfg, durationSec: duration)
        }
    }
}
