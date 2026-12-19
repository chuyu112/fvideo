import SwiftUI

/// Only task-bound documents opened by the Studio get a "save to task" action.
/// Regular File > Save and Export remain local, including in the standalone preview.
struct FVideoTaskTools: View {
    @ObservedObject var model: EditorModel
    @State private var busy = false

    private var context: (URL, EditroomLink)? {
        guard let file = model.fileURL, let link = EditroomLink.read(file),
              NSRunningApplication(processIdentifier: link.hostPID)?.bundleIdentifier == "com.fvideo.studio.macos"
        else { return nil }
        return (file, link)
    }

    var body: some View {
        if let file = model.fileURL, FileManager.default.fileExists(atPath: EditroomLink.location(file).path) {
            HStack(spacing: 8) {
                Menu("FVideo 工具") {
                    Button("导入已有配音…") { send(.recordings) }
                    Divider()
                    Text("处理任务当前成片，时间轴修改请先保存成片")
                    Button("语音覆盖与人声分离") { send(.voice) }
                    Button("智能字幕与双语翻译") { send(.subtitles) }
                    Button("素材与图层") { send(.materials) }
                    Button("画面调整与合并") { send(.picture) }
                    Button("贴纸") { send(.stickers) }
                    Button("特效") { send(.effects) }
                    Button("恢复原片与分享") { send(.share) }
                }
                .fixedSize()
                if busy {
                    ProgressView().controlSize(.small)
                } else {
                    PillButton(title: "保存成片", prominent: true) { send(.save) }
                        .help("保存可编辑工程并渲染成片，更新对应的 FVideo 任务，保留原片")
                }
            }
            .padding(.trailing, 8)
            .disabled(busy)
        }
    }

    @MainActor private func send(_ action: EditroomLink.Action) {
        guard !busy else { return }
        guard let (document, link) = context else {
            model.importError = "请先在 FVideo 的对应任务中点「视频剪辑」重新连接。"
            return
        }
        model.pause()
        if action == .save {
            model.save()
            guard !model.isDirty else { return }
        }
        let editor = model
        let ticket = EditroomLink.Ticket(id: UUID(), project: document)
        let snapshot = editor.project
        let digest = action == .save ? (try? EditroomLink.projectDigest(document)) : nil
        if action == .save && digest == nil {
            editor.importError = "无法核对保存的工程，请确认文件可读且不超过 32 MB。"
            return
        }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                if action == .save {
                    try await FVideoRender.render(snapshot, to: ticket.movie)
                    guard editor.fileURL == document, editor.project == snapshot,
                          try EditroomLink.projectDigest(document) == digest else {
                        try? FileManager.default.removeItem(at: ticket.movie)
                        throw issue("渲染期间工程已变化，请重新保存成片。")
                    }
                }
                guard EditroomLink.read(document)?.token == link.token else {
                    throw issue("工程连接已更新，请再试一次。")
                }
                // A running Studio 1.2.0 can still open its helper during an upgrade.
                let payload: Data
                if (link.handoffVersion ?? 1) >= 2 {
                    payload = try JSONEncoder().encode(EditroomLink.Request(action: action, projectSHA256: digest))
                } else {
                    payload = try JSONEncoder().encode(action)
                }
                try payload.write(to: ticket.request, options: .withoutOverwriting)
                DistributedNotificationCenter.default().postNotificationName(
                    EditroomLink.signal, object: link.token.uuidString,
                    userInfo: ["ticket": ticket.id.uuidString], deliverImmediately: true)
                let response = try await reply(to: ticket)
                if let error = response.error { throw issue(error) }
                if action == .recordings {
                    guard editor.fileURL == document else { return }
                    try chooseRecording(response.recordings ?? [], document: document, editor: editor)
                } else if let path = response.output {
                    let alert = NSAlert()
                    alert.messageText = "已保存成片并更新 FVideo 任务"
                    alert.informativeText = link.title + "\n" + path
                    alert.addButton(withTitle: "继续剪辑")
                    alert.addButton(withTitle: "显示成片")
                    if alert.runModal() == .alertSecondButtonReturn {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                    }
                }
            } catch {
                try? FileManager.default.removeItem(at: ticket.request)
                let alert = NSAlert()
                alert.messageText = "FVideo · " + error.localizedDescription
                let hasMovie = FileManager.default.fileExists(atPath: ticket.movie.path)
                alert.informativeText = hasMovie ? "已保留本地渲染文件。请检查任务版本后再导入。" : "工程已保留。"
                alert.addButton(withTitle: "知道了")
                if hasMovie { alert.addButton(withTitle: "显示文件") }
                if alert.runModal() == .alertSecondButtonReturn {
                    NSWorkspace.shared.activateFileViewerSelecting([ticket.movie])
                }
            }
        }
    }

    private func reply(to ticket: EditroomLink.Ticket) async throws -> EditroomLink.Reply {
        let until = Date().addingTimeInterval(120)
        while Date() < until {
            if let data = try? Data(contentsOf: ticket.reply) {
                defer { try? FileManager.default.removeItem(at: ticket.reply) }
                return try JSONDecoder().decode(EditroomLink.Reply.self, from: data)
            }
            try await Task.sleep(nanoseconds: 200_000_000)
        }
        throw issue("未收到 FVideo 回执。请检查任务状态，再从任务列表重新打开工程。")
    }

    @MainActor private func chooseRecording(_ items: [EditroomLink.Recording], document: URL, editor: EditorModel) throws {
        guard !items.isEmpty else { throw issue("语音工作台没有可用的本地录音。") }
        let alert = NSAlert()
        alert.messageText = "导入 FVideo 配音"
        alert.informativeText = "选中的录音会复制到工程中，可从素材库拖入音轨。"
        let menu = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 380, height: 28))
        for (i, item) in items.enumerated() { menu.addItem(withTitle: "\(i + 1) · " + item.label) }
        alert.accessoryView = menu
        alert.addButton(withTitle: "导入")
        alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn, items.indices.contains(menu.indexOfSelectedItem) else { return }
        let source = URL(fileURLWithPath: items[menu.indexOfSelectedItem].path)
        let copy = document.deletingLastPathComponent().appendingPathComponent("配音-" + UUID().uuidString)
            .appendingPathExtension(source.pathExtension)
        try FileManager.default.copyItem(at: source, to: copy)
        editor.importFiles([copy], offerMatch: false)
    }

    private func issue(_ message: String) -> NSError {
        NSError(domain: "FVideo", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
    }
}
