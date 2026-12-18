import AppKit
import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

// Use the same selection as picture replacement. Generating a voice is always
// an explicit action inside the existing voice studio.
struct TaskVoiceCorrectionView: View {
    @ObservedObject var vm: AppViewModel
    let jobId: String
    @State private var studio = false
    @State private var selection: String?
    @State private var voiceDuration: Double = 0
    @State private var priorVoices = Set<String>()

    private var selectedLength: Double { max(0, vm.postCutEndSec - vm.postCutStartSec) }

    private func chooseFile() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.audio]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK { selection = panel.url?.path }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("覆盖选区内的声音").font(.headline)
            Text("先听原片，在时间线上选中读错的一句。去语音工作台生成新录音，或直接选用已有文件。")
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Button {
                    priorVoices = Set(vm.seedVoiceHistory.map(\.audioPath))
                    vm.stopSeedVoicePlayback()
                    studio = true
                } label: { Label("打开语音工作台", systemImage: "waveform") }
                Button { chooseFile() } label: { Label("导入音频", systemImage: "folder") }
                Button { Task { await vm.loadSeedVoiceBootstrap() } } label: {
                    Image(systemName: "arrow.clockwise")
                }.help("刷新录音列表")
            }
            if let selection {
                HStack {
                    Image(systemName: "waveform.circle.fill").foregroundStyle(.teal)
                    Text(URL(fileURLWithPath: selection).lastPathComponent).lineLimit(1).truncationMode(.middle)
                    Button("试听") { vm.playSeedVoiceAudio(path: selection) }
                    Button("停止") { vm.stopSeedVoicePlayback() }
                }.help(selection)
                Text(String(format: "录音 %.2f 秒    选区 %.2f 秒", voiceDuration, selectedLength))
                    .font(.callout.monospacedDigit())
                if voiceDuration > 0 && selectedLength > 0 {
                    Text(voiceDuration > selectedLength + 0.01
                         ? "录音比选区长，超出部分会截断。可以先调整出点。"
                         : "录音较短时，选区剩余部分补静音。")
                        .foregroundColor(voiceDuration > selectedLength + 0.01 ? .orange : .secondary)
                }
            }
            Text("只替换选中的时间段，画面保持不变。原声中混在一起的背景音乐和环境声也会一起被覆盖。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Button {
                guard let selection else { return }
                vm.stopSeedVoicePlayback()
                Task {
                    await vm.postEditJob(jobId: jobId, operation: "replace_voice_range", extraParams: [
                        "audio_path": selection, "start_sec": vm.postCutStartSec, "end_sec": vm.postCutEndSec
                    ])
                }
            } label: { Label("覆盖选区语音", systemImage: "waveform.badge.plus") }
            .buttonStyle(.borderedProminent)
            .disabled(selection == nil || selectedLength <= 0 || voiceDuration <= 0 || vm.isPostEditing)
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
                        Button("试听") { vm.playSeedVoiceAudio(path: recording.audioPath) }
                    }
                }
            }
            if vm.seedVoiceHistory.isEmpty { Text("还没有生成过录音。").foregroundStyle(.secondary) }
        }
        .disabled(vm.isPostEditing)
        .task { await vm.loadSeedVoiceBootstrap() }
        .task(id: selection) {
            voiceDuration = 0
            guard let selection else { return }
            let asset = AVURLAsset(url: URL(fileURLWithPath: selection))
            if let time = try? await asset.load(.duration), !Task.isCancelled, time.seconds.isFinite {
                voiceDuration = time.seconds
            }
        }
        .sheet(isPresented: $studio, onDismiss: {
            if let new = vm.seedVoiceHistory.first(where: { !priorVoices.contains($0.audioPath) }) {
                selection = new.audioPath
            }
        }) { SeedVoicePluginView(vm: vm) }
        .onDisappear { vm.stopSeedVoicePlayback() }
    }
}
