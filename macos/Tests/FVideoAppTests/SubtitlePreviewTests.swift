import XCTest
@testable import FVideoApp

final class SubtitlePreviewTests: XCTestCase {
    private func config(_ text: String, srt: URL? = nil) -> SubtitlePreviewConfig {
        SubtitlePreviewConfig(
            enabled: true, zhText: text, zhScript: "zh_hant", sourceScript: "zh_hant",
            enText: "", bilingual: false, zhFontSize: 13, enFontSize: 10,
            zhYPos: 0, enYPos: 0, maskBottom: false, zhSrtPath: srt?.path, enSrtPath: nil
        )
    }

    func testSavedTraditionalTextAndPausesSurvivePreview() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".srt")
        defer { try? FileManager.default.removeItem(at: file) }
        try """
        1
        00:00:03,880 --> 00:00:05,420
        是櫃檯就幾件沒法比

        2
        00:00:10,364 --> 00:00:12,480
        緬甸源頭直營同款蛋面排開

        3
        00:00:19,760 --> 00:00:20,110
        戴着很踏實
        """.write(to: file, atomically: true, encoding: .utf8)
        var cfg = config("是櫃檯就幾件沒法比\n緬甸源頭直營同款蛋面排開\n戴着很踏實", srt: file)
        let cues = SubtitlePreviewEngine.cues(for: cfg, durationSec: 26)
        XCTAssertEqual(cues.map(\.zh), cfg.zhText.components(separatedBy: "\n"))
        XCTAssertEqual(cues.map { Int(($0.startSec * 1000).rounded()) }, [3880, 10364, 19760])
        XCTAssertEqual(cues.map { Int(($0.endSec * 1000).rounded()) }, [5420, 12480, 20110])
        XCTAssertNil(SubtitlePreviewEngine.activeCue(in: cues, at: 9))

        cfg.zhScript = "zh_hans"
        let simplified = SubtitlePreviewEngine.cues(for: cfg, durationSec: 26)
        XCTAssertEqual(simplified.map(\.startSec), cues.map(\.startSec))
        XCTAssertTrue(simplified.first?.zh.contains("没法比") == true)

        cfg.zhText = "我改了文案"
        XCTAssertEqual(SubtitlePreviewEngine.cues(for: cfg, durationSec: 26).map(\.zh), [cfg.zhText])
    }

    func testRegionalDefaultsAndUntimedTraditionalDialogue() {
        for region in ["台湾", "臺灣", "香港", "台灣", "Hong Kong", "zh_TW", "中國香港"] {
            XCTAssertEqual(SubtitleScript.defaultScript(for: region), "zh_hant")
        }
        for region in ["新加坡", "日本", "美国", "非香港市场", "New Taiwan Market"] {
            XCTAssertEqual(SubtitleScript.defaultScript(for: region), "zh_hans")
        }
        let cfg = config("台灣戴着很踏實")
        XCTAssertEqual(SubtitlePreviewEngine.cues(for: cfg, durationSec: 5).first?.zh, cfg.zhText)
    }

    func testRecognizedTextMatchesBeforeScriptConversion() {
        var cfg = config("戴着很踏實")
        cfg.recognized = [PreviewSubtitleCue(startSec: 19.76, endSec: 20.11, zh: cfg.zhText, en: "")]
        XCTAssertEqual(SubtitlePreviewEngine.cues(for: cfg, durationSec: 26), cfg.recognized)
    }
}
