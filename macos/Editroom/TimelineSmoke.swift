// Minimal headless shell for scripts/test_editroom_timeline.sh. The script
// pulls the timeline mutations and selection observer from Editroom itself.
import SwiftUI

struct Equalizer: Codable, Hashable { var active = false }
struct ColorGrade: Codable, Hashable {}
struct MediaFolder: Codable, Hashable {}
struct CaptionTrack: Codable, Hashable {}
struct CaptionFix: Codable, Hashable {}
enum MagicHistory { struct Entry: Codable, Hashable {} }
// DRAG PAYLOAD

@MainActor final class EditorModel: ObservableObject {
    var project: Project
    var importError: String?
    var fvideoTrack: UUID?
    var playhead = 0.0
    var mediaSelection = Set<UUID>()
    var folderSelection = Set<String>()
    var incomingSelection = Set<UUID>()
    var captionSelection = Set<String>()
    var captionsFocused = false
    // INSERT UPSTREAM

    init(_ project: Project) { self.project = project }
    func mutate(_ edit: (inout Project) -> Void) {
        edit(&project)
        project.sanitize()
        let valid = selection.intersection(project.clips.map(\.id))
        if valid != selection { selection = valid }
    }
    func deleteSelectedCaptions() { fatalError("Unexpected caption deletion") }
    func importFiles(_ urls: [URL], offerMatch: Bool, then: (([MediaAsset]) -> Void)?) {
        fatalError("The preselected media was lost")
    }
}

@main enum TimelineSmoke {
    @MainActor static func main() {
        var p = Project()
        let v = p.videoTracks[0].id, a = p.audioTracks[0].id
        let link = UUID()
        let video = Clip(trackID: v, kind: .video, start: 0, duration: 10, linkID: link)
        let audio = Clip(trackID: a, kind: .audio, start: 0, duration: 10, linkID: link)
        let zh = Clip(trackID: p.videoTracks[1].id, kind: .text, start: 1, duration: 8)
        let en = Clip(trackID: p.addTrack(.video), kind: .text, start: 2, duration: 6)
        p.videoTracks[1].rename("中文字幕")
        p.videoTracks[2].rename("英文字幕")
        p.clips = [video, audio, zh, en]
        let picture = MediaAsset(path: "image.png", name: "image", kind: .image, duration: 0,
                                 width: 200, height: 200, fps: 0, hasAudio: false)
        let movie = MediaAsset(path: "film.mp4", name: "film", kind: .video, duration: 2,
                               width: 360, height: 640, fps: 30, hasAudio: true)
        p.assets = [picture, movie]

        let model = EditorModel(p)
        model.playhead = 3
        model.splitAtPlayhead()
        precondition(model.project == p && model.importError != nil)
        model.selection = p.linked([video.id])
        model.fvideoTrack = v
        model.splitAtPlayhead()
        precondition(model.selection.count == 1 && !model.selection.contains(audio.id))
        model.playhead = 6
        model.splitAtPlayhead()
        precondition(model.project.clips.filter { $0.trackID == v }.count == 3)
        model.deleteSelection(ripple: false)
        precondition(model.project.clip(audio.id)?.duration == 10)
        precondition(model.project.clip(zh.id) == zh && model.project.clip(en.id) == en)

        let both = EditorModel(p)
        both.selection = [audio.id, video.id]
        both.playhead = 4
        both.splitAtPlayhead()
        precondition(both.selection.count == 2 && both.project.linked(both.selection) == both.selection)
        let linkedRight = both.project.clips.filter { both.selection.contains($0.id) }
        precondition(linkedRight[0].linkID != nil && linkedRight[0].linkID == linkedRight[1].linkID)

        let header = EditorModel(p)
        header.fvideoFocus(a)
        header.playhead = 3
        header.splitAtPlayhead()
        header.playhead = 5
        header.splitAtPlayhead()
        precondition(header.selection.isEmpty && header.project.clip(video.id)?.duration == 10)
        precondition(header.project.clips.filter { $0.trackID == a }.count == 3)

        let locked = EditorModel(p)
        locked.project.audioTracks[0].locked = true
        locked.split(clip: audio.id, at: 5)
        precondition(locked.project.clip(audio.id) == audio)
        locked.mediaSelection = [picture.id]
        locked.fvideoFocus(v)
        precondition(locked.mediaSelection == [picture.id])
        locked.playhead = 4
        locked.fvideoAdd(.image)
        let sequence = locked.project.clips.filter { $0.trackID == v }.sorted { $0.start < $1.start }
        precondition(sequence.map(\.start) == [0,4,7] && sequence.map(\.duration) == [4,3,6])
        precondition(sequence[2].sourceStart == 4 && locked.project.clip(audio.id) == audio)
        precondition(locked.project.clip(zh.id) == zh && locked.project.clip(en.id) == en)

        let append = EditorModel(p)
        append.project.audioTracks[0].muted = true
        append.fvideoFocus(v)
        append.mediaSelection = [movie.id]
        append.fvideoAdd(.video)
        let added = append.project.clips.filter { $0.assetID == movie.id }
        precondition(added.count == 2 && added[0].trackID == v && added[1].trackID == p.audioTracks[1].id)
        precondition(added[0].linkID != nil && added[0].linkID == added[1].linkID)
        precondition(added.allSatisfy { $0.start == 10 && $0.duration == 2 })
        precondition(append.project.clip(video.id) == video && append.project.clip(audio.id) == audio)

        let subtitle = EditorModel(p)
        subtitle.selection = [en.id]
        subtitle.fvideoTrack = en.trackID
        subtitle.mediaSelection = [picture.id]
        subtitle.selection = [] // MediaStore's clickMedia handler
        precondition(subtitle.fvideoTrack == en.trackID)
        subtitle.playhead = 5
        subtitle.fvideoAdd(.image)
        subtitle.fvideoAdd(.video, on: zh.trackID)
        precondition(subtitle.project == p && subtitle.importError != nil)
        print("PASS: selected and linked cuts, repeat cuts, delete, isolated audio, locked tracks, still insertion, same-track append and subtitle protection")
    }
}
