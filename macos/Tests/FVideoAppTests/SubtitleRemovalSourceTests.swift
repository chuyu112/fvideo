import Foundation
import XCTest
@testable import FVideoApp

final class SubtitleRemovalSourceTests: XCTestCase {
    func testPairedVideosAlwaysEditCleanTakeAndLocalFilesNeverApplyToTask() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: folder) }
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let source = folder.appendingPathComponent(folder.lastPathComponent + "_原片_无字幕.mp4")
        let movie = folder.appendingPathComponent(folder.lastPathComponent + "_成片_中英字幕.mp4")
        for url in [source, movie] { try Data("fixture".utf8).write(to: url) }
        let job: [String: Any] = [
            "id": "job", "index": 1, "region": "台湾", "variant": 1, "title": "任务", "hook": "",
            "copywriting": "", "video_prompt": "", "status": "done", "progress": 100,
            "cached": false, "detail": "", "output_path": source.path, "saved_movie_path": movie.path
        ]
        let batch: [String: Any] = [
            "id": "run", "name": "测试", "created_at": "", "status": "done", "model_id": "test",
            "model_name": "Test", "ratio": "9:16", "duration": 10, "resolution": "480p", "concurrency": 1,
            "brand_brief": "", "jobs": [job]
        ]
        let decoded = try JSONDecoder().decode(BatchRecord.self, from: JSONSerialization.data(withJSONObject: batch))
        let bound = SubtitleRemovalSource.task(TaskRowItem(run: decoded, job: decoded.jobs[0]))
        XCTAssertTrue(bound.usesOriginal)
        XCTAssertTrue(bound.canApply)
        XCTAssertEqual(bound.path, source.path)
        XCTAssertFalse(SubtitleRemovalSource.local(path: movie.path).canApply)
        var settings = SubtitleRemovalSettings()
        settings.rect = CGRect(x: 0.05, y: 0.2, width: 0.9, height: 0.1)
        XCTAssertEqual(settings.parameters["rect"] as? [Double], [0.05, 0.2, 0.9, 0.1])
        XCTAssertTrue(JSONSerialization.isValidJSONObject(settings.parameters))
    }
}
