import AVFoundation
import Combine
import ImageIO
import SwiftUI
import UniformTypeIdentifiers

struct TaskMaterial: Identifiable {
    let id = UUID()
    let url: URL
    let kind: String
    let duration: Double
    let thumbnail: NSImage?
    let peaks: [CGFloat]
    let hasAudio: Bool

    var effect: String? = nil
    var isEffect: Bool { kind == "effect" }
    var name: String { url.lastPathComponent }
    var isAudio: Bool { kind == "audio" }
    var isImage: Bool { kind == "image" }

    static func load(_ url: URL) async throws -> TaskMaterial {
        guard url.isFileURL, FileManager.default.isReadableFile(atPath: url.path) else {
            throw URLError(.fileDoesNotExist)
        }
        let type = try url.resourceValues(forKeys: [.contentTypeKey]).contentType
        if type?.conforms(to: .image) == true {
            let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                            kCGImageSourceCreateThumbnailWithTransform: true,
                                            kCGImageSourceThumbnailMaxPixelSize: 320]
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
            else { throw URLError(.cannotDecodeContentData) }
            return TaskMaterial(url: url, kind: "image", duration: 0,
                                thumbnail: NSImage(cgImage: image, size: .zero), peaks: [], hasAudio: false)
        }
        let asset = AVURLAsset(url: url)
        let seconds = try await asset.load(.duration).seconds
        guard seconds.isFinite, seconds >= 0.05 else { throw URLError(.cannotDecodeContentData) }
        let audio = try await !asset.loadTracks(withMediaType: .audio).isEmpty
        if try await !asset.loadTracks(withMediaType: .video).isEmpty {
            let generator = AVAssetImageGenerator(asset: asset)
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: 320, height: 320)
            let frame = try await generator.image(at: CMTime(seconds: min(0.3, seconds/2), preferredTimescale: 600))
            return TaskMaterial(url: url, kind: "video", duration: seconds,
                                thumbnail: NSImage(cgImage: frame.image, size: .zero), peaks: [], hasAudio: audio)
        }
        guard audio else { throw URLError(.cannotDecodeContentData) }
        let samples = await FilmstripMedia.peaks(url, duration: seconds)
        guard !samples.isEmpty else { throw URLError(.cannotDecodeContentData) }
        return TaskMaterial(url: url, kind: "audio", duration: seconds, thumbnail: nil, peaks: samples, hasAudio: true)
    }
}

struct MaterialClip: Identifiable {
    let id = UUID()
    let item: TaskMaterial
    var mode: String
    var start: Double
    var length: Double
    var inPoint = 0.0
    var gain = 0.0
    var scale = 1.0
    var sound = false
    var x = 0.0
    var y = 0.0

    var label: String { mode == "insert" ? "插入顺延" : mode == "mix" ? "混音" : "叠加" }
    var params: [String: Any] {
        var result: [String: Any] = ["material_path": item.isEffect ? "" : item.url.path, "material_kind": item.kind, "material_mode": mode,
         "start_sec": start, "material_duration": length, "material_in_sec": inPoint,
         "material_gain_db": gain, "material_sound": sound && item.hasAudio,
         "material_scale": item.isAudio ? 1.0 : scale]
        if let effect = item.effect { result["material_effect"] = effect }
        if item.isImage && mode == "cover" {
            result["material_x"] = x
            result["material_y"] = y
        }
        return result
    }

    mutating func constrain(to duration: Double) {
        let minimum = min(0.05, duration)
        inPoint = item.isImage || item.isEffect ? 0 : max(0, min(inPoint, item.duration - minimum))
        let available = item.isImage ? 3600 : item.duration - inPoint
        let limit = mode == "insert" ? 3600 : duration
        length = max(minimum, min(length, available, limit))
        start = min(max(0, start), mode == "insert" ? duration : duration - length)
    }
}

@MainActor
final class TaskMaterialLibrary: ObservableObject {
    let mainInsert = PassthroughSubject<[MaterialClip], Never>()
    @Published var items: [TaskMaterial] = []
    @Published var clips: [MaterialClip] = []
    @Published var muteOriginal = false
    @Published var selectedID: UUID?
    @Published private(set) var importing = false
    @Published private(set) var message = ""
    private var importTask: Task<Void, Never>?

    var selected: MaterialClip? { clips.first { $0.id == selectedID } }

    func reset() {
        importTask?.cancel()
        importTask = nil
        importing = false
        message = ""
        items = []
        clips = []
        selectedID = nil
        muteOriginal = false
    }

    func importFiles() {
        guard !importing else { return }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.movie, .video, .audio, .image]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        panel.prompt = "导入素材"
        if panel.runModal() == .OK { importFiles(panel.urls) }
    }

    func importFiles(_ urls: [URL], at time: Double? = nil, duration: Double = 0, inserting: Bool = false) {
        guard !importing, !urls.isEmpty else { return }
        importing = true
        message = ""
        importTask = Task { [weak self] in
            var failed: [String] = []
            var incoming: [MaterialClip] = []
            for input in urls {
                guard !Task.isCancelled else { return }
                let url = input.standardizedFileURL
                do {
                    let item: TaskMaterial
                    if let existing = self?.items.first(where: { $0.url == url }) {
                        item = existing
                    } else {
                        item = try await TaskMaterial.load(url)
                        guard !Task.isCancelled else { return }
                        self?.items.append(item)
                    }
                    // The drop point is fixed before decoding, even if playback continues.
                    if let time, let self {
                        if inserting { incoming.append(self.mainClip(item, at: time, duration: duration)) }
                        else { self.add(item, at: time, duration: duration) }
                    }
                } catch { failed.append(input.lastPathComponent) }
            }
            guard !Task.isCancelled else { return }
            self?.importing = false
            if !incoming.isEmpty { self?.mainInsert.send(incoming) }
            if !failed.isEmpty { self?.message = "无法读取 " + failed.joined(separator: "、") }
        }
    }

    func active(at seconds: Double) -> [MaterialClip] {
        clips.filter { $0.start <= seconds && seconds < $0.start + $0.length }
    }

    func add(_ item: TaskMaterial, at time: Double, duration: Double) {
        guard duration.isFinite, duration >= 0.05, time.isFinite else { return }
        guard clips.count < 32 else { message = "一次最多编排 32 段素材。"; return }
        let start = min(duration, max(0, time))
        guard duration - start >= 0.05 else {
            insert(item, at: duration, duration: duration)
            return
        }
        let mode = item.isAudio ? "mix" : "cover"
        let available = duration - start
        var clip = MaterialClip(item: item, mode: mode, start: start, length: min(item.isImage ? 3 : item.duration, available))
        clip.sound = item.hasAudio && !item.isAudio
        clip.constrain(to: duration)
        clips.append(clip)
        selectedID = clip.id
        message = ""
    }

    func addEffect(id: String, title: String, at time: Double, length: Double, duration: Double) {
        guard clips.count < 32, time >= 0, duration - time >= 0.05 else {
            message = "请将播放头移至片内，单次最多编排 32 段素材。"
            return
        }
        let effect = TaskMaterial(url: URL(fileURLWithPath: "/" + title), kind: "effect", duration: duration,
                                  thumbnail: nil, peaks: [], hasAudio: false, effect: id)
        let clip = MaterialClip(item: effect, mode: "cover", start: time, length: min(length, duration-time))
        clips.append(clip)
        selectedID = clip.id
        message = ""
    }

    func update(_ clip: MaterialClip, duration: Double) {
        guard let index = clips.firstIndex(where: { $0.id == clip.id }), duration > 0,
              clip.start.isFinite, clip.length.isFinite, clip.inPoint.isFinite else { return }
        var adjusted = clip
        adjusted.constrain(to: duration)
        clips[index] = adjusted
    }

    func remove(_ id: UUID) {
        clips.removeAll { $0.id == id }
        if selectedID == id { selectedID = clips.last?.id }
        message = ""
    }

    private func mainClip(_ item: TaskMaterial, at time: Double, duration: Double) -> MaterialClip {
        MaterialClip(item: item, mode: "insert", start: min(duration, max(0, time)),
                     length: item.isImage ? 3 : item.duration, sound: item.hasAudio)
    }

    func insert(_ item: TaskMaterial, at time: Double, duration: Double) {
        mainInsert.send([mainClip(item, at: time, duration: duration)])
    }

    func insert(_ clip: MaterialClip, at time: Double, duration: Double) {
        var placed = clip
        placed.mode = "insert"
        placed.start = min(duration, max(0, time))
        mainInsert.send([placed])
    }

    @discardableResult
    func splitSelected(at time: Double) -> Bool {
        guard let i = clips.firstIndex(where: { $0.id == selectedID }), clips.count < 32 else { return false }
        let clip = clips[i], left = time - clip.start
        guard left >= 0.05, clip.length - left >= 0.05 else { return false }
        let right = MaterialClip(item: clip.item, mode: clip.mode, start: time, length: clip.length - left,
                                 inPoint: clip.item.isImage || clip.item.isEffect ? 0 : clip.inPoint + left,
                                 gain: clip.gain, scale: clip.scale, sound: clip.sound, x: clip.x, y: clip.y)
        var parts = clips
        parts[i].length = left
        parts.insert(right, at: i + 1)
        clips = parts
        selectedID = right.id
        return true
    }
}

struct VideoMuteButton: View {
    @ObservedObject var library: TaskMaterialLibrary

    var onToggle: () -> Void = {}

    var body: some View {
        Button {
            onToggle()
            library.muteOriginal.toggle()
        } label: {
            Image(systemName: library.muteOriginal ? "speaker.slash.fill" : "speaker.wave.2.fill")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(library.muteOriginal ? Color.orange : .secondary)
                .frame(width: 28, height: 22)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(library.muteOriginal ? "恢复视频声音" : "视频静音")
        .help(library.muteOriginal ? "恢复视频声音" : "视频静音，保留新增音轨")
    }
}

struct TaskMaterialsPanel: View {
    @ObservedObject var library: TaskMaterialLibrary
    @ObservedObject var playhead: EditPlayhead
    let apply: () -> Void
    let rendering: Bool
    let splits: [Double]
    enum Section { case all, library, inspector }
    let section: Section

    init(vm: AppViewModel, playhead: EditPlayhead, apply: @escaping () -> Void, rendering: Bool, section: Section = .all) {
        self.section = section
        self.library = vm.materials
        self.playhead = playhead
        self.apply = apply
        self.rendering = rendering
        self.splits = vm.postSplitPoints + vm.postAudioSplitPoints
    }

    private func addAtPlayhead(_ item: TaskMaterial) {
        let point = playhead.position
        let closest = splits.min { abs($0 - point) < abs($1 - point) }
        if let closest, abs(closest - point) <= 0.002 {
            library.insert(item, at: closest, duration: playhead.duration)
        } else {
            library.add(item, at: point, duration: playhead.duration)
        }
    }

    private func card(_ item: TaskMaterial) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            ZStack(alignment: .bottomTrailing) {
                ZStack {
                    Color.black.opacity(0.8)
                    if let thumbnail = item.thumbnail {
                        Image(nsImage: thumbnail).resizable().scaledToFit()
                    } else { Image(systemName: "waveform").font(.title).foregroundStyle(.cyan) }
                }
                .frame(width: 115, height: 64)
                Text(item.isImage ? "图片" : String(format: "%@ %.2fs", item.isAudio ? "音频" : "视频", item.duration))
                    .font(.caption.monospacedDigit()).foregroundStyle(.white).padding(3)
                    .background(Color.black.opacity(0.65))
            }
            .clipShape(RoundedRectangle(cornerRadius: 5))
            .draggable(item.id.uuidString)
            .help("拖入下方时间轴，或点加号添加至播放头")
            HStack(spacing: 3) {
                Text(item.name).font(.caption).lineLimit(1).truncationMode(.middle).help(item.url.path)
                Spacer(minLength: 0)
                Button { addAtPlayhead(item) } label: {
                    Image(systemName: "plus.circle.fill").font(.title2).foregroundStyle(.teal)
                        .frame(width: 24, height: 22).contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(playhead.duration <= 0)
                .help("在分割点插入主轨，其他位置添加到下方素材轨")
                .accessibilityLabel("添加至播放头")
            }
        }
        .frame(width: 115)
        .contextMenu {
            Button("插入主轨") { library.insert(item, at: playhead.position, duration: playhead.duration) }
            Button(item.isAudio ? "叠加音频" : "叠加画面") {
                library.add(item, at: playhead.position, duration: playhead.duration)
            }
            Button("从素材库移除") { library.items.removeAll { $0.id == item.id } }
        }
    }

    private var shelf: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 7) {
                HStack {
                    Label("素材库", systemImage: "square.stack.3d.up").font(.headline)
                    if library.importing { ProgressView().controlSize(.small) }
                    Spacer()
                    Button("导入素材") { library.importFiles() }.disabled(library.importing)
                }
                if library.items.isEmpty {
                    Text("批量导入视频、图片或音频。拖到时间轴，或点击 ＋ 添加到播放头。")
                        .frame(maxWidth: .infinity, minHeight: 54).foregroundStyle(.secondary)
                } else if section == .library {
                    ScrollView {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 120))], spacing: 12) {
                            ForEach(library.items) { item in card(item) }
                        }
                    }
                } else {
                    ScrollView(.horizontal) {
                        HStack(spacing: 10) { ForEach(library.items) { item in card(item) } }
                    }.frame(height: 110)
                }
                if !library.message.isEmpty {
                    Text(library.message).font(.caption).foregroundStyle(.orange).lineLimit(2).help(library.message)
                }
            }
            .padding(5)
            .contentShape(Rectangle())
            .dropDestination(for: URL.self) { urls, _ in
                guard !library.importing else { return false }
                library.importFiles(urls)
                return true
            }
        }
    }

    private func value<T>(_ clip: MaterialClip, _ key: WritableKeyPath<MaterialClip, T>) -> Binding<T> {
        Binding(get: { clip[keyPath: key] }, set: { next in
            guard var latest = library.selected, latest.id == clip.id else { return }
            latest[keyPath: key] = next
            library.update(latest, duration: playhead.duration)
        })
    }

    private func time(_ title: String, _ clip: MaterialClip, _ key: WritableKeyPath<MaterialClip, Double>) -> some View {
        HStack(spacing: 4) {
            Text(title)
            TextField("秒", value: value(clip, key), format: .number.precision(.fractionLength(0...3)))
                .textFieldStyle(.roundedBorder).monospacedDigit().frame(width: 65)
        }.fixedSize()
    }

    @ViewBuilder private func inspector(_ clip: MaterialClip) -> some View {
        HStack {
            Picker("片段", selection: $library.selectedID) {
                ForEach(Array(library.clips.enumerated()), id: \.element.id) { index, item in
                    Text("\(index+1) · \(item.label) · \(item.item.name)").tag(Optional(item.id))
                }
            }
            .labelsHidden()
            Button("定位") { playhead.seek.send(clip.start) }
            if !clip.item.isEffect {
                Button("插入主轨") { library.insert(clip, at: playhead.position, duration: playhead.duration) }
            }
            Button("移除片段", role: .destructive) { library.remove(clip.id) }
        }
        if !clip.item.isAudio && !clip.item.isEffect {
            HStack {
                Text("画面大小")
                let scale = value(clip, \.scale)
                Slider(value: Binding(get: { log10(clip.scale) }, set: {
                    scale.wrappedValue = (pow(10, $0) * 100).rounded() / 100
                }), in: -1.0...1.0)
                Text("缩放 \(Int((clip.scale*100).rounded()))%").monospacedDigit().fixedSize()
                Button("复位") { scale.wrappedValue = 1 }.disabled(clip.scale == 1)
            }
        }
        if clip.item.isImage {
            HStack {
                Text("左右")
                Slider(value: value(clip, \.x), in: -0.5...0.5, step: 0.01)
                Text("上下")
                Slider(value: value(clip, \.y), in: -0.5...0.5, step: 0.01)
                Button("居中") {
                    var next = clip
                    next.x = 0
                    next.y = 0
                    library.update(next, duration: playhead.duration)
                }
            }
        }
        if clip.item.hasAudio {
            HStack {
                if !clip.item.isAudio {
                    Toggle("播放素材声音", isOn: value(clip, \.sound))
                        .help("勾选即可播放视频素材的声音")
                } else { Text("音量") }
                Slider(value: value(clip, \.gain), in: -60...12, step: 1)
                    .disabled(!clip.item.isAudio && !clip.sound)
                Text(String(format: "%+.0f dB", clip.gain)).monospacedDigit().frame(width: 56)
            }
        }
        HStack {
            time("起点", clip, \.start)
            time("时长", clip, \.length)
            if !clip.item.isImage && !clip.item.isEffect { time("素材起点", clip, \.inPoint) }
            Text("秒").foregroundStyle(.secondary)
        }.font(.callout)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            if section != .inspector { shelf }
            if section != .library && (library.muteOriginal || !library.clips.isEmpty) {
                HStack {
                    Spacer()
                    Button("完成素材编辑", action: apply)
                        .disabled(rendering || library.importing)
                        .help("将修改写入任务副本，继续剪辑或加字幕。也可以直接保存成片。")
                }
            }
            if section != .library, let clip = library.selected {
                inspector(clip)
            } else if section == .inspector && library.clips.isEmpty {
                Text("拖到主轨插入，拖到下方叠加。").foregroundStyle(.secondary)
            }
        }
        .controlSize(.small)
    }
}
