import XCTest
@testable import FVideoApp

final class SpokenTimingTests: XCTestCase {
    func testCountsOnlySpokenCharacters() {
        XCTAssertEqual(SpokenTiming.count(" 台灣，翡翠！ 666 A1\n"), 9)
        XCTAssertEqual(SpokenTiming.count("拾花集珠寶，拾花集裡，拾美好。"), 12)
    }

    func testRoundUpAndExtend() {
        XCTAssertEqual(SpokenTiming.minimumSeconds(125), 25)
        XCTAssertEqual(SpokenTiming.minimumSeconds(128), 26)
        XCTAssertEqual(SpokenTiming.minimumSeconds(130), 26)
        XCTAssertEqual(SpokenTiming.minimumSeconds(131), 27)
        let copy = String(repeating: "字", count: 128)
        for seconds in 26...30 {
            XCTAssertEqual(SpokenTiming.summary(copy, seconds: seconds), "128 字 · \(seconds) 秒")
            let prompt = syncDurationLineInPrompt("台词", duration: seconds)
            XCTAssertTrue(prompt.contains("口播至\(seconds).0秒"))
            XCTAssertFalse(prompt.contains("定格"))
        }
    }
}
