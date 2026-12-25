import Foundation
import XCTest
@testable import FVideoApp

private func runwayFixture(_ style: String, slot: Int = 1, status: String = "idle", revision: Int = 0) throws -> Data {
    let model: [String: Any] = [
        "id": "fixture", "key": "fixture", "platform": "test", "label": "Test", "name": "Test",
        "resolutions": ["480p"], "default_resolution": "480p", "ratios": ["9:16"],
        "min_duration": 5, "max_duration": 30
    ]
    let shots: [[String: Any]] = (1...8).map { ["id": $0, "costume": "衣", "jade": "玉", "color": "白", "style": style] }
    let object: [String: Any] = [
        "name": "Test", "slot": slot, "status": status, "model": "fixture", "models": [model],
        "ratio": "9:16", "resolution": "480p", "duration": 10, "titles": true, "model_titles": false,
        "reference_path": #filePath, "music_path": "", "native_audio": false, "silent_audio": true,
        "output_dir": "", "final_path": "", "error": "", "order": [slot], "pin_green": false,
        "slot_timings": ["starts": [0.0], "lengths": [10.0], "interlude": 1], "beat_frames": [0, 1],
        "shots": shots, "writer": "", "prompt": style, "prompt_revision": revision, "style_revision": revision,
        "style_keywords": ["复古", "新潮", "新生代"], "styles": [style]
    ]
    return try JSONSerialization.data(withJSONObject: object)
}

/// Hold every generation response until the test has seen all requested slots.
private final class RunwayFixtureProtocol: URLProtocol {
    @MainActor static var pending: [RunwayFixtureProtocol] = []
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard request.url?.host == "runway-test.invalid" else {
            client?.urlProtocol(self, didFailWithError: URLError(.unsupportedURL))
            return
        }
        if request.url?.path.hasSuffix("/generate") == true {
            Task { @MainActor in Self.pending.append(self) }
        } else if request.url?.path.hasSuffix("/batches") == true {
            respond(Data(#"{"batches":[]}"#.utf8))
        } else {
            respond(Data("{}".utf8), status: 404)
        }
    }

    func respond(_ data: Data, status: Int = 200) {
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }
}

final class RunwayBatchTests: XCTestCase {
    @MainActor func testTVCQuotesOnlyOutputDurationAndBlocksStaleClip() throws {
        let data = try runwayFixture("新潮")
        var fields = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        var models = try XCTUnwrap(fields["models"] as? [[String: Any]])
        models[0]["id"] = LibTVPricing.flash
        models[0]["platform"] = "libtv"
        fields["models"] = models
        fields["model"] = LibTVPricing.flash
        func decode() throws -> RunwayProject {
            try JSONDecoder().decode(RunwayProject.self, from: JSONSerialization.data(withJSONObject: fields))
        }
        let vm = AppViewModel(runwayScoringOnly: true)
        let project = try decode()
        XCTAssertTrue(project.canGenerate)
        XCTAssertTrue(vm.runwayEstimate(project).contains("120 积分"))
        XCTAssertTrue(vm.runwayEstimate(project, count: 3).contains("360 积分"))
        fields["gray_video_path"] = #filePath
        XCTAssertFalse(try decode().canGenerate)
    }

    @MainActor private func makeBoard() -> RunwayBoard {
        let previous = ProcessInfo.processInfo.environment["FVIDEO_SERVER_URL"]
        setenv("FVIDEO_SERVER_URL", "http://runway-test.invalid", 1)
        defer {
            if let previous { setenv("FVIDEO_SERVER_URL", previous, 1) }
            else { unsetenv("FVIDEO_SERVER_URL") }
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [RunwayFixtureProtocol.self]
        let vm = AppViewModel(runwayScoringOnly: true, apiSession: URLSession(configuration: config))
        return RunwayBoard(vm: vm)
    }

    @MainActor private func prepare(_ slot: RunwaySlot, _ style: String, status: String = "idle",
                                    revision: Int = 0) throws -> RunwayApproval {
        let data = try runwayFixture(style, slot: slot.id, status: status, revision: revision)
        let project = try JSONDecoder().decode(RunwayProject.self, from: data)
        slot.project = project
        return slot.plan(project)
    }

    @MainActor func testTakeCountsAreIsolatedAndOnlyExtraTakesAreApproved() throws {
        let board = makeBoard()
        let slot = board.slots[1]
        let data = try runwayFixture("新潮", slot: slot.id)
        var fields = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        func plan(_ status: String, existing: Int?, count: Int) throws -> RunwayApproval {
            fields["status"] = status
            fields["take_count"] = existing
            fields["completed_count"] = status == "ready" ? existing : 0
            fields["final_path"] = status == "ready" ? #filePath : ""
            let project = try JSONDecoder().decode(RunwayProject.self, from: JSONSerialization.data(withJSONObject: fields))
            slot.project = project
            slot.takeCount = count
            return slot.plan(project)
        }
        let other = try prepare(board.slots[0], "复古")
        XCTAssertNil(other.payload["count"])
        let first = try plan("idle", existing: 1, count: 3)
        XCTAssertNil(board.issue(for: [other, first]))
        XCTAssertEqual(first.payload["count"] as? Int, 3)
        XCTAssertNil(first.payload["extend_from"])
        slot.takeCount = 2
        XCTAssertNotNil(board.issue(for: [other, first]))
        for status in ["running", "ready"] {
            let extra = try plan(status, existing: 3, count: 10)
            XCTAssertEqual(extra.newCount, 7)
            XCTAssertEqual(extra.payload["extend_from"] as? Int, 3)
            XCTAssertEqual(extra.payload["count"] as? Int, 10)
            XCTAssertTrue(slot.matches(extra))
            _ = try plan(status, existing: 4, count: 10)
            XCTAssertFalse(slot.matches(extra))
        }
        slot.postTitles = false
        let local = try plan("ready", existing: 3, count: 3)
        XCTAssertTrue(slot.matches(local))
        XCTAssertTrue(local.localExport)
        XCTAssertNil(local.payload["extend_from"])
        XCTAssertFalse(slot.matches(try plan("ready", existing: 3, count: 4)))
        slot.postTitles = true
        XCTAssertFalse(slot.matches(try plan("running", existing: 3, count: 3)))
        XCTAssertFalse(slot.matches(try plan("idle", existing: 1, count: 11)))
        XCTAssertFalse(slot.matches(try plan("idle", existing: nil, count: 2)))
    }

    @MainActor func testOnlyCurrentDistinctIdleDraftsCanEnterBatch() async throws {
        let board = makeBoard()
        XCTAssertEqual(board.slots.count, 8)
        let first = board.slots[0], second = board.slots[1]
        let vintage = try prepare(first, "复古")
        let same = try prepare(second, "复古")
        XCTAssertNotNil(board.issue(for: [vintage, same]))
        XCTAssertFalse(board.submit([]))
        for status in ["ready", "running", "failed", "disconnected"] {
            let other = try prepare(second, "新潮", status: status)
            XCTAssertNotNil(board.issue(for: [vintage, other]))
            XCTAssertNil(board.issue(for: [vintage]))
        }
        let modern = try prepare(second, "新潮")
        XCTAssertNil(board.issue(for: [vintage, modern]))
        second.keywords = "未应用"
        XCTAssertNotNil(board.issue(for: [vintage, modern]))
        second.keywords = ""
        second.writer = "未撰写"
        XCTAssertNotNil(board.issue(for: [vintage, modern]))
        second.writer = ""
        second.postTitles = false
        XCTAssertNotNil(board.issue(for: [vintage, modern]))
        let changed = try prepare(second, "新潮", revision: 2)
        XCTAssertFalse(board.submit([vintage, modern]))
        XCTAssertFalse(first.busy)
        XCTAssertNil(board.issue(for: [vintage, changed]))
        XCTAssertEqual(vintage.payload["titles"] as? Bool, true)
        XCTAssertEqual(changed.payload["titles"] as? Bool, false)
        XCTAssertEqual(changed.payload["order"] as? [Int], [2])
        XCTAssertEqual(changed.payload["confirmed"] as? Bool, true)
        XCTAssertEqual(changed.payload["prompt_revision"] as? Int, 2)
        await board.slots[7].refresh()
        XCTAssertTrue(board.slots[7].problem.contains("当前后台不支持"))
        XCTAssertNil(board.slots[7].project)
        XCTAssertEqual(first.project?.styles, ["复古"])
    }

    @MainActor func testThreeSlotsSubmitBeforeAnyResponseAndFinishIndependently() async throws {
        let board = makeBoard()
        let styles = ["复古", "新潮", "新生代"]
        let jobs = try zip(board.slots, styles).map { try prepare($0, $1) }
        let paths = ["/api/v1/studio/tvc/runway/generate", "/api/v1/studio/tvc/runway/slots/2/generate",
                     "/api/v1/studio/tvc/runway/slots/3/generate"]
        XCTAssertTrue(board.submit(jobs))
        XCTAssertFalse(board.submit(jobs))
        defer { RunwayFixtureProtocol.pending = [] }
        for _ in 0..<100 where RunwayFixtureProtocol.pending.count < 3 {
            try await Task.sleep(for: .milliseconds(20))
        }
        let requests = RunwayFixtureProtocol.pending
        XCTAssertEqual(requests.count, 3)
        XCTAssertEqual(Set(requests.compactMap { $0.request.url?.path }), Set(paths))
        let fourth = try prepare(board.slots[3], "原版汉服")
        XCTAssertNil(board.issue(for: [fourth]))
        for request in requests.reversed() {
            let index = try XCTUnwrap(paths.firstIndex(of: request.request.url!.path))
            XCTAssertEqual(request.request.httpMethod, "POST")
            if index == 1 {
                request.respond(Data(#"{"detail":"测试受限"}"#.utf8), status: 409)
            } else {
                request.respond(try runwayFixture(styles[index], slot: index + 1, status: "running"))
            }
        }
        for _ in 0..<100 where board.slots.contains(where: { $0.busy }) {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertEqual(board.slots[0].project?.running, true)
        XCTAssertTrue(board.slots[1].problem.contains("测试受限"))
        XCTAssertEqual(board.slots[2].project?.running, true)
        XCTAssertEqual(board.slots.prefix(3).compactMap { $0.project?.shortStyle }, styles)
        XCTAssertNil(board.issue(for: [fourth]))
    }
}
