import AVFoundation
import SwiftUI
import Combine

/// Isolate playback updates from the large right-hand editing panels.
final class EditPlayhead: ObservableObject {
    @Published var source: URL?
    @Published var position: Double = 0
    @Published var duration: Double = 0
    let seek = PassthroughSubject<Double, Never>()
}

struct EditFilmstrip: View {
    @ObservedObject var vm: AppViewModel
    let url: URL
    @ObservedObject var playhead: EditPlayhead
    var acceptsMaterials = true
    var extraTrackHeight: CGFloat = 0

    var body: some View {
        if playhead.source == url && playhead.duration > 0 {
            TaskFilmstrip(vm: vm, url: url, position: Binding(
                get: { playhead.position },
                set: { playhead.seek.send($0) }
            ), duration: playhead.duration, acceptsMaterials: acceptsMaterials, extraTrackHeight: extraTrackHeight)
        } else {
            ProgressView("正在读取视频时长…")
        }
    }
}

/// The player stays mounted when switching between the picture, audio and subtitle tools.
struct TaskEditTimeline: View {
    @ObservedObject var vm: AppViewModel
    let player: AVPlayer
    let current: Double
    let duration: Double
    let pause: () -> Void
    let seek: (Double) -> Void

    private var start: Double { vm.postCutStartSec }
    private var end: Double { vm.postCutEndSec }

    private func timecode(_ seconds: Double) -> String {
        let ms = Int((min(max(0, seconds), duration) * 1000).rounded())
        return String(format: "%02d:%02d.%03d", ms / 60_000, ms / 1000 % 60, ms % 1000)
    }

    private func jump(_ seconds: Double) {
        pause()
        seek(seconds)
    }

    private func step(_ count: Int) {
        pause()
        player.currentItem?.step(byCount: count)
    }

    var body: some View {
        VStack(spacing: 3) {
            HStack(spacing: 6) {
                Button { step(-1) } label: { Image(systemName: "backward.frame.fill") }
                    .help("上一帧").accessibilityLabel("上一帧")
                Button { step(1) } label: { Image(systemName: "forward.frame.fill") }
                    .help("下一帧").accessibilityLabel("下一帧")
                Spacer(minLength: 0)
                Text("\(timecode(current)) / \(timecode(duration))")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .lineLimit(1).minimumScaleFactor(0.8)
            }
            HStack(spacing: 6) {
                Button("选段开始") {
                    pause()
                    vm.postCutStartSec = min(duration, max(0, current))
                    if start >= end { vm.postCutEndSec = 0 }
                }
                .disabled(current >= duration)
                Button("选段结束") {
                    pause()
                    vm.postCutEndSec = min(duration, max(0, current))
                }
                .disabled(current <= start)
                Spacer(minLength: 0)
                Button("清除选区") {
                    vm.postCutStartSec = 0
                    vm.postCutEndSec = 0
                }
                .disabled(start == 0 && end == 0)
            }
            HStack(spacing: 3) {
                Button("开始 \(timecode(start))") { jump(start) }
                    .help("跳至入点")
                Spacer(minLength: 0)
                Button(end > 0 ? "结束 \(timecode(end))" : "未设结束") { jump(end) }
                    .disabled(end <= 0)
                    .help("跳至出点")
            }
            .buttonStyle(.link)
            .font(.caption.monospacedDigit())
        }
        .controlSize(.small)
        .disabled(duration <= 0 || vm.isPostEditing)
    }
}
