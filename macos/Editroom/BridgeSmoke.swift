import Foundation
import CryptoKit

// Standalone integration test. Uses only a temporary directory and locally generated fixtures.
@main
struct BridgeSmoke {
    static func main() async throws {
        let dir = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
        let helper = URL(fileURLWithPath: CommandLine.arguments[2])
        let root = dir.appendingPathComponent("工程")
        let service = EditroomProjects.shared
        func prepare(_ file: String, job: String = "../任务/一") async throws -> URL {
            try await service.prepare(source: dir.appendingPathComponent(file), run: "测试/一",
                                      job: job, root: root, helper: helper)
        }
        let movie = "竖屏 01.mp4"
        let source = dir.appendingPathComponent(movie)
        let original = try Data(contentsOf: source)
        let room = try await prepare(movie)
        precondition(room.path.hasPrefix(root.path + "/"))
        // Existing projects have no sidecar. Their revision hash must not change.
        let attrs = try source.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
        let fields = ["测试/一", "../任务/一", source.standardizedFileURL.path, String(attrs.fileSize!),
                      String(attrs.contentModificationDate!.timeIntervalSince1970)]
        let key = SHA256.hash(data: try JSONEncoder().encode(fields)).map { String(format: "%02x", $0) }.joined()
        precondition(room.deletingLastPathComponent().lastPathComponent == key)
        let fm = FileManager.default
        try fm.removeItem(at: room.deletingLastPathComponent().appendingPathComponent("FVideo.json"))
        let data = try Data(contentsOf: room)
        let json = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        let project = json["project"] as! [String: Any]
        let clips = project["clips"] as! [[String: Any]]
        precondition(clips.count == 2 && clips[0]["kind"] as? String == "video" && clips[1]["kind"] as? String == "audio")
        precondition(clips[0]["linkID"] != nil && clips[0]["linkID"] as? String == clips[1]["linkID"] as? String)
        precondition(project["width"] as? Int == 180 && project["height"] as? Int == 320 && project["fps"] as? Int == 24)
        let asset = (project["assets"] as! [[String: Any]])[0]
        let snapshot = room.deletingLastPathComponent().appendingPathComponent(asset["relativePath"] as! String)
        let duplicate = try Data(contentsOf: snapshot)
        precondition(snapshot.path.hasPrefix(root.path + "/") && duplicate == original)
        var edited = data
        edited.append(10)
        try edited.write(to: room)
        let reopened = try await prepare(movie)
        let saved = try Data(contentsOf: reopened)
        precondition(room == reopened && saved == edited)
        let other = try await prepare(movie, job: "不同任务")
        precondition(other != room)
        let silent = try await prepare("横屏.mp4")
        let silentJSON = try JSONSerialization.jsonObject(with: Data(contentsOf: silent)) as! [String: Any]
        let p = silentJSON["project"] as! [String: Any]
        precondition((p["clips"] as! [[String: Any]]).count == 1 && p["width"] as? Int == 320 && p["height"] as? Int == 180)
        let untouched = try Data(contentsOf: source)
        precondition(original == untouched)
        try Data(contentsOf: dir.appendingPathComponent("横屏.mp4")).write(to: source, options: .atomic)
        let newer = try await prepare(movie)
        let oldCopy = try Data(contentsOf: snapshot)
        precondition(newer != room && oldCopy == original)
        do {
            _ = try await prepare("无效.mp4")
            fatalError("Unexpected project for invalid media")
        } catch EditroomProjects.Failure.preparation {}
        let count = try FileManager.default.contentsOfDirectory(atPath: root.path).count
        precondition(count == 4)
        let srt = dir.appendingPathComponent("繁體.srt")
        func subtitled() async throws -> URL {
            try await service.prepare(source: source, run: "测试/一", job: "../任务/一", root: root,
                helper: helper, subtitle: srt, labels: .init(title: "试戴", region: "香港", version: "原片", filename: movie))
        }
        let cue = "1\n00:00:00,000 --> 00:00:00,900\n翡翠手鐲"
        try Data(cue.utf8).write(to: srt)
        let captioned = try await subtitled()
        precondition(captioned != newer)
        let captionedAgain = try await subtitled()
        precondition(captioned == captionedAgain)
        try Data((cue + "第二版").utf8).write(to: srt)
        let revised = try await subtitled()
        precondition(revised != captioned)
        try Data("bad".utf8).write(to: srt)
        do {
            _ = try await subtitled()
            fatalError("Invalid SRT accepted")
        } catch let error as EditroomProjects.SubtitleFailure {
            precondition(error.message.contains("第 1 段"))
        }
        let folders = try fm.contentsOfDirectory(atPath: root.path)
        precondition(folders.count == 6 && !folders.contains(where: { $0.hasPrefix(".prepare-") }))
        let plain = try await prepare(movie)
        precondition(plain == newer)
        let broken = dir.appendingPathComponent("空文件.mp4")
        try Data().write(to: broken)
        let missing = dir.appendingPathComponent("不存在.mp4")
        let versions = EditroomFile.available([("当前成片", missing.path), ("配乐版", source.path),
                                               ("副本", source.path), ("底片", broken.path)])
        precondition(versions.count == 1 && versions[0].title == "配乐版")
        let aliases = dir.appendingPathComponent("链接.mp4")
        try fm.createSymbolicLink(at: aliases, withDestinationURL: source)
        precondition(EditroomFiles.size(aliases) == nil)
        let silentCopy = silent.deletingLastPathComponent().appendingPathComponent("素材.mp4")
        try fm.removeItem(at: silentCopy)
        try fm.createSymbolicLink(at: silentCopy, withDestinationURL: source)
        do {
            _ = try await prepare("横屏.mp4")
            fatalError("Symlink accepted as a managed copy")
        } catch EditroomProjects.Failure.incomplete {}
        let badRoom = other
        try Data().write(to: badRoom)
        try fm.removeItem(at: source)
        try fm.removeItem(at: srt)
        let docs = try EditroomFiles.library(at: root)
        precondition(docs.count == 6 && docs.filter { $0.matches("香港") && $0.matches("繁體") }.count == 2)
        precondition(zip(docs, docs.dropFirst()).allSatisfy { $0.modified >= $1.modified })
        func document(_ url: URL) -> EditroomDocument {
            docs.first { $0.id.resolvingSymlinksInPath() == url.resolvingSymlinksInPath() }!
        }
        let legacy = document(room)
        precondition(legacy.snapshot?.resolvingSymlinksInPath() == snapshot.resolvingSymlinksInPath())
        precondition(legacy.labels.title == "竖屏 01")
        precondition(document(silent).snapshot == nil && !document(badRoom).readable)
        let preserved = try Data(contentsOf: room)
        precondition(preserved == edited)
        print("PASS: Editroom timeline, silent source, legacy keys, offline library, subtitle revisions, isolation, failed imports and broken files")
    }
}
