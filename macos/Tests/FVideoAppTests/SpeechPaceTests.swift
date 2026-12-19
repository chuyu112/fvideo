import XCTest
@testable import FVideoApp

final class SpeechPaceTests: XCTestCase {
    func testPickerOrderAndRequestValues() {
        XCTAssertEqual(SpeechPace.allCases.map(\.title), ["标准", "增加文字", "同稿缩时"])
        XCTAssertEqual(SpeechPace.allCases.map(\.rawValue), ["standard", "more", "shorter"])
    }

    func testMoreBudgetHint() {
        XCTAssertTrue(SpeechPace.more.hint.contains("26 秒目标 133 字，最多 140 字"))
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
