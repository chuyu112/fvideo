import AVFoundation
import AppKit
import SwiftUI

// MARK: - Video Poster Thumbnail Cache (async, non-blocking)

private final class DeckVideoPosterCache {
    static let shared = DeckVideoPosterCache()
    private let cache = NSCache<NSString, NSImage>()

    private init() {
        cache.countLimit = 120
    }

    func image(for path: String) -> NSImage? {
        cache.object(forKey: path as NSString)
    }

    func load(path: String) async -> NSImage? {
        if let hit = cache.object(forKey: path as NSString) {
            return hit
        }
        let generatedCG: CGImage? = await Task.detached(priority: .userInitiated) {
            let url = URL(fileURLWithPath: path)
            let asset = AVURLAsset(url: url)
            let generator = AVAssetImageGenerator(asset: asset)
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: 640, height: 640)
            let sampleTimes = [
                CMTime(seconds: 0.6, preferredTimescale: 600),
                CMTime(seconds: 0.1, preferredTimescale: 600),
                .zero,
            ]
            for t in sampleTimes {
                if let cg = try? generator.copyCGImage(at: t, actualTime: nil) {
                    return cg
                }
            }
            return nil
        }.value
        guard let cg = generatedCG else { return nil }
        let nsImage = NSImage(cgImage: cg, size: NSSize(width: cg.width, height: cg.height))
        cache.setObject(nsImage, forKey: path as NSString)
        return nsImage
    }
}

private struct DeckVideoPosterView: View {
    let path: String
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            if let img = image ?? DeckVideoPosterCache.shared.image(for: path) {
                Image(nsImage: img)
                    .resizable()
                    .scaledToFill()
                    .blur(radius: 14)
                    .opacity(0.32)
                Image(nsImage: img)
                    .resizable()
                    .scaledToFit()
            } else {
                LinearGradient(
                    colors: [Color.indigo.opacity(0.20), Color.teal.opacity(0.16)],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
                ProgressView()
                    .controlSize(.mini)
            }
        }
        .clipped()
        .task(id: path) {
            image = await DeckVideoPosterCache.shared.load(path: path)
        }
    }
}

// MARK: - 4x2 Eight-Card Desktop Playing-Card Grid ("卡片")

struct TaskDeckView: View {
    let rows: [TaskRowItem]
    @ObservedObject var vm: AppViewModel
    @Binding var selectedTaskID: String?
    let copiedDraftID: String?
    let editableJob: (TaskRowItem) -> BatchJob
    let jobBinding: (TaskRowItem) -> Binding<BatchJob>
    let hasUnsavedEdits: (TaskRowItem) -> Bool
    let hasCopyEdits: (TaskRowItem) -> Bool
    let canDelete: (TaskRowItem) -> Bool
    let canReview: (TaskRowItem) -> Bool
    let onSaveEdits: (TaskRowItem) -> Void
    let onRewriteStoryboard: (TaskRowItem) -> Void
    let onDiscardEdits: (TaskRowItem) -> Void
    let onReviewInDirector: (TaskRowItem) -> Void
    let onSelectOutfit: (TaskRowItem, WardrobeOutfit?) -> Void
    let onPlay: (TaskRowItem, String) -> Void
    let onZoomVideo: (TaskRowItem, String) -> Void
    let onReveal: (String) -> Void
    let onRetrySingle: (TaskRowItem) -> Void
    let onDeleteSingle: (TaskRowItem) -> Void
    let onOpenPostEdit: (TaskRowItem) -> Void
    @State private var pendingEdit: TaskRowItem?
    let onRegenerateCopy: (TaskRowItem, String?, Bool) -> Void
    let onRecreateHistory: (TaskRowItem) -> Void

    @State private var inspectingTaskID: String?
    @State private var inspectFlipped = false
    @State private var hoveredID: String?

    private var inspectingRow: TaskRowItem? {
        guard let id = inspectingTaskID else { return nil }
        return rows.first(where: { $0.id == id })
    }

    var body: some View {
        GeometryReader { geo in
            let gridSpacing: CGFloat = 10
            let leadingPad: CGFloat = 2
            let trailingPad: CGFloat = 10 // Leave breathing room for the macOS scrollbar
            // Leave room for the TVC model names and all three action buttons.
            let available = geo.size.width - leadingPad - trailingPad
            let tvcColumns = Int((available + gridSpacing) / (190 + gridSpacing))
            let colsCount = rows.contains(where: { $0.run.isRunway })
                ? min(4, max(1, tvcColumns)) : (geo.size.width >= 600 ? 4 : 2)
            let verticalPad: CGFloat = 6
            let usableWidth = max(240, geo.size.width - leadingPad - trailingPad - gridSpacing * CGFloat(colsCount - 1))
            let cardWidth = floor(usableWidth / CGFloat(colsCount))
            let cardHeight = max(255, min(365, floor((geo.size.height - verticalPad * 2 - gridSpacing) / 2.0)))
            let columns = Array(repeating: GridItem(.fixed(cardWidth), spacing: gridSpacing, alignment: .top), count: colsCount)

            ScrollViewReader { proxy in
                ScrollView {
                    LazyVGrid(columns: columns, alignment: .leading, spacing: gridSpacing) {
                        ForEach(rows) { row in
                            playingCardTile(row, cardWidth: cardWidth, cardHeight: cardHeight)
                                .id(row.id)
                        }
                    }
                    .padding(.vertical, verticalPad)
                    .padding(.leading, leadingPad)
                    .padding(.trailing, trailingPad)
                }
                .onChange(of: copiedDraftID) { id in
                    if let id {
                        withAnimation(.easeInOut(duration: 0.25)) {
                            proxy.scrollTo(id, anchor: .top)
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .sheet(
            isPresented: Binding(
                get: { inspectingRow != nil },
                set: { if !$0 { inspectingTaskID = nil; inspectFlipped = false } }
            ),
            onDismiss: {
                if let row = pendingEdit { onOpenPostEdit(row) }
                pendingEdit = nil
            }
        ) {
            if let row = inspectingRow {
                inspectorSheet(row)
            }
        }
    }

    // MARK: - Single Playing-Card Tile (1 of 8 on screen)

    private func playingCardTile(_ row: TaskRowItem, cardWidth: CGFloat, cardHeight: CGFloat) -> some View {
        let job = editableJob(row)
        let accent = statusAccent(for: row)
        let settings = vm.videoSettings(for: row.run, job: job)
        let isBusy = row.run.isActive || vm.isPostEditing
        let hasUnsaved = row.run.isScriptBatch && hasUnsavedEdits(row)
        let isSelected = selectedTaskID == row.id
        let isHovered = hoveredID == row.id
        let playableVideo = playableVideoPath(for: job)
        let errText = (job.error ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let statusLabel = row.run.isHistory ? "历史" : row.statusLabel
        let artWidth = max(80, cardWidth - 18)
        let artHeight = max(108, min(158, floor(cardHeight * 0.43))) - (row.run.isRunway ? 22 : 0)

        return VStack(alignment: .leading, spacing: 0) {
            // Card top rarity / status ribbon
            LinearGradient(
                colors: [accent.opacity(0.85), accent.opacity(0.35), accent.opacity(0.75)],
                startPoint: .leading,
                endPoint: .trailing
            )
            .frame(height: 3.5)

            VStack(alignment: .leading, spacing: 6) {
                // Row 1: #Index + Region + Duration + Status pill
                HStack(spacing: 4) {
                    Text("#\(job.index)")
                        .font(.system(size: 10.5, weight: .bold).monospacedDigit())
                        .foregroundColor(.secondary)
                    Text(job.region)
                        .font(.system(size: 10, weight: .bold))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1.5)
                        .background(Color.accentColor.opacity(0.14))
                        .foregroundColor(.accentColor)
                        .clipShape(Capsule())
                        .lineLimit(1)
                    if !job.isDrafting || job.duration != nil {
                        Text("\(settings.duration)s")
                            .font(.system(size: 9.5, weight: .semibold).monospacedDigit())
                            .foregroundColor(.purple)
                    }
                    Spacer(minLength: 2)
                    Text(statusLabel)
                        .font(.system(size: 9.5, weight: .bold))
                        .padding(.horizontal, 5.5)
                        .padding(.vertical, 1.5)
                        .background(accent.opacity(0.15))
                        .foregroundColor(accent)
                        .clipShape(Capsule())
                        .lineLimit(1)
                }

                // Row 2: Card Artwork Window (Video Cover / Outfit Portrait / Progress)
                tileArtwork(
                    row: row,
                    job: job,
                    playableVideo: playableVideo,
                    accent: accent,
                    width: artWidth,
                    height: artHeight
                )
                .overlay(alignment: .topLeading) {
                    if row.editableVideo != nil {
                        Button { onOpenPostEdit(row) } label: {
                            Label("视频剪辑", systemImage: "scissors")
                                .labelStyle(.titleAndIcon)
                                .font(.system(size: 10.5, weight: .semibold))
                                .fixedSize()
                                .foregroundStyle(.white)
                                .padding(.horizontal, 7)
                                .frame(height: 24)
                                .background(.indigo, in: RoundedRectangle(cornerRadius: 6))
                        }
                        .padding(5)
                        .buttonStyle(.plain)
                        .disabled(isBusy)
                        .help(EditroomBridge.application == nil ? "视频剪辑" : "用 Editroom 剪辑")
                    }
                }

                // Row 3: Title
                Text(job.title.isEmpty ? "正在选题…" : job.title)
                    .font(.system(size: 12, weight: .bold))
                    .lineLimit(2)
                    .frame(maxWidth: .infinity, alignment: .leading)

                // Row 4: Compact model + credit strip
                HStack(spacing: 4) {
                    Text(row.run.isRunway ? "视频  \(row.run.shortModelDisplayName)" : settings.compactVideoBadge)
                        .font(.system(size: row.run.isRunway ? 11 : 9.5, weight: .medium).monospacedDigit())
                        .foregroundColor(.teal)
                        .lineLimit(1)
                        .help(settings.videoParamSummary())
                    Spacer(minLength: 2)
                    let creditBadge = vm.jobCreditBadge(job, in: row.run)
                    if !creditBadge.isEmpty {
                        Text(compactCreditLabel(creditBadge))
                            .font(.system(size: 9.5, weight: .semibold).monospacedDigit())
                            .foregroundColor(.orange)
                            .lineLimit(1)
                    }
                }

                if row.run.isRunway {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("提示词  \(row.run.runwayWriterLabel)")
                            .fontWeight(.semibold)
                            .help(row.run.runwayWriterHelp)
                        Text("风格  \(row.run.runwayStyleSummary)")
                            .help(row.run.runwayStyleDetails)
                    }
                    .font(.system(size: 11))
                    .lineLimit(1)
                }

                // Row 5: Copywriting preview OR error banner
                if !errText.isEmpty {
                    Text(errText)
                        .font(.system(size: 10))
                        .foregroundColor(.red)
                        .lineLimit(row.run.isRunway ? 1 : 2)
                        .help(errText)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } else if row.run.isRunway, let info = row.run.adkPipeline {
                    Text(info).font(.caption2).foregroundColor(.secondary).lineLimit(1)
                } else if !job.copywriting.isEmpty {
                    Text(job.copywriting)
                        .font(.system(size: 10.5))
                        .foregroundColor(.secondary)
                        .lineLimit(2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } else if let topic = job.topicSummary, !topic.isEmpty {
                    Text(topic)
                        .font(.system(size: 10.5))
                        .foregroundColor(.secondary)
                        .lineLimit(2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }

                Spacer(minLength: 0)

                // Row 6: Compact Card Action Footer
                tileFooter(
                    row: row,
                    job: job,
                    playableVideo: playableVideo,
                    isBusy: isBusy,
                    hasUnsaved: hasUnsaved
                )
            }
            .frame(width: artWidth, alignment: .topLeading)
            .padding(9)
        }
        .frame(width: cardWidth, height: cardHeight, alignment: .topLeading)
        .background(Color(NSColor.controlBackgroundColor))
        .clipped()
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(
                    isSelected
                        ? Color.accentColor.opacity(0.85)
                        : (isHovered ? accent.opacity(0.55) : accent.opacity(0.22)),
                    lineWidth: isSelected ? 1.8 : 1.1
                )
        )
        .overlay(
            RoundedRectangle(cornerRadius: 11)
                .stroke(Color.primary.opacity(0.045), lineWidth: 0.8)
                .padding(3)
                .allowsHitTesting(false)
        )
        .shadow(
            color: Color.black.opacity(isHovered ? 0.16 : 0.08),
            radius: isHovered ? 10 : 5,
            x: 0,
            y: isHovered ? 5 : 2
        )
        .scaleEffect(isHovered ? 1.012 : 1.0)
        .animation(.easeOut(duration: 0.15), value: isHovered)
        .contentShape(RoundedRectangle(cornerRadius: 14))
        .onHover { hovering in
            hoveredID = hovering ? row.id : (hoveredID == row.id ? nil : hoveredID)
        }
        .onTapGesture(count: 2) {
            selectedTaskID = row.id
            inspectFlipped = false
            inspectingTaskID = row.id
        }
        .contextMenu {
            Button("查看卡牌详情") {
                selectedTaskID = row.id
                inspectFlipped = false
                inspectingTaskID = row.id
            }
            if row.run.isScriptBatch {
                Button("翻面编辑文案 / 分镜") {
                    selectedTaskID = row.id
                    inspectFlipped = true
                    inspectingTaskID = row.id
                }
            }
            if let playable = playableVideo {
                Divider()
                Button("播放视频") { onPlay(row, playable) }
                if let scored = row.availableScoredVideo, scored != playable {
                    Button("播放配乐版") { onPlay(row, scored) }
                }
                Button("大屏放大播放") { onZoomVideo(row, playable) }
                if !row.run.isRunway {
                    Button((job.videoReview?.isDone == true ? "AI 重新审片" : "AI 审片") + " · " + StudioAppSettings.reviewLabel) {
                        Task { await vm.reviewJobVideo(runId: row.run.id, jobId: row.job.id, force: true) }
                    }
                }
                if row.editableVideo != nil {
                    Button("视频剪辑") { onOpenPostEdit(row) }.disabled(isBusy)
                    EditroomTaskOptions(vm: vm, row: row)
                }
                Button("在 Finder 中显示") { onReveal(playable) }
            } else if row.run.isScriptBatch && vm.canSubmitSingleVideo(row.job, in: row.run) {
                Divider()
                Button(job.status == "planned" ? "生成视频" : "重试生视频") { onRetrySingle(row) }
            }
            if canReview(row) {
                Divider()
                Button("发给右侧导演台审核") { onReviewInDirector(row) }.disabled(vm.isPiThinking)
            }
            if !job.videoPrompt.isEmpty {
                Button("复制视频提示词") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(job.videoPrompt, forType: .string)
                    vm.showNotice("已复制提示词", isError: false)
                }
            }
            if canDelete(row) {
                Divider()
                Button("删除这条任务", role: .destructive) { onDeleteSingle(row) }
            }
        }
    }

    @ViewBuilder
    private func tileArtwork(
        row: TaskRowItem,
        job: BatchJob,
        playableVideo: String?,
        accent: Color,
        width: CGFloat? = nil,
        height: CGFloat
    ) -> some View {
        ZStack {
            if let videoPath = playableVideo {
                DeckVideoPosterView(path: videoPath)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .clipped()
                    .contentShape(Rectangle())
                    .onTapGesture {
                        selectedTaskID = row.id
                        onPlay(row, videoPath)
                    }

                LinearGradient(
                    colors: [Color.clear, Color.black.opacity(0.48)],
                    startPoint: .center,
                    endPoint: .bottom
                )
                .allowsHitTesting(false)

                Button {
                    selectedTaskID = row.id
                    onPlay(row, videoPath)
                } label: {
                    Image(systemName: "play.fill")
                        .font(.system(size: 14, weight: .bold))
                        .foregroundColor(.white)
                        .frame(width: 34, height: 34)
                        .background(Color.black.opacity(0.48))
                        .clipShape(Circle())
                        .overlay(Circle().stroke(Color.white.opacity(0.55), lineWidth: 1))
                }
                .buttonStyle(.plain)

                VStack {
                    HStack {
                        if !row.run.isHistory && videoPath == row.availableScoredVideo {
                            Text("🎵配乐")
                                .font(.system(size: 8.5, weight: .bold))
                                .foregroundColor(.white)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1.5)
                                .background(Color.pink.opacity(0.85))
                                .clipShape(Capsule())
                        }
                        Spacer()
                        Button { onZoomVideo(row, videoPath) } label: {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .font(.system(size: 9, weight: .bold))
                                .foregroundColor(.white)
                                .padding(4.5)
                                .background(Color.black.opacity(0.50))
                                .clipShape(Circle())
                        }
                        .buttonStyle(.plain)
                        .help("大屏放大播放")
                    }
                    Spacer()
                    let reviewKey = "\(row.run.id)/\(row.job.id)"
                    let isReviewing = vm.reviewingVideoJobIds.contains(reviewKey) || job.videoReview?.status == "running"
                    if isReviewing {
                        HStack {
                            HStack(spacing: 4) {
                                ProgressView().controlSize(.mini)
                                Text("Astra · Max 审片中…")
                                    .font(.system(size: 8.5, weight: .bold))
                                    .foregroundColor(.white)
                            }
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.purple.opacity(0.85))
                            .clipShape(Capsule())
                            Spacer()
                        }
                    } else if let rev = job.videoReview, rev.isDone || rev.isError {
                        let c: Color = rev.verdict == "pass" ? .green : (rev.verdict == "fail" || rev.isError ? .red : .orange)
                        HStack {
                            Text(rev.shortBadgeText)
                                .font(.system(size: 8.5, weight: .bold).monospacedDigit())
                                .foregroundColor(.white)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(c.opacity(0.88))
                                .clipShape(Capsule())
                            Spacer()
                        }
                    }
                }
                .padding(5)
            } else if let oPath = job.outfitPath,
                      FileManager.default.fileExists(atPath: oPath),
                      let thumb = AppViewModel.cachedThumbnail(path: oPath, maxPixel: 360) {
                Color.clear
                    .background(
                        Image(nsImage: thumb)
                            .resizable()
                            .scaledToFill()
                            .blur(radius: 12)
                            .opacity(0.25)
                    )
                    .clipped()
                Image(nsImage: thumb)
                    .resizable()
                    .scaledToFit()
                    .padding(.vertical, 2)

                LinearGradient(
                    colors: [Color.clear, Color.black.opacity(0.45)],
                    startPoint: .center,
                    endPoint: .bottom
                )
                .allowsHitTesting(false)

                VStack {
                    HStack {
                        if job.status == "running" {
                            HStack(spacing: 4) {
                                ProgressView().controlSize(.mini)
                                Text("\(job.progress)%")
                                    .font(.system(size: 9.5, weight: .bold).monospacedDigit())
                                    .foregroundColor(.white)
                            }
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.blue.opacity(0.85))
                            .clipShape(Capsule())
                        }
                        Spacer()
                        if row.run.isScriptBatch && !(row.run.isActive || vm.isPostEditing) && job.status != "done" && !job.isDrafting && vm.wardrobeOutfits.count > 1 {
                            let isPinned = vm.manuallyPinnedOutfitJobIds.contains(row.id)
                            Menu {
                                ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                                    Button(action: { onSelectOutfit(row, outfit) }) {
                                        if vm.wardrobeOutfitIsBlocked(outfit.path) {
                                            Text("#\(idx + 1) \(outfit.name) · 需重新生成")
                                        } else if job.outfitId == outfit.id {
                                            Label("#\(idx + 1) \(outfit.name)", systemImage: "checkmark")
                                        } else {
                                            Text("#\(idx + 1) \(outfit.name)")
                                        }
                                    }
                                    .disabled(vm.wardrobeOutfitIsBlocked(outfit.path))
                                }
                                if isPinned {
                                    Divider()
                                    Button("恢复按衣柜规则自动分配") { onSelectOutfit(row, nil) }
                                }
                            } label: {
                                HStack(spacing: 2.5) {
                                    Image(systemName: "tshirt.fill").font(.system(size: 9, weight: .bold))
                                    Text("换装").font(.system(size: 9.5, weight: .bold))
                                }
                                .foregroundColor(.white)
                                .padding(.horizontal, 6.5)
                                .padding(.vertical, 3)
                                .background(Color.pink.opacity(0.88))
                                .clipShape(Capsule())
                            }
                            .menuStyle(.borderlessButton)
                            .fixedSize()
                            .help("更换本条任务的花花穿搭（当前：\(job.outfitName ?? "自动分配")）")
                        }
                    }
                    Spacer()
                    if let tag = skeletonBadgeText(job) {
                        HStack {
                            Text(tag)
                                .font(.system(size: 9, weight: .semibold))
                                .foregroundColor(.white)
                                .lineLimit(1)
                                .padding(.horizontal, 5.5)
                                .padding(.vertical, 2)
                                .background(Color.black.opacity(0.52))
                                .clipShape(Capsule())
                            Spacer(minLength: 0)
                        }
                    }
                }
                .padding(5)
            } else {
                LinearGradient(
                    colors: [accent.opacity(0.16), Color.indigo.opacity(0.08), Color(NSColor.windowBackgroundColor)],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
                VStack(spacing: 6) {
                    if row.run.isRunway && row.run.isActive {
                        ProgressView().controlSize(.small)
                        Text(job.detail.isEmpty ? row.statusLabel : job.detail)
                            .font(.caption).foregroundColor(.secondary)
                            .lineLimit(3).multilineTextAlignment(.center).padding(.horizontal, 8)
                    } else if job.status == "running" {
                        ProgressView(value: Double(job.progress), total: 100)
                            .progressViewStyle(.linear)
                            .frame(width: 96)
                        Text("生成中 \(job.progress)%")
                            .font(.system(size: 10, weight: .bold).monospacedDigit())
                            .foregroundColor(.blue)
                    } else if job.isDrafting {
                        ProgressView().controlSize(.small)
                        Text(job.detail.isEmpty ? "撰写中…" : job.detail)
                            .font(.system(size: 9.5))
                            .foregroundColor(.secondary)
                            .lineLimit(2)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 8)
                    } else {
                        Image(systemName: row.run.isHistory ? "clock.arrow.circlepath" : "sparkles.rectangle.stack")
                            .font(.system(size: 22))
                            .foregroundColor(accent.opacity(0.75))
                        if let tag = skeletonBadgeText(job) {
                            Text(tag)
                                .font(.system(size: 9.5, weight: .medium))
                                .foregroundColor(.secondary)
                                .lineLimit(1)
                                .padding(.horizontal, 6)
                        }
                    }
                }
            }
        }
        .frame(width: width, height: height)
        .frame(maxWidth: width == nil ? .infinity : nil)
        .background(Color(NSColor.windowBackgroundColor))
        .clipped()
        .clipShape(RoundedRectangle(cornerRadius: 9))
        .overlay(
            RoundedRectangle(cornerRadius: 9)
                .stroke(Color.primary.opacity(0.07), lineWidth: 0.8)
        )
    }

    private func tileFooter(
        row: TaskRowItem,
        job: BatchJob,
        playableVideo: String?,
        isBusy: Bool,
        hasUnsaved: Bool
    ) -> some View {
        HStack(spacing: 5) {
            Button {
                selectedTaskID = row.id
                inspectFlipped = row.run.isScriptBatch && !isBusy && !job.isDrafting
                inspectingTaskID = row.id
            } label: {
                HStack(spacing: 3) {
                    Image(systemName: !row.run.isScriptBatch || isBusy ? "doc.text" : "square.and.pencil")
                        .font(.system(size: 9.5, weight: .semibold))
                    Text(hasUnsaved ? "未保存" : (!row.run.isScriptBatch || isBusy ? "详情" : "编辑"))
                        .font(.system(size: 10.5, weight: .semibold))
                        .lineLimit(1)
                }
                .foregroundColor(hasUnsaved ? .orange : .accentColor)
                .padding(.horizontal, 6)
                .frame(height: 24)
                .background(
                    RoundedRectangle(cornerRadius: 6)
                        .fill((hasUnsaved ? Color.orange : Color.accentColor).opacity(0.11))
                )
            }
            .buttonStyle(.plain)
            .help(row.run.isRunway ? "查看 TVC 详情与提示词" : "打开大卡牌翻面查看/编辑完整文案与分镜")

            if row.run.isScriptBatch && !isBusy && job.status != "done" && !job.isDrafting && vm.wardrobeOutfits.count > 1 {
                let isPinned = vm.manuallyPinnedOutfitJobIds.contains(row.id)
                Menu {
                    ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                        Button(action: { onSelectOutfit(row, outfit) }) {
                            if vm.wardrobeOutfitIsBlocked(outfit.path) {
                                Text("#\(idx + 1) \(outfit.name) · 需重新生成")
                            } else if job.outfitId == outfit.id {
                                Label("#\(idx + 1) \(outfit.name)", systemImage: "checkmark")
                            } else {
                                Text("#\(idx + 1) \(outfit.name)")
                            }
                        }
                        .disabled(vm.wardrobeOutfitIsBlocked(outfit.path))
                    }
                    if isPinned {
                        Divider()
                        Button("恢复按衣柜规则自动分配") { onSelectOutfit(row, nil) }
                    }
                } label: {
                    HStack(spacing: 2.5) {
                        Image(systemName: "tshirt.fill")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text("换装")
                            .font(.system(size: 10, weight: .semibold))
                            .lineLimit(1)
                    }
                    .foregroundColor(.pink)
                    .padding(.horizontal, 6)
                    .frame(height: 24)
                    .background(RoundedRectangle(cornerRadius: 6).fill(Color.pink.opacity(0.12)))
                }
                .menuStyle(.borderlessButton)
                .fixedSize()
                .help("为本条任务更换花花穿搭（当前：\(job.outfitName ?? "自动分配")）")
            }

            if row.canStop {
                Button { vm.stopVideoTask(row.run.id) } label: {
                    Image(systemName: "stop.circle.fill")
                        .font(.system(size: 13))
                        .foregroundColor(.red)
                }
                .buttonStyle(.plain)
                .help("停止任务")
            }

            Spacer(minLength: 2)

            if row.run.isHistory {
                if let hPath = row.availableVideo {
                    Button { onPlay(row, hPath) } label: {
                        Image(systemName: "play.fill")
                            .font(.system(size: 10))
                            .foregroundColor(.white)
                            .frame(width: 24, height: 24)
                            .background(RoundedRectangle(cornerRadius: 6).fill(Color.blue))
                    }
                    .buttonStyle(.plain)
                    .help("播放历史视频")
                }
                let pending = vm.recreatingHistoryJobs.contains(row.id)
                Button(pending ? "…" : "重做") {
                    onRecreateHistory(row)
                }
                .font(.system(size: 10.5, weight: .semibold))
                .buttonStyle(.bordered)
                .controlSize(.mini)
                .disabled(pending || vm.isPostEditing)
            } else if let playable = playableVideo {
                Button { onPlay(row, playable) } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "play.fill").font(.system(size: 9))
                        Text("播放").font(.system(size: 10.5, weight: .semibold))
                    }
                    .foregroundColor(.white)
                    .padding(.horizontal, 7)
                    .frame(height: 24)
                    .background(RoundedRectangle(cornerRadius: 6).fill(playable == row.availableScoredVideo ? Color.pink : Color.blue))
                }
                .buttonStyle(.plain)
                if row.run.isRunway {
                    Button { onReveal(playable) } label: {
                        Image(systemName: "folder").frame(width: 24, height: 24)
                    }
                    .buttonStyle(.plain)
                    .help("在 Finder 中显示")
                }
            } else if vm.canSubmitSingleVideo(row.job, in: row.run) {
                let isNewVideo = job.isDrafting || job.status == "planned"
                Button { onRetrySingle(row) } label: {
                    HStack(spacing: 3) {
                        Image(systemName: isNewVideo ? "video.fill" : "arrow.clockwise")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text(isNewVideo ? "生视频" : "重试")
                            .font(.system(size: 10.5, weight: .semibold))
                    }
                    .foregroundColor(.white)
                    .padding(.horizontal, 8)
                    .frame(height: 24)
                    .background(RoundedRectangle(cornerRadius: 6).fill(Color.blue))
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: - Large Flippable Card Inspector Sheet (点击卡片展开翻面编辑)

    private func inspectorSheet(_ row: TaskRowItem) -> some View {
        let curIdx = rows.firstIndex(where: { $0.id == row.id }) ?? 0
        return VStack(spacing: 12) {
            HStack(spacing: 10) {
                Text("第 \(curIdx + 1) / \(rows.count) 张 · #\(row.job.index) \(row.job.region)")
                    .font(.headline)
                Spacer()
                HStack(spacing: 4) {
                    Button {
                        if curIdx > 0 {
                            inspectFlipped = false
                            inspectingTaskID = rows[curIdx - 1].id
                            selectedTaskID = rows[curIdx - 1].id
                        }
                    } label: {
                        Image(systemName: "chevron.left")
                    }
                    .disabled(curIdx <= 0)
                    .controlSize(.small)

                    Button {
                        if curIdx < rows.count - 1 {
                            inspectFlipped = false
                            inspectingTaskID = rows[curIdx + 1].id
                            selectedTaskID = rows[curIdx + 1].id
                        }
                    } label: {
                        Image(systemName: "chevron.right")
                    }
                    .disabled(curIdx >= rows.count - 1)
                    .controlSize(.small)
                }

                Button {
                    withAnimation(.spring(response: 0.42, dampingFraction: 0.82)) {
                        inspectFlipped.toggle()
                    }
                } label: {
                    Label(
                        inspectFlipped ? "翻回正面" : (row.run.isRunway ? "查看提示词" : "翻面编辑 / 看分镜"),
                        systemImage: inspectFlipped ? "arrow.uturn.backward.circle.fill" : "arrow.triangle.2.circlepath.circle"
                    )
                    .font(.caption.bold())
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)

                Button("关闭") {
                    inspectingTaskID = nil
                    inspectFlipped = false
                }
                .controlSize(.small)
            }

            ZStack {
                if !inspectFlipped {
                    inspectorFront(row)
                } else {
                    inspectorBack(row)
                        .rotation3DEffect(.degrees(180), axis: (x: 0, y: 1, z: 0))
                }
            }
            .rotation3DEffect(
                .degrees(inspectFlipped ? 180 : 0),
                axis: (x: 0, y: 1, z: 0),
                perspective: 0.45
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .padding(16)
        .frame(width: 560, height: 680)
    }

    private func inspectorFront(_ row: TaskRowItem) -> some View {
        let job = editableJob(row)
        let accent = statusAccent(for: row)
        let settings = vm.videoSettings(for: row.run, job: job)
        let submitted = settings.submitted(job)
        let offer = (row.run.isScriptBatch && !submitted)
            ? vm.referenceOffer(modelId: settings.modelId, resolution: settings.resolution)
            : nil
        let isBusy = row.run.isActive || vm.isPostEditing
        let isRegen = vm.regeneratingCopyJobIds.contains(row.id)
        let isSaving = vm.savingJobIds.contains(row.id)
        let hasUnsaved = row.run.isScriptBatch && hasUnsavedEdits(row)
        let isOutfitPinned = vm.manuallyPinnedOutfitJobIds.contains(row.id)
        let playableVideo = playableVideoPath(for: job)
        let managedPrefix: String? = (!row.run.isScriptBatch || submitted)
            ? nil
            : vm.previewPrefix(for: settings)
        let previewParts = previewReference(job.videoPrompt, prefix: managedPrefix)
        let previewPrompt = previewParts.lead.isEmpty ? previewParts.body : previewParts.lead + "\n" + previewParts.body

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Text("#\(job.index) · \(job.region) · \(settings.duration)s")
                    .font(.caption.bold())
                    .foregroundColor(.accentColor)
                Spacer()
                if row.run.isRunway {
                    Text(row.run.formattedCreatedAt).font(.caption).foregroundColor(.secondary)
                    Text(row.statusLabel).font(.caption.bold()).foregroundColor(accent)
                } else {
                    VideoReviewActionButton(vm: vm, runId: row.run.id, job: job)
                }
                if row.run.isScriptBatch {
                    CleanMasterButton(vm: vm, runId: row.run.id, job: job)
                }
                if !row.run.isRunway && job.canDownloadSubtitles {
                    SubtitleDownloadMenu(vm: vm, runId: row.run.id, job: job)
                        .disabled(hasUnsaved || isSaving)
                }
            }

            tileArtwork(row: row, job: job, playableVideo: playableVideo, accent: accent, height: 196)

            Text(job.title.isEmpty ? "正在选题…" : job.title)
                .font(.title3.bold())
                .lineLimit(2)

            if row.run.isScriptBatch {
                HStack(spacing: 6) {
                    inspectorOutfitMenu(row: row, job: job, isBusy: isBusy, isPinned: isOutfitPinned)
                    inspectorSkeletonMenu(row: row, job: job, isBusy: isBusy, isRegenerating: isRegen, isSaving: isSaving)
                    Spacer(minLength: 0)
                }
            }

            HStack(spacing: 6) {
                Label(settings.videoParamSummary(), systemImage: "film.stack")
                    .font(.caption2.bold().monospacedDigit())
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Color.teal.opacity(0.12))
                    .foregroundColor(.teal)
                    .clipShape(Capsule())
                if !row.run.copyModelSummary.isEmpty {
                    Label(row.run.copyModelSummary, systemImage: "brain.head.profile")
                        .font(.caption2)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Color.purple.opacity(0.10))
                        .foregroundColor(.purple)
                        .clipShape(Capsule())
                }
                let creditBadge = vm.jobCreditBadge(job, in: row.run)
                if !creditBadge.isEmpty {
                    Button(action: { vm.openSettings() }) {
                        Label(creditBadge, systemImage: "bitcoinsign.circle")
                            .font(.caption2.bold().monospacedDigit())
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.orange.opacity(0.12))
                            .foregroundColor(.orange)
                            .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }

            if row.run.isRunway {
                VStack(alignment: .leading, spacing: 4) {
                    Text("提示词模型  \(row.run.runwayWriterLabel)").bold()
                        .help(row.run.runwayWriterHelp)
                    Text("服装风格  \(row.run.runwayStyleDetails)")
                        .lineLimit(3)
                        .help(row.run.runwayStyleDetails)
                }
                .font(.callout)
                .textSelection(.enabled)
            }

            if let offer {
                LibTVReferenceEstimate(
                    vm: vm,
                    modelId: settings.modelId,
                    resolution: settings.resolution,
                    ratio: settings.ratio,
                    duration: settings.duration,
                    count: settings.count ?? 1,
                    groups: 1,
                    offer: offer
                )
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if let review = job.videoReview {
                        VideoReviewReportBox(review: review, expanded: true)
                    }
                    let detail = row.run.isRunway ? job.detail :
                        (job.copywriting.isEmpty ? (job.detail.isEmpty ? "暂无口播文案" : job.detail) : job.copywriting)
                    Text(detail).font(.callout).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    let errText = (job.error ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    if !errText.isEmpty && errText != detail {
                        Text(errText)
                            .font(.caption)
                            .foregroundColor(.red)
                            .textSelection(.enabled)
                    }
                }
                .padding(10)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color(NSColor.windowBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 10))

            HStack(spacing: 8) {
                if canReview(row) {
                    Button("导演审核") { onReviewInDirector(row) }
                        .buttonStyle(.bordered)
                        .tint(.purple)
                        .controlSize(.small)
                        .disabled(vm.isPiThinking)
                }
                if !previewPrompt.isEmpty {
                    Button("复制提示词") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(previewPrompt, forType: .string)
                        vm.showNotice("已复制提示词", isError: false)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
                if canDelete(row) {
                    Button("删除", role: .destructive) {
                        inspectingTaskID = nil
                        onDeleteSingle(row)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
                Spacer()
                if let playable = playableVideo {
                    Button("播放") { onPlay(row, playable) }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                    if row.editableVideo != nil {
                        Button("视频剪辑") {
                            pendingEdit = row
                            inspectingTaskID = nil
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(isBusy)
                    }
                    Button("目录") { onReveal(playable) }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                } else if row.run.isScriptBatch && vm.canSubmitSingleVideo(row.job, in: row.run) {
                    Button(job.status == "planned" ? "生成视频" : "重试") {
                        inspectingTaskID = nil
                        onRetrySingle(row)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }
            }
        }
        .padding(14)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(accent.opacity(0.32), lineWidth: 1.4))
    }

    private func inspectorBack(_ row: TaskRowItem) -> some View {
        let job = editableJob(row)
        let settings = vm.videoSettings(for: row.run, job: job)
        let spec = vm.models.first(where: { $0.id == settings.modelId }) ?? vm.currentModelSpec
        let submitted = settings.submitted(job)
        let managedPrefix: String? = (!row.run.isScriptBatch || submitted)
            ? nil
            : vm.previewPrefix(for: settings)
        let promptParts = previewReference(job.videoPrompt, prefix: managedPrefix)
        let previewPrompt = promptParts.lead.isEmpty ? promptParts.body : promptParts.lead + "\n" + promptParts.body
        let isBusy = row.run.isActive || vm.isPostEditing
        let isStopped = row.run.runStatus == "CANCELLED"
        let canEdit = row.run.isScriptBatch && !isBusy && (!job.isDrafting || isStopped)
        let isSaving = vm.savingJobIds.contains(row.id)
        let isRegen = vm.regeneratingCopyJobIds.contains(row.id)
        let hasUnsaved = row.run.isScriptBatch && hasUnsavedEdits(row)
        let hasCopy = row.run.isScriptBatch && hasCopyEdits(row)
        let binding = jobBinding(row)

        return VStack(alignment: .leading, spacing: 10) {
            if canEdit {
                ScrollView {
                    VStack(alignment: .leading, spacing: 9) {
                        Text("任务标题").font(.caption.bold()).foregroundColor(.secondary)
                        TextField("输入任务标题", text: binding.title)
                            .disabled(isSaving)
                            .textFieldStyle(.roundedBorder)
                            .font(.callout)

                        HStack {
                            Text("口播文案").font(.caption.bold()).foregroundColor(.secondary)
                            Spacer()
                            Stepper(
                                "时长：\(settings.duration)s",
                                value: Binding(
                                    get: { settings.duration },
                                    set: { newVal in
                                        let clamped = min(spec.maxDuration, max(spec.minDuration, newVal))
                                        var updated = binding.wrappedValue
                                        updated.duration = clamped
                                        updated.videoPrompt = syncDurationLineInPrompt(updated.videoPrompt, duration: clamped, speechPace: updated.speechPace)
                                        binding.wrappedValue = updated
                                    }
                                ),
                                in: spec.minDuration...spec.maxDuration
                            )
                            .disabled(isSaving)
                            .font(.caption2.monospacedDigit())
                            .controlSize(.small)
                        }

                        TextEditor(text: binding.copywriting)
                            .disabled(isSaving)
                            .font(.callout)
                            .frame(height: 86)
                            .padding(4)
                            .background(Color(NSColor.textBackgroundColor))
                            .clipShape(RoundedRectangle(cornerRadius: 7))

                        JobPronunciationPicker(vm: vm, row: row, hasUnsavedEdits: hasUnsaved)

                        Text("视频提示词（\(previewPrompt.count) 字）")
                            .font(.caption.bold())
                            .foregroundColor(.secondary)

                        if !promptParts.lead.isEmpty {
                            Text(promptParts.lead)
                                .font(.caption2.monospaced())
                                .foregroundColor(.secondary)
                                .textSelection(.enabled)
                        }

                        TextEditor(
                            text: Binding(
                                get: { promptParts.body },
                                set: { newBody in
                                    var updated = binding.wrappedValue
                                    if managedPrefix == nil {
                                        updated.videoPrompt = newBody
                                    } else {
                                        let lead = referenceParts(updated.videoPrompt).lead
                                        updated.videoPrompt = lead + referenceParts(newBody).body
                                    }
                                    binding.wrappedValue = updated
                                }
                            )
                        )
                        .disabled(isSaving)
                        .font(.caption.monospaced())
                        .frame(minHeight: 260)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 7))
                    }
                }

                Divider()

                HStack(spacing: 8) {
                    Button { onSaveEdits(row) } label: {
                        Text(isSaving ? "保存中…" : (hasCopy ? "保存并同步提示词" : "保存修改"))
                            .font(.caption.bold())
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(!hasUnsaved || isSaving || isRegen)

                    if hasCopy {
                        Button("AI 重写分镜") { onRewriteStoryboard(row) }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .disabled(isSaving || isRegen)
                    }
                    if hasUnsaved {
                        Button("还原") { onDiscardEdits(row) }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .disabled(isSaving)
                    }
                    Spacer()
                }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if !job.copywriting.isEmpty {
                            Text("口播文案").font(.caption.bold()).foregroundColor(.secondary)
                            Text(job.copywriting).font(.callout).textSelection(.enabled)
                        }
                        if !previewPrompt.isEmpty {
                            Text("视频提示词").font(.caption.bold()).foregroundColor(.secondary)
                            Text(previewPrompt)
                                .font(.caption.monospaced())
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(8)
                                .background(Color(NSColor.textBackgroundColor))
                                .clipShape(RoundedRectangle(cornerRadius: 7))
                        }
                    }
                }
            }
        }
        .padding(14)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(Color.purple.opacity(0.38), lineWidth: 1.4))
    }

    // MARK: - Inspector Outfit & Skeleton Pickers

    @ViewBuilder
    private func inspectorOutfitMenu(row: TaskRowItem, job: BatchJob, isBusy: Bool, isPinned: Bool) -> some View {
        if !job.isDrafting && ((job.outfitName?.isEmpty == false) || vm.wardrobeOutfits.count > 1) {
            let displayName = job.outfitName ?? "自动分配穿搭"
            if !isBusy && job.status != "done" && vm.wardrobeOutfits.count > 1 {
                Menu {
                    ForEach(Array(vm.wardrobeOutfits.enumerated()), id: \.element.id) { idx, outfit in
                        Button(action: { onSelectOutfit(row, outfit) }) {
                            if vm.wardrobeOutfitIsBlocked(outfit.path) {
                                Text("#\(idx + 1) \(outfit.name) · 需重新生成")
                            } else if job.outfitId == outfit.id {
                                Label("#\(idx + 1) \(outfit.name)", systemImage: "checkmark")
                            } else {
                                Text("#\(idx + 1) \(outfit.name)")
                            }
                        }
                        .disabled(vm.wardrobeOutfitIsBlocked(outfit.path))
                    }
                    if isPinned {
                        Divider()
                        Button("恢复按衣柜规则自动分配") { onSelectOutfit(row, nil) }
                    }
                } label: {
                    Label(displayName, systemImage: "tshirt.fill")
                        .font(.caption2.bold())
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Color.pink.opacity(0.12))
                        .foregroundColor(.pink)
                        .clipShape(Capsule())
                }
                .menuStyle(.borderlessButton)
                .fixedSize()
            } else {
                Label(displayName, systemImage: "tshirt.fill")
                    .font(.caption2)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Color.pink.opacity(0.10))
                    .foregroundColor(.pink)
                    .clipShape(Capsule())
            }
        }
    }

    @ViewBuilder
    private func inspectorSkeletonMenu(
        row: TaskRowItem,
        job: BatchJob,
        isBusy: Bool,
        isRegenerating: Bool,
        isSaving: Bool
    ) -> some View {
        let shortTag = job.skeletonShortTag ?? ""
        let remix = shortTag.hasPrefix("仿创 · ")
        let templateTitle = job.skeletonId.map {
            "\(job.skeletonFamily ?? "")·\($0) \(job.skeletonShortTag ?? job.skeletonName ?? "")"
        } ?? "选用叙事骨架"
        let title = remix ? shortTag : templateTitle
        if job.status == "done" || job.isDrafting || isBusy {
            if remix || job.skeletonFamily != nil {
                SkeletonChip(text: title, family: job.skeletonFamily ?? "")
            }
        } else if remix || job.skeletonId != nil || !vm.enabledSkeletons.isEmpty {
            Menu {
                if remix {
                    Button("按这条参考片重写") { onRegenerateCopy(row, job.skeletonId, false) }
                        .disabled(job.skeletonId?.isEmpty != false)
                } else if !vm.enabledSkeletons.isEmpty {
                    Button("随机换骨架重写") { onRegenerateCopy(row, nil, false) }
                    Menu("指定骨架重写") {
                        ForEach(vm.enabledSkeletons) { skeleton in
                            Button(skeleton.chipTitle) { onRegenerateCopy(row, skeleton.id, false) }
                        }
                    }
                }
                if job.guestCopy != nil || (remix && !job.copywriting.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) {
                    Button("按当前口播仅重出分镜") { onRegenerateCopy(row, nil, true) }
                }
            } label: {
                SkeletonChip(text: title, family: job.skeletonFamily ?? "")
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .disabled(isRegenerating || isSaving)
        }
    }

    // MARK: - Helpers

    private func playableVideoPath(for job: BatchJob) -> String? {
        if let out = job.outputPath, !out.isEmpty, FileManager.default.fileExists(atPath: out) {
            return out
        }
        if let scored = job.scoredVideoPath, !scored.isEmpty, FileManager.default.fileExists(atPath: scored) {
            return scored
        }
        return nil
    }

    private func skeletonBadgeText(_ job: BatchJob) -> String? {
        let shortTag = job.skeletonShortTag ?? ""
        if shortTag.hasPrefix("仿创 · ") { return shortTag }
        if let id = job.skeletonId {
            let fam = job.skeletonFamily.map { "\($0)·" } ?? ""
            let tail = job.skeletonShortTag ?? job.skeletonName ?? ""
            return "\(fam)\(id) \(tail)".trimmingCharacters(in: .whitespaces)
        }
        return job.outfitName
    }

    private func compactCreditLabel(_ full: String) -> String {
        if let range = full.range(of: "¥") {
            return String(full[range.lowerBound...])
        }
        return full
    }

    private func statusAccent(for row: TaskRowItem) -> Color {
        if row.run.isHistory { return .secondary }
        if row.run.runStatus == "CANCELLED" { return .secondary }
        switch row.job.status {
        case "done": return row.job.masterExportWarning == nil ? .green : .orange
        case "running", "pending": return .blue
        case "planned", "drafting": return .purple
        case "escalated", "failed": return .red
        default: return .secondary
        }
    }
}
