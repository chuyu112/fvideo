import SwiftUI

/// Offsets use the dimensions of the original, unzoomed picture, in display orientation.
struct PicturePlacement: Equatable {
    var scale: Double = 1
    var x: Double = 0
    var y: Double = 0

    var changed: Bool { self != Self() }

    func adjusted(scale target: Double, dx: Double = 0, dy: Double = 0, inspecting: Bool = false) -> Self {
        let zoom = inspecting ? min(10, max(1, target)) : min(10, max(0.1, target))
        let limit = inspecting ? (zoom - 1) / 2 : (zoom + 1) / 2 - min(0.1, zoom / 2)
        func bounded(_ offset: Double) -> Double {
            min(limit, max(-limit, offset))
        }
        let ratio = inspecting ? zoom / scale : 1
        return Self(scale: zoom, x: bounded(x * ratio + dx), y: bounded(y * ratio + dy))
    }

    func payload(range: Range<Double>?) -> [String: Any] {
        var params: [String: Any] = ["frame_scale": scale, "frame_x": x, "frame_y": y]
        if let range {
            params["start_sec"] = range.lowerBound
            params["end_sec"] = range.upperBound
        }
        return params
    }
}

struct PictureZoomControls: View {
    @Binding var placement: PicturePlacement
    var inspecting = false

    private func scale(to value: Double) {
        placement = placement.adjusted(scale: value, inspecting: inspecting)
    }

    var body: some View {
        let limits = inspecting ? 1.0...10.0 : 0.1...10.0
        HStack(spacing: 8) {
            Button { scale(to: placement.scale - 0.1) } label: { Image(systemName: "minus.magnifyingglass") }
                .disabled(placement.scale <= limits.lowerBound)
                .help("缩小画面")
            Slider(value: Binding(get: { log10(placement.scale) }, set: { scale(to: (pow(10, $0) * 100).rounded() / 100) }), in: log10(limits.lowerBound)...1.0)
                .frame(minWidth: 68).accessibilityLabel("画面缩放")
            Button { scale(to: placement.scale + 0.1) } label: { Image(systemName: "plus.magnifyingglass") }
                .disabled(placement.scale >= limits.upperBound)
                .help("放大画面")
            Text("\(Int((placement.scale * 100).rounded()))%")
                .monospacedDigit().frame(width: 56, alignment: .trailing)
            Button("复位") { placement = PicturePlacement() }
                .disabled(!placement.changed).help("恢复原始大小并居中")
        }
        .controlSize(.small)
    }
}

struct PictureCanvas<Video: View>: View {
    let video: Video
    let aspect: CGFloat
    @Binding var placement: PicturePlacement
    @Binding var inspection: PicturePlacement
    let inspecting: Bool
    let active: Bool
    let interactive: Bool
    let pause: () -> Void
    let togglePlay: () -> Void

    @GestureState private var drag: CGSize = .zero
    @GestureState private var pinch: CGFloat = 1

    private func adjusted(_ movement: CGSize, _ factor: CGFloat, _ canvas: CGSize) -> PicturePlacement {
        let base = inspecting ? inspection : placement
        return base.adjusted(scale: base.scale * factor,
                             dx: movement.width / max(1, canvas.width),
                             dy: movement.height / max(1, canvas.height), inspecting: inspecting)
    }

    private func commit(_ next: PicturePlacement) {
        if inspecting { inspection = next } else { placement = next }
    }

    var body: some View {
        GeometryReader { box in
            let width = min(box.size.width, box.size.height * aspect)
            let size = CGSize(width: width, height: width / aspect)
            let live = adjusted(drag, pinch, size)
            let framing = !active ? PicturePlacement() : (inspecting ? placement : live)
            let zoom = inspecting ? live : PicturePlacement()
            ZStack {
                Color.black
                video
                    .frame(width: size.width * framing.scale, height: size.height * framing.scale)
                    .offset(x: framing.x * size.width, y: framing.y * size.height)
                    .allowsHitTesting(false)
            }
            .frame(width: size.width, height: size.height)
            .clipped()
            .scaleEffect(zoom.scale)
            .offset(x: zoom.x * size.width, y: zoom.y * size.height)
            .frame(width: size.width, height: size.height)
            .clipped()
            .overlay {
                if !inspecting && drag != .zero {
                    Path { path in
                        for part in [1.0 / 3, 2.0 / 3] {
                            path.move(to: CGPoint(x: 0, y: part * size.height))
                            path.addLine(to: CGPoint(x: size.width, y: part * size.height))
                            path.move(to: CGPoint(x: part * size.width, y: 0))
                            path.addLine(to: CGPoint(x: part * size.width, y: size.height))
                        }
                    }.stroke(.white.opacity(0.48), lineWidth: 0.75).allowsHitTesting(false)
                }
            }
            .overlay {
                let canMove = inspecting || (active && interactive)
                Color.clear.contentShape(Rectangle())
                    .onTapGesture(perform: togglePlay)
                    .simultaneousGesture(DragGesture(minimumDistance: 3)
                        .updating($drag) { value, state, _ in state = value.translation }
                        .onChanged { _ in pause() }
                        .onEnded { commit(adjusted($0.translation, 1, size)) },
                        including: canMove ? .all : .subviews)
                    .simultaneousGesture(MagnificationGesture()
                        .updating($pinch) { value, state, _ in state = value }
                        .onChanged { _ in pause() }
                        .onEnded { commit(adjusted(.zero, $0, size)) },
                        including: canMove ? .all : .subviews)
                    .help(inspecting ? "双指缩放，拖动查看细节，不改变成片" : "单击播放或暂停，在画面剪辑中拖动或双指缩放")
            }
            .position(x: box.size.width / 2, y: box.size.height / 2)
        }
    }
}
