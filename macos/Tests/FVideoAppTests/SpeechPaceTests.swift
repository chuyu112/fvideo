import XCTest
@testable import FVideoApp

final class SpeechPaceTests: XCTestCase {
    func testPickerOrderAndRequestValues() {
        XCTAssertEqual(SpeechPace.allCases.map(\.title), ["标准", "增加文字", "同稿缩时"])
        XCTAssertEqual(SpeechPace.allCases.map(\.rawValue), ["standard", "more", "shorter"])
    }

    func testMoreBudgetHint() {
        XCTAssertTrue(SpeechPace.more.hint.contains("26 秒口播 130 字，平均每秒 5 字，含品牌收尾。"))
    }

    func testFullLengthSpeechHeader() {
        let prompt = syncDurationLineInPrompt("台词", duration: 26, speechPace: "more")
        XCTAssertTrue(prompt.contains("口播至26.0秒"))
        XCTAssertFalse(prompt.contains("定格"))
        XCTAssertTrue(syncDurationLineInPrompt("台词", duration: 26).contains("25.0秒前"))
    }

    func testMandarinAndMixedBatchesKeepSelectedPace() {
        for pace in SpeechPace.allCases {
            for regions in [["台湾"], ["香港", "台湾"], []] {
                XCTAssertEqual(pace.forRegions(regions, soundEnabled: true), pace)
            }
        }
    }

    func testHiddenControlsUseStandardWithoutChangingPreference() {
        for pace in SpeechPace.allCases {
            XCTAssertEqual(pace.forRegions(["香港", "zh-HK", "Hong Kong"], soundEnabled: true), .standard)
            XCTAssertEqual(pace.forRegions(["台湾"], soundEnabled: false), .standard)
            XCTAssertEqual(pace.forRegions(["台湾"], soundEnabled: true), pace)
        }
    }
}
