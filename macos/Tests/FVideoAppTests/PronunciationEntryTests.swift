import XCTest
@testable import FVideoApp

final class PronunciationEntryTests: XCTestCase {
    func testSavedWordsPairEveryCharacterWithItsOwnReading() {
        for (word, pinyin, annotated) in [
            ("画册", "huà cè", "画（huà）册（cè）"),
            ("图册", "tú cè", "图（tú）册（cè）"),
            ("缅甸", "miǎn diàn", "缅（miǎn）甸（diàn）"),
            ("圖冊", "tú cè", "圖（tú）冊（cè）")
        ] {
            let entry = PronunciationEntry(word, reading: pinyin)
            XCTAssertEqual(entry.annotated, annotated)
            XCTAssertEqual(entry.reading, pinyin)
        }
    }

    func testOtherWordsKeepWholeWordReading() {
        for word in ["看看", "重庆", "缅甸玉", "畫冊封面"] {
            XCTAssertFalse(PronunciationEntry(word).byCharacter)
        }
        let entry = PronunciationEntry("重庆", reading: "chóng qìng")
        XCTAssertEqual(entry.annotated, "重庆（chóng qìng）")
        XCTAssertEqual(entry.reading, "chóng qìng")
    }

    func testEditorRequiresExactlyOneReadingInEachField() {
        var entry = PronunciationEntry("畫冊")
        XCTAssertNil(entry.reading)
        entry.syllables[0] = "hua4"
        XCTAssertNil(entry.reading)
        entry.syllables[1] = "ce4 ce4"
        XCTAssertNil(entry.reading)
        entry.syllables[1] = "ce4"
        XCTAssertEqual(entry.reading, "hua4 ce4")
    }
}
