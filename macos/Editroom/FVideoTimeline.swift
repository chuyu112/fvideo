import SwiftUI
import UniformTypeIdentifiers

extension EditorModel {
    func fvideoFocus(_ track: UUID) {
        let clear = fvideoTrack == track && selection.isEmpty
        selection = []
        releaseCaptions()
        // A picked library asset is an input to the track's Insert/Append menu.
        if mediaSelection.count != 1 { clearMediaPicks() }
        fvideoTrack = clear ? nil : track
    }

    func fvideoSplitSelection() {
        guard fvideoTrack != nil || !selection.isEmpty else {
            importError = "先点轨道编号或选中要分割的片段，再按 ⌘K。"
            return
        }
        let ids = project.clips.filter { clip in
            (fvideoTrack == nil || fvideoTrack == clip.trackID) &&
            (selection.isEmpty || selection.contains(clip.id))
        }.map(\.id)
        fvideoSplit(Set(ids), at: playhead)
    }

    func fvideoSplit(_ ids: Set<UUID>, at time: Double) {
        let targets = project.fvideoSplittable(ids, at: time)
        guard !targets.isEmpty else { return }
        let trackOnly = selection.isEmpty
        let tracks = Set(targets.compactMap { project.clip($0)?.trackID })
        var right: Set<UUID> = []
        mutate { right = $0.fvideoSplitOnly(targets, at: time) }
        // A click selects a linked A/V pair for dragging. A picture-only cut
        // must not leave its uncut sound selected for the next Delete command.
        clearMediaPicks()
        selection = trackOnly ? [] : right
        fvideoTrack = tracks.count == 1 ? tracks.first : nil
    }

    func fvideoAdd(_ kind: MediaKind, on requestedTrack: UUID? = nil) {
        guard let id = requestedTrack ?? fvideoTrack ?? project.videoTracks.first?.id,
              project.fvideoAcceptsMedia(on: id) else {
            importError = "请先选中可见且未锁定的画面轨道，字幕轨只用于文字。"
            return
        }
        let instant = project.snapFrame(playhead)
        func place(_ asset: MediaAsset) {
            guard project.fvideoAcceptsMedia(on: id), asset.kind == kind, project.asset(asset.id) != nil else {
                importError = "所选素材或目标轨道已改变，请重新选择。"
                return
            }
            if kind == .image {
                let still = Clip(trackID: id, kind: .image, assetID: asset.id, start: instant, duration: 3)
                mutate { $0.fvideoInsertStill(still) }
                selection = [still.id]
            } else {
                let start = project.clips.filter { $0.trackID == id }.map(\.end).max() ?? 0
                let payload = DragPayload.asset(asset.id)
                let audio = project.fvideoAudioTrack(start: start, duration: payloadDuration(payload))
                insert(makeClips(payload, at: start, videoTrack: id, audioTrack: audio))
            }
            fvideoTrack = id
        }
        if mediaSelection.count == 1, let asset = project.asset(mediaSelection.first), asset.kind == kind {
            place(asset)
            return
        }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = kind == .image ? [.image] : [.movie]
        panel.prompt = kind == .image ? "插入 3 秒图片" : "追加到轨道末尾"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        importFiles([url], offerMatch: false) { assets in
            if let asset = assets.first { place(asset) }
        }
    }
}

extension Project {
    func fvideoAcceptsMedia(on id: UUID) -> Bool {
        guard let track = track(id), track.kind == .video, !track.locked, !track.hidden else { return false }
        if ["字幕", "中文字幕", "英文字幕"].contains(track.name ?? "") { return false }
        let contents = clips.filter { $0.trackID == id }
        return contents.isEmpty || contents.contains { $0.kind != .text }
    }

    func fvideoAudioTrack(start: Double, duration: Double) -> UUID {
        // Appending to a muted or non-solo track would silence the new clip.
        audioTracks.first { track in
            !track.locked && isAudible(track) && !clips.contains {
                $0.trackID == track.id && $0.start < start + duration - 1e-6 && $0.end > start + 1e-6
            }
        }?.id ?? TrackToken.newAudio
    }

    func fvideoSplittable(_ ids: Set<UUID>, at time: Double) -> Set<UUID> {
        let epsilon = 0.5 / fps
        return Set(clips.filter {
            ids.contains($0.id) && !isLocked($0.trackID) && time > $0.start + epsilon && time < $0.end - epsilon
        }.map(\.id))
    }

    // The upstream unlink() also rewrites locked partners. Only update unlocked clips.
    private mutating func fvideoDetach(_ ids: Set<UUID>) {
        let affected = unlocked(linked(ids))
        for i in clips.indices where affected.contains(clips[i].id) { clips[i].linkID = nil }
    }

    // A partial cut releases only this affected pair. Complete pairs retain both links.
    @discardableResult
    mutating func fvideoSplitOnly(_ ids: Set<UUID>, at time: Double) -> Set<UUID> {
        let partners = linked(ids).subtracting(ids)
        if !partners.isEmpty { fvideoDetach(partners) }
        return split(ids: ids, at: time)
    }

    mutating func fvideoInsertStill(_ still: Clip) {
        let track = still.trackID
        guard fvideoAcceptsMedia(on: track) else { return }
        let ids = Set(clips.filter { $0.trackID == track }.map(\.id))
        let cuts = fvideoSplittable(ids, at: still.start)
        // Snap a near-boundary insertion to that edge instead of leaving an overlapping sliver.
        var picture = still
        if cuts.isEmpty, let edge = clips.first(where: {
            $0.trackID == track && $0.start < still.start && $0.end > still.start
        }) {
            picture.start = still.start - edge.start < edge.end - still.start ? edge.start : edge.end
        }
        fvideoSplitOnly(cuts, at: picture.start)
        let shifted = Set(clips.filter { $0.trackID == track && $0.start >= picture.start }.map(\.id))
        fvideoDetach(shifted)
        for i in clips.indices where shifted.contains(clips[i].id) { clips[i].start += picture.duration }
        clips.append(picture)
    }
}

struct FVideoTrackActions: View {
    @ObservedObject var model: EditorModel
    var trackID: UUID? = nil
    var body: some View {
        Button("插入 3 秒图片，原声连续") { model.fvideoAdd(.image, on: trackID) }
        Button("同轨追加视频") { model.fvideoAdd(.video, on: trackID) }
    }
}
