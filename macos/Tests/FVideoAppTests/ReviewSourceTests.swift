import Foundation
import XCTest
@testable import FVideoApp

final class ReviewSourceTests: XCTestCase {
    func testSavedEditCannotReviewOrShowVerdictFromEarlierScore() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: folder) }
        let original = folder.appendingPathComponent("原片.mp4")
        let score = folder.appendingPathComponent("配乐.mp4")
        let edit = folder.appendingPathComponent("成片.mp4")
        for url in [original, score, edit] { try Data("fixture".utf8).write(to: url) }
        let row: [String: Any] = [
            "id": "job", "index": 1, "region": "香港", "variant": 1, "duration": 15,
            "title": "测试", "hook": "", "copywriting": "", "video_prompt": "",
            "status": "done", "progress": 100, "cached": false, "detail": "",
            "output_path": original.path, "scored_video_path": score.path,
            "video_review": ["video_path": score.path, "status": "done"],
        ]
        var job = try JSONDecoder().decode(BatchJob.self, from: JSONSerialization.data(withJSONObject: row))
        XCTAssertEqual(job.reviewVideoPath, score.path)
        XCTAssertTrue(job.videoReview?.isDone == true)
        job.originalOutputPath = original.path
        job.outputPath = edit.path
        job.editroomOutputPath = edit.path
        XCTAssertEqual(job.reviewVideoPath, edit.path)
        XCTAssertNil(job.videoReview)
        try fm.removeItem(at: edit)
        XCTAssertNil(job.reviewVideoPath)
        try Data("saved".utf8).write(to: edit)
        try fm.removeItem(at: score)
        XCTAssertEqual(job.reviewVideoPath, edit.path)
        job.videoReview = try JSONDecoder().decode(VideoReviewReport.self, from: JSONSerialization.data(
            withJSONObject: ["video_path": edit.path, "status": "done"]))
        let saved = try JSONDecoder().decode(BatchJob.self, from: JSONEncoder().encode(job))
        XCTAssertEqual(saved.videoReview?.videoPath, edit.path)
        job.outputPath = original.path
        XCTAssertNil(job.videoReview)
        XCTAssertEqual(job.reviewVideoPath, original.path)
    }
}
