import AppKit
import AVFoundation
import SwiftUI

struct SeedVoiceOption: Identifiable, Hashable {
    let id: String
    let label: String
    let note: String
    let isCustom: Bool
}

struct SeedVoiceHistoryItem: Identifiable, Hashable {
    let id: String
    let createdAt: String
    let engine: String
    let mode: String
    let speakerId: String
    let speakerLabel: String
    let text: String
    let contextText: String
    let audioPath: String
    let durationSec: Double
    let charCount: Int
}

struct SeedDialogueTurnItem: Identifiable {
    let id = UUID()
    var useSpeakerB: Bool
    var text: String
}

/// Standalone Seed Voice Studio mini-plugin (Doubao-TTS 2.0 / Voice Clone 2.0 / Seed Audio 1.5).
/// Accessible from the top Studio bar at any time without needing an active video batch.
struct SeedVoicePluginView: View {
    @ObservedObject var vm: AppViewModel
    @Environment(\.dismiss) private var dismiss

    @State private var rightTab: Int = 0 // 0 = 配置, 1 = 历史
    @State private var showApiSheet: Bool = false
    @State private var showVoiceManager: Bool = false
    @State private var newVoiceLabel: String = ""
    @State private var newVoiceId: String = ""
    @State private var newVoiceNote: String = "复刻 2.0 音色"
    @State private var dialogueTurns: [SeedDialogueTurnItem] = [
        SeedDialogueTurnItem(useSpeakerB: false, text: "姐妹们，今天这支正阳绿手镯真的太绝了！"),
        SeedDialogueTurnItem(useSpeakerB: true, text: "哇，这水头和底子，上手太显白了吧！")
    ]

    private var allVoices: [SeedVoiceOption] {
        vm.seedVoiceCustomVoices + vm.seedVoicePresetVoices
    }

    private func labelForVoice(_ id: String) -> String {
        allVoices.first(where: { $0.id == id })?.label ?? id
    }

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider()
            HStack(spacing: 0) {
                leftWorkbench
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                Divider()
                rightConfigOrHistory
                    .frame(width: 340)
                    .frame(maxHeight: .infinity)
                    .background(Color(NSColor.controlBackgroundColor).opacity(0.45))
            }
        }
        .frame(width: 940, height: 640)
        .onAppear {
            Task { await vm.loadSeedVoiceBootstrap() }
        }
    }

    // MARK: - Top Header Bar

    private var headerBar: some View {
        HStack(spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "waveform.circle.fill")
                    .font(.title2)
                    .foregroundStyle(LinearGradient(colors: [.indigo, .purple], startPoint: .topLeading, endPoint: .bottomTrailing))
                VStack(alignment: .leading, spacing: 1) {
                    Text("Seed 语音合成插件")
                        .font(.headline.bold())
                    Text("按音色独立生成语音 / 对白 / 旁白（支持复刻音色与双人对话）")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
            }

            Spacer()

            HStack(spacing: 6) {
                Text("模型")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Picker("", selection: $vm.seedVoiceEngine) {
                    Text("Doubao - TTS 2.0").tag("doubao_tts_2_0")
                    Text("Seed Audio 1.5（即梦）").tag("seed_audio_15")
                }
                .labelsHidden()
                .frame(width: 185)
                .controlSize(.small)
            }

            if vm.seedVoiceEngine == "doubao_tts_2_0" {
                HStack(spacing: 4) {
                    Circle()
                        .fill(vm.postDoubaoConfigured ? Color.green : Color.orange)
                        .frame(width: 7, height: 7)
                    Text(vm.postDoubaoConfigured ? "已连接" : "未配密钥")
                        .font(.caption2.bold())
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(Color(NSColor.controlBackgroundColor))
                .clipShape(Capsule())

                Button(action: { showApiSheet.toggle() }) {
                    Label("API 密钥", systemImage: "key.fill")
                        .font(.caption)
                }
                .controlSize(.small)
                .popover(isPresented: $showApiSheet, arrowEdge: .bottom) {
                    apiKeyPopover
                }
            }

            Button(action: {
                vm.stopSeedVoicePlayback()
                dismiss()
            }) {
                Image(systemName: "xmark.circle.fill")
                    .font(.title3)
                    .foregroundColor(.secondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color(NSColor.windowBackgroundColor))
    }

    private var apiKeyPopover: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("火山引擎 · 豆包语音 2.0 API 配置")
                .font(.subheadline.bold())
            Text("填写火山引擎控制台的 API Key（推荐），或旧版 App ID + Access Token。密钥仅保存在本地 workspace，不进 Git。")
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            SecureField("X-Api-Key（推荐单密钥）", text: $vm.postDoubaoApiKey)
                .textFieldStyle(.roundedBorder)
                .font(.caption)
            HStack(spacing: 8) {
                TextField("App ID（旧版可选）", text: $vm.postDoubaoAppId)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
                SecureField("Access Token（可选）", text: $vm.postDoubaoAccessKey)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
            }
            HStack {
                Spacer()
                Button("保存密钥") {
                    Task {
                        await vm.saveDoubaoTTSConfig()
                        await vm.loadSeedVoiceBootstrap()
                        showApiSheet = false
                    }
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }
        }
        .padding(14)
        .frame(width: 360)
    }

    // MARK: - Left Workbench

    private var leftWorkbench: some View {
        VStack(alignment: .leading, spacing: 12) {
            // 语音指令栏（Doubao-TTS 2.0 context_texts · 不计费）
            HStack(spacing: 8) {
                Label("语音指令", systemImage: "sparkles")
                    .font(.caption.bold())
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Color.secondary.opacity(0.1))
                    .clipShape(RoundedRectangle(cornerRadius: 7))
                TextField(
                    "输入语音指令（可选，例：语气亲切温暖，像高端翡翠顾问跟熟客轻声聊天）",
                    text: $vm.seedVoiceContextText
                )
                .textFieldStyle(.roundedBorder)
                .font(.callout)
            }

            if vm.seedVoiceMode == "single" || vm.seedVoiceEngine == "seed_audio_15" {
                // 单人模式文本输入区
                TextEditor(text: $vm.seedVoiceText)
                    .font(.body)
                    .padding(10)
                    .background(Color(NSColor.textBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                    .overlay(
                        RoundedRectangle(cornerRadius: 10)
                            .stroke(Color.primary.opacity(0.08), lineWidth: 1)
                    )
            } else {
                // 双人对话模式逐句编辑区
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("双人对话脚本（角色 A：\(labelForVoice(vm.seedVoiceSpeakerA))  ×  角色 B：\(labelForVoice(vm.seedVoiceSpeakerB))）")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)
                        Spacer()
                        Button(action: {
                            let nextIsB = !(dialogueTurns.last?.useSpeakerB ?? true)
                            dialogueTurns.append(SeedDialogueTurnItem(useSpeakerB: nextIsB, text: ""))
                        }) {
                            Label("添加一句对白", systemImage: "plus.circle.fill")
                                .font(.caption)
                        }
                        .controlSize(.small)
                    }

                    ScrollView {
                        VStack(spacing: 8) {
                            ForEach($dialogueTurns) { $turn in
                                HStack(alignment: .top, spacing: 8) {
                                    Button(action: { turn.useSpeakerB.toggle() }) {
                                        Text(turn.useSpeakerB ? "B · \(labelForVoice(vm.seedVoiceSpeakerB))" : "A · \(labelForVoice(vm.seedVoiceSpeakerA))")
                                            .font(.caption2.bold())
                                            .lineLimit(1)
                                            .frame(width: 112)
                                            .padding(.vertical, 6)
                                            .background(turn.useSpeakerB ? Color.teal.opacity(0.18) : Color.indigo.opacity(0.18))
                                            .foregroundColor(turn.useSpeakerB ? .teal : .indigo)
                                            .clipShape(RoundedRectangle(cornerRadius: 6))
                                    }
                                    .buttonStyle(.plain)
                                    .help("点击切换该句的说话角色（A / B）")

                                    TextField("输入这一句台词…", text: $turn.text, axis: .vertical)
                                        .textFieldStyle(.roundedBorder)
                                        .font(.callout)

                                    Button(action: {
                                        if dialogueTurns.count > 1 {
                                            dialogueTurns.removeAll { $0.id == turn.id }
                                        }
                                    }) {
                                        Image(systemName: "trash")
                                            .foregroundColor(.secondary)
                                    }
                                    .buttonStyle(.borderless)
                                    .padding(.top, 5)
                                }
                            }
                        }
                        .padding(4)
                    }
                    .background(Color(NSColor.textBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                    .overlay(
                        RoundedRectangle(cornerRadius: 10)
                            .stroke(Color.primary.opacity(0.08), lineWidth: 1)
                    )
                }
            }

            // 最新合成音频播放器条
            if !vm.seedVoiceLastAudioPath.isEmpty {
                HStack(spacing: 10) {
                    Button(action: {
                        if vm.seedVoicePlayingPath == vm.seedVoiceLastAudioPath {
                            vm.stopSeedVoicePlayback()
                        } else {
                            vm.playSeedVoiceAudio(path: vm.seedVoiceLastAudioPath)
                        }
                    }) {
                        Image(systemName: vm.seedVoicePlayingPath == vm.seedVoiceLastAudioPath ? "stop.circle.fill" : "play.circle.fill")
                            .font(.title2)
                            .foregroundColor(.indigo)
                    }
                    .buttonStyle(.plain)

                    VStack(alignment: .leading, spacing: 2) {
                        Text(URL(fileURLWithPath: vm.seedVoiceLastAudioPath).lastPathComponent)
                            .font(.caption.bold())
                            .lineLimit(1)
                        Text(vm.seedVoiceLastMeta.isEmpty ? vm.seedVoiceLastAudioPath : vm.seedVoiceLastMeta)
                            .font(.caption2)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }

                    Spacer()

                    Button("定位文件") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: vm.seedVoiceLastAudioPath)])
                    }
                    .controlSize(.small)

                    Button("复制路径") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(vm.seedVoiceLastAudioPath, forType: .string)
                        vm.showNotice("已复制音频路径", isError: false)
                    }
                    .controlSize(.small)
                }
                .padding(10)
                .background(Color.indigo.opacity(0.08))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }

            // 底部合成试听主操作栏
            HStack(spacing: 12) {
                Button(action: {
                    Task {
                        if vm.seedVoiceMode == "dialogue" && vm.seedVoiceEngine == "doubao_tts_2_0" {
                            let turnsPayload: [[String: Any]] = dialogueTurns.compactMap { t in
                                let txt = t.text.trimmingCharacters(in: .whitespacesAndNewlines)
                                guard !txt.isEmpty else { return nil }
                                let sp = t.useSpeakerB ? vm.seedVoiceSpeakerB : vm.seedVoiceSpeakerA
                                return [
                                    "speaker": sp,
                                    "speaker_label": labelForVoice(sp),
                                    "text": txt
                                ]
                            }
                            await vm.synthesizeSeedVoice(dialogueTurns: turnsPayload)
                        } else {
                            await vm.synthesizeSeedVoice(dialogueTurns: nil)
                        }
                    }
                }) {
                    HStack(spacing: 8) {
                        if vm.isSynthesizingSeedVoice {
                            ProgressView().controlSize(.small).tint(.white)
                        } else {
                            Image(systemName: "play.fill")
                        }
                        Text(
                            vm.isSynthesizingSeedVoice
                                ? "正在合成…"
                                : (vm.seedVoiceMode == "dialogue" && vm.seedVoiceEngine == "doubao_tts_2_0"
                                    ? "合成双人对话"
                                    : "合成试听 | \(labelForVoice(vm.seedVoiceSpeakerA))")
                        )
                        .font(.callout.bold())
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 6)
                }
                .buttonStyle(.borderedProminent)
                .tint(.indigo)
                .disabled(vm.isSynthesizingSeedVoice)

                let totalChars = vm.seedVoiceMode == "dialogue"
                    ? dialogueTurns.reduce(0) { $0 + $1.text.count }
                    : vm.seedVoiceText.count
                Text("\(totalChars) 字符")
                    .font(.caption)
                    .foregroundColor(.secondary)

                Spacer()

                if !vm.seedVoiceStatusMessage.isEmpty {
                    Text(vm.seedVoiceStatusMessage)
                        .font(.caption)
                        .foregroundColor(vm.seedVoiceStatusIsError ? .red : .secondary)
                        .lineLimit(1)
                }

                Button(action: {
                    if vm.seedVoiceMode == "dialogue" {
                        dialogueTurns = [SeedDialogueTurnItem(useSpeakerB: false, text: "")]
                    } else {
                        vm.seedVoiceText = ""
                    }
                }) {
                    Image(systemName: "trash")
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.borderless)
                .help("清空文本")
            }
        }
        .padding(16)
    }

    // MARK: - Right Config / History Panel

    private var rightConfigOrHistory: some View {
        VStack(spacing: 0) {
            Picker("", selection: $rightTab) {
                Text("配置").tag(0)
                Text("历史（\(vm.seedVoiceHistory.count)）").tag(1)
            }
            .pickerStyle(.segmented)
            .padding(12)

            Divider()

            if rightTab == 0 {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        // 模式卡片
                        if vm.seedVoiceEngine == "doubao_tts_2_0" {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("模式")
                                    .font(.caption.bold())
                                    .foregroundColor(.secondary)
                                HStack(spacing: 8) {
                                    modeCard(
                                        tag: "single",
                                        icon: "person.wave.2.fill",
                                        title: "单人模式",
                                        subtitle: "旁白 / 独白 / 细腻语气"
                                    )
                                    modeCard(
                                        tag: "dialogue",
                                        icon: "person.2.wave.2.fill",
                                        title: "双人对话",
                                        subtitle: "两角色轮流对白拼轨"
                                    )
                                }
                            }
                        }

                        // 音色选择与复刻音色管理
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(vm.seedVoiceMode == "dialogue" ? "角色音色" : "音色")
                                    .font(.caption.bold())
                                    .foregroundColor(.secondary)
                                Spacer()
                                Button(showVoiceManager ? "收起音色库" : "+ 管理 / 添加复刻音色") {
                                    showVoiceManager.toggle()
                                }
                                .font(.caption2.bold())
                                .buttonStyle(.link)
                            }

                            if vm.seedVoiceEngine == "seed_audio_15" {
                                Toggle("绑定已锁定的花花干声参考音频", isOn: $vm.postUseRefVoice)
                                    .font(.caption)
                                    .toggleStyle(.checkbox)
                            } else {
                                speakerPickerRow(
                                    title: vm.seedVoiceMode == "dialogue" ? "角色 A" : "当前音色",
                                    selection: $vm.seedVoiceSpeakerA
                                )
                                if vm.seedVoiceMode == "dialogue" {
                                    speakerPickerRow(
                                        title: "角色 B",
                                        selection: $vm.seedVoiceSpeakerB
                                    )
                                    HStack {
                                        Text("换人停顿 \(vm.seedVoicePauseMs) ms")
                                            .font(.caption2)
                                            .foregroundColor(.secondary)
                                        Slider(
                                            value: Binding(
                                                get: { Double(vm.seedVoicePauseMs) },
                                                set: { vm.seedVoicePauseMs = Int($0) }
                                            ),
                                            in: 0...1200,
                                            step: 50
                                        )
                                    }
                                }

                                if showVoiceManager {
                                    customVoiceManagerBox
                                }
                            }
                        }

                        Divider()

                        // 音调 / 语速 / 音量滑块（对齐火山引擎控制台）
                        VStack(alignment: .leading, spacing: 10) {
                            sliderRow(
                                title: "音调",
                                valueText: "\(Int(vm.seedVoicePitch))",
                                value: $vm.seedVoicePitch,
                                range: -12...12,
                                step: 1
                            )
                            sliderRow(
                                title: "语速",
                                valueText: "\(Int(vm.seedVoiceSpeechRate))",
                                value: $vm.seedVoiceSpeechRate,
                                range: -50...100,
                                step: 5
                            )
                            sliderRow(
                                title: "音量",
                                valueText: "\(Int(vm.seedVoiceLoudnessRate))",
                                value: $vm.seedVoiceLoudnessRate,
                                range: -50...100,
                                step: 5
                            )
                            HStack {
                                Text("输出格式")
                                    .font(.caption.bold())
                                    .foregroundColor(.secondary)
                                Spacer()
                                Picker("", selection: $vm.seedVoiceFormat) {
                                    Text("MP3").tag("mp3")
                                    Text("WAV 无损").tag("wav")
                                }
                                .pickerStyle(.segmented)
                                .labelsHidden()
                                .frame(width: 150)
                                .controlSize(.small)
                            }
                        }
                    }
                    .padding(14)
                }
            } else {
                // 历史记录列表
                if vm.seedVoiceHistory.isEmpty {
                    VStack(spacing: 8) {
                        Spacer()
                        Image(systemName: "clock.arrow.circlepath")
                            .font(.largeTitle)
                            .foregroundColor(.secondary.opacity(0.6))
                        Text("还没有合成记录")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Spacer()
                    }
                } else {
                    ScrollView {
                        LazyVStack(spacing: 8) {
                            ForEach(vm.seedVoiceHistory) { item in
                                historyRow(item)
                            }
                        }
                        .padding(12)
                    }
                }
            }
        }
    }

    private func modeCard(tag: String, icon: String, title: String, subtitle: String) -> some View {
        let active = vm.seedVoiceMode == tag
        return Button(action: { vm.seedVoiceMode = tag }) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 5) {
                    Image(systemName: icon)
                        .foregroundColor(active ? .indigo : .secondary)
                    Text(title)
                        .font(.caption.bold())
                        .foregroundColor(active ? .indigo : .primary)
                }
                Text(subtitle)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(9)
            .background(active ? Color.indigo.opacity(0.1) : Color(NSColor.textBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .stroke(active ? Color.indigo : Color.primary.opacity(0.08), lineWidth: active ? 1.5 : 1)
            )
        }
        .buttonStyle(.plain)
    }

    private func speakerPickerRow(title: String, selection: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.caption2)
                .foregroundColor(.secondary)
            Picker("", selection: selection) {
                if !vm.seedVoiceCustomVoices.isEmpty {
                    Section("我的复刻音色") {
                        ForEach(vm.seedVoiceCustomVoices) { v in
                            Text("★ \(v.label) (\(v.id))").tag(v.id)
                        }
                    }
                }
                Section("Doubao - TTS 2.0 官方音色") {
                    ForEach(vm.seedVoicePresetVoices) { v in
                        Text(v.label).tag(v.id)
                    }
                }
            }
            .labelsHidden()
            .frame(maxWidth: .infinity)
        }
        .padding(8)
        .background(Color(NSColor.textBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }

    private var customVoiceManagerBox: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("保存复刻音色（如「花花3」的 S_xxx ID）")
                .font(.caption2.bold())
            TextField("音色昵称（例：花花3）", text: $newVoiceLabel)
                .textFieldStyle(.roundedBorder)
                .font(.caption)
            TextField("火山引擎音色 ID（例：S_xxxxxxxx）", text: $newVoiceId)
                .textFieldStyle(.roundedBorder)
                .font(.caption.monospaced())
            HStack {
                TextField("备注（可选）", text: $newVoiceNote)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption2)
                Button("保存音色") {
                    let vid = newVoiceId.trimmingCharacters(in: .whitespacesAndNewlines)
                    let lbl = newVoiceLabel.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !vid.isEmpty else { return }
                    Task {
                        let ok = await vm.saveSeedVoiceCustomVoice(
                            voiceId: vid,
                            label: lbl.isEmpty ? vid : lbl,
                            note: newVoiceNote
                        )
                        if ok {
                            vm.seedVoiceSpeakerA = vid
                            newVoiceId = ""
                            newVoiceLabel = ""
                        }
                    }
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                .disabled(newVoiceId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }

            if !vm.seedVoiceCustomVoices.isEmpty {
                Divider()
                ForEach(vm.seedVoiceCustomVoices) { cv in
                    HStack {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(cv.label).font(.caption.bold())
                            Text(cv.id).font(.caption2.monospaced()).foregroundColor(.secondary)
                        }
                        Spacer()
                        Button("选用") {
                            vm.seedVoiceSpeakerA = cv.id
                        }
                        .controlSize(.mini)
                        Button(action: {
                            Task { await vm.deleteSeedVoiceCustomVoice(voiceId: cv.id) }
                        }) {
                            Image(systemName: "trash")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }
        }
        .padding(10)
        .background(Color.indigo.opacity(0.06))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func sliderRow(
        title: String,
        valueText: String,
        value: Binding<Double>,
        range: ClosedRange<Double>,
        step: Double
    ) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(title).font(.caption.bold()).foregroundColor(.secondary)
                Spacer()
                Text(valueText).font(.caption.monospacedDigit()).foregroundColor(.primary)
            }
            Slider(value: value, in: range, step: step)
                .controlSize(.small)
        }
    }

    private func historyRow(_ item: SeedVoiceHistoryItem) -> some View {
        let isPlaying = vm.seedVoicePlayingPath == item.audioPath
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(item.speakerLabel)
                    .font(.caption2.bold())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.indigo.opacity(0.14))
                    .foregroundColor(.indigo)
                    .clipShape(Capsule())
                if item.mode == "dialogue" {
                    Text("双人对话")
                        .font(.caption2)
                        .foregroundColor(.teal)
                }
                Spacer()
                Text(String(format: "%.1fs", item.durationSec))
                    .font(.caption2.monospacedDigit())
                    .foregroundColor(.secondary)
            }
            Text(item.text)
                .font(.caption)
                .lineLimit(2)
            HStack(spacing: 8) {
                Button(action: {
                    if isPlaying {
                        vm.stopSeedVoicePlayback()
                    } else {
                        vm.playSeedVoiceAudio(path: item.audioPath)
                    }
                }) {
                    Label(isPlaying ? "停止" : "试听", systemImage: isPlaying ? "stop.fill" : "play.fill")
                        .font(.caption2.bold())
                }
                .controlSize(.mini)
                .buttonStyle(.bordered)

                Button("填入") {
                    vm.seedVoiceText = item.text
                    if !item.speakerId.isEmpty {
                        vm.seedVoiceSpeakerA = item.speakerId
                    }
                    rightTab = 0
                }
                .controlSize(.mini)
                .buttonStyle(.borderless)

                Button("Finder") {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: item.audioPath)])
                }
                .controlSize(.mini)
                .buttonStyle(.borderless)

                Spacer()

                Text(item.createdAt.suffix(8))
                    .font(.caption2.monospacedDigit())
                    .foregroundColor(.secondary)

                Button(action: {
                    Task { await vm.deleteSeedVoiceHistory(entryId: item.id) }
                }) {
                    Image(systemName: "trash")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.borderless)
            }
        }
        .padding(9)
        .background(Color(NSColor.textBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }
}
