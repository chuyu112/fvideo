import Foundation

/// A project can outlive the Studio record and the original. Only store display
/// labels with new projects. The editor owns the .room document, including edits.
struct EditroomLabels: Codable {
    var title: String
    var region: String
    var version: String
    var filename: String
    var subtitle: String?
}

struct EditroomDocument: Identifiable {
    let id: URL
    let labels: EditroomLabels
    let modified: Date
    let snapshot: URL?
    let readable: Bool

    func matches(_ query: String) -> Bool {
        query.isEmpty || [labels.title, labels.region, labels.version, labels.filename,
                          labels.subtitle ?? "", id.lastPathComponent]
            .contains { $0.localizedCaseInsensitiveContains(query) }
    }
}

struct EditroomFile: Identifiable, Hashable {
    let title: String
    let id: URL

    static func available(_ choices: [(String, String?)], srt: Bool = false) -> [Self] {
        var seen = Set<URL>()
        return choices.compactMap { title, path in
            guard let path, !path.isEmpty else { return nil }
            let url = URL(fileURLWithPath: path).standardizedFileURL
            guard (!srt || url.pathExtension.lowercased() == "srt"),
                  seen.insert(url).inserted, EditroomFiles.size(url) != nil else { return nil }
            return Self(title: title, id: url)
        }
    }
}

enum EditroomFiles {
    static func directory(_ url: URL) -> Bool {
        let info = try? url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        return info?.isDirectory == true && info?.isSymbolicLink == false
    }

    static func size(_ url: URL) -> Int? {
        guard url.isFileURL, let info = try? url.resourceValues(forKeys: [
            .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey, .isReadableKey
        ]), info.isRegularFile == true, info.isSymbolicLink == false,
            info.isReadable == true, let bytes = info.fileSize, bytes > 0 else { return nil }
        return bytes
    }

    static func library(at root: URL) throws -> [EditroomDocument] {
        let fm = FileManager.default
        guard fm.fileExists(atPath: root.path) else { return [] }
        guard directory(root) else { throw EditroomProjects.Failure.incomplete }
        let folders = try fm.contentsOfDirectory(at: root, includingPropertiesForKeys: [
            .isDirectoryKey, .isSymbolicLinkKey
        ], options: .skipsHiddenFiles)
        var result: [EditroomDocument] = []
        for folder in folders where directory(folder) {
            let key = folder.lastPathComponent
            guard key.count == 64, key.allSatisfy(\.isHexDigit),
                  let files = try? fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: [
                    .contentModificationDateKey, .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey, .isReadableKey
                  ], options: .skipsHiddenFiles) else { continue }
            let copy = files.first { $0.deletingPathExtension().lastPathComponent == "素材" && size($0) != nil }
            let sidecar = folder.appendingPathComponent("FVideo.json")
            var labels: EditroomLabels?
            if let length = size(sidecar), length <= 65536, let data = try? Data(contentsOf: sidecar) {
                labels = try? JSONDecoder().decode(EditroomLabels.self, from: data)
            }
            for room in files where room.pathExtension.lowercased() == "room" {
                let name = room.deletingPathExtension().lastPathComponent
                let suffix = "-" + key.prefix(6)
                let title = name.hasSuffix(suffix) ? String(name.dropLast(suffix.count)) : name
                let fallback = EditroomLabels(title: title, region: "", version: "本地工程", filename: room.lastPathComponent)
                let date = try? room.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
                result.append(EditroomDocument(id: room, labels: name.hasSuffix(suffix) ? labels ?? fallback : fallback,
                    modified: date ?? .distantPast, snapshot: copy, readable: size(room) != nil))
            }
        }
        return result.sorted { $0.modified == $1.modified ? $0.id.path < $1.id.path : $0.modified > $1.modified }
    }
}

extension EditroomLink {
    static func validProject(_ project: URL, in root: URL) -> Bool {
        let dir = project.deletingLastPathComponent()
        let key = dir.lastPathComponent
        guard project.isFileURL, project.pathExtension.lowercased() == "room",
              key.count == 64, key.allSatisfy(\.isHexDigit),
              dir.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path,
              project.resolvingSymlinksInPath().deletingLastPathComponent().path ==
              root.resolvingSymlinksInPath().appendingPathComponent(key).path else { return false }
        return EditroomFiles.directory(root) && EditroomFiles.directory(dir) && EditroomFiles.size(project) != nil
    }
}
