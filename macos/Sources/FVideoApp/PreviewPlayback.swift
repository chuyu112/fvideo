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
