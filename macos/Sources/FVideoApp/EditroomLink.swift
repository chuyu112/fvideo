import CryptoKit
import Foundation

/// Shared by the two local processes. No task IDs, paths or media travel over
/// distributed notifications. Only the host knows which task a ticket belongs to.
struct EditroomLink: Codable {
    static let signal = Notification.Name("com.fvideo.studio.editroom.request")
    let token: UUID
    let hostPID: Int32
    let title: String
    let document: String
    var handoffVersion: Int?

    enum Action: String, Codable {
        case save, recordings, picture, subtitles, voice, materials, stickers, effects, share
        var tab: Int? {
            switch self {
            case .picture, .share: return 0
            case .subtitles: return 1
            case .voice: return 2
            case .materials: return 3
            case .stickers: return 4
            case .effects: return 5
            default: return nil
            }
        }
    }
    struct Recording: Codable {
        let label: String
        let path: String
    }
    struct Reply: Codable {
        var error: String?
        var output: String?
        var recordings: [Recording]?
    }
    struct Request: Codable {
        let action: Action
        let projectSHA256: String?
    }

    static func digest(_ bytes: Data) -> String {
        SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    }

    static func projectDigest(_ file: URL) throws -> String {
        let attrs = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard attrs.isRegularFile == true, attrs.isSymbolicLink == false, let size = attrs.fileSize,
              size > 0, size <= 32 * 1024 * 1024 else { throw CocoaError(.fileReadCorruptFile) }
        return digest(try Data(contentsOf: file))
    }
    struct Ticket {
        let id: UUID
        let project: URL
        var base: URL {
            project.deletingLastPathComponent().appendingPathComponent(".fvideo-" + id.uuidString)
        }
        var movie: URL { base.appendingPathExtension("mp4") }
        var request: URL { base.appendingPathExtension("json") }
        var reply: URL { base.appendingPathExtension("reply") }
    }

    static func location(_ project: URL) -> URL { project.appendingPathExtension("fvideo-link") }

    static func read(_ project: URL) -> Self? {
        let url = location(project)
        guard let attrs = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
              attrs.isRegularFile == true, attrs.isSymbolicLink == false, let size = attrs.fileSize, size < 65536,
              let bytes = try? Data(contentsOf: url), bytes.count < 65536,
              let value = try? JSONDecoder().decode(Self.self, from: bytes),
              value.document == project.lastPathComponent else { return nil }
        return value
    }
}
