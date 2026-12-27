import XCTest
@testable import FVideoApp

private final class VideoTaskListFixture: URLProtocol {
    @MainActor static var requests: [URLRequest] = []
    @MainActor static var reply: Data = Data()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        Task { @MainActor in
            Self.requests.append(request)
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Self.reply)
            client?.urlProtocolDidFinishLoading(self)
        }
    }
}

final class VideoTaskRefreshTests: XCTestCase {
    private let task = "shj_20261227_214000_abcdef"

    func testExternalTaskArrivesInIdleWindow() {
        for event in ["node_start", "plan_progress", "plan_ready", "job_update", "run_completed", "run_escalated"] {
            XCTAssertTrue(VideoTaskRefresh.needsSnapshot(event: event, runID: task, node: "", known: false))
            XCTAssertFalse(VideoTaskRefresh.needsSnapshot(event: event, runID: task, node: "", known: true))
        }
    }

    func testSubmittingAnExistingDraftRestartsDisplayUpdates() {
        XCTAssertTrue(VideoTaskRefresh.needsSnapshot(event: "node_start", runID: task, node: "produce_videos", known: true))
        XCTAssertFalse(VideoTaskRefresh.needsSnapshot(event: "studio_stage", runID: task, node: "", known: false))
    }

    func testUnrelatedOrInvalidRunDoesNotFetch() {
        for id in ["", "shj_", "shj_../other", "shj_/secret", "tvc_1", "bgm_1"] {
            XCTAssertFalse(VideoTaskRefresh.needsSnapshot(event: "node_start", runID: id, node: "", known: false))
        }
    }

    @MainActor func testManualRefreshDiscoversSevenExternalTasksAndPreservesSelectionOnError() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [VideoTaskListFixture.self]
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let vm = AppViewModel(runwayScoringOnly: true, apiSession: session)
        let records: [[String: Any]] = (1...8).map { n in
            ["id": "shj_\(n)", "name": "Studio \(n)", "status": "done", "jobs": [],
             "created_at": "2026-12-27T10:00:0\(n)Z", "model_id": "test", "model_name": "Test",
             "ratio": "9:16", "resolution": "480p", "duration": 26, "concurrency": 1, "brand_brief": ""]
        }
        VideoTaskListFixture.requests = []
        VideoTaskListFixture.reply = try JSONSerialization.data(withJSONObject: ["batches": [records[0]]])
        await vm.loadBatches()
        XCTAssertEqual(vm.currentBatch?.id, "shj_1")
        VideoTaskListFixture.reply = try JSONSerialization.data(withJSONObject: ["batches": Array(records.reversed())])
        await vm.loadBatches(manual: true)
        XCTAssertEqual(vm.batches.count, 8)
        XCTAssertEqual(vm.batches.first?.id, "shj_8")
        XCTAssertEqual(vm.currentBatch?.id, "shj_1")
        XCTAssertFalse(vm.isRefreshingTasks)
        XCTAssertFalse(vm.bannerIsError)
        VideoTaskListFixture.reply = Data("{}".utf8)
        await vm.loadBatches(manual: true)
        XCTAssertEqual(vm.batches.count, 8)
        XCTAssertTrue(vm.bannerIsError)
        XCTAssertFalse(vm.isRefreshingTasks)
        XCTAssertEqual(VideoTaskListFixture.requests.count, 3)
        for req in VideoTaskListFixture.requests {
            XCTAssertEqual(req.httpMethod, "GET")
            XCTAssertEqual(req.url?.path, "/api/v1/studio/batches")
            XCTAssertTrue(req.url?.query?.contains("offset=0") == true)
            XCTAssertEqual(req.cachePolicy, .reloadIgnoringLocalCacheData)
        }
    }
}
