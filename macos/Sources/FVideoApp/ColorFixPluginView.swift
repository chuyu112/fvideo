import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ColorFixPresetOption: Identifiable, Hashable {
    let id: String
    let name: String
    let subtitle: String
    let hex: String

    var swiftColor: Color {
        Color(hexString: hex)
    }
}

struct ColorFixHistoryItem: Identifiable {
    let id: String
    let createdAt: String
    let sourceVideo: String
    let outputVideo: String
    let durationSec: Double
    let modifiedFrames: Int
    let segmentCount: Int
    let targetLabel: String
    let elapsedSec: Double
}

struct ColorFixNormalizedPoint: Identifiable, Equatable {
    let id = UUID()
    var x: Double
    var y: Double
}

struct ColorFixNormalizedRect: Equatable {
    var x0: Double
    var y0: Double
    var x1: Double
    var y1: Double

    var normalized: ColorFixNormalizedRect {
        ColorFixNormalizedRect(
            x0: max(0, min(x0, x1)),
            y0: max(0, min(y0, y1)),
            x1: min(1, max(x0, x1)),
            y1: min(1, max(y0, y1))
        )
    }

    var isValid: Bool {
        let n = normalized
        return (n.x1 - n.x0) >= 0.015 && (n.y1 - n.y0) >= 0.015
    }
}

struct ColorFixSegmentDraft: Identifiable, Equatable {
    let id = UUID()
    var startSec: Double = 0.0
    var endSec: Double = 0.0
    var sampleTimeSec: Double = 0.0
    var samplePoints: [ColorFixNormalizedPoint] = []
    var roi: ColorFixNormalizedRect? = nil
    var targetPreset: String = "lavender_classic"
    var targetHex: String = "#B27FD6"
    var tolerance: Double = 1.0
    var saturation: Double = 1.0
    var lightnessShift: Double = 0.0
    var protectSkin: Bool = true
    var protectHighlights: Bool = true
    var compensateDissolve: Bool = true

    func toPayload() -> [String: Any] {
        var dict: [String: Any] = [
            "start_sec": startSec,
            "end_sec": endSec,
            "sample_time_sec": sampleTimeSec,
            "sample_points": samplePoints.map { [$0.x, $0.y] },
            "target_preset": targetPreset,
            "target_hex": targetHex,
            "tolerance": tolerance,
            "saturation": saturation,
            "lightness_shift": lightnessShift,
            "protect_skin": protectSkin,
            "protect_highlights": protectHighlights,
            "compensate_dissolve": compensateDissolve,
        ]
        if let r = roi?.normalized, r.isValid {
            dict["roi"] = [r.x0, r.y0, r.x1, r.y1]
        }
        return dict
    }
}

private extension Color {
    init(hexString: String) {
        let cleaned = hexString.trimmingCharacters(in: CharacterSet(charactersIn: "# "))
        var rgb: UInt64 = 0
        Scanner(string: cleaned).scanHexInt64(&rgb)
        let r = Double((rgb >> 16) & 0xFF) / 255.0
        let g = Double((rgb >> 8) & 0xFF) / 255.0
        let b = Double(rgb & 0xFF) / 255.0
        self.init(red: r, green: g, blue: b)
    }

    func toHexString() -> String {
        guard let ns = NSColor(self).usingColorSpace(.sRGB) else { return "#B27FD6" }
        let r = Int(round(max(0, min(1, ns.redComponent)) * 255))
        let g = Int(round(max(0, min(1, ns.greenComponent)) * 255))
        let b = Int(round(max(0, min(1, ns.blueComponent)) * 255))
        return String(format: "#%02X%02X%02X", r, g, b)
    }
}

private enum ColorFixToolMode: Int, CaseIterable {
    case pickSource = 0
    case drawROI = 1

    var title: String {
        switch self {
        case .pickSource: return "点选改色区"
        case .drawROI: return "框选局部范围"
        }
    }

    var icon: String {
        switch self {
        case .pickSource: return "eyedropper"
        case .drawROI: return "rectangle.dashed"
        }
    }
}

private enum ColorFixDisplayMode: Int, CaseIterable {
    case after = 0
    case before = 1
    case mask = 2

    var title: String {
        switch self {
        case .after: return "修复效果"
        case .before: return "原图"
        case .mask: return "选区遮罩"
        }
    }
}

/// Standalone & task-linked Local Video Partial Color-Fix Mini-Tool (局部改色 · 翡翠修色).
/// Click once on the miscolored object in 1 frame -> pick a jade target color -> render the whole range/video.
struct ColorFixPluginView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var videoPath: String = ""
    @State private var videoWidth: Int = 480
    @State private var videoHeight: Int = 854
    @State private var videoDuration: Double = 0.0
    @State private var videoFps: Double = 24.0
    @State private var currentTime: Double = 0.0

    @State private var beforeImage: NSImage? = nil
    @State private var afterImage: NSImage? = nil
    @State private var maskImage: NSImage? = nil
    @State private var sampledRGB: [Int] = []
    @State private var maskPixels: Int = 0
    @State private var coveragePct: Double = 0.0

    @State private var toolMode: ColorFixToolMode = .pickSource
    @State private var displayMode: ColorFixDisplayMode = .after
    @State private var rightTab: Int = 0 // 0 = 调色修复, 1 = 历史记录
    @State private var dragRect: ColorFixNormalizedRect? = nil
    @State private var isDropTargeted: Bool = false

    @State private var presets: [ColorFixPresetOption] = [
        ColorFixPresetOption(id: "lavender_light", name: "冰粉春紫", subtitle: "清透浅紫罗兰", hex: "#C8A6DA"),
        ColorFixPresetOption(id: "lavender_classic", name: "典雅紫罗兰", subtitle: "正统翡翠春紫", hex: "#B27FD6"),
        ColorFixPresetOption(id: "lavender_royal", name: "浓韵皇家紫", subtitle: "浓郁紫罗兰", hex: "#9958CE"),
        ColorFixPresetOption(id: "imperial_green", name: "帝王绿", subtitle: "浓郁正翠绿", hex: "#1B9E5A"),
        ColorFixPresetOption(id: "apple_green", name: "冰阳绿", subtitle: "明亮鲜嫩翠绿", hex: "#58C878"),
        ColorFixPresetOption(id: "celadon_water", name: "冰晴水", subtitle: "清淡青绿水头", hex: "#9CC0B2"),
        ColorFixPresetOption(id: "sky_blue", name: "天空蓝", subtitle: "清透冰蓝水", hex: "#82B8DC"),
        ColorFixPresetOption(id: "red_jade", name: "红翡朱砂", subtitle: "温润暖红翡", hex: "#C85A4A"),
        ColorFixPresetOption(id: "yellow_jade", name: "黄翡流金", subtitle: "明润蜜糖黄翡", hex: "#D8A842"),
    ]
    @State private var history: [ColorFixHistoryItem] = []

    @State private var segments: [ColorFixSegmentDraft] = [ColorFixSegmentDraft()]
    @State private var activeSegmentIndex: Int = 0
    @State private var customColor: Color = Color(hexString: "#B27FD6")
    @State private var applyToTask: Bool = false

    @State private var isLoadingFrame: Bool = false
    @State private var isPreviewing: Bool = false
    @State private var isRendering: Bool = false
    @State private var statusMessage: String = ""
    @State private var statusIsError: Bool = false
    @State private var lastOutputPath: String = ""
    @State private var lastRenderMeta: String = ""

    @State private var previewDebounceTask: Task<Void, Never>? = nil

    private var hasLinkedTask: Bool {
        !vm.colorFixRunId.isEmpty && !vm.colorFixJobId.isEmpty && videoPath == vm.colorFixInitialVideoPath
    }

    private var activeSegmentBinding: Binding<ColorFixSegmentDraft> {
        Binding(
            get: {
                let idx = max(0, min(activeSegmentIndex, max(0, segments.count - 1)))
                return segments.isEmpty ? ColorFixSegmentDraft() : segments[idx]
            },
            set: { newVal in
                guard !segments.isEmpty else { return }
                let idx = max(0, min(activeSegmentIndex, segments.count - 1))
                segments[idx] = newVal
            }
        )
    }

    private var activeSegment: ColorFixSegmentDraft {
        let idx = max(0, min(activeSegmentIndex, max(0, segments.count - 1)))
        return segments.isEmpty ? ColorFixSegmentDraft() : segments[idx]
    }

    private var shownImage: NSImage? {
        switch displayMode {
        case .after: return afterImage ?? beforeImage
        case .before: return beforeImage
        case .mask: return maskImage ?? beforeImage
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            HStack(spacing: 0) {
                leftStage
                    .frame(minWidth: 500, maxWidth: .infinity, maxHeight: .infinity)
                Divider()
                rightInspector
                    .frame(width: 410)
                    .frame(maxHeight: .infinity)
            }
        }
        .frame(width: 1080, height: 740)
        .background(Color(NSColor.windowBackgroundColor))
        .onAppear {
            Task {
                await loadBootstrap()
                let initial = vm.colorFixInitialVideoPath.trimmingCharacters(in: .whitespacesAndNewlines)
                if !initial.isEmpty && FileManager.default.isReadableFile(atPath: initial) {
                    await loadVideo(path: initial)
                }
            }
        }
        .onDisappear {
            previewDebounceTask?.cancel()
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack(spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "eyedropper.halffull")
                    .font(.title2)
                    .foregroundStyle(LinearGradient(colors: [.purple, .indigo], startPoint: .topLeading, endPoint: .bottomTrailing))
                VStack(alignment: .leading, spacing: 1) {
                    Text("局部改色 · 翡翠修色")
                        .font(.headline.bold())
                    Text("CIE Lab 色彩限定器 · 零算力 · 标 1 帧自动改整段视频")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }

            Spacer()

            if !videoPath.isEmpty {
                HStack(spacing: 5) {
                    Image(systemName: "film")
                        .font(.caption)
                        .foregroundStyle(.purple)
                    Text(URL(fileURLWithPath: videoPath).lastPathComponent)
                        .font(.caption.monospaced())
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: 260)
                    Text("\(videoWidth)×\(videoHeight)")
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .background(Color.purple.opacity(0.10), in: Capsule())
            }

            Button {
                pickLocalVideo()
            } label: {
                Label("导入视频", systemImage: "folder.badge.plus")
                    .font(.caption.bold())
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(isRendering)

            Button("完成") { dismiss() }
                .keyboardShortcut(.cancelAction)
                .controlSize(.small)
                .disabled(isRendering)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    // MARK: - Left Interactive Video Stage

    private var leftStage: some View {
        VStack(spacing: 10) {
            // Toolbar above canvas
            HStack(spacing: 8) {
                Picker("操作模式", selection: $toolMode) {
                    ForEach(ColorFixToolMode.allCases, id: \.self) { m in
                        Label(m.title, systemImage: m.icon).tag(m)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 220)

                if activeSegment.roi != nil {
                    Button {
                        activeSegmentBinding.wrappedValue.roi = nil
                        schedulePreview()
                    } label: {
                        Label("清除框", systemImage: "xmark.rectangle")
                            .font(.caption2)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }

                Spacer()

                Picker("显示", selection: $displayMode) {
                    ForEach(ColorFixDisplayMode.allCases, id: \.self) { d in
                        Text(d.title).tag(d)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 210)
            }

            // Frame canvas (interactive click / drag)
            ZStack {
                RoundedRectangle(cornerRadius: 12)
                    .fill(Color.black.opacity(0.90))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12)
                            .stroke(isDropTargeted ? Color.purple : Color.primary.opacity(0.12), lineWidth: isDropTargeted ? 2.5 : 1)
                    )

                if let img = shownImage {
                    GeometryReader { geo in
                        let rect = fittedImageRect(imageSize: img.size, in: geo.size)
                        ZStack(alignment: .topLeading) {
                            Image(nsImage: img)
                                .resizable()
                                .interpolation(.high)
                                .frame(width: rect.width, height: rect.height)
                                .position(x: rect.midX, y: rect.midY)

                            // Existing ROI rectangle
                            if let roi = (dragRect ?? activeSegment.roi)?.normalized, roi.isValid {
                                let rx = rect.minX + roi.x0 * rect.width
                                let ry = rect.minY + roi.y0 * rect.height
                                let rw = (roi.x1 - roi.x0) * rect.width
                                let rh = (roi.y1 - roi.y0) * rect.height
                                Rectangle()
                                    .path(in: CGRect(x: rx, y: ry, width: rw, height: rh))
                                    .stroke(Color.cyan, style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                            }

                            // Sampled points markers
                            ForEach(Array(activeSegment.samplePoints.enumerated()), id: \.element.id) { idx, pt in
                                let px = rect.minX + pt.x * rect.width
                                let py = rect.minY + pt.y * rect.height
                                ZStack {
                                    Circle()
                                        .stroke(Color.black, lineWidth: 3)
                                        .frame(width: 16, height: 16)
                                    Circle()
                                        .stroke(Color.yellow, lineWidth: 1.8)
                                        .frame(width: 16, height: 16)
                                    Circle()
                                        .fill(Color.yellow)
                                        .frame(width: 4, height: 4)
                                    Text("\(idx + 1)")
                                        .font(.system(size: 9, weight: .bold))
                                        .foregroundStyle(.black)
                                        .padding(.horizontal, 3)
                                        .background(Color.yellow, in: Capsule())
                                        .offset(x: 11, y: -11)
                                }
                                .position(x: px, y: py)
                                .allowsHitTesting(false)
                            }
                        }
                        .contentShape(Rectangle())
                        .gesture(
                            DragGesture(minimumDistance: 0)
                                .onChanged { value in
                                    guard !videoPath.isEmpty else { return }
                                    let p0 = normalizedPoint(value.startLocation, in: rect)
                                    let p1 = normalizedPoint(value.location, in: rect)
                                    if toolMode == .drawROI {
                                        dragRect = ColorFixNormalizedRect(x0: p0.x, y0: p0.y, x1: p1.x, y1: p1.y)
                                    }
                                }
                                .onEnded { value in
                                    guard !videoPath.isEmpty else { return }
                                    let p0 = normalizedPoint(value.startLocation, in: rect)
                                    let p1 = normalizedPoint(value.location, in: rect)
                                    if toolMode == .drawROI {
                                        let finished = ColorFixNormalizedRect(x0: p0.x, y0: p0.y, x1: p1.x, y1: p1.y).normalized
                                        dragRect = nil
                                        if finished.isValid {
                                            activeSegmentBinding.wrappedValue.roi = finished
                                            schedulePreview(immediate: true)
                                        }
                                    } else {
                                        // Single click inside image adds a sample point
                                        guard rect.contains(value.location) else { return }
                                        var seg = activeSegment
                                        seg.sampleTimeSec = currentTime
                                        seg.samplePoints.append(ColorFixNormalizedPoint(x: p1.x, y: p1.y))
                                        if seg.samplePoints.count > 5 {
                                            seg.samplePoints = Array(seg.samplePoints.suffix(5))
                                        }
                                        // If user hasn't set a range yet (or end <= start), default to a sensible window around currentTime
                                        if seg.endSec <= seg.startSec && videoDuration > 0 {
                                            seg.startSec = max(0.0, currentTime - 2.0)
                                            seg.endSec = min(videoDuration, currentTime + 2.0)
                                        }
                                        activeSegmentBinding.wrappedValue = seg
                                        displayMode = .after
                                        schedulePreview(immediate: true)
                                    }
                                }
                        )
                    }
                    .padding(6)
                } else {
                    VStack(spacing: 12) {
                        Image(systemName: "video.badge.plus")
                            .font(.system(size: 40))
                            .foregroundStyle(.secondary)
                        Text("拖入任意 MP4 / MOV 视频，或点击右上角「导入视频」")
                            .font(.callout.bold())
                            .foregroundStyle(.white.opacity(0.85))
                        Text("导入后只需停在偏色画面点 1 下想改色的翡翠，选好色卡即可自动改整段视频")
                            .font(.caption)
                            .foregroundStyle(.white.opacity(0.55))
                        Button("选择本地视频…") { pickLocalVideo() }
                            .buttonStyle(.borderedProminent)
                            .tint(.purple)
                    }
                    .padding(24)
                }

                // Subtle loading badge
                if isLoadingFrame || isPreviewing {
                    VStack {
                        HStack {
                            Spacer()
                            HStack(spacing: 5) {
                                ProgressView().controlSize(.mini)
                                Text(isLoadingFrame ? "读取帧…" : "计算预览…")
                                    .font(.caption2)
                                    .foregroundStyle(.white)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(.black.opacity(0.65), in: Capsule())
                            .padding(10)
                        }
                        Spacer()
                    }
                }

                // Bottom hint overlay when video loaded but no sample point yet
                if !videoPath.isEmpty && activeSegment.samplePoints.isEmpty {
                    VStack {
                        Spacer()
                        Label("直接点击画面上需要改色的翡翠位置（点 1 下即可）", systemImage: "hand.tap.fill")
                            .font(.caption.bold())
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(Color.purple.opacity(0.85), in: Capsule())
                            .padding(.bottom, 12)
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
                handleVideoDrop(providers)
            }

            // Timeline Scrubber & Segment Bounds
            timelineControls

            // Segment Strip
            segmentStrip
        }
        .padding(14)
    }

    private var timelineControls: some View {
        VStack(spacing: 6) {
            HStack(spacing: 8) {
                Text(String(format: "%.2fs / %.2fs", currentTime, videoDuration))
                    .font(.caption.monospacedDigit().bold())
                    .frame(width: 112, alignment: .leading)

                HStack(spacing: 4) {
                    stepButton("-1s", delta: -1.0)
                    stepButton("-0.1s", delta: -0.1)
                    stepButton("+0.1s", delta: 0.1)
                    stepButton("+1s", delta: 1.0)
                }

                Spacer()

                Button("设为起点") {
                    var seg = activeSegment
                    seg.startSec = currentTime
                    if seg.endSec < seg.startSec { seg.endSec = min(videoDuration, seg.startSec + 2.0) }
                    activeSegmentBinding.wrappedValue = seg
                }
                .controlSize(.small)
                .buttonStyle(.bordered)
                .disabled(videoDuration <= 0)

                Button("设为终点") {
                    var seg = activeSegment
                    seg.endSec = currentTime
                    if seg.startSec > seg.endSec { seg.startSec = max(0.0, seg.endSec - 2.0) }
                    activeSegmentBinding.wrappedValue = seg
                }
                .controlSize(.small)
                .buttonStyle(.bordered)
                .disabled(videoDuration <= 0)

                Button("全片") {
                    var seg = activeSegment
                    seg.startSec = 0.0
                    seg.endSec = videoDuration
                    activeSegmentBinding.wrappedValue = seg
                }
                .controlSize(.small)
                .buttonStyle(.bordered)
                .disabled(videoDuration <= 0)
            }

            ZStack(alignment: .leading) {
                // Active range visual highlight bar behind slider
                if videoDuration > 0 {
                    GeometryReader { geo in
                        let s = max(0, min(1, activeSegment.startSec / videoDuration))
                        let e = max(s, min(1, activeSegment.endSec / videoDuration))
                        RoundedRectangle(cornerRadius: 3)
                            .fill(Color.purple.opacity(0.28))
                            .frame(width: max(4, (e - s) * geo.size.width), height: 6)
                            .offset(x: s * geo.size.width, y: 7)
                    }
                    .frame(height: 20)
                    .allowsHitTesting(false)
                }

                Slider(
                    value: $currentTime,
                    in: 0 ... max(0.05, videoDuration),
                    onEditingChanged: { editing in
                        if !editing && !videoPath.isEmpty {
                            Task { await seekFrame(to: currentTime) }
                        }
                    }
                )
                .disabled(videoDuration <= 0)
            }

            HStack {
                Text(String(format: "当前片段生效区间：%.2fs ～ %.2fs", activeSegment.startSec, activeSegment.endSec))
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.purple)
                Spacer()
                if maskPixels > 0 {
                    Text("已锁定 \(maskPixels) 像素（占画面 \(String(format: "%.2f", coveragePct))%）")
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(10)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
    }

    private func stepButton(_ label: String, delta: Double) -> some View {
        Button(label) {
            let next = max(0, min(videoDuration, currentTime + delta))
            currentTime = next
            Task { await seekFrame(to: next) }
        }
        .font(.caption2.monospacedDigit())
        .controlSize(.mini)
        .buttonStyle(.bordered)
        .disabled(videoDuration <= 0)
    }

    private var segmentStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(segments.enumerated()), id: \.element.id) { idx, seg in
                    let isSelected = idx == activeSegmentIndex
                    let pName = presetDisplayName(for: seg)
                    HStack(spacing: 5) {
                        Button {
                            activeSegmentIndex = idx
                            if seg.samplePoints.isEmpty == false {
                                currentTime = seg.sampleTimeSec
                                Task { await seekFrame(to: seg.sampleTimeSec) }
                            } else {
                                schedulePreview(immediate: true)
                            }
                        } label: {
                            HStack(spacing: 5) {
                                Circle()
                                    .fill(Color(hexString: presetHex(for: seg)))
                                    .frame(width: 9, height: 9)
                                Text(String(format: "#%d %.1f–%.1fs · %@", idx + 1, seg.startSec, seg.endSec, pName))
                                    .font(.caption2.bold().monospacedDigit())
                            }
                        }
                        .buttonStyle(.plain)

                        if segments.count > 1 {
                            Button {
                                segments.remove(at: idx)
                                activeSegmentIndex = max(0, min(activeSegmentIndex, segments.count - 1))
                                schedulePreview(immediate: true)
                            } label: {
                                Image(systemName: "xmark")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .background(isSelected ? Color.purple.opacity(0.18) : Color(NSColor.controlBackgroundColor), in: Capsule())
                    .overlay(Capsule().stroke(isSelected ? Color.purple : Color.primary.opacity(0.10), lineWidth: 1))
                }

                Button {
                    var newSeg = ColorFixSegmentDraft()
                    newSeg.startSec = currentTime
                    newSeg.endSec = min(videoDuration, currentTime + 3.0)
                    newSeg.sampleTimeSec = currentTime
                    newSeg.targetPreset = activeSegment.targetPreset
                    newSeg.targetHex = activeSegment.targetHex
                    segments.append(newSeg)
                    activeSegmentIndex = segments.count - 1
                    afterImage = beforeImage
                    maskImage = nil
                    maskPixels = 0
                } label: {
                    Label("新增片段", systemImage: "plus")
                        .font(.caption2.bold())
                }
                .controlSize(.small)
                .buttonStyle(.bordered)
                .disabled(videoDuration <= 0)
            }
        }
    }

    // MARK: - Right Inspector

    private var rightInspector: some View {
        VStack(spacing: 0) {
            Picker("右侧面板", selection: $rightTab) {
                Text("调色与渲染").tag(0)
                Text("历史成片 (\(history.count))").tag(1)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .padding(12)

            Divider()

            if rightTab == 0 {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        sourceSampleCard
                        targetColorCard
                        fineTuneCard
                        renderActionCard
                    }
                    .padding(14)
                }
            } else {
                historyListView
            }
        }
    }

    private var sourceSampleCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("1. 源色取样（点选画面）", systemImage: "eyedropper")
                    .font(.subheadline.bold())
                Spacer()
                if !activeSegment.samplePoints.isEmpty {
                    Button("清空取色点") {
                        activeSegmentBinding.wrappedValue.samplePoints = []
                        sampledRGB = []
                        maskPixels = 0
                        afterImage = beforeImage
                        maskImage = nil
                    }
                    .font(.caption2)
                    .buttonStyle(.link)
                }
            }

            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 7)
                    .fill(
                        sampledRGB.count == 3
                            ? Color(red: Double(sampledRGB[0]) / 255.0, green: Double(sampledRGB[1]) / 255.0, blue: Double(sampledRGB[2]) / 255.0)
                            : Color.secondary.opacity(0.2)
                    )
                    .frame(width: 34, height: 34)
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.primary.opacity(0.18), lineWidth: 1))

                VStack(alignment: .leading, spacing: 2) {
                    if activeSegment.samplePoints.isEmpty {
                        Text("尚未取色")
                            .font(.caption.bold())
                        Text("点击左侧画面上的偏色玉石（如晴水手镯），点 1 下即自动锁定色域")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    } else {
                        Text("已标 \(activeSegment.samplePoints.count) 个取色点 · \(String(format: "%.2fs", activeSegment.sampleTimeSec))")
                            .font(.caption.bold())
                        if sampledRGB.count == 3 {
                            Text("源色 RGB(\(sampledRGB[0]), \(sampledRGB[1]), \(sampledRGB[2])) · 选中 \(maskPixels) 像素")
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }

            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("色域容差")
                        .font(.caption)
                    Spacer()
                    Text(String(format: "%.2f", activeSegment.tolerance))
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Slider(
                    value: Binding(
                        get: { activeSegment.tolerance },
                        set: { val in
                            activeSegmentBinding.wrappedValue.tolerance = val
                            schedulePreview()
                        }
                    ),
                    in: 0.45 ... 1.90
                )
            }
        }
        .padding(11)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
    }

    private var targetColorCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("2. 目标翡翠色卡", systemImage: "paintpalette.fill")
                    .font(.subheadline.bold())
                Spacer()
                ColorPicker("自定义", selection: $customColor, supportsOpacity: false)
                    .labelsHidden()
                    .onChange(of: customColor) { newColor in
                        var seg = activeSegment
                        seg.targetPreset = "custom"
                        seg.targetHex = newColor.toHexString()
                        activeSegmentBinding.wrappedValue = seg
                        schedulePreview()
                    }
                Text("自定义")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], spacing: 7) {
                ForEach(presets) { preset in
                    let isSelected = activeSegment.targetPreset == preset.id
                    Button {
                        var seg = activeSegment
                        seg.targetPreset = preset.id
                        seg.targetHex = preset.hex
                        activeSegmentBinding.wrappedValue = seg
                        customColor = preset.swiftColor
                        schedulePreview(immediate: true)
                    } label: {
                        HStack(spacing: 6) {
                            Circle()
                                .fill(preset.swiftColor)
                                .frame(width: 14, height: 14)
                                .overlay(Circle().stroke(Color.white.opacity(0.6), lineWidth: 1))
                            Text(preset.name)
                                .font(.caption2.bold())
                                .lineLimit(1)
                            Spacer(minLength: 0)
                        }
                        .padding(.horizontal, 7)
                        .padding(.vertical, 6)
                        .background(isSelected ? preset.swiftColor.opacity(0.22) : Color(NSColor.windowBackgroundColor), in: RoundedRectangle(cornerRadius: 7))
                        .overlay(RoundedRectangle(cornerRadius: 7).stroke(isSelected ? preset.swiftColor : Color.primary.opacity(0.10), lineWidth: isSelected ? 1.5 : 1))
                    }
                    .buttonStyle(.plain)
                    .help(preset.subtitle)
                }
            }
        }
        .padding(11)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
    }

    private var fineTuneCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("3. 玉石质感微调", systemImage: "slider.horizontal.3")
                .font(.subheadline.bold())

            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("紫/色饱和度")
                        .font(.caption)
                    Spacer()
                    Text(String(format: "%.0f%%", activeSegment.saturation * 100))
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Slider(
                    value: Binding(
                        get: { activeSegment.saturation },
                        set: { val in
                            activeSegmentBinding.wrappedValue.saturation = val
                            schedulePreview()
                        }
                    ),
                    in: 0.40 ... 1.60
                )
            }

            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("明度深浅")
                        .font(.caption)
                    Spacer()
                    Text(String(format: "%+.1f", activeSegment.lightnessShift))
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Slider(
                    value: Binding(
                        get: { activeSegment.lightnessShift },
                        set: { val in
                            activeSegmentBinding.wrappedValue.lightnessShift = val
                            schedulePreview()
                        }
                    ),
                    in: -14.0 ... 14.0
                )
            }

            HStack(spacing: 12) {
                Toggle("保护肤色", isOn: Binding(
                    get: { activeSegment.protectSkin },
                    set: { activeSegmentBinding.wrappedValue.protectSkin = $0; schedulePreview(immediate: true) }
                ))
                Toggle("保护高光", isOn: Binding(
                    get: { activeSegment.protectHighlights },
                    set: { activeSegmentBinding.wrappedValue.protectHighlights = $0; schedulePreview(immediate: true) }
                ))
                Toggle("转场补偿", isOn: Binding(
                    get: { activeSegment.compensateDissolve },
                    set: { activeSegmentBinding.wrappedValue.compensateDissolve = $0 }
                ))
            }
            .toggleStyle(.checkbox)
            .font(.caption2)
        }
        .padding(11)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
    }

    private var renderActionCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            if hasLinkedTask {
                Toggle("渲染完成后同步替换到当前任务成片（保留原片可恢复）", isOn: $applyToTask)
                    .toggleStyle(.checkbox)
                    .font(.caption)
            }

            let validCount = segments.filter { !$0.samplePoints.isEmpty }.count
            Button {
                Task { await renderVideo() }
            } label: {
                HStack(spacing: 8) {
                    if isRendering {
                        ProgressView().controlSize(.small)
                    } else {
                        Image(systemName: "wand.and.stars")
                    }
                    Text(isRendering ? "正在渲染整段视频…" : "渲染修复视频（共 \(validCount) 个片段）")
                        .font(.callout.bold())
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent)
            .tint(.purple)
            .disabled(isRendering || videoPath.isEmpty || validCount == 0)

            if !statusMessage.isEmpty {
                HStack(spacing: 6) {
                    Image(systemName: statusIsError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                        .foregroundStyle(statusIsError ? .red : .green)
                    Text(statusMessage)
                        .font(.caption)
                        .foregroundStyle(statusIsError ? .red : .primary)
                        .textSelection(.enabled)
                }
            }

            if !lastOutputPath.isEmpty && FileManager.default.isReadableFile(atPath: lastOutputPath) {
                VStack(alignment: .leading, spacing: 6) {
                    if !lastRenderMeta.isEmpty {
                        Text(lastRenderMeta)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    HStack(spacing: 8) {
                        Button {
                            NSWorkspace.shared.open(URL(fileURLWithPath: lastOutputPath))
                        } label: {
                            Label("播放成片", systemImage: "play.fill")
                                .font(.caption.bold())
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.indigo)
                        .controlSize(.small)

                        Button {
                            vm.previewVideoPath = lastOutputPath
                            dismiss()
                        } label: {
                            Label("在右侧预览", systemImage: "iphone")
                                .font(.caption)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)

                        Button {
                            vm.revealInFinder(path: lastOutputPath)
                        } label: {
                            Label("访达", systemImage: "folder")
                                .font(.caption)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                    }
                }
                .padding(9)
                .background(Color.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }
        }
        .padding(11)
        .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
    }

    private var historyListView: some View {
        Group {
            if history.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "clock.arrow.circlepath")
                        .font(.title)
                        .foregroundStyle(.secondary)
                    Text("暂无局部改色记录")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(history) { item in
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(URL(fileURLWithPath: item.outputVideo).lastPathComponent)
                                        .font(.caption.bold())
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                    Spacer()
                                    Text(item.targetLabel)
                                        .font(.caption2.bold())
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(Color.purple.opacity(0.15), in: Capsule())
                                        .foregroundStyle(.purple)
                                }
                                Text("\(item.createdAt) · 修了 \(item.modifiedFrames) 帧 · 耗时 \(String(format: "%.1fs", item.elapsedSec))")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                HStack(spacing: 8) {
                                    Button("播放") { NSWorkspace.shared.open(URL(fileURLWithPath: item.outputVideo)) }
                                        .controlSize(.mini).buttonStyle(.bordered)
                                    Button("右侧预览") { vm.previewVideoPath = item.outputVideo; dismiss() }
                                        .controlSize(.mini).buttonStyle(.bordered)
                                    Button("访达") { vm.revealInFinder(path: item.outputVideo) }
                                        .controlSize(.mini).buttonStyle(.bordered)
                                    Spacer()
                                    Button(role: .destructive) {
                                        Task { await deleteHistory(entryId: item.id) }
                                    } label: {
                                        Image(systemName: "trash")
                                    }
                                    .controlSize(.mini).buttonStyle(.borderless)
                                }
                            }
                            .padding(10)
                            .background(Color(NSColor.controlBackgroundColor), in: RoundedRectangle(cornerRadius: 9))
                        }
                    }
                    .padding(12)
                }
            }
        }
    }

    // MARK: - Helpers & Geometry

    private func fittedImageRect(imageSize: NSSize, in container: CGSize) -> CGRect {
        guard imageSize.width > 0, imageSize.height > 0, container.width > 0, container.height > 0 else {
            return CGRect(origin: .zero, size: container)
        }
        let scale = min(container.width / imageSize.width, container.height / imageSize.height)
        let w = imageSize.width * scale
        let h = imageSize.height * scale
        return CGRect(x: (container.width - w) * 0.5, y: (container.height - h) * 0.5, width: w, height: h)
    }

    private func normalizedPoint(_ pt: CGPoint, in rect: CGRect) -> (x: Double, y: Double) {
        let nx = max(0.0, min(1.0, (pt.x - rect.minX) / max(1.0, rect.width)))
        let ny = max(0.0, min(1.0, (pt.y - rect.minY) / max(1.0, rect.height)))
        return (nx, ny)
    }

    private func presetDisplayName(for seg: ColorFixSegmentDraft) -> String {
        if seg.targetPreset == "custom" { return seg.targetHex }
        return presets.first(where: { $0.id == seg.targetPreset })?.name ?? seg.targetPreset
    }

    private func presetHex(for seg: ColorFixSegmentDraft) -> String {
        if seg.targetPreset == "custom" { return seg.targetHex }
        return presets.first(where: { $0.id == seg.targetPreset })?.hex ?? "#B27FD6"
    }

    private func decodeBase64Image(_ b64: String?) -> NSImage? {
        guard let b64, let data = Data(base64Encoded: b64) else { return nil }
        return NSImage(data: data)
    }

    private func pickLocalVideo() {
        let panel = NSOpenPanel()
        panel.title = "选择需要局部改色的本地视频"
        panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        if panel.runModal() == .OK, let url = panel.url {
            Task { await loadVideo(path: url.path) }
        }
    }

    private func handleVideoDrop(_ providers: [NSItemProvider]) -> Bool {
        guard let provider = providers.first(where: { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }) else {
            return false
        }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            let url: URL?
            if let data = item as? Data {
                url = URL(dataRepresentation: data, relativeTo: nil)
            } else if let direct = item as? URL {
                url = direct
            } else {
                url = nil
            }
            guard let fileURL = url else { return }
            let ext = fileURL.pathExtension.lowercased()
            guard ["mp4", "mov", "m4v", "mkv"].contains(ext) else { return }
            Task { @MainActor in
                await loadVideo(path: fileURL.path)
            }
        }
        return true
    }

    // MARK: - API Calls

    private func loadBootstrap() async {
        do {
            let obj = try await vm.apiRequest(method: "GET", path: "/api/v1/studio/color-fix/bootstrap", timeout: 20)
            if let rawPresets = obj["presets"] as? [[String: Any]] {
                let parsed = rawPresets.compactMap { p -> ColorFixPresetOption? in
                    guard let id = p["id"] as? String, let name = p["name"] as? String, let hex = p["hex"] as? String else { return nil }
                    return ColorFixPresetOption(id: id, name: name, subtitle: p["subtitle"] as? String ?? "", hex: hex)
                }
                if !parsed.isEmpty { presets = parsed }
            }
            if let rawHist = obj["history"] as? [[String: Any]] {
                history = parseHistory(rawHist)
            }
        } catch {
            // Keep default local presets silently if bootstrap fails before server ready
        }
    }

    private func parseHistory(_ raw: [[String: Any]]) -> [ColorFixHistoryItem] {
        raw.compactMap { item in
            guard let id = item["id"] as? String,
                  let out = item["output_video"] as? String else { return nil }
            return ColorFixHistoryItem(
                id: id,
                createdAt: item["created_at"] as? String ?? "",
                sourceVideo: item["source_video"] as? String ?? "",
                outputVideo: out,
                durationSec: (item["duration_sec"] as? NSNumber)?.doubleValue ?? 0,
                modifiedFrames: (item["modified_frames"] as? NSNumber)?.intValue ?? 0,
                segmentCount: (item["segment_count"] as? NSNumber)?.intValue ?? 1,
                targetLabel: item["target_label"] as? String ?? "",
                elapsedSec: (item["elapsed_sec"] as? NSNumber)?.doubleValue ?? 0
            )
        }
    }

    private func loadVideo(path: String) async {
        isLoadingFrame = true
        statusMessage = ""
        statusIsError = false
        lastOutputPath = ""
        defer { isLoadingFrame = false }

        do {
            let obj = try await vm.apiRequest(
                method: "POST",
                path: "/api/v1/studio/color-fix/probe",
                body: ["video_path": path],
                timeout: 30
            )
            videoPath = path
            videoWidth = (obj["width"] as? NSNumber)?.intValue ?? 480
            videoHeight = (obj["height"] as? NSNumber)?.intValue ?? 854
            videoDuration = (obj["duration"] as? NSNumber)?.doubleValue ?? 0
            videoFps = (obj["fps"] as? NSNumber)?.doubleValue ?? 24.0
            currentTime = (obj["time_sec"] as? NSNumber)?.doubleValue ?? 0
            beforeImage = decodeBase64Image(obj["frame_png_b64"] as? String)
            afterImage = beforeImage
            maskImage = nil
            sampledRGB = []
            maskPixels = 0
            coveragePct = 0
            var initialSeg = ColorFixSegmentDraft()
            initialSeg.startSec = 0.0
            initialSeg.endSec = videoDuration
            initialSeg.sampleTimeSec = currentTime
            segments = [initialSeg]
            activeSegmentIndex = 0
        } catch {
            statusIsError = true
            statusMessage = "导入视频失败：\(error.localizedDescription)"
        }
    }

    private func seekFrame(to sec: Double) async {
        guard !videoPath.isEmpty else { return }
        if !activeSegment.samplePoints.isEmpty {
            await runPreview(at: sec)
            return
        }
        isLoadingFrame = true
        defer { isLoadingFrame = false }
        do {
            let obj = try await vm.apiRequest(
                method: "POST",
                path: "/api/v1/studio/color-fix/frame",
                body: ["video_path": videoPath, "time_sec": sec],
                timeout: 20
            )
            beforeImage = decodeBase64Image(obj["frame_png_b64"] as? String)
            afterImage = beforeImage
            maskImage = nil
        } catch {
            statusIsError = true
            statusMessage = "读取画面帧失败：\(error.localizedDescription)"
        }
    }

    private func schedulePreview(immediate: Bool = false) {
        previewDebounceTask?.cancel()
        let timeSnapshot = currentTime
        previewDebounceTask = Task {
            if !immediate {
                try? await Task.sleep(nanoseconds: 140_000_000)
                if Task.isCancelled { return }
            }
            await runPreview(at: timeSnapshot)
        }
    }

    private func runPreview(at sec: Double) async {
        guard !videoPath.isEmpty, !activeSegment.samplePoints.isEmpty else { return }
        isPreviewing = true
        defer { isPreviewing = false }
        do {
            let obj = try await vm.apiRequest(
                method: "POST",
                path: "/api/v1/studio/color-fix/preview",
                body: [
                    "video_path": videoPath,
                    "time_sec": sec,
                    "segment": activeSegment.toPayload(),
                ],
                timeout: 30
            )
            beforeImage = decodeBase64Image(obj["before_png_b64"] as? String) ?? beforeImage
            afterImage = decodeBase64Image(obj["after_png_b64"] as? String) ?? beforeImage
            maskImage = decodeBase64Image(obj["mask_png_b64"] as? String)
            if let rgb = obj["sampled_rgb"] as? [NSNumber] {
                sampledRGB = rgb.map(\.intValue)
            }
            maskPixels = (obj["mask_pixels"] as? NSNumber)?.intValue ?? 0
            coveragePct = (obj["coverage_pct"] as? NSNumber)?.doubleValue ?? 0
            statusIsError = false
        } catch {
            statusIsError = true
            statusMessage = "预览更新失败：\(error.localizedDescription)"
        }
    }

    private func renderVideo() async {
        guard !videoPath.isEmpty else { return }
        let activePayloads = segments.filter { !$0.samplePoints.isEmpty }.map { $0.toPayload() }
        guard !activePayloads.isEmpty else { return }

        isRendering = true
        statusMessage = ""
        statusIsError = false
        defer { isRendering = false }

        var body: [String: Any] = [
            "video_path": videoPath,
            "segments": activePayloads,
            "apply_to_task": hasLinkedTask && applyToTask,
        ]
        if hasLinkedTask {
            body["run_id"] = vm.colorFixRunId
            body["job_id"] = vm.colorFixJobId
            if !vm.colorFixExpectedOutputPath.isEmpty {
                body["expected_output_path"] = vm.colorFixExpectedOutputPath
            }
        }

        do {
            let obj = try await vm.apiRequest(
                method: "POST",
                path: "/api/v1/studio/color-fix/render",
                body: body,
                timeout: 300
            )
            let outPath = obj["output_path"] as? String ?? ""
            let modified = (obj["modified_frames"] as? NSNumber)?.intValue ?? 0
            let elapsed = (obj["elapsed_sec"] as? NSNumber)?.doubleValue ?? 0
            lastOutputPath = outPath
            lastRenderMeta = "已处理 \(modified) 帧 · 耗时 \(String(format: "%.1f", elapsed)) 秒 · 原音轨无损保留"
            statusIsError = false
            statusMessage = (hasLinkedTask && applyToTask) ? "渲染完成，并已更新到当前任务成片！" : "局部改色渲染完成！"
            if let rawHist = obj["history"] as? [[String: Any]] {
                history = parseHistory(rawHist)
            }
            if hasLinkedTask && applyToTask, let rawBatch = obj["batch"] {
                vm.applyExternalBatchUpdate(rawBatch, updatedOutputPath: outPath)
            }
        } catch {
            statusIsError = true
            statusMessage = "渲染失败：\(error.localizedDescription)"
        }
    }

    private func deleteHistory(entryId: String) async {
        do {
            let obj = try await vm.apiRequest(
                method: "DELETE",
                path: "/api/v1/studio/color-fix/history/\(entryId)",
                timeout: 20
            )
            if let rawHist = obj["history"] as? [[String: Any]] {
                history = parseHistory(rawHist)
            }
        } catch {
            statusIsError = true
            statusMessage = "删除历史记录失败：\(error.localizedDescription)"
        }
    }
}
