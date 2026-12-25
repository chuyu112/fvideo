import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Gestures live inside the fitted video, so the letterbox never enters FFmpeg coordinates.
enum SubtitleSelection {
    static func fit(_ image: CGSize, in bounds: CGSize) -> CGSize {
        guard image.width > 0, image.height > 0, bounds.width > 0, bounds.height > 0 else { return .zero }
        let scale = min(bounds.width / image.width, bounds.height / image.height)
        return CGSize(width: image.width * scale, height: image.height * scale)
    }

    static func region(from start: CGPoint, to end: CGPoint, in size: CGSize) -> CGRect? {
        guard size.width > 0, size.height > 0 else { return nil }
        func point(_ p: CGPoint) -> CGPoint {
            CGPoint(x: min(1, max(0, p.x / size.width)), y: min(1, max(0, p.y / size.height)))
        }
        let a = point(start), b = point(end)
        let rect = CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y))
        return rect.isEmpty ? nil : rect
    }

    static func isLargeEnough(_ rect: CGRect, pixels: CGSize) -> Bool {
        rect.width * pixels.width >= 8 && rect.height * pixels.height >= 8
    }
}

private struct SubtitleRemovalCanvas: View {
    let image: NSImage
    let region: CGRect?
    var select: ((CGRect) -> Void)?
    @GestureState private var drawing: CGRect?

    var body: some View {
        GeometryReader { geometry in
            let size = SubtitleSelection.fit(image.size, in: geometry.size)
            Image(nsImage: image)
                .resizable()
                .frame(width: size.width, height: size.height)
                .overlay(alignment: .topLeading) {
                    if let region {
                        let box = drawing ?? region
                        Rectangle()
                            .strokeBorder(Color.cyan, lineWidth: 2)
                            .background(Color.cyan.opacity(0.08))
                            .shadow(color: .black.opacity(0.65), radius: 1)
                            .frame(width: box.width * size.width, height: box.height * size.height)
                            .offset(x: box.minX * size.width, y: box.minY * size.height)
                            .allowsHitTesting(false)
                    }
                }
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 2)
                    .updating($drawing) { drag, rect, _ in
                        rect = SubtitleSelection.region(from: drag.startLocation, to: drag.location, in: size)
                    }
                    .onEnded { drag in
                        if let rect = SubtitleSelection.region(from: drag.startLocation, to: drag.location, in: size) {
                            select?(rect)
                        }
                    }, including: select == nil ? .none : .all)
                .position(x: geometry.size.width / 2, y: geometry.size.height / 2)
        }
    }
}

struct SubtitleRemovalView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var source: SubtitleRemovalSource
    @State private var settings = SubtitleRemovalSettings()
    @State private var position = 1.0
    @State private var revision = 0
    @State private var frame: SubtitleRemovalFrame?
    @State private var loadedPosition: Double?
    @State private var result: NSImage?
    @State private var ready: Preview?
    @State private var failure: String?
    @State private var smallRegion = false
    @State private var exporting = false
    @State private var applied = false
    @State private var lastExportApplied = false
    @State private var output: String?

    private struct Preview: Equatable {
        let revision: Int
        let position: Double
        let settings: SubtitleRemovalSettings
    }

    private var request: Preview { Preview(revision: revision, position: position, settings: settings) }
    private var soft: Bool { settings.mode == "soft" }
    private var canExport: Bool { ready == request && result != nil && !exporting && (soft || !smallRegion) }
    private var duration: Double { frame?.duration ?? 0 }
    private var maxTime: Double { max(0.001, duration - 0.05) }
    private var description: String {
        switch settings.mode {
        case "soft": return "仅移除独立字幕轨，音视频直接复制。画面内的文字会保留。"
        case "blur": return "只模糊选区。选区会作用于整段视频。"
        case "delogo": return "用周围画面填补选区。尽量贴近文字，留少量干净边缘。"
        default: return "逐帧查找框内白字并修补。请框住描边和阴影，尽量避开白色物品。"
        }
    }

    init(vm: AppViewModel, source: SubtitleRemovalSource) {
        self.vm = vm
        _source = State(initialValue: source)
    }

    var body: some View {
        VStack(spacing: 14) {
            header
            Divider()
            if source.path.isEmpty {
                VStack(spacing: 16) {
                    Image(systemName: "film").font(.system(size: 40)).foregroundStyle(.secondary)
                    Text("选择一条需要去字幕的视频").font(.headline)
                    Button("选择本地视频…", action: pickVideo).buttonStyle(.borderedProminent)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                options
                HStack(spacing: 16) {
                    canvas(original: true)
                    canvas(original: false)
                }
                timeline
                Divider()
                footer
            }
        }
        .padding(20)
        .frame(minWidth: 880, idealWidth: 980, maxWidth: 1300,
               minHeight: 575, idealHeight: 665, maxHeight: 920)
        .interactiveDismissDisabled(exporting)
        .task(id: request) { [request] in await preview(request) }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Label("FFmpeg 去字幕", systemImage: "captions.bubble")
                .font(.title3.bold()).fixedSize()
            if !source.path.isEmpty {
                Text(URL(fileURLWithPath: source.path).lastPathComponent)
                    .font(.callout).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle).help(source.path)
            }
            Spacer()
            if source.usesOriginal {
                Button("显示无字幕原片") {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: source.path)])
                }.disabled(exporting)
            }
            if !source.path.isEmpty {
                Button("选择本地视频…", action: pickVideo).disabled(exporting)
            }
            Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction).disabled(exporting)
        }
    }

    private var options: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 12) {
                Picker("方式", selection: $settings.mode) {
                    Text("白字修补").tag("white")
                    Text("区域修补").tag("delogo")
                    Text("局部模糊").tag("blur")
                    if frame?.hasSubtitles == true { Text("仅移除字幕轨").tag("soft") }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(maxWidth: frame?.hasSubtitles == true ? 445 : 345)
                if settings.mode == "blur" {
                    Text("强度 \(settings.strength)").monospacedDigit()
                    Slider(value: Binding(get: { Double(settings.strength) },
                                          set: { settings.strength = Int($0.rounded()) }), in: 3...25, step: 1)
                        .frame(maxWidth: 145).accessibilityLabel("模糊强度")
                }
                Spacer()
                if !soft {
                    Button("重置选区") {
                        settings.rect = SubtitleRemovalSettings().rect
                        smallRegion = false
                    }
                }
            }
            Text(description)
                .font(.callout)
            if source.usesOriginal {
                Text("已使用无字幕原片，FVideo 添加的字幕已排除。仅在原片仍有文字时框选修补。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .disabled(exporting || frame == nil)
    }

    private func canvas(original: Bool) -> some View {
        let image = original ? (loadedPosition == position ? frame?.image : nil) : (ready == request ? result : nil)
        let select = original && !soft
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(original ? "原画面" : "处理效果").font(.headline)
                if select {
                    Text("拖动框选字幕，可向任意方向重画").font(.caption).foregroundStyle(.secondary)
                } else if !original {
                    Text(soft ? "关闭独立字幕轨" : "硬字幕遮挡的细节只能近似还原")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            ZStack {
                Color.black.opacity(0.93)
                if let image {
                    SubtitleRemovalCanvas(image: image, region: select ? settings.rect : nil,
                                          select: select ? chooseRegion : nil)
                        .disabled(exporting)
                } else if failure == nil {
                    ProgressView().controlSize(.small).colorScheme(.dark)
                } else {
                    Text("暂无画面").foregroundStyle(.white.opacity(0.7))
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var timeline: some View {
        HStack(spacing: 10) {
            Button { position = max(0, position - 0.5) } label: {
                Image(systemName: "gobackward")
            }.help("后退半秒")
            Slider(value: Binding(get: { min(maxTime, position) }, set: { position = $0 }), in: 0...maxTime)
                .accessibilityLabel("预览时间")
            Button { position = min(maxTime, position + 0.5) } label: {
                Image(systemName: "goforward")
            }.help("前进半秒")
            Text(String(format: "%.2f / %.2f 秒", min(position, maxTime), duration))
                .font(.caption.monospacedDigit())
        }
        .disabled(exporting || duration <= 0)
    }

    private var footer: some View {
        HStack(spacing: 10) {
            if exporting {
                ProgressView().controlSize(.small)
                Text("正在本机处理整段视频…")
            } else if smallRegion && !soft {
                Text("选区太小，请重新框选至少 8 × 8 像素。").foregroundStyle(.orange)
            } else if let failure {
                Text(failure).foregroundStyle(.red).lineLimit(2).help(failure)
                Button("重试预览") { revision += 1; loadedPosition = nil }
            } else if let output {
                Text(lastExportApplied ? "已应用到任务" : "已另存副本").foregroundStyle(.green)
                Button("播放") { dismiss(); vm.playPreviewVideo(path: output) }
                Button("在 Finder 中显示") { vm.revealInFinder(path: output) }
            } else {
                Text("本地处理 · 不消耗积分 · 保留原文件").foregroundStyle(.secondary)
            }
            Spacer()
            if source.canApply && !applied {
                Button("应用到任务") { export(apply: true) }
                    .help("保存为剪辑版本并更新这条任务的播放文件，保留原片")
                    .disabled(!canExport)
            }
            Button("另存去字幕副本") { export(apply: false) }
                .buttonStyle(.borderedProminent)
                .disabled(!canExport)
        }
        .font(.callout)
    }

    private func pickVideo() {
        let panel = NSOpenPanel()
        panel.title = "选择需要去字幕的视频"
        panel.allowedContentTypes = ["mp4", "mov", "m4v", "mkv", "webm", "avi", "ts", "mpg", "mpeg"]
            .compactMap { UTType(filenameExtension: $0) }
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        source = .local(path: url.path)
        revision += 1
        frame = nil
        loadedPosition = nil
        settings = SubtitleRemovalSettings()
        position = 1
        output = nil
        failure = nil
        applied = false
        smallRegion = false
    }

    private func chooseRegion(_ rect: CGRect) {
        guard let image = frame?.image, !exporting else { return }
        let rep = image.representations.first
        let pixels = CGSize(width: CGFloat(rep?.pixelsWide ?? 0), height: CGFloat(rep?.pixelsHigh ?? 0))
        smallRegion = !SubtitleSelection.isLargeEnough(rect, pixels: pixels)
        guard !smallRegion else { return }
        settings.rect = rect
    }

    @MainActor private func preview(_ key: Preview) async {
        guard !source.path.isEmpty, key == request else { return }
        failure = nil
        output = nil
        ready = nil
        do {
            if frame != nil { try await Task.sleep(nanoseconds: 210_000_000) }
            let original: SubtitleRemovalFrame
            if loadedPosition == key.position, let frame {
                original = frame
            } else {
                original = try await vm.subtitleFrame(source: source, settings: nil, seconds: key.position)
                guard !Task.isCancelled, key == request else { return }
                let first = frame == nil
                frame = original
                loadedPosition = key.position
                if first && original.hasSubtitles {
                    settings.mode = "soft"
                    return
                }
            }
            let image: NSImage
            if key.settings.mode == "soft" {
                image = original.image
            } else {
                image = try await vm.subtitleFrame(source: source, settings: key.settings, seconds: original.seconds).image
            }
            guard !Task.isCancelled, key == request else { return }
            result = image
            ready = key
        } catch {
            guard !Task.isCancelled, key == request else { return }
            failure = error.localizedDescription
        }
    }

    private func export(apply: Bool) {
        guard canExport, !apply || (source.canApply && !applied) else { return }
        exporting = true
        failure = nil
        output = nil
        Task { @MainActor in
            defer { exporting = false }
            do {
                output = try await vm.exportSubtitleRemoval(source: source, settings: settings, apply: apply)
                lastExportApplied = apply
                if apply { applied = true }
            } catch {
                failure = error.localizedDescription
            }
        }
    }
}
