import Foundation

enum ReferenceSlot: String, CaseIterable, Identifiable, Codable {
    case protagonist
    case storefront
    case lobby
    case referenceAudio = "reference_audio"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .protagonist: return "主人公 · 花花"
        case .storefront: return "门头"
        case .lobby: return "大厅"
        case .referenceAudio: return "参考音频"
        }
    }

    var subtitle: String {
        switch self {
        case .protagonist: return "图1 · 锁定花花五官服装吊坠"
        case .storefront: return "图2 · 锁定拾花集旗舰大楼门头"
        case .lobby: return "图3 · 锁定展厅参考图"
        case .referenceAudio: return "音频1 · 锁定花花干声（2–30s）"
        }
    }

    var isAudio: Bool { self == .referenceAudio }
    var supportsBackups: Bool { self != .protagonist }

    var sfSymbol: String {
        switch self {
        case .protagonist: return "person.crop.rectangle.fill"
        case .storefront: return "storefront.fill"
        case .lobby: return "building.2.fill"
        case .referenceAudio: return "waveform.circle.fill"
        }
    }
}

struct LockedReference: Codable, Equatable {
    var path: String
    var filename: String
    var durationSec: Double?
    var warning: String?
}

struct ReferenceBackup: Identifiable, Equatable {
    let url: URL
    var id: String { url.path }
    var filename: String { url.lastPathComponent }
}

enum WardrobeMode: String, CaseIterable, Codable, Identifiable {
    case sequential
    case random

    var id: String { rawValue }

    var title: String {
        switch self {
        case .sequential: return "顺序轮换"
        case .random: return "随机穿搭"
        }
    }

    var shortLabel: String {
        switch self {
        case .sequential: return "顺序"
        case .random: return "随机"
        }
    }
}

enum SkeletonMode: String, CaseIterable, Codable, Identifiable {
    case random, sequential

    var id: String { rawValue }
    var title: String { self == .random ? "随机抽签" : "顺序轮换" }
}

struct NarrativeSkeleton: Identifiable, Codable, Equatable, Hashable {
    struct GuestLogic: Codable, Equatable, Hashable {
        var motive = ""
        var tension = ""
        var evidence = ""
        var emotionArc = ""
    }

    struct PivotLogic: Codable, Equatable, Hashable {
        var turningReason = ""
        var preferredDevices = ["anchor"]
    }

    struct SpokespersonLogic: Codable, Equatable, Hashable {
        var promise = ""
        var preferredTrustLevers = ["每件都有权威鉴定证书"]
        var ctaIntent = ["brochure"]
    }

    struct MarketFit: Codable, Equatable, Hashable {
        var avoid: [String]? = []
        var note: String?
        var noLocalShowroomAdapt: String?
        var poolNotes: [String: String]?
    }

    struct Params: Codable, Equatable, Hashable {
        var focusCategory: [String]?
    }

    struct CopyBlueprint: Codable, Equatable, Hashable {
        var slot_1 = ""
        var slot_2 = ""
        var slot_3 = ""
        var slot_4 = ""

        enum CodingKeys: String, CodingKey {
            case slot_1, slot_2, slot_3, slot_4
            case slot_hook, slot_turn, slot_proof, slot_cta
        }

        init(slot_1: String = "", slot_2: String = "", slot_3: String = "", slot_4: String = "") {
            self.slot_1 = slot_1
            self.slot_2 = slot_2
            self.slot_3 = slot_3
            self.slot_4 = slot_4
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            slot_1 = (try? c.decodeIfPresent(String.self, forKey: .slot_1)) ?? (try? c.decodeIfPresent(String.self, forKey: .slot_hook)) ?? ""
            slot_2 = (try? c.decodeIfPresent(String.self, forKey: .slot_2)) ?? (try? c.decodeIfPresent(String.self, forKey: .slot_turn)) ?? ""
            slot_3 = (try? c.decodeIfPresent(String.self, forKey: .slot_3)) ?? (try? c.decodeIfPresent(String.self, forKey: .slot_proof)) ?? ""
            slot_4 = (try? c.decodeIfPresent(String.self, forKey: .slot_4)) ?? (try? c.decodeIfPresent(String.self, forKey: .slot_cta)) ?? ""
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(slot_1, forKey: .slot_1)
            try c.encode(slot_2, forKey: .slot_2)
            try c.encode(slot_3, forKey: .slot_3)
            try c.encode(slot_4, forKey: .slot_4)
        }
    }

    struct VisualBlueprint: Codable, Equatable, Hashable {
        var openingShot = ""
        var shotFormula = ""
        var productFocus = ""
    }

    let id: String
    var name = ""
    var shortTag = ""
    var themeId: String? = "showroom"
    var subThemeId: String? = "showroom.host"
    var roleMode: String? = "host"
    var dialogueMode: String? = "single"
    var targetDuration: [Int]? = nil
    var family = "A"
    var enabled = true
    var mechanism = ""
    var copyBlueprint: CopyBlueprint? = nil
    var visualBlueprint: VisualBlueprint? = nil
    var guestLogic = GuestLogic()
    var pivotLogic = PivotLogic()
    var spokespersonLogic = SpokespersonLogic()
    var generatorQuestions: [String] = []
    var antiPatterns: [String]?
    var brandRevealPolicy = "either"
    var allowSuperCodename = false
    var marketFit: MarketFit? = MarketFit()
    var params: Params?
    var referenceOriginals: [String]?
    var visualSplit: [String: String]?
    var structure: String?

    var isCustom: Bool { (Int(id.dropFirst()) ?? 0) >= 27 }
    var chipTitle: String { "\(family)·\(id) \(shortTag)" }
}

struct BlueprintSlotDef: Identifiable, Codable, Equatable, Hashable {
    var key: String
    var label: String
    var id: String { key }
}

struct ContentTheme: Identifiable, Codable, Equatable, Hashable {
    let id: String
    var name: String
    var description: String = ""
    var blueprintSlots: [BlueprintSlotDef]? = nil
}

struct ContentSubTheme: Identifiable, Codable, Equatable, Hashable {
    let id: String
    var themeId: String
    var name: String
    var roleMode: String = "any"
    var description: String = ""
}

struct SkeletonLibrarySettings: Codable {
    var mode: SkeletonMode
    var nextSequentialIndex: Int
    var skeletons: [NarrativeSkeleton]
    var nextCustomSkeletonNumber: Int?
    var themes: [ContentTheme]? = nil
    var subThemes: [ContentSubTheme]? = nil
}

struct WardrobeOutfit: Identifiable, Codable, Equatable, Hashable {
    let id: String
    var name: String
    var path: String
    var filename: String
    var occasion: String? = nil
    var sourceGarmentPath: String? = nil
    var sourceDesc: String? = nil
    var generatedByModel: String? = nil
    var recipe: WardrobeRecipe? = nil
}

enum WardrobeAssetCategory: String, CaseIterable, Codable, Identifiable {
    case characters, garments, hairstyles, jewelry, watches, shoes

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .characters: "角色图"
        case .garments: "服装"
        case .hairstyles: "发型"
        case .jewelry: "首饰"
        case .watches: "手表"
        case .shoes: "鞋子"
        }
    }

    var systemImage: String {
        switch self {
        case .characters: "person.crop.rectangle.stack"
        case .garments: "tshirt"
        case .hairstyles: "comb"
        case .jewelry: "sparkles"
        case .watches: "applewatch"
        case .shoes: "shoe"
        }
    }

    static var itemCategories: [Self] { allCases.filter { $0 != .characters } }
}

struct WardrobeCatalogItem: Identifiable, Codable, Equatable, Hashable {
    let id: String
    let category: WardrobeAssetCategory
    let name: String
    let path: String
    let absPath: String
    let filename: String
    let group: String
    let tags: [String]
    let note: String
    let source: String
    let createdAt: String
}

struct WardrobeRecipe: Codable, Equatable, Hashable {
    var garmentId: String? = nil
    var hairstyleId: String? = nil
    var jewelryIds: [String]? = nil
    var watchId: String? = nil
    var shoeId: String? = nil

    enum CodingKeys: String, CodingKey {
        case garmentId = "garment_id"
        case hairstyleId = "hairstyle_id"
        case jewelryIds = "jewelry_ids"
        case watchId = "watch_id"
        case shoeId = "shoe_id"
    }

    var assetIDs: [String] {
        [garmentId, hairstyleId].compactMap { $0 } + (jewelryIds ?? []) + [watchId, shoeId].compactMap { $0 }
    }
}

struct WardrobeQuality: Decodable, Equatable {
    static let minimumUsableScore = 60
    static let recommendationThreshold = 80

    let faceRestoration: Int?
    let outfitFit: Int?
    let note: String?
    let imageSignature: String

    var minimum: Int? {
        [faceRestoration, outfitFit].compactMap { $0 }.filter { (0...100).contains($0) }.min()
    }

    var isBlocked: Bool { minimum.map { $0 < Self.minimumUsableScore } ?? false }
    var isComplete: Bool { faceRestoration != nil && outfitFit != nil }
    var isRecommended: Bool { isComplete && (minimum ?? 0) >= Self.recommendationThreshold }
    var offersRegeneration: Bool { minimum.map { $0 <= Self.recommendationThreshold } ?? false }

    var status: String {
        if isBlocked { return "禁用 · 需重新生成" }
        if !isComplete { return "待评分" }
        return isRecommended ? "正常推荐" : "减少推荐"
    }
}

struct GarmentDraftItem: Identifiable, Equatable {
    let id: String
    var name: String
    var garmentPath: String
    var filename: String
    var note: String = ""
    var enabled: Bool = true
    var sourceImagePath: String? = nil
    var sourceGroupId: String? = nil
    var sourceName: String = ""
    var detectedLayout: String = "1x1"
}

struct WardrobeStorage: Codable {
    var mode: WardrobeMode
    var nextSequentialIndex: Int
    var basePortraitPath: String?
    var outfits: [WardrobeOutfit]
}

struct ImageModelSpec: Identifiable, Codable, Hashable {
    let id: String
    let key: String
    let name: String
    let label: String
    let qualities: [String]
    let defaultQuality: String
    let ratios: [String]
    let counts: [Int]

    enum CodingKeys: String, CodingKey {
        case id, key, name, label, qualities, ratios, counts
        case defaultQuality = "default_quality"
    }

    init(
        id: String,
        key: String,
        name: String,
        label: String,
        qualities: [String],
        defaultQuality: String,
        ratios: [String],
        counts: [Int]
    ) {
        self.id = id
        self.key = key
        self.name = name
        self.label = label
        self.qualities = qualities
        self.defaultQuality = defaultQuality
        self.ratios = ratios
        self.counts = counts
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        label = try c.decode(String.self, forKey: .label)
        qualities = (try? c.decode([String].self, forKey: .qualities)) ?? ["2K"]
        defaultQuality = (try? c.decode(String.self, forKey: .defaultQuality)) ?? qualities.first ?? "2K"
        ratios = (try? c.decode([String].self, forKey: .ratios)) ?? ["9:16", "3:4", "1:1"]
        counts = (try? c.decode([Int].self, forKey: .counts)) ?? [1, 2, 4]
    }

    static let defaults: [ImageModelSpec] = [
        ImageModelSpec(
            id: "general_pro",
            key: "nebula-ultra",
            name: "General image Pro",
            label: "General image Pro（人脸锁定最强 · 局部换装推荐）",
            qualities: ["1K", "2K", "4K"],
            defaultQuality: "2K",
            ratios: ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "auto"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "seedream_5_0_pro",
            key: "doubao-seedream-5-0-pro",
            name: "Seedream 5.0 Pro",
            label: "Seedream 5.0 Pro（精准局部编辑 · 高保真脸型）",
            qualities: ["1K", "2K"],
            defaultQuality: "2K",
            ratios: ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "21:9"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "seedream_5_5",
            key: "doubao-seedream-5-5",
            name: "Seedream 5.5",
            label: "Seedream 5.5（质感换装 · 需防轻微美颜漂移）",
            qualities: ["1.5K", "2K", "3K"],
            defaultQuality: "2K",
            ratios: ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "21:9"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "general_v2_1",
            key: "nebula-2.1",
            name: "General image V2.1",
            label: "General image V2.1（多图参考一致）",
            qualities: ["1K", "2K", "4K"],
            defaultQuality: "2K",
            ratios: ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "auto"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "seedream_4_6",
            key: "jimeng-4.6",
            name: "Seedream 4.6",
            label: "Seedream 4.6（人像一致性优化）",
            qualities: ["2K", "4K"],
            defaultQuality: "2K",
            ratios: ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "genesis_f3",
            key: "flux-3-image",
            name: "Genesis F.3",
            label: "Genesis F.3（角色稳定一致）",
            qualities: ["1k", "2k", "4k"],
            defaultQuality: "2k",
            ratios: ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "kling_image_4_0",
            key: "kling-image-4.0",
            name: "Kling Image 4.0",
            label: "Kling Image 4.0（写实细腻质感）",
            qualities: ["2k", "4k"],
            defaultQuality: "2k",
            ratios: ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "auto"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "minimax_h3_image",
            key: "minimax-h3-image",
            name: "MiniMax H3 Image",
            label: "MiniMax H3 Image（多图参考编辑）",
            qualities: ["1K", "2K", "4K"],
            defaultQuality: "2K",
            ratios: ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "21:9"],
            counts: [1, 2, 4]
        ),
        ImageModelSpec(
            id: "lib_image_2_6_pro",
            key: "lib-image-2.6-s",
            name: "Lib Image 2.6 Pro",
            label: "Lib Image 2.6 Pro（精细细节还原）",
            qualities: ["1K", "2K", "4K"],
            defaultQuality: "2K",
            ratios: ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "auto"],
            counts: [1, 2, 4]
        )
    ]
}

struct MasterTemplateSummary: Identifiable, Codable, Hashable {
    let id: String
    let series: String
    let title: String
    let duration: Int
    let refMode: Int
    let hook: String

    enum CodingKeys: String, CodingKey {
        case id, series, title, duration, hook
        case refMode = "ref_mode"
    }
}

struct LLMModelSpec: Identifiable, Codable, Hashable {
    let id: String
    let provider: String
    let name: String
    let efforts: [String]
    let defaultEffort: String

    var displayName: String {
        provider == "agy" ? name.replacingOccurrences(of: "AG 反重力", with: "anti-gravity") : name
    }

    enum CodingKeys: String, CodingKey {
        case id, provider, name, efforts
        case defaultEffort = "default_effort"
    }

    static let allCodexEfforts: [String] = ["low", "medium", "high", "xhigh", "max", "ultra"]
    static let agyGeminiXHighEfforts: [String] = ["low", "medium", "high", "xhigh"]
    static let agyHighEfforts: [String] = ["low", "medium", "high"]

    static let copyDefault = LLMModelSpec(
        id: "agy:gemini-4-neon", provider: "agy", name: "AG 反重力 · Gemini 4 Neon（推荐）",
        efforts: agyGeminiXHighEfforts, defaultEffort: "high"
    )

    static let defaults: [LLMModelSpec] = [
        LLMModelSpec(id: "gpt-6.3-astra", provider: "codex", name: "GPT-6.3 Astra (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-6.2-sol", provider: "codex", name: "GPT-6.2-Sol (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-6.2-astra", provider: "codex", name: "GPT-6.2-Astra (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-6.1-terra", provider: "codex", name: "GPT-6.1 Terra (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-6.1-sol", provider: "codex", name: "GPT-6.1-Sol (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-6-sol", provider: "codex", name: "GPT-6-Sol (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "gpt-5.6-sol", provider: "codex", name: "GPT-5.6-Sol (Codex)", efforts: allCodexEfforts, defaultEffort: "high"),
        copyDefault,
        LLMModelSpec(id: "agy:gemini-helium", provider: "agy", name: "AG 反重力 · Gemini Helium（快速）", efforts: agyGeminiXHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "agy:claude-opus-5-5", provider: "agy", name: "AG 反重力 · Claude Opus 5.5（活人口播强）", efforts: agyHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "agy:claude-sonnet-5-5", provider: "agy", name: "AG 反重力 · Claude Sonnet 5.5（快写）", efforts: agyHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "agy:gemini-4-hydrogen", provider: "agy", name: "AG 反重力 · Gemini 4 Hydrogen", efforts: agyGeminiXHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "agy:gemini-4-carbon", provider: "agy", name: "AG 反重力 · Gemini 4 Carbon", efforts: agyHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "agy:gemini-pro-orchestrator-neon", provider: "agy", name: "AG 反重力 · Orchestrator Neon", efforts: [], defaultEffort: "high"),
        LLMModelSpec(id: "grok:grok-4.7", provider: "grok_build", name: "Grok 4.7 (Grok Build)", efforts: agyGeminiXHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "grok:grok-4.6", provider: "grok_build", name: "Grok 4.6 (Grok Build)", efforts: agyGeminiXHighEfforts, defaultEffort: "high"),
        LLMModelSpec(id: "grok:grok-4.5", provider: "grok_build", name: "Grok 4.5 (Grok Build)", efforts: agyGeminiXHighEfforts, defaultEffort: "high")
    ]
}

struct RegionSceneIndex: Decodable {
    struct Pack: Decodable {
        let scenes: [String: [String]]
    }

    let regions: [String: Pack]
}

struct RegionOption: Identifiable, Codable, Hashable {
    let id: String
    let name: String
    let flag: String
    let scriptType: String
    let currency: String
    let toneGuide: String
    let localCues: String
    let defaultSelected: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, flag, currency
        case scriptType = "script_type"
        case toneGuide = "tone_guide"
        case localCues = "local_cues"
        case defaultSelected = "default_selected"
    }

    static let fallbackPresets: [RegionOption] = [
        RegionOption(id: "tw", name: "台湾", flag: "🏮", scriptType: "繁體中文", currency: "新台币", toneGuide: "台湾亲切自然国语，繁体字幕", localCues: "台北101/骑楼 · 三百坪展厅", defaultSelected: false),
        RegionOption(id: "sg", name: "新加坡", flag: "🇸🇬", scriptType: "简体中文", currency: "新币", toneGuide: "新加坡华语干脆真诚", localCues: "滨海湾/乌节路 · 源头直发", defaultSelected: false),
        RegionOption(id: "hk", name: "香港", flag: "🇭🇰", scriptType: "繁體中文", currency: "港币", toneGuide: "地道香港粤语（广东话）口播，繁体字幕", localCues: "维港/中环 · 几千呎源头直发", defaultSelected: false),
        RegionOption(id: "my", name: "马来西亚", flag: "🇲🇾", scriptType: "简体中文", currency: "马币", toneGuide: "大马华人热情接地气", localCues: "吉隆坡双峰塔/槟城 · 包清关", defaultSelected: false),
        RegionOption(id: "vn", name: "越南", flag: "🇻🇳", scriptType: "简体中文", currency: "美金锚点", toneGuide: "直击假货痛点强调真货", localCues: "胡志明市/河内 · 权威证书", defaultSelected: false),
        RegionOption(id: "th", name: "泰国", flag: "🇹🇭", scriptType: "简体中文", currency: "泰铢", toneGuide: "温和真诚重护身寓意", localCues: "曼谷暹罗/湄南河 · 观音佛公", defaultSelected: false),
        RegionOption(id: "ca", name: "加拿大", flag: "🇨🇦", scriptType: "简体中文", currency: "加币", toneGuide: "北美华人轻松真诚", localCues: "温哥华/多伦多 · 包邮包清关", defaultSelected: false),
        RegionOption(id: "au", name: "澳大利亚", flag: "🇦🇺", scriptType: "简体中文", currency: "澳币", toneGuide: "澳洲华人阳光随和", localCues: "悉尼歌剧院/墨尔本 · 直发", defaultSelected: false),
        RegionOption(id: "us", name: "美国", flag: "🇺🇸", scriptType: "简体中文", currency: "美金", toneGuide: "北美华人爽快种草", localCues: "纽约/洛杉矶/湾区 · 省三分之二", defaultSelected: false),
        RegionOption(id: "uk", name: "英国", flag: "🇬🇧", scriptType: "简体中文", currency: "英镑", toneGuide: "英伦华人从容格调", localCues: "伦敦/曼城 · 全英包清关", defaultSelected: false),
        RegionOption(id: "jp", name: "日本", flag: "🇯🇵", scriptType: "简体中文", currency: "日元", toneGuide: "在日华人精致细腻分享", localCues: "东京晴空塔/大阪 · 全日包清关", defaultSelected: false),
        RegionOption(id: "nz", name: "新西兰", flag: "🇳🇿", scriptType: "简体中文", currency: "纽币", toneGuide: "新西兰华人松弛真诚", localCues: "奥克兰/基督城 · 直发包清关", defaultSelected: false),
        RegionOption(id: "global", name: "全球华人", flag: "🌍", scriptType: "简体中文", currency: "专柜三分之一", toneGuide: "海外华人东方翡翠情结共鸣", localCues: "国际都市航拍 · 全球直发", defaultSelected: false)
    ]
}

struct StudioAppSettings: Codable, Equatable {
    static let reviewModel = "gpt-6.3-astra"
    static let reviewEffort = "max"
    static let reviewLabel = "GPT-6.3 Astra · Max"
    var creditUnitPriceCny: [String: Double]
    var libtvPackagePriceCny: Double
    var libtvPackageCredits: Double
    var modelCreditRates: [String: [String: Double]]
    var modelDiscounts: [String: Double]
    var defaultHostShareTenths: Int
    var autoExportSubtitles: Bool
    var autoVideoReview: Bool

    enum CodingKeys: String, CodingKey {
        case creditUnitPriceCny = "credit_unit_price_cny"
        case libtvPackagePriceCny = "libtv_package_price_cny"
        case libtvPackageCredits = "libtv_package_credits"
        case modelCreditRates = "model_credit_rates"
        case modelDiscounts = "model_discounts"
        case defaultHostShareTenths = "default_host_share_tenths"
        case autoExportSubtitles = "auto_export_subtitles"
        case autoVideoReview = "auto_video_review"
    }

    static let defaults = StudioAppSettings(
        creditUnitPriceCny: [
            "libtv": 0.008,
            "dreamina": 0.01,
            "flova": 0.05,
        ],
        libtvPackagePriceCny: 736,
        libtvPackageCredits: 92000,
        modelCreditRates: [
            LibTVPricing.seedance26: ["480p": 9, "720p": 18],
            "seedance_2_5_flash": ["480p": 12, "720p": 24],
            "magi_2": ["1080p": 35],
            "happywan": ["480p": 10, "720p": 20, "1080p": 35],
            "happywan_prime": ["480p": 8, "720p": 16, "1080p": 28],
            "seedance_2_5": ["480p": 20, "720p": 40, "1080p": 70, "4k": 120],
            "seedance_2_5_draft": ["480p": 6],
            "wan_3_0": ["480p": 5, "720p": 20, "1080p": 35],
        ],
        modelDiscounts: [:],
        defaultHostShareTenths: 5,
        autoExportSubtitles: true,
        autoVideoReview: false
    )

    init(
        creditUnitPriceCny: [String: Double] = StudioAppSettings.defaults.creditUnitPriceCny,
        libtvPackagePriceCny: Double = 736,
        libtvPackageCredits: Double = 92000,
        modelCreditRates: [String: [String: Double]] = StudioAppSettings.defaults.modelCreditRates,
        modelDiscounts: [String: Double] = StudioAppSettings.defaults.modelDiscounts,
        defaultHostShareTenths: Int = 5,
        autoExportSubtitles: Bool = true,
        autoVideoReview: Bool = false
    ) {
        self.creditUnitPriceCny = creditUnitPriceCny
        self.libtvPackagePriceCny = libtvPackagePriceCny
        self.libtvPackageCredits = libtvPackageCredits
        self.modelCreditRates = modelCreditRates
        self.modelDiscounts = modelDiscounts
        self.defaultHostShareTenths = defaultHostShareTenths
        self.autoExportSubtitles = autoExportSubtitles
        self.autoVideoReview = autoVideoReview
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        creditUnitPriceCny = (try? c.decode([String: Double].self, forKey: .creditUnitPriceCny)) ?? Self.defaults.creditUnitPriceCny
        libtvPackagePriceCny = (try? c.decode(Double.self, forKey: .libtvPackagePriceCny)) ?? 736
        libtvPackageCredits = (try? c.decode(Double.self, forKey: .libtvPackageCredits)) ?? 92000
        modelCreditRates = (try? c.decode([String: [String: Double]].self, forKey: .modelCreditRates)) ?? Self.defaults.modelCreditRates
        modelDiscounts = (try? c.decode([String: Double].self, forKey: .modelDiscounts)) ?? Self.defaults.modelDiscounts
        defaultHostShareTenths = (try? c.decode(Int.self, forKey: .defaultHostShareTenths)) ?? 5
        autoExportSubtitles = (try? c.decode(Bool.self, forKey: .autoExportSubtitles)) ?? true
        autoVideoReview = (try? c.decode(Bool.self, forKey: .autoVideoReview)) ?? false
    }
}

// Short-lived account offers are deliberately separate from persisted, user-edited rates.
struct LibTVPricing: Decodable {
    static let flash = "seedance_2_5_flash"
    static let seedance26 = "seedance_2_6_flash"

    static func estimate(
        pricing: Self?, modelId: String, resolution: String, rate: Double,
        duration: Int, count: Int, withoutReference: Bool, now: Int = Int(Date().timeIntervalSince1970)
    ) -> (credits: Double, discount: VideoDiscount) {
        let reference = withoutReference ? nil : pricing?.referenceOffer(
            modelId: modelId, resolution: resolution, now: now
        )
        let extra = reference?.billableReferenceDuration ?? 0
        let offer = extra > 0 ? reference : pricing?.offer(modelId: modelId, resolution: resolution, now: now)
        let discount = offer.map { VideoDiscount(offer: $0) } ?? .base
        return (discount.credits(rate: rate, duration: Double(duration) + extra, count: count), discount)
    }

    func isCurrent(at now: Int = Int(Date().timeIntervalSince1970)) -> Bool {
        status == "synced" && checkedAt <= now && now < expiresAt
    }

    struct Offer: Decodable {
        let discount: Double
        let startsAt: Int?
        let endsAt: Int
        let note: String?
        let baseCreditsPerSec: Double?
        let discountedCreditsPerSec: Double?
        let referenceSeconds: Int?
        let referenceDuration: Double?

        var label: String { (discount * 10).formatted(.number.precision(.fractionLength(0...3))) + " 折" }

        var excludesCLI: Bool {
            let text = (note ?? "").lowercased().filter { !$0.isWhitespace }
            return ["不适用cli", "不适用于cli", "cli不适用", "不支持cli", "cli暂不支持"].contains { text.contains($0) }
        }

        // The minimum identifies the asset. Billing uses the full clip, including any safety frame.
        var billableReferenceDuration: Double? {
            guard let minimum = referenceSeconds, minimum == 2 || minimum == 4 else { return nil }
            let actual = referenceDuration ?? Double(minimum)
            return actual.isFinite && actual >= Double(minimum) ? actual : nil
        }

        enum CodingKeys: String, CodingKey {
            case discount, note, startsAt = "starts_at", endsAt = "ends_at"
            case baseCreditsPerSec = "base_credits_per_sec"
            case discountedCreditsPerSec = "discounted_credits_per_sec"
            case referenceSeconds = "reference_seconds"
            case referenceDuration = "reference_duration"
        }
    }

    let status: String
    let message: String
    let membership: String
    let checkedAt: Int
    let expiresAt: Int
    let discounts: [String: [String: Offer]]
    let notices: [String: [String: String]]?
    let referenceOffers: [String: [String: Offer]]?
    let referencePromptPrefix: String?

    enum CodingKeys: String, CodingKey {
        case status, message, membership, discounts, notices
        case checkedAt = "checked_at", expiresAt = "expires_at"
        case referenceOffers = "reference_offers"
        case referencePromptPrefix = "reference_prompt_prefix"
    }

    func notice(modelId: String, resolution: String, now: Int = Int(Date().timeIntervalSince1970)) -> String? {
        let key = resolution.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard isCurrent(at: now), let text = notices?[modelId]?[key]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !text.isEmpty else { return nil }
        return text
    }

    func offer(modelId: String, resolution: String, now: Int = Int(Date().timeIntervalSince1970)) -> Offer? {
        let key = resolution.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return valid(discounts[modelId]?[key], now: now)
    }

    func referenceOffer(modelId: String, resolution: String, now: Int = Int(Date().timeIntervalSince1970)) -> Offer? {
        let key = resolution.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard let offer = valid(referenceOffers?[modelId]?[key], now: now),
              // Ignore undated quotes for the retired offer from older servers.
              !(modelId == Self.flash && offer.discount == 0.26 && offer.startsAt == nil),
              offer.discount < (self.offer(modelId: modelId, resolution: resolution, now: now)?.discount ?? 1),
              offer.billableReferenceDuration != nil else { return nil }
        return offer
    }

    private func valid(_ offer: Offer?, now: Int) -> Offer? {
        guard isCurrent(at: now), let offer, !offer.excludesCLI,
              (offer.startsAt ?? 0) <= now, now < offer.endsAt, offer.discount > 0, offer.discount < 1 else { return nil }
        return offer
    }

    // Compare each snapshot at its own sync time. A timer refresh alone isn't a price change.
    private func benefit(model: String, resolution: String) -> [String] {
        func describe(_ offer: Offer?) -> String {
            guard let offer else { return "" }
            let rates = [offer.discount, offer.baseCreditsPerSec ?? 0, offer.discountedCreditsPerSec ?? 0,
                         offer.billableReferenceDuration ?? 0].map { String($0) }.joined(separator: "/")
            return rates + "/" + String(offer.endsAt) + "/" + (offer.note ?? "")
        }
        return [describe(offer(modelId: model, resolution: resolution, now: checkedAt)),
                describe(referenceOffer(modelId: model, resolution: resolution, now: checkedAt)),
                notice(modelId: model, resolution: resolution, now: checkedAt) ?? ""]
    }

    func changedModels(since previous: Self, models: [VideoModelSpec]) -> [String] {
        models.filter { spec in
            spec.platform == "libtv" && spec.resolutions.contains { resolution in
                benefit(model: spec.id, resolution: resolution) != previous.benefit(model: spec.id, resolution: resolution)
            }
        }.map(\.name)
    }

    var syncLabel: String {
        let time = Date(timeIntervalSince1970: Double(checkedAt)).formatted(date: .omitted, time: .shortened)
        switch status {
        case "synced":
            return Date().timeIntervalSince1970 < Double(expiresAt) ? "\(time) 已同步" : "折扣已过期"
        case "inactive": return "\(time) 暂无可用权益"
        case "disabled": return "自动同步已关闭"
        default: return "\(time) 同步失败"
        }
    }
}

struct VideoDiscount {
    static let base = VideoDiscount(factor: 1, automatic: false)
    let factor: Double
    let automatic: Bool
    let baseRate: Double?
    let discountedRate: Double?

    init(factor: Double, automatic: Bool) {
        self.factor = factor
        self.automatic = automatic
        self.baseRate = nil
        self.discountedRate = nil
    }

    init(offer: LibTVPricing.Offer, beforeDiscount: Bool = false) {
        let net = offer.discountedCreditsPerSec.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        let base = offer.baseCreditsPerSec.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        factor = beforeDiscount ? 1 : offer.discount
        automatic = !beforeDiscount || net != nil || base != nil
        baseRate = base
        discountedRate = beforeDiscount ? (base ?? net.map { $0 / offer.discount }) : net
    }

    var basis: String {
        if let baseRate, discountedRate == nil || factor == 1 {
            return String(format: "LibTV 画布基础价每秒 %g 积分", baseRate)
        }
        if let discountedRate {
            return String(format: factor == 1 ? "按活动折扣反算每秒 %g 积分" : "官方表折后每秒 %g 积分", discountedRate)
        }
        return automatic ? "按本地基础费率与官方折扣预估" : "按本地基础费率预估"
    }

    var label: String {
        let value = (factor * 10).formatted(.number.precision(.fractionLength(0...3)))
        if factor >= 1 { return "无可用优惠" }
        return (automatic ? "自动 " : "手动 ") + "\(value)折"
    }

    func credits(rate: Double, duration: Double, count: Int) -> Double {
        if automatic {
            // LibTV rounds each output before multiplication, including exact half-point ties.
            let net = discountedRate.map { Decimal($0) } ?? Decimal(baseRate ?? rate) * Decimal(factor)
            var raw = net * Decimal(max(1, duration))
            var rounded = Decimal.zero
            NSDecimalRound(&rounded, &raw, 0, .plain)
            return NSDecimalNumber(decimal: rounded).doubleValue * Double(max(1, count))
        }
        return (rate * max(1, duration) * Double(max(1, count)) * factor * 10).rounded() / 10.0
    }
}

struct LibTVReferenceVideo: Codable, Equatable {
    let duration: Double

    static func durationText(_ seconds: Double) -> String {
        seconds.formatted(.number.precision(.fractionLength(0...2))) + " 秒"
    }

    static func description(seconds: Double, ratio: String) -> String {
        let orientation = ratio == "9:16" ? "竖版" : "横版"
        return "\(durationText(seconds))\(orientation)灰片"
    }
}

struct VideoModelSpec: Identifiable, Codable, Hashable {
    let id: String
    let platform: String
    let platformLabel: String
    let tier: String?
    let key: String
    let name: String
    let label: String
    let resolutions: [String]
    let defaultResolution: String
    let minDuration: Int
    let maxDuration: Int
    let ratios: [String]
    let counts: [Int]
    let supportsSoundToggle: Bool
    let supportsPortraitCheck: Bool
    let creditsPerSec: [String: Double]?

    enum CodingKeys: String, CodingKey {
        case id, platform, tier, key, name, label, resolutions, ratios, counts
        case platformLabel = "platform_label"
        case defaultResolution = "default_resolution"
        case minDuration = "min_duration"
        case maxDuration = "max_duration"
        case supportsSoundToggle = "supports_sound_toggle"
        case supportsPortraitCheck = "supports_portrait_check"
        case creditsPerSec = "credits_per_sec"
    }

    init(
        id: String,
        platform: String = "libtv",
        platformLabel: String = "LibTV",
        tier: String? = nil,
        key: String,
        name: String,
        label: String,
        resolutions: [String],
        defaultResolution: String,
        minDuration: Int,
        maxDuration: Int,
        ratios: [String],
        counts: [Int],
        supportsSoundToggle: Bool,
        supportsPortraitCheck: Bool,
        creditsPerSec: [String: Double]? = nil
    ) {
        self.id = id
        self.platform = platform
        self.platformLabel = platformLabel
        self.tier = tier
        self.key = key
        self.name = name
        self.label = label
        self.resolutions = resolutions
        self.defaultResolution = defaultResolution
        self.minDuration = minDuration
        self.maxDuration = maxDuration
        self.ratios = ratios
        self.counts = counts
        self.supportsSoundToggle = supportsSoundToggle
        self.supportsPortraitCheck = supportsPortraitCheck
        self.creditsPerSec = creditsPerSec
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        let inferredPlatform: String
        if id.hasPrefix("dreamina_") {
            inferredPlatform = "dreamina"
        } else if id.hasPrefix("flova_") {
            inferredPlatform = "flova"
        } else {
            inferredPlatform = "libtv"
        }
        platform = (try? c.decode(String.self, forKey: .platform)) ?? inferredPlatform
        let fallbackPlatformLabel = platform == "dreamina" ? "即梦 (Dreamina)" : (platform == "flova" ? "Flova" : "LibTV")
        platformLabel = (try? c.decode(String.self, forKey: .platformLabel)) ?? fallbackPlatformLabel
        tier = try? c.decode(String.self, forKey: .tier)
        key = try c.decode(String.self, forKey: .key)
        name = try c.decode(String.self, forKey: .name)
        label = try c.decode(String.self, forKey: .label)
        resolutions = try c.decode([String].self, forKey: .resolutions)
        defaultResolution = try c.decode(String.self, forKey: .defaultResolution)
        minDuration = try c.decode(Int.self, forKey: .minDuration)
        maxDuration = try c.decode(Int.self, forKey: .maxDuration)
        ratios = (try? c.decode([String].self, forKey: .ratios)) ?? ["9:16", "16:9"]
        counts = (try? c.decode([Int].self, forKey: .counts)) ?? [1, 2, 4]
        supportsSoundToggle = (try? c.decode(Bool.self, forKey: .supportsSoundToggle)) ?? true
        supportsPortraitCheck = (try? c.decode(Bool.self, forKey: .supportsPortraitCheck)) ?? false
        creditsPerSec = try? c.decode([String: Double].self, forKey: .creditsPerSec)
    }

    static let defaultLibTV = VideoModelSpec(
        id: LibTVPricing.seedance26,
        platform: "libtv",
        platformLabel: "LibTV",
        tier: "primary",
        key: "star-video2.6-flash",
        name: "Seedance 2.6 Flash",
        label: "【主力】Seedance 2.6 Flash（480P/720P/1080P）",
        resolutions: ["480p", "720p", "1080p"],
        defaultResolution: "480p",
        minDuration: 4,
        maxDuration: 30,
        ratios: ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        counts: [1, 2, 4],
        supportsSoundToggle: true,
        supportsPortraitCheck: true,
        creditsPerSec: StudioAppSettings.defaults.modelCreditRates[LibTVPricing.seedance26]
    )

    static let defaults: [VideoModelSpec] = [
        // LibTV（主力 → 替补）
        defaultLibTV,
        VideoModelSpec(
            id: LibTVPricing.flash,
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "primary",
            key: "star-video2.5-flash",
            name: "Seedance 2.5 Flash",
            label: "【主力】Seedance 2.5 Flash（高性价比）",
            resolutions: ["480p", "720p"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: true,
            creditsPerSec: ["480p": 12, "720p": 24]
        ),
        VideoModelSpec(
            id: "magi_2",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "primary",
            key: "magi-2",
            name: "MAGI-2",
            label: "【主力】MAGI-2（1080P · 4–30s）",
            resolutions: ["1080p"],
            defaultResolution: "1080p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false,
            creditsPerSec: ["1080p": 35]
        ),
        VideoModelSpec(
            id: "happywan",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "primary",
            key: "happywan",
            name: "HappyWan",
            label: "【主力】HappyWan（480P/720P/1080P · 2–45s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 2,
            maxDuration: 45,
            ratios: ["adaptive", "21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: false,
            creditsPerSec: ["480p": 10, "720p": 20, "1080p": 35]
        ),
        VideoModelSpec(
            id: "happywan_prime",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "primary",
            key: "happywan-prime",
            name: "HappyWan-Prime",
            label: "【主力】HappyWan-Prime（更快 · 2–45s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 2,
            maxDuration: 45,
            ratios: ["adaptive", "21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: false,
            creditsPerSec: ["480p": 8, "720p": 16, "1080p": 28]
        ),
        VideoModelSpec(
            id: "seedance_2_5",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "backup",
            key: "star-video2.5",
            name: "Seedance 2.5",
            label: "【替补】Seedance 2.5（全能参考）",
            resolutions: ["480p", "720p", "1080p", "4k"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: true,
            creditsPerSec: ["480p": 20, "720p": 40, "1080p": 70, "4k": 120]
        ),
        VideoModelSpec(
            id: "seedance_2_5_draft",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "backup",
            key: "star-video2.5-draft",
            name: "Seedance 2.5（样片模式）",
            label: "【替补】Seedance 2.5 样片（480P）",
            resolutions: ["480p"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: true,
            creditsPerSec: ["480p": 6]
        ),
        VideoModelSpec(
            id: "wan_3_0",
            platform: "libtv",
            platformLabel: "LibTV",
            tier: "backup",
            key: "wanx3.0",
            name: "Wan 3.0",
            label: "【替补】Wan 3.0（480P/720P/1080P · 2–30s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 2,
            maxDuration: 30,
            ratios: ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: true,
            supportsPortraitCheck: false,
            creditsPerSec: StudioAppSettings.defaults.modelCreditRates["wan_3_0"]
        ),
        // 即梦 (Dreamina)
        VideoModelSpec(
            id: "dreamina_happywan",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "dreamina_happywan",
            name: "HappyWan",
            label: "HappyWan（480P/720P/1080P · 4–45s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 4,
            maxDuration: 45,
            ratios: ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "dreamina_seedance_2_5",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "seedance_2.5",
            name: "Seedance 2.5",
            label: "Seedance 2.5（全能参考 · 4–30s）",
            resolutions: ["480p", "720p", "1080p", "4k"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "dreamina_seedance_2_5_flash",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "seedance_2.5_flash",
            name: "Seedance 2.5 Flash",
            label: "Seedance 2.5 Flash（高性价比 · 4–30s）",
            resolutions: ["480p", "720p"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "dreamina_seedance_2_5_draft",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "seedance_2.5_draft",
            name: "Seedance 2.5（样片模式）",
            label: "Seedance 2.5 样片（480P）",
            resolutions: ["480p"],
            defaultResolution: "480p",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "dreamina_wan_3_0",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "wan_3.0",
            name: "Wan 3.0",
            label: "Wan 3.0（720P/1080P · 4–15s）",
            resolutions: ["720P", "1080P"],
            defaultResolution: "720P",
            minDuration: 4,
            maxDuration: 15,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "dreamina_wan_3_0_prime",
            platform: "dreamina",
            platformLabel: "即梦 (Dreamina)",
            key: "wan_3.0_prime",
            name: "Wan 3.0 Prime",
            label: "Wan 3.0 Prime（720P/1080P · 4–15s）",
            resolutions: ["720P", "1080P"],
            defaultResolution: "720P",
            minDuration: 4,
            maxDuration: 15,
            ratios: ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1, 2, 4],
            supportsSoundToggle: false,
            supportsPortraitCheck: false
        ),
        // Flova
        VideoModelSpec(
            id: "flova_happywan",
            platform: "flova",
            platformLabel: "Flova",
            key: "happywan",
            name: "HappyWan",
            label: "HappyWan（480P/720P/1080P · 4–45s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 4,
            maxDuration: 45,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1],
            supportsSoundToggle: true,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "flova_wan_3_0",
            platform: "flova",
            platformLabel: "Flova",
            key: "wan_3_0",
            name: "Wan 3.0",
            label: "Wan 3.0（480P/720P/1080P · 4–30s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4"],
            counts: [1],
            supportsSoundToggle: true,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "flova_seedance_2_5",
            platform: "flova",
            platformLabel: "Flova",
            key: "seedance_2_5",
            name: "Seedance 2.5",
            label: "Seedance 2.5（480P/720P/1080P · 4–30s）",
            resolutions: ["480P", "720P", "1080P"],
            defaultResolution: "480P",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1],
            supportsSoundToggle: true,
            supportsPortraitCheck: false
        ),
        VideoModelSpec(
            id: "flova_seedance_2_5_flash",
            platform: "flova",
            platformLabel: "Flova",
            key: "seedance_2_5_flash",
            name: "Seedance 2.5 Flash",
            label: "Seedance 2.5 Flash（480P/720P · 4–30s）",
            resolutions: ["480P", "720P"],
            defaultResolution: "480P",
            minDuration: 4,
            maxDuration: 30,
            ratios: ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
            counts: [1],
            supportsSoundToggle: true,
            supportsPortraitCheck: false
        )
    ]
}

struct GateCheckResult: Codable, Equatable {
    let passed: Bool
    let issues: [String]
    let warnings: [String]
    let durationSec: Double?
    let width: Int?
    let height: Int?
    let fps: Double?
    let integratedLufs: Double?

    enum CodingKeys: String, CodingKey {
        case passed, issues, warnings, failures, width, height, fps
        case durationSec = "duration_sec"
        case integratedLufs = "integrated_lufs"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        passed = (try? c.decode(Bool.self, forKey: .passed)) ?? true
        let decodedIssues = (try? c.decode([String].self, forKey: .issues)) ?? []
        let decodedFailures = (try? c.decode([String].self, forKey: .failures)) ?? []
        issues = decodedIssues.isEmpty ? decodedFailures : decodedIssues
        warnings = (try? c.decode([String].self, forKey: .warnings)) ?? []
        durationSec = try? c.decode(Double.self, forKey: .durationSec)
        width = try? c.decode(Int.self, forKey: .width)
        height = try? c.decode(Int.self, forKey: .height)
        fps = try? c.decode(Double.self, forKey: .fps)
        integratedLufs = try? c.decode(Double.self, forKey: .integratedLufs)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(passed, forKey: .passed)
        try c.encode(issues, forKey: .issues)
        try c.encode(warnings, forKey: .warnings)
        try c.encodeIfPresent(durationSec, forKey: .durationSec)
        try c.encodeIfPresent(width, forKey: .width)
        try c.encodeIfPresent(height, forKey: .height)
        try c.encodeIfPresent(fps, forKey: .fps)
        try c.encodeIfPresent(integratedLufs, forKey: .integratedLufs)
    }
}

enum SubtitleScript {
    static func defaultScript(for region: String) -> String {
        let key = region.lowercased().filter { !$0.isWhitespace && $0 != "-" && $0 != "_" }
        let aliases = ["台湾", "台灣", "臺湾", "臺灣", "香港", "taiwan", "hongkong"]
        if ["tw", "hk", "zhtw", "zhhk"].contains(key) ||
            aliases.contains(where: { key == $0 || key == "中国" + $0 || key == "中國" + $0 }) {
            return "zh_hant"
        }
        return key.isEmpty ? "original" : "zh_hans"
    }

    // Offline fallback for unsaved edits. Saved subtitles use the server's exact wording.
    static func preview(_ text: String, script: String) -> String {
        guard !text.isEmpty, script == "zh_hant" || script == "zh_hans" else { return text }
        return text.applyingTransform(StringTransform("Hans-Hant"), reverse: script == "zh_hans") ?? text
    }
}

struct VideoReviewReport: Codable, Equatable {
    var videoPath: String?
    var videoVersion: String?
    var status: String?
    var verdict: String?
    var overallScore: Int?
    var visualScore: Int?
    var audioScore: Int?
    var subtitleScore: Int?
    var summary: String?
    var visualIssues: [String]?
    var audioIssues: [String]?
    var subtitleIssues: [String]?
    var blockingIssues: [String]?
    var highlights: [String]?
    var recommendedAction: String?
    var reviewerLabel: String?
    var reviewerProvider: String?
    var reviewerModel: String?
    var error: String?
    var reviewedAt: String?

    var isDone: Bool { status == "done" }
    var isError: Bool { status == "error" }

    var verdictText: String {
        switch verdict {
        case "pass": return "审片通过"
        case "warn": return "审片待修"
        case "fail": return "审片未过"
        default: return isError ? "审片异常" : "待审片"
        }
    }

    var shortBadgeText: String {
        if isError { return "审片异常" }
        if let score = overallScore {
            switch verdict {
            case "pass": return "审片 \(score)分"
            case "fail": return "未过 \(score)分"
            default: return "待修 \(score)分"
            }
        }
        return verdictText
    }

    enum CodingKeys: String, CodingKey {
        case status, verdict, summary, highlights, error
        case videoPath = "video_path"
        case videoVersion = "video_version"
        case overallScore = "overall_score"
        case visualScore = "visual_score"
        case audioScore = "audio_score"
        case subtitleScore = "subtitle_score"
        case visualIssues = "visual_issues"
        case audioIssues = "audio_issues"
        case subtitleIssues = "subtitle_issues"
        case blockingIssues = "blocking_issues"
        case recommendedAction = "recommended_action"
        case reviewerLabel = "reviewer_label"
        case reviewerProvider = "reviewer_provider"
        case reviewerModel = "reviewer_model"
        case reviewedAt = "reviewed_at"
    }
}

enum PronunciationMode: String, CaseIterable {
    case off, terms, full

    var title: String {
        switch self {
        case .off: return "不注音"
        case .terms: return "仅易错词"
        case .full: return "全程拼音"
        }
    }

    static func isHongKong(_ region: String) -> Bool {
        let key = region.lowercased().filter { !$0.isWhitespace && $0 != "-" && $0 != "_" && $0 != "(" && $0 != ")" && $0 != "（" && $0 != "）" }
        if ["hk", "zhhk", "香港", "中国香港", "中國香港", "hongkong", "香港粤语", "香港粵語", "港粤", "港粵", "粤语", "粵語", "广东话", "廣東話", "cantonese"].contains(key) {
            return true
        }
        return key.contains("香港") || key.contains("粤语") || key.contains("粵語") || key.contains("广东话") || key.contains("廣東話") || key.contains("cantonese")
    }

    static func isHongKongOnly(_ regions: [String]) -> Bool {
        !regions.isEmpty && regions.allSatisfy(isHongKong)
    }

    func forRegions(_ regions: [String]) -> Self {
        Self.isHongKongOnly(regions) ? .off : self
    }
}

enum SpokenTiming {
    static let charactersPerSecond = 5

    static func freeRange(minimum: Int, maximum: Int) -> ClosedRange<Int> {
        let upper = min(30, maximum)
        return min(upper, max(4, minimum))...upper
    }

    static func count(_ text: String) -> Int {
        text.unicodeScalars.reduce(into: 0) { count, scalar in
            switch scalar.value {
            case 0x4E00...0x9FFF, 48...57, 65...90, 97...122: count += 1
            default: break
            }
        }
    }

    static func minimumSeconds(_ characters: Int) -> Int {
        (characters + charactersPerSecond - 1) / charactersPerSecond
    }

    static func summary(_ text: String, seconds: Int) -> String {
        let characters = count(text)
        return characters > 0 ? "\(characters) 字 · \(seconds) 秒" : "\(seconds) 秒"
    }
}

struct SubtitleDelivery: Codable, Equatable {
    var videoPath: String?
    var savedMoviePath: String?
    var movieError: String?
    var subtitleError: String?
    var deliveryError: String?
    var socialCopyError: String?

    enum CodingKeys: String, CodingKey {
        case videoPath = "video_path", savedMoviePath = "saved_movie_path"
        case movieError = "movie_error", subtitleError = "subtitle_error"
        case deliveryError = "delivery_error", socialCopyError = "social_copy_error"
    }
}

/// A draft may already have a subject while the writer is still working.
struct CopyTopicPlan: Codable, Equatable {
    let subject: String?
    let audience: String?
    let reason: String?
    let reply: String?
    let reference: String?
    let alternatives: [String]?
}

struct BatchJob: Identifiable, Codable, Equatable {
    let id: String
    var historyImported: Bool?
    let index: Int
    let region: String
    let variant: Int
    var duration: Int?
    var title: String
    var hook: String
    var copywriting: String {
        didSet { if oldValue != copywriting { subtitleCopywriting = nil } }
    }
    var subtitleCopywriting: String?
    var englishCopywriting: String?
    var videoPrompt: String
    var pronunciationMode: String?
    var cloudCompleted: Bool?
    var cloudRecovering: Bool?
    var taskOrigin: String?

    func labeledTitle(_ text: String) -> String {
        guard let origin = taskOrigin, !origin.isEmpty else { return text }
        return "\(origin) · \(text)"
    }
    var status: String
    var progress: Int
    var cached: Bool
    var detail: String
    var outputPath: String?
    var savedMoviePath: String?
    var subtitleTracks: [SubtitleDelivery]?
    var editroomProjectPath: String?
    var editroomOutputPath: String?
    var outputPaths: [String]?
    var sourceVideoPaths: [String]?
    var cleanMasterPath: String?
    var cleanMasterPaths: [String]?
    var cleanMasterError: String?
    var burnedSubtitleMode: String?
    var subtitleAssPath: String?
    var subtitleZhPath: String?
    var subtitleEnPath: String?
    var originalOutputPath: String?
    var scoredVideoPath: String?
    var seedScored: Bool?
    var audioPath: String?
    var postHistory: [String]?
    var taskId: String?
    var error: String?
    var gateCheck: GateCheckResult?
    private var storedVideoReview: VideoReviewReport?
    var videoReview: VideoReviewReport? {
        get {
            guard let report = storedVideoReview else { return nil }
            // An old, unversioned report must not certify a newly returned cut.
            if prefersEditedReview { return report.videoPath == outputPath ? report : nil }
            if let path = report.videoPath, !reviewVideoPaths.contains(path) { return nil }
            if report.videoPath == nil && (outputPath != originalOutputPath && originalOutputPath != nil
                || recordedBilingualPath != nil) { return nil }
            return report
        }
        set { storedVideoReview = newValue }
    }
    var adkStage: String?
    var qualityNotes: String?
    var copyReviewPending: Bool?
    var outfitId: String?
    var outfitName: String?
    var outfitPath: String?

    var skeletonId: String?
    var skeletonName: String?
    var skeletonShortTag: String?
    var skeletonFamily: String?
    var pivotDevice: String?
    var topicSummary: String?
    var topicPlan: CopyTopicPlan?
    var guestCopy: String?
    var pivotLine: String?
    var spokespersonCopy: String?
    var creditsUsed: Double?
    var creditsSource: String?
    var creditsDiscount: Double?
    var creditsDiscountSource: String?
    var costCny: Double?
    var creditsReferenceSeconds: Double?
    var creditsConditional: Double?
    var creditsConditionalDiscount: Double?
    var costCnyConditional: Double?

    var usesTraditionalSubtitles: Bool { SubtitleScript.defaultScript(for: region) == "zh_hant" }
    var initialSubtitleText: String {
        guard usesTraditionalSubtitles else { return copywriting }
        return subtitleCopywriting ?? copywriting
    }

    var conditionalCreditLabel: String? {
        guard ["pending", "running", "done"].contains(status), creditsSource == "estimated",
              creditsDiscountSource != "manual",
              let credits = creditsConditional, let factor = creditsConditionalDiscount,
              factor > 0, factor < 1 else { return nil }
        let zhe = (factor * 10).formatted(.number.precision(.fractionLength(0...3)))
        let cost = costCnyConditional.map { String(format: " · ¥%.2f", $0) } ?? ""
        return String(format: "预估 %g 积分 · 有参 %@ 折", credits, zhe) + cost
    }

    var isDrafting: Bool { status == "drafting" }
    var isFreeCopy: Bool { skeletonId == "FREE" }
    var selectedTopic: CopyTopicPlan? {
        guard isFreeCopy, let topicPlan,
              let subject = topicPlan.subject, !subject.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else { return nil }
        return topicPlan
    }
    var isRemixCopy: Bool { skeletonShortTag?.hasPrefix("仿创 · ") == true }
    var copyStyleTitle: String? {
        if isFreeCopy { return "自由文案" }
        if isRemixCopy { return skeletonShortTag }
        guard let id = skeletonId else { return nil }
        let family = skeletonFamily.map { "\($0)·" } ?? ""
        return "\(family)\(id) \(skeletonShortTag ?? skeletonName ?? "")".trimmingCharacters(in: .whitespaces)
    }
    var copyWithoutStoryboard: Bool {
        isFreeCopy && !hasVideoPrompt && !copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    var failureMessage: String {
        let message = (error ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return status == "failed" && copyWithoutStoryboard && message.isEmpty ? detail : message
    }
    var subtitleExportWarning: String? {
        guard status == "done" else { return nil }
        let tracks = subtitleTracks ?? []
        let issues = tracks.enumerated().compactMap { index, track -> String? in
            let reasons = [track.deliveryError, track.socialCopyError, track.subtitleError, track.movieError]
                .compactMap { $0 }.filter { !$0.isEmpty }
            guard !reasons.isEmpty else { return nil }
            return (tracks.count > 1 ? "第\(index + 1)条 · " : "") + reasons.joined(separator: " · ")
        }
        if !issues.isEmpty { return issues.joined(separator: "\n") }
        // Only paired automatic exports require a bilingual movie. Plain
        // clips, imported history and separate edits may have no subtitle job.
        if let path = outputPath, path.hasPrefix("/"), historyImported != true,
           originalOutputPath == nil || originalOutputPath == path,
           DeliveryFiles.pairedMovie(for: URL(fileURLWithPath: path, isDirectory: false)) != nil,
           bilingualPlaybackPath == nil {
            return "未找到本条视频的非空中英字幕版，可播放原片。"
        }
        return nil
    }
    var canRepairDelivery: Bool {
        guard historyImported != true, subtitleExportWarning != nil, let source = outputPath,
              originalOutputPath == nil || originalOutputPath == source else { return false }
        return subtitleTracks?.first?.videoPath == source && (outputPaths?.first ?? source) == source
    }
    var deliveryWarning: String? { subtitleExportWarning ?? masterExportWarning }
    var masterExportWarning: String? {
        guard let detail = cleanMasterError?.trimmingCharacters(in: .whitespacesAndNewlines),
              !detail.isEmpty else { return nil }
        return "1080P 底片另存失败。\(detail)"
    }
    private var prefersEditedReview: Bool {
        guard let output = outputPath else { return false }
        if let original = originalOutputPath, !original.isEmpty, output != original { return true }
        return output == editroomOutputPath
    }

    private var recordedBilingualPath: String? {
        guard let movie = bilingualPlaybackPath else { return nil }
        if let tracks = subtitleTracks, !tracks.isEmpty {
            return tracks.first(where: { $0.videoPath == outputPath })?.savedMoviePath == movie ? movie : nil
        }
        return savedMoviePath == movie ? movie : nil
    }
    var reviewVideoPaths: [String] {
        let candidates = prefersEditedReview ? [outputPath] : [recordedBilingualPath, scoredVideoPath, outputPath]
        var paths: [String] = []
        for case let path? in candidates where !paths.contains(path) && path.hasPrefix("/") {
            if DeliveryFiles.existing(URL(fileURLWithPath: path)) != nil { paths.append(path) }
        }
        return paths
    }
    var reviewVideoPath: String? { reviewVideoPaths.first }

    func reviewTitle(for path: String) -> String {
        if path == recordedBilingualPath { return "审中英字幕成片" }
        if path == scoredVideoPath { return "审配乐版" }
        if path == outputPath && DeliveryFiles.pairedMovie(for: URL(fileURLWithPath: path)) != nil {
            return "审无字幕原片"
        }
        return "审当前视频"
    }

    var isScored: Bool {
        if seedScored == true { return true }
        if let sp = scoredVideoPath, !sp.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return true }
        if let op = outputPath, op.contains("_scored_") { return true }
        return false
    }
    var canProduceVideo: Bool {
        historyImported != true && copyReviewPending != true && hasVideoPrompt && ["planned", "failed", "pending"].contains(status)
    }
    var canProduceEarlyVideo: Bool { historyImported != true && isDrafting && adkStage == "prompt_ready" && hasVideoPrompt }
    private var hasVideoPrompt: Bool { !videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    var displayStatus: String {
        if copyReviewPending == true && status != "done" { return "文案待复核" }
        switch status {
        case "done":
            if subtitleTracks?.contains(where: { $0.deliveryError != nil || $0.socialCopyError != nil }) == true {
                return "交付未齐"
            }
            if subtitleExportWarning != nil { return "字幕版未完整" }
            if masterExportWarning != nil { return "底片异常" }
            return "已完成"
        case "running":
            if cloudCompleted == true { return "已生成 · 下载中" }
            if cloudRecovering == true { return "同步原任务中" }
            if detail.contains("已补交一次") { return "已补交 · 生成中" }
            return progress > 0 ? "生视频 \(progress)%" : "生视频中"
        case "pending": return detail.contains("同步参考素材") ? "上传素材中" : "等待生视频"
        case "drafting":
            switch adkStage {
            case "prompt_ready": return "分镜就绪"
            case "copy_ready": return "文案已出 · 分镜生成中"
            case "selecting_topic": return "选题中"
            default: return "选题已出"
            }
        case "planned": return "分镜就绪"
        case "escalated": return "重试已用完"
        case "failed": return copyWithoutStoryboard ? "文案已保留" : "失败"
        default: return status
        }
    }

    enum CodingKeys: String, CodingKey {
        case id, index, region, variant, duration, title, hook, copywriting, status, progress, cached, detail, error
        case historyImported = "history_imported"
        case subtitleCopywriting = "subtitle_copywriting"
        case englishCopywriting = "english_copywriting"
        case videoPrompt = "video_prompt"
        case pronunciationMode = "pronunciation_mode"
        case cloudCompleted = "cloud_completed"
        case cloudRecovering = "cloud_recovering"
        case taskOrigin = "task_origin"
        case outputPath = "output_path"
        case savedMoviePath = "saved_movie_path"
        case subtitleTracks = "subtitle_tracks"
        case editroomProjectPath = "editroom_project_path"
        case editroomOutputPath = "editroom_output_path"
        case outputPaths = "output_paths"
        case sourceVideoPaths = "source_video_paths"
        case cleanMasterPath = "clean_master_path"
        case cleanMasterPaths = "clean_master_paths"
        case cleanMasterError = "clean_master_error"
        case burnedSubtitleMode = "burned_subtitle_mode"
        case subtitleAssPath = "subtitle_ass_path"
        case subtitleZhPath = "subtitle_zh_path"
        case subtitleEnPath = "subtitle_en_path"
        case originalOutputPath = "original_output_path"
        case scoredVideoPath = "scored_video_path"
        case seedScored = "seed_scored"
        case audioPath = "audio_path"
        case postHistory = "post_history"
        case taskId = "task_id"
        case gateCheck = "gate_check"
        case storedVideoReview = "video_review"
        case adkStage = "adk_stage"
        case qualityNotes = "quality_notes"
        case copyReviewPending = "copy_review_pending"
        case outfitId = "outfit_id"
        case outfitName = "outfit_name"
        case outfitPath = "outfit_path"
        case skeletonId = "skeleton_id"
        case skeletonName = "skeleton_name"
        case skeletonShortTag = "skeleton_short_tag"
        case skeletonFamily = "skeleton_family"
        case pivotDevice = "pivot_device"
        case topicSummary = "topic_summary"
        case topicPlan = "topic_plan"
        case guestCopy = "guest_copy"
        case pivotLine = "pivot_line"
        case spokespersonCopy = "spokesperson_copy"
        case creditsUsed = "credits_used"
        case creditsSource = "credits_source"
        case creditsDiscount = "credits_discount"
        case creditsDiscountSource = "credits_discount_source"
        case costCny = "cost_cny"
        case creditsReferenceSeconds = "credits_reference_seconds"
        case creditsConditional = "credits_conditional"
        case creditsConditionalDiscount = "credits_conditional_discount"
        case costCnyConditional = "cost_cny_conditional"
    }
}

struct CleanMasterFiles {
    let masters: [URL]
    let sources: [URL]
    let sourceCount: Int
    let isComplete: Bool

    init(job: BatchJob) {
        // For older exports, prefer the original over a subsequently edited or subtitled output.
        // A missing recorded source must never be silently replaced with the edited version.
        let candidates = [job.sourceVideoPaths ?? [], [job.originalOutputPath].compactMap { $0 },
                          job.outputPaths ?? [], [job.outputPath].compactMap { $0 }]
        let sourcePaths = candidates.first(where: { $0.contains { !$0.isEmpty } }) ?? []
        let masterPaths = (job.cleanMasterPaths ?? []) + [job.cleanMasterPath].compactMap { $0 }
        let originals = Self.locations(sourcePaths)
        let outputs = Self.locations(masterPaths).filter { !originals.contains($0) }
        sourceCount = originals.count
        sources = originals.filter(Self.isAvailable)
        masters = outputs.filter(Self.isAvailable)
        isComplete = !masters.isEmpty && masters.count == outputs.count && masters.count >= sourceCount
    }

    private static func locations(_ paths: [String]) -> [URL] {
        var seen: Set<URL> = []
        return paths.compactMap { path in
            guard !path.isEmpty else { return nil }
            let file = URL(fileURLWithPath: path).standardizedFileURL
            return seen.insert(file).inserted ? file : nil
        }
    }

    private static func isAvailable(_ file: URL) -> Bool {
        let values = try? file.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey])
        return values?.isRegularFile == true && (values?.fileSize ?? 0) > 0
    }

    static func existing(_ paths: [String]) -> [URL] {
        locations(paths).filter(isAvailable)
    }
}

struct BatchRecord: Identifiable, Codable, Equatable {
    let id: String
    var historyImported: Bool?
    var name: String
    let createdAt: String
    var status: String
    var runStatus: String?
    var earlyVideoAvailable: Bool?
    var independentTask: Bool?
    var hasCoreReferences: Bool?
    var libtvReferenceVideo: LibTVReferenceVideo?
    var modelId: String
    var modelName: String
    var videoProvider: String?
    var ratio: String
    var duration: Int
    var minDuration: Int?
    var autoDuration: Bool?
    var pronunciationMode: String?
    var resolution: String
    var concurrency: Int
    var brandBrief: String
    var adkPipeline: String?
    var runwayWriter: String?
    var runwayStyles: [String]?
    var runwayInferred: Bool?
    var llmModel: String?
    var reasoningEffort: String?
    var enableSound: Bool?
    var count: Int?
    var enablePortraitCheck: Bool?
    var wardrobeMode: String?
    var wardrobeCount: Int?
    var nextSequentialIndex: Int?
    var jobs: [BatchJob]

    var isHistory: Bool { historyImported == true || jobs.contains { $0.historyImported == true } }

    // TVC has its own generation lifecycle. Only script batches use the main workbench controls.
    var isRunway: Bool { id.hasPrefix("tvc_") }
    var isScriptBatch: Bool { !isHistory && !isRunway }

    func editablePronunciationMode(for job: BatchJob) -> PronunciationMode? {
        guard isScriptBatch, !isActive, enableSound != false, job.canProduceVideo,
              job.taskId?.isEmpty != false, job.outputPath?.isEmpty != false,
              !PronunciationMode.isHongKong(job.region)
        else { return nil }
        if let raw = job.pronunciationMode ?? pronunciationMode {
            return PronunciationMode(rawValue: raw)
        }
        return job.videoPrompt.contains("【读音指导，不念提示】") ? .terms : .off
    }

    // Use the submitted take, even if the TVC editor now has a different writer or outfit.
    var runwayWriterLabel: String {
        let raw = (runwayWriter ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return "原始模板" }
        let id = raw.hasPrefix("codex:") ? String(raw.dropFirst("codex:".count)) : raw
        guard let model = LLMModelSpec.defaults.first(where: { $0.id == id }) else { return raw }
        let name = model.name.replacingOccurrences(of: "AG 反重力 · ", with: "")
        return String(name.prefix { $0 != "（" && $0 != "(" }).trimmingCharacters(in: .whitespaces)
    }

    var runwayWriterHelp: String {
        if let writer = runwayWriter?.trimmingCharacters(in: .whitespacesAndNewlines), !writer.isEmpty {
            return "\(runwayWriterLabel)（\(writer)）"
        }
        return runwayInferred == true || runwayWriter == nil
            ? "旧任务没有记录提示词模型，按约定归为原始模板。"
            : "原始模板"
    }

    private var recordedRunwayStyles: [String] {
        (runwayStyles ?? []).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }

    var runwayStyleSummary: String {
        let styles = recordedRunwayStyles
        guard !styles.isEmpty else { return "未记录" }
        let summary = styles.prefix(3).map { style in
            let name = style.prefix { $0 != ":" && $0 != "：" }
            return name.isEmpty ? style : String(name).trimmingCharacters(in: .whitespaces)
        }.joined(separator: "、")
        return styles.count > 3 ? "\(summary) 等 \(styles.count) 种" : summary
    }

    var runwayStyleDetails: String {
        let styles = recordedRunwayStyles
        return styles.isEmpty ? "未记录" : styles.joined(separator: "、")
    }

    var isActive: Bool {
        !isHistory && (["QUEUED", "RUNNING", "POLLING"].contains(runStatus ?? "") || status == "running")
    }

    func submitted(_ job: BatchJob) -> Bool {
        job.status == "done" || job.status == "running" || (job.status == "pending" && isActive)
    }

    private func parsedCreatedDate() -> Date? {
        let f1 = ISO8601DateFormatter()
        f1.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f1.date(from: createdAt) { return d }
        let f2 = ISO8601DateFormatter()
        f2.formatOptions = [.withInternetDateTime]
        return f2.date(from: createdAt)
    }

    var formattedCreatedAt: String {
        guard let d = parsedCreatedDate() else { return String(createdAt.prefix(16)) }
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "zh_CN")
        fmt.timeZone = .current
        fmt.dateFormat = "yyyy-MM-dd HH:mm"
        return fmt.string(from: d)
    }

    var fullCreatedAt: String {
        guard let d = parsedCreatedDate() else { return String(createdAt.prefix(19)) }
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "zh_CN")
        fmt.timeZone = .current
        fmt.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return fmt.string(from: d)
    }

    var shortStatusLabel: String {
        if runStatus == "RUNNING" || runStatus == "QUEUED" || status == "running" {
            return "生成中"
        }
        switch status {
        case "done": return "已完成"
        case "planned": return "文案"
        case "partial": return "部分完成"
        case "failed": return "失败"
        default: return status
        }
    }

    var videoProviderLabel: String {
        switch (videoProvider ?? "").lowercased() {
        case "flova.cli": return "Flova"
        case "dreamina.video": return "即梦"
        case "libtv.cli", "libtv.seedance25", "libtv.magi2", "": return "LibTV"
        default: return videoProvider ?? "LibTV"
        }
    }

    var shortModelDisplayName: String {
        let raw = modelName.trimmingCharacters(in: .whitespacesAndNewlines)
        if raw.isEmpty { return modelId }
        // Strip verbose parenthetical marketing subtitles like "（多参成片快）"
        if let idx = raw.firstIndex(of: "（") {
            return String(raw[..<idx]).trimmingCharacters(in: .whitespaces)
        }
        if let idx = raw.firstIndex(of: "(") {
            return String(raw[..<idx]).trimmingCharacters(in: .whitespaces)
        }
        return raw
    }

    var compactVideoBadge: String {
        "\(shortModelDisplayName) · \(resolution) · \(ratio)" + countSuffix
    }

    private var countSuffix: String { (count ?? 1) > 1 ? " × \(count ?? 1)" : "" }

    func videoParamSummary(durationOverride: Int? = nil, includeModel: Bool = true) -> String {
        let dur = durationOverride ?? duration
        let soundLabel = (enableSound ?? true) ? "有声" : "无声"
        let prefix = includeModel ? "\(shortModelDisplayName) · " : ""
        return "\(prefix)\(resolution) · \(ratio) · \(dur)s\(countSuffix) · \(soundLabel) · \(videoProviderLabel)"
    }

    var copyModelSummary: String {
        if isRunway { return "" }
        let raw = (llmModel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return "" }
        let clean = raw
            .replacingOccurrences(of: "agy:", with: "")
            .replacingOccurrences(of: "codex:", with: "")
            .replacingOccurrences(of: "grok:", with: "")
        let eff = (reasoningEffort ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return eff.isEmpty ? clean : "\(clean) (\(eff))"
    }

    enum CodingKeys: String, CodingKey {
        case id, name, status, ratio, duration, resolution, concurrency, jobs, count
        case historyImported = "history_imported"
        case runStatus = "run_status"
        case earlyVideoAvailable = "early_video_available"
        case independentTask = "independent_task"
        case hasCoreReferences = "has_core_references"
        case libtvReferenceVideo = "libtv_reference_video"
        case createdAt = "created_at"
        case modelId = "model_id"
        case modelName = "model_name"
        case videoProvider = "video_provider"
        case minDuration = "min_duration"
        case autoDuration = "auto_duration"
        case pronunciationMode = "pronunciation_mode"
        case brandBrief = "brand_brief"
        case adkPipeline = "adk_pipeline"
        case runwayWriter = "runway_writer"
        case runwayStyles = "runway_styles"
        case runwayInferred = "runway_inferred"
        case llmModel = "llm_model"
        case reasoningEffort = "reasoning_effort"
        case enableSound = "enable_sound"
        case enablePortraitCheck = "enable_portrait_check"
        case wardrobeMode = "wardrobe_mode"
        case wardrobeCount = "wardrobe_count"
        case nextSequentialIndex
    }
}

struct ToolHealth: Equatable {
    var adkReady: Bool = false
    var adkVersion: String = ""
    var backendBuild: String = ""
    var piReady: Bool = false
    var directorReady: Bool = false
    var directorDetail: String = "检查中…"
    var codexReady: Bool = false
    var codexPath: String = ""
    var agyReady: Bool = false
    var agyPath: String = ""
    var ffmpegReady: Bool = false
    var libtvInstalled: Bool = false
    var libtvLoggedIn: Bool = false
    var libtvDetail: String = "检查中…"
    var jimengInstalled: Bool = false
    var jimengLoggedIn: Bool = false
    var jimengDetail: String = "检查中…"
    var flovaInstalled: Bool = false
    var flovaLoggedIn: Bool = false
    var flovaDetail: String = "检查中…"
    var grokInstalled: Bool = false
    var grokLoggedIn: Bool = false
    var grokDetail: String = "检查中…"
    var outputsDir: String = ""
}

struct PiConfirmCard: Codable, Equatable {
    let id: String
    var title: String
    var detail: String
    var state: String
}

struct PiChatMessage: Identifiable, Codable, Equatable {
    let id: String
    let role: String // "user" | "assistant" | "status"
    var text: String
    let timestamp: String
    var toolCalls: [String] = []
    var kind: String = "chat" // chat | status | confirm
    var card: PiConfirmCard? = nil
}

struct ADKStageEvent: Identifiable, Equatable {
    let id = UUID()
    let agent: String
    let message: String
    let timestamp: String
}
