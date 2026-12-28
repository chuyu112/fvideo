import Foundation
import XCTest
@testable import FVideoApp

final class SocialPostFileTests: XCTestCase {
    func testAutoPreviewUsesOnlyThisTakesBilingualMovieAndKeepsOriginalForEdits() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: folder) }
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let base = folder.lastPathComponent
        let source = folder.appendingPathComponent(base + "_原片_无字幕.mp4")
        let movie = folder.appendingPathComponent(base + "_成片_中英字幕.mp4")
        let score = folder.appendingPathComponent("配乐.mp4")
        let other = folder.appendingPathComponent("其他_成片_中英字幕.mp4")
        for url in [source, score, other] { try Data("file".utf8).write(to: url) }
        let row: [String: Any] = [
            "id": "job", "index": 1, "region": "台湾", "variant": 1, "duration": 26,
            "title": "测试", "hook": "", "copywriting": "试戴", "video_prompt": "",
            "status": "done", "progress": 100, "cached": true, "detail": "",
            "output_path": source.path, "saved_movie_path": other.path, "scored_video_path": score.path
        ]
        var job = try JSONDecoder().decode(BatchJob.self, from: JSONSerialization.data(withJSONObject: row))
        XCTAssertEqual(job.preferredPlaybackPath, source.path)
        XCTAssertEqual(job.playbackTitle, "播放")
        XCTAssertEqual(job.displayStatus, "字幕版未完整")
        try Data().write(to: movie)
        XCTAssertEqual(job.preferredPlaybackPath, source.path)
        XCTAssertEqual(job.displayStatus, "字幕版未完整")
        try Data("movie".utf8).write(to: movie)
        XCTAssertEqual(job.preferredPlaybackPath, movie.path)
        XCTAssertEqual(job.playbackTitle, "播放")
        XCTAssertEqual(job.displayStatus, "已完成")
        XCTAssertEqual(job.editingSource(forPreview: movie.path), source.path)
        XCTAssertEqual(job.editingSource(forPreview: source.path), source.path)
        XCTAssertEqual(job.editingSource(forPreview: score.path), score.path)
        XCTAssertNil(job.editingSource(forPreview: other.path))
        XCTAssertEqual(job.reviewVideoPath, score.path)
        job.subtitleTracks = [SubtitleDelivery(videoPath: source.path, movieError: "压制失败")]
        XCTAssertEqual(job.displayStatus, "字幕版未完整")
        XCTAssertEqual(job.playbackTitle, "播放")
        XCTAssertEqual(job.deliveryWarning, "压制失败")
        XCTAssertEqual(job.preferredPlaybackPath, source.path)
        job.subtitleTracks = [SubtitleDelivery(videoPath: source.path, savedMoviePath: movie.path)]
        XCTAssertEqual(job.preferredPlaybackPath, movie.path)
        XCTAssertEqual(job.reviewVideoPaths, [movie.path, score.path, source.path])
        XCTAssertEqual(job.reviewTitle(for: source.path), "审无字幕原片")
        XCTAssertEqual(job.reviewTitle(for: movie.path), "审中英字幕成片")
        job.videoReview = try JSONDecoder().decode(VideoReviewReport.self, from: JSONSerialization.data(
            withJSONObject: ["status": "done", "video_path": movie.path]))
        XCTAssertTrue(job.videoReview?.isDone == true)
        job.subtitleTracks?[0].socialCopyError = "缺少发布文案"
        XCTAssertEqual(job.displayStatus, "交付未齐")
        XCTAssertTrue(job.canRepairDelivery)
        XCTAssertEqual(job.deliveryWarning, "缺少发布文案")
        job.subtitleTracks?[0].deliveryError = "目录保存失败"
        XCTAssertTrue(job.deliveryWarning?.contains("目录保存失败") == true)
        job.originalOutputPath = source.path
        job.outputPath = other.path
        XCTAssertNil(job.videoReview)
        XCTAssertFalse(job.canRepairDelivery)
        XCTAssertEqual(job.preferredPlaybackPath, other.path)
        XCTAssertFalse(job.matchesPreviewPath(movie.path))
    }

    func testAutomaticPairSharesOnlyItsOwnSubtitlesAndPost() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        let base = "007_台湾_手镯_v02"
        let folder = root.appendingPathComponent(base)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let urls = ["_原片_无字幕.mp4", "_成片_中英字幕.mp4", "_zh.srt", "_en.srt", "_发布文案.txt"]
            .map { folder.appendingPathComponent(base + $0) }
        for url in urls { try Data("file".utf8).write(to: url) }
        let original = try XCTUnwrap(DeliveryFiles(videoPath: urls[0].path))
        XCTAssertEqual(original.all, urls)
        let final = try XCTUnwrap(DeliveryFiles(videoPath: urls[1].path))
        XCTAssertEqual(final.all, Array(urls.dropFirst()))
        let edit = folder.appendingPathComponent(base + "_Editroom_无字幕.mp4")
        try Data("edit".utf8).write(to: edit)
        XCTAssertEqual(DeliveryFiles(videoPath: edit.path)?.all, [edit])
        try fm.removeItem(at: urls[1])
        XCTAssertNil(DeliveryFiles(videoPath: urls[0].path)?.bilingualMovie)
        XCTAssertEqual(DeliveryFiles(videoPath: urls[0].path)?.en, urls[3])
    }

    func testPathsUseExistingFilesOnlyAndPreserveSpacesAndOrder() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        let names = ["试戴 1.mp4", "试戴 1_zh.srt", "试戴 1_en.srt", "试戴 1_发布文案.txt"]
        let urls = names.map { root.appendingPathComponent($0) }
        for file in urls + [root.appendingPathComponent("试戴 2_zh.srt")] {
            try Data("fixture".utf8).write(to: file)
        }
        let path = urls[0].path
        let all = try XCTUnwrap(DeliveryFiles(videoPath: path))
        XCTAssertEqual(all.folder.path, root.path)
        XCTAssertEqual(all.paths, urls.map(\.path).joined(separator: "\n"))
        try fm.removeItem(at: urls[1])
        try fm.removeItem(at: urls[3])
        let legacy = try XCTUnwrap(DeliveryFiles(videoPath: path))
        XCTAssertEqual(legacy.paths, path + "\n" + urls[2].path)
        try fm.removeItem(at: urls[2])
        XCTAssertEqual(DeliveryFiles(videoPath: path)?.paths, path)
        XCTAssertNil(DeliveryFiles(videoPath: "relative.mp4"))
    }

    func testOnlyTheMatchingVersionInItsOwnFolderIsAvailable() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let first = root.appendingPathComponent("台湾 01")
        let second = root.appendingPathComponent("台湾 02")
        defer { try? fm.removeItem(at: root) }
        for folder in [first, second] {
            try fm.createDirectory(at: folder, withIntermediateDirectories: true)
            try Data("movie".utf8).write(to: folder.appendingPathComponent("試戴.成片.mp4"))
        }
        let video = first.appendingPathComponent("試戴.成片.mp4")
        let post = first.appendingPathComponent("試戴.成片_发布文案.txt")
        try Data("這隻手鐲\n\n#翡翠 #台湾".utf8).write(to: post)
        XCTAssertEqual(SocialPostFile.url(for: video.path), post)
        XCTAssertNil(SocialPostFile.url(for: second.appendingPathComponent(video.lastPathComponent).path))
        let edit = first.appendingPathComponent("試戴.成片_2.mov")
        let editPost = first.appendingPathComponent("試戴.成片_2_发布文案.txt")
        try Data("edit".utf8).write(to: edit)
        XCTAssertNil(SocialPostFile.url(for: edit.path))
        try fm.createSymbolicLink(at: editPost, withDestinationURL: post)
        XCTAssertNil(SocialPostFile.url(for: edit.path))
        try fm.removeItem(at: editPost)
        try Data().write(to: editPost)
        XCTAssertNil(SocialPostFile.url(for: edit.path))
        try Data("新版".utf8).write(to: editPost)
        XCTAssertEqual(SocialPostFile.url(for: edit.path), editPost)
        try fm.removeItem(at: edit)
        XCTAssertNil(SocialPostFile.url(for: edit.path))
        XCTAssertNil(SocialPostFile.url(for: nil))
    }
}
