import CoreText
import SwiftUI

enum CaptionFonts {
    static let choices = ["黑体", "宋体", "苹方", "楷体", "新青年体", "大黑简繁"]
    private static var registeredRoots: Set<String> = []

    static func registerBundledFonts(projectRoot: URL) {
        let dir = projectRoot.appendingPathComponent("assets_library/fonts", isDirectory: true)
        guard registeredRoots.insert(dir.path).inserted else { return }
        guard let urls = try? FileManager.default.contentsOfDirectory(
            at: dir, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles]
        ) else { return }
        for url in urls where ["ttf", "otf", "ttc"].contains(url.pathExtension.lowercased()) {
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }

    static func previewFontName(for label: String, projectRoot: URL) -> String {
        registerBundledFonts(projectRoot: projectRoot)
        switch label {
        case "宋体": return "Songti SC"
        case "苹方": return "PingFang SC"
        case "楷体": return "Kaiti SC"
        case "新青年体": return "WenYue-XinQingNianTi-NC-W8"
        case "大黑简繁": return "Dream-DaHeiGBT"
        default: return "FZLTZHK--GBK1-0"
        }
    }
}

struct CaptionStyle: Equatable {
    var text = Color.white
    var outline = Color.black
    var width: Double = 4
    var backdrop = Color.black
    var opacity: Double = 0

    private func rgb(_ color: Color) -> String {
        let c = NSColor(color).usingColorSpace(.sRGB) ?? .white
        return "#" + [c.redComponent, c.greenComponent, c.blueComponent].map {
            String(format: "%02X", Int((255 * min(1, max(0, $0))).rounded()))
        }.joined()
    }

    var params: [String: Any] {
        ["subtitle_color": rgb(text), "outline_color": rgb(outline), "outline_width": width,
         "background_color": rgb(backdrop), "background_opacity": opacity]
    }
}

struct CaptionStyleControls: View {
    @Binding var style: CaptionStyle

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                ColorPicker("字色", selection: $style.text, supportsOpacity: false)
                ColorPicker("描边", selection: $style.outline, supportsOpacity: false)
                ColorPicker("背景", selection: Binding(get: { style.backdrop }, set: { color in
                    style.backdrop = color
                    if style.opacity == 0 { style.opacity = 0.6 }
                }), supportsOpacity: false)
                Spacer()
                Button("重置") { style = CaptionStyle() }
            }
            HStack {
                Text("描边粗细").frame(width: 72, alignment: .leading)
                Slider(value: $style.width, in: 0...8, step: 0.5)
                Text(String(format: "%.1f px", style.width)).monospacedDigit().frame(width: 52)
            }
            HStack {
                Text("背景不透明度")
                Slider(value: $style.opacity, in: 0...1, step: 0.05)
                Text(style.opacity.formatted(.percent.precision(.fractionLength(0)))).monospacedDigit().frame(width: 52)
            }
        }.controlSize(.small)
    }
}
