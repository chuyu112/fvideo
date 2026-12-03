import AVFoundation
import AppKit
import Foundation
import SwiftUI

@MainActor
final class AppViewModel: ObservableObject {
    // 4 locked references
    @Published var lockedRefs: [ReferenceSlot: LockedReference] = [:]

    // Region & video config
    @Published var presetRegions: [RegionOption] = RegionOption.fallbackPresets
    @Published var customRegions: [String] = []
    @Published var selectedRegions: Set<String> = ["台湾", "新加坡", "香港"]
    @Published var customRegionInput: String = ""

    // LLM Director model & reasoning depth
    @Published var llmModels: [LLMModelSpec] = LLMModelSpec.defaults
    @Published var selectedLLMModel: String = "gpt-6.2-sol" {
        didSet { UserDefaults.standard.set(selectedLLMModel, forKey: "fvideo.selectedLLMModel") }
    }
    @Published var reasoningEffort: String = "xhigh" {
        didSet { UserDefaults.standard.set(reasoningEffort, forKey: "fvideo.reasoningEffort") }
    }

    // 24 Master Templates (P01-P12 老彭 + Z01-Z12 张圆圆)
    @Published var masterTemplates: [MasterTemplateSummary] = []
    @Published var selectedTemplateId: String = ""
    @Published var directLoadTaiwanTemplate: Bool = true

    // LibTV video model & exact LibTV settings
    @Published var models: [VideoModelSpec] = VideoModelSpec.defaults
    @Published var selectedModelId: String = "seedance_2_5"
    @Published var ratio: String = "9:16"
    @Published var duration: Int = 21
    @Published var resolution: String = "720p"
    @Published var enableSound: Bool = true
    @Published var generateCount: Int = 1
    @Published var enablePortraitCheck: Bool = true
    @Published var variantsPerRegion: Int = 1
    @Published var concurrency: Int = 2
    @Published var normalizeLoudness: Bool = false
    @Published var brandBrief: String = ""

    // ADK production state
    @Published var health = ToolHealth()
    @Published var batches: [BatchRecord] = []
    @Published var currentBatch: BatchRecord?
    @Published var adkStageLog: [ADKStageEvent] = []
    @Published var isRunningADK: Bool = false
    @Published var isLoggingInLibTV: Bool = false
    @Published var bannerNotice: String?
    @Published var bannerIsError: Bool = false
    @Published var previewVideoPath: String?

    // Pi Agent chat state
    @Published var piMessages: [PiChatMessage] = []
    @Published var piInput: String = ""
    @Published var isPiThinking: Bool = false

    // UI transient state (stored on ObservableObject for CommandLineTools SDK compatibility)
    @Published var expandedJobIds: Set<String> = []
    @Published var targetedSlot: ReferenceSlot? = nil

    // Audio preview
    @Published var isPlayingRefAudio: Bool = false
    private var audioPlayer: AVAudioPlayer?
    private var activeADKProcess: Process?

    let projectRoot: URL
    let workspaceDir: URL
    private let lockedRefsFile: URL

    init() {
        let root = Self.discoverProjectRoot()
        self.projectRoot = root
        self.workspaceDir = root.appendingPathComponent("workspace/fvideo_app", isDirectory: true)
        self.lockedRefsFile = workspaceDir.appendingPathComponent("locked_refs.json")
        try? FileManager.default.createDirectory(at: workspaceDir, withIntermediateDirectories: true)
        if let savedModel = UserDefaults.standard.string(forKey: "fvideo.selectedLLMModel"), !savedModel.isEmpty {
            self.selectedLLMModel = savedModel
        }
        if let savedEffort = UserDefaults.standard.string(forKey: "fvideo.reasoningEffort"), !savedEffort.isEmpty {
            self.reasoningEffort = savedEffort
        }
        loadLockedReferences()
        Task {
            await refreshEnvironment()
            await loadBatches()
            await loadPiHistory()
        }
    }

    static func discoverProjectRoot() -> URL {
        let fm = FileManager.default
        if let envRoot = ProcessInfo.processInfo.environment["FVIDEO_ROOT"],
           fm.fileExists(atPath: envRoot + "/backend/fvideo_engine.py") {
            return URL(fileURLWithPath: envRoot, isDirectory: true)
        }
        var dir = Bundle.main.bundleURL.resolvingSymlinksInPath().deletingLastPathComponent()
        for _ in 0..<6 {
            if fm.fileExists(atPath: dir.appendingPathComponent("backend/fvideo_engine.py").path) {
                return dir
            }
            dir.deleteLastPathComponent()
        }
        let cwd = URL(fileURLWithPath: fm.currentDirectoryPath, isDirectory: true)
        if fm.fileExists(atPath: cwd.appendingPathComponent("backend/fvideo_engine.py").path) {
            return cwd
        }
        return fm.homeDirectoryForCurrentUser.appendingPathComponent("Documents/fvideo", isDirectory: true)
    }

    var allFourReferencesLocked: Bool {
        ReferenceSlot.allCases.allSatisfy { slot in
            guard let ref = lockedRefs[slot] else { return false }
            return FileManager.default.fileExists(atPath: ref.path)
        }
    }

    var coreThreeReferencesLocked: Bool {
        let required: [ReferenceSlot] = [.protagonist, .lobby, .referenceAudio]
        return required.allSatisfy { slot in
            guard let ref = lockedRefs[slot] else { return false }
            return FileManager.default.fileExists(atPath: ref.path)
        }
    }

    var orderedSelectedRegions: [String] {
        var result: [String] = []
        for r in presetRegions where selectedRegions.contains(r.name) {
            result.append(r.name)
        }
        for c in customRegions where selectedRegions.contains(c) && !result.contains(c) {
            result.append(c)
        }
        return result
    }

    var currentModelSpec: VideoModelSpec {
        models.first(where: { $0.id == selectedModelId }) ?? VideoModelSpec.defaults[0]
    }

    var currentLLMModelSpec: LLMModelSpec {
        llmModels.first(where: { $0.id == selectedLLMModel }) ?? LLMModelSpec.defaults[0]
    }

    var activeLLMProvider: String {
        currentLLMModelSpec.provider
    }

    var llmModelsForActiveProvider: [LLMModelSpec] {
        let filtered = llmModels.filter { $0.provider == activeLLMProvider }
        return filtered.isEmpty ? llmModels : filtered
    }

    func switchLLMProvider(_ provider: String) {
        guard activeLLMProvider != provider else { return }
        if let first = llmModels.first(where: { $0.provider == provider }) {
            selectedLLMModel = first.id
            reasoningEffort = first.defaultEffort
        }
    }

    var selectedTemplate: MasterTemplateSummary? {
        guard !selectedTemplateId.isEmpty else { return nil }
        return masterTemplates.first(where: { $0.id == selectedTemplateId })
    }

    func selectMasterTemplate(_ templateId: String) {
        selectedTemplateId = templateId
        if let tpl = selectedTemplate {
            let clamped = min(currentModelSpec.maxDuration, max(currentModelSpec.minDuration, tpl.duration))
            duration = clamped
        }
    }

    var activeLLMBadgeText: String {
        let spec = currentLLMModelSpec
        if spec.provider == "codex" {
            return "Codex · \(selectedLLMModel) (\(reasoningEffort))"
        }
        let cleanId = spec.id.replacingOccurrences(of: "agy:", with: "")
        if spec.efforts.isEmpty {
            return "AG 反重力 · \(cleanId)"
        }
        return "AG 反重力 · \(cleanId) (\(reasoningEffort))"
    }

    func syncVideoParamsForSelectedModel() {
        let spec = currentModelSpec
        if !spec.resolutions.contains(resolution) {
            resolution = spec.defaultResolution
        }
        if !spec.ratios.contains(ratio) {
            ratio = spec.ratios.contains("9:16") ? "9:16" : (spec.ratios.first ?? "9:16")
        }
        if duration < spec.minDuration { duration = spec.minDuration }
        if duration > spec.maxDuration { duration = spec.maxDuration }
        if !spec.counts.contains(generateCount) {
            generateCount = spec.counts.first ?? 1
        }
    }

    func syncReasoningEffortForSelectedLLM() {
        let spec = currentLLMModelSpec
        if !spec.efforts.isEmpty && !spec.efforts.contains(reasoningEffort) {
            reasoningEffort = spec.defaultEffort
        }
    }

    // MARK: - Reference Locking

    func setReference(slot: ReferenceSlot, sourceURL: URL) {
        let refsDir = workspaceDir.appendingPathComponent("locked_refs", isDirectory: true)
        try? FileManager.default.createDirectory(at: refsDir, withIntermediateDirectories: true)
        let ext = sourceURL.pathExtension.isEmpty ? (slot.isAudio ? "mp3" : "png") : sourceURL.pathExtension
        let dest = refsDir.appendingPathComponent("\(slot.rawValue).\(ext)")
        do {
            if FileManager.default.fileExists(atPath: dest.path) {
                try FileManager.default.removeItem(at: dest)
            }
            try FileManager.default.copyItem(at: sourceURL, to: dest)
            lockedRefs[slot] = LockedReference(
                path: dest.path,
                filename: sourceURL.lastPathComponent,
                durationSec: nil,
                warning: nil
            )
            saveLockedReferences()
            if slot.isAudio {
                stopAudioPreview()
                Task { await probeReferenceAudio(path: dest.path) }
            }
            showNotice("已锁定「\(slot.title)」：\(sourceURL.lastPathComponent)", isError: false)
        } catch {
            showNotice("锁定「\(slot.title)」失败：\(error.localizedDescription)", isError: true)
        }
    }

    func clearReference(slot: ReferenceSlot) {
        if slot.isAudio { stopAudioPreview() }
        lockedRefs.removeValue(forKey: slot)
        saveLockedReferences()
    }

    func toggleAudioPreview() {
        if isPlayingRefAudio {
            stopAudioPreview()
            return
        }
        guard let path = lockedRefs[.referenceAudio]?.path else { return }
        do {
            let player = try AVAudioPlayer(contentsOf: URL(fileURLWithPath: path))
            player.play()
            audioPlayer = player
            isPlayingRefAudio = true
            let dur = player.duration
            Task {
                try? await Task.sleep(nanoseconds: UInt64((dur + 0.2) * 1_000_000_000))
                if self.audioPlayer === player && !player.isPlaying {
                    self.isPlayingRefAudio = false
                }
            }
        } catch {
            showNotice("音频试听失败：\(error.localizedDescription)", isError: true)
        }
    }

    func stopAudioPreview() {
        audioPlayer?.stop()
        audioPlayer = nil
        isPlayingRefAudio = false
    }

    private func loadLockedReferences() {
        guard let data = try? Data(contentsOf: lockedRefsFile),
              let raw = try? JSONDecoder().decode([String: LockedReference].self, from: data) else { return }
        var loaded: [ReferenceSlot: LockedReference] = [:]
        for (k, v) in raw {
            if let slot = ReferenceSlot(rawValue: k), FileManager.default.fileExists(atPath: v.path) {
                loaded[slot] = v
            }
        }
        lockedRefs = loaded
    }

    private func saveLockedReferences() {
        var raw: [String: LockedReference] = [:]
        for (k, v) in lockedRefs { raw[k.rawValue] = v }
        if let data = try? JSONEncoder().encode(raw) {
            try? data.write(to: lockedRefsFile, options: .atomic)
        }
    }

    // MARK: - Region Selection

    func toggleRegion(_ name: String) {
        if selectedRegions.contains(name) {
            selectedRegions.remove(name)
        } else {
            selectedRegions.insert(name)
        }
    }

    func addCustomRegion() {
        let trimmed = customRegionInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !presetRegions.contains(where: { $0.name == trimmed }) && !customRegions.contains(trimmed) {
            customRegions.append(trimmed)
        }
        selectedRegions.insert(trimmed)
        customRegionInput = ""
    }

    // MARK: - Subprocess Helpers

    private func enrichedEnvironment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extra = "\(home)/.local/bin:\(home)/.libtv:/opt/homebrew/bin:/usr/local/bin"
        env["PATH"] = "\(extra):\(env["PATH"] ?? "/usr/bin:/bin")"
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    private func pythonExecutable() -> String {
        let fm = FileManager.default
        let candidates = [
            projectRoot.appendingPathComponent(".venv/bin/python").path,
            projectRoot.appendingPathComponent(".venv-platform/bin/python").path,
            "/opt/homebrew/bin/python3.12",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3"
        ]
        for c in candidates {
            if fm.isExecutableFile(atPath: c) {
                return c
            }
        }
        return "/usr/bin/python3"
    }

    private func nodeExecutable() -> String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        for c in ["\(home)/.local/bin/node", "/opt/homebrew/bin/node", "/usr/local/bin/node"] {
            if FileManager.default.isExecutableFile(atPath: c) { return c }
        }
        return "/usr/local/bin/node"
    }

    private func streamProcess(
        executable: String,
        arguments: [String],
        registerAsADK: Bool = false,
        onLine: @escaping @MainActor (String) -> Void
    ) async -> Int32 {
        await withCheckedContinuation { continuation in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: executable)
            proc.arguments = arguments
            proc.currentDirectoryURL = projectRoot
            proc.environment = enrichedEnvironment()

            let stdoutPipe = Pipe()
            let stderrPipe = Pipe()
            proc.standardOutput = stdoutPipe
            proc.standardError = stderrPipe

            if registerAsADK {
                Task { @MainActor in self.activeADKProcess = proc }
            }

            let bufferQueue = DispatchQueue(label: "fvideo.ndjson.reader")
            var buffer = Data()

            stdoutPipe.fileHandleForReading.readabilityHandler = { handle in
                let chunk = handle.availableData
                guard !chunk.isEmpty else { return }
                bufferQueue.async {
                    buffer.append(chunk)
                    while let range = buffer.firstRange(of: Data([0x0A])) {
                        let lineData = buffer.subdata(in: 0..<range.lowerBound)
                        buffer.removeSubrange(0...range.lowerBound)
                        if let line = String(data: lineData, encoding: .utf8), !line.trimmingCharacters(in: .whitespaces).isEmpty {
                            Task { @MainActor in onLine(line) }
                        }
                    }
                }
            }

            proc.terminationHandler = { process in
                stdoutPipe.fileHandleForReading.readabilityHandler = nil
                let remaining = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                bufferQueue.sync {
                    if !remaining.isEmpty { buffer.append(remaining) }
                    if !buffer.isEmpty, let rest = String(data: buffer, encoding: .utf8) {
                        for line in rest.components(separatedBy: .newlines) where !line.trimmingCharacters(in: .whitespaces).isEmpty {
                            Task { @MainActor in onLine(line) }
                        }
                    }
                }
                if registerAsADK {
                    Task { @MainActor in self.activeADKProcess = nil }
                }
                continuation.resume(returning: process.terminationStatus)
            }

            do {
                try proc.run()
            } catch {
                Task { @MainActor in
                    self.showNotice("启动底层引擎失败：\(error.localizedDescription)", isError: true)
                }
                continuation.resume(returning: -1)
            }
        }
    }

    // MARK: - Environment & Audio Probe

    func refreshEnvironment() async {
        let engine = projectRoot.appendingPathComponent("backend/fvideo_engine.py").path
        _ = await streamProcess(executable: pythonExecutable(), arguments: [engine, "env-check"]) { [weak self] line in
            self?.handleEngineLine(line)
        }
    }

    func probeReferenceAudio(path: String) async {
        let engine = projectRoot.appendingPathComponent("backend/fvideo_engine.py").path
        _ = await streamProcess(executable: pythonExecutable(), arguments: [engine, "probe-audio", "--path", path]) { [weak self] line in
            self?.handleEngineLine(line)
        }
    }

    func triggerLibTVLogin() {
        guard !isLoggingInLibTV else { return }
        isLoggingInLibTV = true
        showNotice("正在打开 LibTV 浏览器登录页，请在浏览器完成授权…", isError: false)
        Task {
            let engine = projectRoot.appendingPathComponent("backend/fvideo_engine.py").path
            _ = await streamProcess(executable: pythonExecutable(), arguments: [engine, "libtv-login"]) { [weak self] line in
                self?.handleEngineLine(line)
            }
            self.isLoggingInLibTV = false
            await self.refreshEnvironment()
        }
    }

    func loadBatches() async {
        let engine = projectRoot.appendingPathComponent("backend/fvideo_engine.py").path
        _ = await streamProcess(executable: pythonExecutable(), arguments: [engine, "list-batches"]) { [weak self] line in
            self?.handleEngineLine(line)
        }
    }

    // MARK: - Google ADK Production Actions

    func launchADKProduction(planOnly: Bool = false) {
        guard !isRunningADK else { return }
        if !planOnly && !coreThreeReferencesLocked {
            showNotice("请至少上传并锁定 3 份核心参考（花花、大厅、参考音频；4素材提示词再补门头）；如需先看文案，请点紫色「先看文案」按钮", isError: true)
            return
        }
        let regions = orderedSelectedRegions
        guard !regions.isEmpty else {
            showNotice("请至少选择 1 个目标地区", isError: true)
            return
        }

        let refsMap: [String: String] = [
            "protagonist": lockedRefs[.protagonist]?.path ?? "",
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]

        let cfg: [String: Any] = [
            "references": refsMap,
            "regions": regions,
            "variants_per_region": variantsPerRegion,
            "template_id": selectedTemplateId,
            "direct_load_taiwan_template": directLoadTaiwanTemplate,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "duration": duration,
            "ratio": ratio,
            "model_id": selectedModelId,
            "resolution": resolution,
            "enable_sound": enableSound,
            "count": generateCount,
            "enable_portrait_check": enablePortraitCheck,
            "concurrency": concurrency,
            "brand_brief": brandBrief,
            "normalize_loudness": normalizeLoudness,
            "plan_only": planOnly
        ]

        let cfgFile = workspaceDir.appendingPathComponent("last_run_config.json")
        guard let data = try? JSONSerialization.data(withJSONObject: cfg, options: [.prettyPrinted]) else { return }
        try? data.write(to: cfgFile, options: .atomic)

        isRunningADK = true
        adkStageLog = []
        showNotice(
            planOnly
                ? "Google ADK 工作流已启动：正在为 \(regions.count) 个地区并发生成文案与提示词…"
                : "Google ADK 量产工作流已启动：\(regions.count) 个地区一键导演 → 批量生视频…",
            isError: false
        )

        Task {
            let engine = projectRoot.appendingPathComponent("backend/fvideo_engine.py").path
            let code = await streamProcess(
                executable: pythonExecutable(),
                arguments: [engine, "plan-and-run", "--config", cfgFile.path],
                registerAsADK: true
            ) { [weak self] line in
                self?.handleEngineLine(line)
            }
            self.isRunningADK = false
            await self.loadBatches()
            if code != 0 && !(self.bannerIsError) {
                self.showNotice("Google ADK 批次未完全成功，请查看任务卡片提示", isError: true)
            }
        }
    }

    func runCurrentBatchVideos(onlyJobId: String? = nil) {
        guard !isRunningADK, let batch = currentBatch else { return }
        guard coreThreeReferencesLocked else {
            showNotice("请至少在左侧上传并锁定 3 份核心参考（花花、大厅、参考音频；4素材提示词另需门头），再点击生成视频", isError: true)
            return
        }
        isRunningADK = true

        // Save any manual script/prompt edits before executing
        var edits: [String: [String: String]] = [:]
        for job in batch.jobs {
            edits[job.id] = [
                "copywriting": job.copywriting,
                "video_prompt": job.videoPrompt
            ]
        }
        let editsFile = workspaceDir.appendingPathComponent("batch_edits_\(batch.id).json")
        if let data = try? JSONSerialization.data(withJSONObject: edits) {
            try? data.write(to: editsFile, options: .atomic)
        }

        let refsMap: [String: String] = [
            "protagonist": lockedRefs[.protagonist]?.path ?? "",
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]
        let refsFile = workspaceDir.appendingPathComponent("batch_refs_\(batch.id).json")
        if let rData = try? JSONSerialization.data(withJSONObject: refsMap) {
            try? rData.write(to: refsFile, options: .atomic)
        }

        var args = [
            projectRoot.appendingPathComponent("backend/fvideo_engine.py").path,
            "run-existing",
            "--batch-id",
            batch.id,
            "--edits",
            editsFile.path,
            "--refs",
            refsFile.path
        ]
        if let jid = onlyJobId {
            args.append(contentsOf: ["--job-id", jid])
        }

        showNotice("正在通过 Google ADK 引擎提交/恢复 LibTV 批量生视频（含防重缓存）…", isError: false)
        Task {
            _ = await streamProcess(executable: pythonExecutable(), arguments: args, registerAsADK: true) { [weak self] line in
                self?.handleEngineLine(line)
            }
            self.isRunningADK = false
            await self.loadBatches()
        }
    }

    func stopRunningADK() {
        activeADKProcess?.terminate()
        activeADKProcess = nil
        isRunningADK = false
        showNotice("已停止本地任务流（已提交到 LibTV 的任务可通过「恢复核对」继续下载，不会重复扣费）", isError: false)
    }

    // MARK: - Pi Agent Conversation Harness

    func loadPiHistory() async {
        let harness = projectRoot.appendingPathComponent("pi_agent/pi_director_harness.mjs").path
        _ = await streamProcess(executable: nodeExecutable(), arguments: [harness, "history"]) { [weak self] line in
            self?.handlePiLine(line)
        }
    }

    func resetPiContext() {
        Task {
            let harness = projectRoot.appendingPathComponent("pi_agent/pi_director_harness.mjs").path
            _ = await streamProcess(executable: nodeExecutable(), arguments: [harness, "reset"]) { [weak self] line in
                self?.handlePiLine(line)
            }
            self.piMessages = []
            self.showNotice("已清空 Pi Agent 对话上下文", isError: false)
        }
    }

    func sendPiMessage(_ overrideText: String? = nil) {
        let text = (overrideText ?? piInput).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !isPiThinking else { return }
        if overrideText == nil { piInput = "" }

        let optimistic = PiChatMessage(
            id: "local_\(UUID().uuidString)",
            role: "user",
            text: text,
            timestamp: ISO8601DateFormatter().string(from: Date()),
            toolCalls: []
        )
        piMessages.append(optimistic)
        isPiThinking = true

        let contextDict: [String: Any] = [
            "locked_references": ReferenceSlot.allCases.reduce(into: [String: String]()) { acc, slot in
                acc[slot.title] = lockedRefs[slot]?.filename ?? "未上传"
            },
            "all_four_locked": allFourReferencesLocked,
            "core_three_locked": coreThreeReferencesLocked,
            "selected_template_id": selectedTemplateId,
            "available_template_count": masterTemplates.count,
            "selected_regions": orderedSelectedRegions,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "ratio": ratio,
            "duration": duration,
            "model_id": selectedModelId,
            "resolution": resolution,
            "enable_sound": enableSound,
            "count": generateCount,
            "enable_portrait_check": enablePortraitCheck,
            "variants_per_region": variantsPerRegion,
            "brand_brief": brandBrief,
            "libtv_logged_in": health.libtvLoggedIn
        ]

        let payload: [String: Any] = [
            "message": text,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "workspace_context": contextDict
        ]
        let payloadFile = workspaceDir.appendingPathComponent("pi_chat_payload.json")
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted]) else {
            isPiThinking = false
            return
        }
        try? data.write(to: payloadFile, options: .atomic)

        Task {
            let harness = projectRoot.appendingPathComponent("pi_agent/pi_director_harness.mjs").path
            _ = await streamProcess(
                executable: nodeExecutable(),
                arguments: [harness, "chat", "--payload", payloadFile.path]
            ) { [weak self] line in
                self?.handlePiLine(line)
            }
            self.isPiThinking = false
        }
    }

    // MARK: - Event Parsers

    private func handleEngineLine(_ line: String) {
        guard let data = line.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let event = obj["event"] as? String else { return }

        switch event {
        case "env_check":
            if let tools = obj["tools"] as? [String: Any] {
                if let adk = tools["adk"] as? [String: Any] {
                    health.adkReady = (adk["available"] as? Bool) ?? false
                    health.adkVersion = (adk["version"] as? String) ?? ""
                }
                if let pi = tools["pi"] as? [String: Any] {
                    health.piReady = (pi["available"] as? Bool) ?? false
                }
                if let codex = tools["codex"] as? [String: Any] {
                    health.codexReady = (codex["available"] as? Bool) ?? false
                }
                if let agy = tools["agy"] as? [String: Any] {
                    health.agyReady = (agy["available"] as? Bool) ?? false
                }
                if let ff = tools["ffmpeg"] as? [String: Any] {
                    health.ffmpegReady = (ff["available"] as? Bool) ?? false
                }
                if let libtv = tools["libtv"] as? [String: Any] {
                    health.libtvInstalled = (libtv["installed"] as? Bool) ?? false
                    health.libtvLoggedIn = (libtv["logged_in"] as? Bool) ?? false
                    health.libtvDetail = (libtv["detail"] as? String) ?? ""
                }
            }
            if let outDir = obj["outputs_dir"] as? String {
                health.outputsDir = outDir
            }
            if let rawRegions = obj["regions"],
               let rData = try? JSONSerialization.data(withJSONObject: rawRegions),
               let decoded = try? JSONDecoder().decode([RegionOption].self, from: rData),
               !decoded.isEmpty {
                presetRegions = decoded
            }
            if let rawLLM = obj["llm_models"],
               let lData = try? JSONSerialization.data(withJSONObject: rawLLM),
               let decoded = try? JSONDecoder().decode([LLMModelSpec].self, from: lData),
               !decoded.isEmpty {
                llmModels = decoded
                if !decoded.contains(where: { $0.id == selectedLLMModel }) {
                    selectedLLMModel = decoded[0].id
                }
                syncReasoningEffortForSelectedLLM()
            }
            if let rawTemplates = obj["master_templates"],
               let tData = try? JSONSerialization.data(withJSONObject: rawTemplates),
               let decoded = try? JSONDecoder().decode([MasterTemplateSummary].self, from: tData) {
                masterTemplates = decoded
            }
            if let rawModels = obj["models"],
               let mData = try? JSONSerialization.data(withJSONObject: rawModels),
               let decoded = try? JSONDecoder().decode([VideoModelSpec].self, from: mData),
               !decoded.isEmpty {
                models = decoded
                syncVideoParamsForSelectedModel()
            }

        case "audio_probe":
            if let meta = obj["meta"] as? [String: Any],
               let dur = meta["duration_sec"] as? Double,
               var ref = lockedRefs[.referenceAudio] {
                ref.durationSec = dur
                ref.warning = obj["warning"] as? String
                lockedRefs[.referenceAudio] = ref
                saveLockedReferences()
            }

        case "libtv_login_result":
            let ok = (obj["ok"] as? Bool) ?? false
            showNotice(ok ? "LibTV 登录成功，可一键批量生视频！" : "LibTV 登录未完成，请重试", isError: !ok)

        case "adk_stage":
            let agent = (obj["agent"] as? String) ?? "ADK"
            let msg = (obj["message"] as? String) ?? ""
            let ts = (obj["ts"] as? String) ?? ""
            adkStageLog.append(ADKStageEvent(agent: agent, message: msg, timestamp: ts))
            if adkStageLog.count > 40 { adkStageLog.removeFirst(adkStageLog.count - 40) }

        case "status":
            if let msg = obj["message"] as? String {
                adkStageLog.append(ADKStageEvent(agent: "LibtvBatch", message: msg, timestamp: (obj["ts"] as? String) ?? ""))
            }

        case "plan_ready", "batch_done":
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                currentBatch = decoded
                upsertBatch(decoded)
                if event == "batch_done" {
                    let doneCount = decoded.jobs.filter { $0.status == "done" }.count
                    if let firstVideo = decoded.jobs.first(where: { $0.outputPath != nil })?.outputPath {
                        previewVideoPath = firstVideo
                    }
                    if decoded.status == "planned" {
                        for job in decoded.jobs.prefix(4) {
                            expandedJobIds.insert(job.id)
                        }
                        showNotice("已生成 \(decoded.jobs.count) 条地区文案与提示词（未扣费），可在中间直接查看与微调，满意后点「一键批量生视频」", isError: false)
                    } else if doneCount == decoded.jobs.count {
                        showNotice("批量出片完成！共 \(doneCount) 条视频已保存并通过交付体检", isError: false)
                    } else {
                        showNotice("批次结束：成功 \(doneCount)/\(decoded.jobs.count) 条，失败项可单独重试或核对", isError: doneCount == 0)
                    }
                }
            }

        case "job_update":
            if let rawJob = obj["job"],
               let jData = try? JSONSerialization.data(withJSONObject: rawJob),
               let decodedJob = try? JSONDecoder().decode(BatchJob.self, from: jData) {
                if var batch = currentBatch, let idx = batch.jobs.firstIndex(where: { $0.id == decodedJob.id }) {
                    batch.jobs[idx] = decodedJob
                    currentBatch = batch
                    upsertBatch(batch)
                    if let path = decodedJob.outputPath, previewVideoPath == nil {
                        previewVideoPath = path
                    }
                }
            }

        case "batches":
            if let rawBatches = obj["batches"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatches),
               let decoded = try? JSONDecoder().decode([BatchRecord].self, from: bData) {
                batches = decoded
                if let currentId = currentBatch?.id, let refreshed = decoded.first(where: { $0.id == currentId }) {
                    currentBatch = refreshed
                } else if currentBatch == nil {
                    currentBatch = decoded.first
                }
            }

        case "error":
            if let msg = obj["message"] as? String {
                showNotice(msg, isError: true)
            }

        default:
            break
        }
    }

    private func handlePiLine(_ line: String) {
        guard let data = line.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let event = obj["event"] as? String else { return }

        switch event {
        case "history":
            if let raw = obj["messages"],
               let mData = try? JSONSerialization.data(withJSONObject: raw),
               let decoded = try? JSONDecoder().decode([PiChatMessage].self, from: mData) {
                piMessages = decoded
            }

        case "ui_action":
            applyPiAction(obj)

        case "assistant_reply":
            if let rawMsg = obj["message"],
               let mData = try? JSONSerialization.data(withJSONObject: rawMsg),
               let decoded = try? JSONDecoder().decode(PiChatMessage.self, from: mData) {
                piMessages.append(decoded)
            }

        case "error":
            let msg = (obj["message"] as? String) ?? "Pi Agent 对话失败"
            piMessages.append(
                PiChatMessage(
                    id: "err_\(UUID().uuidString)",
                    role: "system",
                    text: "错误：\(msg)",
                    timestamp: ISO8601DateFormatter().string(from: Date()),
                    toolCalls: []
                )
            )
            showNotice(msg, isError: true)

        default:
            break
        }
    }

    private func applyPiAction(_ actionObj: [String: Any]) {
        guard let type = actionObj["type"] as? String,
              let payload = actionObj["payload"] as? [String: Any] else { return }
        switch type {
        case "update_settings":
            if let brief = payload["brand_brief"] as? String {
                brandBrief = brief
            }
            if let regions = payload["regions"] as? [String], !regions.isEmpty {
                selectedRegions = Set(regions)
                for r in regions where !presetRegions.contains(where: { $0.name == r }) && !customRegions.contains(r) {
                    customRegions.append(r)
                }
            }
            if let tid = payload["template_id"] as? String {
                let norm = tid.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
                if norm.isEmpty || masterTemplates.contains(where: { $0.id == norm }) {
                    selectMasterTemplate(norm)
                }
            }
            if let llmRaw = payload["llm_model"] as? String {
                let norm = llmRaw.trimmingCharacters(in: .whitespacesAndNewlines)
                if let matched = llmModels.first(where: {
                    $0.id == norm || $0.id == "agy:\(norm)" || $0.id.replacingOccurrences(of: "agy:", with: "") == norm
                }) {
                    selectedLLMModel = matched.id
                    syncReasoningEffortForSelectedLLM()
                }
            }
            if let eff = payload["reasoning_effort"] as? String {
                let low = eff.lowercased()
                if currentLLMModelSpec.efforts.contains(low) || LLMModelSpec.allCodexEfforts.contains(low) {
                    reasoningEffort = low
                    syncReasoningEffortForSelectedLLM()
                }
            }
            if let mid = payload["model_id"] as? String, models.contains(where: { $0.id == mid }) {
                selectedModelId = mid
                syncVideoParamsForSelectedModel()
            }
            if let r = payload["ratio"] as? String {
                let norm = r.lowercased() == "auto" ? "adaptive" : r
                if currentModelSpec.ratios.contains(norm) {
                    ratio = norm
                }
            }
            if let res = payload["resolution"] as? String,
               let matched = currentModelSpec.resolutions.first(where: { $0.lowercased() == res.lowercased() }) {
                resolution = matched
            }
            if let d = payload["duration"] as? Int, (currentModelSpec.minDuration...currentModelSpec.maxDuration).contains(d) {
                duration = d
            }
            if let snd = payload["enable_sound"] as? Bool {
                enableSound = snd
            }
            if let cnt = payload["count"] as? Int, currentModelSpec.counts.contains(cnt) {
                generateCount = cnt
            }
            if let pc = payload["enable_portrait_check"] as? Bool {
                enablePortraitCheck = pc
            }
            if let v = payload["variants_per_region"] as? Int, (1...3).contains(v) {
                variantsPerRegion = v
            }
            showNotice("Pi Agent 已同步更新工作台模型、地区与配置", isError: false)

        case "update_job_script":
            if let jobId = payload["job_id"] as? String,
               var batch = currentBatch,
               let idx = batch.jobs.firstIndex(where: { $0.id == jobId }) {
                if let copy = payload["copywriting"] as? String {
                    batch.jobs[idx].copywriting = copy
                }
                if let prompt = payload["video_prompt"] as? String {
                    batch.jobs[idx].videoPrompt = prompt
                }
                currentBatch = batch
                upsertBatch(batch)
                showNotice("Pi Agent 已更新「\(batch.jobs[idx].region)」文案与提示词", isError: false)
            }

        case "launch_adk":
            if let brief = payload["brand_brief"] as? String, !brief.isEmpty {
                brandBrief = brief
            }
            if let regions = payload["regions"] as? [String], !regions.isEmpty {
                selectedRegions = Set(regions)
            }
            let planOnly = (payload["plan_only"] as? Bool) ?? false
            launchADKProduction(planOnly: planOnly)

        default:
            break
        }
    }

    private func upsertBatch(_ batch: BatchRecord) {
        if let idx = batches.firstIndex(where: { $0.id == batch.id }) {
            batches[idx] = batch
        } else {
            batches.insert(batch, at: 0)
        }
    }

    func showNotice(_ text: String, isError: Bool) {
        bannerNotice = text
        bannerIsError = isError
    }

    func openOutputsInFinder() {
        let dir = health.outputsDir.isEmpty
            ? workspaceDir.appendingPathComponent("outputs").path
            : health.outputsDir
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(URL(fileURLWithPath: dir))
    }

    func revealInFinder(path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }
}
