import AVFoundation
import XCTest
@testable import FVideoApp

final class TaskPreviewTests: XCTestCase {
    @MainActor
    func testPauseAndClickSameTaskResumesThenRestartsAtEnd() async throws {
        let base = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let url = base.appendingPathComponent("assets_library/libtv_reference/neutral_gray_2s_9x16.mp4")
        let commands = TaskPreviewCommands()
        let player = AVPlayer(url: url)
        player.isMuted = true
        defer { commands.clear(); PreviewPlayback.stop() }
        let item = try XCTUnwrap(player.currentItem)
        let duration = try await item.asset.load(.duration)
        commands.play(url)
        commands.attach(player, url: url) { _ in }
        XCTAssertEqual(player.rate, 1)
        player.pause()
        let middle = CMTime(seconds: 0.75, preferredTimescale: 600)
        await player.seek(to: middle, toleranceBefore: .zero, toleranceAfter: .zero)
        commands.play(url)
        XCTAssertEqual(player.rate, 1)
        try await Task.sleep(nanoseconds: 250_000_000)
        player.pause()
        XCTAssertGreaterThan(player.currentTime().seconds, 0.75)
        await player.seek(to: duration, toleranceBefore: .zero, toleranceAfter: .zero)
        commands.play(url)
        try await Task.sleep(nanoseconds: 250_000_000)
        XCTAssertEqual(player.rate, 1)
        XCTAssertLessThan(player.currentTime().seconds, 0.75)
        commands.play(url.deletingLastPathComponent().appendingPathComponent("other.mp4"))
        XCTAssertEqual(player.rate, 0)
        commands.detach(player)
        commands.attach(player, url: url) { _ in }
        XCTAssertEqual(player.rate, 0)
    }
}
