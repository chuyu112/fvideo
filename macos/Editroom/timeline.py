"""FVideo timeline controls for the verified, disposable Editroom source tree."""
from pathlib import Path
import shutil


def adapt(src: Path) -> None:
    def replace(file, old, new):
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise RuntimeError(f"Editroom timeline changed in {file}, verify {old[:55]}")
        path.write_text(text.replace(old, new))

    model = "Model/EditorModel.swift"
    replace(model, """    @Published var selection: Set<UUID> = [] {
        didSet {""", """    @Published var fvideoTrack: UUID?
    @Published var selection: Set<UUID> = [] {
        didSet {
            if selection != oldValue, !selection.isEmpty || mediaSelection.isEmpty { fvideoTrack = nil }""")
    replace(model, "    func load(_ p: Project, url: URL?, offerLocate: Bool = false) {",
            "    func load(_ p: Project, url: URL?, offerLocate: Bool = false) {\n        fvideoTrack = nil")
    replace(model, r"""    func splitAtPlayhead() {
        let t = playhead
        let under = project.clips.filter { $0.start < t && $0.end > t }
        let selected = under.filter { selection.contains($0.id) }
        let targets = project.unlocked(project.linked(Set((selected.isEmpty ? under : selected).map(\.id))))
        guard !targets.isEmpty else { return }
        mutate { p in _ = p.split(ids: targets, at: t) }
    }""", """    func splitAtPlayhead() { fvideoSplitSelection() }""")
    replace(model, """    func split(clip id: UUID, at t: Double) {
        let targets = project.linked([id])
        mutate { p in _ = p.split(ids: targets, at: t) }
    }""", """    func split(clip id: UUID, at t: Double) { fvideoSplit([id], at: t) }""")

    canvas = "UI/TimelineCanvas.swift"
    # Preserve linked drag/trim behavior, but remember which track was clicked for the blade.
    replace(canvas, "        let group = model.project.unlocked(model.project.linked([h.clip.id]))",
            """        defer { model.fvideoTrack = extend ? nil : h.clip.trackID }
        let group = model.project.unlocked(model.project.linked([h.clip.id]))""")
    replace(canvas, "            let group = project.linked([cut.id])", "            let group: Set<UUID> = [cut.id]")
    replace(canvas, 'menu.addItem(ActionItem("Split at Playhead", enabled: t > h.clip.start && t < h.clip.end) { model.splitAtPlayhead() })',
            'menu.addItem(ActionItem("仅分割此片段", enabled: t > h.clip.start && t < h.clip.end) { model.split(clip: h.clip.id, at: t) })')

    panel = "UI/TimelinePanel.swift"
    replace(panel, 'TextAction(title: "Split", help: "Split at Playhead (⌘K)") { model.splitAtPlayhead() }',
            '''TextAction(title: "分割", help: "先点轨道编号或片段，只分割所选范围 (⌘K)") { model.splitAtPlayhead() }
                .disabled(model.fvideoTrack == nil && model.selection.isEmpty)
            Menu { FVideoTrackActions(model: model) } label: {
                Image(systemName: "plus.rectangle.on.rectangle").foregroundStyle(Theme.text)
            }
            .menuStyle(.button).buttonStyle(.plain).fixedSize()
            .help("插入 3 秒图片或同轨追加视频。可先在素材库中选中素材。")''')
    replace(panel, '            .onTapGesture(count: 2) { rename() }',
            '''            .onTapGesture(count: 2) { rename() }
            .onTapGesture { model.fvideoFocus(track.id) }
            .help("单击选中轨道，双击改名，右键插入素材")''')
    replace(panel, '''        .background(Theme.panel)
        .overlay(Hairline(), alignment: .bottom)
        .contextMenu {
            Button(name.isEmpty ? "Name Track…" : "Rename Track…") { rename() }''',
            '''        .background(model.fvideoTrack == track.id ? Theme.accent.opacity(0.22) : Theme.panel)
        .overlay(Hairline(), alignment: .bottom)
        .contextMenu {
            Button("仅分割这条轨道") {
                let ids = Set(model.project.clips.filter { $0.trackID == track.id }.map(\\.id))
                model.fvideoSplit(ids, at: model.playhead)
            }.disabled(track.locked)
            if track.kind == .video {
                FVideoTrackActions(model: model, trackID: track.id).disabled(track.locked)
            }
            Divider()
            Button(name.isEmpty ? "Name Track…" : "Rename Track…") { rename() }''')

    preview = "UI/PreviewView.swift"
    replace(preview, "    @State private var zoom: Double?",
            '''    @State private var zoom: Double?
    @AppStorage("fvideo.previewAlignment") private var fvideoAlignment = "auto"''')
    replace(preview, "    @Binding var zoom: Double?",
            '''    @Binding var zoom: Double?
    @AppStorage("fvideo.previewAlignment") private var fvideoAlignment = "auto"''')
    replace(preview, "                let viewer = picture(w: w, h: h)",
            '''                let viewer = picture(w: w, h: h)
                let left = fvideoAlignment == "left" || (fvideoAlignment == "auto" && aspect < 1)''')
    replace(preview, '.position(x: geo.size.width / 2, y: geo.size.height / 2)',
            '.position(x: left ? w / 2 : geo.size.width / 2, y: geo.size.height / 2)')
    replace(preview, 'viewer.frame(minWidth: geo.size.width, minHeight: geo.size.height)',
            'viewer.frame(minWidth: geo.size.width, minHeight: geo.size.height, alignment: left ? .leading : .center)')
    replace(preview, r'                    ForEach(Self.zooms, id: \.0) { item in',
            r'''                    Picker("预览位置", selection: $fvideoAlignment) {
                        Text("竖屏靠左，横屏居中").tag("auto")
                        Text("靠左").tag("left")
                        Text("居中").tag("center")
                    }
                    Divider()
                    ForEach(Self.zooms, id: \.0) { item in''')
    replace(preview, '.help("Viewer zoom")', '.help("预览位置和缩放")')
    shutil.copyfile(Path(__file__).with_name("FVideoTimeline.swift"), src / "Model/FVideoTimeline.swift")
