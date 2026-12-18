import AppKit
import CryptoKit
import SwiftUI
import UniformTypeIdentifiers

struct TaskDecorationPanel: View {
    @ObservedObject var library: TaskMaterialLibrary
    @ObservedObject var playhead: EditPlayhead
    let start: Double
    let end: Double
    let stickers: Bool

    @State private var text = ""
    @State private var palette = StickerPalette.jade
    @State private var loading: Task<Void, Never>?
    @State private var error = ""

    private static let labels: [StickerArt] = [
        .label("今日上新", .jade), .label("限时优惠", .red), .label("进店试戴", .gold),
        .label("实物实拍", .gold), .label("私信咨询", .jade), .label("点击关注", .red)
    ]
    private static let marks: [StickerArt] = [.arrow, .ring, .focus, .sparkles]
    private static let effects = [
        ("mono", "黑白", "circle.lefthalf.filled"), ("warm", "暖色", "sun.max"),
        ("cool", "冷色", "snowflake"), ("blur", "柔焦", "drop"),
        ("vignette", "暗角", "circle.dotted")
    ]

    private var custom: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var hasRange: Bool { start >= 0 && end > start }
    private var target: Range<Double>? {
        let duration = playhead.duration
        let time = hasRange ? start : playhead.position
        guard time.isFinite, duration.isFinite, time >= 0 else { return nil }
        let stop = min(duration, hasRange ? end : time + 3)
        // At the very end, add() would append the image to the main movie.
        guard stop - time >= 0.05 else { return nil }
        return time..<stop
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text(stickers ? "贴纸" : "画面特效").font(.headline)
                if loading != nil { ProgressView().controlSize(.small) }
                Spacer()
                if stickers {
                    Button(action: importPNG) { Label("导入 PNG", systemImage: "plus") }
                        .disabled(target == nil || loading != nil)
                }
            }
            Group {
                if stickers {
                    HStack(spacing: 6) {
                        TextField("自定义文字", text: $text)
                            .textFieldStyle(.roundedBorder)
                            .onSubmit { addText() }
                        Picker("配色", selection: $palette) {
                            ForEach(StickerPalette.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                        }.labelsHidden().fixedSize()
                        Button("添加", action: addText)
                            .disabled(custom.isEmpty || custom.count > 12)
                    }
                    if custom.count > 12 {
                        Text("文字贴纸最多 12 个字").font(.caption).foregroundStyle(.orange)
                    }
                    grid(Self.labels, columns: 3, height: 44)
                    grid(Self.marks, columns: 4, height: 52)
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 58), spacing: 6)], spacing: 6) {
                        ForEach(Self.effects, id: \.0) { id, name, symbol in
                            Button {
                                guard let range = target else { return }
                                let previous = library.selectedID
                                library.addEffect(id: id, title: name, at: range.lowerBound,
                                                  length: range.upperBound - range.lowerBound,
                                                  duration: playhead.duration)
                                guard library.selectedID != previous else {
                                    error = library.message
                                    return
                                }
                                error = ""
                                if !range.contains(playhead.position) { playhead.seek.send(range.lowerBound) }
                            } label: {
                                VStack(spacing: 5) {
                                    Image(systemName: symbol).font(.title2).foregroundStyle(.teal)
                                    Text(name)
                                }.frame(maxWidth: .infinity, minHeight: 56)
                            }
                        }
                    }
                }
            }
            .disabled(target == nil || loading != nil)
            if let range = target {
                Text(String(format: "%@  ·  %.2f – %.2f 秒", hasRange ? "添加到选区" : "从播放头添加",
                            range.lowerBound, range.upperBound))
                    .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            } else {
                Text(playhead.duration > 0 ? "请将播放头移到片内，或选取至少 0.05 秒。" : "正在读取视频时长…")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if !error.isEmpty { Text(error).font(.caption).foregroundStyle(.red) }
        }
        .controlSize(.small)
        .onDisappear { loading?.cancel(); loading = nil }
    }

    private func grid(_ art: [StickerArt], columns: Int, height: CGFloat) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: columns), spacing: 6) {
            ForEach(art, id: \.name) { item in
                Button { add { try item.save() } } label: {
                    Image(nsImage: item.image).resizable().scaledToFit().padding(4)
                        .frame(maxWidth: .infinity).frame(height: height)
                        .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 7))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("添加\(item.name)")
                .help(item.name)
            }
        }
    }

    private func addText() {
        guard !custom.isEmpty, custom.count <= 12 else { return }
        let art = StickerArt.label(custom, palette)
        add { try art.save() }
    }

    private func importPNG() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.png]
        panel.canChooseDirectories = false
        panel.prompt = "添加贴纸"
        if panel.runModal() == .OK, let url = panel.url { add { url } }
    }

    private func add(_ file: () throws -> URL) {
        guard loading == nil, let range = target else { return }
        let source = playhead.source
        let duration = playhead.duration
        error = ""
        do {
            let url = try file().standardizedFileURL
            loading = Task { @MainActor in
                defer { if !Task.isCancelled { loading = nil } }
                do {
                    let item: TaskMaterial
                    if let existing = library.items.first(where: { $0.url == url }) { item = existing }
                    else { item = try await TaskMaterial.load(url) }
                    guard !Task.isCancelled, source == playhead.source, item.isImage else { return }
                    let previous = library.selectedID
                    library.add(item, at: range.lowerBound, duration: duration)
                    guard var clip = library.selected, clip.id != previous, clip.item.id == item.id else {
                        error = library.message
                        return
                    }
                    clip.length = range.upperBound - range.lowerBound
                    clip.scale = 0.25
                    library.update(clip, duration: duration)
                    if !library.items.contains(where: { $0.url == url }) { library.items.append(item) }
                    if !range.contains(playhead.position) { playhead.seek.send(range.lowerBound) }
                } catch {
                    if !Task.isCancelled { self.error = "无法读取贴纸。请检查 PNG 文件。" }
                }
            }
        } catch { self.error = "无法保存贴纸。\(error.localizedDescription)" }
    }
}

private enum StickerPalette: String, CaseIterable {
    case jade = "松绿", red = "朱红", gold = "米金"

    var background: NSColor {
        switch self {
        case .jade: return NSColor(srgbRed: 0.02, green: 0.24, blue: 0.22, alpha: 1)
        case .red: return NSColor(srgbRed: 0.82, green: 0.15, blue: 0.12, alpha: 1)
        case .gold: return NSColor(srgbRed: 1, green: 0.93, blue: 0.74, alpha: 1)
        }
    }
}

private struct StickerArt {
    let name: String
    let image: NSImage

    private init(_ name: String, height: CGFloat = 600, draw: @escaping (NSRect) -> Void) {
        self.name = name
        image = NSImage(size: CGSize(width: 600, height: height), flipped: false) { bounds in
            draw(bounds)
            return true
        }
    }

    static func label(_ title: String, _ style: StickerPalette) -> Self {
        let height: CGFloat = title.count > 7 ? 120 : 200
        return Self(title, height: height) { bounds in
            let radius = style == .red ? height / 2 : height / 6
            let ink: NSColor = style == .gold ? StickerPalette.jade.background : .white
            style.background.setFill()
            NSBezierPath(roundedRect: bounds.insetBy(dx: 6, dy: 6), xRadius: radius, yRadius: radius).fill()
            let border = NSBezierPath(roundedRect: bounds.insetBy(dx: 16, dy: 16),
                                      xRadius: radius - 10, yRadius: radius - 10)
            border.lineWidth = 4
            ink.withAlphaComponent(0.75).setStroke()
            border.stroke()
            let string = title as NSString
            var attributes: [NSAttributedString.Key: Any] = [.foregroundColor: ink, .font: NSFont.systemFont(ofSize: 100, weight: .bold)]
            let measured = string.size(withAttributes: attributes)
            let factor = min(486 / max(1, measured.width), (height - 48) / max(1, measured.height))
            attributes[.font] = NSFont.systemFont(ofSize: 100 * factor, weight: .bold)
            let size = string.size(withAttributes: attributes)
            string.draw(at: CGPoint(x: bounds.midX - size.width / 2, y: bounds.midY - size.height / 2),
                        withAttributes: attributes)
        }
    }

    private static func outlined(_ path: NSBezierPath) {
        path.lineJoinStyle = .round
        path.lineCapStyle = .round
        path.lineWidth = 53
        NSColor.white.setStroke()
        path.stroke()
        path.lineWidth = 32
        StickerPalette.red.background.setStroke()
        path.stroke()
    }

    static let arrow = Self("指引箭头") { _ in
        let path = NSBezierPath()
        path.move(to: .init(x: 50, y: 105))
        path.curve(to: .init(x: 530, y: 528), controlPoint1: .init(x: 330, y: 80),
                   controlPoint2: .init(x: 302, y: 425))
        path.move(to: .init(x: 342, y: 545))
        path.line(to: .init(x: 532, y: 532))
        path.line(to: .init(x: 490, y: 343))
        outlined(path)
    }

    static let ring = Self("重点圈选") { bounds in
        outlined(NSBezierPath(ovalIn: bounds.insetBy(dx: 44, dy: 44)))
    }

    static let focus = Self("取景框") { _ in
        let path = NSBezierPath()
        for x: CGFloat in [45, 555] {
            for y: CGFloat in [45, 555] {
                path.move(to: .init(x: x, y: y == 45 ? 180 : 420))
                path.line(to: .init(x: x, y: y))
                path.line(to: .init(x: x == 45 ? 180 : 420, y: y))
            }
        }
        outlined(path)
    }

    static let sparkles = Self("星芒") { _ in
        for (x, y, r): (CGFloat, CGFloat, CGFloat) in [(224, 242, 204), (457, 446, 126), (490, 130, 66)] {
            let star = NSBezierPath()
            func inward(_ point: CGPoint) -> CGPoint {
                CGPoint(x: x + 0.26 * (point.x - x), y: y + 0.26 * (point.y - y))
            }
            star.move(to: .init(x: x, y: y + r))
            for point in [CGPoint(x: x + r, y: y), .init(x: x, y: y - r),
                          .init(x: x - r, y: y), .init(x: x, y: y + r)] {
                star.curve(to: point, controlPoint1: inward(star.currentPoint), controlPoint2: inward(point))
            }
            star.close()
            star.lineJoinStyle = .round
            star.lineWidth = 20
            NSColor.white.setStroke()
            star.stroke()
            NSColor(srgbRed: 1, green: 0.72, blue: 0.10, alpha: 1).setFill()
            star.fill()
        }
    }

    func save() throws -> URL {
        guard let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(image.size.width),
            pixelsHigh: Int(image.size.height), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
            isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
              let context = NSGraphicsContext(bitmapImageRep: bitmap) else { throw CocoaError(.fileWriteUnknown) }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = context
        let bounds = NSRect(origin: .zero, size: image.size)
        context.cgContext.clear(bounds)
        image.draw(in: bounds)
        NSGraphicsContext.restoreGraphicsState()
        guard let data = bitmap.representation(using: .png, properties: [:]) else { throw CocoaError(.fileWriteUnknown) }
        let directory = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                     appropriateFor: nil, create: true)
            .appendingPathComponent("FVideo/Stickers", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let digest = SHA256.hash(data: data).prefix(12).map { String(format: "%02x", $0) }.joined()
        let title = name.filter { $0.isLetter || $0.isNumber }
        let prefix = title.isEmpty || title.utf8.count > 80 ? "贴纸" : title
        let url = directory.appendingPathComponent("\(prefix)_\(digest).png")
        if !FileManager.default.fileExists(atPath: url.path) { try data.write(to: url, options: .atomic) }
        return url
    }
}
