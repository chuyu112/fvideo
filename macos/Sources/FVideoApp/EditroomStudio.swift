import AppKit
import UniformTypeIdentifiers
import Foundation

struct EditroomSession {
    let run: String
    let job: String
    let project: URL
    var expectedOutput: String?
}

enum EditroomSourceMode {
    case automatic, bare, captions
}

extension EditroomLink {
    // The owner marker survives an application restart. A room may be reopened
    // by its task, but a different task must not silently rebind the same room.
    static func bind(_ room: URL, run: String, job: String) throws {
        let file = room.appendingPathExtension("fvideo-owner")
        let key = Data(digest(Data((run + "\u{0}" + job).utf8)).utf8)
        if !FileManager.default.fileExists(atPath: file.path) {
            try key.write(to: file, options: .withoutOverwriting)
        }
        guard EditroomFiles.size(file) == key.count, try Data(contentsOf: file) == key else {
            throw NSError(domain: "FVideo.Editroom", code: 1,
                userInfo: [NSLocalizedDescriptionKey: "工程已属于其他任务，无法覆盖。"])
        }
    }
}

extension AppViewModel {
    private var editroomRoot: URL { workspaceDir.appendingPathComponent("editroom") }

    func editroomSubtitles(for path: String, job: BatchJob, mode: EditroomSourceMode) -> (URL?, URL?) {
        let current = path == job.outputPath
        let burned = current
            ? job.burnedSubtitleMode.map { $0 != "无字幕" } ?? (job.subtitleAssPath != nil || job.editroomOutputPath == path)
            : job.editroomOutputPath == path
        guard mode == .captions || (mode == .automatic && !burned) else { return (nil, nil) }
        // An alternate score may predate a trim of the main movie.
        let pair = resolveCompanionSubtitlePaths(for: path, job: current ? job : nil)
        return (pair.zh.map { URL(fileURLWithPath: $0) }, pair.en.map { URL(fileURLWithPath: $0) })
    }

    func openTimeline(_ row: TaskRowItem, path: String, mode: EditroomSourceMode = .automatic) async {
        guard !row.run.isActive, !isPostEditing, !preparingEditroom, postEditJobId == nil else { return }
        guard let app = EditroomBridge.application else {
            openTaskTools(row)
            return
        }
        preparingEditroom = true
        defer { preparingEditroom = false }
        let job = row.job
        let source = URL(fileURLWithPath: path)
        do {
            let room: URL
            if mode == .automatic, path == job.outputPath, job.editroomOutputPath == path,
               let prior = job.editroomProjectPath {
                // Never silently flatten a timeline to its most recent render.
                room = URL(fileURLWithPath: prior)
                guard EditroomLink.validProject(room, in: editroomRoot) else {
                    throw EditroomProjects.Failure.incomplete
                }
            } else {
                let (zh, en) = editroomSubtitles(for: path, job: job, mode: mode)
                if mode == .captions && zh == nil && en == nil {
                    throw studioError("没有找到 SRT，请先在 FVideo 工具里识别并导出字幕。")
                }
                let info = EditroomLabels(title: job.title, region: job.region,
                    version: job.scoredVideoPath == path ? "配乐版" : "任务视频", filename: source.lastPathComponent)
                room = try await EditroomProjects.shared.prepare(source: source, run: row.run.id, job: job.id,
                    root: editroomRoot, helper: app.appendingPathComponent("Contents/MacOS/Editroom"),
                    subtitle: zh, labels: info, english: en, splits: editroomSplits(for: path))
            }
            guard let current = batches.first(where: { $0.id == row.run.id }), !current.isActive,
                  current.jobs.contains(where: { $0.id == job.id && $0.outputPath == job.outputPath &&
                      (path == $0.outputPath || path == $0.scoredVideoPath) }) else {
                throw studioError("视频任务已更新，请从列表重新打开。")
            }
            let link = EditroomLink(token: UUID(), hostPID: ProcessInfo.processInfo.processIdentifier,
                                    title: "#\(job.index) · \(job.region) · \(job.title)", document: room.lastPathComponent,
                                    handoffVersion: 2)
            guard EditroomLink.validProject(room, in: editroomRoot) else { throw EditroomProjects.Failure.incomplete }
            try EditroomLink.bind(room, run: row.run.id, job: job.id)
            try JSONEncoder().encode(link).write(to: EditroomLink.location(room), options: .atomic)
            editroomSessions = editroomSessions.filter { $0.value.project != room }
            editroomSessions[link.token] = EditroomSession(run: row.run.id, job: job.id,
                                                          project: room, expectedOutput: job.outputPath)
            try await EditroomBridge.open(room, with: app)
        } catch {
            showNotice("Editroom · \(error.localizedDescription) 可从任务的「FVideo 工具」继续操作。", isError: true)
        }
    }

    func openTaskTools(_ row: TaskRowItem, tab: Int = 0) {
        guard !row.run.isActive, !isPostEditing, postEditJobId == nil, row.availableVideo != nil else { return }
        openPostEditSheet(for: row.job.id, runId: row.run.id)
        if postEditJobId == row.job.id { postActiveTab = tab }
    }

    /// A ticket can only operate on the project explicitly opened by this Studio window.
    func handleEditroom(_ note: Notification) async {
        guard let stamp = note.object as? String, let token = UUID(uuidString: stamp),
              let value = note.userInfo?["ticket"] as? String, let id = UUID(uuidString: value),
              var session = editroomSessions[token], EditroomLink.validProject(session.project, in: editroomRoot),
              EditroomLink.read(session.project)?.token == token else { return }
        let ticket = EditroomLink.Ticket(id: id, project: session.project)
        guard let length = EditroomFiles.size(ticket.request), length < 512,
              let data = try? Data(contentsOf: ticket.request) else { return }
        let decoder = JSONDecoder()
        let request: EditroomLink.Request
        if let message = try? decoder.decode(EditroomLink.Request.self, from: data) {
            request = message
        } else if let action = try? decoder.decode(EditroomLink.Action.self, from: data) {
            request = .init(action: action, projectSHA256: nil)
        } else { return }
        let action = request.action
        // Consume synchronously, before any suspension, so duplicate notifications are inert.
        do { try FileManager.default.removeItem(at: ticket.request) } catch { return }
        var reply = EditroomLink.Reply()
        do {
            if action == .recordings {
                let obj = try await apiRequest(method: "GET", path: "/api/v1/studio/seed-voice/bootstrap", timeout: 12)
                let voices = parseSeedVoiceHistory(obj["history"])
                reply.recordings = voices.compactMap { voice in
                    let file = URL(fileURLWithPath: voice.audioPath)
                    guard EditroomFiles.size(file) != nil else { return nil }
                    return .init(label: "\(voice.speakerLabel) · \(voice.text.prefix(32))", path: file.path)
                }
            } else {
                guard !isPostEditing, !preparingEditroom, postEditJobId == nil else {
                    throw studioError("请先完成并关闭 FVideo 中正在进行的后期操作。")
                }
                guard let run = batches.first(where: { $0.id == session.run }), !run.isActive,
                      let job = run.jobs.first(where: { $0.id == session.job }),
                      job.outputPath == session.expectedOutput else {
                    throw studioError("任务当前视频已改变，请从任务列表重新打开。")
                }
                if let tab = action.tab {
                    let row = TaskRowItem(run: run, job: job)
                    guard row.availableVideo != nil else { throw EditroomProjects.Failure.unavailable }
                    NSApp.activate(ignoringOtherApps: true)
                    openTaskTools(row, tab: tab)
                } else if action == .save {
                    guard let digest = request.projectSHA256 else {
                        throw studioError("请先保存工程，退出旧版 Editroom，再从任务重新打开。")
                    }
                    guard try EditroomLink.projectDigest(session.project) == digest else {
                        throw studioError("工程在渲染后已更改，请重新保存成片。")
                    }
                    let path = try await publishEditroom(ticket.movie, run: run.id, job: job,
                                                         project: session.project, digest: digest)
                    session.expectedOutput = path
                    editroomSessions[token] = session
                    reply.output = path
                    try? FileManager.default.removeItem(at: ticket.movie)
                }
            }
        } catch {
            reply.error = error.localizedDescription
            showNotice(error.localizedDescription, isError: true)
        }
        do { try JSONEncoder().encode(reply).write(to: ticket.reply, options: .atomic) }
        catch { showNotice("无法向 Editroom 返回结果，请检查磁盘空间。", isError: true) }
    }

    func importTimelineExport(_ row: TaskRowItem) {
        guard !isPostEditing, postEditJobId == nil, !row.run.isActive else { return }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.movie]
        panel.message = "选择已导出的视频。会另存为新成片并更新此任务，原片保留。"
        panel.prompt = "导入成片"
        panel.directoryURL = editroomRoot
        guard panel.runModal() == .OK, let file = panel.url else { return }
        Task {
            do { _ = try await publishEditroom(file, run: row.run.id, job: row.job, project: nil) }
            catch { showNotice(error.localizedDescription, isError: true) }
        }
    }

    private func publishEditroom(_ url: URL, run: String, job: BatchJob, project: URL?, digest: String? = nil) async throws -> String {
        guard !isPostEditing, postEditJobId == nil, let expected = job.outputPath, !expected.isEmpty,
              EditroomFiles.size(url) != nil else { throw studioError("没有可更新的任务成片，请使用独立导出。") }
        isPostEditing = true
        defer { isPostEditing = false }
        var body: [String: Any] = ["operation": "import_editroom", "save_final": true,
                                    "expected_output_path": expected, "replacement_path": url.path]
        if let project { body["editroom_project_path"] = project.path }
        if let digest { body["editroom_project_sha256"] = digest }
        let result = try await apiRequest(method: "POST",
            path: "/api/v1/studio/batches/\(run)/jobs/\(job.id)/post-edit", body: body, timeout: 110)
        guard let raw = result["batch"], let data = try? JSONSerialization.data(withJSONObject: raw),
              let batch = try? JSONDecoder().decode(BatchRecord.self, from: data), batch.id == run,
              let edited = batch.jobs.first(where: { $0.id == job.id }),
              let path = edited.savedMoviePath, edited.outputPath == path, path != expected,
              EditroomFiles.size(URL(fileURLWithPath: path)) != nil else {
            throw studioError("保存结果未能确认，请检查 FVideo 任务列表和本地服务版本。")
        }
        upsertBatch(batch)
        if currentBatch?.id == run { currentBatch = batch }
        postRecognizedCues = []
        postSplitPoints = []
        postAudioSplitPoints = []
        previewVideoPath = path
        showNotice("已保存成片并更新任务 #\(job.index)，原片已保留。", isError: false)
        return path
    }

    private func studioError(_ text: String) -> NSError {
        NSError(domain: "FVideo.Editroom", code: 1, userInfo: [NSLocalizedDescriptionKey: text])
    }
}
