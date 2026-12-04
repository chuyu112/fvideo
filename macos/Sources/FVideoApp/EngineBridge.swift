import AVFoundation
import AppKit
import Foundation
import SwiftUI

@MainActor
final class AppViewModel: ObservableObject {
    // 4 locked references (3-ref & 4-ref prompts both auto-compatible)
    @Published var lockedRefs: [ReferenceSlot: LockedReference] = [:]

    // Region & video config
    @Published var presetRegions: [RegionOption] = RegionOption.fallbackPresets
    @Published var customRegions: [String] = []
    @Published var selectedRegions: Set<String> = ["台湾", "新加坡", "香港"]
    @Published var customRegionInput: String = ""

    // Microkernel hot-swappable LLM model & reasoning effort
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
    @Published var minDurationSetting: Int = 25
    @Published var duration: Int = 28
    @Published var autoDuration: Bool = true
    @Published var resolution: String = "720p"
    @Published var enableSound: Bool = true
    @Published var generateCount: Int = 1
    @Published var enablePortraitCheck: Bool = true
    @Published var variantsPerRegion: Int = 1
    @Published var concurrency: Int = 2
    @Published var normalizeLoudness: Bool = false
    @Published var brandBrief: String = ""

    // Microkernel production state
    @Published var health = ToolHealth()
    @Published var batches: [BatchRecord] = []
    @Published var currentBatch: BatchRecord?
    @Published var adkStageLog: [ADKStageEvent] = []
    @Published var isRunningADK: Bool = false
    @Published var isLoggingInLibTV: Bool = false
    @Published var bannerNotice: String?
    @Published var bannerIsError: Bool = false
    @Published var previewVideoPath: String?

    // Microkernel Director Chat state (ContextCompiler + Bounded Memory)
    @Published var piMessages: [PiChatMessage] = []
    @Published var piInput: String = ""
    @Published var isPiThinking: Bool = false

    // UI transient state
    @Published var expandedJobIds: Set<String> = []
    @Published var targetedSlot: ReferenceSlot? = nil

    // Audio preview
    @Published var isPlayingRefAudio: Bool = false
    private var audioPlayer: AVAudioPlayer?

    // Microkernel Control Plane HTTP/SSE connection
    let projectRoot: URL
    let workspaceDir: URL
    let serverBaseURL: URL
    private let lockedRefsFile: URL
    private var managedServerProcess: Process?
    private var sseTask: Task<Void, Never>?
    private var activeRunId: String?
    private var activeRunPollTask: Task<Void, Never>?

    private lazy var apiSession: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 300
        cfg.timeoutIntervalForResource = 900
        return URLSession(configuration: cfg)
    }()

    init() {
        let root = Self.discoverProjectRoot()
        self.projectRoot = root
        self.workspaceDir = root.appendingPathComponent("workspace/fvideo_app", isDirectory: true)
        self.lockedRefsFile = workspaceDir.appendingPathComponent("locked_refs.json")
        let envURL = ProcessInfo.processInfo.environment["FVIDEO_SERVER_URL"]?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if let raw = envURL, !raw.isEmpty, let parsed = URL(string: raw) {
            self.serverBaseURL = parsed
        } else {
            self.serverBaseURL = URL(string: "http://127.0.0.1:18765")!
        }

        try? FileManager.default.createDirectory(at: workspaceDir, withIntermediateDirectories: true)
        if let savedModel = UserDefaults.standard.string(forKey: "fvideo.selectedLLMModel"), !savedModel.isEmpty {
            self.selectedLLMModel = savedModel
        }
        if let savedEffort = UserDefaults.standard.string(forKey: "fvideo.reasoningEffort"), !savedEffort.isEmpty {
            self.reasoningEffort = savedEffort
        }
        loadLockedReferences()

        NotificationCenter.default.addObserver(
            forName: NSApplication.willTerminateNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.shutdownManagedServer()
            }
        }

        Task {
            await ensureMicrokernelServerRunning()
            await refreshEnvironment()
            await loadBatches()
            await loadPiHistory()
            startEventStream()
        }
    }

    static func discoverProjectRoot() -> URL {
        let fm = FileManager.default
        if let envRoot = ProcessInfo.processInfo.environment["FVIDEO_ROOT"],
           fm.fileExists(atPath: envRoot + "/server/app.py") {
            return URL(fileURLWithPath: envRoot, isDirectory: true)
        }
        var dir = Bundle.main.bundleURL.resolvingSymlinksInPath().deletingLastPathComponent()
        for _ in 0..<6 {
            if fm.fileExists(atPath: dir.appendingPathComponent("server/app.py").path) {
                return dir
            }
            dir.deleteLastPathComponent()
        }
        let cwd = URL(fileURLWithPath: fm.currentDirectoryPath, isDirectory: true)
        if fm.fileExists(atPath: cwd.appendingPathComponent("server/app.py").path) {
            return cwd
        }
        return fm.homeDirectoryForCurrentUser.appendingPathComponent("Documents/fvideo", isDirectory: true)
    }

    private func shutdownManagedServer() {
        sseTask?.cancel()
        sseTask = nil
        activeRunPollTask?.cancel()
        activeRunPollTask = nil
        if let proc = managedServerProcess, proc.isRunning {
            proc.terminate()
        }
        managedServerProcess = nil
    }

    // MARK: - Computed Properties & Sync Helpers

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
            if autoDuration {
                if minDurationSetting > clamped { minDurationSetting = clamped }
                if duration < clamped { duration = clamped }
            } else {
                duration = clamped
            }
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
        if minDurationSetting < spec.minDuration { minDurationSetting = spec.minDuration }
        if minDurationSetting > duration { minDurationSetting = duration }
        generateCount = 1
        variantsPerRegion = min(20, max(1, variantsPerRegion))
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

    // MARK: - Microkernel Control Plane Lifecycle & HTTP Helpers

    private func enrichedEnvironment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extra = "\(home)/.local/bin:\(home)/.libtv:/opt/homebrew/bin:/usr/local/bin"
        env["PATH"] = "\(extra):\(env["PATH"] ?? "/usr/bin:/bin")"
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    private func platformPythonExecutable() -> String {
        let fm = FileManager.default
        let candidates = [
            projectRoot.appendingPathComponent(".venv-platform/bin/python").path,
            "/opt/homebrew/bin/python3.12",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3"
        ]
        for c in candidates where fm.isExecutableFile(atPath: c) {
            return c
        }
        return "/usr/bin/python3"
    }

    private func pingServerHealth() async -> Bool {
        var req = URLRequest(url: serverBaseURL.appendingPathComponent("api/v1/health"))
        req.timeoutInterval = 2.0
        do {
            let (_, resp) = try await URLSession.shared.data(for: req)
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                return true
            }
        } catch {
            // not running yet
        }
        return false
    }

    func ensureMicrokernelServerRunning() async {
        if await pingServerHealth() {
            return
        }
        guard serverBaseURL.host == "127.0.0.1" || serverBaseURL.host == "localhost" else {
            showNotice("无法连接远程微内核控制面：\(serverBaseURL.absoluteString)", isError: true)
            return
        }
        if managedServerProcess == nil || !(managedServerProcess?.isRunning ?? false) {
            let port = serverBaseURL.port ?? 18765
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: platformPythonExecutable())
            proc.arguments = [
                "-m", "uvicorn", "server.app:app",
                "--host", "127.0.0.1",
                "--port", "\(port)",
                "--log-level", "warning"
            ]
            proc.currentDirectoryURL = projectRoot
            proc.environment = enrichedEnvironment()
            let logFile = workspaceDir.appendingPathComponent("microkernel_server.log")
            FileManager.default.createFile(atPath: logFile.path, contents: nil)
            if let handle = try? FileHandle(forWritingTo: logFile) {
                handle.seekToEndOfFile()
                proc.standardOutput = handle
                proc.standardError = handle
            }
            do {
                try proc.run()
                managedServerProcess = proc
            } catch {
                showNotice("启动本地微内核服务失败：\(error.localizedDescription)", isError: true)
                return
            }
        }

        for _ in 0..<40 {
            if await pingServerHealth() {
                return
            }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        showNotice("本地微内核控制面启动超时，请查看 workspace/fvideo_app/microkernel_server.log", isError: true)
    }

    private func apiRequest(
        method: String,
        path: String,
        body: [String: Any]? = nil
    ) async throws -> [String: Any] {
        let cleanPath = path.hasPrefix("/") ? String(path.dropFirst()) : path
        let url = serverBaseURL.appendingPathComponent(cleanPath)
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await apiSession.data(for: req)
        guard let http = resp as? HTTPURLResponse else {
            throw URLError(.badServerResponse)
        }
        let parsed = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
        if !(200...299).contains(http.statusCode) {
            let detail = (parsed["detail"] as? String)
                ?? (parsed["error"] as? String)
                ?? String(data: data, encoding: .utf8)
                ?? "HTTP \(http.statusCode)"
            throw NSError(domain: "FVideoMicrokernel", code: http.statusCode, userInfo: [NSLocalizedDescriptionKey: detail])
        }
        return parsed
    }

    // MARK: - Live SSE Event Stream (/api/v1/events/stream)

    private func startEventStream() {
        sseTask?.cancel()
        sseTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled {
                do {
                    var req = URLRequest(url: self.serverBaseURL.appendingPathComponent("api/v1/events/stream"))
                    req.timeoutInterval = 3600
                    let (bytes, resp) = try await self.apiSession.bytes(for: req)
                    guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
                        try? await Task.sleep(nanoseconds: 2_000_000_000)
                        continue
                    }
                    for try await line in bytes.lines {
                        if Task.isCancelled { break }
                        guard line.hasPrefix("data:") else { continue }
                        let jsonStr = String(line.dropFirst(5)).trimmingCharacters(in: .whitespaces)
                        if !jsonStr.isEmpty {
                            await self.handleSSETrace(jsonStr)
                        }
                    }
                } catch {
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                }
            }
        }
    }

    private func handleSSETrace(_ jsonStr: String) async {
        guard let data = jsonStr.data(using: .utf8),
              let ev = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let eventType = ev["event_type"] as? String else { return }

        let runId = (ev["run_id"] as? String) ?? ""
        let nodeName = (ev["node_name"] as? String) ?? "kernel"
        let ts = (ev["ts"] as? String) ?? ""
        let detail = (ev["detail"] as? [String: Any]) ?? [:]

        switch eventType {
        case "studio_stage":
            if let msg = detail["message"] as? String {
                adkStageLog.append(ADKStageEvent(agent: nodeName, message: msg, timestamp: ts))
                if adkStageLog.count > 40 { adkStageLog.removeFirst(adkStageLog.count - 40) }
            }

        case "job_update":
            if let rawJob = detail["job"],
               let jData = try? JSONSerialization.data(withJSONObject: rawJob),
               let decodedJob = try? JSONDecoder().decode(BatchJob.self, from: jData) {
                if var batch = currentBatch, batch.id == runId,
                   let idx = batch.jobs.firstIndex(where: { $0.id == decodedJob.id }) {
                    batch.jobs[idx] = decodedJob
                    currentBatch = batch
                    upsertBatch(batch)
                    if let path = decodedJob.outputPath, previewVideoPath == nil {
                        previewVideoPath = path
                    }
                }
            }

        case "plan_ready":
            if runId == activeRunId || currentBatch?.id == runId {
                await refreshBatch(runId: runId, expandPlanned: true)
            }

        case "run_completed", "run_escalated":
            if runId == activeRunId || currentBatch?.id == runId {
                await refreshBatch(runId: runId, expandPlanned: true)
                if runId == activeRunId {
                    activeRunId = nil
                    isRunningADK = false
                    activeRunPollTask?.cancel()
                    activeRunPollTask = nil
                    if eventType == "run_escalated" {
                        let errMsg = (detail["error"] as? String) ?? "微内核运行失败，请查看任务卡片提示"
                        showNotice(errMsg, isError: true)
                    } else if let batch = currentBatch {
                        notifyBatchCompletion(batch)
                    }
                }
                await loadBatches()
            }

        default:
            break
        }
    }

    private func notifyBatchCompletion(_ decoded: BatchRecord) {
        let doneCount = decoded.jobs.filter { $0.status == "done" }.count
        if let firstVideo = decoded.jobs.first(where: { $0.outputPath != nil })?.outputPath {
            previewVideoPath = firstVideo
        }
        if decoded.status == "planned" {
            for job in decoded.jobs.prefix(4) {
                expandedJobIds.insert(job.id)
            }
            showNotice("微内核已生成 \(decoded.jobs.count) 条地区文案与分镜（未扣费），满意后点「一键批量生视频」", isError: false)
        } else if doneCount == decoded.jobs.count && !decoded.jobs.isEmpty {
            showNotice("批量出片完成！共 \(doneCount) 条视频已保存并通过微内核体检", isError: false)
        } else if !decoded.jobs.isEmpty {
            showNotice("批次结束：成功 \(doneCount)/\(decoded.jobs.count) 条，失败项可单独重试", isError: doneCount == 0)
        }
    }

    // MARK: - Environment, Audio Probe & LibTV Auth

    func refreshEnvironment() async {
        await ensureMicrokernelServerRunning()
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/bootstrap")
            if let tools = obj["tools"] as? [String: Any] {
                if let mk = tools["microkernel"] as? [String: Any] {
                    health.adkReady = (mk["ok"] as? Bool) ?? false
                    health.adkVersion = (mk["version"] as? String) ?? "v1"
                }
                if let chat = tools["memory_chat"] as? [String: Any] {
                    health.piReady = (chat["ok"] as? Bool) ?? false
                }
                if let cx = tools["codex"] as? [String: Any] {
                    health.codexReady = (cx["ok"] as? Bool) ?? false
                }
                if let agy = tools["agy"] as? [String: Any] {
                    health.agyReady = (agy["ok"] as? Bool) ?? false
                }
                if let ff = tools["ffmpeg"] as? [String: Any] {
                    health.ffmpegReady = (ff["ok"] as? Bool) ?? false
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
        } catch {
            health.adkReady = false
            showNotice("连接微内核控制面失败：\(error.localizedDescription)", isError: true)
        }
    }

    func probeReferenceAudio(path: String) async {
        do {
            let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/probe-audio", body: ["path": path])
            if let meta = obj["meta"] as? [String: Any],
               let dur = meta["duration_sec"] as? Double,
               var ref = lockedRefs[.referenceAudio] {
                ref.durationSec = dur
                ref.warning = obj["warning"] as? String
                lockedRefs[.referenceAudio] = ref
                saveLockedReferences()
            }
        } catch {
            showNotice("音频检测失败：\(error.localizedDescription)", isError: true)
        }
    }

    func triggerLibTVLogin() {
        guard !isLoggingInLibTV else { return }
        isLoggingInLibTV = true
        showNotice("正在打开 LibTV 浏览器登录页，请在浏览器完成授权…", isError: false)
        Task {
            defer { self.isLoggingInLibTV = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/libtv/login")
                let ok = (obj["ok"] as? Bool) ?? false
                showNotice(ok ? "LibTV 登录成功，可一键批量生视频！" : "LibTV 登录未完成，请重试", isError: !ok)
            } catch {
                showNotice("LibTV 登录出错：\(error.localizedDescription)", isError: true)
            }
            await self.refreshEnvironment()
        }
    }

    // MARK: - Microkernel Batch Production

    func loadBatches() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/batches")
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
        } catch {
            // Keep existing batches on transient error
        }
    }

    private func refreshBatch(runId: String, expandPlanned: Bool = false) async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/batches/\(runId)")
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                currentBatch = decoded
                upsertBatch(decoded)
                if expandPlanned && decoded.status == "planned" {
                    for job in decoded.jobs.prefix(4) {
                        expandedJobIds.insert(job.id)
                    }
                }
                if let runStatus = (rawBatch as? [String: Any])?["run_status"] as? String,
                   ["DONE", "ESCALATED", "CANCELLED"].contains(runStatus),
                   runId == activeRunId {
                    activeRunId = nil
                    isRunningADK = false
                    activeRunPollTask?.cancel()
                    activeRunPollTask = nil
                    if runStatus == "ESCALATED" {
                        let errDict = (rawBatch as? [String: Any])?["last_error"] as? [String: Any]
                        let msg = (errDict?["error"] as? String) ?? "微内核任务执行异常"
                        showNotice(msg, isError: true)
                    } else {
                        notifyBatchCompletion(decoded)
                    }
                }
            }
        } catch {
            // ignore transient refresh error
        }
    }

    private func monitorActiveRun(_ runId: String) {
        activeRunId = runId
        activeRunPollTask?.cancel()
        activeRunPollTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled && self.activeRunId == runId {
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                if Task.isCancelled || self.activeRunId != runId { break }
                await self.refreshBatch(runId: runId, expandPlanned: true)
            }
        }
    }

    func launchADKProduction(planOnly: Bool = false) {
        guard !isRunningADK else { return }
        if !planOnly && !coreThreeReferencesLocked {
            showNotice("请至少上传并锁定 3 份核心参考（花花、大厅、参考音频；4素材提示词另需门头）；如需先看文案，请点紫色「先看文案」按钮", isError: true)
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

        let body: [String: Any] = [
            "references": refsMap,
            "regions": regions,
            "variants_per_region": variantsPerRegion,
            "template_id": selectedTemplateId,
            "direct_load_taiwan_template": directLoadTaiwanTemplate,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "duration": duration,
            "min_duration": min(duration, minDurationSetting),
            "auto_duration": autoDuration,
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

        isRunningADK = true
        adkStageLog = []
        showNotice(
            planOnly
                ? "微内核调度已启动（\(activeLLMBadgeText)）：正在为 \(regions.count) 个地区并发创作活人口播与分镜…"
                : "微内核量产已启动（\(activeLLMBadgeText)）：\(regions.count) 个地区一键导演 → 批量生视频…",
            isError: false
        )

        Task {
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/batches", body: body)
                if let runId = obj["run_id"] as? String {
                    if let rawBatch = obj["batch"],
                       let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
                       let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                        currentBatch = decoded
                        upsertBatch(decoded)
                    }
                    monitorActiveRun(runId)
                } else {
                    isRunningADK = false
                }
            } catch {
                isRunningADK = false
                showNotice("提交微内核批次失败：\(error.localizedDescription)", isError: true)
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

        var edits: [String: [String: Any]] = [:]
        for job in batch.jobs {
            var patch: [String: Any] = [
                "copywriting": job.copywriting,
                "video_prompt": job.videoPrompt
            ]
            if let jobDur = job.duration {
                patch["duration"] = jobDur
            }
            edits[job.id] = patch
        }
        let refsMap: [String: String] = [
            "protagonist": lockedRefs[.protagonist]?.path ?? "",
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]
        var body: [String: Any] = [
            "edits": edits,
            "references": refsMap
        ]
        if let jid = onlyJobId {
            body["only_job_id"] = jid
        }

        showNotice("正在通过微内核调度提交 LibTV 批量生视频（含 SHA-256 防重缓存）…", isError: false)
        Task {
            do {
                _ = try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(batch.id)/produce", body: body)
                monitorActiveRun(batch.id)
            } catch {
                isRunningADK = false
                showNotice("提交批量生视频失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func stopRunningADK() {
        let targetId = activeRunId ?? currentBatch?.id
        activeRunPollTask?.cancel()
        activeRunPollTask = nil
        activeRunId = nil
        isRunningADK = false
        if let runId = targetId {
            Task {
                _ = try? await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(runId)/cancel")
                await loadBatches()
            }
        }
        showNotice("已停止当前微内核批次任务（已命中缓存或生成的素材不会重复扣费）", isError: false)
    }

    // MARK: - Microkernel Director Chat (ContextCompiler + Bounded Memory)

    func loadPiHistory() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/chat/default")
            if let raw = obj["messages"],
               let mData = try? JSONSerialization.data(withJSONObject: raw),
               let decoded = try? JSONDecoder().decode([PiChatMessage].self, from: mData) {
                piMessages = decoded
            }
        } catch {
            // ignore on startup
        }
    }

    func resetPiContext() {
        Task {
            _ = try? await apiRequest(method: "DELETE", path: "/api/v1/studio/chat/default")
            self.piMessages = []
            self.showNotice("已清空当前导演对话上下文（历史消息仍保留在微内核数据库中可检索）", isError: false)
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
            "min_duration": minDurationSetting,
            "duration": duration,
            "auto_duration": autoDuration,
            "model_id": selectedModelId,
            "resolution": resolution,
            "enable_sound": enableSound,
            "variants_per_region": variantsPerRegion,
            "brand_brief": brandBrief,
            "libtv_logged_in": health.libtvLoggedIn
        ]

        let body: [String: Any] = [
            "message": text,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "workspace_context": contextDict,
            "distill_memory": true
        ]

        Task {
            defer { self.isPiThinking = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/chat/default", body: body)
                if let actions = obj["actions"] as? [[String: Any]] {
                    for act in actions {
                        applyPiAction(act)
                    }
                }
                if let rawMsg = obj["message"],
                   let mData = try? JSONSerialization.data(withJSONObject: rawMsg),
                   let decoded = try? JSONDecoder().decode(PiChatMessage.self, from: mData) {
                    piMessages.append(decoded)
                }
            } catch {
                let msg = error.localizedDescription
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
            }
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
            if let ad = payload["auto_duration"] as? Bool {
                autoDuration = ad
            }
            if let d = payload["duration"] as? Int, (currentModelSpec.minDuration...currentModelSpec.maxDuration).contains(d) {
                duration = d
                if minDurationSetting > d { minDurationSetting = d }
            }
            if let md = payload["min_duration"] as? Int, (currentModelSpec.minDuration...currentModelSpec.maxDuration).contains(md) {
                minDurationSetting = min(md, duration)
            }
            if let snd = payload["enable_sound"] as? Bool {
                enableSound = snd
            }
            if let v = payload["variants_per_region"] as? Int, (1...20).contains(v) {
                variantsPerRegion = v
            } else if let cnt = payload["count"] as? Int, (1...20).contains(cnt) {
                variantsPerRegion = cnt
            }
            showNotice("微内核导演助手已同步更新工作台设置", isError: false)

        case "update_job_script":
            if let jid = payload["job_id"] as? String, var batch = currentBatch,
               let idx = batch.jobs.firstIndex(where: { $0.id == jid }) {
                if let c = payload["copywriting"] as? String { batch.jobs[idx].copywriting = c }
                if let p = payload["video_prompt"] as? String { batch.jobs[idx].videoPrompt = p }
                currentBatch = batch
                upsertBatch(batch)
                showNotice("微内核导演助手已精修任务 \(batch.jobs[idx].region) 的文案/提示词", isError: false)
            }

        case "launch_adk":
            if let brief = payload["brand_brief"] as? String, !brief.isEmpty {
                brandBrief = brief
            }
            if let regions = payload["regions"] as? [String], !regions.isEmpty {
                selectedRegions = Set(regions)
                for r in regions where !presetRegions.contains(where: { $0.name == r }) && !customRegions.contains(r) {
                    customRegions.append(r)
                }
            }
            let planOnly = (payload["plan_only"] as? Bool) ?? true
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

    // MARK: - Finder & Notices

    func openOutputsInFinder() {
        let dir = health.outputsDir.isEmpty
            ? workspaceDir.appendingPathComponent("outputs", isDirectory: true)
            : URL(fileURLWithPath: health.outputsDir, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(dir)
    }

    func revealInFinder(path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
    }

    func showNotice(_ text: String, isError: Bool) {
        bannerNotice = text
        bannerIsError = isError
    }
}
