import XCTest
@testable import FVideoApp

final class CopyModelDefaultsTests: XCTestCase {
    func testProviderDefaultsAndManualOptions() throws {
        let models = LLMModelSpec.defaults
        let byProvider = ["agy": "agy:gemini-4-neon", "grok_build": "grok:grok-4.7", "codex": "gpt-6.3-astra"]
        for (provider, id) in byProvider {
            let first = try XCTUnwrap(models.first(where: { $0.provider == provider }))
            XCTAssertEqual(first.id, id)
        }
        for model in models {
            XCTAssertEqual(model.defaultEffort, "high", model.id)
            XCTAssertTrue(model.efforts.isEmpty || model.efforts.contains("high"), model.id)
        }
        XCTAssertEqual(LLMModelSpec.copyDefault.id, "agy:gemini-4-neon")
        XCTAssertTrue(LLMModelSpec.copyDefault.displayName.contains("Gemini 4 Neon（推荐）"))
        XCTAssertEqual(LLMModelSpec.copyDefault.efforts, ["low", "medium", "high", "xhigh"])
        XCTAssertTrue(models.contains { $0.id == "agy:gemini-helium" })
        XCTAssertTrue(models.contains { $0.id == "grok:grok-4.6" })
        XCTAssertEqual(Set(models.map(\.id)).count, models.count)
    }

    func testFirstLaunchAndUpgradeSetOnlyCopyModelOnce() throws {
        for oldSelection in [nil, "gpt-6.3-astra", "agy:gemini-helium", "grok:grok-4.6"] {
            let suite = "FVideoTest.\(UUID().uuidString)"
            let prefs = try XCTUnwrap(UserDefaults(suiteName: suite))
            defer { prefs.removePersistentDomain(forName: suite) }
            if let oldSelection {
                prefs.set(true, forKey: "fvideo.heliumHighCopyDefaultApplied")
                prefs.set(oldSelection, forKey: "fvideo.selectedLLMModel")
                prefs.set("low", forKey: "fvideo.reasoningEffort")
            }
            prefs.set("gpt-6.2-sol", forKey: "fvideo.directorLLMModel")
            prefs.set("xhigh", forKey: "fvideo.directorReasoningEffort")
            prefs.set("agy:gemini-4-neon", forKey: "fvideo.seedScoringVisionModel")
            AppViewModel.migrateCopyModelPreferences(in: prefs)
            XCTAssertEqual(prefs.string(forKey: "fvideo.selectedLLMModel"), "agy:gemini-4-neon")
            XCTAssertEqual(prefs.string(forKey: "fvideo.reasoningEffort"), "high")
            XCTAssertEqual(prefs.string(forKey: "fvideo.directorLLMModel"), "gpt-6.2-sol")
            XCTAssertEqual(prefs.string(forKey: "fvideo.directorReasoningEffort"), "xhigh")
            XCTAssertEqual(prefs.string(forKey: "fvideo.seedScoringVisionModel"), "agy:gemini-4-neon")

            prefs.set("grok:grok-4.6", forKey: "fvideo.selectedLLMModel")
            prefs.set("medium", forKey: "fvideo.reasoningEffort")
            AppViewModel.migrateCopyModelPreferences(in: prefs)
            XCTAssertEqual(prefs.string(forKey: "fvideo.selectedLLMModel"), "grok:grok-4.6")
            XCTAssertEqual(prefs.string(forKey: "fvideo.reasoningEffort"), "medium")
        }
    }
}
