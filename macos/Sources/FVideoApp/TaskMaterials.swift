import AVFoundation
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

    var label: String { mode == "insert" ? "插入顺延" : mode == "mix" ? "混音" : "叠加" }
    var params: [String: Any] {
        ["material_path": item.url.path, "material_kind": item.kind, "material_mode": mode,
         "start_sec": start, "material_duration": length, "material_in_sec": inPoint,
         "material_gain_db": gain, "material_sound": sound && item.hasAudio,
         "material_scale": item.isAudio ? 1.0 : scale]
    }

    mutating func constrain(to duration: Double) {
        let minimum = min(0.05, duration)
        inPoint = item.isImage ? 0 : max(0, min(inPoint, item.duration - minimum))
        let available = item.isImage ? 3600 : item.duration - inPoint
        let limit = mode == "insert" ? 3600 : duration
        length = max(minimum, min(length, available, limit))
        start = min(max(0, start), mode == "insert" ? duration : duration - length)
    }
}

@MainActor
final class TaskMaterialLibrary: ObservableObject {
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

    func importFiles(_ urls: [URL]) {
        guard !importing, !urls.isEmpty else { return }
        importing = true
        message = ""
        importTask = Task { [weak self] in
            var failed: [String] = []
            for input in urls {
                guard !Task.isCancelled else { return }
                let url = input.standardizedFileURL
                if self?.items.contains(where: { $0.url == url }) == true { continue }
                do {
                    let item = try await TaskMaterial.load(url)
                    guard !Task.isCancelled else { return }
                    self?.items.append(item)
                } catch { failed.append(input.lastPathComponent) }
            }
            guard !Task.isCancelled else { return }
            self?.importing = false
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
        let mode = item.isAudio ? "mix" : (duration - start < 0.05 ? "insert" : "cover")
        let available = mode == "insert" ? 3600 : (duration - start < 0.05 ? duration : duration-start)
        var clip = MaterialClip(item: item, mode: mode, start: start, length: min(item.isImage ? 3 : item.duration, available))
        clip.constrain(to: duration)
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

    func applied(_ clip: MaterialClip, insertedDuration: Double? = nil) {
        remove(clip.id)
        if clip.mode == "insert" {
            clips = clips.map { other in
                var shifted = other
                if other.start >= clip.start { shifted.start += insertedDuration ?? clip.length }
                return shifted
            }
        }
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
            Label(library.muteOriginal ? "恢复视频声音" : "视频静音",
                  systemImage: library.muteOriginal ? "speaker.wave.2.fill" : "speaker.slash.fill")
                .fontWeight(.semibold)
        }
        .buttonStyle(.borderedProminent)
        .tint(library.muteOriginal ? .orange : .teal)
        .help("只控制主视频的声音，不影响新增的音轨")
    }
}

struct TaskMaterialsPanel: View {
    @ObservedObject var library: TaskMaterialLibrary
    @ObservedObject var playhead: EditPlayhead
    let apply: () -> Void
    let rendering: Bool

    init(vm: AppViewModel, playhead: EditPlayhead, apply: @escaping () -> Void, rendering: Bool) {
        self.library = vm.materials
        self.playhead = playhead
        self.apply = apply
        self.rendering = rendering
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
                Button { library.add(item, at: playhead.position, duration: playhead.duration) } label: {
                    Image(systemName: "plus.circle.fill").font(.title3).foregroundStyle(.teal)
                }
                .buttonStyle(.plain).disabled(playhead.duration <= 0)
                .accessibilityLabel("添加至播放头")
            }
        }
        .frame(width: 115)
        .contextMenu {
            Button("添加至播放头") { library.add(item, at: playhead.position, duration: playhead.duration) }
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
                } else {
                    ScrollView(.horizontal) {
                        HStack(spacing: 10) { ForEach(library.items) { item in card(item) } }
                    }.frame(height: 103)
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
            Button("移除片段", role: .destructive) { library.remove(clip.id) }
        }
        if !clip.item.isAudio {
            HStack {
                Picker("方式", selection: value(clip, \.mode)) {
                    Text("叠加").tag("cover")
                    Text("插入顺延").tag("insert")
                }.pickerStyle(.segmented).labelsHidden().frame(width: 167)
                let scale = value(clip, \.scale)
                Slider(value: Binding(get: { log10(clip.scale) }, set: {
                    scale.wrappedValue = (pow(10, $0) * 100).rounded() / 100
                }), in: -1.0...1.0)
                Text("缩放 \(Int((clip.scale*100).rounded()))%").monospacedDigit().fixedSize()
                Button("复位") { scale.wrappedValue = 1 }.disabled(clip.scale == 1)
            }
        }
        if clip.item.hasAudio {
            HStack {
                if !clip.item.isAudio {
                    Toggle(clip.sound ? "素材声" : "素材静音", isOn: value(clip, \.sound))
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
            if !clip.item.isImage { time("素材入点", clip, \.inPoint) }
            Text("秒").foregroundStyle(.secondary)
        }.font(.callout)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            shelf
            if library.muteOriginal || !library.clips.isEmpty {
                HStack {
                    Text(library.muteOriginal ? "主视频已静音" : "主视频声音已开启")
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("完成素材编辑", action: apply)
                        .disabled(rendering)
                        .help("将修改写入任务副本，继续剪辑或加字幕。也可以直接保存成片。")
                }
            }
            if let clip = library.selected {
                inspector(clip)
            }
        }
        .controlSize(.small)
    }
}
