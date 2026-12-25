import Foundation
import XCTest
@testable import FVideoApp

/// Never send a test to a running Studio. Only the synthetic host is intercepted.
private final class ReturnFixture: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { request.url?.host == "editroom-test.invalid" }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        do {
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.url?.path, "/api/v1/studio/batches/run1/jobs/job1/post-edit")
            let root = URL(fileURLWithPath: try XCTUnwrap(ProcessInfo.processInfo.environment["FVIDEO_ROOT"]))
            let data = try Data(contentsOf: root.appendingPathComponent("result.json"))
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
}

final class EditroomHandoffTests: XCTestCase {
    @MainActor func testReturnTargetsOpenedTaskOnceAndRejectsStaleVersion() async throws {
        let fm = FileManager.default
        let base = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let folder = base.appendingPathComponent("workspace/fvideo_app/editroom/" + String(repeating: "a", count: 64))
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: base) }
        let server = base.appendingPathComponent("server")
        try fm.createDirectory(at: server, withIntermediateDirectories: true)
        try Data().write(to: server.appendingPathComponent("app.py"))
        let env = ProcessInfo.processInfo.environment
        setenv("FVIDEO_ROOT", base.path, 1)
        setenv("FVIDEO_SERVER_URL", "http://editroom-test.invalid", 1)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ReturnFixture.self]
        defer {
            for key in ["FVIDEO_ROOT", "FVIDEO_SERVER_URL"] {
                if let value = env[key] { setenv(key, value, 1) } else { unsetenv(key) }
            }
        }
        let vm = AppViewModel(runwayScoringOnly: true, apiSession: URLSession(configuration: config))
        XCTAssertEqual(vm.serverBaseURL.host, "editroom-test.invalid")
        let original = base.appendingPathComponent("source.mp4")
        let saved = base.appendingPathComponent("result.mp4")
        let room = folder.appendingPathComponent("test.room")
        for file in [original, saved, room] { try Data("fixture".utf8).write(to: file) }
        let link = EditroomLink(token: UUID(), hostPID: getpid(), title: "测试", document: room.lastPathComponent)
        try JSONEncoder().encode(link).write(to: EditroomLink.location(room))
        XCTAssertNil(EditroomLink.read(room)?.handoffVersion)
        let job: [String: Any] = ["id": "job1", "index": 1, "region": "香港", "variant": 0, "duration": 15,
                                  "title":"测试", "hook":"", "copywriting":"繁體", "video_prompt":"",
                                  "status":"done", "progress":100, "cached":false, "detail":"", "output_path":original.path]
        var batch: [String: Any] = ["id":"run1", "status":"done", "name":"测试", "created_at":"2026-12-15T00:00:00Z",
                                    "model_id":"fixture", "model_name":"fixture", "ratio":"9:16", "duration":15,
                                    "resolution":"480p", "concurrency":1, "brand_brief":"", "jobs":[job]]
        vm.batches = [try JSONDecoder().decode(BatchRecord.self, from: JSONSerialization.data(withJSONObject: batch))]
        var edited = job
        edited["saved_movie_path"] = saved.path
        edited["output_path"] = saved.path
        edited["editroom_output_path"] = saved.path
        edited["editroom_project_path"] = room.path
        batch["jobs"] = [edited]
        try JSONSerialization.data(withJSONObject: ["batch":batch]).write(to: base.appendingPathComponent("result.json"))
        var version = vm.batches[0].jobs[0]
        version.scoredVideoPath = saved.path
        version.subtitleZhPath = base.appendingPathComponent("old_zh.srt").path
        try Data("old".utf8).write(to: URL(fileURLWithPath: version.subtitleZhPath!))
        XCTAssertEqual(vm.editroomSubtitles(for: original.path, job: version, mode: .automatic).0?.path, version.subtitleZhPath)
        XCTAssertNil(vm.editroomSubtitles(for: saved.path, job: version, mode: .automatic).0)
        let alt = base.appendingPathComponent("result_zh.srt")
        try Data("alternate".utf8).write(to: alt)
        version.burnedSubtitleMode = "中英字幕"
        XCTAssertNil(vm.editroomSubtitles(for: original.path, job: version, mode: .automatic).0)
        XCTAssertNotNil(vm.editroomSubtitles(for: original.path, job: version, mode: .captions).0)
        version.burnedSubtitleMode = "无字幕"
        XCTAssertNotNil(vm.editroomSubtitles(for: original.path, job: version, mode: .automatic).0)
        version.burnedSubtitleMode = nil
        version.subtitleAssPath = "current.ass"
        XCTAssertEqual(vm.editroomSubtitles(for: saved.path, job: version, mode: .automatic).0?.path, alt.path)
        XCTAssertNil(vm.editroomSubtitles(for: original.path, job: version, mode: .automatic).0)
        try EditroomLink.bind(room, run: "run1", job: "job1")
        try EditroomLink.bind(room, run: "run1", job: "job1")
        XCTAssertThrowsError(try EditroomLink.bind(room, run: "run2", job: "job1"))
        let request = EditroomLink.Request(action: .save, projectSHA256: try EditroomLink.projectDigest(room))
        let session = EditroomSession(run: "run1", job: "job1", project: room, expectedOutput: original.path)
        vm.editroomSessions[link.token] = session
        let ticket = EditroomLink.Ticket(id: UUID(), project: room)
        let signal = Notification(name: EditroomLink.signal, object: link.token.uuidString,
                                  userInfo: ["ticket": ticket.id.uuidString])
        try Data("movie".utf8).write(to: ticket.movie)
        try JSONEncoder().encode(EditroomLink.Action.save).write(to: ticket.request)
        await vm.handleEditroom(signal)
        let legacy = try JSONDecoder().decode(EditroomLink.Reply.self, from: Data(contentsOf: ticket.reply))
        XCTAssertTrue(legacy.error?.contains("旧版") == true)
        XCTAssertTrue(fm.fileExists(atPath: ticket.movie.path))
        try fm.removeItem(at: ticket.reply)
        try JSONEncoder().encode(request).write(to: ticket.request)
        await vm.handleEditroom(signal)
        let result = try JSONDecoder().decode(EditroomLink.Reply.self, from: Data(contentsOf: ticket.reply))
        XCTAssertNil(result.error)
        XCTAssertEqual(result.output, saved.path)
        XCTAssertEqual(vm.previewVideoPath, saved.path)
        XCTAssertEqual(vm.batches.first?.jobs.first?.editroomProjectPath, room.path)
        XCTAssertEqual(vm.editroomSessions[link.token]?.expectedOutput, saved.path)
        XCTAssertFalse(fm.fileExists(atPath: ticket.movie.path))
        XCTAssertTrue(fm.fileExists(atPath: original.path))
        try fm.removeItem(at: ticket.reply)
        await vm.handleEditroom(signal)
        XCTAssertFalse(fm.fileExists(atPath: ticket.reply.path))
        try Data("changed project".utf8).write(to: room, options: .atomic)
        try Data("movie".utf8).write(to: ticket.movie)
        try JSONEncoder().encode(request).write(to: ticket.request)
        await vm.handleEditroom(signal)
        let changed = try JSONDecoder().decode(EditroomLink.Reply.self, from: Data(contentsOf: ticket.reply))
        XCTAssertTrue(changed.error?.contains("渲染后") == true)
        XCTAssertTrue(fm.fileExists(atPath: ticket.movie.path))
        try fm.removeItem(at: ticket.reply)
        vm.editroomSessions[link.token] = session
        try JSONEncoder().encode(request).write(to: ticket.request)
        await vm.handleEditroom(signal)
        let stale = try JSONDecoder().decode(EditroomLink.Reply.self, from: Data(contentsOf: ticket.reply))
        XCTAssertNotNil(stale.error)
        XCTAssertFalse(vm.isPostEditing)
    }
}
