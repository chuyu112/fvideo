import XCTest
@testable import FVideoApp

final class PronunciationModeTests: XCTestCase {
    private func draft(id: String = "test", region: String = "新加坡") throws -> BatchRecord {
        let data = """
        {"id":"\(id)","name":"口播","created_at":"","status":"planned","model_id":"","model_name":"",
         "ratio":"9:16","duration":28,"resolution":"480P","concurrency":1,"brand_brief":"",
         "jobs":[{"id":"job","index":0,"region":"\(region)","variant":1,"title":"","hook":"",
                  "copywriting":"平安扣","video_prompt":"镜头","status":"planned","progress":0,
                  "cached":false,"detail":""}]}
        """
        return try JSONDecoder().decode(BatchRecord.self, from: Data(data.utf8))
    }

    func testNewSelectionKeepsMandarinAndExemptsHongKong() {
        XCTAssertEqual(PronunciationMode.allCases.map(\.rawValue), ["off", "terms", "full"])
        for mode in PronunciationMode.allCases {
            XCTAssertEqual(mode.forRegions(["香港"]), .off)
            XCTAssertEqual(mode.forRegions(["香港", "新加坡"]), mode)
            XCTAssertEqual(mode.forRegions(["台湾"]), mode)
            XCTAssertEqual(mode.forRegions([]), mode)
        }
    }

    func testJobOwnsItsSelectionAcrossReloads() throws {
        var batch = try draft()
        batch.pronunciationMode = "full"
        XCTAssertEqual(batch.editablePronunciationMode(for: batch.jobs[0]), .full)
        batch.jobs[0].pronunciationMode = "off"
        let data = try JSONEncoder().encode(batch)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["pronunciation_mode"] as? String, "full")
        XCTAssertEqual((object["jobs"] as? [[String: Any]])?.first?["pronunciation_mode"] as? String, "off")
        let restored = try JSONDecoder().decode(BatchRecord.self, from: data)
        XCTAssertEqual(restored.editablePronunciationMode(for: restored.jobs[0]), .off)
        XCTAssertEqual(restored.jobs[0].copywriting, "平安扣")
    }

    func testRunwayAndCantoneseHaveNoMandarinControls() throws {
        for batch in [try draft(id: "tvc_01"), try draft(region: "香港"), try draft(region: "Hong Kong")] {
            XCTAssertNil(batch.editablePronunciationMode(for: batch.jobs[0]))
        }
    }

    func testOnlyIdleScriptDraftIsEditable() throws {
        var batch = try draft()
        let job = batch.jobs[0]
        XCTAssertEqual(batch.editablePronunciationMode(for: job), .off)
        batch.jobs[0].videoPrompt = "【读音指导，不念提示】平安扣读 píng ān kòu。"
        XCTAssertEqual(batch.editablePronunciationMode(for: batch.jobs[0]), .terms)
        batch.jobs[0].status = "done"
        XCTAssertNil(batch.editablePronunciationMode(for: batch.jobs[0]))
        batch.status = "running"
        XCTAssertNil(batch.editablePronunciationMode(for: job))
        batch.status = "planned"
        batch.historyImported = true
        XCTAssertNil(batch.editablePronunciationMode(for: job))
        batch.historyImported = false
        batch.enableSound = false
        XCTAssertNil(batch.editablePronunciationMode(for: job))
    }
}
