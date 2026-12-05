import AVFoundation
import AppKit
import Foundation
import SwiftUI

@MainActor
final class AppViewModel: ObservableObject {
    // 4 locked references (3-ref & 4-ref prompts both auto-compatible)
    @Published var lockedRefs: [ReferenceSlot: LockedReference] = [:]

    // Protagonist Wardrobe (花花衣柜：多套衣服，每条视频顺序轮换或随机切换一套 + Seedream AI 换装生图)
    @Published var wardrobeOutfits: [WardrobeOutfit] = []
    @Published var wardrobeMode: WardrobeMode = .sequential
    @Published var wardrobeNextIndex: Int = 0
    @Published var wardrobeBasePortraitPath: String? = nil
    @Published var showWardrobeManager: Bool = false
    @Published var wardrobeSheetTab: Int = 0 // 0 = 衣柜管理, 1 = AI 换装生图
    @Published var isWardrobeTargeted: Bool = false
    @Published var isGarmentDropTargeted: Bool = false
    @Published var manuallyPinnedOutfitJobIds: Set<String> = []

    // AI Try-On Wardrobe Generator state (Seedream 5.5 / General image Pro / Kling / etc.)
    @Published var imageModels: [ImageModelSpec] = ImageModelSpec.defaults
    @Published var wardrobeSelectedImageModelId: String = "seedream_5_5"
    @Published var wardrobeImageRatio: String = "9:16"
    @Published var wardrobeImageQuality: String = "2K"
    @Published var wardrobeImageCountPerItem: Int = 1
    @Published var wardrobeKeepEmeraldPendant: Bool = true
    @Published var wardrobeExtraPrompt: String = ""
    @Published var wardrobeTryOnInputMode: Int = 0 // 0 = 单件/多件服装图, 1 = 服装文字描述, 2 = 4/6/8宫格批量
    @Published var wardrobeGarmentQueue: [GarmentDraftItem] = []
    @Published var wardrobeTextStylesInput: String = ""
    @Published var wardrobeGridImagePath: String? = nil
    @Published var wardrobeGridCount: Int = 0 // 0 = 自动识别 2/3/4/5/6/8/9 宫格
    @Published var wardrobeGridLayout: String = "auto" // auto | 2x1 | 1x2 | 3x1 | 1x3 | 2+1 | 1+2 | 1|2 | 2|1 | 2x2 | 2+3 | 3+2 | 2|3 | 3|2 | 3x2 | 2x3 | 4x2 | 2x4 | 3x3
    @Published var wardrobeGridTrimPct: Int = 2 // 0..8%
    @Published var wardrobeGridNamePrefix: String = ""
    @Published var wardrobeGridCells: [GarmentDraftItem] = []
    @Published var wardrobeGridResolvedLayout: String = ""
    @Published var wardrobeGridAutoDetected: Bool = false
    @Published var wardrobeGridConfidence: String = ""
    @Published var isSplittingWardrobeGrid: Bool = false
    @Published var isGridDropTargeted: Bool = false
    @Published var isGeneratingWardrobe: Bool = false
    @Published var wardrobeGenStatus: String = ""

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

    // 24 Master Templates (P01-P12 + Z01-Z12)
    @Published var masterTemplates: [MasterTemplateSummary] = []
    @Published var selectedTemplateId: String = ""
    @Published var directLoadTaiwanTemplate: Bool = true

    // LibTV video model & exact LibTV settings (lowest-cost defaults: Wan 3.0 + 9:16 + 480P + Sound ON + 2-30s)
    @Published var models: [VideoModelSpec] = VideoModelSpec.defaults
    @Published var selectedModelId: String = "wan_3_0"
    @Published var ratio: String = "9:16"
    @Published var minDurationSetting: Int = 25
    @Published var duration: Int = 28
    @Published var autoDuration: Bool = true
    @Published var resolution: String = "480P"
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
    @Published var selectedJobIds: Set<String> = []
    @Published var targetedSlot: ReferenceSlot? = nil
    @Published var isPostEditing: Bool = false
    @Published var postEditJobId: String? = nil
    @Published var confirmDeleteBatch: Bool = false
    @Published var confirmDeleteJobIds: [String]? = nil

    // Post-Production & Seed Audio 1.5 sheet state (kept on ObservableObject to avoid SwiftUIMacros dependency)
    @Published var postActiveTab: Int = 0
    @Published var postStartSec: Double = 0.0
    @Published var postEndSec: Double = 0.0
    @Published var postCropBottomPct: Double = 0.0
    @Published var postBlurBottomPct: Double = 16.0
    @Published var postCleanSubResolution: String = "480p"
    @Published var postSubtitleText: String = ""
    @Published var postSubtitleFontSize: Int = 38
    @Published var postSubtitleMaskBottom: Bool = false
    @Published var postAudioMode: String = "dialogue"
    @Published var postAudioPrompt: String = ""
    @Published var postSfxPrompt: String = ""
    @Published var postAudioExpression: String = "自然"
    @Published var postAudioSpeed: Double = 0.0
    @Published var postUseRefVoice: Bool = true
    @Published var postUseVideoRef: Bool = false
    @Published var postReplaceVideoAudio: Bool = true
    @Published var postMixWithOriginal: Bool = false
    private var postAudioPreviewPlayer: AVAudioPlayer?

    func openPostEditSheet(for jobId: String) {
        postEditJobId = jobId
        if let j = currentBatch?.jobs.first(where: { $0.id == jobId }) {
            let hasVid = j.outputPath.map { FileManager.default.fileExists(atPath: $0) } ?? false
            postSubtitleText = j.copywriting
            postAudioPrompt = j.copywriting
            postSfxPrompt = ""
            postStartSec = 0.0
            postEndSec = 0.0
            postCropBottomPct = 0.0
            postActiveTab = hasVid ? 0 : 2
            postReplaceVideoAudio = hasVid
        }
    }

    func closePostEditSheet() {
        postAudioPreviewPlayer?.stop()
        postAudioPreviewPlayer = nil
        postEditJobId = nil
    }

    func playGeneratedAudioPreview(path: String) {
        if let p = try? AVAudioPlayer(contentsOf: URL(fileURLWithPath: path)) {
            postAudioPreviewPlayer?.stop()
            postAudioPreviewPlayer = p
            p.play()
        }
    }

    // Audio preview
    @Published var isPlayingRefAudio: Bool = false
    private var audioPlayer: AVAudioPlayer?

    // Microkernel Control Plane HTTP/SSE connection
    let projectRoot: URL
    let workspaceDir: URL
    let serverBaseURL: URL
    private let lockedRefsFile: URL
    private let wardrobeFile: URL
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
        self.wardrobeFile = workspaceDir.appendingPathComponent("wardrobe.json")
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
        loadWardrobe()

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
        // Only disconnect UI sockets on quit — keep the detached background microkernel daemon alive
        // so in-flight video generation / LLM copywriting continues uninterrupted even after ⌘Q!
        sseTask?.cancel()
        sseTask = nil
        activeRunPollTask?.cancel()
        activeRunPollTask = nil
        managedServerProcess = nil
    }

    // MARK: - Computed Properties & Sync Helpers

    var protagonistLocked: Bool {
        if wardrobeOutfits.contains(where: { FileManager.default.fileExists(atPath: $0.path) }) {
            return true
        }
        if let ref = lockedRefs[.protagonist] {
            return FileManager.default.fileExists(atPath: ref.path)
        }
        return false
    }

    var lockedSlotCount: Int {
        var count = protagonistLocked ? 1 : 0
        for slot in [ReferenceSlot.storefront, .lobby, .referenceAudio] {
            if let ref = lockedRefs[slot], FileManager.default.fileExists(atPath: ref.path) {
                count += 1
            }
        }
        return count
    }

    var allFourReferencesLocked: Bool {
        lockedSlotCount == 4
    }

    var coreThreeReferencesLocked: Bool {
        guard protagonistLocked else { return false }
        let required: [ReferenceSlot] = [.lobby, .referenceAudio]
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
        if let matchedRes = spec.resolutions.first(where: { $0.lowercased() == resolution.lowercased() }) {
            resolution = matchedRes
        } else {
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

    // MARK: - Protagonist Wardrobe (花花衣柜)

    var wardrobePayload: [[String: String]] {
        wardrobeOutfits
            .filter { FileManager.default.fileExists(atPath: $0.path) }
            .map { ["id": $0.id, "name": $0.name, "path": $0.path] }
    }

    private func wardrobeDirectory() -> URL {
        let dir = workspaceDir
            .appendingPathComponent("locked_refs", isDirectory: true)
            .appendingPathComponent("wardrobe", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private func loadWardrobe() {
        let fm = FileManager.default
        if let data = try? Data(contentsOf: wardrobeFile),
           let stored = try? JSONDecoder().decode(WardrobeStorage.self, from: data) {
            let valid = stored.outfits.filter { fm.fileExists(atPath: $0.path) }
            wardrobeMode = stored.mode
            wardrobeOutfits = valid
            wardrobeNextIndex = valid.isEmpty ? 0 : (max(0, stored.nextSequentialIndex) % valid.count)
            if let bp = stored.basePortraitPath, fm.fileExists(atPath: bp) {
                wardrobeBasePortraitPath = bp
            } else {
                wardrobeBasePortraitPath = valid.first?.path ?? lockedRefs[.protagonist]?.path
            }
            syncPrimaryProtagonistFromWardrobe()
            return
        }
        // Migrate legacy single protagonist image into Wardrobe outfit #1 & Base Portrait Anchor
        if let legacy = lockedRefs[.protagonist], fm.fileExists(atPath: legacy.path) {
            let baseName = URL(fileURLWithPath: legacy.filename).deletingPathExtension().lastPathComponent
            let outfit = WardrobeOutfit(
                id: "outfit_\(UUID().uuidString.prefix(8).lowercased())",
                name: baseName.isEmpty ? "默认穿搭" : baseName,
                path: legacy.path,
                filename: legacy.filename
            )
            wardrobeOutfits = [outfit]
            wardrobeBasePortraitPath = legacy.path
            wardrobeMode = .sequential
            wardrobeNextIndex = 0
            saveWardrobe()
        }
    }

    private func saveWardrobe() {
        let clampedNext = wardrobeOutfits.isEmpty ? 0 : (max(0, wardrobeNextIndex) % wardrobeOutfits.count)
        wardrobeNextIndex = clampedNext
        let payload = WardrobeStorage(
            mode: wardrobeMode,
            nextSequentialIndex: clampedNext,
            basePortraitPath: wardrobeBasePortraitPath,
            outfits: wardrobeOutfits
        )
        if let data = try? JSONEncoder().encode(payload) {
            try? data.write(to: wardrobeFile, options: .atomic)
        }
    }

    var currentImageModelSpec: ImageModelSpec {
        imageModels.first(where: { $0.id == wardrobeSelectedImageModelId }) ?? ImageModelSpec.defaults[0]
    }

    func syncImageParamsForSelectedModel() {
        let spec = currentImageModelSpec
        if let matchedQ = spec.qualities.first(where: { $0.lowercased() == wardrobeImageQuality.lowercased() }) {
            wardrobeImageQuality = matchedQ
        } else {
            wardrobeImageQuality = spec.defaultQuality
        }
        if !spec.ratios.contains(wardrobeImageRatio) {
            wardrobeImageRatio = spec.ratios.contains("9:16") ? "9:16" : (spec.ratios.first ?? "9:16")
        }
        if !spec.counts.contains(wardrobeImageCountPerItem) {
            wardrobeImageCountPerItem = 1
        }
    }

    var effectiveBasePortraitPath: String? {
        let fm = FileManager.default
        if let bp = wardrobeBasePortraitPath, !bp.isEmpty, fm.fileExists(atPath: bp) {
            return bp
        }
        if let first = wardrobeOutfits.first(where: { fm.fileExists(atPath: $0.path) }) {
            return first.path
        }
        if let legacy = lockedRefs[.protagonist], fm.fileExists(atPath: legacy.path) {
            return legacy.path
        }
        return nil
    }

    func openWardrobeTryOnStudio() {
        wardrobeSheetTab = 1
        showWardrobeManager = true
    }

    func openWardrobeManagerList() {
        wardrobeSheetTab = 0
        showWardrobeManager = true
    }

    private func garmentsDirectory() -> URL {
        let dir = workspaceDir
            .appendingPathComponent("locked_refs", isDirectory: true)
            .appendingPathComponent("garments", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    func setWardrobeBasePortrait(url: URL) {
        let fm = FileManager.default
        let refsDir = workspaceDir.appendingPathComponent("locked_refs", isDirectory: true)
        try? fm.createDirectory(at: refsDir, withIntermediateDirectories: true)
        let ext = url.pathExtension.isEmpty ? "png" : url.pathExtension.lowercased()
        let dest = refsDir.appendingPathComponent("wardrobe_base_\(UUID().uuidString.prefix(6).lowercased()).\(ext)")
        do {
            if fm.fileExists(atPath: dest.path) {
                try fm.removeItem(at: dest)
            }
            try fm.copyItem(at: url, to: dest)
            wardrobeBasePortraitPath = dest.path
            // If wardrobe is completely empty, also add this base photo as outfit #1 so protagonist is locked
            if wardrobeOutfits.isEmpty {
                let stem = url.deletingPathExtension().lastPathComponent.trimmingCharacters(in: .whitespacesAndNewlines)
                wardrobeOutfits.append(
                    WardrobeOutfit(
                        id: "outfit_\(UUID().uuidString.prefix(8).lowercased())",
                        name: stem.isEmpty ? "花花原版" : stem,
                        path: dest.path,
                        filename: url.lastPathComponent
                    )
                )
                syncPrimaryProtagonistFromWardrobe()
            }
            saveWardrobe()
            showNotice("已锁定花花基准角色图：\(url.lastPathComponent)", isError: false)
        } catch {
            showNotice("设置基准角色图失败：\(error.localizedDescription)", isError: true)
        }
    }

    func addGarmentsToQueue(urls: [URL]) {
        let fm = FileManager.default
        let dir = garmentsDirectory()
        let allowedExts: Set<String> = ["png", "jpg", "jpeg", "webp", "heic", "bmp", "tiff"]
        var added = 0
        for url in urls {
            let ext = url.pathExtension.isEmpty ? "png" : url.pathExtension.lowercased()
            guard allowedExts.contains(ext) else { continue }
            let gid = "garment_\(UUID().uuidString.prefix(8).lowercased())"
            let dest = dir.appendingPathComponent("\(gid).\(ext)")
            do {
                if fm.fileExists(atPath: dest.path) {
                    try fm.removeItem(at: dest)
                }
                try fm.copyItem(at: url, to: dest)
                let stem = url.deletingPathExtension().lastPathComponent.trimmingCharacters(in: .whitespacesAndNewlines)
                wardrobeGarmentQueue.append(
                    GarmentDraftItem(
                        id: gid,
                        name: stem.isEmpty ? "新衣服 \(wardrobeGarmentQueue.count + 1)" : stem,
                        garmentPath: dest.path,
                        filename: url.lastPathComponent,
                        note: ""
                    )
                )
                added += 1
            } catch {
                showNotice("导入衣服图「\(url.lastPathComponent)」失败：\(error.localizedDescription)", isError: true)
            }
        }
        if added > 0 {
            wardrobeTryOnInputMode = 0
            showNotice("已添加 \(added) 件衣服到试衣间待生成队列", isError: false)
        }
    }

    func removeGarmentFromQueue(id: String) {
        wardrobeGarmentQueue.removeAll { $0.id == id }
    }

    func setWardrobeGridImage(url: URL) {
        let fm = FileManager.default
        let dir = garmentsDirectory()
        let ext = url.pathExtension.isEmpty ? "png" : url.pathExtension.lowercased()
        let dest = dir.appendingPathComponent("grid_src_\(UUID().uuidString.prefix(8).lowercased()).\(ext)")
        do {
            if fm.fileExists(atPath: dest.path) {
                try fm.removeItem(at: dest)
            }
            try fm.copyItem(at: url, to: dest)
            wardrobeGridImagePath = dest.path
            let stem = url.deletingPathExtension().lastPathComponent.trimmingCharacters(in: .whitespacesAndNewlines)
            wardrobeGridNamePrefix = stem.isEmpty ? "宫格穿搭" : stem
            wardrobeTryOnInputMode = 2
            resplitWardrobeGrid()
        } catch {
            showNotice("导入宫格拼图失败：\(error.localizedDescription)", isError: true)
        }
    }

    func clearWardrobeGrid() {
        wardrobeGridImagePath = nil
        wardrobeGridCells = []
        wardrobeGridResolvedLayout = ""
        wardrobeGridAutoDetected = false
        wardrobeGridConfidence = ""
    }

    func resplitWardrobeGrid() {
        guard let srcPath = wardrobeGridImagePath,
              FileManager.default.fileExists(atPath: srcPath) else { return }
        isSplittingWardrobeGrid = true
        let body: [String: Any] = [
            "image_path": srcPath,
            "grid_count": wardrobeGridCount,
            "layout": wardrobeGridLayout,
            "trim_ratio": Double(wardrobeGridTrimPct) / 100.0,
            "name_prefix": wardrobeGridNamePrefix.trimmingCharacters(in: .whitespacesAndNewlines)
        ]
        Task {
            defer { self.isSplittingWardrobeGrid = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/split-grid", body: body)
                let layout = (obj["layout"] as? String) ?? "auto"
                let autoDet = (obj["auto_detected"] as? Bool) ?? false
                let conf = (obj["confidence"] as? String) ?? ""
                let rawCells = (obj["cells"] as? [[String: Any]]) ?? []
                var parsed: [GarmentDraftItem] = []
                for c in rawCells {
                    guard let p = c["path"] as? String,
                          FileManager.default.fileExists(atPath: p) else { continue }
                    let idx = (c["index"] as? Int) ?? (parsed.count + 1)
                    let name = (c["name"] as? String) ?? "\(wardrobeGridNamePrefix)-\(idx)"
                    parsed.append(
                        GarmentDraftItem(
                            id: "gcell_\(idx)_\(UUID().uuidString.prefix(5).lowercased())",
                            name: name,
                            garmentPath: p,
                            filename: URL(fileURLWithPath: p).lastPathComponent,
                            note: "",
                            enabled: true
                        )
                    )
                }
                wardrobeGridCells = parsed
                wardrobeGridResolvedLayout = layout
                wardrobeGridAutoDetected = autoDet
                wardrobeGridConfidence = conf
                let detLabel = (wardrobeGridCount == 0 && autoDet)
                    ? "已自动识别为 \(parsed.count) 宫格（\(layout)）并切分"
                    : "已按 \(parsed.count) 宫格（\(layout)）切分"
                wardrobeGenStatus = "\(detLabel)，确认后点下方一键批量生成 \(parsed.count) 套花花角色图"
            } catch {
                wardrobeGenStatus = "宫格切分失败：\(error.localizedDescription)"
                showNotice(wardrobeGenStatus, isError: true)
            }
        }
    }

    func generateWardrobeOutfits() {
        guard !isGeneratingWardrobe else { return }
        guard let basePath = effectiveBasePortraitPath else {
            showNotice("请先上传 1 张「花花基准角色图」作为五官与身份参考", isError: true)
            return
        }

        var itemsPayload: [[String: Any]] = []
        let inputMode = wardrobeTryOnInputMode // 0 = 单件/多件图, 1 = 文字, 2 = 4/6/8宫格
        if inputMode == 1 {
            let lines = wardrobeTextStylesInput
                .split(whereSeparator: \.isNewline)
                .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
            for (idx, line) in lines.enumerated() {
                let shortName = String(line.prefix(12))
                itemsPayload.append([
                    "name": shortName.isEmpty ? "风格穿搭\(idx + 1)" : shortName,
                    "outfit_desc": line
                ])
            }
        } else if inputMode == 2 {
            for cell in wardrobeGridCells where cell.enabled && FileManager.default.fileExists(atPath: cell.garmentPath) {
                itemsPayload.append([
                    "name": cell.name,
                    "garment_path": cell.garmentPath,
                    "outfit_desc": cell.note
                ])
            }
        } else {
            for g in wardrobeGarmentQueue where FileManager.default.fileExists(atPath: g.garmentPath) {
                itemsPayload.append([
                    "name": g.name,
                    "garment_path": g.garmentPath,
                    "outfit_desc": g.note
                ])
            }
        }

        guard !itemsPayload.isEmpty else {
            let errMsg: String
            switch inputMode {
            case 1: errMsg = "请至少输入 1 行穿搭风格描述"
            case 2: errMsg = "请先上传 4/6/8 宫格服装拼图并勾选至少 1 个格子"
            default: errMsg = "请先上传至少 1 张衣服图片"
            }
            showNotice(errMsg, isError: true)
            return
        }

        let spec = currentImageModelSpec
        let body: [String: Any] = [
            "base_protagonist_path": basePath,
            "items": itemsPayload,
            "model_id": spec.id,
            "ratio": wardrobeImageRatio,
            "quality": wardrobeImageQuality,
            "extra_prompt": wardrobeExtraPrompt,
            "keep_emerald_pendant": wardrobeKeepEmeraldPendant,
            "count_per_item": wardrobeImageCountPerItem
        ]

        isGeneratingWardrobe = true
        wardrobeGenStatus = "正在用 \(spec.name) 批量生成 \(itemsPayload.count) 套花花换装角色图…"
        showNotice(wardrobeGenStatus, isError: false)

        Task {
            defer {
                self.isGeneratingWardrobe = false
            }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/generate", body: body)
                let rawGenerated = (obj["generated"] as? [[String: Any]]) ?? []
                let rawErrors = (obj["errors"] as? [[String: Any]]) ?? []
                var addedCount = 0
                var failedNames: Set<String> = []
                for err in rawErrors {
                    if let n = err["name"] as? String { failedNames.insert(n) }
                }

                for item in rawGenerated {
                    guard let path = item["path"] as? String,
                          FileManager.default.fileExists(atPath: path) else { continue }
                    let oid = (item["id"] as? String) ?? "outfit_\(UUID().uuidString.prefix(8).lowercased())"
                    let name = (item["name"] as? String) ?? URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent
                    let filename = (item["filename"] as? String) ?? URL(fileURLWithPath: path).lastPathComponent
                    let outfit = WardrobeOutfit(
                        id: oid,
                        name: name,
                        path: path,
                        filename: filename,
                        sourceGarmentPath: item["garment_path"] as? String,
                        sourceDesc: item["outfit_desc"] as? String,
                        generatedByModel: (item["model_name"] as? String) ?? spec.name
                    )
                    wardrobeOutfits.append(outfit)
                    addedCount += 1
                }

                if addedCount > 0 {
                    syncPrimaryProtagonistFromWardrobe()
                    saveWardrobe()
                    applyWardrobeToCurrentBatch(onlyUnpinned: true)
                    if inputMode == 0 {
                        wardrobeGarmentQueue.removeAll { !failedNames.contains($0.name) }
                    } else if inputMode == 1 && failedNames.isEmpty {
                        wardrobeTextStylesInput = ""
                    } else if inputMode == 2 && failedNames.isEmpty {
                        clearWardrobeGrid()
                    }
                    wardrobeSheetTab = 0
                }

                if !rawErrors.isEmpty {
                    let firstErr = (rawErrors.first?["error"] as? String) ?? "部分失败"
                    wardrobeGenStatus = "完成：成功 \(addedCount) 套，失败 \(rawErrors.count) 套（\(firstErr)）"
                    showNotice(wardrobeGenStatus, isError: addedCount == 0)
                } else {
                    wardrobeGenStatus = "已批量生成 \(addedCount) 套花花新穿搭并自动加入衣柜（\(spec.name)）！"
                    showNotice(wardrobeGenStatus, isError: false)
                }
            } catch {
                wardrobeGenStatus = "AI 换装生图失败：\(error.localizedDescription)"
                showNotice(wardrobeGenStatus, isError: true)
            }
        }
    }

    func regenerateOutfitWithCurrentModel(_ outfit: WardrobeOutfit) {
        guard !isGeneratingWardrobe else { return }
        guard let basePath = effectiveBasePortraitPath else {
            showNotice("请先锁定「花花基准角色图」", isError: true)
            return
        }
        var itemObj: [String: Any] = ["name": outfit.name]
        if let gp = outfit.sourceGarmentPath, !gp.isEmpty, FileManager.default.fileExists(atPath: gp) {
            itemObj["garment_path"] = gp
            if let desc = outfit.sourceDesc { itemObj["outfit_desc"] = desc }
        } else if let desc = outfit.sourceDesc, !desc.isEmpty {
            itemObj["outfit_desc"] = desc
        } else {
            showNotice("该穿搭是直接导入的角色图，无原衣服参考，请在「AI 换装生图」中上传衣服图生成", isError: true)
            return
        }

        let spec = currentImageModelSpec
        let body: [String: Any] = [
            "base_protagonist_path": basePath,
            "items": [itemObj],
            "model_id": spec.id,
            "ratio": wardrobeImageRatio,
            "quality": wardrobeImageQuality,
            "extra_prompt": wardrobeExtraPrompt,
            "keep_emerald_pendant": wardrobeKeepEmeraldPendant,
            "count_per_item": 1
        ]
        isGeneratingWardrobe = true
        wardrobeGenStatus = "正在用 \(spec.name) 重新生成「\(outfit.name)」…"
        showNotice(wardrobeGenStatus, isError: false)

        Task {
            defer { self.isGeneratingWardrobe = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/generate", body: body)
                if let first = (obj["generated"] as? [[String: Any]])?.first,
                   let path = first["path"] as? String,
                   FileManager.default.fileExists(atPath: path),
                   let idx = wardrobeOutfits.firstIndex(where: { $0.id == outfit.id }) {
                    wardrobeOutfits[idx].path = path
                    wardrobeOutfits[idx].filename = (first["filename"] as? String) ?? URL(fileURLWithPath: path).lastPathComponent
                    wardrobeOutfits[idx].generatedByModel = (first["model_name"] as? String) ?? spec.name
                    syncPrimaryProtagonistFromWardrobe()
                    saveWardrobe()
                    applyWardrobeToCurrentBatch(onlyUnpinned: false)
                    wardrobeGenStatus = "已用 \(spec.name) 更新穿搭「\(outfit.name)」"
                    showNotice(wardrobeGenStatus, isError: false)
                }
            } catch {
                wardrobeGenStatus = "重生成失败：\(error.localizedDescription)"
                showNotice(wardrobeGenStatus, isError: true)
            }
        }
    }

    private func syncPrimaryProtagonistFromWardrobe() {
        if let first = wardrobeOutfits.first(where: { FileManager.default.fileExists(atPath: $0.path) }) {
            lockedRefs[.protagonist] = LockedReference(
                path: first.path,
                filename: first.filename,
                durationSec: nil,
                warning: nil
            )
        } else {
            lockedRefs.removeValue(forKey: .protagonist)
        }
        saveLockedReferences()
    }

    func addWardrobeOutfits(urls: [URL]) {
        let fm = FileManager.default
        let dir = wardrobeDirectory()
        var added = 0
        for url in urls {
            let ext = url.pathExtension.isEmpty ? "png" : url.pathExtension.lowercased()
            let allowedExts: Set<String> = ["png", "jpg", "jpeg", "webp", "heic", "bmp", "tiff"]
            guard allowedExts.contains(ext) else { continue }
            let oid = "outfit_\(UUID().uuidString.prefix(8).lowercased())"
            let dest = dir.appendingPathComponent("\(oid).\(ext)")
            do {
                if fm.fileExists(atPath: dest.path) {
                    try fm.removeItem(at: dest)
                }
                try fm.copyItem(at: url, to: dest)
                let stem = url.deletingPathExtension().lastPathComponent.trimmingCharacters(in: .whitespacesAndNewlines)
                let outfit = WardrobeOutfit(
                    id: oid,
                    name: stem.isEmpty ? "穿搭 \(wardrobeOutfits.count + 1)" : stem,
                    path: dest.path,
                    filename: url.lastPathComponent
                )
                wardrobeOutfits.append(outfit)
                added += 1
            } catch {
                showNotice("添加穿搭「\(url.lastPathComponent)」失败：\(error.localizedDescription)", isError: true)
            }
        }
        guard added > 0 else { return }
        if wardrobeBasePortraitPath == nil || !(FileManager.default.fileExists(atPath: wardrobeBasePortraitPath ?? "")) {
            wardrobeBasePortraitPath = wardrobeOutfits.first?.path
        }
        syncPrimaryProtagonistFromWardrobe()
        saveWardrobe()
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("已添加 \(added) 套衣服到花花衣柜（共 \(wardrobeOutfits.count) 套 · \(wardrobeMode.title)）", isError: false)
    }

    func removeWardrobeOutfit(id: String) {
        guard let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        let removed = wardrobeOutfits.remove(at: idx)
        let wardrobeDirPath = wardrobeDirectory().path
        if removed.path.hasPrefix(wardrobeDirPath) && removed.path != wardrobeBasePortraitPath {
            try? FileManager.default.removeItem(atPath: removed.path)
        }
        if wardrobeOutfits.isEmpty {
            wardrobeNextIndex = 0
        } else if wardrobeNextIndex >= wardrobeOutfits.count {
            wardrobeNextIndex = 0
        }
        if let batch = currentBatch {
            for j in batch.jobs where j.outfitId == id {
                manuallyPinnedOutfitJobIds.remove(j.id)
            }
        }
        syncPrimaryProtagonistFromWardrobe()
        saveWardrobe()
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("已从花花衣柜移除「\(removed.name)」（剩余 \(wardrobeOutfits.count) 套）", isError: false)
    }

    func renameWardrobeOutfit(id: String, newName: String) {
        let trimmed = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        wardrobeOutfits[idx].name = trimmed
        saveWardrobe()
        if var batch = currentBatch {
            var changed = false
            for i in batch.jobs.indices where batch.jobs[i].outfitId == id {
                batch.jobs[i].outfitName = trimmed
                changed = true
            }
            if changed {
                currentBatch = batch
                upsertBatch(batch)
            }
        }
    }

    func moveWardrobeOutfit(id: String, offset: Int) {
        guard let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        let target = idx + offset
        guard target >= 0 && target < wardrobeOutfits.count else { return }
        wardrobeOutfits.swapAt(idx, target)
        syncPrimaryProtagonistFromWardrobe()
        saveWardrobe()
        if wardrobeMode == .sequential {
            applyWardrobeToCurrentBatch(onlyUnpinned: true)
        }
    }

    func setWardrobeMode(_ mode: WardrobeMode) {
        guard wardrobeMode != mode else { return }
        wardrobeMode = mode
        saveWardrobe()
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("花花衣柜已切换为「\(mode.title)」模式", isError: false)
    }

    func setWardrobeStartIndex(_ index: Int) {
        guard !wardrobeOutfits.isEmpty else {
            wardrobeNextIndex = 0
            saveWardrobe()
            return
        }
        wardrobeNextIndex = ((index % wardrobeOutfits.count) + wardrobeOutfits.count) % wardrobeOutfits.count
        saveWardrobe()
        if wardrobeMode == .sequential {
            applyWardrobeToCurrentBatch(onlyUnpinned: true)
        }
    }

    func reshuffleWardrobeForCurrentBatch() {
        guard wardrobeOutfits.count >= 2 else { return }
        applyWardrobeToCurrentBatch(onlyUnpinned: true, forceMode: .random)
        showNotice("已为当前未生成队列重新随机分配花花穿搭", isError: false)
    }

    func assignManualOutfit(jobId: String, outfit: WardrobeOutfit?) {
        guard var batch = currentBatch,
              let idx = batch.jobs.firstIndex(where: { $0.id == jobId }) else { return }
        if let outfit {
            batch.jobs[idx].outfitId = outfit.id
            batch.jobs[idx].outfitName = outfit.name
            batch.jobs[idx].outfitPath = outfit.path
            manuallyPinnedOutfitJobIds.insert(jobId)
            currentBatch = batch
            upsertBatch(batch)
        } else {
            manuallyPinnedOutfitJobIds.remove(jobId)
            applyWardrobeToCurrentBatch(onlyUnpinned: true)
        }
    }

    private func pickWardrobeOutfits(count: Int, mode: WardrobeMode, startIndex: Int) -> [WardrobeOutfit] {
        let valid = wardrobeOutfits.filter { FileManager.default.fileExists(atPath: $0.path) }
        let n = valid.count
        guard n > 0, count > 0 else { return [] }
        if n == 1 { return Array(repeating: valid[0], count: count) }
        if mode == .sequential {
            let base = ((startIndex % n) + n) % n
            return (0..<count).map { valid[(base + $0) % n] }
        }
        // Balanced shuffled bag with zero consecutive repeats
        var picked: [WardrobeOutfit] = []
        var bag: [Int] = []
        var prevIdx: Int? = nil
        for _ in 0..<count {
            if bag.isEmpty {
                bag = Array(0..<n).shuffled()
                if let prev = prevIdx, bag[0] == prev {
                    let swapPos = Int.random(in: 1..<n)
                    bag.swapAt(0, swapPos)
                }
            }
            let cur = bag.removeFirst()
            prevIdx = cur
            picked.append(valid[cur])
        }
        return picked
    }

    func applyWardrobeToCurrentBatch(onlyUnpinned: Bool = true, forceMode: WardrobeMode? = nil) {
        guard var batch = currentBatch, !batch.jobs.isEmpty else { return }
        let targetIndices = batch.jobs.indices.filter { idx in
            let job = batch.jobs[idx]
            if job.status == "done" { return false }
            if onlyUnpinned && manuallyPinnedOutfitJobIds.contains(job.id) {
                if let p = job.outfitPath, FileManager.default.fileExists(atPath: p) {
                    return false
                }
            }
            return true
        }
        guard !targetIndices.isEmpty else { return }
        let validOutfits = wardrobeOutfits.filter { FileManager.default.fileExists(atPath: $0.path) }
        if validOutfits.isEmpty {
            for idx in targetIndices {
                batch.jobs[idx].outfitId = nil
                batch.jobs[idx].outfitName = nil
                batch.jobs[idx].outfitPath = nil
            }
            currentBatch = batch
            upsertBatch(batch)
            return
        }
        let assigned = pickWardrobeOutfits(
            count: targetIndices.count,
            mode: forceMode ?? wardrobeMode,
            startIndex: wardrobeNextIndex
        )
        for (jobIdx, outfit) in zip(targetIndices, assigned) {
            batch.jobs[jobIdx].outfitId = outfit.id
            batch.jobs[jobIdx].outfitName = outfit.name
            batch.jobs[jobIdx].outfitPath = outfit.path
        }
        currentBatch = batch
        upsertBatch(batch)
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
            let daemonScript = projectRoot.appendingPathComponent("scripts/start_microkernel_daemon.py")
            let logFile = workspaceDir.appendingPathComponent("microkernel_server.log")
            let pidFile = workspaceDir.appendingPathComponent("microkernel_server.pid")
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: platformPythonExecutable())
            if FileManager.default.fileExists(atPath: daemonScript.path) {
                proc.arguments = [
                    daemonScript.path,
                    "--host", "127.0.0.1",
                    "--port", "\(port)",
                    "--project-root", projectRoot.path,
                    "--log-file", logFile.path,
                    "--pid-file", pidFile.path
                ]
            } else {
                proc.arguments = [
                    "-m", "uvicorn", "server.app:app",
                    "--host", "127.0.0.1",
                    "--port", "\(port)",
                    "--log-level", "warning"
                ]
            }
            proc.currentDirectoryURL = projectRoot
            proc.environment = enrichedEnvironment()
            do {
                try proc.run()
                if FileManager.default.fileExists(atPath: daemonScript.path) {
                    proc.waitUntilExit()
                } else {
                    managedServerProcess = proc
                }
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
        } else if decoded.status == "partial" {
            showNotice("所选视频生成完成！当前批次已完成 \(doneCount)/\(decoded.jobs.count) 条，其余可继续勾选生成", isError: false)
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
            if let rawImgModels = obj["image_models"],
               let iData = try? JSONSerialization.data(withJSONObject: rawImgModels),
               let decoded = try? JSONDecoder().decode([ImageModelSpec].self, from: iData),
               !decoded.isEmpty {
                imageModels = decoded
                syncImageParamsForSelectedModel()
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
                let errDetail = (obj["error"] as? String)
                    ?? ((obj["libtv"] as? [String: Any])?["detail"] as? String)
                    ?? ""
                let failMsg = errDetail.isEmpty ? "LibTV 登录未完成，请重试" : "LibTV 登录未完成：\(errDetail)"
                showNotice(ok ? "LibTV 登录成功，可一键批量生视频！" : failMsg, isError: !ok)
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
                // Re-attach UI live monitor automatically if a background task is still running after reopening App
                let activeStates: Set<String> = ["RUNNING", "QUEUED", "POLLING"]
                let runningBatch = decoded.first(where: {
                    activeStates.contains($0.runStatus ?? "") || $0.status == "running"
                })
                if let rb = runningBatch {
                    if activeRunId != rb.id {
                        isRunningADK = true
                        if currentBatch == nil || currentBatch?.id == rb.id {
                            currentBatch = rb
                        }
                        monitorActiveRun(rb.id)
                    }
                } else if activeRunId == nil {
                    isRunningADK = false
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
            "protagonist": wardrobeOutfits.first?.path ?? lockedRefs[.protagonist]?.path ?? "",
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]

        let currentStartIdx = wardrobeNextIndex
        let body: [String: Any] = [
            "references": refsMap,
            "protagonist_wardrobe": wardrobePayload,
            "wardrobe_mode": wardrobeMode.rawValue,
            "wardrobe_start_index": currentStartIdx,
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

        if wardrobeMode == .sequential && wardrobeOutfits.count > 1 {
            wardrobeNextIndex = (currentStartIdx + regions.count * variantsPerRegion) % wardrobeOutfits.count
            saveWardrobe()
        }
        manuallyPinnedOutfitJobIds.removeAll()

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

    // MARK: - Job Multi-Selection, Deletion & Post-Production

    var selectedJobsInCurrentBatch: [BatchJob] {
        guard let jobs = currentBatch?.jobs else { return [] }
        return jobs.filter { selectedJobIds.contains($0.id) }
    }

    var selectedProducibleJobIds: [String] {
        selectedJobsInCurrentBatch
            .filter { $0.status != "done" }
            .map(\.id)
    }

    var allCurrentJobsSelected: Bool {
        guard let jobs = currentBatch?.jobs, !jobs.isEmpty else { return false }
        return jobs.allSatisfy { selectedJobIds.contains($0.id) }
    }

    func toggleJobSelection(_ jobId: String) {
        if selectedJobIds.contains(jobId) {
            selectedJobIds.remove(jobId)
        } else {
            selectedJobIds.insert(jobId)
        }
    }

    func toggleSelectAllCurrentJobs() {
        guard let jobs = currentBatch?.jobs else { return }
        if allCurrentJobsSelected {
            selectedJobIds.removeAll()
        } else {
            selectedJobIds = Set(jobs.map(\.id))
        }
    }

    func selectUnfinishedCurrentJobs() {
        guard let jobs = currentBatch?.jobs else { return }
        selectedJobIds = Set(jobs.filter { $0.status != "done" }.map(\.id))
    }

    func clearJobSelection() {
        selectedJobIds.removeAll()
    }

    func pruneSelectionToCurrentBatch() {
        let validIds = Set((currentBatch?.jobs ?? []).map(\.id))
        selectedJobIds = selectedJobIds.intersection(validIds)
    }

    func deleteJobs(jobIds: [String]) {
        guard !isRunningADK, !isPostEditing, let batch = currentBatch else { return }
        let uniqueIds = Array(Set(jobIds)).filter { !$0.isEmpty }
        guard !uniqueIds.isEmpty else { return }
        Task {
            do {
                let obj = try await apiRequest(
                    method: "POST",
                    path: "/api/v1/studio/batches/\(batch.id)/jobs/delete",
                    body: ["job_ids": uniqueIds]
                )
                let deletedCount = (obj["deleted_count"] as? Int) ?? uniqueIds.count
                if let rawBatch = obj["batch"],
                   let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
                   let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                    currentBatch = decoded
                    upsertBatch(decoded)
                    if let curPreview = previewVideoPath,
                       !decoded.jobs.contains(where: { $0.outputPath == curPreview }) {
                        previewVideoPath = decoded.jobs.first(where: { $0.outputPath != nil })?.outputPath
                    }
                }
                for jid in uniqueIds {
                    selectedJobIds.remove(jid)
                    expandedJobIds.remove(jid)
                }
                showNotice("已删除 \(deletedCount) 条文案/任务", isError: false)
            } catch {
                showNotice("删除文案失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func deleteCurrentBatch() {
        guard !isRunningADK, !isPostEditing, let batch = currentBatch else { return }
        let targetId = batch.id
        let targetName = batch.name
        Task {
            do {
                _ = try await apiRequest(method: "DELETE", path: "/api/v1/studio/batches/\(targetId)")
                batches.removeAll { $0.id == targetId }
                currentBatch = batches.first
                selectedJobIds.removeAll()
                expandedJobIds.removeAll()
                previewVideoPath = currentBatch?.jobs.first(where: { $0.outputPath != nil })?.outputPath
                showNotice("已删除历史批次「\(targetName)」", isError: false)
            } catch {
                showNotice("删除历史批次失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    @discardableResult
    func postEditJob(jobId: String, operation: String, extraParams: [String: Any] = [:]) async -> Bool {
        guard !isRunningADK, !isPostEditing, let batch = currentBatch else { return false }
        isPostEditing = true
        defer { isPostEditing = false }

        var body = extraParams
        body["operation"] = operation
        showNotice("正在执行后期处理（\(operation)）…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/post-edit",
                body: body
            )
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                currentBatch = decoded
                upsertBatch(decoded)
            }
            if let outPath = obj["output_path"] as? String, !outPath.isEmpty {
                previewVideoPath = outPath
            }
            let detail = ((obj["job"] as? [String: Any])?["detail"] as? String) ?? "后期处理完成"
            showNotice(detail, isError: false)
            return true
        } catch {
            showNotice("后期处理失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    @discardableResult
    func redubJobWithSeedAudio(
        jobId: String,
        mode: String,
        prompt: String,
        sfxPrompt: String = "",
        useRefVoice: Bool = true,
        useVideoRef: Bool = false,
        expression: String = "自然",
        speed: Int = 0,
        replaceVideoAudio: Bool = true,
        mixWithOriginal: Bool = false
    ) async -> Bool {
        guard !isRunningADK, !isPostEditing, let batch = currentBatch else { return false }
        isPostEditing = true
        defer { isPostEditing = false }

        var body: [String: Any] = [
            "mode": mode,
            "prompt": prompt,
            "sfx_prompt": sfxPrompt,
            "use_ref_voice": useRefVoice,
            "use_video_ref": useVideoRef,
            "expression": expression,
            "speed": speed,
            "replace_video_audio": replaceVideoAudio,
            "mix_with_original": mixWithOriginal,
            "normalize_loudness": true
        ]
        if let refPath = lockedRefs[.referenceAudio]?.path, !refPath.isEmpty {
            body["ref_audio_path"] = refPath
        }
        showNotice("已通过即梦 CLI（dreamina-canvas）提交 Seed Audio 1.5，请稍候…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/seed-audio",
                body: body
            )
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                currentBatch = decoded
                upsertBatch(decoded)
            }
            if let outPath = obj["output_path"] as? String, !outPath.isEmpty {
                previewVideoPath = outPath
            }
            let detail = ((obj["job"] as? [String: Any])?["detail"] as? String) ?? "即梦 Seed Audio 1.5 配音完成"
            showNotice(detail, isError: false)
            return true
        } catch {
            showNotice("即梦 Seed Audio 1.5 配音失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    func runCurrentBatchVideos(onlyJobId: String? = nil, jobIds: [String]? = nil) {
        guard !isRunningADK, let batch = currentBatch else { return }
        guard coreThreeReferencesLocked else {
            showNotice("请至少在左侧上传并锁定 3 份核心参考（花花、大厅、参考音频；4素材提示词另需门头），再点击生成视频", isError: true)
            return
        }
        let cleanedJobIds = (jobIds ?? []).filter { !$0.isEmpty }
        if jobIds != nil && cleanedJobIds.isEmpty {
            showNotice("请至少勾选 1 条未完成的文案再生成视频", isError: true)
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
            if let oPath = job.outfitPath, !oPath.isEmpty {
                patch["outfit_path"] = oPath
                if let oId = job.outfitId { patch["outfit_id"] = oId }
                if let oName = job.outfitName { patch["outfit_name"] = oName }
            }
            edits[job.id] = patch
        }
        let refsMap: [String: String] = [
            "protagonist": wardrobeOutfits.first?.path ?? lockedRefs[.protagonist]?.path ?? "",
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]
        var body: [String: Any] = [
            "edits": edits,
            "references": refsMap,
            "protagonist_wardrobe": wardrobePayload,
            "wardrobe_mode": wardrobeMode.rawValue,
            "wardrobe_start_index": wardrobeNextIndex,
            "model_id": selectedModelId,
            "ratio": ratio,
            "resolution": resolution,
            "enable_sound": enableSound,
            "count": generateCount,
            "normalize_loudness": normalizeLoudness
        ]
        if !cleanedJobIds.isEmpty {
            body["job_ids"] = cleanedJobIds
        } else if let jid = onlyJobId {
            body["only_job_id"] = jid
        }

        let targetHint = !cleanedJobIds.isEmpty
            ? "已选 \(cleanedJobIds.count) 条"
            : (onlyJobId != nil ? "当前 1 条" : "全部未完成项")
        showNotice("正在通过微内核调度提交 LibTV 生视频（\(targetHint) · \(currentModelSpec.name) \(resolution)）…", isError: false)
        Task {
            do {
                _ = try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(batch.id)/produce", body: body)
                if !cleanedJobIds.isEmpty {
                    selectedJobIds.subtract(cleanedJobIds)
                }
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
            "wardrobe_count": wardrobeOutfits.count,
            "wardrobe_mode": wardrobeMode.rawValue,
            "wardrobe_names": wardrobeOutfits.map(\.name),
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
            if let wm = payload["wardrobe_mode"] as? String {
                let low = wm.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                if ["random", "shuffle", "随机", "随机穿搭"].contains(low) {
                    setWardrobeMode(.random)
                } else if ["sequential", "order", "顺序", "顺序轮换"].contains(low) {
                    setWardrobeMode(.sequential)
                }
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
