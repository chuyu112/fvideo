import AppKit
import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

struct TaskVoiceCorrectionView: View {
    @ObservedObject var vm: AppViewModel
    let jobId: String
    let playhead: EditPlayhead
    @State private var studio = false
    @State private var selection: String?
    @State private var priorVoices = Set<String>()
    @State private var separatorReady: Bool?
    @State private var install = false
    @State private var progress = ""
    @State private var loading = false
    @State private var confirmMute = false
    @State private var error = ""
    @StateObject private var audition = VoiceAudition()

    private var job: BatchJob? { vm.postEditBatch?.jobs.first { $0.id == jobId } }
    private var start: Double { vm.postCutStartSec }
    private var end: Double { vm.postCutEndSec }
    private var valid: Bool { start >= 0 && end > start && end <= playhead.duration + 0.001 }
    private var bedStart: Double { vm.postFullBackground ? start : 0 }

    private func pick() -> String? {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.audio]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private func stop() {
        audition.stop()
        vm.stopSeedVoicePlayback()
        playhead.seek.send(playhead.position)
    }

    private func preview(_ original: Bool) {
        stop()
        guard let path = job?.outputPath else { return }
        do {
            error = ""
            let source = URL(fileURLWithPath: path)
            try audition.play(source: source, start: start, end: end, duration: playhead.duration,
                              clip: original ? nil : vm.postVoiceClip, bed: original ? source : vm.postBackground,
                              bedStart: original ? start : bedStart)
        } catch {
            self.error = "无法试听，请核对选区和背景音长度。"
        }
    }

    private func apply() {
        guard let clip = vm.postVoiceClip, valid, clip.offset >= 0, clip.start + clip.length <= end + 0.001 else { return }
        stop()
        var params = clip.parameters
        params["start_sec"] = start
        params["end_sec"] = end
        if let bed = vm.postBackground {
            params["background_path"] = bed.path
            params["background_in_sec"] = bedStart
        }
        Task {
            if await vm.postEditJob(jobId: jobId, operation: "replace_voice_range", extraParams: params) {
                selection = nil
            }
        }
    }

    private func separate(installing: Bool) async {
        stop()
        error = ""
        progress = installing ? "正在安装本机分离组件…" : "正在本机分离人声与背景…"
        vm.isPostEditing = true
        defer { vm.isPostEditing = false; progress = "" }
        do {
            if installing {
                let result = try await vm.voiceUtility("install_voice_separator", jobId: jobId)
                separatorReady = result["ready"] as? Bool
                return
            }
            let result = try await vm.voiceUtility("separate_voice", jobId: jobId)
            guard let bed = result["background_path"] as? String, let speech = result["voice_path"] as? String
            else { throw URLError(.badServerResponse) }
            vm.postBackground = URL(fileURLWithPath: bed)
            vm.postFullBackground = true
            vm.postIsolatedVoice = URL(fileURLWithPath: speech)
        } catch {
            self.error = error.localizedDescription
            let status = try? await vm.voiceUtility("voice_separator_status", jobId: jobId)
            separatorReady = status?["ready"] as? Bool ?? false
        }
    }

    private var backgroundControls: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text("保留背景音").fontWeight(.semibold)
                Spacer()
                Button(separatorReady == true ? "人声分离" : "安装人声分离") {
                    if separatorReady == true { Task { await separate(installing: false) } }
                    else { install = true }
                }.disabled(separatorReady == nil)
                Button("导入背景音") {
                    if let path = pick() {
                        stop()
                        vm.postBackground = URL(fileURLWithPath: path)
                        vm.postFullBackground = true
                        vm.postIsolatedVoice = nil
                    }
                }
            }
            if let bed = vm.postBackground {
                HStack {
                    Text(bed.lastPathComponent).lineLimit(1).truncationMode(.middle).help(bed.path)
                    Button("听背景") { stop(); vm.playSeedVoiceAudio(path: bed.path) }
                    if let voice = vm.postIsolatedVoice {
                        Button("听分离人声") { stop(); vm.playSeedVoiceAudio(path: voice.path) }
                    } else {
                        Picker("起点", selection: $vm.postFullBackground) {
                            Text("整片同步").tag(true)
                            Text("从文件开头").tag(false)
                        }.labelsHidden().frame(width: 126)
                    }
                    Button("停止") { stop() }
                    Button("移除") { stop(); vm.postBackground = nil; vm.postIsolatedVoice = nil }
                }.controlSize(.small)
                Text("只在选区内使用背景音，选区外保留原声。请先连听检查分离效果。")
                    .foregroundStyle(.secondary).font(.caption)
            } else {
                Text("未选背景音，覆盖会同时移除选区内的音乐和环境声。")
                    .font(.caption).foregroundStyle(.orange)
            }
        }
        .alert("安装本机 Demucs？", isPresented: $install) {
            Button("取消", role: .cancel) {}
            Button("安装") { Task { await separate(installing: true) } }
        } message: {
            Text("联网下载独立运行环境和缺失的模型文件。音视频只在本机处理，安装后可离线使用。")
        }
    }

    private func loadClip(_ path: String) async {
        stop()
        if vm.postVoiceClip?.url.path == path { return }
        vm.postVoiceClip = nil
        loading = true
        defer { if !Task.isCancelled { loading = false } }
        error = ""
        let url = URL(fileURLWithPath: path)
        guard let t = try? await AVURLAsset(url: url).load(.duration),
              t.seconds.isFinite, t.seconds >= 0.01 else {
            if !Task.isCancelled { error = "录音时长无效。" }
            return
        }
        let peaks = await FilmstripMedia.peaks(url, duration: t.seconds)
        guard !Task.isCancelled else { return }
        guard !peaks.isEmpty else { error = "无法读取录音波形。" ; return }
        if !valid {
            vm.postCutStartSec = min(playhead.position, max(0, playhead.duration - t.seconds))
            vm.postCutEndSec = min(playhead.duration, start + t.seconds)
        }
        vm.postVoiceClip = VoiceClip(url: url, duration: t.seconds, peaks: peaks, anchor: start, outPoint: t.seconds)
    }

    private func clipControls(_ clip: VoiceClip) -> some View {
        let remaining = end - clip.start
        let overflow = clip.offset < 0 || clip.length > remaining + 0.001
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: "waveform").foregroundStyle(.blue)
                Text(clip.url.lastPathComponent).lineLimit(1).truncationMode(.middle)
                Spacer()
                Button("移除录音") { stop(); vm.postVoiceClip = nil; selection = nil }
            }
            VoiceSourceEditor(clip: Binding(get: { vm.postVoiceClip ?? clip }, set: {
                audition.stop()
                vm.postVoiceClip = $0
            }), available: remaining)
            HStack {
                Text(String(format: "覆盖 %.3f – %.3f 秒", start, end)).monospacedDigit()
                Button("按补录选区") {
                    vm.postCutStartSec = clip.start
                    vm.postCutEndSec = min(playhead.duration, clip.start + clip.length)
                    vm.postVoiceClip?.offset = 0
                    playhead.seek.send(clip.start)
                }
                Spacer()
                Button("听原声") { preview(true) }.disabled(!valid)
                Button("连听") { preview(false) }.disabled(!valid || overflow || remaining <= 0)
                    .help("试听补录和背景音，前后各带 0.55 秒原声")
                Button("停止") { stop() }
            }.controlSize(.small)
            if !valid {
                Text("在下方青色波形拖出要覆盖的区间。").foregroundStyle(.orange)
            } else if overflow {
                Text("补录超出选区，先裁掉空白、调整语速或延长出点。").foregroundStyle(.orange)
            }
            HStack {
                Text("在时间轴拖动蓝色补录块对齐发音。").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("覆盖选区语音") {
                    if vm.postBackground == nil { confirmMute = true } else { apply() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!valid || overflow || loading || remaining <= 0)
                .alert("没有背景轨，仍要覆盖？", isPresented: $confirmMute) {
                    Button("取消", role: .cancel) {}
                    Button("覆盖") { apply() }
                } message: { Text("选区内原声将被移除，补录未填满的部分会静音。") }
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Toggle("同步字幕", isOn: $vm.postSubtitleLivePreview).toggleStyle(.checkbox)
                Button("识别语音字幕") { Task { await vm.transcribeJobAudio(jobId: jobId) } }
                Spacer()
                Text(vm.postRecognizedCues.isEmpty && job?.subtitleZhPath == nil
                     ? (vm.postSubtitleText.isEmpty ? "暂无字幕" : "文案估时，可识别校准") : "按字幕时间显示")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if vm.postSubtitleLivePreview {
                VoiceCaptionMonitor(vm: vm, playhead: playhead, job: job)
            }
            if !error.isEmpty { Text(error).font(.callout).foregroundStyle(.red).textSelection(.enabled) }
            if !progress.isEmpty { Text(progress).foregroundStyle(.secondary) }
            backgroundControls
            Divider()
            HStack {
                Button {
                    priorVoices = Set(vm.seedVoiceHistory.map(\.audioPath))
                    stop()
                    studio = true
                } label: { Label("打开语音工作台", systemImage: "waveform") }
                Button { if let path = pick() { selection = path } } label: { Label("导入录音", systemImage: "folder") }
                Button { Task { await vm.loadSeedVoiceBootstrap() } } label: {
                    Image(systemName: "arrow.clockwise")
                }.help("刷新录音列表")
                if loading { ProgressView().controlSize(.small) }
            }
            if let clip = vm.postVoiceClip { clipControls(clip) }
            Divider()
            Text("语音工作台录音").font(.headline)
            ForEach(vm.seedVoiceHistory) { recording in
                if FileManager.default.fileExists(atPath: recording.audioPath) {
                    HStack {
                        Button {
                            selection = recording.audioPath
                        } label: {
                            Image(systemName: selection == recording.audioPath ? "checkmark.circle.fill" : "circle")
                            VStack(alignment: .leading) {
                                Text(recording.text).lineLimit(2)
                                Text(String(format: "%@    %.2f 秒", recording.speakerLabel, recording.durationSec))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                        }.buttonStyle(.plain)
                        Button("试听") { stop(); vm.playSeedVoiceAudio(path: recording.audioPath) }
                    }
                }
            }
            if vm.seedVoiceHistory.isEmpty { Text("还没有生成过录音。").foregroundStyle(.secondary) }
        }
        .disabled(vm.isPostEditing)
        .task {
            let result = try? await vm.voiceUtility("voice_separator_status", jobId: jobId)
            separatorReady = result?["ready"] as? Bool ?? false
            await vm.loadSeedVoiceBootstrap()
        }
        .task(id: selection) {
            if let path = selection { await loadClip(path) }
        }
        .sheet(isPresented: $studio, onDismiss: {
            if let new = vm.seedVoiceHistory.first(where: { !priorVoices.contains($0.audioPath) }) {
                selection = new.audioPath
            }
        }) { SeedVoicePluginView(vm: vm) }
        .onDisappear { audition.stop(); vm.stopSeedVoicePlayback() }
    }
}

private struct VoiceCaptionMonitor: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject var playhead: EditPlayhead
    let job: BatchJob?
    @State private var cues: [PreviewSubtitleCue] = []

    var body: some View {
        let current = SubtitlePreviewEngine.activeCue(in: cues, at: playhead.position)
        HStack(spacing: 8) {
            Image(systemName: "captions.bubble").foregroundStyle(.secondary)
            Text(current?.zh ?? (cues.isEmpty ? "点击识别语音字幕，边听边核对。" : "此处没有字幕"))
                .lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
            if let cue = current {
                Button("选中这句") {
                    vm.postCutStartSec = cue.startSec
                    vm.postCutEndSec = min(playhead.duration, cue.endSec)
                    playhead.seek.send(cue.startSec)
                }.controlSize(.small)
            }
        }
        .padding(8).background(.quaternary, in: RoundedRectangle(cornerRadius: 6))
        .task(id: [String(playhead.duration), vm.postSubtitleText, job?.outputPath ?? "",
                   String(vm.postRecognizedCues.hashValue), vm.postSubtitleZhScript]) {
            let pair = vm.resolveCompanionSubtitlePaths(for: job?.outputPath, job: job)
            let config = SubtitlePreviewConfig(enabled: true, zhText: vm.postSubtitleText,
                zhScript: vm.postSubtitleZhScript, sourceScript: SubtitleScript.defaultScript(for: job?.region ?? ""),
                enText: "", bilingual: false,
                zhFontSize: 13, enFontSize: 10, zhYPos: 0, enYPos: 0, maskBottom: false,
                zhSrtPath: pair.zh, enSrtPath: nil, recognized: vm.postRecognizedCues)
            cues = SubtitlePreviewEngine.cues(for: config, durationSec: playhead.duration)
        }
    }
}
