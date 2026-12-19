import AVFoundation

/// All preview windows and standalone voice sessions share one playback slot.
@MainActor
enum PreviewPlayback {
    private static var interrupt: (() -> Void)?
    private(set) static var revision: UInt64 = 0

    static func stop() {
        revision &+= 1
        let previous = interrupt
        interrupt = nil
        previous?()
    }

    static func play(_ player: AVPlayer, onPause: @escaping () -> Void = {}) {
        stop()
        interrupt = { [weak player] in
            player?.pause()
            onPause()
        }
        player.play()
    }

    @discardableResult
    static func play(_ player: AVAudioPlayer, onStop: @escaping () -> Void) -> Bool {
        stop()
        guard player.play() else { return false }
        interrupt = { [weak player] in
            player?.stop()
            onStop()
        }
        return true
    }
}

/// Task buttons send commands to the visible preview even when its URL has not changed.
/// A command for a different file waits for that file's player to mount.
@MainActor
final class TaskPreviewCommands {
    private weak var player: AVPlayer?
    private var mountedPath: String?
    private var pendingPath: String?
    private var playbackChanged: ((Bool) -> Void)?

    func clear() {
        pendingPath = nil
        player?.pause()
        player = nil
        mountedPath = nil
        playbackChanged = nil
    }

    func play(_ url: URL) {
        pendingPath = url.standardizedFileURL.path
        if pendingPath != mountedPath { player?.pause() }
        deliver()
    }

    func attach(_ player: AVPlayer, url: URL, onChange: @escaping (Bool) -> Void) {
        self.player = player
        mountedPath = url.standardizedFileURL.path
        playbackChanged = onChange
        deliver()
    }

    func detach(_ old: AVPlayer) {
        guard old === player else { return }
        player = nil
        mountedPath = nil
        playbackChanged = nil
    }

    private func deliver() {
        guard let path = pendingPath, path == mountedPath, let player, let item = player.currentItem else { return }
        pendingPath = nil
        let elapsed = player.currentTime().seconds
        let duration = item.duration.seconds
        if duration.isFinite, duration > 0, elapsed >= duration - 0.02 {
            player.seek(to: .zero, toleranceBefore: .zero, toleranceAfter: .zero)
        }
        let notify = playbackChanged
        PreviewPlayback.play(player) { notify?(false) }
        notify?(true)
    }
}
