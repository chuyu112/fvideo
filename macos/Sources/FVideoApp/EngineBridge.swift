import AVFoundation
import AppKit
import CryptoKit
import Darwin
import Foundation
import ImageIO
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class AppViewModel: ObservableObject {
    // 4 locked references (3-ref & 4-ref prompts both auto-compatible)
    @Published var lockedRefs: [ReferenceSlot: LockedReference] = [:]
    @Published private(set) var referenceBackups: [ReferenceSlot: [ReferenceBackup]] = [:]
    @Published var referenceBackupSlot: ReferenceSlot?
    @Published private var regionalSceneIndex: RegionSceneIndex?

    // Protagonist Wardrobe (花花衣柜：多套衣服，每条视频顺序轮换或随机切换一套 + Seedream AI 换装生图)
    @Published var wardrobeOutfits: [WardrobeOutfit] = []
    @Published private(set) var wardrobeQualities: [String: WardrobeQuality] = [:]
    @Published private(set) var isReviewingWardrobe = false
    @Published var wardrobeMode: WardrobeMode = .sequential {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var wardrobeNextIndex: Int = 0
    @Published var wardrobeBasePortraitPath: String? = nil
    @Published var showWardrobeManager: Bool = false
    @Published var wardrobeSheetTab: Int = 0 // 0 = 衣柜管理, 1 = AI 换装生图
    @Published var wardrobeAssetCategory: WardrobeAssetCategory = .characters
    @Published private(set) var wardrobeCatalog: [WardrobeCatalogItem] = []
    @Published private(set) var isLoadingWardrobeCatalog = false
    @Published private(set) var wardrobeCatalogError: String?
    @Published var selectedGarmentIds: [String] = []
    @Published var selectedHairstyleId: String?
    @Published var selectedJewelryIds: [String] = []
    @Published var selectedWatchId: String?
    @Published var selectedShoeId: String?
    @Published var isWardrobeTargeted: Bool = false
    @Published var isGarmentDropTargeted: Bool = false
    @Published var manuallyPinnedOutfitJobIds: Set<String> = []
    private var seasonalOutfitIDs: [String: String] = [:]
    private var wardrobeFileSnapshot: Data?

    @Published var narrativeSkeletons: [NarrativeSkeleton] = []
    @Published var contentThemes: [ContentTheme] = []
    @Published var contentSubThemes: [ContentSubTheme] = []
    @Published var showSettings = false
    @Published var isSavingSettings = false
    @Published var studioSettings: StudioAppSettings = .defaults
    @Published private(set) var libtvPricing: LibTVPricing?
    @Published var pricingChangeNotice: String?
    private var lastVerifiedPricing: LibTVPricing?
    @Published private(set) var refreshingLibTVPricing = false
    private var libtvPricingTask: Task<Void, Never>?
    @Published var creationMode: CreationMode = ((UserDefaults.standard.object(forKey: "fvideo.freeCopy") as? Bool) ?? true) ? .free : .template {
        didSet {
            // Remember ordinary writing preferences independently of temporary reference selection.
            if creationMode != .remix {
                UserDefaults.standard.set(creationMode == .free, forKey: "fvideo.freeCopy")
            }
            persistSeparatedModelSelections()
        }
    }
    @Published var freeCopyPlace = ""
    @Published var jadeReference: JadeReference?
    @Published var jadeReferenceLoading = false
    @Published var jadeReferenceError = ""
    @Published var jadeAxes: Set<String> = ["hook", "pace", "conversion"]
    @Published var jadeGoal = "询价"
    var jadeRequest: Task<Void, Never>?

    @Published var skeletonMode: SkeletonMode = .random
    @Published var skeletonNextIndex = 0
    @Published var showSkeletonManager = false
    @Published var skeletonDraft: NarrativeSkeleton?
    @Published var skeletonPendingDeleteId: String?
    @Published private(set) var isSavingSkeletons = false
    @Published private(set) var regeneratingCopyJobIds: Set<String> = []
    @Published private(set) var savingJobIds: Set<String> = []
    private var nextCustomSkeletonNumber = 16

    // AI Try-On Wardrobe Generator state (General image Pro / Seedream 5.0 Pro / Seedream 5.5 / etc.)
    @Published var imageModels: [ImageModelSpec] = ImageModelSpec.defaults
    @Published var wardrobeSelectedImageModelId: String = "general_pro"
    @Published var wardrobeImageRatio: String = "auto"
    @Published var wardrobeDetectedRatio: String = "16:9"
    @Published var wardrobeBaseImageMeta: String = ""
    @Published var wardrobeImageQuality: String = "2K"
    @Published var wardrobeImageCountPerItem: Int = 1
    @Published var wardrobeKeepEmeraldPendant: Bool = true
    @Published var wardrobeExtraPrompt: String = "" {
        didSet { UserDefaults.standard.set(wardrobeExtraPrompt, forKey: "fvideo.wardrobeExtraPrompt") }
    }
    @Published var wardrobeTryOnInputMode: Int = 2 // 0 = 上传服装图, 1 = 文字描述, 2 = 衣柜搭配
    @Published var wardrobeGarmentQueue: [GarmentDraftItem] = []
    @Published var wardrobeTextStylesInput: String = ""
    @Published var isSplittingWardrobeGrid: Bool = false
    @Published var isGeneratingWardrobe: Bool = false
    @Published var wardrobeGenStatus: String = ""

    // Region & video config
    @Published var presetRegions: [RegionOption] = RegionOption.fallbackPresets
    @Published var customRegions: [String] = []
    @Published var selectedRegions: Set<String> = [] {
        didSet {
            if selectedRegions != oldValue { freeCopyPlace = "" }
            reloadRegionalSceneIndex()
            persistSeparatedModelSelections()
        }
    }
    @Published var customRegionInput: String = ""

    // Microkernel hot-swappable LLM model & reasoning effort
    @Published var llmModels: [LLMModelSpec] = LLMModelSpec.defaults
    @Published var selectedLLMModel = LLMModelSpec.copyDefault.id {
        didSet {
            UserDefaults.standard.set(selectedLLMModel, forKey: "fvideo.selectedLLMModel")
            persistSeparatedModelSelections()
        }
    }
    @Published var reasoningEffort = LLMModelSpec.copyDefault.defaultEffort {
        didSet {
            UserDefaults.standard.set(reasoningEffort, forKey: "fvideo.reasoningEffort")
            persistSeparatedModelSelections()
        }
    }
    @Published var directorLLMModel: String = "gpt-6.2-sol" {
        didSet {
            UserDefaults.standard.set(directorLLMModel, forKey: "fvideo.directorLLMModel")
            persistSeparatedModelSelections()
        }
    }
    @Published var directorReasoningEffort: String = "high" {
        didSet {
            UserDefaults.standard.set(directorReasoningEffort, forKey: "fvideo.directorReasoningEffort")
            persistSeparatedModelSelections()
        }
    }

    // 24 Master Templates (P01-P12 + Z01-Z12)
    @Published var masterTemplates: [MasterTemplateSummary] = []
    @Published var selectedTemplateId: String = "" {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var directLoadTaiwanTemplate: Bool = true

    @Published var models: [VideoModelSpec] = VideoModelSpec.defaults
    @Published var selectedModelId: String = VideoModelSpec.defaultLibTV.id {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var ratio: String = "9:16" {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var duration: Int = 26 {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var resolution: String = VideoModelSpec.defaultLibTV.defaultResolution {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var enableSound: Bool = true {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var pronunciationMode = PronunciationMode(
        rawValue: UserDefaults.standard.string(forKey: "fvideo.pronunciationMode") ?? ""
    ) ?? .full {
        didSet {
            UserDefaults.standard.set(pronunciationMode.rawValue, forKey: "fvideo.pronunciationMode")
            persistSeparatedModelSelections()
        }
    }
    var spokenAudioEnabled: Bool { !currentModelSpec.supportsSoundToggle || enableSound }

    @Published var generateCount: Int = 1 {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var enablePortraitCheck: Bool = true
    @Published var variantsPerRegion: Int = 1 {
        didSet { persistSeparatedModelSelections() }
    }
    @Published var hostShareTenths: Int = 5 {
        didSet {
            let clamped = min(9, max(1, hostShareTenths))
            if clamped != hostShareTenths {
                hostShareTenths = clamped
                return
            }
            UserDefaults.standard.set(clamped, forKey: "fvideo.hostShareTenths")
            persistSeparatedModelSelections()
        }
    }
    @Published var concurrency: Int = 2
    @Published var normalizeLoudness: Bool = false
    @Published var brandBrief: String = "" {
        didSet { persistSeparatedModelSelections() }
    }

    // Microkernel production state
    @Published var health = ToolHealth()
    @Published var batches: [BatchRecord] = []
    @Published private(set) var hasOlderBatches = false
    @Published private(set) var isLoadingOlderBatches = false
    @Published private(set) var isRefreshingTasks = false
    @Published private(set) var recreatingHistoryJobs: Set<String> = []
    @Published private(set) var exportingCleanMasters: Set<String> = []
    @Published private(set) var repairingDeliveryJobIds: Set<String> = []
    @Published private(set) var reviewingVideoJobIds: Set<String> = []
    private var batchRefreshID = 0
    @Published var currentBatch: BatchRecord?
    @Published var adkStageLog: [ADKStageEvent] = []
    @Published var isRunningADK: Bool = false
    @Published var isLoggingInLibTV: Bool = false
    @Published var isLoggingInJimeng: Bool = false
    @Published var isLoggingInFlova: Bool = false
    @Published var isLoggingInGrok: Bool = false
    @Published var bannerNotice: String?
    @Published var bannerIsError: Bool = false
    let previewCommands = TaskPreviewCommands()
    @Published var previewVideoPath: String? {
        didSet { if oldValue != previewVideoPath { previewCommands.clear() } }
    }

    func playPreviewVideo(path: String) {
        if previewVideoPath != path { previewVideoPath = path }
        previewCommands.play(URL(fileURLWithPath: path))
    }

    // Microkernel Director Chat state (ContextCompiler + Bounded Memory)
    @Published var piMessages: [PiChatMessage] = []
    @Published var piInput: String = ""
    @Published var isPiThinking: Bool = false

    // UI transient state
    @Published var expandedJobIds: Set<String> = []
    @Published var selectedJobIds: Set<String> = []
    @Published var targetedSlot: ReferenceSlot? = nil
    @Published var isPostEditing: Bool = false
    @Published var preparingEditroom = false
    var editroomSessions: [UUID: EditroomSession] = [:]
    @Published var postEditJobId: String? = nil
    @Published private(set) var postEditBatch: BatchRecord?
    @Published var postEditAudioPath: String?
    @Published var postEditError = ""
    @Published var postSubtitleFont = "黑体"
    @Published var postSplitPoints: [Double] = []
    @Published var postAudioSplitPoints: [Double] = []
    private(set) var postInsertPosition: Double = 0
    @Published var confirmDeleteBatch: Bool = false
    @Published var confirmDeleteJobIds: [String]? = nil

    // Post-Production & Seed Audio 1.5 sheet state (kept on ObservableObject to avoid SwiftUIMacros dependency)
    let materials = TaskMaterialLibrary()
    @Published var postActiveTab: Int = 0
    @Published var postStartSec: Double = 0.0
    @Published var postEndSec: Double = 0.0
    @Published var postCutRangesText: String = ""
    @Published var postVoiceClip: VoiceClip?
    @Published var postBackground: URL?
    @Published var postIsolatedVoice: URL?
    @Published var postFullBackground = true
    @Published var postRecognizedCues: [PreviewSubtitleCue] = []
    @Published var postCutStartSec: Double = 0.0 {
        didSet {
            if postVoiceClip != nil { postVoiceClip?.anchor = postCutStartSec }
        }
    }
    @Published var postCutEndSec: Double = 0.0
    @Published var postMergeClips: [String] = []
    @Published var postCropBottomPct: Double = 0.0
    @Published var postBlurBottomPct: Double = 16.0
    @Published var postCleanSubResolution: String = "480p"
    @Published var postSubtitleText: String = ""
    @Published var postSubtitleZhScript: String = "original"
    @Published var postSubtitleBilingual: Bool = true
    @Published var postSubtitleEnglishText: String = ""
    @Published var postSubtitleAlignASR: Bool = true
    @Published var postSubtitleFontSize: Int = 13
    @Published var postSubtitleEnFontSize: Int = 10
    @Published var postSubtitleZhY: Int = -430
    @Published var postSubtitleEnY: Int = -560
    @Published var postSubtitleUpscale1080p: Bool = true
    @Published var postSubtitleLivePreview: Bool = true
    @Published var postSubtitleMaskBottom: Bool = false
    @Published var postAudioProvider: String = "jimeng.seed_audio_15"
    @Published var postAudioMode: String = "dual_pass"
    @Published var postAudioPrompt: String = ""
    @Published var postSfxPrompt: String = ""
    @Published var postAudioExpression: String = "自然"
    @Published var postAudioSpeed: Double = 0.0
    @Published var postBgmVolumeDb: Double = -14.0
    @Published var postSfxVolumeDb: Double = -8.0
    @Published var postEnableDucking: Bool = true
    @Published var postDuckRatio: Double = 4.0
    @Published var postUseRefVoice: Bool = true
    @Published var postUseVideoRef: Bool = false
    @Published var postReplaceVideoAudio: Bool = true
    @Published var postMixWithOriginal: Bool = false
    // Volcengine Doubao TTS 2.0 (Seed-TTS 2.0) state
    @Published var postDoubaoConfigured: Bool = false
    @Published var postDoubaoShowConfig: Bool = false
    @Published var postDoubaoApiKey: String = ""
    @Published var postDoubaoAppId: String = ""
    @Published var postDoubaoAccessKey: String = ""
    @Published var postDoubaoSpeaker: String = "zh_female_vv_uranus_bigtts"
    @Published var postDoubaoCustomSpeaker: String = ""
    @Published var postDoubaoText: String = ""
    @Published var postDoubaoContext: String = ""
    @Published var postDoubaoSpeechRate: Double = 0.0
    @Published var postDoubaoApplyMode: String = "patch_range"
    @Published var postDoubaoStartSec: Double = 0.0
    @Published var postDoubaoEndSec: Double = 0.0
    // Standalone Seed Voice Studio Plugin state
    @Published var showSeedVoicePlugin: Bool = false
    @Published var seedVoiceEngine: String = "doubao_tts_2_0"
    @Published var seedVoiceMode: String = "single"
    @Published var seedVoiceText: String = ""
    @Published var seedVoiceContextText: String = ""
    @Published var seedVoiceSpeakerA: String = "zh_female_vv_uranus_bigtts"
    @Published var seedVoiceSpeakerB: String = "zh_male_m191_uranus_bigtts"
    @Published var seedVoicePitch: Double = 0.0
    @Published var seedVoiceSpeechRate: Double = 0.0
    @Published var seedVoiceLoudnessRate: Double = 0.0
    @Published var seedVoicePauseMs: Int = 350
    @Published var seedVoiceFormat: String = "mp3"
    @Published var seedVoiceCustomVoices: [SeedVoiceOption] = []
    @Published var seedVoicePresetVoices: [SeedVoiceOption] = [
        SeedVoiceOption(id: "zh_female_vv_uranus_bigtts", label: "Vivi 2.0（自然女声·默认）", note: "", isCustom: false),
        SeedVoiceOption(id: "zh_female_xiaohe_uranus_bigtts", label: "小何 2.0（亲切顾问女声）", note: "", isCustom: false),
        SeedVoiceOption(id: "zh_female_cancan_uranus_bigtts", label: "知性灿灿 2.0（高级讲解女声）", note: "", isCustom: false),
        SeedVoiceOption(id: "zh_male_m191_uranus_bigtts", label: "云舟 2.0（沉稳男声）", note: "", isCustom: false)
    ]
    @Published var seedVoiceHistory: [SeedVoiceHistoryItem] = []
    @Published var isSynthesizingSeedVoice: Bool = false
    @Published var seedVoiceLastAudioPath: String = ""
    @Published var seedVoiceLastMeta: String = ""
    @Published var seedVoiceStatusMessage: String = ""
    @Published var seedVoiceStatusIsError: Bool = false
    @Published var seedVoicePlayingPath: String = ""
    // Standalone Seed Audio 1.5 Video Scoring & SFX Mini-Tool state
    let runwayScoringOnly: Bool
    @Published var showSeedScoringPlugin: Bool = false
    // Standalone & task-linked Local Video Partial Color-Fix Mini-Tool state
    @Published var showColorFixPlugin: Bool = false
    @Published var subtitleRemovalSource: SubtitleRemovalSource?
    @Published var colorFixInitialVideoPath: String = ""
    @Published var colorFixRunId: String = ""
    @Published var colorFixJobId: String = ""
    @Published var colorFixExpectedOutputPath: String = ""
    @Published var seedScoringVideoPath: String = ""
    @Published var seedScoringRunId: String = ""
    @Published var seedScoringJobId: String = ""
    @Published var seedScoringStyleHint: String = ""
    @Published var seedScoringOverallMood: String = ""
    @Published var seedScoringTimeline: [SeedScoringTimelineItem] = []
    @Published var seedScoringBgmPrompt: String = ""
    @Published var seedScoringSfxPrompt: String = ""
    @Published var seedScoringMode: String = "dual_pass"
    @Published var seedScoringProvider: String = "jimeng.seed_audio_15"
    @Published var seedScoringVisionModel: String = UserDefaults.standard.string(forKey: "fvideo.seedScoringVisionModel") ?? "agy:gemini-4-neon" {
        didSet {
            guard !runwayScoringOnly else { return }
            UserDefaults.standard.set(seedScoringVisionModel, forKey: "fvideo.seedScoringVisionModel")
        }
    }
    @Published var seedScoringReasoningEffort: String = UserDefaults.standard.string(forKey: "fvideo.seedScoringReasoningEffort") ?? "high" {
        didSet {
            guard !runwayScoringOnly else { return }
            UserDefaults.standard.set(seedScoringReasoningEffort, forKey: "fvideo.seedScoringReasoningEffort")
        }
    }
    @Published var seedScoringVisionModels: [SeedScoringVisionModelOption] = [
        SeedScoringVisionModelOption(
            id: "agy:gemini-4-neon",
            provider: "google",
            name: "Google · Gemini 4 Neon（推荐）",
            efforts: ["low", "medium", "high", "xhigh"],
            defaultEffort: "high"
        ),
        SeedScoringVisionModelOption(
            id: "agy:gemini-4-hydrogen",
            provider: "google",
            name: "Google · Gemini 4 Hydrogen",
            efforts: ["low", "medium", "high", "xhigh"],
            defaultEffort: "high"
        ),
        SeedScoringVisionModelOption(
            id: "agy:gemini-4-carbon",
            provider: "google",
            name: "Google · Gemini 4 Carbon（轻量快速）",
            efforts: ["low", "medium", "high"],
            defaultEffort: "high"
        ),
        SeedScoringVisionModelOption(
            id: "agy:gemini-pro-orchestrator-neon",
            provider: "google",
            name: "Google · Orchestrator Neon",
            efforts: [],
            defaultEffort: "high"
        ),
        SeedScoringVisionModelOption(
            id: "kimi:kimi-k2.5",
            provider: "kimi",
            name: "Kimi · K2.5（多模态看片）",
            efforts: ["low", "high"],
            defaultEffort: "high"
        ),
    ]
    @Published var seedScoringKimiConfigured: Bool = false
    @Published var seedScoringKimiApiKey: String = ""
    @Published var seedScoringKimiBaseUrl: String = "https://api.moonshot.cn/v1"
    @Published var seedScoringBgmDb: Double = -14.0
    @Published var seedScoringSfxDb: Double = -8.0
    @Published var seedScoringEnableDucking: Bool = (UserDefaults.standard.object(forKey: "fvideo.seedScoringEnableDucking") as? Bool) ?? true {
        didSet {
            guard !runwayScoringOnly else { return }
            UserDefaults.standard.set(seedScoringEnableDucking, forKey: "fvideo.seedScoringEnableDucking")
        }
    }
    @Published var seedScoringDuckRatio: Double = 4.0
    @Published var isAnalyzingSeedScoring: Bool = false
    @Published var isRenderingSeedScoring: Bool = false
    @Published var seedScoringOutputPath: String = ""
    @Published var seedScoringStatusMessage: String = ""
    @Published var seedScoringStatusIsError: Bool = false
    @Published var seedScoringHistory: [SeedScoringHistoryItem] = []
    private var postAudioPreviewPlayer: AVAudioPlayer?

    private func splitKey(_ path: String) -> String {
        let digest = SHA256.hash(data: Data(path.utf8)).map { String(format: "%02x", $0) }.joined()
        return "fvideo.splits." + digest
    }

    func rememberSplits(for path: String) {
        let prefs = UserDefaults.standard
        for (key, points) in [(splitKey(path), postSplitPoints), (splitKey(path) + ".audio", postAudioSplitPoints)] {
            if points.isEmpty { prefs.removeObject(forKey: key) }
            else { prefs.set(points, forKey: key) }
        }
    }

    func editroomSplits(for path: String) -> EditroomSplits {
        let key = splitKey(path)
        return EditroomSplits(video: UserDefaults.standard.array(forKey: key) as? [Double] ?? [],
                              audio: UserDefaults.standard.array(forKey: key + ".audio") as? [Double] ?? [])
    }

    private func loadSplits(for path: String) {
        let key = splitKey(path)
        postSplitPoints = UserDefaults.standard.array(forKey: key) as? [Double] ?? []
        postAudioSplitPoints = UserDefaults.standard.array(forKey: key + ".audio") as? [Double] ?? []
    }

    private func moveSplits(keeping ranges: [[Double]]) {
        func retained(_ points: [Double]) -> [Double] {
            var result = Set<Double>()
            var offset = 0.0
            for range in ranges where range.count == 2 && range[1] > range[0] {
                if offset > 0 { result.insert(offset) }
                for t in points where t > range[0] + 0.001 && t < range[1] - 0.001 {
                    result.insert(offset + t - range[0])
                }
                offset += range[1] - range[0]
            }
            return result.sorted()
        }
        postSplitPoints = retained(postSplitPoints)
        postAudioSplitPoints = retained(postAudioSplitPoints)
    }

    private func shiftedSplits(_ points: [Double], shifts: [[Double]], duration: Double) -> [Double] {
        var result = points
        for shift in shifts where shift.count == 2 {
            result = result.map { $0 >= shift[0] ? $0 + shift[1] : $0 }
            result += [shift[0], shift[0] + shift[1]]
        }
        return Array(Set(result.filter { $0 > 0.001 && $0 < duration - 0.001 })).sorted()
    }

    func openPostEditSheet(for jobId: String, runId: String) {
        guard !isPostEditing, let batch = batches.first(where: { $0.id == runId }),
              !batch.isActive, batch.jobs.contains(where: { $0.id == jobId }) else { return }
        // Keep the selected task fixed even if the workbench changes its active batch.
        postEditBatch = batch
        materials.reset()
        postVoiceClip = nil
        postBackground = nil
        postIsolatedVoice = nil
        postRecognizedCues = []
        postSubtitleLivePreview = true
        postSplitPoints = []
        postAudioSplitPoints = []
        postInsertPosition = 0
        postEditAudioPath = nil
        postEditError = ""
        postEditJobId = jobId
        if let j = batch.jobs.first(where: { $0.id == jobId }) {
            let hasVid = j.outputPath.map { FileManager.default.fileExists(atPath: $0) } ?? false
            loadSplits(for: j.outputPath ?? "")
            postSubtitleZhScript = SubtitleScript.defaultScript(for: j.region)
            // A corrected SRT can differ from the planned copy. Open the actual captions.
            let pair = resolveCompanionSubtitlePaths(for: j.outputPath, job: j)
            postSubtitleText = pair.zh.flatMap { Self.extractPlainLinesFromSrt(path: $0) } ?? j.initialSubtitleText
            postSubtitleEnglishText = pair.en.flatMap { Self.extractPlainLinesFromSrt(path: $0) }
                ?? (j.englishCopywriting ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            postSubtitleBilingual = batch.isScriptBatch || !postSubtitleEnglishText.isEmpty
            postSubtitleAlignASR = !batch.isRunway
            postAudioMode = hasVid ? "dual_pass" : "dialogue"
            postAudioPrompt = hasVid ? "" : j.copywriting
            postSfxPrompt = ""
            postStartSec = 0.0
            postEndSec = 0.0
            postCutRangesText = ""
            postCutStartSec = 0.0
            postCutEndSec = 0.0
            if let out = j.outputPath, FileManager.default.fileExists(atPath: out) {
                postMergeClips = [out]
            } else {
                postMergeClips = []
            }
            postDoubaoText = ""
            postDoubaoStartSec = 0.0
            postDoubaoEndSec = 0.0
            postDoubaoApplyMode = hasVid ? "patch_range" : "preview_only"
            postCropBottomPct = 0.0
            postActiveTab = 0
            postReplaceVideoAudio = hasVid
        }
    }

    func pickLocalVideosForMerge() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
        panel.message = "选择要合并的本地视频片段（可多选，FFmpeg 将自动统一分辨率和音轨）"
        if panel.runModal() == .OK {
            for url in panel.urls {
                let p = url.path
                if !p.isEmpty {
                    postMergeClips.append(p)
                }
            }
        }
    }

    func closePostEditSheet() {
        guard !isPostEditing else { return }
        stopSeedVoicePlayback()
        postEditJobId = nil
        materials.reset()
        postEditBatch = nil
        postVoiceClip = nil
        postBackground = nil
        postIsolatedVoice = nil
        postRecognizedCues = []
        postEditAudioPath = nil
        postEditError = ""
    }

    func playGeneratedAudioPreview(path: String) {
        playSeedVoiceAudio(path: path)
    }

    // Audio preview
    @Published var isPlayingRefAudio: Bool = false
    @Published private(set) var playingReferenceBackupPath: String?
    private var audioPlayer: AVAudioPlayer?

    // Microkernel Control Plane HTTP/SSE connection
    let projectRoot: URL
    let workspaceDir: URL
    let serverBaseURL: URL
    let directorBaseURL: URL
    private let lockedRefsFile: URL
    private let wardrobeFile: URL
    private var managedServerProcess: Process?
    private var sseTask: Task<Void, Never>?
    private var activeRunId: String?
    private var activeRunPollTask: Task<Void, Never>?
    @Published private var submittingVideoJobIds: Set<String> = []
    @Published private(set) var isCreatingVideoTasks = false

    private lazy var apiSession: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 1200
        cfg.timeoutIntervalForResource = 1800
        return URLSession(configuration: cfg)
    }()

    nonisolated static func migrateCopyModelPreferences(in prefs: UserDefaults) {
        let key = "fvideo.neonHighCopyDefaultApplied"
        guard !prefs.bool(forKey: key) else { return }
        prefs.set(LLMModelSpec.copyDefault.id, forKey: "fvideo.selectedLLMModel")
        prefs.set(LLMModelSpec.copyDefault.defaultEffort, forKey: "fvideo.reasoningEffort")
        prefs.set(true, forKey: key)
    }

    init(runwayScoringOnly: Bool = false, apiSession: URLSession? = nil) {
        self.runwayScoringOnly = runwayScoringOnly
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
        let directorEnv = ProcessInfo.processInfo.environment["FVIDEO_DIRECTOR_URL"]?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if let raw = directorEnv, !raw.isEmpty, let parsed = URL(string: raw) {
            self.directorBaseURL = parsed
        } else {
            self.directorBaseURL = URL(string: "http://127.0.0.1:18766")!
        }

        if let apiSession { self.apiSession = apiSession }
        // A temporary TVC scoring editor shares the running server, never its lifecycle.
        guard !runwayScoringOnly else { return }
        try? FileManager.default.createDirectory(at: workspaceDir, withIntermediateDirectories: true)
        loadLocalSkeletonLibrary()
        let prefs = UserDefaults.standard
        Self.migrateCopyModelPreferences(in: prefs)
        if let savedModel = prefs.string(forKey: "fvideo.selectedLLMModel"), !savedModel.isEmpty {
            self.selectedLLMModel = savedModel
        }
        if let savedEffort = prefs.string(forKey: "fvideo.reasoningEffort"), !savedEffort.isEmpty {
            self.reasoningEffort = savedEffort
        }
        if let savedDirectorModel = UserDefaults.standard.string(forKey: "fvideo.directorLLMModel"), !savedDirectorModel.isEmpty {
            self.directorLLMModel = savedDirectorModel
        }
        if let savedDirectorEffort = UserDefaults.standard.string(forKey: "fvideo.directorReasoningEffort"), !savedDirectorEffort.isEmpty {
            self.directorReasoningEffort = savedDirectorEffort
        }
        persistSeparatedModelSelections()
        if let savedExtra = UserDefaults.standard.string(forKey: "fvideo.wardrobeExtraPrompt") {
            self.wardrobeExtraPrompt = savedExtra
        }
        let savedHostShare = UserDefaults.standard.integer(forKey: "fvideo.hostShareTenths")
        if (1...9).contains(savedHostShare) {
            self.hostShareTenths = savedHostShare
        }
        loadLockedReferences()
        reloadReferenceBackups()
        reloadRegionalSceneIndex()
        loadWardrobe()
        persistSeparatedModelSelections()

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
            // The daemon can outlive the app. Reattach once per launch, never resubmit.
            _ = try? await apiRequest(method: "POST", path: "/api/v1/studio/tvc/runway/reconnect", timeout: 5)
            await loadWardrobeCatalog()
            await ensureDirectorRunning()
            await pushDirectorSelectionToPi()
            await refreshEnvironment()
            await loadBatches()
            await refreshActiveWardrobeJob()
            await loadPiHistory()
            startEventStream()
        }
    }

    nonisolated static func discoverProjectRoot() -> URL {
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
        libtvPricingTask?.cancel()
        libtvPricingTask = nil
        managedServerProcess = nil
    }

    // MARK: - Computed Properties & Sync Helpers

    var protagonistLocked: Bool {
        FileManager.default.fileExists(atPath: activeWardrobeProtagonistPath)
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

    var availableVideoPlatforms: [(id: String, label: String)] {
        var seen: Set<String> = []
        var result: [(id: String, label: String)] = []
        for m in models {
            if !seen.contains(m.platform) {
                seen.insert(m.platform)
                result.append((m.platform, m.platformLabel))
            }
        }
        return result.isEmpty
            ? [("libtv", "LibTV"), ("dreamina", "即梦 (Dreamina)"), ("flova", "Flova")]
            : result
    }

    var activeVideoPlatform: String {
        currentModelSpec.platform
    }

    var videoModelsForActivePlatform: [VideoModelSpec] {
        let filtered = models.filter { $0.platform == activeVideoPlatform }
        return filtered.isEmpty ? models : filtered
    }

    func selectVideoPlatform(_ platform: String) {
        let candidates = models.filter { $0.platform == platform }
        guard !candidates.isEmpty else { return }
        if candidates.contains(where: { $0.id == selectedModelId }) {
            return
        }
        let currentName = currentModelSpec.name.lowercased()
        if let preferred = candidates.first(where: { $0.id == VideoModelSpec.defaultLibTV.id }) {
            selectedModelId = preferred.id
        } else if let matched = candidates.first(where: { $0.name.lowercased() == currentName }) {
            selectedModelId = matched.id
        } else if let hw = candidates.first(where: { $0.id.contains("happywan") }) {
            selectedModelId = hw.id
        } else {
            selectedModelId = candidates[0].id
        }
        syncVideoParamsForSelectedModel()
    }

    var currentLLMModelSpec: LLMModelSpec {
        llmModels.first(where: { $0.id == selectedLLMModel }) ?? LLMModelSpec.copyDefault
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
        if spec.provider == "grok_build" {
            let clean = spec.id.replacingOccurrences(of: "grok:", with: "")
            if spec.efforts.isEmpty {
                return "Grok · \(clean)"
            }
            return "Grok · \(clean) (\(reasoningEffort))"
        }
        let cleanId = spec.id.replacingOccurrences(of: "agy:", with: "")
        if spec.efforts.isEmpty {
            return "anti-gravity · \(cleanId)"
        }
        return "anti-gravity · \(cleanId) (\(reasoningEffort))"
    }

    var directorLLMBadgeText: String {
        let spec = directorLLMModelSpec
        if spec.provider == "codex" {
            return "Codex · \(directorLLMModel) (\(directorReasoningEffort))"
        }
        if spec.provider == "grok_build" {
            let clean = spec.id.replacingOccurrences(of: "grok:", with: "")
            if spec.efforts.isEmpty {
                return "Grok · \(clean)"
            }
            return "Grok · \(clean) (\(directorReasoningEffort))"
        }
        let cleanId = spec.id.replacingOccurrences(of: "agy:", with: "")
        if spec.efforts.isEmpty {
            return "anti-gravity · \(cleanId)"
        }
        return "anti-gravity · \(cleanId) (\(directorReasoningEffort))"
    }

    func llmProviderTitle(_ provider: String) -> String {
        switch provider {
        case "grok_build": return "Grok"
        case "agy": return "anti-gravity"
        case "codex": return "Codex"
        default: return provider
        }
    }

    func liveCopySelection() -> [String: Any] {
        let spec = currentLLMModelSpec
        return [
            "panel": "left",
            "role": "copy_storyboard",
            "provider": spec.provider,
            "provider_name": llmProviderTitle(spec.provider),
            "model_id": selectedLLMModel,
            "model_name": spec.displayName,
            "reasoning_effort": reasoningEffort,
            "badge": activeLLMBadgeText
        ]
    }

    func liveDirectorSelection() -> [String: Any] {
        let spec = directorLLMModelSpec
        return [
            "panel": "right",
            "role": "director",
            "provider": spec.provider,
            "provider_name": llmProviderTitle(spec.provider),
            "model_id": directorLLMModel,
            "model_name": spec.displayName,
            "reasoning_effort": directorReasoningEffort,
            "badge": directorLLMBadgeText
        ]
    }

    var freeDurationRange: ClosedRange<Int> {
        let model = currentModelSpec
        return SpokenTiming.freeRange(minimum: model.minDuration, maximum: model.maxDuration)
    }

    private func copySettings(regions: [String]) -> [String: Any] {
        if creationMode == .free {
            let range = freeDurationRange
            var settings: [String: Any] = [
                "free_copy": true, "wardrobe_mode": WardrobeMode.random.rawValue,
                "auto_duration": true, "min_duration": range.lowerBound, "duration": range.upperBound
            ]
            let place = freeCopyPlace.trimmingCharacters(in: .whitespacesAndNewlines)
            if regions.count == 1 && !place.isEmpty { settings["free_copy_place"] = place }
            return settings
        }
        return [
            "auto_duration": false, "min_duration": duration, "duration": duration,
            "free_copy": false, "skeleton_mode": skeletonMode.rawValue,
            "host_share_tenths": hostShareTenths, "brand_brief": brandBrief
        ]
    }

    func persistSeparatedModelSelections(writeRunConfig: Bool = false) {
        let copy = liveCopySelection()
        let director = liveDirectorSelection()
        writeWorkspaceJSON(copy, name: "copy_model_selection.json")
        writeWorkspaceJSON(director, name: "director_model_selection.json")
        if writeRunConfig {
            var record = copy
            record["this_file_is"] = "left_panel_copy_model_at_launch"
            record["not_the_director_model"] = true
            writeWorkspaceJSON(record, name: "last_run_config.json")
        }
        let refsMap: [String: String] = [
            "protagonist": activeWardrobeProtagonistPath,
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]
        writeWorkspaceJSON(
            [
                "regions": orderedSelectedRegions,
                "ratio": ratio,
                "resolution": resolution,
                "pronunciation_mode": pronunciationMode.forRegions(orderedSelectedRegions).rawValue,
                "model_id": selectedModelId,
                "llm_model": selectedLLMModel,
                "reasoning_effort": reasoningEffort,
                "template_id": "",
                "direct_load_taiwan_template": false,
                "enable_sound": enableSound,
                "count": generateCount,
                "variants_per_region": variantsPerRegion,
                "wardrobe_mode": wardrobeMode.rawValue,
                "wardrobe_start_index": wardrobeNextIndex,
                "skeleton_start_index": skeletonNextIndex,
                "enable_portrait_check": enablePortraitCheck,
                "concurrency": concurrency,
                "normalize_loudness": normalizeLoudness,
                "references": refsMap,
                "protagonist_wardrobe": wardrobePayload
            ].merging(copySettings(regions: orderedSelectedRegions)) { _, setting in setting },
            name: "left_panel_defaults.json"
        )
    }

    private func writeWorkspaceJSON(_ object: [String: Any], name: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys]) else {
            return
        }
        let url = workspaceDir.appendingPathComponent(name)
        try? data.write(to: url, options: .atomic)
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
        duration = min(max(duration, max(4, spec.minDuration)), spec.maxDuration)
        generateCount = 1
        variantsPerRegion = min(20, max(1, variantsPerRegion))
    }

    var directorLLMModelSpec: LLMModelSpec {
        llmModels.first(where: { $0.id == directorLLMModel }) ?? LLMModelSpec.defaults[0]
    }

    func syncDirectorReasoningEffort() {
        let spec = directorLLMModelSpec
        if !spec.efforts.isEmpty && !spec.efforts.contains(directorReasoningEffort) {
            directorReasoningEffort = spec.defaultEffort
        }
    }

    func syncReasoningEffortForSelectedLLM() {
        let spec = currentLLMModelSpec
        if !spec.efforts.isEmpty && !spec.efforts.contains(reasoningEffort) {
            reasoningEffort = spec.defaultEffort
        }
    }

    // MARK: - Portable Repo-Backed Asset Library (`assets_library/`)

    private var assetsLibraryDir: URL {
        let dir = projectRoot.appendingPathComponent("assets_library", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private var repoRefsDir: URL {
        let dir = assetsLibraryDir.appendingPathComponent("refs", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private var repoLockedRefsFile: URL {
        assetsLibraryDir.appendingPathComponent("locked_refs.json")
    }

    private var repoWardrobeFile: URL {
        assetsLibraryDir.appendingPathComponent("wardrobe.json")
    }

    /// Resolve a portable relative path (e.g. `assets_library/wardrobe/...`) or remap a foreign Mac absolute path.
    private func resolveAssetPath(_ rawPath: String) -> String {
        let trimmed = rawPath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        let fm = FileManager.default
        if !trimmed.hasPrefix("/") {
            return projectRoot.appendingPathComponent(trimmed).path
        }
        if fm.fileExists(atPath: trimmed) {
            return trimmed
        }
        for marker in ["/assets_library/", "/workspace/"] {
            if let range = trimmed.range(of: marker) {
                let rel = String(trimmed[trimmed.index(after: range.lowerBound)...])
                let candidate = projectRoot.appendingPathComponent(rel).path
                if fm.fileExists(atPath: candidate) {
                    return candidate
                }
            }
        }
        return trimmed
    }

    /// Convert an absolute path inside `projectRoot` into a portable relative path for GitHub sync.
    private func toPortablePath(_ absPath: String) -> String {
        let rootPrefix = projectRoot.path.hasSuffix("/") ? projectRoot.path : (projectRoot.path + "/")
        if absPath.hasPrefix(rootPrefix) {
            return String(absPath.dropFirst(rootPrefix.count))
        }
        return absPath
    }

    // MARK: - Reference Locking

    private func referenceBackupDirectory(for slot: ReferenceSlot) -> URL {
        assetsLibraryDir.appendingPathComponent("reference_backups", isDirectory: true)
            .appendingPathComponent(slot.rawValue, isDirectory: true)
    }

    func referenceBackupFiles(for slot: ReferenceSlot, directory: URL? = nil) -> [ReferenceBackup] {
        let keys: [URLResourceKey] = [.isRegularFileKey, .isSymbolicLinkKey]
        let files = (try? FileManager.default.contentsOfDirectory(
            at: directory ?? referenceBackupDirectory(for: slot), includingPropertiesForKeys: keys, options: .skipsHiddenFiles
        )) ?? []
        return files.filter { url in
            guard let type = UTType(filenameExtension: url.pathExtension),
                  type.conforms(to: slot.isAudio ? .audio : .image),
                  let values = try? url.resourceValues(forKeys: Set(keys)) else { return false }
            return values.isRegularFile == true && values.isSymbolicLink != true
        }.sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
            .map { ReferenceBackup(url: $0) }
    }

    func reloadReferenceBackups() {
        referenceBackups = Dictionary(uniqueKeysWithValues: ReferenceSlot.allCases.filter(\.supportsBackups).map {
            ($0, referenceBackupFiles(for: $0))
        })
    }

    func reloadRegionalSceneIndex() {
        let candidates = [assetsLibraryDir, workspaceDir]
        regionalSceneIndex = candidates.lazy.compactMap { directory in
            let url = directory.appendingPathComponent("region_packs.json")
            guard let data = try? Data(contentsOf: url) else { return nil }
            return try? JSONDecoder().decode(RegionSceneIndex.self, from: data)
        }.first
    }

    func sceneChoices(regionID: String, slot: ReferenceSlot) -> RegionSceneChoices {
        let scenes = regionalSceneIndex?.regions[regionID]?.scenes ?? [:]
        let keys = slot == .lobby ? ["showroom", "clubhouse"] : [slot.rawValue]
        var candidates: [URL] = []
        for key in keys {
            let paths = (scenes[key] ?? []).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
            let available = paths.map { URL(fileURLWithPath: $0, relativeTo: projectRoot).standardizedFileURL }.filter {
                (try? $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
            }
            // The workflow blocks a configured group when every file in that group is missing.
            if !paths.isEmpty && available.isEmpty { return .missing(paths) }
            candidates.append(contentsOf: available)
        }
        return candidates.isEmpty ? .sharedDefault(lockedRefs[slot]) : .regional(candidates)
    }

    func openReferenceBackups(for slot: ReferenceSlot) {
        reloadReferenceBackups()
        referenceBackupSlot = slot
    }

    func storeReferenceBackup(slot: ReferenceSlot, source: URL, filename: String? = nil, in folder: URL? = nil) throws -> ReferenceBackup {
        if slot.isAudio {
            guard try AVAudioPlayer(contentsOf: source).duration > 0 else {
                throw CocoaError(.fileReadCorruptFile)
            }
        } else {
            guard let image = CGImageSourceCreateWithURL(source as CFURL, nil), CGImageSourceGetCount(image) > 0 else {
                throw CocoaError(.fileReadCorruptFile)
            }
        }
        guard let type = UTType(filenameExtension: source.pathExtension),
              type.conforms(to: slot.isAudio ? .audio : .image) else {
            throw CocoaError(.fileReadUnsupportedScheme)
        }
        let contents = try Data(contentsOf: source, options: .mappedIfSafe)
        let digest = SHA256.hash(data: contents)
        for backup in referenceBackupFiles(for: slot, directory: folder) {
            let size = try? backup.url.resourceValues(forKeys: [.fileSizeKey]).fileSize
            guard size == contents.count, let bytes = try? Data(contentsOf: backup.url, options: .mappedIfSafe) else { continue }
            if SHA256.hash(data: bytes) == digest { return backup }
        }

        let directory = folder ?? referenceBackupDirectory(for: slot)
        let fm = FileManager.default
        try fm.createDirectory(at: directory, withIntermediateDirectories: true)
        let basename = filename.map { URL(fileURLWithPath: $0).deletingPathExtension().lastPathComponent }
            ?? source.deletingPathExtension().lastPathComponent
        let ext = source.pathExtension.lowercased()
        var destination = directory.appendingPathComponent(basename).appendingPathExtension(ext)
        if fm.fileExists(atPath: destination.path) {
            destination = directory.appendingPathComponent("\(basename)-\(UUID().uuidString.prefix(8))").appendingPathExtension(ext)
        }
        try contents.write(to: destination, options: .atomic)
        return ReferenceBackup(url: destination)
    }

    func importReferenceBackups(slot: ReferenceSlot, urls: [URL], into folder: URL? = nil) {
        guard slot.supportsBackups, !urls.isEmpty else { return }
        let before = referenceBackupFiles(for: slot, directory: folder).count
        var failures = 0
        for url in urls {
            do {
                _ = try storeReferenceBackup(slot: slot, source: url, in: folder)
            } catch {
                failures += 1
            }
        }
        reloadReferenceBackups()
        let added = referenceBackupFiles(for: slot, directory: folder).count - before
        let failureText = failures == 0 ? "" : "，\(failures) 个文件无法导入"
        showNotice("「\(slot.title)」新增 \(added) 个备份\(failureText)", isError: failures > 0)
    }

    func useReferenceBackup(_ backup: ReferenceBackup, slot: ReferenceSlot) {
        guard slot.supportsBackups, referenceBackupFiles(for: slot).contains(backup) else {
            showNotice("备份文件已不存在", isError: true)
            reloadReferenceBackups()
            return
        }
        loadLockedReferences()
        if let previous = lockedRefs[slot], previous.path != backup.id {
            do {
                _ = try storeReferenceBackup(slot: slot, source: URL(fileURLWithPath: previous.path), filename: previous.filename)
            } catch {
                showNotice("无法备份当前「\(slot.title)」：\(error.localizedDescription)", isError: true)
                return
            }
        }
        if lockedRefs[slot]?.path != backup.id {
            lockedRefs[slot] = LockedReference(path: backup.id, filename: backup.filename, durationSec: nil, warning: nil)
            saveLockedReferences()
            if slot.isAudio {
                stopAudioPreview()
                Task { await probeReferenceAudio(path: backup.id) }
            }
        }
        reloadReferenceBackups()
        showNotice("已使用「\(slot.title)」备份：\(backup.filename)", isError: false)
    }

    func setReference(slot: ReferenceSlot, sourceURL: URL) {
        if slot.supportsBackups {
            do {
                let backup = try storeReferenceBackup(slot: slot, source: sourceURL)
                useReferenceBackup(backup, slot: slot)
            } catch {
                showNotice("锁定「\(slot.title)」失败：\(error.localizedDescription)", isError: true)
            }
            return
        }
        let refsDir = repoRefsDir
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
        playReferenceAudio(path: path, isBackup: false)
    }

    func toggleReferenceBackupPreview(_ backup: ReferenceBackup) {
        if playingReferenceBackupPath == backup.id {
            stopAudioPreview()
            return
        }
        playReferenceAudio(path: backup.id, isBackup: true)
    }

    private func playReferenceAudio(path: String, isBackup: Bool) {
        stopAudioPreview()
        do {
            let player = try AVAudioPlayer(contentsOf: URL(fileURLWithPath: path))
            guard PreviewPlayback.play(player, onStop: { [weak self, weak player] in
                guard let player, self?.audioPlayer === player else { return }
                self?.stopAudioPreview()
            }) else { throw URLError(.cannotDecodeContentData) }
            audioPlayer = player
            isPlayingRefAudio = !isBackup
            playingReferenceBackupPath = isBackup ? path : nil
            let dur = player.duration
            Task {
                try? await Task.sleep(nanoseconds: UInt64((dur + 0.2) * 1_000_000_000))
                if self.audioPlayer === player && !player.isPlaying {
                    self.stopAudioPreview()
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
        playingReferenceBackupPath = nil
    }

    private func loadLockedReferences() {
        let sourceFile = FileManager.default.fileExists(atPath: repoLockedRefsFile.path)
            ? repoLockedRefsFile
            : lockedRefsFile
        guard let data = try? Data(contentsOf: sourceFile),
              let raw = try? JSONDecoder().decode([String: LockedReference].self, from: data) else { return }
        var loaded: [ReferenceSlot: LockedReference] = [:]
        for (k, v) in raw {
            let resolved = resolveAssetPath(v.path)
            if let slot = ReferenceSlot(rawValue: k), FileManager.default.fileExists(atPath: resolved) {
                var item = v
                item.path = resolved
                loaded[slot] = item
            }
        }
        lockedRefs = loaded
    }

    private func saveLockedReferences() {
        var raw: [String: LockedReference] = [:]
        for (k, v) in lockedRefs {
            var portable = v
            portable.path = toPortablePath(v.path)
            raw[k.rawValue] = portable
        }
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? enc.encode(raw) {
            try? data.write(to: repoLockedRefsFile, options: .atomic)
            try? data.write(to: lockedRefsFile, options: .atomic)
        }
    }

    // MARK: - Protagonist Wardrobe (花花衣柜)

    var wardrobePayload: [[String: String]] {
        usableWardrobeOutfits
            .map { ["id": $0.id, "name": $0.name, "path": $0.path] }
    }

    private var usableWardrobeOutfits: [WardrobeOutfit] {
        wardrobeOutfits.filter { FileManager.default.fileExists(atPath: $0.path) && !wardrobeOutfitIsBlocked($0.path) }
    }

    private var wardrobeRotation: [WardrobeOutfit] {
        let usable = usableWardrobeOutfits
        let recommended = usable.filter { wardrobeQuality(for: $0.path)?.isRecommended == true }
        return recommended.isEmpty || recommended.count == usable.count ? usable : usable + recommended + recommended
    }

    var nextWardrobeOutfitID: String? {
        let cycle = wardrobeRotation
        guard !cycle.isEmpty else { return nil }
        return cycle[wardrobeNextIndex % cycle.count].id
    }

    var nextWardrobeDisplayIndex: Int? {
        wardrobeOutfits.firstIndex { $0.id == nextWardrobeOutfitID }
    }

    private var activeWardrobeProtagonistPath: String {
        let usable = usableWardrobeOutfits
        if let chosen = usable.first(where: { wardrobeQuality(for: $0.path)?.isRecommended == true }) ?? usable.first {
            return chosen.path
        }
        if wardrobeOutfits.isEmpty, let existing = lockedRefs[.protagonist]?.path, !wardrobeOutfitIsBlocked(existing) {
            return existing
        }
        return ""
    }

    func wardrobeQuality(for path: String) -> WardrobeQuality? {
        let file = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        guard let quality = wardrobeQualities[file.path] else { return nil }
        var info = stat()
        guard file.path.withCString({ Darwin.lstat($0, &info) }) == 0 else { return nil }
        let time = Int64(info.st_mtimespec.tv_sec) * 1_000_000_000 + Int64(info.st_mtimespec.tv_nsec)
        let signature = "\(info.st_dev):\(info.st_ino):\(info.st_size):\(time)"
        return signature == quality.imageSignature ? quality : nil
    }

    func wardrobeOutfitIsBlocked(_ path: String) -> Bool {
        wardrobeQuality(for: path)?.isBlocked == true
    }

    private func loadWardrobeQualities() {
        let file = workspaceDir.appendingPathComponent("wardrobe_quality.json")
        let data = try? Data(contentsOf: file)
        let decoded = data.flatMap { try? JSONDecoder().decode([String: WardrobeQuality].self, from: $0) } ?? [:]
        if decoded != wardrobeQualities { wardrobeQualities = decoded }
    }

    func reviewWardrobeQuality(outfitID: String? = nil) {
        guard !isReviewingWardrobe else { return }
        isReviewingWardrobe = true
        let body: [String: Any] = outfitID.map { ["outfit_id": $0] } ?? [:]
        Task {
            defer { isReviewingWardrobe = false }
            do {
                var progress = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/quality", body: body)
                while progress["status"] as? String == "running" {
                    try await Task.sleep(nanoseconds: 4_000_000_000)
                    loadWardrobeQualities()
                    progress = try await apiRequest(method: "GET", path: "/api/v1/studio/wardrobe/quality")
                }
                loadWardrobeQualities()
                syncPrimaryProtagonistFromWardrobe()
                applyWardrobeToCurrentBatch(onlyUnpinned: true)
                let reviewed = progress["reviewed"] as? Int ?? 0
                let failed = progress["failed"] as? Int ?? 0
                let message = progress["error"] as? String ?? "已更新 \(reviewed) 套评分" + (failed > 0 ? "，\(failed) 套未完成" : "")
                showNotice(message, isError: failed > 0 || progress["status"] as? String == "failed")
            } catch {
                showNotice("衣柜评分失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    private func wardrobeDirectory() -> URL {
        let dir = assetsLibraryDir.appendingPathComponent("wardrobe", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private func wardrobeDataOnDisk() -> Data? {
        let source = FileManager.default.fileExists(atPath: repoWardrobeFile.path) ? repoWardrobeFile : wardrobeFile
        return try? Data(contentsOf: source)
    }

    func refreshWardrobeFromDisk() {
        loadWardrobeQualities()
        guard wardrobeDataOnDisk() != wardrobeFileSnapshot else { return }
        loadWardrobe()
    }

    private func loadWardrobe() {
        loadWardrobeQualities()
        let fm = FileManager.default
        let dataOnDisk = wardrobeDataOnDisk()
        if let data = dataOnDisk,
           let stored = try? JSONDecoder().decode(WardrobeStorage.self, from: data) {
            wardrobeFileSnapshot = data
            let valid: [WardrobeOutfit] = stored.outfits.compactMap { outfit in
                let resolved = resolveAssetPath(outfit.path)
                guard fm.fileExists(atPath: resolved) else { return nil }
                var copy = outfit
                copy.path = resolved
                if let sgp = copy.sourceGarmentPath, !sgp.isEmpty {
                    copy.sourceGarmentPath = resolveAssetPath(sgp)
                }
                return copy
            }
            if wardrobeMode != stored.mode { wardrobeMode = stored.mode }
            wardrobeOutfits = valid
            wardrobeNextIndex = max(0, stored.nextSequentialIndex) % max(1, wardrobeRotation.count)
            if let bpRaw = stored.basePortraitPath {
                let resolvedBp = resolveAssetPath(bpRaw)
                if fm.fileExists(atPath: resolvedBp) {
                    wardrobeBasePortraitPath = resolvedBp
                } else {
                    wardrobeBasePortraitPath = valid.first?.path ?? lockedRefs[.protagonist]?.path
                }
            } else {
                wardrobeBasePortraitPath = valid.first?.path ?? lockedRefs[.protagonist]?.path
            }
            syncPrimaryProtagonistFromWardrobe()
            refreshWardrobeAutoRatio()
            return
        }
        // Migrate legacy single protagonist image into Wardrobe outfit #1 & Base Portrait Anchor
        if dataOnDisk == nil, let legacy = lockedRefs[.protagonist], fm.fileExists(atPath: legacy.path) {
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
            refreshWardrobeAutoRatio()
        }
    }

    @discardableResult
    private func saveWardrobe() -> Bool {
        guard wardrobeDataOnDisk() == wardrobeFileSnapshot else {
            refreshWardrobeFromDisk()
            showNotice("衣柜已在其他窗口更新，请重试本次操作。", isError: true)
            return false
        }
        let clampedNext = max(0, wardrobeNextIndex) % max(1, wardrobeRotation.count)
        wardrobeNextIndex = clampedNext
        let portableOutfits = wardrobeOutfits.map { outfit -> WardrobeOutfit in
            var copy = outfit
            copy.path = toPortablePath(outfit.path)
            if let sgp = copy.sourceGarmentPath, !sgp.isEmpty {
                copy.sourceGarmentPath = toPortablePath(sgp)
            }
            return copy
        }
        let payload = WardrobeStorage(
            mode: wardrobeMode,
            nextSequentialIndex: clampedNext,
            basePortraitPath: wardrobeBasePortraitPath.map { toPortablePath($0) },
            outfits: portableOutfits
        )
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        do {
            let data = try enc.encode(payload)
            try data.write(to: repoWardrobeFile, options: .atomic)
            wardrobeFileSnapshot = data
            try data.write(to: wardrobeFile, options: .atomic)
            return true
        } catch {
            if wardrobeDataOnDisk() != nil { loadWardrobe() }
            showNotice("保存衣柜失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    var currentImageModelSpec: ImageModelSpec {
        imageModels.first(where: { $0.id == wardrobeSelectedImageModelId }) ?? ImageModelSpec.defaults[0]
    }

    var wardrobeRatioOptions: [String] {
        ["auto"] + currentImageModelSpec.ratios.filter { $0 != "auto" }
    }

    var resolvedWardrobeImageRatio: String {
        if wardrobeImageRatio == "auto" {
            return wardrobeDetectedRatio
        }
        return wardrobeImageRatio
    }

    private static let thumbnailCache: NSCache<NSString, NSImage> = {
        let c = NSCache<NSString, NSImage>()
        c.countLimit = 80
        c.totalCostLimit = 24 * 1024 * 1024 // Hard 24MB RAM ceiling for UI thumbnails
        return c
    }()
    private static var imageInfoCache: [String: (width: Int, height: Int, ratio: String, label: String)] = [:]

    /// Fast downsampled in-memory thumbnail loader so 2K/4K PNG wardrobes render at 60fps with zero main-thread stutter.
    static func cachedThumbnail(path: String, maxPixel: Int = 260) -> NSImage? {
        let cacheKey = "\(path)#\(maxPixel)" as NSString
        if let hit = thumbnailCache.object(forKey: cacheKey) {
            return hit
        }
        let url = URL(fileURLWithPath: path)
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else {
            return nil
        }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel
        ]
        guard let cgImg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else {
            return nil
        }
        let img = NSImage(cgImage: cgImg, size: NSSize(width: cgImg.width, height: cgImg.height))
        let byteCost = max(1, cgImg.width * cgImg.height * 4)
        thumbnailCache.setObject(img, forKey: cacheKey, cost: byteCost)
        return img
    }

    /// Read actual pixel dimensions (respecting EXIF orientation) and snap to the nearest supported ratio (cached in memory).
    static func inspectImageInfo(
        path: String,
        allowedRatios: [String] = ["16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "1:1", "21:9"]
    ) -> (width: Int, height: Int, ratio: String, label: String)? {
        let infoKey = "\(path)|\(allowedRatios.joined(separator: ","))"
        if let cached = imageInfoCache[infoKey] {
            return cached
        }
        let url = URL(fileURLWithPath: path)
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any] else {
            return nil
        }
        var w = (props[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue ?? 0
        var h = (props[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue ?? 0
        let orient = (props[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
        if (5...8).contains(orient) {
            swap(&w, &h)
        }
        guard w > 0 && h > 0 else { return nil }

        let candidates = allowedRatios.filter { $0.contains(":") }
        let actual = Double(w) / Double(h)
        var bestRatio = candidates.first ?? "16:9"
        var bestErr = Double.infinity
        for cand in candidates {
            let parts = cand.split(separator: ":")
            if parts.count == 2,
               let rw = Double(parts[0]),
               let rh = Double(parts[1]),
               rw > 0 && rh > 0 {
                let err = abs(log(actual / (rw / rh)))
                if err < bestErr {
                    bestErr = err
                    bestRatio = cand
                }
            }
        }
        let result = (width: w, height: h, ratio: bestRatio, label: "\(w)×\(h) · \(bestRatio)")
        imageInfoCache[infoKey] = result
        return result
    }

    func refreshWardrobeAutoRatio(preferredPath: String? = nil) {
        let spec = currentImageModelSpec
        let targetPath = preferredPath ?? effectiveBasePortraitPath ?? wardrobeGarmentQueue.first?.garmentPath
        if let p = targetPath,
           let info = Self.inspectImageInfo(path: p, allowedRatios: spec.ratios) {
            wardrobeBaseImageMeta = info.label
            wardrobeDetectedRatio = info.ratio
        } else {
            wardrobeBaseImageMeta = ""
            wardrobeDetectedRatio = spec.ratios.contains("16:9") ? "16:9" : (spec.ratios.first(where: { $0.contains(":") }) ?? "16:9")
        }
    }

    func syncImageParamsForSelectedModel() {
        let spec = currentImageModelSpec
        refreshWardrobeAutoRatio()
        if let matchedQ = spec.qualities.first(where: { $0.lowercased() == wardrobeImageQuality.lowercased() }) {
            wardrobeImageQuality = matchedQ
        } else {
            wardrobeImageQuality = spec.defaultQuality
        }
        if wardrobeImageRatio != "auto" && !spec.ratios.contains(wardrobeImageRatio) {
            wardrobeImageRatio = "auto"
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
        refreshWardrobeFromDisk()
        wardrobeSheetTab = 1
        wardrobeTryOnInputMode = 2
        showWardrobeManager = true
        Task { await loadWardrobeCatalog() }
    }

    func openWardrobeManagerList() {
        refreshWardrobeFromDisk()
        wardrobeSheetTab = 0
        wardrobeAssetCategory = .characters
        showWardrobeManager = true
        Task { await loadWardrobeCatalog() }
    }

    private static let wardrobeCatalogEndpoint = "/api/v1/studio/wardrobe/catalog"

    private func fetchWardrobeCatalog() async throws {
        let object = try await apiRequest(method: "GET", path: Self.wardrobeCatalogEndpoint)
        guard let items = object["items"] as? [[String: Any]] else { throw URLError(.cannotParseResponse) }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        wardrobeCatalog = try decoder.decode([WardrobeCatalogItem].self, from: JSONSerialization.data(withJSONObject: items))
        let byCategory = Dictionary(grouping: wardrobeCatalog, by: \.category)
        selectedGarmentIds = selectedGarmentIds.filter { id in byCategory[.garments]?.contains { $0.id == id } == true }
        selectedJewelryIds = selectedJewelryIds.filter { id in byCategory[.jewelry]?.contains { $0.id == id } == true }
        if byCategory[.hairstyles]?.contains(where: { $0.id == selectedHairstyleId }) != true { selectedHairstyleId = nil }
        if byCategory[.watches]?.contains(where: { $0.id == selectedWatchId }) != true { selectedWatchId = nil }
        if byCategory[.shoes]?.contains(where: { $0.id == selectedShoeId }) != true { selectedShoeId = nil }
    }

    func loadWardrobeCatalog() async {
        guard !isLoadingWardrobeCatalog else { return }
        isLoadingWardrobeCatalog = true
        wardrobeCatalogError = nil
        defer { isLoadingWardrobeCatalog = false }
        do {
            try await fetchWardrobeCatalog()
        } catch {
            wardrobeCatalogError = "加载衣柜单品失败：\(error.localizedDescription)"
        }
    }

    private func updateWardrobeCatalog(method: String, suffix: String, body: [String: Any]? = nil,
                                       query: [URLQueryItem] = []) {
        guard !isLoadingWardrobeCatalog else { return }
        isLoadingWardrobeCatalog = true
        wardrobeCatalogError = nil
        Task {
            defer { isLoadingWardrobeCatalog = false }
            do {
                let result = try await apiRequest(method: method, path: Self.wardrobeCatalogEndpoint + suffix,
                                                  body: body, query: query)
                try await fetchWardrobeCatalog()
                if let added = result["added"] as? [[String: Any]] {
                    let duplicates = result["skipped_duplicates"] as? Int ?? 0
                    showNotice("已入库 \(added.count) 张，跳过 \(duplicates) 张重复图", isError: false)
                }
            } catch {
                wardrobeCatalogError = error.localizedDescription
                showNotice("更新衣柜单品失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func importWardrobeCatalogImages(category: WardrobeAssetCategory, paths: [String], group: String) {
        updateWardrobeCatalog(method: "POST", suffix: "/import", body: [
            "category": category.rawValue, "paths": paths, "group": group
        ])
    }

    func splitGridIntoWardrobeCatalog(category: WardrobeAssetCategory, imagePath: String, gridCount: Int,
                                      group: String, namePrefix: String) {
        updateWardrobeCatalog(method: "POST", suffix: "/split-grid", body: [
            "category": category.rawValue, "image_path": imagePath, "grid_count": gridCount,
            "group": group, "name_prefix": namePrefix
        ])
    }

    func renameWardrobeCatalogItem(id: String, name: String, group: String, tags: [String], note: String,
                                  category: WardrobeAssetCategory) {
        updateWardrobeCatalog(method: "PATCH", suffix: "/\(id)", body: [
            "name": name, "group": group, "tags": tags, "note": note, "category": category.rawValue
        ])
    }

    func deleteWardrobeCatalogItem(id: String, deleteFile: Bool = false) {
        updateWardrobeCatalog(method: "DELETE", suffix: "/\(id)",
                              query: [URLQueryItem(name: "delete_file", value: String(deleteFile))])
    }

    var selectedWardrobeCatalogItems: [WardrobeCatalogItem] {
        let items = Dictionary(uniqueKeysWithValues: wardrobeCatalog.map { ($0.id, $0) })
        let ids = selectedGarmentIds + selectedWardrobeRecipe.assetIDs
        return ids.compactMap { items[$0] }
    }

    private var selectedWardrobeRecipe: WardrobeRecipe {
        WardrobeRecipe(hairstyleId: selectedHairstyleId, jewelryIds: selectedJewelryIds,
                       watchId: selectedWatchId, shoeId: selectedShoeId)
    }

    var wardrobeComboCount: Int {
        max(selectedGarmentIds.count, selectedWardrobeRecipe.assetIDs.isEmpty ? 0 : 1)
    }

    func clearWardrobeCombo() {
        selectedGarmentIds = []
        selectedHairstyleId = nil
        selectedJewelryIds = []
        selectedWatchId = nil
        selectedShoeId = nil
    }

    func setWardrobeCatalogItem(_ item: WardrobeCatalogItem, selected: Bool) {
        switch item.category {
        case .characters: break
        case .garments:
            if selected {
                if !selectedGarmentIds.contains(item.id) { selectedGarmentIds.append(item.id) }
            } else { selectedGarmentIds.removeAll { $0 == item.id } }
        case .hairstyles: selectedHairstyleId = selected ? item.id : nil
        case .jewelry:
            if selected {
                if selectedJewelryIds.count < 3 && !selectedJewelryIds.contains(item.id) { selectedJewelryIds.append(item.id) }
            } else { selectedJewelryIds.removeAll { $0 == item.id } }
        case .watches: selectedWatchId = selected ? item.id : nil
        case .shoes: selectedShoeId = selected ? item.id : nil
        }
    }

    private func wardrobeRecipePayload(_ recipe: WardrobeRecipe) -> [String: Any]? {
        let items = Dictionary(uniqueKeysWithValues: wardrobeCatalog.map { ($0.id, $0) })
        let selected = recipe.assetIDs.compactMap { items[$0] }
        guard selected.count == recipe.assetIDs.count,
              selected.allSatisfy({ FileManager.default.fileExists(atPath: $0.absPath) }),
              let encoded = try? JSONEncoder().encode(recipe),
              let serialized = try? JSONSerialization.jsonObject(with: encoded) as? [String: Any] else { return nil }
        var payload: [String: Any] = [
            "name": selected.map(\.name).joined(separator: " · "),
            "recipe": serialized,
            "jewelry_paths": (recipe.jewelryIds ?? []).compactMap { items[$0]?.absPath }
        ]
        for (key, id) in [("garment_path", recipe.garmentId), ("hairstyle_path", recipe.hairstyleId),
                          ("watch_path", recipe.watchId), ("shoe_path", recipe.shoeId)] {
            if let id, let item = items[id] { payload[key] = item.absPath }
        }
        return payload
    }

    func generateOutfitsFromWardrobeCombo() {
        guard !isGeneratingWardrobe, wardrobeComboCount > 0 else { return }
        let garments: [String?] = selectedGarmentIds.isEmpty ? [nil] : selectedGarmentIds.map { $0 }
        let items = garments.compactMap { garmentId in
            var recipe = selectedWardrobeRecipe
            recipe.garmentId = garmentId
            return wardrobeRecipePayload(recipe)
        }
        guard items.count == garments.count else {
            wardrobeGenStatus = "搭配中有单品图片已移除，请重新选择。"
            return
        }
        submitWardrobeGeneration(items: items)
    }

    private func garmentsDirectory() -> URL {
        let dir = workspaceDir
            .appendingPathComponent("locked_refs", isDirectory: true)
            .appendingPathComponent("garments", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    func setWardrobeBasePortrait(url: URL) {
        refreshWardrobeFromDisk()
        let fm = FileManager.default
        let refsDir = repoRefsDir
        let ext = url.pathExtension.isEmpty ? "png" : url.pathExtension.lowercased()
        let dest = refsDir.appendingPathComponent("wardrobe_base.\(ext)")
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
            guard saveWardrobe() else { return }
            refreshWardrobeAutoRatio(preferredPath: dest.path)
            let dimTag = wardrobeBaseImageMeta.isEmpty ? "" : "（自动识别 \(wardrobeBaseImageMeta)）"
            showNotice("已锁定花花基准角色图：\(url.lastPathComponent)\(dimTag)", isError: false)
        } catch {
            showNotice("设置基准角色图失败：\(error.localizedDescription)", isError: true)
        }
    }

    /// Unified garment importer: accepts ANY mix of single-garment images and multi-outfit collages
    /// (2x1 / 3x1 / 4x1 / 2x2 / 3x2 / 2+3 / 3x3 etc.), automatically detects 1x1 vs multi-grid via backend,
    /// and expands collages into individual selectable items in-place while keeping single garments untouched.
    func addGarmentsToQueue(urls: [URL]) {
        let fm = FileManager.default
        let dir = garmentsDirectory()
        let allowedExts: Set<String> = ["png", "jpg", "jpeg", "webp", "heic", "bmp", "tiff"]
        var staged: [(id: String, groupId: String, name: String, path: String, filename: String)] = []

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
                let resolvedName = stem.isEmpty ? "新衣服 \(wardrobeGarmentQueue.count + 1)" : stem
                wardrobeGarmentQueue.append(
                    GarmentDraftItem(
                        id: gid,
                        name: resolvedName,
                        garmentPath: dest.path,
                        filename: url.lastPathComponent,
                        note: "",
                        enabled: true,
                        sourceImagePath: dest.path,
                        sourceGroupId: gid,
                        sourceName: resolvedName,
                        detectedLayout: "识别中…"
                    )
                )
                staged.append((id: gid, groupId: gid, name: resolvedName, path: dest.path, filename: url.lastPathComponent))
            } catch {
                showNotice("导入衣服图「\(url.lastPathComponent)」失败：\(error.localizedDescription)", isError: true)
            }
        }

        guard !staged.isEmpty else { return }
        wardrobeTryOnInputMode = 0
        if effectiveBasePortraitPath == nil {
            refreshWardrobeAutoRatio(preferredPath: wardrobeGarmentQueue.first?.garmentPath)
        }

        isSplittingWardrobeGrid = true
        wardrobeGenStatus = "正在自动识别 \(staged.count) 张服装图（单件 / 宫格拼图自动拆分）…"

        Task {
            defer { self.isSplittingWardrobeGrid = false }
            var totalResolved = 0
            var splitSummary: [String] = []

            for item in staged {
                let body: [String: Any] = [
                    "image_path": item.path,
                    "grid_count": 0,
                    "layout": "auto",
                    "allow_single": true,
                    "trim_ratio": 0.02,
                    "name_prefix": item.name
                ]
                do {
                    let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/split-grid", body: body)
                    let layout = (obj["layout"] as? String) ?? "1x1"
                    let rawCells = (obj["cells"] as? [[String: Any]]) ?? []
                    var expanded: [GarmentDraftItem] = []
                    for c in rawCells {
                        guard let p = c["path"] as? String,
                              FileManager.default.fileExists(atPath: p) else { continue }
                        let cIdx = (c["index"] as? Int) ?? (expanded.count + 1)
                        let cName = (c["name"] as? String) ?? "\(item.name)-\(cIdx)"
                        expanded.append(
                            GarmentDraftItem(
                                id: "gitem_\(cIdx)_\(UUID().uuidString.prefix(6).lowercased())",
                                name: cName,
                                garmentPath: p,
                                filename: URL(fileURLWithPath: p).lastPathComponent,
                                note: "",
                                enabled: true,
                                sourceImagePath: item.path,
                                sourceGroupId: item.groupId,
                                sourceName: item.name,
                                detectedLayout: layout
                            )
                        )
                    }
                    if expanded.count >= 2,
                       let curIdx = wardrobeGarmentQueue.firstIndex(where: { $0.id == item.id }) {
                        wardrobeGarmentQueue.replaceSubrange(curIdx...curIdx, with: expanded)
                        totalResolved += expanded.count
                        splitSummary.append("\(item.name)(\(layout)→\(expanded.count)件)")
                    } else {
                        if let curIdx = wardrobeGarmentQueue.firstIndex(where: { $0.id == item.id }) {
                            wardrobeGarmentQueue[curIdx].detectedLayout = "1x1"
                        }
                        totalResolved += 1
                    }
                } catch {
                    if let curIdx = wardrobeGarmentQueue.firstIndex(where: { $0.id == item.id }) {
                        wardrobeGarmentQueue[curIdx].detectedLayout = "1x1"
                    }
                    totalResolved += 1
                }
            }

            if splitSummary.isEmpty {
                wardrobeGenStatus = "已导入 \(staged.count) 张单件服装图，可勾选后一键批量生成"
            } else {
                let joined = splitSummary.prefix(3).joined(separator: "、")
                let suffix = splitSummary.count > 3 ? " 等" : ""
                wardrobeGenStatus = "已导入 \(staged.count) 张图 → 自动展开为 \(totalResolved) 件单品（切格：\(joined)\(suffix)）"
            }
            showNotice(wardrobeGenStatus, isError: false)
        }
    }

    func removeGarmentFromQueue(id: String) {
        wardrobeGarmentQueue.removeAll { $0.id == id }
    }

    func clearGarmentQueue() {
        wardrobeGarmentQueue.removeAll()
        wardrobeGenStatus = ""
    }

    func toggleAllGarmentsEnabled(_ enabled: Bool) {
        for idx in wardrobeGarmentQueue.indices {
            wardrobeGarmentQueue[idx].enabled = enabled
        }
    }

    /// Manual override for any garment item or auto-split group:
    /// - gridCount == 1: collapse all sibling cells from the same source image back into 1 unsplit original image.
    /// - gridCount == 0: re-run auto detection (allow_single=true).
    /// - gridCount >= 2: force split original source image into N cells (2/3/4/5/6/8/9) and replace the group in-place.
    func resplitGarmentItem(id: String, gridCount: Int) {
        guard let targetIdx = wardrobeGarmentQueue.firstIndex(where: { $0.id == id }) else { return }
        let target = wardrobeGarmentQueue[targetIdx]
        let groupKey = target.sourceGroupId ?? target.id
        let origPath = target.sourceImagePath ?? target.garmentPath
        let baseName = target.sourceName.isEmpty ? target.name : target.sourceName
        guard FileManager.default.fileExists(atPath: origPath) else { return }

        func replaceGroup(with replacement: [GarmentDraftItem]) {
            let matchingIndices = wardrobeGarmentQueue.indices.filter { idx in
                let it = wardrobeGarmentQueue[idx]
                return (it.sourceGroupId ?? it.id) == groupKey
            }
            guard let firstIdx = matchingIndices.first else { return }
            for idx in matchingIndices.reversed() {
                wardrobeGarmentQueue.remove(at: idx)
            }
            wardrobeGarmentQueue.insert(contentsOf: replacement, at: firstIdx)
        }

        if gridCount == 1 {
            let restored = GarmentDraftItem(
                id: "garment_\(UUID().uuidString.prefix(8).lowercased())",
                name: baseName,
                garmentPath: origPath,
                filename: URL(fileURLWithPath: origPath).lastPathComponent,
                note: target.note,
                enabled: true,
                sourceImagePath: origPath,
                sourceGroupId: groupKey,
                sourceName: baseName,
                detectedLayout: "1x1"
            )
            replaceGroup(with: [restored])
            wardrobeGenStatus = "已将「\(baseName)」还原为单件原图（1×1）"
            showNotice(wardrobeGenStatus, isError: false)
            return
        }

        isSplittingWardrobeGrid = true
        wardrobeGenStatus = gridCount == 0
            ? "正在重新自动识别「\(baseName)」…"
            : "正在将「\(baseName)」按 \(gridCount) 宫格重新切分…"

        let body: [String: Any] = [
            "image_path": origPath,
            "grid_count": gridCount,
            "layout": "auto",
            "allow_single": gridCount == 0,
            "trim_ratio": 0.02,
            "name_prefix": baseName
        ]
        Task {
            defer { self.isSplittingWardrobeGrid = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/split-grid", body: body)
                let layout = (obj["layout"] as? String) ?? (gridCount == 0 ? "1x1" : "\(gridCount)宫")
                let rawCells = (obj["cells"] as? [[String: Any]]) ?? []
                var expanded: [GarmentDraftItem] = []
                for c in rawCells {
                    guard let p = c["path"] as? String,
                          FileManager.default.fileExists(atPath: p) else { continue }
                    let cIdx = (c["index"] as? Int) ?? (expanded.count + 1)
                    let cName = (c["name"] as? String) ?? "\(baseName)-\(cIdx)"
                    expanded.append(
                        GarmentDraftItem(
                            id: "gitem_\(cIdx)_\(UUID().uuidString.prefix(6).lowercased())",
                            name: rawCells.count == 1 ? baseName : cName,
                            garmentPath: rawCells.count == 1 ? origPath : p,
                            filename: URL(fileURLWithPath: rawCells.count == 1 ? origPath : p).lastPathComponent,
                            note: target.note,
                            enabled: true,
                            sourceImagePath: origPath,
                            sourceGroupId: groupKey,
                            sourceName: baseName,
                            detectedLayout: layout
                        )
                    )
                }
                if !expanded.isEmpty {
                    replaceGroup(with: expanded)
                    wardrobeGenStatus = expanded.count == 1
                        ? "「\(baseName)」识别为单件图（1×1）"
                        : "已将「\(baseName)」按 \(layout) 切分为 \(expanded.count) 件单品"
                    showNotice(wardrobeGenStatus, isError: false)
                }
            } catch {
                wardrobeGenStatus = "重新切格失败：\(error.localizedDescription)"
                showNotice(wardrobeGenStatus, isError: true)
            }
        }
    }

    func generateWardrobeOutfits() {
        guard !isGeneratingWardrobe else { return }
        var queuedItems: [(queueId: String?, payload: [String: Any])] = []
        let inputMode = wardrobeTryOnInputMode // 0 = 服装图（单件/宫格自动识别）, 1 = 服装文字描述
        if inputMode == 1 {
            let lines = wardrobeTextStylesInput
                .split(whereSeparator: \.isNewline)
                .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
            for (idx, line) in lines.enumerated() {
                let shortName = String(line.prefix(12))
                queuedItems.append((
                    queueId: nil,
                    payload: [
                        "name": shortName.isEmpty ? "风格穿搭\(idx + 1)" : shortName,
                        "outfit_desc": line
                    ]
                ))
            }
        } else {
            for g in wardrobeGarmentQueue where g.enabled && FileManager.default.fileExists(atPath: g.garmentPath) {
                queuedItems.append((
                    queueId: g.id,
                    payload: [
                        "name": g.name,
                        "garment_path": g.garmentPath,
                        "outfit_desc": g.note
                    ]
                ))
            }
        }

        guard !queuedItems.isEmpty else {
            let errMsg = inputMode == 1
                ? "请至少输入 1 行穿搭风格描述"
                : "请先上传并勾选至少 1 件服装图片"
            showNotice(errMsg, isError: true)
            return
        }

        let submittedIDs = Set(queuedItems.compactMap(\.queueId))
        submitWardrobeGeneration(items: queuedItems.map(\.payload)) {
            if inputMode == 1 {
                self.wardrobeTextStylesInput = ""
            } else {
                self.wardrobeGarmentQueue.removeAll { submittedIDs.contains($0.id) }
            }
        }
    }

    private func submitWardrobeGeneration(items: [[String: Any]], onAccepted: (() -> Void)? = nil) {
        refreshWardrobeFromDisk()
        guard let basePath = effectiveBasePortraitPath else {
            showNotice("请先上传 1 张「花花基准角色图」作为五官与身份参考", isError: true)
            return
        }
        let spec = currentImageModelSpec
        let effectiveRatio = resolvedWardrobeImageRatio
        let totalCount = items.count
        let body: [String: Any] = [
            "base_protagonist_path": basePath,
            "items": items,
            "model_id": spec.id,
            "ratio": effectiveRatio,
            "quality": wardrobeImageQuality,
            "extra_prompt": wardrobeExtraPrompt,
            "keep_emerald_pendant": wardrobeKeepEmeraldPendant,
            "count_per_item": wardrobeImageCountPerItem,
            "assess_quality": true
        ]

        isGeneratingWardrobe = true
        wardrobeGenStatus = "已提交到后台服务（\(spec.name) · \(effectiveRatio) · 共 \(totalCount) 套），App 零卡顿且关闭窗口也会继续生成…"
        showNotice(wardrobeGenStatus, isError: false)

        Task {
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/jobs", body: body)
                if (obj["ok"] as? Bool) == true {
                    onAccepted?()
                    wardrobeGenStatus = "后台换装任务已启动（0/\(totalCount)），完成后自动逐套写入衣柜…"
                } else {
                    self.isGeneratingWardrobe = false
                }
            } catch {
                self.isGeneratingWardrobe = false
                wardrobeGenStatus = "提交后台换装任务失败：\(error.localizedDescription)"
                showNotice(wardrobeGenStatus, isError: true)
            }
        }
    }

    func refreshActiveWardrobeJob() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/wardrobe/jobs/active")
            if let active = obj["active_job"] as? [String: Any],
               (active["status"] as? String) == "running" {
                let done = (active["completed"] as? Int) ?? 0
                let total = (active["total"] as? Int) ?? 0
                let modelName = (active["model_name"] as? String) ?? ""
                isGeneratingWardrobe = true
                wardrobeGenStatus = "后台换装进行中（\(modelName) · \(done)/\(total)），完成后自动入柜…"
            } else if isGeneratingWardrobe {
                isGeneratingWardrobe = false
                loadWardrobe()
            }
        } catch {
            // ignore transient check failure
        }
    }

    func regenerateOutfitWithCurrentModel(_ outfit: WardrobeOutfit) {
        guard !isGeneratingWardrobe else { return }
        refreshWardrobeFromDisk()
        guard let basePath = effectiveBasePortraitPath else {
            showNotice("请先锁定「花花基准角色图」", isError: true)
            return
        }
        var itemObj: [String: Any] = ["name": outfit.name]
        if let recipe = outfit.recipe, !recipe.assetIDs.isEmpty {
            guard let recipePayload = wardrobeRecipePayload(recipe) else {
                showNotice("原配方有单品不可用，请在组合换装台重新选择。", isError: true)
                return
            }
            itemObj = recipePayload
            itemObj["name"] = outfit.name
            itemObj["outfit_desc"] = outfit.sourceDesc
        } else if let gp = outfit.sourceGarmentPath, !gp.isEmpty, FileManager.default.fileExists(atPath: gp) {
            itemObj["garment_path"] = gp
            if let desc = outfit.sourceDesc { itemObj["outfit_desc"] = desc }
        } else if let desc = outfit.sourceDesc, !desc.isEmpty {
            itemObj["outfit_desc"] = desc
        } else {
            itemObj["garment_path"] = outfit.path
            itemObj["outfit_desc"] = "\(outfit.name)。只参考旧角色图里的服装，不参考旧角色图的人脸、发型或妆容。"
        }

        let spec = currentImageModelSpec
        let effectiveRatio = resolvedWardrobeImageRatio
        let body: [String: Any] = [
            "base_protagonist_path": basePath,
            "items": [itemObj],
            "model_id": spec.id,
            "ratio": effectiveRatio,
            "quality": wardrobeImageQuality,
            "extra_prompt": [wardrobeExtraPrompt, "依据基准图重新还原花花的脸，保持服装剪裁自然。",
                             wardrobeQuality(for: outfit.path)?.note ?? ""].filter { !$0.isEmpty }.joined(separator: "\n"),
            "keep_emerald_pendant": wardrobeKeepEmeraldPendant,
            "count_per_item": 1,
            "assess_quality": true,
            "revision": UUID().uuidString
        ]
        isGeneratingWardrobe = true
        wardrobeGenStatus = "正在用 \(spec.name) 重新生成「\(outfit.name)」…"
        showNotice(wardrobeGenStatus, isError: false)

        Task {
            defer { self.isGeneratingWardrobe = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/wardrobe/generate", body: body)
                refreshWardrobeFromDisk()
                if let first = (obj["generated"] as? [[String: Any]])?.first,
                   let path = first["path"] as? String,
                   FileManager.default.fileExists(atPath: path),
                   let idx = wardrobeOutfits.firstIndex(where: { $0.id == outfit.id }) {
                    guard let rating = wardrobeQuality(for: path), rating.isComplete, !rating.isBlocked else {
                        wardrobeGenStatus = "新角色图未通过评分，请重新生成。"
                        showNotice(wardrobeGenStatus, isError: true)
                        return
                    }
                    wardrobeOutfits[idx].path = path
                    wardrobeOutfits[idx].filename = (first["filename"] as? String) ?? URL(fileURLWithPath: path).lastPathComponent
                    wardrobeOutfits[idx].generatedByModel = (first["model_name"] as? String) ?? spec.name
                    guard saveWardrobe() else { return }
                    syncPrimaryProtagonistFromWardrobe()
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
        let before = lockedRefs[.protagonist]
        if let first = wardrobeOutfits.first(where: { $0.path == activeWardrobeProtagonistPath }) {
            lockedRefs[.protagonist] = LockedReference(
                path: first.path,
                filename: first.filename,
                durationSec: nil,
                warning: nil
            )
        } else {
            lockedRefs.removeValue(forKey: .protagonist)
        }
        if before != lockedRefs[.protagonist] { saveLockedReferences() }
    }

    func addWardrobeOutfits(urls: [URL]) {
        refreshWardrobeFromDisk()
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
        guard saveWardrobe() else { return }
        syncPrimaryProtagonistFromWardrobe()
        refreshWardrobeAutoRatio()
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("已添加 \(added) 套衣服到花花衣柜（共 \(wardrobeOutfits.count) 套 · \(wardrobeMode.title)）", isError: false)
        if added > 0 { reviewWardrobeQuality() }
    }

    func removeWardrobeOutfit(id: String) {
        refreshWardrobeFromDisk()
        guard let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        let removed = wardrobeOutfits.remove(at: idx)
        if wardrobeOutfits.isEmpty {
            wardrobeNextIndex = 0
        } else if wardrobeNextIndex >= wardrobeOutfits.count {
            wardrobeNextIndex = 0
        }
        guard saveWardrobe() else { return }
        let wardrobeDirPath = wardrobeDirectory().path
        if removed.path.hasPrefix(wardrobeDirPath) && removed.path != wardrobeBasePortraitPath {
            try? FileManager.default.removeItem(atPath: removed.path)
        }
        if let batch = currentBatch {
            for j in batch.jobs where j.outfitId == id {
                manuallyPinnedOutfitJobIds.remove(j.id)
            }
        }
        syncPrimaryProtagonistFromWardrobe()
        refreshWardrobeAutoRatio()
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("已从花花衣柜移除「\(removed.name)」（剩余 \(wardrobeOutfits.count) 套）", isError: false)
    }

    func renameWardrobeOutfit(id: String, newName: String) {
        refreshWardrobeFromDisk()
        let trimmed = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        wardrobeOutfits[idx].name = trimmed
        guard saveWardrobe() else { return }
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

    func updateWardrobeOutfitOccasion(id: String, newOccasion: String) {
        refreshWardrobeFromDisk()
        guard let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        let trimmed = newOccasion.trimmingCharacters(in: .whitespacesAndNewlines)
        wardrobeOutfits[idx].occasion = trimmed.isEmpty ? nil : trimmed
        saveWardrobe()
    }

    func moveWardrobeOutfit(id: String, offset: Int) {
        refreshWardrobeFromDisk()
        guard let idx = wardrobeOutfits.firstIndex(where: { $0.id == id }) else { return }
        let target = idx + offset
        guard target >= 0 && target < wardrobeOutfits.count else { return }
        wardrobeOutfits.swapAt(idx, target)
        guard saveWardrobe() else { return }
        syncPrimaryProtagonistFromWardrobe()
        if wardrobeMode == .sequential {
            applyWardrobeToCurrentBatch(onlyUnpinned: true)
        }
    }

    func setWardrobeMode(_ mode: WardrobeMode) {
        refreshWardrobeFromDisk()
        guard wardrobeMode != mode else { return }
        wardrobeMode = mode
        guard saveWardrobe() else { return }
        applyWardrobeToCurrentBatch(onlyUnpinned: true)
        showNotice("花花衣柜已切换为「\(mode.title)」模式", isError: false)
    }

    func setWardrobeStartIndex(_ index: Int) {
        refreshWardrobeFromDisk()
        guard !wardrobeOutfits.isEmpty else {
            wardrobeNextIndex = 0
            saveWardrobe()
            return
        }
        guard wardrobeOutfits.indices.contains(index) else { return }
        if index == 0 && wardrobeOutfitIsBlocked(wardrobeOutfits[index].path) {
            wardrobeNextIndex = 0
        } else if let position = wardrobeRotation.firstIndex(where: { $0.id == wardrobeOutfits[index].id }) {
            wardrobeNextIndex = position
        } else {
            showNotice("此角色图低于 60 分，请重新生成", isError: true)
            return
        }
        guard saveWardrobe() else { return }
        if wardrobeMode == .sequential {
            applyWardrobeToCurrentBatch(onlyUnpinned: true)
        }
    }

    func reshuffleWardrobeForCurrentBatch() {
        refreshWardrobeFromDisk()
        guard wardrobeOutfits.count >= 2 else { return }
        applyWardrobeToCurrentBatch(onlyUnpinned: true, forceMode: .random)
        showNotice("已为当前未生成队列重新随机分配花花穿搭", isError: false)
    }

    func assignManualOutfit(jobId: String, outfit: WardrobeOutfit?) {
        loadWardrobeQualities()
        guard var batch = currentBatch,
              let idx = batch.jobs.firstIndex(where: { $0.id == jobId }) else { return }
        if let outfit {
            guard !wardrobeOutfitIsBlocked(outfit.path) else {
                showNotice("此角色图低于 60 分，请重新生成", isError: true)
                return
            }
            if batch.jobs[idx].isFreeCopy && !manuallyPinnedOutfitJobIds.contains(jobId) {
                seasonalOutfitIDs[jobId] = batch.jobs[idx].outfitId
            }
            batch.jobs[idx].outfitId = outfit.id
            batch.jobs[idx].outfitName = outfit.name
            batch.jobs[idx].outfitPath = outfit.path
            manuallyPinnedOutfitJobIds.insert(jobId)
            currentBatch = batch
            upsertBatch(batch)
            let runId = batch.id
            let body: [String: Any] = [
                "outfit_id": outfit.id,
                "outfit_name": outfit.name,
                "outfit_path": outfit.path,
            ]
            Task {
                if let resp = try? await apiRequest(
                    method: "PATCH",
                    path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)",
                    body: body,
                    timeout: 20
                ) {
                    try? applyJobResponse(resp, runId: runId, jobId: jobId)
                }
            }
        } else {
            manuallyPinnedOutfitJobIds.remove(jobId)
            if batch.jobs[idx].isFreeCopy, let original = seasonalOutfitIDs.removeValue(forKey: jobId),
               let outfit = usableWardrobeOutfits.first(where: { $0.id == original }) {
                batch.jobs[idx].outfitId = outfit.id
                batch.jobs[idx].outfitName = outfit.name
                batch.jobs[idx].outfitPath = outfit.path
                currentBatch = batch
                upsertBatch(batch)
            } else {
                applyWardrobeToCurrentBatch(onlyUnpinned: true)
            }
            if let refreshed = currentBatch,
               let rIdx = refreshed.jobs.firstIndex(where: { $0.id == jobId }) {
                let updated = refreshed.jobs[rIdx]
                let runId = refreshed.id
                let body: [String: Any] = [
                    "outfit_id": updated.outfitId ?? "",
                    "outfit_name": updated.outfitName ?? "",
                    "outfit_path": updated.outfitPath ?? "",
                ]
                Task {
                    if let resp = try? await apiRequest(
                        method: "PATCH",
                        path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)",
                        body: body,
                        timeout: 20
                    ) {
                        try? applyJobResponse(resp, runId: runId, jobId: jobId)
                    }
                }
            }
        }
    }

    private func pickWardrobeOutfits(count: Int, mode: WardrobeMode, startIndex: Int) -> [WardrobeOutfit] {
        let valid = mode == .sequential ? wardrobeRotation : usableWardrobeOutfits
        let n = valid.count
        guard n > 0, count > 0 else { return [] }
        if n == 1 { return Array(repeating: valid[0], count: count) }
        if mode == .sequential {
            let base = ((startIndex % n) + n) % n
            return (0..<count).map { valid[(base + $0) % n] }
        }
        let weighted = wardrobeRotation
        if weighted.count != n {
            return (0..<count).map { _ in weighted[Int.random(in: weighted.indices)] }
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
            // Wardrobe refresh must not replace the server's local-season choice with a rotation.
            if job.isFreeCopy, let path = job.outfitPath, FileManager.default.fileExists(atPath: path),
               !wardrobeOutfitIsBlocked(path) { return false }
            if onlyUnpinned && manuallyPinnedOutfitJobIds.contains(job.id) {
                if let p = job.outfitPath, FileManager.default.fileExists(atPath: p), !wardrobeOutfitIsBlocked(p) {
                    return false
                }
                manuallyPinnedOutfitJobIds.remove(job.id)
            }
            return true
        }
        guard !targetIndices.isEmpty else { return }
        let validOutfits = usableWardrobeOutfits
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
        let extra = "\(home)/.grok/bin:\(home)/.local/bin:\(home)/.libtv:/opt/homebrew/bin:/usr/local/bin"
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

    private static let backendWatchDirs = ["server", "workflows", "transports", "kernel", "plugins", "showroom_copy"]
    private static let backendWatchExts: Set<String> = ["py", "yaml", "yml"]

    /// Deterministically compute `YYYY.MM.DD·<sha256[:6]>` matching `server/build_info.py`.
    /// Any edit to backend `.py`/`.yaml`/`.yml` files changes this build tag and triggers auto-restart.
    private func expectedBackendBuild() -> String {
        if let override = ProcessInfo.processInfo.environment["FVIDEO_API_BUILD_OVERRIDE"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !override.isEmpty {
            return override
        }
        let fm = FileManager.default
        let rootURL = projectRoot.standardizedFileURL.resolvingSymlinksInPath()
        let rootPrefix = rootURL.path.hasSuffix("/") ? rootURL.path : rootURL.path + "/"
        var entries: [(rel: String, url: URL)] = []

        for sub in Self.backendWatchDirs {
            let baseURL = rootURL.appendingPathComponent(sub, isDirectory: true)
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: baseURL.path, isDirectory: &isDir), isDir.boolValue else { continue }
            guard let enumerator = fm.enumerator(
                at: baseURL,
                includingPropertiesForKeys: [.isDirectoryKey, .isRegularFileKey, .contentModificationDateKey],
                options: [.skipsHiddenFiles]
            ) else { continue }

            for case let fileURL as URL in enumerator {
                let name = fileURL.lastPathComponent
                if name.hasPrefix(".") || name == "__pycache__" {
                    enumerator.skipDescendants()
                    continue
                }
                let vals = try? fileURL.resourceValues(forKeys: [.isDirectoryKey, .isRegularFileKey])
                if vals?.isDirectory == true { continue }
                guard vals?.isRegularFile == true else { continue }
                let ext = fileURL.pathExtension.lowercased()
                guard Self.backendWatchExts.contains(ext) else { continue }
                let stdPath = fileURL.standardizedFileURL.resolvingSymlinksInPath().path
                guard stdPath.hasPrefix(rootPrefix) else { continue }
                let rel = String(stdPath.dropFirst(rootPrefix.count))
                entries.append((rel: rel, url: fileURL))
            }
        }

        entries.sort { $0.rel.utf8.lexicographicallyPrecedes($1.rel.utf8) }

        var hasher = SHA256()
        var maxMtime: Int = 0
        let newline = Data([0x0A])
        for entry in entries {
            guard let data = try? Data(contentsOf: entry.url) else { continue }
            if let attrs = try? fm.attributesOfItem(atPath: entry.url.path),
               let mdate = attrs[.modificationDate] as? Date {
                let sec = Int(mdate.timeIntervalSince1970)
                if sec > maxMtime { maxMtime = sec }
            }
            hasher.update(data: Data((entry.rel + "\n").utf8))
            hasher.update(data: data)
            hasher.update(data: newline)
        }

        let digestHex = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        let shortHex = String(digestHex.prefix(6))
        let dt = maxMtime > 0 ? Date(timeIntervalSince1970: TimeInterval(maxMtime)) : Date()
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.timeZone = TimeZone.current
        fmt.dateFormat = "yyyy.MM.dd"
        return "\(fmt.string(from: dt))·\(shortHex)"
    }

    private func fetchServerHealthBuild() async -> (alive: Bool, apiBuild: String) {
        var req = URLRequest(url: serverBaseURL.appendingPathComponent("api/v1/health"))
        req.timeoutInterval = 2.0
        do {
            let (data, resp) = try await URLSession.shared.data(for: req)
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                let build = (obj?["api_build"] as? String) ?? ""
                return (true, build)
            }
        } catch {
            // not running yet
        }
        return (false, "")
    }

    private func pingServerHealth(expectedBuild: String? = nil) async -> Bool {
        let isLocal = serverBaseURL.host == "127.0.0.1" || serverBaseURL.host == "localhost"
        let status = await fetchServerHealthBuild()
        health.backendBuild = status.apiBuild
        guard status.alive else { return false }
        if !isLocal { return true }
        let target = expectedBuild ?? expectedBackendBuild()
        return status.apiBuild == target
    }

    func ensureMicrokernelServerRunning() async {
        let isLocal = serverBaseURL.host == "127.0.0.1" || serverBaseURL.host == "localhost"
        let targetBuild = isLocal ? expectedBackendBuild() : ""
        let current = await fetchServerHealthBuild()
        health.backendBuild = current.apiBuild
        if current.alive && (!isLocal || current.apiBuild == targetBuild) {
            return
        }
        guard isLocal else {
            showNotice("无法连接远程 FMcore 控制面：\(serverBaseURL.absoluteString)", isError: true)
            return
        }
        let needsReplace = current.alive && current.apiBuild != targetBuild
        if needsReplace || managedServerProcess == nil || !(managedServerProcess?.isRunning ?? false) {
            let port = serverBaseURL.port ?? 18765
            let daemonScript = projectRoot.appendingPathComponent("scripts/start_microkernel_daemon.py")
            let logFile = workspaceDir.appendingPathComponent("microkernel_server.log")
            let pidFile = workspaceDir.appendingPathComponent("microkernel_server.pid")
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: platformPythonExecutable())
            if FileManager.default.fileExists(atPath: daemonScript.path) {
                var args = [
                    daemonScript.path,
                    "--host", "127.0.0.1",
                    "--port", "\(port)",
                    "--project-root", projectRoot.path,
                    "--log-file", logFile.path,
                    "--pid-file", pidFile.path
                ]
                if needsReplace {
                    args.append("--replace-existing")
                }
                proc.arguments = args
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
                showNotice("启动本地 FMcore 服务失败：\(error.localizedDescription)", isError: true)
                return
            }
        }

        for _ in 0..<40 {
            if await pingServerHealth(expectedBuild: targetBuild) {
                return
            }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        showNotice("本地 FMcore 控制面启动超时，请查看 workspace/fvideo_app/microkernel_server.log", isError: true)
    }

    func apiRequest(
        method: String,
        path: String,
        body: [String: Any]? = nil,
        query: [URLQueryItem] = [],
        timeout: TimeInterval = 300
    ) async throws -> [String: Any] {
        let cleanPath = path.hasPrefix("/") ? String(path.dropFirst()) : path
        let endpoint = serverBaseURL.appendingPathComponent(cleanPath)
        var parts = URLComponents(url: endpoint, resolvingAgainstBaseURL: false)
        if !query.isEmpty { parts?.queryItems = query }
        let url = parts?.url ?? endpoint
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        if path == "/api/v1/studio/libtv/pricing" || path == "/api/v1/studio/batches" || path.hasSuffix("/subtitles") {
            req.cachePolicy = .reloadIgnoringLocalCacheData
        }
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
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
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

        // A task submitted through the Studio API may be new to this window.
        // Fetch only its row. Do not select it or change the editor's draft.
        if VideoTaskRefresh.needsSnapshot(
            event: eventType, runID: runId, node: nodeName,
            known: batches.contains(where: { $0.id == runId })
        ) {
            await refreshBatch(runId: runId)
            return
        }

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
                if var batch = currentBatch?.id == runId ? currentBatch : batches.first(where: { $0.id == runId }),
                   let idx = batch.jobs.firstIndex(where: { $0.id == decodedJob.id }) {
                    batch.jobs[idx] = decodedJob
                    if currentBatch?.id == runId { currentBatch = batch }
                    upsertBatch(batch)
                    if currentBatch?.id == runId, previewVideoPath == nil, let path = decodedJob.preferredPlaybackPath {
                        previewVideoPath = path
                    }
                }
            }

        case "wardrobe_item":
            let previousPaths = Set(wardrobeOutfits.map(\.path))
            refreshWardrobeFromDisk()
            let done = (detail["completed"] as? Int) ?? 0
            let total = (detail["total"] as? Int) ?? 0
            let itemName = (detail["item_name"] as? String) ?? ""
            if wardrobeOutfits.contains(where: { !previousPaths.contains($0.path) }) {
                applyWardrobeToCurrentBatch(onlyUnpinned: true)
            }
            if let error = detail["error"] as? String {
                wardrobeGenStatus = "后台换装进度：\(done)/\(total)（「\(itemName)」失败：\(error)）"
            } else {
                wardrobeGenStatus = "后台换装进度：\(done)/\(total)（已完成「\(itemName)」并自动入柜）"
            }

        case "wardrobe_done":
            isGeneratingWardrobe = false
            loadWardrobe()
            let added = (detail["added"] as? Int) ?? 0
            let modelName = (detail["model_name"] as? String) ?? ""
            let errs = (detail["errors"] as? [[String: Any]]) ?? []
            if !errs.isEmpty {
                let firstErr = (errs.first?["error"] as? String) ?? "部分失败"
                wardrobeGenStatus = "后台换装完成：成功入柜 \(added) 套，失败 \(errs.count) 套（\(firstErr)）"
                showNotice(wardrobeGenStatus, isError: added == 0)
            } else {
                wardrobeGenStatus = "后台换装全部完成：已自动入柜 \(added) 套（\(modelName)）！"
                showNotice(wardrobeGenStatus, isError: false)
            }

        case "plan_progress":
            if runId == activeRunId || currentBatch?.id == runId || batches.contains(where: { $0.id == runId }) {
                await refreshBatch(runId: runId)
            }

        case "plan_ready":
            if runId == activeRunId || currentBatch?.id == runId {
                await refreshSkeletonLibrary()
                await refreshBatch(runId: runId, expandPlanned: true)
            } else if batches.contains(where: { $0.id == runId }) {
                await refreshBatch(runId: runId)
            }

        case "run_completed", "run_escalated":
            if runId == activeRunId || currentBatch?.id == runId {
                await refreshSkeletonLibrary()
                await refreshBatch(runId: runId, expandPlanned: true)
                if runId == activeRunId {
                    activeRunId = nil
                    isRunningADK = false
                    activeRunPollTask?.cancel()
                    activeRunPollTask = nil
                    if eventType == "run_escalated" {
                        let errMsg = (detail["error"] as? String) ?? "FMcore 运行失败，请查看任务卡片提示"
                        showNotice(errMsg, isError: true)
                    } else if let batch = currentBatch {
                        notifyBatchCompletion(batch)
                    }
                }
                await loadBatches()
            } else if batches.contains(where: { $0.id == runId }) {
                await refreshBatch(runId: runId)
            }

        default:
            break
        }
    }

    private func notifyBatchCompletion(_ decoded: BatchRecord) {
        let doneCount = decoded.jobs.filter { $0.status == "done" }.count
        if let firstVideo = decoded.jobs.first(where: { $0.outputPath != nil })?.preferredPlaybackPath {
            previewVideoPath = firstVideo
        }
        if decoded.status == "planned" {
            for job in decoded.jobs.prefix(4) {
                expandedJobIds.insert(job.id)
            }
            showNotice("文案与分镜已就绪，可在任务中单独生视频", isError: false)
        } else if doneCount == decoded.jobs.count && !decoded.jobs.isEmpty {
            showNotice("批量出片完成！共 \(doneCount) 条视频已保存并通过 FMcore 体检", isError: false)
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
            if let raw = obj["skeleton_library"] as? [String: Any], !isSavingSkeletons {
                try? applySkeletonLibrary(raw)
            }
            if let rawSettings = obj["settings"] as? [String: Any], !isSavingSettings,
               let sData = try? JSONSerialization.data(withJSONObject: rawSettings),
               let decodedSettings = try? JSONDecoder().decode(StudioAppSettings.self, from: sData) {
                studioSettings = decodedSettings
                refreshLibTVPricing()
            }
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
                    health.codexPath = (cx["path"] as? String) ?? ""
                }
                if let agy = tools["agy"] as? [String: Any] {
                    health.agyReady = (agy["ok"] as? Bool) ?? false
                    health.agyPath = (agy["path"] as? String) ?? ""
                }
                if let ff = tools["ffmpeg"] as? [String: Any] {
                    health.ffmpegReady = (ff["ok"] as? Bool) ?? false
                }
                if let libtv = tools["libtv"] as? [String: Any] {
                    health.libtvInstalled = (libtv["installed"] as? Bool) ?? false
                    health.libtvLoggedIn = (libtv["logged_in"] as? Bool) ?? false
                    health.libtvDetail = (libtv["detail"] as? String) ?? ""
                }
                if let jimeng = tools["jimeng"] as? [String: Any] {
                    health.jimengInstalled = (jimeng["installed"] as? Bool) ?? false
                    health.jimengLoggedIn = (jimeng["logged_in"] as? Bool) ?? false
                    health.jimengDetail = (jimeng["detail"] as? String) ?? ""
                }
                if let flova = tools["flova"] as? [String: Any] {
                    health.flovaInstalled = (flova["installed"] as? Bool) ?? false
                    health.flovaLoggedIn = (flova["logged_in"] as? Bool) ?? false
                    health.flovaDetail = (flova["detail"] as? String) ?? ""
                }
                if let grok = tools["grok"] as? [String: Any] {
                    health.grokInstalled = (grok["installed"] as? Bool) ?? false
                    health.grokLoggedIn = (grok["logged_in"] as? Bool) ?? false
                    health.grokDetail = (grok["detail"] as? String) ?? ""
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
                    let fallback = decoded.first(where: { $0.id == LLMModelSpec.copyDefault.id }) ?? decoded[0]
                    selectedLLMModel = fallback.id
                    reasoningEffort = fallback.defaultEffort
                }
                syncReasoningEffortForSelectedLLM()
                if !decoded.contains(where: { $0.id == directorLLMModel }) {
                    directorLLMModel = decoded[0].id
                }
                syncDirectorReasoningEffort()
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
            showNotice("连接 FMcore 控制面失败：\(error.localizedDescription)", isError: true)
        }
        await refreshDirectorHealth()
    }

    func refreshDirectorHealth() async {
        do {
            let obj = try await directorRequest(method: "GET", path: "/health")
            let ok = (obj["ok"] as? Bool) ?? false
            health.directorReady = ok
            let model = (obj["model_id"] as? String) ?? ""
            let effort = (obj["effort"] as? String) ?? ""
            health.directorDetail = ok
                ? "本地 Pi 导演台在线（\(directorBaseURL.absoluteString) · \(model) \(effort)）"
                : "本地 Pi 导演台未就绪"
        } catch {
            health.directorReady = false
            health.directorDetail = "本地 Pi 导演台未连接（\(directorBaseURL.absoluteString)）"
        }
    }

    func probeReferenceAudio(path: String) async {
        do {
            let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/probe-audio", body: ["path": path])
            if let meta = obj["meta"] as? [String: Any],
               let dur = meta["duration_sec"] as? Double,
               var ref = lockedRefs[.referenceAudio], ref.path == path {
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

    func triggerJimengLogin() {
        guard !isLoggingInJimeng else { return }
        isLoggingInJimeng = true
        showNotice("正在打开即梦 CLI（dreamina-canvas）浏览器授权页，请在浏览器完成登录…", isError: false)
        Task {
            defer { self.isLoggingInJimeng = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/jimeng/login")
                let ok = (obj["ok"] as? Bool) ?? false
                let errDetail = (obj["error"] as? String)
                    ?? ((obj["jimeng"] as? [String: Any])?["detail"] as? String)
                    ?? ""
                let failMsg = errDetail.isEmpty ? "即梦授权未完成，请重试" : "即梦授权未完成：\(errDetail)"
                showNotice(ok ? "即梦 CLI 登录成功，已就绪 Seed Audio 1.5 自动化音频生产！" : failMsg, isError: !ok)
            } catch {
                showNotice("即梦 CLI 登录出错：\(error.localizedDescription)", isError: true)
            }
            await self.refreshEnvironment()
        }
    }

    func triggerFlovaLogin() {
        guard !isLoggingInFlova else { return }
        isLoggingInFlova = true
        showNotice("正在打开 Flova CLI 浏览器授权页，请在浏览器完成登录…", isError: false)
        Task {
            defer { self.isLoggingInFlova = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/flova/login")
                let ok = (obj["ok"] as? Bool) ?? false
                let errDetail = (obj["error"] as? String)
                    ?? ((obj["flova"] as? [String: Any])?["detail"] as? String)
                    ?? ""
                let failMsg = errDetail.isEmpty ? "Flova 授权未完成，请重试" : "Flova 授权未完成：\(errDetail)"
                showNotice(ok ? "Flova CLI 登录成功，已接入 FMcore 视频平台！" : failMsg, isError: !ok)
            } catch {
                showNotice("Flova CLI 登录出错：\(error.localizedDescription)", isError: true)
            }
            await self.refreshEnvironment()
        }
    }

    func triggerGrokLogin() {
        guard !isLoggingInGrok else { return }
        isLoggingInGrok = true
        showNotice("正在打开 Grok CLI 登录授权，请在浏览器或终端完成登录…", isError: false)
        Task {
            defer { self.isLoggingInGrok = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/grok/login")
                let ok = (obj["ok"] as? Bool) ?? false
                let errDetail = (obj["error"] as? String)
                    ?? ((obj["grok"] as? [String: Any])?["detail"] as? String)
                    ?? ""
                let failMsg = errDetail.isEmpty ? "Grok 授权未完成，请重试" : "Grok 授权未完成：\(errDetail)"
                showNotice(ok ? "Grok CLI 登录成功，可在左上角切换 Grok 模型。" : failMsg, isError: !ok)
            } catch {
                showNotice("Grok CLI 登录出错：\(error.localizedDescription)", isError: true)
            }
            await self.refreshEnvironment()
        }
    }

    // MARK: - Microkernel Batch Production

    func loadBatches(older: Bool = false, manual: Bool = false) async {
        guard !isLoadingOlderBatches, !isRefreshingTasks, !older || hasOlderBatches else { return }
        if manual { isRefreshingTasks = true }
        if older { isLoadingOlderBatches = true }
        defer {
            if manual { isRefreshingTasks = false }
            if older { isLoadingOlderBatches = false }
        }
        batchRefreshID += 1
        let refreshID = batchRefreshID
        let previous = batches
        let pageSize = 100
        let lastActive = previous.lastIndex(where: \.isActive) ?? -1
        var offset = older ? previous.count : 0
        var loaded: [BatchRecord] = []
        var seen = Set<String>()
        var more: Bool?
        do {
            repeat {
                let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/batches", query: [
                    URLQueryItem(name: "limit", value: String(pageSize)),
                    URLQueryItem(name: "offset", value: String(offset))
                ], timeout: 20)
                guard refreshID == batchRefreshID, !Task.isCancelled else { return }
                guard let raw = obj["batches"] else { throw URLError(.cannotParseResponse) }
                let data = try JSONSerialization.data(withJSONObject: raw)
                let page = try JSONDecoder().decode([BatchRecord].self, from: data)
                let count = loaded.count
                loaded.append(contentsOf: page.filter { seen.insert($0.id).inserted })
                offset += page.count
                more = obj["has_more"] as? Bool
                // Only follow explicit pagination, and stop if a server ignores offset.
                guard more == true, loaded.count > count, !older else { break }
                // /tasks gives all members of one submission the same creation timestamp.
                // Refresh the active window without repeatedly paging through old history.
                let sameSubmission = loaded.first?.id != previous.first?.id
                    && loaded.first?.independentTask == true
                    && loaded.first?.createdAt == loaded.last?.createdAt
                if offset > lastActive && !sameSubmission { break }
            } while true

            // Preserve newer SSE updates and avoid resurrecting jobs deleted during the request.
            let before = Dictionary(uniqueKeysWithValues: previous.map { ($0.id, $0) })
            let current = Dictionary(uniqueKeysWithValues: batches.map { ($0.id, $0) })
            let fresh: [BatchRecord] = loaded.compactMap { record in
                current[record.id] == before[record.id] ? record : current[record.id]
            }
            if older {
                let additions = fresh.filter { current[$0.id] == nil }
                batches.append(contentsOf: additions)
                if currentBatch == nil { currentBatch = additions.first(where: \.isScriptBatch) }
                hasOlderBatches = more == true && !additions.isEmpty
                return
            }
            let inserted = batches.filter { before[$0.id] == nil && !seen.contains($0.id) }
            let retained = more == false ? [] : batches.filter { before[$0.id] != nil && !seen.contains($0.id) }
            let decoded = inserted + fresh + retained
            if batches != decoded { batches = decoded }
            hasOlderBatches = more == true && (retained.isEmpty || hasOlderBatches)
            if let currentId = currentBatch?.id, let refreshed = decoded.first(where: { $0.id == currentId }) {
                currentBatch = refreshed.isScriptBatch ? refreshed : decoded.first(where: \.isScriptBatch)
            } else if currentBatch?.isScriptBatch != true {
                currentBatch = decoded.first(where: \.isScriptBatch)
            }
            // Re-attach the live monitor when reopening the app.
            if let rb = decoded.first(where: { $0.isScriptBatch && $0.independentTask != true && $0.isActive }) {
                if activeRunId != rb.id {
                    isRunningADK = true
                    if currentBatch == nil || currentBatch?.id == rb.id { currentBatch = rb }
                    monitorActiveRun(rb.id)
                }
            } else if activeRunId == nil {
                isRunningADK = false
            }
            if manual {
                let total = decoded.reduce(0) { $0 + $1.jobs.count }
                showNotice("视频任务已刷新，当前列表共 \(total) 条", isError: false)
            }
        } catch {
            guard refreshID == batchRefreshID, !Task.isCancelled else { return }
            if manual { showNotice("刷新任务失败，已保留原列表。\(error.localizedDescription)", isError: true) }
            if older { showNotice("加载更早的任务失败：\(error.localizedDescription)", isError: true) }
        }
    }

    var isCurrentBatchRunning: Bool {
        guard let cur = currentBatch else { return isRunningADK }
        return cur.isScriptBatch && ((activeRunId == cur.id && isRunningADK) || cur.isActive)
    }

    var backgroundRunningBatch: BatchRecord? {
        return batches.first(where: { b in
            b.isScriptBatch && b.id != currentBatch?.id && (b.isActive || (activeRunId == b.id && isRunningADK))
        })
    }

    private func refreshBatch(runId: String, expandPlanned: Bool = false, forceSelect: Bool = false) async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/batches/\(runId)")
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                upsertBatch(decoded)
                guard decoded.isScriptBatch else { return }
                let shouldUpdateCurrent = forceSelect || currentBatch == nil || currentBatch?.id == decoded.id
                if shouldUpdateCurrent {
                    if currentBatch != decoded {
                        currentBatch = decoded
                    }
                    if expandPlanned && decoded.status == "planned" {
                        for job in decoded.jobs.prefix(4) {
                            expandedJobIds.insert(job.id)
                        }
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
                        let msg = (errDict?["error"] as? String) ?? "FMcore 任务执行异常"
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
                try? await Task.sleep(nanoseconds: 10_000_000_000)
                if Task.isCancelled || self.activeRunId != runId { break }
                await self.refreshBatch(runId: runId, expandPlanned: true)
            }
        }
    }

    func createVideoTasks() {
        guard !isCreatingVideoTasks, !isSavingSkeletons, !waitingForPrice(selectedModelId) else { return }
        guard canQuoteSeedance(selectedModelId) else { return }
        refreshWardrobeFromDisk()
        let regions = orderedSelectedRegions
        guard !regions.isEmpty else {
            showNotice("请至少选择 1 个目标地区", isError: true)
            return
        }

        let refsMap: [String: String] = [
            "protagonist": activeWardrobeProtagonistPath,
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]

        persistSeparatedModelSelections(writeRunConfig: true)
        let currentStartIdx = wardrobeNextIndex
        var body: [String: Any] = [
            "references": refsMap,
            "protagonist_wardrobe": wardrobePayload,
            "wardrobe_mode": wardrobeMode.rawValue,
            "wardrobe_start_index": currentStartIdx,
            "regions": regions,
            "variants_per_region": variantsPerRegion,
            "template_id": "",
            "direct_load_taiwan_template": false,
            "llm_model": selectedLLMModel,
            "reasoning_effort": reasoningEffort,
            "pronunciation_mode": pronunciationMode.forRegions(regions).rawValue,
            "ratio": ratio,
            "model_id": selectedModelId,
            "resolution": resolution,
            "enable_sound": enableSound,
            "count": generateCount,
            "enable_portrait_check": enablePortraitCheck,
            "concurrency": concurrency,
            "normalize_loudness": normalizeLoudness,
            "plan_only": true
        ]
        body.merge(copySettings(regions: regions)) { _, setting in setting }

        if creationMode == .remix {
            guard canCreateJadeTasks, let reference = jadeReference else {
                showNotice("请先选一条已拆解的爆款参考片。", isError: true)
                return
            }
            do {
                let pinned = try reference.writingSettings(axes: jadeAxes, goal: jadeGoal)
                body.merge(pinned) { _, selected in selected }
            } catch {
                showNotice(error.localizedDescription, isError: true)
                return
            }
        }

        let rotationCount = wardrobeRotation.count
        if creationMode != .free && wardrobeMode == .sequential && rotationCount > 1 {
            wardrobeNextIndex = (currentStartIdx + regions.count * variantsPerRegion) % rotationCount
            guard saveWardrobe() else { return }
        }
        isCreatingVideoTasks = true

        Task {
            defer { isCreatingVideoTasks = false }
            do {
                let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/tasks", body: body)
                if let raw = obj["libtv_pricing"], let data = try? JSONSerialization.data(withJSONObject: raw),
                   let quote = try? JSONDecoder().decode(LibTVPricing.self, from: data),
                   quote.checkedAt >= (libtvPricing?.checkedAt ?? 0) {
                    refreshLibTVPricing(snapshot: quote)
                } else if isLibTVModel(selectedModelId), libtvPricing?.isCurrent() != true {
                    refreshLibTVPricing()
                }
                if let rawTasks = obj["tasks"] {
                    let data = try JSONSerialization.data(withJSONObject: rawTasks)
                    let tasks = try JSONDecoder().decode([BatchRecord].self, from: data)
                    for task in tasks.reversed() { upsertBatch(task) }
                    showNotice("已创建 \(tasks.count) 个独立任务", isError: false)
                }
                await loadBatches()
            } catch {
                await loadBatches()
                showNotice("创建任务失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    // MARK: - Narrative Skeleton Library

    var enabledSkeletons: [NarrativeSkeleton] { narrativeSkeletons.filter(\.enabled) }

    private func loadLocalSkeletonLibrary() {
        for path in [workspaceDir.appendingPathComponent("skeletons.json"),
                     projectRoot.appendingPathComponent("assets_library/skeletons.json")] {
            if let data = try? Data(contentsOf: path),
               let config = try? JSONDecoder().decode(SkeletonLibrarySettings.self, from: data) {
                useSkeletonSettings(config)
                return
            }
        }
    }

    private static let defaultContentThemes: [ContentTheme] = [
        ContentTheme(
            id: "showroom",
            name: "展厅类",
            description: "围绕专营翡翠展厅与获客留资",
            blueprintSlots: [
                BlueprintSlotDef(key: "slot_1", label: "0–3s 抓停钩子"),
                BlueprintSlotDef(key: "slot_2", label: "3–10s 破题反差"),
                BlueprintSlotDef(key: "slot_3", label: "10–20s 展厅/实拍证据"),
                BlueprintSlotDef(key: "slot_4", label: "结尾获客收口"),
            ]
        ),
        ContentTheme(
            id: "drama",
            name: "故事短剧类",
            description: "剧情冲突、反转与情感代入",
            blueprintSlots: [
                BlueprintSlotDef(key: "slot_1", label: "第一幕 · 人物关系与冲突起势"),
                BlueprintSlotDef(key: "slot_2", label: "第二幕 · 矛盾升级与剧情推进"),
                BlueprintSlotDef(key: "slot_3", label: "第三幕 · 核心反转或情感爆发"),
                BlueprintSlotDef(key: "slot_4", label: "第四幕 · 爽点余韵与软带品牌"),
            ]
        ),
        ContentTheme(
            id: "tvc",
            name: "TVC类",
            description: "电影级光影与高端品牌大片",
            blueprintSlots: [
                BlueprintSlotDef(key: "slot_1", label: "第一镜 · 开篇视觉意象与氛围定调"),
                BlueprintSlotDef(key: "slot_2", label: "第二镜 · 光影质感与情绪递进"),
                BlueprintSlotDef(key: "slot_3", label: "第三镜 · 单品/品牌高光主张"),
                BlueprintSlotDef(key: "slot_4", label: "第四镜 · 克制落版与品牌印记"),
            ]
        ),
    ]

    private static let defaultContentSubThemes: [ContentSubTheme] = [
        ContentSubTheme(id: "showroom.host", themeId: "showroom", name: "主理人类", roleMode: "host", description: "花花主理人视角，介绍展厅与挑货体验"),
        ContentSubTheme(id: "showroom.visitor", themeId: "showroom", name: "访客类", roleMode: "visitor", description: "访客逛展对比试戴体验"),
        ContentSubTheme(id: "drama.reversal", themeId: "drama", name: "买贵反转剧", roleMode: "any", description: "质疑到自然光对比真香"),
        ContentSubTheme(id: "drama.family_gift", themeId: "drama", name: "送礼传家剧", roleMode: "any", description: "给家人挑礼与传承温情"),
        ContentSubTheme(id: "drama.social_flex", themeId: "drama", name: "社交名场面剧", roleMode: "any", description: "聚会戴出门全桌追问"),
        ContentSubTheme(id: "tvc.brand_film", themeId: "tvc", name: "品牌形象大片", roleMode: "any", description: "二十年专注天然翡翠大片"),
        ContentSubTheme(id: "tvc.macro_couture", themeId: "tvc", name: "单品高定微距", roleMode: "any", description: "单品自然光微距高定"),
        ContentSubTheme(id: "tvc.oriental_mood", themeId: "tvc", name: "东方美学氛围片", roleMode: "any", description: "留白静谧东方雅韵"),
    ]

    private func useSkeletonSettings(_ config: SkeletonLibrarySettings) {
        narrativeSkeletons = config.skeletons
        contentThemes = (config.themes?.isEmpty == false) ? (config.themes ?? Self.defaultContentThemes) : Self.defaultContentThemes
        contentSubThemes = (config.subThemes?.isEmpty == false) ? (config.subThemes ?? Self.defaultContentSubThemes) : Self.defaultContentSubThemes
        skeletonMode = config.mode
        let count = config.skeletons.filter(\.enabled).count
        skeletonNextIndex = count > 0 ? max(0, config.nextSequentialIndex) % count : 0
        nextCustomSkeletonNumber = max(
            config.nextCustomSkeletonNumber ?? 35,
            (config.skeletons.compactMap { Int($0.id.dropFirst()) }.max() ?? 26) + 1
        )
    }

    private func applySkeletonLibrary(_ payload: [String: Any]) throws {
        let data = try JSONSerialization.data(withJSONObject: payload)
        let config = try JSONDecoder().decode(SkeletonLibrarySettings.self, from: data)
        useSkeletonSettings(config)
        persistSeparatedModelSelections()
    }

    private func refreshSkeletonLibrary() async {
        guard !isSavingSkeletons,
              let raw = try? await apiRequest(method: "GET", path: "/api/v1/studio/skeletons"),
              !isSavingSkeletons else { return }
        try? applySkeletonLibrary(raw)
    }

    func openSkeletonManager() {
        showSkeletonManager = true
        Task { await refreshSkeletonLibrary() }
    }

    private func saveSkeletonSettings(
        items: [NarrativeSkeleton]? = nil,
        mode: SkeletonMode? = nil,
        startIndex: Int? = nil,
        nextCustomNumber: Int? = nil,
        themes: [ContentTheme]? = nil,
        subThemes: [ContentSubTheme]? = nil,
        dismissEditor: Bool = false
    ) {
        guard !isSavingSkeletons else { return }
        let updated = items ?? narrativeSkeletons
        let newEnabled = updated.filter(\.enabled)
        let priorNext = enabledSkeletons.indices.contains(skeletonNextIndex) ? enabledSkeletons[skeletonNextIndex].id : nil
        let next = startIndex ?? newEnabled.firstIndex(where: { $0.id == priorNext }) ?? skeletonNextIndex
        let config = SkeletonLibrarySettings(
            mode: mode ?? skeletonMode,
            nextSequentialIndex: newEnabled.isEmpty ? 0 : max(0, next) % newEnabled.count,
            skeletons: updated,
            nextCustomSkeletonNumber: nextCustomNumber ?? nextCustomSkeletonNumber,
            themes: themes ?? contentThemes,
            subThemes: subThemes ?? contentSubThemes
        )
        isSavingSkeletons = true
        Task {
            defer { isSavingSkeletons = false }
            do {
                let data = try JSONEncoder().encode(config)
                guard let body = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    throw URLError(.cannotDecodeContentData)
                }
                let raw = try await apiRequest(method: "PUT", path: "/api/v1/studio/skeletons", body: body)
                try applySkeletonLibrary(raw)
                if dismissEditor { skeletonDraft = nil }
            } catch {
                showNotice("内容模板库保存失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func setThemeEnabled(_ themeId: String, enabled: Bool) {
        var items = narrativeSkeletons
        var changed = false
        for i in items.indices where (items[i].themeId ?? "showroom") == themeId {
            if items[i].enabled != enabled {
                items[i].enabled = enabled
                changed = true
            }
        }
        if changed { saveSkeletonSettings(items: items) }
    }

    func setSubThemeEnabled(_ subThemeId: String, enabled: Bool) {
        var items = narrativeSkeletons
        var changed = false
        for i in items.indices where (items[i].subThemeId ?? "") == subThemeId {
            if items[i].enabled != enabled {
                items[i].enabled = enabled
                changed = true
            }
        }
        if changed { saveSkeletonSettings(items: items) }
    }

    func addCustomTheme(name: String, description: String = "", slotLabels: [String] = []) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let newId = "theme_\(Int(Date().timeIntervalSince1970))"
        let cleanLabels = slotLabels.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        let defaultLabels = ["第一段 · 开场引入", "第二段 · 核心展开", "第三段 · 关键亮点", "第四段 · 自然收口"]
        let slots = (0..<4).map { i in
            BlueprintSlotDef(key: "slot_\(i + 1)", label: i < cleanLabels.count ? cleanLabels[i] : defaultLabels[i])
        }
        var themes = contentThemes
        themes.append(ContentTheme(id: newId, name: trimmed, description: description.trimmingCharacters(in: .whitespacesAndNewlines), blueprintSlots: slots))
        var subs = contentSubThemes
        subs.append(ContentSubTheme(id: "\(newId).default", themeId: newId, name: "通用子类", roleMode: "any"))
        saveSkeletonSettings(themes: themes, subThemes: subs)
    }

    func addCustomSubTheme(themeId: String, name: String, roleMode: String = "any") {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let newId = "\(themeId).sub_\(Int(Date().timeIntervalSince1970))"
        var subs = contentSubThemes
        subs.append(ContentSubTheme(id: newId, themeId: themeId, name: trimmed, roleMode: roleMode))
        saveSkeletonSettings(subThemes: subs)
    }

    func setSkeletonMode(_ mode: SkeletonMode) {
        guard skeletonMode != mode else { return }
        saveSkeletonSettings(mode: mode)
    }

    func setSkeletonStartIndex(_ index: Int) {
        guard enabledSkeletons.indices.contains(index) else { return }
        saveSkeletonSettings(mode: .sequential, startIndex: index)
    }

    func toggleSkeletonEnabled(_ id: String) {
        guard let index = narrativeSkeletons.firstIndex(where: { $0.id == id }) else { return }
        var items = narrativeSkeletons
        items[index].enabled.toggle()
        saveSkeletonSettings(items: items)
    }

    func moveSkeleton(_ id: String, by offset: Int) {
        guard let index = narrativeSkeletons.firstIndex(where: { $0.id == id }),
              narrativeSkeletons.indices.contains(index + offset) else { return }
        var items = narrativeSkeletons
        items.swapAt(index, index + offset)
        saveSkeletonSettings(items: items)
    }

    func addCustomSkeleton() {
        showSkeletonManager = true
        skeletonDraft = NarrativeSkeleton(id: String(format: "S%02d", nextCustomSkeletonNumber))
    }

    func updateSkeleton(_ skeleton: NarrativeSkeleton) {
        var updated = skeleton
        updated.name = skeleton.name.trimmingCharacters(in: .whitespacesAndNewlines)
        updated.shortTag = skeleton.shortTag.trimmingCharacters(in: .whitespacesAndNewlines)
        updated.generatorQuestions = skeleton.generatorQuestions.map {
            $0.trimmingCharacters(in: .whitespacesAndNewlines)
        }.filter { !$0.isEmpty }
        updated.spokespersonLogic.preferredTrustLevers = skeleton.spokespersonLogic.preferredTrustLevers.map {
            $0.trimmingCharacters(in: .whitespacesAndNewlines)
        }.filter { !$0.isEmpty }
        if updated.shortTag.isEmpty { updated.shortTag = updated.name }
        var items = narrativeSkeletons
        if let index = items.firstIndex(where: { $0.id == skeleton.id }) {
            items[index] = updated
        } else {
            items.append(updated)
        }
        let next = max(nextCustomSkeletonNumber, (Int(skeleton.id.dropFirst()) ?? 15) + 1)
        saveSkeletonSettings(items: items, nextCustomNumber: next, dismissEditor: true)
    }

    func deleteCustomSkeleton(_ id: String) {
        guard narrativeSkeletons.contains(where: { $0.id == id && $0.isCustom }) else { return }
        saveSkeletonSettings(items: narrativeSkeletons.filter { $0.id != id })
    }

    // MARK: - Studio Settings & Credit Cost Calculator

    func openSettings() {
        showSettings = true
        Task { await refreshStudioSettings() }
    }

    func refreshStudioSettings() async {
        guard !isSavingSettings,
              let raw = try? await apiRequest(method: "GET", path: "/api/v1/studio/settings"),
              !isSavingSettings,
              let data = try? JSONSerialization.data(withJSONObject: raw),
              let decoded = try? JSONDecoder().decode(StudioAppSettings.self, from: data) else { return }
        studioSettings = decoded
        refreshLibTVPricing()
    }

    func saveStudioSettings(_ updated: StudioAppSettings) {
        guard !isSavingSettings else { return }
        let previous = studioSettings
        let previousShare = hostShareTenths
        studioSettings = updated
        hostShareTenths = min(9, max(1, updated.defaultHostShareTenths))
        isSavingSettings = true
        Task {
            defer {
                isSavingSettings = false
                refreshLibTVPricing()
            }
            do {
                let data = try JSONEncoder().encode(updated)
                guard var body = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    throw URLError(.cannotDecodeContentData)
                }
                // Leave historic per-model settings untouched, including other platforms.
                body.removeValue(forKey: "model_discounts")
                let raw = try await apiRequest(method: "PUT", path: "/api/v1/studio/settings", body: body)
                if let rData = try? JSONSerialization.data(withJSONObject: raw),
                   let saved = try? JSONDecoder().decode(StudioAppSettings.self, from: rData) {
                    studioSettings = saved
                }
                showNotice("设置已保存，积分与单价已实时生效", isError: false)
            } catch {
                studioSettings = previous
                hostShareTenths = previousShare
                showNotice("保存设置失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func refreshLibTVPricing(force: Bool = false, snapshot: LibTVPricing? = nil) {
        guard !isSavingSettings else { return }
        if !force, snapshot == nil {
            if refreshingLibTVPricing, libtvPricingTask != nil { return }
            if let existing = libtvPricing, existing.status == "synced",
               Int(Date().timeIntervalSince1970) < existing.expiresAt,
               libtvPricingTask != nil {
                return
            }
        }
        libtvPricingTask?.cancel()
        libtvPricingTask = nil
        // The task creation response already includes a fresh account check.
        if let snapshot { applyLibTVPricing(snapshot) }
        refreshingLibTVPricing = force || (snapshot == nil && libtvPricing == nil)
        libtvPricingTask = Task { [weak self] in
            var initial = snapshot
            var bypassCache = force
            var retry = true
            while !Task.isCancelled {
                if initial == nil {
                    await self?.loadLibTVPricing(force: bypassCache)
                }
                initial = nil
                bypassCache = false
                guard !Task.isCancelled, let delay = self?.nextPricingCheck(retry: retry) else { return }
                retry = self?.libtvPricing?.status == "synced"
                try? await Task.sleep(for: .seconds(delay))
                guard !Task.isCancelled else { return }
                // Returning to the foreground starts a fresh check, including after sleep.
                guard NSApp.isActive else {
                    self?.libtvPricingTask = nil
                    return
                }
            }
        }
    }

    private func applyLibTVPricing(_ updated: LibTVPricing) {
        libtvPricing = updated
        guard updated.isCurrent() || updated.status == "inactive" else { return }
        defer { lastVerifiedPricing = updated }
        guard let previous = lastVerifiedPricing else { return }
        let names = updated.changedModels(since: previous, models: models)
        guard !names.isEmpty else { return }
        let suffix = names.count > 3 ? " 等 \(names.count) 个模型" : ""
        pricingChangeNotice = "LibTV 优惠已更新 · " + names.prefix(3).joined(separator: "、") + suffix
    }

    private func loadLibTVPricing(force: Bool) async {
        if force || libtvPricing == nil {
            refreshingLibTVPricing = true
        }
        let updated: LibTVPricing?
        do {
            let raw = try await apiRequest(
                method: "GET", path: "/api/v1/studio/libtv/pricing",
                query: force ? [URLQueryItem(name: "refresh", value: "true")] : [],
                timeout: 35
            )
            let data = try JSONSerialization.data(withJSONObject: raw)
            updated = try JSONDecoder().decode(LibTVPricing.self, from: data)
        } catch {
            updated = nil
        }
        guard !Task.isCancelled else { return }
        if let updated { applyLibTVPricing(updated) }
        refreshingLibTVPricing = false
    }

    private func nextPricingCheck(retry: Bool) -> Int {
        guard let updated = libtvPricing, updated.status != "unavailable" else { return retry ? 8 : 300 }
        guard updated.status == "synced" else { return 300 }
        let now = Int(Date().timeIntervalSince1970)
        var ends = updated.discounts.values.flatMap { $0.values.map(\.endsAt) }
        ends += (updated.referenceOffers ?? [:]).values.flatMap { $0.values.map(\.endsAt) }
        let next = (ends + [updated.expiresAt]).filter { $0 > now }.min() ?? now + 300
        return min(300, next - now)
    }

    func isLibTVModel(_ modelId: String) -> Bool {
        (models.first(where: { $0.id == modelId }) ?? VideoModelSpec.defaults.first(where: { $0.id == modelId }))?.platform == "libtv"
    }

    func referenceOffer(modelId: String, resolution: String) -> LibTVPricing.Offer? {
        guard isLibTVModel(modelId) else { return nil }
        return libtvPricing?.referenceOffer(modelId: modelId, resolution: resolution)
    }

    func referenceDuration(modelId: String, resolution: String) -> Double? {
        return referenceOffer(modelId: modelId, resolution: resolution)?.billableReferenceDuration
    }

    // The previous backend could attach the now retired clip regardless of the UI estimate.
    private func canQuoteSeedance(_ model: String) -> Bool {
        if [LibTVPricing.flash, LibTVPricing.seedance26].contains(model),
           !models.contains(where: { $0.id == LibTVPricing.seedance26 }) {
            showNotice("当前后台仍使用旧版 Seedance 报价，请更新并重启 FVideo。", isError: true)
            return false
        }
        return true
    }

    func pricingNotice(for settings: BatchRecord, job: BatchJob) -> String? {
        guard settings.isScriptBatch, !settings.submitted(job), !settings.isHistory else { return nil }
        return libtvPricing?.notice(modelId: settings.modelId, resolution: settings.resolution)
    }

    func previewPrefix(for settings: BatchRecord) -> String? {
        guard referenceDuration(modelId: settings.modelId, resolution: settings.resolution) != nil else { return "" }
        return libtvPricing?.referencePromptPrefix
    }

    func waitingForPrice(_ modelId: String) -> Bool {
        // A background re-check (every ≤5 min, ~11 s cold) must not hide the 生视频 button
        // while a recent quote is already on hand. Only block when there is no quote yet.
        isLibTVModel(modelId) && (isSavingSettings || (refreshingLibTVPricing && libtvPricing == nil))
    }

    func referenceSummary(for job: BatchJob, in settings: BatchRecord) -> String? {
        if settings.isRunway || settings.submitted(job) {
            let recorded = job.creditsReferenceSeconds
            let clip = settings.libtvReferenceVideo?.duration
            guard var seconds = recorded ?? clip,
                  seconds > 0 else { return nil }
            if let clip, clip >= seconds, clip - seconds < 0.1 { seconds = clip }
            return "提交时使用 " + LibTVReferenceVideo.description(seconds: seconds, ratio: settings.ratio)
        }
        guard let seconds = referenceDuration(modelId: settings.modelId, resolution: settings.resolution) else {
            return nil
        }
        return "自动附加 " + LibTVReferenceVideo.description(seconds: seconds, ratio: settings.ratio)
    }

    func creditsPerSecond(modelId: String, resolution: String) -> Double? {
        let resKey = resolution.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if modelId == LibTVPricing.seedance26 {
            // A known 720p price is not an estimate for another resolution.
            let local = studioSettings.modelCreditRates[modelId]
            return local?[resKey] ?? local?[resKey.uppercased()]
                ?? models.first(where: { $0.id == modelId })?.creditsPerSec?[resKey]
        }
        if let customMap = studioSettings.modelCreditRates[modelId] {
            if let v = customMap[resKey] ?? customMap[resKey.uppercased()] { return v }
            if let first = customMap.values.first { return first }
        }
        if let spec = models.first(where: { $0.id == modelId }), let specMap = spec.creditsPerSec {
            if let v = specMap[resKey] ?? specMap[resKey.uppercased()] { return v }
            if let first = specMap.values.first { return first }
        }
        return 12.0
    }

    func creditUnitPriceCNY(forPlatform platform: String) -> Double {
        studioSettings.creditUnitPriceCny[platform] ?? (platform == "libtv" ? 0.008 : 0.01)
    }

    // Legacy batches use the current controls at submission. Each independent task
    // and any job already in generation keeps its own recorded parameters.
    func videoSettings(for batch: BatchRecord, job: BatchJob? = nil) -> BatchRecord {
        var result = batch
        result.duration = job?.duration ?? batch.duration
        guard batch.isScriptBatch, batch.independentTask != true else { return result }
        if let job, batch.submitted(job) {
            return result
        }
        let spec = currentModelSpec
        result.modelId = spec.id
        result.modelName = spec.name
        result.videoProvider = spec.platformLabel
        result.ratio = ratio
        result.resolution = resolution
        result.enableSound = enableSound
        result.count = generateCount
        result.duration = min(spec.maxDuration, max(spec.minDuration, result.duration))
        result.libtvReferenceVideo = nil
        return result
    }

    func modelDiscount(modelId: String, resolution: String) -> VideoDiscount {
        if isLibTVModel(modelId) {
            guard let offer = libtvPricing?.offer(modelId: modelId, resolution: resolution) else { return .base }
            return VideoDiscount(offer: offer)
        }
        let manual = studioSettings.modelDiscounts[modelId] ?? 1.0
        return VideoDiscount(factor: min(1, max(0, manual)), automatic: false)
    }

    func estimateVideoCredits(
        modelId: String, resolution: String, duration: Int, count: Int = 1, withoutReference: Bool = false
    ) -> (credits: Double, discount: VideoDiscount)? {
        let offer = libtvPricing?.offer(modelId: modelId, resolution: resolution)
        guard let rate = creditsPerSecond(modelId: modelId, resolution: resolution)
                ?? offer?.baseCreditsPerSec ?? offer?.discountedCreditsPerSec else { return nil }
        if isLibTVModel(modelId) {
            return LibTVPricing.estimate(
                pricing: libtvPricing, modelId: modelId, resolution: resolution, rate: rate,
                duration: duration, count: count, withoutReference: withoutReference
            )
        }
        let discount = modelDiscount(modelId: modelId, resolution: resolution)
        return (discount.credits(rate: rate, duration: Double(duration), count: count), discount)
    }

    func jobCreditBadge(_ job: BatchJob, in batch: BatchRecord) -> String {
        let run = videoSettings(for: batch, job: job)
        let spec = models.first(where: { $0.id == run.modelId }) ?? currentModelSpec
        let platform = spec.platform
        let unitPrice = creditUnitPriceCNY(forPlatform: platform)
        let submitted = batch.submitted(job)
        if (submitted || (run.independentTask == true && job.status == "failed")),
           let actual = job.creditsUsed, job.creditsSource == "actual" {
            return String(format: "实扣 %g 积分 · ¥%.2f", actual, job.costCny ?? actual * unitPrice)
        }
        if submitted && (job.creditsSource == "cached" || (job.cached && job.creditsUsed == 0)) {
            return "0 积分 · 缓存复用"
        }
        // Keep the submission quote when a promotion ends while a job is running.
        if submitted, platform == "libtv", let quoted = job.conditionalCreditLabel {
            return quoted
        }
        if submitted, let credits = job.creditsUsed {
            var tag = ""
            let historical = platform == "libtv" && (job.creditsDiscountSource == "manual" || job.creditsDiscountSource == nil)
            if !historical, let factor = job.creditsDiscount, factor < 1, let source = job.creditsDiscountSource {
                tag = " · " + VideoDiscount(factor: factor, automatic: source == "libtv").label
            }
            let price = job.costCny.map { String(format: " · ¥%.2f", $0) } ?? ""
            return (historical ? "历史预估 " : "预估 ") + String(format: "%g 积分", credits) + tag + price
        }
        if run.isRunway { return "" }
        if job.status == "done" { return "未记录积分" }
        if platform == "libtv" && ![LibTVPricing.flash, LibTVPricing.seedance26].contains(run.modelId)
            && libtvPricing?.isCurrent() != true && libtvPricing?.status != "inactive" {
            return refreshingLibTVPricing ? "正在核价" : "优惠未核实"
        }
        guard let estimate = estimateVideoCredits(
            modelId: run.modelId, resolution: run.resolution, duration: run.duration, count: run.count ?? 1,
            withoutReference: submitted && run.libtvReferenceVideo == nil
        ) else {
            let offer = submitted ? nil : libtvPricing?.offer(modelId: run.modelId, resolution: run.resolution)
            return (offer.map { $0.label + " · " } ?? "") + "待核价 · 以 LibTV 结算为准"
        }
        let tag = estimate.discount.factor < 1 ? " · \(estimate.discount.label)" : ""
        return String(format: "预估 %g 积分%@ · ¥%.2f", estimate.credits, tag, estimate.credits * unitPrice)
    }

    func openProjectSubfolder(_ relativePath: String) {
        let target = projectRoot.appendingPathComponent(relativePath)
        NSWorkspace.shared.activateFileViewerSelecting([target])
    }

    private func applyJobResponse(_ response: [String: Any], runId: String, jobId: String) throws {
        guard response["ok"] as? Bool == true, let raw = response["batch"], !(raw is NSNull) else {
            throw URLError(.cannotParseResponse)
        }
        let data = try JSONSerialization.data(withJSONObject: raw)
        let batch = try JSONDecoder().decode(BatchRecord.self, from: data)
        guard batch.id == runId, batch.jobs.contains(where: { $0.id == jobId }) else {
            throw URLError(.badServerResponse)
        }
        upsertBatch(batch)
        if currentBatch?.id == runId { currentBatch = batch }
    }

    // Recreate only a local draft. Production follows the normal, separate quote and submission flow.
    func recreateHistoryJob(runId: String, jobId: String) async -> String? {
        let key = "\(runId)/\(jobId)"
        guard let source = batches.first(where: { $0.id == runId }), source.isHistory,
              source.jobs.contains(where: { $0.id == jobId }), !isPostEditing,
              recreatingHistoryJobs.insert(key).inserted else { return nil }
        defer { recreatingHistoryJobs.remove(key) }
        do {
            let response = try await apiRequest(
                method: "POST", path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)/recreate", body: [:]
            )
            guard response["ok"] as? Bool == true, let raw = response["batch"] else {
                throw URLError(.cannotParseResponse)
            }
            let data = try JSONSerialization.data(withJSONObject: raw)
            let draft = try JSONDecoder().decode(BatchRecord.self, from: data)
            guard draft.isScriptBatch, draft.id != runId, let job = draft.jobs.first,
                  job.id != jobId, job.status == "planned" else { throw URLError(.badServerResponse) }
            upsertBatch(draft)
            currentBatch = draft
            pruneSelectionToCurrentBatch()
            let warning = (response["warning"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            showNotice("已复制到本机，确认报价后再生成" + (warning.isEmpty ? "" : "。\(warning)"), isError: false)
            return job.id
        } catch {
            showNotice("复制历史任务失败，\(error.localizedDescription)", isError: true)
            return nil
        }
    }

    func regenerateJobWithSkeleton(
        runId: String, job: BatchJob, skeletonId: String? = nil, onlyStage2: Bool = false
    ) async -> Bool {
        let jobId = job.id
        guard !regeneratingCopyJobIds.contains(jobId), !savingJobIds.contains(jobId),
              let batch = batches.first(where: { $0.id == runId }), batch.isScriptBatch, !batch.isActive,
              let saved = batch.jobs.first(where: { $0.id == jobId }), saved.status != "done" else { return false }
        var body: [String: Any] = ["only_stage2": onlyStage2]
        if let skeletonId { body["skeleton_id"] = skeletonId }
        let free = creationMode == .free && skeletonId == nil && !saved.isRemixCopy
        if onlyStage2 {
            body["title"] = job.title
            body["copywriting"] = job.copywriting
            if let duration = job.duration, duration != saved.duration { body["duration"] = duration }
        } else {
            body["free_copy"] = free
        }
        regeneratingCopyJobIds.insert(jobId)
        defer { regeneratingCopyJobIds.remove(jobId) }
        let writing = free ? "正在自由重写口播及分镜…" : "正在按骨架重写口播及分镜…"
        showNotice(onlyStage2 ? "正在依口播定稿重出分镜…" : writing, isError: false)
        do {
            let response = try await apiRequest(
                method: "POST", path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)/regenerate-copy",
                body: body, timeout: 900
            )
            try applyJobResponse(response, runId: runId, jobId: jobId)
            expandedJobIds.insert(jobId)
            showNotice(onlyStage2 ? "分镜已更新" : "新口播与分镜已就绪", isError: false)
            return true
        } catch {
            showNotice("重出失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    // MARK: - Job Multi-Selection, Deletion & Post-Production

    var selectedJobsInCurrentBatch: [BatchJob] {
        guard let jobs = currentBatch?.jobs else { return [] }
        return jobs.filter { selectedJobIds.contains($0.id) }
    }

    var selectedProducibleJobIds: [String] {
        selectedJobsInCurrentBatch
            .filter(\.canProduceVideo)
            .map(\.id)
    }

    private var selectableJobs: [BatchJob] {
        (currentBatch?.jobs ?? []).filter { !$0.isDrafting }
    }

    var allCurrentJobsSelected: Bool {
        !selectableJobs.isEmpty && selectableJobs.allSatisfy { selectedJobIds.contains($0.id) }
    }

    func toggleJobSelection(_ jobId: String) {
        if selectedJobIds.contains(jobId) {
            selectedJobIds.remove(jobId)
        } else {
            selectedJobIds.insert(jobId)
        }
    }

    func toggleSelectAllCurrentJobs() {
        if allCurrentJobsSelected {
            selectedJobIds.removeAll()
        } else {
            selectedJobIds = Set(selectableJobs.map(\.id))
        }
    }

    func selectUnfinishedCurrentJobs() {
        guard let jobs = currentBatch?.jobs else { return }
        selectedJobIds = Set(jobs.filter(\.canProduceVideo).map(\.id))
    }

    func clearJobSelection() {
        selectedJobIds.removeAll()
    }

    func pruneSelectionToCurrentBatch() {
        let validIds = Set((currentBatch?.jobs ?? []).map(\.id))
        selectedJobIds = selectedJobIds.intersection(validIds)
    }

    // A mode change updates the saved pronunciation guide only. Never resubmit a stale draft.
    func setJobPronunciation(_ mode: PronunciationMode, runId: String, jobId: String) async {
        guard let batch = batches.first(where: { $0.id == runId }),
              let job = batch.jobs.first(where: { $0.id == jobId }),
              let current = batch.editablePronunciationMode(for: job), current != mode,
              !submittingVideoJobIds.contains(jobId), !regeneratingCopyJobIds.contains(jobId),
              savingJobIds.insert(jobId).inserted else { return }
        defer { savingJobIds.remove(jobId) }
        do {
            let response = try await apiRequest(
                method: "PATCH",
                path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)",
                body: ["pronunciation_mode": mode.rawValue]
            )
            try applyJobResponse(response, runId: runId, jobId: jobId)
        } catch {
            showNotice("切换口播注音失败，\(error.localizedDescription)", isError: true)
        }
    }

    @discardableResult
    func saveJobEdits(
        runId: String,
        job: BatchJob,
        syncPrompt: Bool = false,
        syncMode: String = "inplace"
    ) async -> Bool {
        guard job.historyImported != true, !batches.contains(where: { $0.id == runId && !$0.isScriptBatch }),
              !savingJobIds.contains(job.id), !regeneratingCopyJobIds.contains(job.id) else { return false }
        savingJobIds.insert(job.id)
        defer { savingJobIds.remove(job.id) }
        var body: [String: Any] = [
            "title": job.title,
            "copywriting": job.copywriting,
            "video_prompt": job.videoPrompt,
            "sync_prompt": syncPrompt
        ]
        if syncPrompt {
            body["sync_mode"] = syncMode
        }
        if let dur = job.duration {
            body["duration"] = dur
        }
        if syncPrompt {
            showNotice(
                syncMode == "rewrite"
                    ? "正在保存文案并由 AI 重写全套分镜提示词…"
                    : "正在保存文案并同步提示词台词…",
                isError: false
            )
        }
        do {
            let obj = try await apiRequest(
                method: "PATCH",
                path: "/api/v1/studio/batches/\(runId)/jobs/\(job.id)",
                body: body,
                timeout: (syncPrompt && syncMode == "rewrite") ? 300 : 60
            )
            try applyJobResponse(obj, runId: runId, jobId: job.id)
            if let saved = obj["job"] as? [String: Any], saved["copy_review_pending"] as? Bool == true {
                let reason = saved["quality_notes"] as? String ?? "请检查口播与分镜"
                showNotice("草稿已保存，\(reason)", isError: true)
                return true
            }
            let promptSynced = (obj["prompt_synced"] as? Bool) ?? false
            let syncModeUsed = (obj["sync_mode_used"] as? String) ?? ""
            let changed = (obj["changed"] as? [String]) ?? []
            let msg: String
            if promptSynced {
                switch syncModeUsed {
                case "rewrite":
                    msg = "已保存文案，AI 已按新文案重写全套分镜提示词"
                case "inplace_fallback":
                    msg = "已保存文案并同步提示词台词（AI 重写超时或失败，已保留原镜头并替换最新台词）"
                default:
                    msg = "已保存文案，提示词台词与时长已秒同步"
                }
            } else {
                msg = changed.isEmpty ? "内容无变化" : "已保存：\(changed.joined(separator: "、"))"
            }
            showNotice(msg, isError: false)
            return true
        } catch {
            showNotice("保存修改失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    func deleteJob(runId: String, jobId: String) {
        guard !isPostEditing, !runId.isEmpty, !jobId.isEmpty,
              !batches.contains(where: { $0.id == runId && ($0.isHistory || ($0.isRunway && $0.isActive)) }) else { return }
        Task {
            do {
                let obj = try await apiRequest(
                    method: "POST",
                    path: "/api/v1/studio/batches/\(runId)/jobs/delete",
                    body: ["job_ids": [jobId]]
                )
                let runDeleted = (obj["run_deleted"] as? Bool) ?? false
                if runDeleted || obj["batch"] == nil || obj["batch"] is NSNull {
                    if activeRunId == runId {
                        activeRunId = nil
                        isRunningADK = false
                        activeRunPollTask?.cancel()
                        activeRunPollTask = nil
                    }
                    batches.removeAll { $0.id == runId }
                    if currentBatch?.id == runId {
                        currentBatch = batches.first(where: \.isScriptBatch)
                    }
                    if let curPreview = previewVideoPath,
                       !batches.contains(where: { b in b.jobs.contains(where: { $0.matchesPreviewPath(curPreview) }) }) {
                        previewVideoPath = currentBatch?.jobs.first(where: { $0.outputPath != nil })?.preferredPlaybackPath
                    }
                } else if let rawBatch = obj["batch"],
                          let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
                          let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                    upsertBatch(decoded)
                    if currentBatch?.id == decoded.id {
                        currentBatch = decoded
                    }
                    if let curPreview = previewVideoPath,
                       currentBatch?.id == decoded.id,
                       !decoded.jobs.contains(where: { $0.matchesPreviewPath(curPreview) }) {
                        previewVideoPath = decoded.jobs.first(where: { $0.outputPath != nil })?.preferredPlaybackPath
                    }
                }
                selectedJobIds.remove(jobId)
                expandedJobIds.remove(jobId)
                showNotice("已删除该任务", isError: false)
            } catch {
                showNotice("删除任务失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func deleteJobs(jobIds: [String]) {
        guard !isPostEditing, let batch = currentBatch, batch.isScriptBatch else { return }
        let uniqueIds = Array(Set(jobIds)).filter { !$0.isEmpty }
        guard !uniqueIds.isEmpty else { return }
        if uniqueIds.count == 1, let onlyId = uniqueIds.first {
            deleteJob(runId: batch.id, jobId: onlyId)
            return
        }
        guard !isCurrentBatchRunning else { return }
        Task {
            do {
                let obj = try await apiRequest(
                    method: "POST",
                    path: "/api/v1/studio/batches/\(batch.id)/jobs/delete",
                    body: ["job_ids": uniqueIds]
                )
                let deletedCount = (obj["deleted_count"] as? Int) ?? uniqueIds.count
                let runDeleted = (obj["run_deleted"] as? Bool) ?? false
                if runDeleted || obj["batch"] == nil || obj["batch"] is NSNull {
                    batches.removeAll { $0.id == batch.id }
                    if currentBatch?.id == batch.id {
                        currentBatch = batches.first(where: \.isScriptBatch)
                    }
                } else if let rawBatch = obj["batch"],
                          let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
                          let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                    upsertBatch(decoded)
                    if currentBatch?.id == decoded.id {
                        currentBatch = decoded
                    }
                    if let curPreview = previewVideoPath,
                       currentBatch?.id == decoded.id,
                       !decoded.jobs.contains(where: { $0.matchesPreviewPath(curPreview) }) {
                        previewVideoPath = decoded.jobs.first(where: { $0.outputPath != nil })?.preferredPlaybackPath
                    }
                }
                for jid in uniqueIds {
                    selectedJobIds.remove(jid)
                    expandedJobIds.remove(jid)
                }
                showNotice("已删除 \(deletedCount) 条任务", isError: false)
            } catch {
                showNotice("删除任务失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func deleteCurrentBatch() {
        guard !isPostEditing, let batch = currentBatch, batch.isScriptBatch else { return }
        let targetId = batch.id
        let targetName = batch.name
        Task {
            do {
                _ = try await apiRequest(method: "DELETE", path: "/api/v1/studio/batches/\(targetId)")
                if activeRunId == targetId {
                    activeRunId = nil
                    isRunningADK = false
                    activeRunPollTask?.cancel()
                    activeRunPollTask = nil
                }
                batches.removeAll { $0.id == targetId }
                currentBatch = batches.first(where: \.isScriptBatch)
                selectedJobIds.removeAll()
                expandedJobIds.removeAll()
                previewVideoPath = currentBatch?.jobs.first(where: { $0.outputPath != nil })?.preferredPlaybackPath
                showNotice("已删除历史批次「\(targetName)」", isError: false)
            } catch {
                showNotice("删除历史批次失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    @discardableResult
    func postEditJob(jobId: String, operation: String, extraParams: [String: Any] = [:]) async -> Bool {
        guard !isPostEditing, let batch = postEditBatch, !batch.isActive, jobId == postEditJobId,
              let job = batch.jobs.first(where: { $0.id == jobId }) else { return false }
        postEditError = ""
        isPostEditing = true
        defer { isPostEditing = false }

        var body = extraParams
        body["operation"] = operation
        body["expected_output_path"] = job.outputPath
        let saving = operation == "save_movie" || extraParams["save_final"] as? Bool == true
        showNotice(saving ? "正在保存成片…" : "正在执行后期处理（\(operation)）…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/post-edit",
                body: body, timeout: 900
            )
            if saving, (obj["job"] as? [String: Any])?["saved_movie_path"] as? String == nil {
                throw NSError(domain: "FVideo", code: 1, userInfo: [
                    NSLocalizedDescriptionKey: "请重新启动 FVideo 本地服务后再保存成片"
                ])
            }
            if operation == "extract_audio" {
                guard let path = obj["audio_path"] as? String, FileManager.default.fileExists(atPath: path)
                    else { throw URLError(.fileDoesNotExist) }
                postEditAudioPath = path
                showNotice("已导出 WAV 原音轨", isError: false)
                return true
            }
            guard let rawBatch = obj["batch"],
                  let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
                  let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData),
                  decoded.id == batch.id, let edited = decoded.jobs.first(where: { $0.id == jobId })
                else { throw URLError(.cannotParseResponse) }
            postEditBatch = decoded
            upsertBatch(decoded)
            if currentBatch?.id == decoded.id { currentBatch = decoded }
            if let outPath = edited.outputPath, !outPath.isEmpty, outPath != job.outputPath {
                previewVideoPath = outPath
                postVoiceClip = nil
                if !["reframe", "replace_video_range", "replace_voice_range", "save_movie"].contains(operation) {
                    postBackground = nil
                    postIsolatedVoice = nil
                    postRecognizedCues = []
                }
                let insertions = obj["insertions"] as? [[Double]] ?? []
                postInsertPosition = insertions.compactMap { $0.first }.min() ?? 0
                if operation == "compose_materials" {
                    let total = AVURLAsset(url: URL(fileURLWithPath: outPath)).duration.seconds
                    let video = obj["picture_insertions"] as? [[Double]] ?? insertions
                    let audio = obj["audio_insertions"] as? [[Double]] ?? insertions
                    postSplitPoints = shiftedSplits(postSplitPoints, shifts: video, duration: total)
                    postAudioSplitPoints = shiftedSplits(postAudioSplitPoints, shifts: audio, duration: total)
                    materials.clips = []
                    materials.selectedID = nil
                    materials.muteOriginal = false
                } else if operation == "restore_original" {
                    loadSplits(for: outPath)
                } else if ["cut_ranges", "trim_crop", "merge_videos"].contains(operation) {
                    moveSplits(keeping: obj["keep_ranges"] as? [[Double]] ?? [])
                }
                rememberSplits(for: outPath)
                if !insertions.isEmpty || ["restore_original", "cut_ranges", "trim_crop", "merge_videos"].contains(operation) {
                    let pair = resolveCompanionSubtitlePaths(for: outPath, job: edited)
                    if let zh = pair.zh.flatMap({ Self.extractPlainLinesFromSrt(path: $0) }) {
                        postSubtitleText = zh
                    } else if job.subtitleZhPath != nil { postSubtitleText = "" }
                    if let en = pair.en.flatMap({ Self.extractPlainLinesFromSrt(path: $0) }) {
                        postSubtitleEnglishText = en
                    } else if job.subtitleEnPath != nil { postSubtitleEnglishText = "" }
                }
                postMergeClips = postMergeClips.map { $0 == job.outputPath ? outPath : $0 }
                postStartSec = 0
                postEndSec = 0
                postCutStartSec = 0
                postCutEndSec = 0
                postCutRangesText = ""
                postCropBottomPct = 0
                postEditAudioPath = nil
            }
            if operation == "translate_subtitles", let jobObj = obj["job"] as? [String: Any],
               let enCopy = jobObj["english_copywriting"] as? String,
               !enCopy.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                postSubtitleEnglishText = enCopy
            }
            let detail = ((obj["job"] as? [String: Any])?["detail"] as? String) ?? "后期处理完成"
            showNotice(detail, isError: false)
            return true
        } catch {
            postEditError = error.localizedDescription
            showNotice("剪辑失败，\(postEditError)", isError: true)
            return false
        }
    }

    @discardableResult
    func transcribeJobAudio(jobId: String) async -> Bool {
        guard !isPostEditing, jobId == postEditJobId, let batch = postEditBatch, !batch.isActive else { return false }
        postEditError = ""
        isPostEditing = true
        defer { isPostEditing = false }

        showNotice("正在通过本机 mlx-whisper 识别视频语音…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/transcribe",
                body: [
                    "zh_script": postSubtitleZhScript,
                    "language": "zh"
                ], timeout: 260
            )
            let text = (obj["text"] as? String) ?? ""
            if !text.isEmpty {
                postRecognizedCues = (obj["segments"] as? [[String: Any]] ?? []).compactMap { segment in
                    guard let start = segment["start"] as? Double, let end = segment["end"] as? Double,
                          let words = segment["text"] as? String, !words.isEmpty, end > start, start >= 0
                    else { return nil }
                    return PreviewSubtitleCue(startSec: start, endSec: end, zh: words, en: "")
                }
                postSubtitleText = text
                postSubtitleAlignASR = true
                postSubtitleLivePreview = true
                showNotice("mlx-whisper 语音识别完成，已填入字幕框", isError: false)
                return true
            } else {
                showNotice("未识别到有效人声，请确认视频包含对话音频", isError: true)
                return false
            }
        } catch {
            showNotice("语音识别失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    func refreshDoubaoTTSConfig() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/doubao-tts/config")
            postDoubaoConfigured = (obj["configured"] as? Bool) ?? false
            if let defSp = obj["default_speaker"] as? String, !defSp.isEmpty {
                if defSp.hasPrefix("S_") {
                    postDoubaoCustomSpeaker = defSp
                } else {
                    postDoubaoSpeaker = defSp
                }
            }
        } catch {
            // Non-fatal
        }
    }

    func saveDoubaoTTSConfig() async {
        var body: [String: Any] = [
            "default_speaker": postDoubaoCustomSpeaker.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? postDoubaoSpeaker
                : postDoubaoCustomSpeaker.trimmingCharacters(in: .whitespacesAndNewlines)
        ]
        let keyTrim = postDoubaoApiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let appTrim = postDoubaoAppId.trimmingCharacters(in: .whitespacesAndNewlines)
        let accTrim = postDoubaoAccessKey.trimmingCharacters(in: .whitespacesAndNewlines)
        if !keyTrim.isEmpty { body["api_key"] = keyTrim }
        if !appTrim.isEmpty { body["app_id"] = appTrim }
        if !accTrim.isEmpty { body["access_key"] = accTrim }
        do {
            let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/doubao-tts/config", body: body)
            postDoubaoConfigured = (obj["configured"] as? Bool) ?? false
            postDoubaoApiKey = ""
            postDoubaoAccessKey = ""
            postDoubaoShowConfig = false
            showNotice(postDoubaoConfigured ? "豆包语音 2.0 密钥已保存并就绪" : "已保存配置（尚未检测到有效密钥）", isError: !postDoubaoConfigured)
        } catch {
            showNotice("保存豆包语音 2.0 配置失败：\(error.localizedDescription)", isError: true)
        }
    }

    @discardableResult
    func runDoubaoTTS(jobId: String) async -> Bool {
        guard !isCurrentBatchRunning, !isPostEditing, let batch = currentBatch else { return false }
        let playback = PreviewPlayback.revision
        let trimmed = postDoubaoText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            showNotice("请输入要由豆包语音 2.0 录制的台词或旁白", isError: true)
            return false
        }
        isPostEditing = true
        defer { isPostEditing = false }

        let customSp = postDoubaoCustomSpeaker.trimmingCharacters(in: .whitespacesAndNewlines)
        let effSpeaker = customSp.isEmpty ? postDoubaoSpeaker : customSp
        var body: [String: Any] = [
            "text": trimmed,
            "speaker": effSpeaker,
            "context_text": postDoubaoContext.trimmingCharacters(in: .whitespacesAndNewlines),
            "speech_rate": Int(postDoubaoSpeechRate),
            "apply_mode": postDoubaoApplyMode,
            "start_sec": max(0.0, postDoubaoStartSec),
            "format": "mp3"
        ]
        if postDoubaoEndSec > postDoubaoStartSec {
            body["end_sec"] = postDoubaoEndSec
        }
        showNotice("正在调用豆包语音 2.0（Seed-TTS 2.0）合成配音…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/doubao-tts",
                body: body
            )
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                upsertBatch(decoded)
                if currentBatch?.id == decoded.id {
                    currentBatch = decoded
                }
            }
            if let outPath = obj["output_path"] as? String, !outPath.isEmpty {
                previewVideoPath = outPath
            }
            if postDoubaoApplyMode == "preview_only", playback == PreviewPlayback.revision,
               let audPath = obj["audio_path"] as? String, !audPath.isEmpty {
                playGeneratedAudioPreview(path: audPath)
            }
            let detail = ((obj["job"] as? [String: Any])?["detail"] as? String) ?? "豆包语音 2.0 录制完成"
            showNotice(detail, isError: false)
            return true
        } catch {
            showNotice("豆包语音 2.0 调用失败：\(error.localizedDescription)", isError: true)
            return false
        }
    }

    // MARK: - Standalone Seed Voice Studio Plugin

    func playSeedVoiceAudio(path: String) {
        guard let p = try? AVAudioPlayer(contentsOf: URL(fileURLWithPath: path)),
              PreviewPlayback.play(p, onStop: { [weak self, weak p] in
                  guard let p, self?.postAudioPreviewPlayer === p else { return }
                  self?.stopSeedVoicePlayback()
              }) else {
            showNotice("无法试听这段音频，请检查文件。", isError: true)
            return
        }
        postAudioPreviewPlayer = p
        seedVoicePlayingPath = path
        let seconds = p.duration
        Task { [weak self, weak p] in
            try? await Task.sleep(for: .seconds(seconds + 0.2))
            guard let p, self?.postAudioPreviewPlayer === p, !p.isPlaying else { return }
            self?.stopSeedVoicePlayback()
        }
    }

    func stopSeedVoicePlayback() {
        postAudioPreviewPlayer?.stop()
        postAudioPreviewPlayer = nil
        seedVoicePlayingPath = ""
    }

    func parseSeedVoiceHistory(_ raw: Any?) -> [SeedVoiceHistoryItem] {
        guard let arr = raw as? [[String: Any]] else { return [] }
        return arr.compactMap { d in
            guard let id = d["id"] as? String, let path = d["audio_path"] as? String else { return nil }
            return SeedVoiceHistoryItem(
                id: id,
                createdAt: (d["created_at"] as? String) ?? "",
                engine: (d["engine"] as? String) ?? "doubao_tts_2_0",
                mode: (d["mode"] as? String) ?? "single",
                speakerId: (d["speaker_id"] as? String) ?? "",
                speakerLabel: (d["speaker_label"] as? String) ?? "",
                text: (d["text"] as? String) ?? "",
                contextText: (d["context_text"] as? String) ?? "",
                audioPath: path,
                durationSec: (d["duration_sec"] as? Double) ?? 0.0,
                charCount: (d["char_count"] as? Int) ?? 0
            )
        }
    }

    private func parseVoiceOptions(_ raw: Any?, isCustom: Bool) -> [SeedVoiceOption] {
        guard let arr = raw as? [[String: Any]] else { return [] }
        return arr.compactMap { d in
            guard let id = d["id"] as? String, !id.isEmpty else { return nil }
            return SeedVoiceOption(
                id: id,
                label: (d["label"] as? String) ?? id,
                note: (d["note"] as? String) ?? "",
                isCustom: isCustom
            )
        }
    }

    func loadSeedVoiceBootstrap() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/seed-voice/bootstrap")
            postDoubaoConfigured = (obj["configured"] as? Bool) ?? false
            seedVoiceCustomVoices = parseVoiceOptions(obj["custom_voices"], isCustom: true)
            let presets = parseVoiceOptions(obj["preset_speakers"], isCustom: false)
            if !presets.isEmpty {
                seedVoicePresetVoices = presets
            }
            seedVoiceHistory = parseSeedVoiceHistory(obj["history"])
            let allAvailable = seedVoiceCustomVoices + seedVoicePresetVoices
            let currentValid = allAvailable.contains(where: { $0.id == seedVoiceSpeakerA })
            let defSp = (obj["default_speaker"] as? String) ?? ""
            if let firstCustom = seedVoiceCustomVoices.first,
               (defSp.isEmpty || defSp == "zh_female_vv_uranus_bigtts") && (!currentValid || seedVoiceSpeakerA == "zh_female_vv_uranus_bigtts") {
                seedVoiceSpeakerA = firstCustom.id
            } else if !currentValid {
                if !defSp.isEmpty {
                    seedVoiceSpeakerA = defSp
                } else if let firstCustom = seedVoiceCustomVoices.first {
                    seedVoiceSpeakerA = firstCustom.id
                }
            }
        } catch {
            seedVoiceStatusMessage = "加载音色库失败：\(error.localizedDescription)"
            seedVoiceStatusIsError = true
        }
    }

    @discardableResult
    func saveSeedVoiceCustomVoice(voiceId: String, label: String, note: String) async -> Bool {
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/seed-voice/voices",
                body: [
                    "voice_id": voiceId,
                    "label": label,
                    "note": note
                ]
            )
            seedVoiceCustomVoices = parseVoiceOptions(obj["custom_voices"], isCustom: true)
            seedVoiceStatusMessage = "已保存音色：\(label)"
            seedVoiceStatusIsError = false
            return true
        } catch {
            seedVoiceStatusMessage = "保存音色失败：\(error.localizedDescription)"
            seedVoiceStatusIsError = true
            return false
        }
    }

    func deleteSeedVoiceCustomVoice(voiceId: String) async {
        do {
            let encoded = voiceId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? voiceId
            let obj = try await apiRequest(method: "DELETE", path: "/api/v1/studio/seed-voice/voices/\(encoded)")
            seedVoiceCustomVoices = parseVoiceOptions(obj["custom_voices"], isCustom: true)
        } catch {
            seedVoiceStatusMessage = "删除音色失败：\(error.localizedDescription)"
            seedVoiceStatusIsError = true
        }
    }

    func deleteSeedVoiceHistory(entryId: String) async {
        do {
            let encoded = entryId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? entryId
            let obj = try await apiRequest(method: "DELETE", path: "/api/v1/studio/seed-voice/history/\(encoded)")
            seedVoiceHistory = parseSeedVoiceHistory(obj["history"])
        } catch {
            seedVoiceStatusMessage = "删除记录失败：\(error.localizedDescription)"
            seedVoiceStatusIsError = true
        }
    }

    @discardableResult
    func synthesizeSeedVoice(dialogueTurns: [[String: Any]]?) async -> Bool {
        guard !isSynthesizingSeedVoice else { return false }
        let playback = PreviewPlayback.revision
        isSynthesizingSeedVoice = true
        seedVoiceStatusMessage = "正在合成语音…"
        seedVoiceStatusIsError = false
        defer { isSynthesizingSeedVoice = false }

        seedVoiceEngine = "doubao_tts_2_0"
        let all = seedVoiceCustomVoices + seedVoicePresetVoices
        let spLabel = all.first(where: { $0.id == seedVoiceSpeakerA })?.label ?? seedVoiceSpeakerA
        var body: [String: Any] = [
            "engine": "doubao_tts_2_0",
            "mode": dialogueTurns != nil ? "dialogue" : "single",
            "text": seedVoiceText,
            "speaker": seedVoiceSpeakerA,
            "speaker_label": spLabel,
            "context_text": seedVoiceContextText,
            "pitch": Int(seedVoicePitch),
            "speech_rate": Int(seedVoiceSpeechRate),
            "loudness_rate": Int(seedVoiceLoudnessRate),
            "format": seedVoiceFormat,
            "pause_ms": seedVoicePauseMs,
            "use_ref_voice": postUseRefVoice
        ]
        if let turns = dialogueTurns {
            body["dialogue_turns"] = turns
        }
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/seed-voice/synthesize",
                body: body
            )
            seedVoiceHistory = parseSeedVoiceHistory(obj["history"])
            if let path = obj["audio_path"] as? String, !path.isEmpty {
                seedVoiceLastAudioPath = path
                if let entry = obj["entry"] as? [String: Any] {
                    let dur = (entry["duration_sec"] as? Double) ?? 0.0
                    let sp = (entry["speaker_label"] as? String) ?? spLabel
                    seedVoiceLastMeta = "\(sp) · \(String(format: "%.1fs", dur))"
                }
                if playback == PreviewPlayback.revision { playSeedVoiceAudio(path: path) }
            }
            seedVoiceStatusMessage = "合成完成"
            seedVoiceStatusIsError = false
            return true
        } catch {
            seedVoiceStatusMessage = "合成失败：\(error.localizedDescription)"
            seedVoiceStatusIsError = true
            return false
        }
    }

    // MARK: - Standalone Seed Audio 1.5 Video Scoring & SFX Mini-Tool

    func pickLocalVideoForSeedScoring() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
        panel.message = "选择需要自动拆解并配乐/配音效的视频文件"
        if panel.runModal() == .OK, let url = panel.url {
            seedScoringVideoPath = url.path
            seedScoringRunId = ""
            seedScoringJobId = ""
            seedScoringOutputPath = ""
            seedScoringStatusMessage = "已加载视频：\(url.lastPathComponent)"
            seedScoringStatusIsError = false
        }
    }

    private func parseSeedScoringHistory(_ raw: Any?) -> [SeedScoringHistoryItem] {
        guard let arr = raw as? [[String: Any]] else { return [] }
        return arr.compactMap { d in
            guard let id = d["id"] as? String, let outVid = d["output_video"] as? String else { return nil }
            return SeedScoringHistoryItem(
                id: id,
                createdAt: (d["created_at"] as? String) ?? "",
                sourceVideo: (d["source_video"] as? String) ?? "",
                outputVideo: outVid,
                mode: (d["mode"] as? String) ?? "dual_pass",
                durationSec: (d["duration_sec"] as? Double) ?? 0.0,
                bgmPrompt: (d["bgm_prompt"] as? String) ?? "",
                sfxPrompt: (d["sfx_prompt"] as? String) ?? ""
            )
        }
    }

    var currentSeedScoringVisionSpec: SeedScoringVisionModelOption {
        seedScoringVisionModels.first(where: { $0.id == seedScoringVisionModel })
            ?? seedScoringVisionModels.first
            ?? SeedScoringVisionModelOption(
                id: "agy:gemini-4-neon",
                provider: "google",
                name: "Google · Gemini 4 Neon（推荐）",
                efforts: ["low", "medium", "high", "xhigh"],
                defaultEffort: "high"
            )
    }

    func syncSeedScoringReasoningEffort() {
        let spec = currentSeedScoringVisionSpec
        guard !spec.efforts.isEmpty else { return }
        if !spec.efforts.contains(seedScoringReasoningEffort) {
            seedScoringReasoningEffort = spec.defaultEffort
        }
    }

    func saveSeedScoringKimiConfig() async {
        var body: [String: Any] = [:]
        let keyTrim = seedScoringKimiApiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let urlTrim = seedScoringKimiBaseUrl.trimmingCharacters(in: .whitespacesAndNewlines)
        if !keyTrim.isEmpty { body["api_key"] = keyTrim }
        if !urlTrim.isEmpty { body["base_url"] = urlTrim }
        do {
            let obj = try await apiRequest(method: "POST", path: "/api/v1/studio/seed-scoring/kimi-config", body: body)
            seedScoringKimiConfigured = (obj["configured"] as? Bool) ?? false
            if let bu = obj["base_url"] as? String, !bu.isEmpty {
                seedScoringKimiBaseUrl = bu
            }
            seedScoringKimiApiKey = ""
            seedScoringStatusMessage = seedScoringKimiConfigured ? "Kimi API 密钥已保存并就绪" : "已保存 Kimi 配置（尚未检测到有效密钥）"
            seedScoringStatusIsError = !seedScoringKimiConfigured
        } catch {
            seedScoringStatusMessage = "保存 Kimi 密钥失败：\(error.localizedDescription)"
            seedScoringStatusIsError = true
        }
    }

    func loadSeedScoringBootstrap() async {
        do {
            let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/seed-scoring/bootstrap")
            seedScoringHistory = parseSeedScoringHistory(obj["history"])
            seedScoringKimiConfigured = (obj["kimi_configured"] as? Bool) ?? false
            if let bu = obj["kimi_base_url"] as? String, !bu.isEmpty {
                seedScoringKimiBaseUrl = bu
            }
            if let rawModels = obj["vision_models"] as? [[String: Any]], !rawModels.isEmpty {
                let parsed: [SeedScoringVisionModelOption] = rawModels.compactMap { d in
                    guard let id = d["id"] as? String, !id.isEmpty else { return nil }
                    return SeedScoringVisionModelOption(
                        id: id,
                        provider: (d["provider"] as? String) ?? "google",
                        name: (d["name"] as? String) ?? id,
                        efforts: (d["efforts"] as? [String]) ?? [],
                        defaultEffort: (d["default_effort"] as? String) ?? "high"
                    )
                }
                if !parsed.isEmpty {
                    seedScoringVisionModels = parsed
                    if !parsed.contains(where: { $0.id == seedScoringVisionModel }) {
                        seedScoringVisionModel = parsed[0].id
                    }
                    syncSeedScoringReasoningEffort()
                }
            }
        } catch {
            // Non-fatal
        }
    }

    func deleteSeedScoringHistory(entryId: String) async {
        do {
            let encoded = entryId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? entryId
            let obj = try await apiRequest(method: "DELETE", path: "/api/v1/studio/seed-scoring/history/\(encoded)")
            seedScoringHistory = parseSeedScoringHistory(obj["history"])
        } catch {
            seedScoringStatusMessage = "删除历史记录失败：\(error.localizedDescription)"
            seedScoringStatusIsError = true
        }
    }

    @discardableResult
    func analyzeVideoForSeedScoring() async -> Bool {
        guard !isAnalyzingSeedScoring, !seedScoringVideoPath.isEmpty else { return false }
        isAnalyzingSeedScoring = true
        let spec = currentSeedScoringVisionSpec
        let effortSuffix = spec.efforts.isEmpty ? "" : "（\(seedScoringReasoningEffort)）"
        seedScoringStatusMessage = "正在调用 \(spec.name)\(effortSuffix) 逐镜拆解视频与情绪时间戳…"
        seedScoringStatusIsError = false
        defer { isAnalyzingSeedScoring = false }

        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/seed-scoring/analyze",
                body: [
                    "video_path": seedScoringVideoPath,
                    "style_hint": seedScoringStyleHint,
                    "vision_model": seedScoringVisionModel,
                    "reasoning_effort": seedScoringReasoningEffort
                ]
            )
            seedScoringOverallMood = (obj["overall_mood"] as? String) ?? ""
            seedScoringBgmPrompt = (obj["bgm_prompt"] as? String) ?? ""
            seedScoringSfxPrompt = (obj["sfx_prompt"] as? String) ?? ""
            if let arr = obj["timeline"] as? [[String: Any]] {
                seedScoringTimeline = arr.map { d in
                    SeedScoringTimelineItem(
                        startSec: (d["start_sec"] as? Double) ?? 0.0,
                        endSec: (d["end_sec"] as? Double) ?? 0.0,
                        visualAction: (d["visual_action"] as? String) ?? "",
                        emotion: (d["emotion"] as? String) ?? "",
                        sfxCue: (d["sfx_cue"] as? String) ?? "无",
                        bgmCue: (d["bgm_cue"] as? String) ?? ""
                    )
                }
            }
            let usedLabel = (obj["model_label"] as? String) ?? spec.name
            seedScoringStatusMessage = "\(usedLabel) 拆解完成（共 \(seedScoringTimeline.count) 段时间戳），可微调提示词后点击生成配乐"
            seedScoringStatusIsError = false
            return true
        } catch {
            seedScoringStatusMessage = "大模型拆解失败：\(error.localizedDescription)"
            seedScoringStatusIsError = true
            return false
        }
    }

    @discardableResult
    func renderSeedScoringVideo() async -> Bool {
        guard !batches.contains(where: { $0.id == seedScoringRunId && $0.isHistory }) else {
            showNotice("历史记录只读，请先复制到本机。", isError: true)
            return false
        }
        guard !isRenderingSeedScoring, !seedScoringVideoPath.isEmpty else { return false }
        isRenderingSeedScoring = true
        if runwayScoringOnly {
            seedScoringStatusMessage = "即梦正在按静音画面和提示词生成配乐…"
        } else {
            seedScoringStatusMessage = seedScoringEnableDucking
            ? "正在执行：声画分离 → 静音视频+提示词送 Seed Audio 1.5 → 侧链闪避合回原语音…"
            : "正在执行：声画分离 → 静音视频+提示词送 Seed Audio 1.5 → 平稳混音合回原语音…"
        }
        seedScoringStatusIsError = false
        defer { isRenderingSeedScoring = false }

        let timelinePayload: [[String: Any]] = seedScoringTimeline.map { seg in
            [
                "start_sec": seg.startSec,
                "end_sec": seg.endSec,
                "visual_action": seg.visualAction,
                "emotion": seg.emotion,
                "sfx_cue": seg.sfxCue,
                "bgm_cue": seg.bgmCue
            ]
        }
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/seed-scoring/render",
                body: [
                    "video_path": seedScoringVideoPath,
                    "runway_replace": runwayScoringOnly,
                    "mode": seedScoringMode,
                    "bgm_prompt": seedScoringBgmPrompt,
                    "sfx_prompt": seedScoringSfxPrompt,
                    "audio_provider": seedScoringProvider,
                    "bgm_volume_db": seedScoringBgmDb,
                    "sfx_volume_db": seedScoringSfxDb,
                    "enable_ducking": seedScoringEnableDucking,
                    "duck_ratio": seedScoringDuckRatio,
                    "run_id": seedScoringRunId,
                    "job_id": seedScoringJobId,
                    "timeline": timelinePayload
                ],
                timeout: 1200
            )
            seedScoringHistory = parseSeedScoringHistory(obj["history"])
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                upsertBatch(decoded)
                if currentBatch?.id == decoded.id {
                    currentBatch = decoded
                }
            }
            if let outVid = obj["output_video"] as? String, !outVid.isEmpty {
                seedScoringOutputPath = outVid
                previewVideoPath = outVid
            }
            seedScoringStatusMessage = runwayScoringOnly ? "已另存配乐版，原片保持不变。" : "配乐与音效生成完成，已无损合回原语音！"
            seedScoringStatusIsError = false
            return true
        } catch {
            seedScoringStatusMessage = "配乐合成失败：\(error.localizedDescription)"
            seedScoringStatusIsError = true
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
        mixWithOriginal: Bool = false,
        audioProvider: String = "jimeng.seed_audio_15",
        bgmVolumeDb: Double = -14.0,
        sfxVolumeDb: Double = -8.0,
        enableDucking: Bool = true,
        duckRatio: Double = 4.0
    ) async -> Bool {
        guard !isCurrentBatchRunning, !isPostEditing, let batch = currentBatch else { return false }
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
            "normalize_loudness": true,
            "audio_provider": audioProvider,
            "bgm_volume_db": bgmVolumeDb,
            "sfx_volume_db": sfxVolumeDb,
            "enable_ducking": enableDucking,
            "duck_ratio": duckRatio
        ]
        if let refPath = lockedRefs[.referenceAudio]?.path, !refPath.isEmpty {
            body["ref_audio_path"] = refPath
        }
        let engineLabel = audioProvider.hasPrefix("jimeng") ? "即梦 CLI（dreamina-canvas）" : "云端引擎"
        showNotice("已通过\(engineLabel)提交 Seed Audio 1.5（\(mode.uppercased())），请稍候…", isError: false)
        do {
            let obj = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(batch.id)/jobs/\(jobId)/seed-audio",
                body: body
            )
            if let rawBatch = obj["batch"],
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                upsertBatch(decoded)
                if currentBatch?.id == decoded.id {
                    currentBatch = decoded
                }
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

    private func canJoinVideoQueue(_ batch: BatchRecord) -> Bool {
        batch.earlyVideoAvailable == true || batch.jobs.contains { submittingVideoJobIds.contains($0.id) }
    }

    func canSubmitSingleVideo(_ job: BatchJob, in batch: BatchRecord) -> Bool {
        guard batch.isScriptBatch, job.historyImported != true else { return false }
        guard !isSavingSettings, !isPostEditing,
              !regeneratingCopyJobIds.contains(job.id), !savingJobIds.contains(job.id),
              !submittingVideoJobIds.contains(job.id) else { return false }
        if canJoinVideoQueue(batch) {
            return job.canProduceEarlyVideo || (job.canProduceVideo && job.status != "pending")
        }
        return !batch.isActive && job.canProduceVideo
    }

    func runCurrentBatchVideos(onlyJobId: String? = nil, jobIds: [String]? = nil) {
        refreshWardrobeFromDisk()
        guard let batch = currentBatch, batch.isScriptBatch else { return }
        guard !isSavingSettings else { return }
        let joining: Bool
        if let onlyJobId {
            guard let job = batch.jobs.first(where: { $0.id == onlyJobId }), canSubmitSingleVideo(job, in: batch) else { return }
            joining = canJoinVideoQueue(batch)
        } else {
            guard !isRunningADK, !isCurrentBatchRunning, batch.jobs.contains(where: \.canProduceVideo) else { return }
            joining = false
        }
        let independent = batch.independentTask == true
        let submission = videoSettings(for: batch)
        guard canQuoteSeedance(submission.modelId) else { return }
        let needsReferences = !independent || batch.hasCoreReferences != true
        guard !needsReferences || coreThreeReferencesLocked else {
            showNotice("请至少在左侧上传并锁定 3 份核心参考（花花、大厅、参考音频；4素材提示词另需门头），再点击生成视频", isError: true)
            return
        }
        let cleanedJobIds = (jobIds ?? []).filter { !$0.isEmpty }
        if jobIds != nil && cleanedJobIds.isEmpty {
            showNotice("请至少勾选 1 条未完成的文案再生成视频", isError: true)
            return
        }
        let submitting = Set(onlyJobId.map { [$0] } ?? (jobIds == nil
            ? batch.jobs.filter(\.canProduceVideo).map(\.id) : cleanedJobIds))
        submittingVideoJobIds.formUnion(submitting)
        let usesBatchMonitor = !joining && batch.independentTask != true
        if usesBatchMonitor { isRunningADK = true }

        var edits: [String: [String: Any]] = [:]
        for job in batch.jobs where !job.isDrafting && (!joining || job.id == onlyJobId) {
            var patch: [String: Any] = [
                "title": job.title,
                "copywriting": job.copywriting,
                "video_prompt": job.videoPrompt
            ]
            if let jobDur = job.duration {
                patch["duration"] = jobDur
            }
            if let oPath = job.outfitPath, !oPath.isEmpty {
                if wardrobeOutfitIsBlocked(oPath) {
                    patch["outfit_path"] = ""
                } else {
                    patch["outfit_path"] = oPath
                    if let oId = job.outfitId { patch["outfit_id"] = oId }
                    if let oName = job.outfitName { patch["outfit_name"] = oName }
                }
            }
            edits[job.id] = patch
        }
        let refsMap: [String: String] = [
            "protagonist": activeWardrobeProtagonistPath,
            "storefront": lockedRefs[.storefront]?.path ?? "",
            "lobby": lockedRefs[.lobby]?.path ?? "",
            "reference_audio": lockedRefs[.referenceAudio]?.path ?? ""
        ]
        var body: [String: Any] = ["edits": edits]
        if needsReferences {
            body["references"] = refsMap
            body["protagonist_wardrobe"] = wardrobePayload
            body["wardrobe_mode"] = wardrobeMode.rawValue
            body["wardrobe_start_index"] = wardrobeNextIndex
        }
        if !independent {
            body["model_id"] = submission.modelId
            body["ratio"] = submission.ratio
            body["resolution"] = submission.resolution
            body["enable_sound"] = submission.enableSound ?? enableSound
            body["count"] = submission.count ?? generateCount
            body["normalize_loudness"] = normalizeLoudness
        }
        if !cleanedJobIds.isEmpty {
            body["job_ids"] = cleanedJobIds
        } else if let jid = onlyJobId {
            body["only_job_id"] = jid
        }

        let targetHint = !cleanedJobIds.isEmpty
            ? "已选 \(cleanedJobIds.count) 条"
            : (onlyJobId != nil ? "当前 1 条" : "全部未完成项")
        showNotice("正在提交生视频（\(targetHint) · \(submission.modelName) \(submission.resolution)）…", isError: false)
        Task {
            defer { submittingVideoJobIds.subtract(submitting) }
            do {
                _ = try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(batch.id)/produce", body: body)
                if !cleanedJobIds.isEmpty {
                    selectedJobIds.subtract(cleanedJobIds)
                }
                if usesBatchMonitor { monitorActiveRun(batch.id) }
                await refreshBatch(runId: batch.id)
            } catch {
                if usesBatchMonitor { isRunningADK = false }
                showNotice("提交生视频失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func stopVideoTask(_ runId: String) {
        guard batches.contains(where: { $0.id == runId && $0.isScriptBatch && $0.independentTask == true && $0.isActive }) else { return }
        Task {
            do {
                _ = try await apiRequest(method: "POST", path: "/api/v1/studio/batches/\(runId)/cancel")
                await refreshBatch(runId: runId)
            } catch {
                showNotice("停止任务失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func stopRunningADK() {
        let targetId = activeRunId ?? (currentBatch?.isScriptBatch == true ? currentBatch?.id : nil)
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
        showNotice("已停止当前 FMcore 批次任务（已命中缓存或生成的素材不会重复扣费）", isError: false)
    }

    // MARK: - 独立 Pi 导演台

    private var directorPollTask: Task<Void, Never>?

    private func directorRequest(
        method: String,
        path: String,
        body: [String: Any]? = nil
    ) async throws -> [String: Any] {
        let cleanPath = path.hasPrefix("/") ? String(path.dropFirst()) : path
        let url = directorBaseURL.appendingPathComponent(cleanPath)
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = 300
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
            let detail = (parsed["error"] as? String)
                ?? (parsed["detail"] as? String)
                ?? "导演台 HTTP \(http.statusCode)"
            throw NSError(domain: "FVideoDirector", code: http.statusCode, userInfo: [NSLocalizedDescriptionKey: detail])
        }
        return parsed
    }

    private func decodeDirectorMessages(_ obj: [String: Any]) -> [PiChatMessage]? {
        guard let raw = obj["messages"],
              let data = try? JSONSerialization.data(withJSONObject: raw) else { return nil }
        return try? JSONDecoder().decode([PiChatMessage].self, from: data)
    }

    func ensureDirectorRunning() async {
        let script = projectRoot.appendingPathComponent("scripts/start_director.sh")
        guard FileManager.default.isExecutableFile(atPath: script.path) || FileManager.default.fileExists(atPath: script.path) else {
            showNotice("找不到导演台启动脚本", isError: true)
            return
        }
        let rootURL = projectRoot
        let env = enrichedEnvironment()
        let result: Result<Int32, Error> = await Task.detached(priority: .utility) {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/bin/bash")
            proc.arguments = [script.path]
            proc.currentDirectoryURL = rootURL
            proc.environment = env
            do {
                try proc.run()
                proc.waitUntilExit()
                return .success(proc.terminationStatus)
            } catch {
                return .failure(error)
            }
        }.value
        switch result {
        case .failure(let error):
            showNotice("启动导演台失败：\(error.localizedDescription)", isError: true)
        case .success(let code) where code != 0:
            showNotice("导演台没有就绪，请查看 workspace/fvideo_app/director.log", isError: true)
        case .success:
            break
        }
    }

    func pushDirectorSelectionToPi() async {
        _ = try? await directorRequest(
            method: "POST",
            path: "/v1/model",
            body: [
                "model_id": directorLLMModel,
                "effort": directorReasoningEffort
            ]
        )
    }

    func loadPiHistory() async {
        do {
            let obj = try await directorRequest(method: "GET", path: "/v1/transcript")
            if let decoded = decodeDirectorMessages(obj) {
                piMessages = decoded
            }
        } catch {
            // 导演台还没起来时保持空白
        }
    }

    func resetPiContext() {
        directorPollTask?.cancel()
        Task {
            do {
                let obj = try await directorRequest(method: "DELETE", path: "/v1/session")
                if let decoded = decodeDirectorMessages(obj) {
                    self.piMessages = decoded
                } else {
                    self.piMessages = []
                }
                self.showNotice("已清空导演台这段对话", isError: false)
            } catch {
                self.showNotice(error.localizedDescription, isError: true)
            }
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
            toolCalls: [],
            kind: "chat",
            card: nil
        )
        piMessages.append(optimistic)
        isPiThinking = true
        let modelId = directorLLMModel
        let effort = directorReasoningEffort

        Task {
            defer { self.isPiThinking = false }
            do {
                let obj = try await directorRequest(
                    method: "POST",
                    path: "/v1/turn",
                    body: [
                        "text": text,
                        "model_id": modelId,
                        "effort": effort
                    ]
                )
                if let decoded = decodeDirectorMessages(obj) {
                    piMessages = decoded
                }
                if let patches = obj["patches"] as? [[String: Any]] {
                    for patch in patches {
                        applyDirectorPatch(patch)
                    }
                }
            } catch {
                piMessages.append(
                    PiChatMessage(
                        id: "err_\(UUID().uuidString)",
                        role: "status",
                        text: "错误：\(error.localizedDescription)",
                        timestamp: ISO8601DateFormatter().string(from: Date()),
                        toolCalls: [],
                        kind: "status",
                        card: nil
                    )
                )
                showNotice(error.localizedDescription, isError: true)
            }
        }
    }

    func sendJobToDirectorReview(run: BatchRecord, job: BatchJob) {
        guard run.isScriptBatch, job.historyImported != true else { return }
        if isPiThinking {
            showNotice("导演台正在回答中，请稍候再点审核", isError: false)
            return
        }
        let durationSec = job.duration ?? run.duration
        let titleText = job.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let copyText = job.copywriting.trimmingCharacters(in: .whitespacesAndNewlines)
        let promptText = job.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines)
        let reviewFocus = job.isFreeCopy
            ? "优先看顾客是否愿意开口，留下花花能接着聊的真实需求，其次看曝光。哪处当地生活细节或选购难处能让年纪偏大、有消费力的海外华人大姐姐认出自己？用当地通俗华语，像平常聊天。邀请回应时只用评论区留言、底下留言或扣 111、扣 888。保留原稿的表达和节奏，写法自由。"
            : "先核对穿搭与口播、镜头动作是否一致。优先找会拍错、说不完、画面与口播矛盾或开头留不住人的具体位置。"
        var sections: [String] = [
            "【送审工作区任务】",
            "run_id: \(run.id) | job_id: \(job.id) | #\(job.index) · \(job.region) · \(durationSec)秒",
            "【花花穿搭】\(job.outfitName ?? "沿用人物图")",
            "【标题】\n\(titleText.isEmpty ? "（空）" : titleText)",
            "【口播文案】\n\(copyText.isEmpty ? "（空）" : copyText)",
            "【视频提示词】\n\(promptText.isEmpty ? "（空）" : promptText)",
            """
            请审核标题、口播和分镜。只指出一个最影响成片的问题。\(reviewFocus)
            用三行回答，总计不超过 120 字，每行以对应标签开头。
            【关键问题】点出第几镜或哪句原话，引用最短必要片段。
            【影响】说清观众会看到或听到什么问题。
            【直接改成】给能直接替换的短句或镜头动作，保留原设定。
            没有明显问题只回「【可以生成】」和一句根据。不要复述整篇、展开全套分镜、介绍工具或自动改稿。
            """
        ]
        if job.isFreeCopy {
            sections.insert("【自由文案】", at: 2)
        } else if let sk = job.skeletonId, !sk.isEmpty {
            sections.insert("骨架：\(sk) \(job.skeletonName ?? "")", at: 2)
        }
        sendPiMessage(sections.joined(separator: "\n\n"))
    }

    func confirmDirectorCard(_ cardId: String) {
        Task {
            do {
                let obj = try await directorRequest(method: "POST", path: "/v1/confirm", body: ["card_id": cardId])
                if let decoded = decodeDirectorMessages(obj) {
                    piMessages = decoded
                }
                if let patches = obj["patches"] as? [[String: Any]] {
                    for patch in patches {
                        applyDirectorPatch(patch)
                    }
                }
                await loadBatches()
                if obj["job_edit"] == nil {
                    watchDirectorActivity()
                }
            } catch {
                await loadPiHistory()
                showNotice(error.localizedDescription, isError: true)
            }
        }
    }

    func cancelDirectorCard(_ cardId: String) {
        Task {
            do {
                let obj = try await directorRequest(method: "POST", path: "/v1/cancel", body: ["card_id": cardId])
                if let decoded = decodeDirectorMessages(obj) {
                    piMessages = decoded
                }
            } catch {
                showNotice(error.localizedDescription, isError: true)
            }
        }
    }

    private func watchDirectorActivity() {
        directorPollTask?.cancel()
        directorPollTask = Task { [weak self] in
            guard let self else { return }
            for _ in 0..<90 {
                if Task.isCancelled { return }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                await self.loadPiHistory()
                await self.loadBatches()
                let latest = self.piMessages.last { $0.kind == "status" }?.text ?? ""
                if latest.contains("：done") || latest.contains("：failed") || latest.contains("：planned")
                    || latest.contains("已完成") || latest.contains("没有执行") {
                    return
                }
            }
        }
    }

    private func applyDirectorPatch(_ patch: [String: Any]) {
        let target = patch["target"] as? String ?? ""
        if target == "job" {
            if let rawBatch = patch["batch"],
               !(rawBatch is NSNull),
               let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
               let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData) {
                upsertBatch(decoded)
                if currentBatch?.id == decoded.id {
                    currentBatch = decoded
                }
            } else {
                Task { await loadBatches() }
            }
            let report = (patch["report"] as? String) ?? "导演台修改已同步到工作区"
            showNotice(report, isError: false)
            return
        }
        if target == "copy" || target == "left" {
            if let model = patch["model_id"] as? String {
                let norm = model.trimmingCharacters(in: .whitespacesAndNewlines)
                if let matched = llmModels.first(where: {
                    $0.id == norm || $0.id == "agy:\(norm)" || $0.id.replacingOccurrences(of: "agy:", with: "") == norm
                }) {
                    selectedLLMModel = matched.id
                    syncReasoningEffortForSelectedLLM()
                }
            }
            if let effort = patch["reasoning_effort"] as? String {
                let low = effort.lowercased()
                if currentLLMModelSpec.efforts.contains(low) || LLMModelSpec.allCodexEfforts.contains(low) {
                    reasoningEffort = low
                }
            }
        }
        if target == "director" {
            if let model = patch["model_id"] as? String,
               llmModels.contains(where: { $0.id == model }) {
                directorLLMModel = model
                syncDirectorReasoningEffort()
            }
            if let effort = patch["reasoning_effort"] as? String {
                let low = effort.lowercased()
                if directorLLMModelSpec.efforts.contains(low) || LLMModelSpec.allCodexEfforts.contains(low) {
                    directorReasoningEffort = low
                }
            }
            Task { await pushDirectorSelectionToPi() }
        }
        if let fields = patch["fields"] as? [String: Any] {
            if let regions = fields["regions"] as? [String], !regions.isEmpty {
                selectedRegions = Set(regions)
            }
            if let mode = fields["wardrobe_mode"] as? String {
                setWardrobeMode(mode.lowercased() == "random" ? .random : .sequential)
            }
            let mode = (fields["skeleton_mode"] as? String).flatMap(SkeletonMode.init(rawValue:))
            let index = fields["skeleton_start_index"] as? Int
            if mode != nil || index != nil {
                saveSkeletonSettings(mode: mode, startIndex: index)
            }
            if let brief = fields["brand_brief"] as? String {
                brandBrief = brief
            }
        }
        let report = (patch["report"] as? String) ?? "已按你的要求改了设置"
        showNotice(report, isError: false)
        persistSeparatedModelSelections()
    }

    func upsertBatch(_ batch: BatchRecord) {
        if let idx = batches.firstIndex(where: { $0.id == batch.id }) {
            if batches[idx] == batch { return }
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

    func showOrExportCleanMaster(runId: String, jobId: String, allowExport: Bool) async {
        let key = "\(runId)/\(jobId)"
        guard !exportingCleanMasters.contains(key),
              let batch = batches.first(where: { $0.id == runId }), batch.isScriptBatch,
              let job = batch.jobs.first(where: { $0.id == jobId }) else { return }
        let files = CleanMasterFiles(job: job)
        if files.isComplete {
            NSWorkspace.shared.activateFileViewerSelecting(files.masters)
            return
        }
        guard allowExport else {
            showNotice("已保存的底片有缺失。请点「另存 1080P」重新导出。", isError: true)
            return
        }
        guard job.status == "done", !batch.isActive else {
            showNotice("请等本批次视频生成完成后再另存 1080P。", isError: true)
            return
        }
        guard !files.sources.isEmpty, files.sources.count == files.sourceCount else {
            showNotice("本机原片缺失或无法读取，请恢复原片后再另存 1080P。", isError: true)
            return
        }
        exportingCleanMasters.insert(key)
        defer { exportingCleanMasters.remove(key) }
        do {
            let result = try await apiRequest(
                method: "POST", path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)/clean-master",
                body: [:], timeout: 900
            )
            try applyJobResponse(result, runId: runId, jobId: jobId)
            guard let paths = result["paths"] as? [String], !paths.isEmpty else {
                throw URLError(.cannotParseResponse)
            }
            let saved = CleanMasterFiles.existing(paths)
            guard saved.count == paths.count, saved.count >= files.sourceCount,
                  Set(saved).isDisjoint(with: files.sources) else {
                showNotice("未找到完整的 1080P 底片，请检查输出目录后重试。", isError: true)
                return
            }
            NSWorkspace.shared.activateFileViewerSelecting(saved)
            showNotice(result["cached"] as? Bool == true ? "已定位现有 1080P 底片。" : "已另存 1080P 无字幕底片，原片和独立字幕不变。", isError: false)
        } catch {
            showNotice("另存 1080P 失败，\(error.localizedDescription)", isError: true)
        }
    }

    func repairDelivery(runId: String, job: BatchJob) async {
        let key = "\(runId)/\(job.id)"
        guard job.canRepairDelivery, let source = job.outputPath,
              let batch = batches.first(where: { $0.id == runId }), batch.isScriptBatch else { return }
        guard !batch.isActive, !isPostEditing else {
            showNotice("请等当前批次或剪辑完成后再补齐。", isError: true)
            return
        }
        guard repairingDeliveryJobIds.insert(key).inserted else { return }
        defer { repairingDeliveryJobIds.remove(key) }
        do {
            let result = try await apiRequest(
                method: "POST", path: "/api/v1/studio/batches/\(runId)/jobs/\(job.id)/repair-delivery",
                body: ["expected_output_path": source], timeout: 900
            )
            try applyJobResponse(result, runId: runId, jobId: job.id)
            let complete = result["complete"] as? Bool == true
            showNotice(complete ? "已补齐原片、字幕成片、两份 SRT 和发布文案。" : "仍有文件缺失，请查看任务提示。", isError: !complete)
        } catch {
            showNotice("补齐交付文件失败，\(error.localizedDescription)", isError: true)
        }
    }

    func reviewJobVideo(runId: String, jobId: String, force: Bool = true, videoPath: String? = nil) async {
        let key = "\(runId)/\(jobId)"
        guard !reviewingVideoJobIds.contains(key),
              let batch = batches.first(where: { $0.id == runId }), !batch.isRunway,
              let job = batch.jobs.first(where: { $0.id == jobId }) else { return }
        guard let candidate = videoPath ?? job.reviewVideoPath, job.reviewVideoPaths.contains(candidate) else {
            showNotice("该任务暂无本地成片文件，无法审片。", isError: true)
            return
        }
        reviewingVideoJobIds.insert(key)
        defer { reviewingVideoJobIds.remove(key) }
        do {
            var body: [String: Any] = ["video_path": candidate, "force": force,
                                       "reviewer_model": StudioAppSettings.reviewModel,
                                       "reasoning_effort": StudioAppSettings.reviewEffort]
            body["expected_output_path"] = job.outputPath
            let result = try await apiRequest(
                method: "POST",
                path: "/api/v1/studio/batches/\(runId)/jobs/\(jobId)/review-video",
                body: body,
                timeout: 660
            )
            // A late response must never roll back a newly saved cut or a sibling job.
            guard let i = batches.firstIndex(where: { $0.id == runId }),
                  let j = batches[i].jobs.firstIndex(where: { $0.id == jobId }),
                  batches[i].jobs[j].outputPath == job.outputPath,
                  batches[i].jobs[j].reviewVideoPaths.contains(candidate) else {
                showNotice("任务视频已更新，已忽略旧版本的审片结果。", isError: true)
                return
            }
            guard result["ok"] as? Bool == true, let raw = result["review"] as? [String: Any],
                  (result["batch"] as? [String: Any])?["id"] as? String == runId else {
                throw URLError(.badServerResponse)
            }
            let report = try JSONDecoder().decode(VideoReviewReport.self, from: JSONSerialization.data(withJSONObject: raw))
            guard report.videoPath == candidate else { throw URLError(.badServerResponse) }
            batches[i].jobs[j].videoReview = report
            if currentBatch?.id == runId,
               let n = currentBatch?.jobs.firstIndex(where: { $0.id == jobId }),
               currentBatch?.jobs[n].outputPath == job.outputPath,
               currentBatch?.jobs[n].reviewVideoPaths.contains(candidate) == true {
                currentBatch?.jobs[n].videoReview = report
            }
            if let rev = result["review"] as? [String: Any] {
                let verdict = (rev["verdict"] as? String) ?? ""
                let label = verdict == "pass" ? "通过" : (verdict == "fail" ? "未通过" : "待修")
                let total = (rev["overall_score"] as? Int) ?? 0
                let vis = (rev["visual_score"] as? Int) ?? total
                let aud = (rev["audio_score"] as? Int) ?? total
                let sub = (rev["subtitle_score"] as? Int) ?? total
                showNotice("\(StudioAppSettings.reviewLabel) 审片\(label) \(total)分（画面\(vis) · 音频检测\(aud) · 字幕\(sub)）", isError: verdict == "fail")
            } else {
                showNotice("AI 审片完成。", isError: false)
            }
        } catch {
            showNotice("审片失败：\(error.localizedDescription)", isError: true)
        }
    }

    func subtitleDownload(runId: String, job: BatchJob, editing: Bool) async throws -> [String: Any] {
        var body: [String: Any]?
        if editing {
            body = [
                "subtitle_text": postSubtitleText,
                "english_subtitle_text": postSubtitleEnglishText,
                "zh_script": job.usesTraditionalSubtitles ? "zh_hant" : postSubtitleZhScript,
                "bilingual": postSubtitleBilingual,
                "font_size": postSubtitleFontSize, "en_font_size": postSubtitleEnFontSize,
                "zh_y_pos": postSubtitleZhY, "en_y_pos": postSubtitleEnY
            ]
        }
        return try await apiRequest(
            method: editing ? "POST" : "GET",
            path: "/api/v1/studio/batches/\(runId)/jobs/\(job.id)/subtitles",
            body: body, timeout: 30
        )
    }

    func resolveCompanionSubtitlePaths(for videoPath: String?, job: BatchJob? = nil) -> (zh: String?, en: String?) {
        let fm = FileManager.default
        var zhPath: String? = nil
        var enPath: String? = nil

        if let jzh = job?.subtitleZhPath, !jzh.isEmpty, fm.fileExists(atPath: jzh) {
            zhPath = jzh
        }
        if let jen = job?.subtitleEnPath, !jen.isEmpty, fm.fileExists(atPath: jen) {
            enPath = jen
        }
        if let vp = videoPath, !vp.isEmpty {
            let vURL = URL(fileURLWithPath: vp)
            let dir = vURL.deletingLastPathComponent()
            let stem = DeliveryFiles.companionStem(vURL)
            if zhPath == nil {
                let cand = dir.appendingPathComponent("\(stem)_zh.srt").path
                if fm.fileExists(atPath: cand) { zhPath = cand }
            }
            if enPath == nil {
                let cand = dir.appendingPathComponent("\(stem)_en.srt").path
                if fm.fileExists(atPath: cand) { enPath = cand }
            }
        }
        return (zhPath, enPath)
    }

    static func extractPlainLinesFromSrt(path: String) -> String? {
        guard let raw = try? String(contentsOfFile: path, encoding: .utf8) else { return nil }
        let blocks = raw.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n\n")
        var lines: [String] = []
        for block in blocks {
            let parts = block
                .split(whereSeparator: \.isNewline)
                .map { String($0).trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }
            guard parts.count >= 3, parts[1].contains("-->") else { continue }
            lines.append(parts.dropFirst(2).joined(separator: " "))
        }
        return lines.isEmpty ? nil : lines.joined(separator: "\n")
    }

    func revealInFinder(path: String) {
        if path.hasSuffix("_成片_中英字幕.mp4"),
           let movie = DeliveryFiles.existing(URL(fileURLWithPath: path)) {
            NSWorkspace.shared.activateFileViewerSelecting([movie])
            return
        }
        let fm = FileManager.default
        let matchedJob = batches
            .flatMap(\.jobs)
            .first(where: { $0.outputPath == path || $0.scoredVideoPath == path || ($0.outputPaths?.contains(path) == true) })
        let saved = matchedJob?.outputPath == path && matchedJob?.originalOutputPath == nil
            ? matchedJob?.savedMoviePath : nil
        if let movie = DeliveryFiles(videoPath: path, savedMoviePath: saved)?.bilingualMovie {
            NSWorkspace.shared.activateFileViewerSelecting([movie])
            return
        }
        let pair = resolveCompanionSubtitlePaths(for: path, job: matchedJob?.outputPath == path ? matchedJob : nil)
        var urls: [URL] = []
        var seen: Set<String> = []
        for candidate in [path, pair.zh, pair.en, SocialPostFile.url(for: path)?.path].compactMap({ $0 }) where !candidate.isEmpty {
            let std = URL(fileURLWithPath: candidate).standardizedFileURL
            if fm.fileExists(atPath: std.path), !seen.contains(std.path) {
                seen.insert(std.path)
                urls.append(std)
            }
        }
        if urls.isEmpty {
            urls = [URL(fileURLWithPath: path)]
        }
        NSWorkspace.shared.activateFileViewerSelecting(urls)
    }

    func openColorFix(videoPath: String = "", runId: String = "", jobId: String = "", expectedOutputPath: String = "") {
        let source = videoPath.hasSuffix("_成片_中英字幕.mp4")
            ? batches.lazy.flatMap(\.jobs).compactMap { $0.editingSource(forPreview: videoPath) }.first
            : nil
        colorFixInitialVideoPath = source ?? videoPath
        colorFixRunId = runId
        colorFixJobId = jobId
        colorFixExpectedOutputPath = expectedOutputPath.isEmpty ? colorFixInitialVideoPath : expectedOutputPath
        showColorFixPlugin = true
    }

    func applyExternalBatchUpdate(_ rawBatch: Any, updatedOutputPath: String) {
        guard let bData = try? JSONSerialization.data(withJSONObject: rawBatch),
              let decoded = try? JSONDecoder().decode(BatchRecord.self, from: bData)
        else { return }
        upsertBatch(decoded)
        if currentBatch?.id == decoded.id { currentBatch = decoded }
        if !updatedOutputPath.isEmpty {
            previewVideoPath = updatedOutputPath
        }
        showNotice("局部改色完成，已更新任务成片", isError: false)
    }

    func showNotice(_ text: String, isError: Bool) {
        bannerNotice = text
        bannerIsError = isError
    }
}
