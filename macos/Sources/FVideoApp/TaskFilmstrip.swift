import AppKit
import AVFoundation
import SwiftUI

enum FilmstripMedia {
    // Accumulate short PCM chunks rather than decoding an entire movie into memory.
    static func peaks(_ url: URL, duration: Double) async -> [CGFloat] {
        guard duration.isFinite, duration > 0 else { return [] }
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
        var levels = [CGFloat](repeating: 0, count: Int(min(240_000, max(960, duration * 480))))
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
    @State private var pictures: [CGImage?] = []
    @State private var pictureStart = 0.0
    @State private var pictureSpan = 0.0
    @State private var zoom = 1.0
    @State private var origin = 0.0
    @State private var drag: DragAction?
    private enum DragAction {
        case scrub
        case select(Double)
        case pan(Double)
        case voice(Double)
    }
    private enum OverviewDrag {
        case left(Double, Double)
        case right(Double, Double)
        case move(Double)
        case range(Double)
    }
    @State private var overviewDrag: OverviewDrag?
    @State private var mutedVideo = false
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

    private var materialTab: Bool { vm.postActiveTab == 3 }
    private var voiceTab: Bool { vm.postActiveTab == 2 }
    private var waveformURL: URL {
        if voiceTab, let isolated = vm.postIsolatedVoice, FileManager.default.isReadableFile(atPath: isolated.path) {
            return isolated
        }
        return url
    }

    private var maxZoom: Double { max(1, min(8192, duration * frameRate / 12)) }
    private var span: Double { duration / zoom }
    private var lastOrigin: Double { max(0, duration - span) }

    private func zoomTo(_ requested: Double) {
        let scale = min(maxZoom, max(1, requested))
        let anchor = min(1, max(0, (position - origin) / span))
        let visible = duration / scale
        origin = min(max(0, duration - visible), max(0, position - visible * anchor))
        zoom = scale
    }

    private func showWindow(center: Double, length: Double) {
        let visible = min(duration, max(duration / maxZoom, length))
        zoom = duration / visible
        origin = min(duration - visible, max(0, center - visible / 2))
    }

    private var selectedRange: Range<Double>? {
        let left = max(0, start), right = min(end, duration)
        return left < right ? left..<right : nil
    }

    private func focus() {
        if let range = selectedRange {
            let length = range.upperBound - range.lowerBound
            showWindow(center: range.lowerBound + length/2, length: length * 1.16)
        } else {
            showWindow(center: position, length: 1)
        }
    }

    private var tools: some View {
        VStack(spacing: 6) {
            HStack {
                Button(action: split) {
                    Label("分割", systemImage: "scissors").fontWeight(.semibold)
                }
                .keyboardShortcut("b", modifiers: .command)
                .buttonStyle(.borderedProminent)
                .disabled(!canSplit)
                .help("⌘B 在播放头分割，点击任意一段即可选中")
                Button("撤销分割") {
                    if let last = undo.popLast() { vm.postSplitPoints = last }
                    else { _ = vm.postSplitPoints.popLast() }
                    vm.rememberSplits(for: url.path)
                    vm.postCutStartSec = 0
                    vm.postCutEndSec = 0
                }.disabled(marks.isEmpty)
            }
            Divider()
            HStack(spacing: 4) {
                Text("时间轴").fontWeight(.medium)
                Text(String(format: "%.1f×", zoom)).monospacedDigit()
                Spacer(minLength: 0)
                Button("全片") { zoomTo(1) }.disabled(zoom <= 1)
                    .help("缩放至完整时间轴")
            }
            HStack(spacing: 5) {
                Button { zoomTo(zoom / 2) } label: { Image(systemName: "minus.magnifyingglass") }
                    .disabled(zoom <= 1).accessibilityLabel("缩小时间轴")
                Slider(value: Binding(get: { log2(zoom) }, set: { zoomTo(exp2($0)) }),
                       in: 0...log2(max(1.01, maxZoom)))
                    .disabled(maxZoom <= 1)
                    .accessibilityLabel("时间轴倍率").help("以播放头为中心缩放时间轴")
                Button { zoomTo(zoom * 2) } label: { Image(systemName: "plus.magnifyingglass") }
                    .disabled(zoom >= maxZoom).accessibilityLabel("放大时间轴")
            }
            if materialTab {
                VideoMuteButton(library: vm.materials)
            } else {
                Text(zoom > 1 ? "⌘滚轮缩放 · 横滑平移" : "⌘滚轮缩放 · ⌘B 分割")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .controlSize(.small)
        .frame(maxHeight: .infinity)
    }

    private var rail: some View {
        VStack(spacing: 0) {
            tools
            if voiceTab {
                Label(waveformURL == url ? "拖动原声划选区" : "拖动人声划选区", systemImage: "waveform")
                    .foregroundStyle(.teal).frame(height: 28)
                Label("拖动补录调整位置", systemImage: "arrow.left.and.right")
                    .foregroundStyle(.blue).frame(height: 64)
            }
            if materialTab {
                Label("视频 · 图片", systemImage: "photo.on.rectangle").foregroundStyle(.indigo).frame(height: 50)
                Label("音频", systemImage: "waveform").foregroundStyle(.blue).frame(height: 50)
            }
            Button(action: focus) {
                Label(selectedRange == nil ? "聚焦播放头" : "聚焦选区", systemImage: "viewfinder")
                    .frame(maxWidth: .infinity)
            }
            .keyboardShortcut("f", modifiers: [.command, .shift])
            .help("⇧⌘F 放大选区，未选时聚焦播放头附近一秒")
            .frame(height: 30)
        }
        .font(.callout)
        .frame(width: 156)
    }

    private func ruler(_ ctx: inout GraphicsContext, width: CGFloat) {
        let px = width / span
        let interval = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300]
            .first { $0 * px >= 73 } ?? ceil(73 / px)
        let color = Color.white.opacity(0.85)
        if px / frameRate >= 5 {
            for index in Int(ceil(origin * frameRate))...Int(ceil((origin+span) * frameRate)) {
                let left = (Double(index) / frameRate - origin) * px
                ctx.fill(Path(CGRect(x: left, y: 15, width: 1, height: 4)), with: .color(.white.opacity(0.4)))
            }
        }
        for tick in stride(from: ceil(origin / interval) * interval, to: origin+span, by: interval) {
            let left = (tick-origin) * px
            let cs = Int((tick * 100).rounded())
            let label = String(format: "%02d:%02d", cs/6000, cs/100%60)
                + (interval < 1 ? String(format: ".%02d", cs%100) : "")
            ctx.draw(Text(label).font(.system(size: 10, design: .monospaced)).foregroundColor(color),
                     at: CGPoint(x: left+3, y: 8), anchor: .leading)
            ctx.fill(Path(CGRect(x: left, y: 8, width: 1, height: 11)), with: .color(color))
        }
    }

    // Envelope over each visible pixel column. A trimmed, retimed clip samples
    // its original peak array through the same time transform as the audio.
    private func drawPeaks(_ ctx: inout GraphicsContext, _ peaks: [CGFloat], sourceLength: Double,
                           area: CGRect, first: Double, speed: Double = 1, full: Bool = false, ink: Color) {
        guard area.width > 0, !peaks.isEmpty, sourceLength > 0 else { return }
        let perPixel = (full ? duration : span) / area.width
        let from = full ? 0 : origin
        let indicesPerSecond = Double(peaks.count) / sourceLength
        var bars = Path()
        for column in stride(from: 0, to: area.width, by: 2) {
            let t = (from + column * perPixel - first) * speed
            let low = max(0, Int(floor(t * indicesPerSecond)))
            let high = min(peaks.count, Int(ceil((t + 2 * perPixel * speed) * indicesPerSecond)))
            guard low < high else { continue }
            let amp = max(0.5, (peaks[low..<high].max() ?? 0) * (area.height/2-1))
            bars.addRect(CGRect(x: column, y: area.midY-amp, width: 1.6, height: 2*amp))
        }
        ctx.fill(bars, with: .color(ink))
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let w = max(1, size.width)
        func x(_ t: Double) -> CGFloat { w * (t-origin) / span }
        func rect(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat) -> Path {
            Path(CGRect(x: x, y: y, width: max(0, width), height: height))
        }
        ruler(&ctx, width: w)
        if let range = selectedRange {
            ctx.fill(rect(x(range.lowerBound), 18, max(2, x(range.upperBound)-x(range.lowerBound)), 3),
                     with: .color(.yellow))
        }
        let lines = vm.postSubtitleBilingual ? 2 : 1
        let top: CGFloat = cues.isEmpty ? 21 : CGFloat(21 + lines * 19)
        for cue in cues where cue.endSec > origin && cue.startSec < origin + span {
            let left = max(0, x(cue.startSec))
            let width = min(w, x(cue.endSec)) - left - 1
            guard width > 0 else { continue }
            for row in 0..<lines {
                let text = row == 0 ? cue.zh : cue.en
                guard !text.isEmpty else { continue }
                let y = CGFloat(21 + row * 19)
                let block = rect(left, y, width, 17)
                ctx.fill(block, with: .color(row == 0 ? Color(red: 0.55, green: 0.29, blue: 0.22) : .indigo))
                var sub = ctx
                sub.clip(to: block)
                sub.draw(Text(text).font(.system(size: 10)).foregroundColor(.white),
                         at: CGPoint(x: left+3, y: y+8), anchor: .leading)
            }
        }
        let bottom = size.height - (voiceTab ? 64 : 0)
        let stripHeight = max(1, bottom - top - 28)
        if !pictures.isEmpty {
            let step = pictureSpan / Double(pictures.count)
            let cell = w * step / span
            for (i, item) in pictures.enumerated() {
                let left = x(pictureStart + Double(i)*step)
                guard left < w, left+cell > 0, let image = item else { continue }
                let scale = max(cell / CGFloat(image.width), stripHeight / CGFloat(image.height))
                let sw = scale * CGFloat(image.width), sh = scale * CGFloat(image.height)
                var slot = ctx
                slot.clip(to: rect(left, top, cell+0.5, stripHeight))
                slot.draw(Image(decorative: image, scale: 1), in: CGRect(
                    x: left+(cell-sw)/2, y: top+(stripHeight-sh)/2, width: sw, height: sh))
            }
        }
        let audio = CGRect(x: 0, y: bottom-28, width: w, height: 28)
        ctx.fill(Path(audio), with: .color(.teal.opacity(0.26)))
        drawPeaks(&ctx, waveform, sourceLength: duration, area: audio, first: 0,
                  ink: mutedVideo ? .gray : Color(red: 0.23, green: 0.87, blue: 0.84))
        for time in marks where time >= origin && time <= origin+span {
            ctx.fill(rect(x(time)-1.5, top, 3, bottom-top), with: .color(.black))
            ctx.fill(rect(x(time)-0.5, top, 1, bottom-top), with: .color(.white))
        }
        if end > start {
            let box = rect(x(start), top+1, x(end)-x(start), bottom-top-2)
            ctx.fill(box, with: .color(.yellow.opacity(0.15)))
            ctx.stroke(box, with: .color(.yellow), lineWidth: 2)
        }
        if voiceTab {
            let band = CGRect(x: 0, y: bottom+4, width: w, height: 58)
            ctx.fill(Path(band), with: .color(.blue.opacity(0.10)))
            if let clip = vm.postVoiceClip, clip.length > 0, clip.speed > 0 {
                let inX = x(clip.start), outX = x(clip.start + clip.length)
                let block = rect(inX, band.minY, outX-inX, band.height)
                var overlay = ctx
                overlay.clip(to: block)
                overlay.fill(block, with: .color(Color(red: 0.06, green: 0.32, blue: 0.76)))
                let invalid = end > start && (clip.start < start-0.001 || clip.start+clip.length > end+0.001)
                if invalid {
                    overlay.fill(rect(inX, band.minY, x(start)-inX, band.height), with: .color(.orange))
                    overlay.fill(rect(x(end), band.minY, outX-x(end), band.height), with: .color(.orange))
                }
                overlay.draw(Text(invalid ? "补录 · 超出选区" : "补录").font(.caption).foregroundColor(.white),
                             at: CGPoint(x: max(0, inX)+5, y: band.minY+9), anchor: .leading)
                drawPeaks(&overlay, clip.peaks, sourceLength: clip.duration,
                          area: CGRect(x: 0, y: band.minY+18, width: w, height: 38),
                          first: clip.start - clip.inPoint / clip.speed, speed: clip.speed, ink: .cyan)
                ctx.stroke(block, with: .color(invalid ? .orange : .blue), lineWidth: 1.5)
            } else {
                ctx.draw(Text("补录音轨 · 选择录音后可拖动对齐").font(.caption).foregroundColor(.white.opacity(0.72)),
                         at: CGPoint(x: w/2, y: band.midY))
            }
        }
        if voiceTab, let range = selectedRange {
            for time in [range.lowerBound, range.upperBound] where time >= origin && time <= origin+span {
                ctx.fill(rect(x(time)-1, bottom, 2, size.height-bottom), with: .color(.yellow.opacity(0.8)))
            }
        }
        guard position >= origin, position <= origin+span+0.00001 else { return }
        let playX = min(w-1, max(1, x(position)))
        ctx.fill(rect(playX-1, 3, 2, size.height), with: .color(.white))
        ctx.fill(Path(roundedRect: CGRect(x: playX-5, y: 0, width: 10, height: 9), cornerRadius: 2),
                 with: .color(.white))
    }

    private func dragGesture(_ size: CGSize) -> some Gesture {
        let ratio = span / max(1, size.width)
        func time(_ x: CGFloat) -> Double { min(duration, max(0, origin + x * ratio)) }
        return DragGesture(minimumDistance: 0)
            .onChanged { value in
                if drag == nil {
                    let point = value.startLocation
                    let t = time(point.x)
                    if voiceTab, point.y >= size.height-60, let clip = vm.postVoiceClip,
                       t >= clip.start, t <= clip.start + clip.length {
                        drag = .voice(clip.start)
                    } else if voiceTab && ((point.y >= size.height-92 && point.y < size.height-64)
                                            || NSEvent.modifierFlags.contains(.shift)) {
                        drag = .select(t)
                    } else if zoom > 1 && ((point.y < 20 && abs(position-t) > 7*ratio)
                                            || NSEvent.modifierFlags.contains(.option)) {
                        drag = .pan(origin)
                    } else {
                        drag = .scrub
                    }
                }
                switch drag {
                case .select(let initial):
                    let t = time(value.location.x)
                    if abs(value.translation.width) >= 1 {
                        vm.postCutStartSec = (min(initial, t)*1000).rounded()/1000
                        vm.postCutEndSec = min(duration, (max(initial, t)*1000).rounded()/1000)
                    }
                    position = t
                case .voice(let initial):
                    let latest = duration - min(vm.postVoiceClip?.length ?? 0, 10 * ratio)
                    vm.moveVoiceClip(to: min(latest, initial + value.translation.width * ratio))
                case .pan(let initial):
                    origin = max(0, min(lastOrigin, initial - value.translation.width * ratio))
                case .scrub: position = time(value.location.x)
                case nil: break
                }
            }
            .onEnded { value in
                defer { drag = nil }
                if case .voice = drag { return }
                if case .select = drag { return }
                if abs(value.translation.width) < 3 { choose(time(value.location.x)) }
            }
    }

    private func overview(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let w = max(1, size.width), h = size.height
        func x(_ t: Double) -> CGFloat { w * t / duration }
        let left = x(origin), right = x(origin+span)
        let box = CGRect(x: left, y: 1, width: right-left, height: h-2)
        let tint = mutedVideo ? Color.gray : Color(red: 0.23, green: 0.87, blue: 0.84)
        drawPeaks(&ctx, waveform, sourceLength: duration,
                  area: CGRect(x: 0, y: 2, width: w, height: h-4), first: 0, full: true, ink: tint)
        ctx.fill(Path(CGRect(x: 0, y: 0, width: w, height: h)), with: .color(.black.opacity(0.5)))
        ctx.fill(Path(box), with: .color(tint.opacity(0.23)))
        if let range = selectedRange {
            let lo = x(range.lowerBound), length = max(2, x(range.upperBound)-lo)
            ctx.fill(Path(CGRect(x: lo, y: 0, width: length, height: h)), with: .color(.yellow.opacity(0.36)))
            ctx.fill(Path(CGRect(x: lo, y: 2, width: length, height: 3)), with: .color(.yellow))
        }
        ctx.stroke(Path(box), with: .color(tint), lineWidth: 2)
        for edge in [left, right] {
            let handle = CGRect(x: min(w-5, max(0, edge-2.5)), y: 4, width: 5, height: h-8)
            ctx.fill(Path(roundedRect: handle, cornerRadius: 2), with: .color(tint))
        }
        let playX = min(w-1, max(1, x(position)))
        ctx.fill(Path(CGRect(x: playX-1, y: 0, width: 2, height: h)), with: .color(.white))
    }

    private func overviewGesture(_ size: CGSize) -> some Gesture {
        let ratio = duration / max(1, size.width)
        return DragGesture(minimumDistance: 0)
            .onChanged { value in
                let x = value.startLocation.x
                if overviewDrag == nil {
                    let left = origin / ratio, right = (origin+span) / ratio
                    let nearest = min(abs(x-left), abs(x-right))
                    // On narrow windows the lower half remains a generous pan target.
                    let grip = right-left < 28 && value.startLocation.y >= size.height/2
                        && abs(x-(left+right)/2) <= 14
                    if zoom > 1 && (grip || (x > left && x < right && nearest > min(8, (right-left)/4))) {
                        overviewDrag = .move(origin)
                    } else if nearest <= 8 {
                        overviewDrag = abs(x-left) <= abs(x-right) ? .left(origin, origin+span) : .right(origin, origin+span)
                    } else {
                        overviewDrag = .range(x*ratio)
                    }
                }
                let delta = value.translation.width * ratio
                switch overviewDrag {
                case let .left(initial, right):
                    let left = min(right-duration/maxZoom, max(0, initial+delta))
                    showWindow(center: (left+right)/2, length: right-left)
                case let .right(left, initial):
                    let right = max(left+duration/maxZoom, min(duration, initial+delta))
                    showWindow(center: (left+right)/2, length: right-left)
                case .move(let initial):
                    origin = min(lastOrigin, max(0, initial+delta))
                case .range(let initial):
                    guard abs(value.translation.width) >= 3 else { return }
                    let time = max(0, min(duration, value.location.x * ratio))
                    showWindow(center: (initial+time)/2, length: abs(time-initial))
                case nil: break
                }
            }
            .onEnded { value in
                if case .range(let time) = overviewDrag, abs(value.translation.width) < 3 {
                    showWindow(center: time, length: span)
                }
                overviewDrag = nil
            }
    }

    private var navigator: some View {
        GeometryReader { geo in
            Canvas { ctx, size in overview(&ctx, size) }
                .background(Color(red: 0.11, green: 0.12, blue: 0.14))
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .contentShape(Rectangle())
                .gesture(overviewGesture(geo.size))
                .accessibilityLabel("全片波形概览")
                .help("拖动空白处放大局部，点击居中。拖动亮框移动视窗，拖两端缩放。")
        }
        .frame(height: 26)
    }

    private func updateFrames() async {
        let first = origin, visible = span
        if !pictures.isEmpty { try? await Task.sleep(for: .milliseconds(100)) }
        guard !Task.isCancelled else { return }
        let asset = AVURLAsset(url: url)
        let generator = AVAssetImageGenerator(asset: asset)
        generator.appliesPreferredTrackTransform = true
        let count = min(24, max(1, Int((frameRate * visible).rounded())))
        generator.requestedTimeToleranceBefore = .zero
        generator.requestedTimeToleranceAfter = .zero
        generator.maximumSize = CGSize(width: 192, height: 192)
        var images: [CGImage?] = []
        for i in 0..<count {
            guard !Task.isCancelled else { return }
            let time = CMTime(seconds: first + visible * (Double(i)+0.5) / Double(count), preferredTimescale: 60000)
            let result = try? await generator.image(at: time)
            images.append(result?.image)
        }
        guard !Task.isCancelled else { return }
        pictures = images
        pictureStart = first
        pictureSpan = visible
    }

    private func followPlayhead(_ time: Double) {
        guard drag == nil, overviewDrag == nil, zoom > 1, time < origin || time > origin+span else { return }
        let next = time - span * 0.15
        origin = min(lastOrigin, max(0.0, next))
    }

    var body: some View {
        HStack(spacing: 10) {
            rail
            VStack(spacing: 4) {
                GeometryReader { geo in
                    Canvas { ctx, size in draw(&ctx, size) }
                        .background(Color(red: 0.11, green: 0.12, blue: 0.14))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                        .contentShape(Rectangle())
                        .gesture(dragGesture(geo.size))
                        .help("拖动播放头定位，点击选段。放大后拖动刻度尺或按住 ⌥ 拖动平移。")
                }
                if materialTab {
                    MaterialTracks(library: vm.materials, origin: origin, span: span, duration: duration,
                                   position: $position) { ctx, clip, area in
                        drawPeaks(&ctx, clip.item.peaks, sourceLength: clip.item.duration,
                                  area: area, first: clip.start - clip.inPoint, ink: .cyan)
                    }
                    .frame(height: 96)
                }
                navigator
            }
            .background(TimelineWheel { horizontal, step in
                if step != 0 {
                    zoomTo(step > 0 ? zoom * 2 : zoom / 2)
                } else {
                    origin = min(lastOrigin, max(0, origin - horizontal * span))
                }
            })
        }
        .padding(.vertical, 3)
        .onReceive(vm.materials.$muteOriginal) { mutedVideo = $0 }
        .onChange(of: position, perform: followPlayhead)
        .task(id: url) {
            let asset = AVURLAsset(url: url)
            if let track = try? await asset.loadTracks(withMediaType: .video).first,
               let fps = try? await track.load(.nominalFrameRate), fps > 0 { frameRate = Double(fps) }
        }
        .task(id: [origin, span, frameRate]) { await updateFrames() }
        .task(id: waveformURL) { [source = waveformURL] in
            waveform = []
            let worker = Task.detached(priority: .utility) { [duration] in
                await FilmstripMedia.peaks(source, duration: duration)
            }
            let peaks = await withTaskCancellationHandler(operation: { await worker.value }, onCancel: { worker.cancel() })
            if !Task.isCancelled { waveform = peaks }
        }
        .task(id: [url.path, vm.postSubtitleText, vm.postSubtitleEnglishText, vm.postSubtitleZhScript,
                   String(vm.postSubtitleBilingual), String(vm.postRecognizedCues.hashValue), String(duration)]) {
            let job = vm.postEditBatch?.jobs.first(where: { $0.id == vm.postEditJobId })
            let pair = vm.resolveCompanionSubtitlePaths(for: url.path, job: job)
            let cfg = SubtitlePreviewConfig(enabled: true, zhText: vm.postSubtitleText,
                zhScript: vm.postSubtitleZhScript, enText: vm.postSubtitleEnglishText,
                bilingual: vm.postSubtitleBilingual, zhFontSize: vm.postSubtitleFontSize,
                enFontSize: vm.postSubtitleEnFontSize, zhYPos: vm.postSubtitleZhY, enYPos: vm.postSubtitleEnY,
                maskBottom: false, zhSrtPath: pair.zh, enSrtPath: pair.en, recognized: vm.postRecognizedCues)
            cues = SubtitlePreviewEngine.cues(for: cfg, durationSec: duration)
        }
    }
}

/// Pending layers use the main ruler's visible window. Their media offsets
/// always stay in source seconds, including after an overview or slider zoom.
private struct MaterialTracks: View {
    @ObservedObject var library: TaskMaterialLibrary
    let origin, span, duration: Double
    @Binding var position: Double
    let peaks: (inout GraphicsContext, MaterialClip, CGRect) -> Void
    @State private var highlighted = false
    @State private var drag: TrackDrag?

    private enum TrackDrag {
        case seek
        case move(MaterialClip)
        case trim(MaterialClip)
    }

    private var ordered: [MaterialClip] {
        let rest = library.clips.filter { $0.id != library.selectedID }
        return rest + (library.selected.map { [$0] } ?? [])
    }

    private func time(_ x: CGFloat, _ w: CGFloat) -> Double {
        let value = origin + span * min(1, max(0, x/max(w, 1)))
        return min(duration, max(0, (value * 1000).rounded()/1000))
    }

    private func block(_ clip: MaterialClip, _ w: CGFloat) -> CGRect {
        let left = w * (clip.start-origin) / span
        let width = max(6, w * clip.length / span)
        // Keep an end-of-film insertion selectable even at the right edge.
        let x = clip.mode == "insert" && origin+span >= duration-0.001 ? min(w-9, left) : left
        return CGRect(x: x, y: clip.item.isAudio ? 51 : 1, width: width, height: 44)
    }

    private func draw(_ ctx: inout GraphicsContext, _ w: CGFloat) {
        for audio in [false, true] {
            let y: CGFloat = audio ? 50 : 0
            let band = CGRect(x: 0, y: y, width: w, height: 46)
            ctx.fill(Path(roundedRect: band, cornerRadius: 5), with: .color(Color(red: 0.10, green: 0.13, blue: 0.18)))
            if !library.clips.contains(where: { $0.item.isAudio == audio }) {
                ctx.draw(Text(audio ? "拖入音频混音" : "拖入视频或图片").foregroundColor(.white.opacity(0.72)).font(.callout),
                         at: CGPoint(x: band.midX, y: band.midY))
            }
        }
        for clip in ordered {
            let bounds = block(clip, w)
            guard bounds.maxX > 0 && bounds.minX < w else { continue }
            let box = Path(roundedRect: bounds, cornerRadius: 5)
            let selected = clip.id == library.selectedID
            let fill: Color = clip.item.isAudio ? Color(red: 0.07, green: 0.33, blue: 0.67)
                : (clip.mode == "insert" ? Color(red: 0.46, green: 0.23, blue: 0.53) : Color(red: 0.22, green: 0.25, blue: 0.58))
            var content = ctx
            content.clip(to: box)
            content.fill(box, with: .color(fill))
            let left = max(0, bounds.minX)
            var titleX = left+6
            if let thumb = clip.item.thumbnail {
                let scale = 37 / max(1, max(thumb.size.width, thumb.size.height))
                let image = CGSize(width: thumb.size.width*scale, height: thumb.size.height*scale)
                content.draw(Image(nsImage: thumb), in: CGRect(x: left+4, y: bounds.midY-image.height/2,
                                                               width: image.width, height: image.height))
                titleX = left + image.width + 9
            }
            content.draw(Text(clip.item.name).font(.caption).foregroundColor(.white),
                         at: CGPoint(x: titleX, y: bounds.minY+11), anchor: .leading)
            if clip.item.isAudio {
                peaks(&content, clip, CGRect(x: 0, y: bounds.minY+20, width: w, height: 22))
            } else {
                let title = clip.label + String(format: " %.2f s", clip.length)
                content.draw(Text(title).font(.caption2).foregroundColor(.white.opacity(0.86)),
                             at: CGPoint(x: titleX, y: bounds.minY+31), anchor: .leading)
            }
            if selected && bounds.width >= 34 {
                let grip = CGRect(x: bounds.maxX-7, y: bounds.minY+8, width: 4, height: bounds.height-16)
                content.fill(Path(roundedRect: grip, cornerRadius: 2), with: .color(.white))
            }
            ctx.stroke(box, with: .color(selected ? .yellow : .white.opacity(0.3)), lineWidth: selected ? 2 : 1)
        }
        let playX = w * (position - origin) / span
        ctx.fill(Path(CGRect(x: playX-1, y: 0, width: 2, height: 96)), with: .color(.white))
    }

    private func gesture(_ width: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 0).onChanged { event in
            if drag == nil {
                if let hit = ordered.last(where: { block($0, width).contains(event.startLocation) }) {
                    let bounds = block(hit, width)
                    let trim = library.selectedID == hit.id && bounds.width >= 34 && event.startLocation.x > bounds.maxX-10
                    library.selectedID = hit.id
                    drag = trim ? .trim(hit) : .move(hit)
                } else { drag = .seek }
            }
            let change = (event.translation.width * span / max(1, width) * 1000).rounded()/1000
            switch drag {
            case .move(var clip):
                clip.start += change
                library.update(clip, duration: duration)
            case .trim(var clip):
                clip.length += change
                if clip.mode != "insert" { clip.length = min(clip.length, duration-clip.start) }
                library.update(clip, duration: duration)
            case .seek:
                position = time(event.location.x, width)
            case nil: break
            }
        }.onEnded { _ in drag = nil }
    }

    var body: some View {
        GeometryReader { geometry in
            Canvas { ctx, size in draw(&ctx, size.width) }
                .clipped().contentShape(Rectangle())
                .gesture(gesture(geometry.size.width))
                .dropDestination(for: String.self) { ids, point in
                    guard let token = ids.first, let item = library.items.first(where: { $0.id.uuidString == token })
                    else { return false }
                    library.add(item, at: time(point.x, geometry.size.width), duration: duration)
                    return true
                } isTargeted: { highlighted = $0 }
                .overlay(RoundedRectangle(cornerRadius: 5).stroke(highlighted ? Color.teal : .clear, lineWidth: 2)
                    .allowsHitTesting(false))
                .help("拖动片段调整起点，拖动选中片段右端白线调整时长。重叠片段可在素材面板选择。")
        }
    }
}

/// A non-hit-testing view keeps SwiftUI drag, scrub and drop gestures in charge.
private struct TimelineWheel: NSViewRepresentable {
    let move: (Double, Double) -> Void

    final class Region: NSView {
        var move: ((Double, Double) -> Void)?
        private var monitor: Any?
        private var accumulated = 0.0
        override func hitTest(_ point: NSPoint) -> NSView? { nil }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if let monitor { NSEvent.removeMonitor(monitor); self.monitor = nil }
            guard window != nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
                guard let self, let window = self.window, window === event.window,
                      window.attachedSheet == nil, !self.isHiddenOrHasHiddenAncestor, self.bounds.width > 0
                else { return event }
                let point = self.convert(event.locationInWindow, from: nil)
                guard self.bounds.contains(point), self.visibleRect.contains(point) else { return event }
                let precise = event.hasPreciseScrollingDeltas
                let dx = event.scrollingDeltaX, dy = event.scrollingDeltaY
                let delta = dy * (event.isDirectionInvertedFromDevice ? -1 : 1)
                if abs(dx) > abs(dy) {
                    self.move?(dx * (precise ? 1 : 28) / self.bounds.width, 0)
                    return nil
                }
                guard event.modifierFlags.contains(.command) else {
                    self.accumulated = 0
                    return event
                }
                guard event.momentumPhase.isEmpty, delta != 0 else { return nil }
                if precise {
                    if event.phase.contains(.began) || self.accumulated * delta < 0 { self.accumulated = 0 }
                    self.accumulated += delta
                    guard abs(self.accumulated) >= 36 else { return nil }
                    self.accumulated = 0
                }
                self.move?(0, delta > 0 ? 1 : -1)
                return nil
            }
        }
    }

    func makeNSView(context: Context) -> Region { Region() }
    func updateNSView(_ view: Region, context: Context) { view.move = move }
}
