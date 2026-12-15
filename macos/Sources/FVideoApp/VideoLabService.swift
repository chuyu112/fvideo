import Foundation

/// The video index is a separate local process. Switching tabs must not interrupt imports.
enum VideoLabService {
    static let base = URL(string: "http://127.0.0.1:18796/")!

    static func isLocal(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == base.scheme && url.host == base.host && url.port == base.port &&
            url.user == nil && url.password == nil
    }

    static func isPage(_ url: URL?) -> Bool {
        isLocal(url) && url?.path == "/"
    }

    static func isExport(_ url: URL) -> Bool {
        isLocal(url) && url.query == nil && url.fragment == nil &&
            url.path.range(of: #"^/api/((live/)?export/[a-zA-Z0-9_-]+|generator/export/[a-f0-9]{24})\z"#,
                           options: .regularExpression) != nil
    }

    static func isReference(_ id: String) -> Bool {
        id.range(of: #"^([PZNO][0-9]{2}|U[a-f0-9]{16})\z"#, options: .regularExpression) != nil
    }

    private final class LocalRequest: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask,
                        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                        completionHandler: @escaping (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    static func get(_ url: URL, timeout: TimeInterval = 30) async throws -> Data {
        guard isLocal(url) else { throw URLError(.badURL) }
        let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        let (data, response) = try await URLSession.shared.data(for: request, delegate: LocalRequest())
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }

    private static func healthy() async throws -> Bool {
        struct Health: Decodable {
            let service: String
            let live: Int?
        }
        do {
            let data = try await get(base.appendingPathComponent("api/health"), timeout: 1.5)
            let health = try JSONDecoder().decode(Health.self, from: data)
            guard health.service == "jade-lab-v1" else {
                throw URLError(.badServerResponse)
            }
            guard health.live == 1 else {
                throw Failure("端口 18796 正在运行旧版视频拆解服务。请等当前任务完成后重启新版服务，再点“重新连接”。")
            }
            return true
        } catch let error as Failure {
            throw error
        } catch let error as URLError where [.cannotConnectToHost, .timedOut, .networkConnectionLost].contains(error.code) {
            return false
        } catch {
            try Task.checkCancellation()
            throw Failure("端口 18796 的服务未通过验证。请检查本机视频拆解服务。")
        }
    }

    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ text: String) { errorDescription = text }
    }

    static func ensureRunning(projectRoot: URL) async throws {
        if try await healthy() { return }
        try Task.checkCancellation()
        let files = FileManager.default
        let home = files.homeDirectoryForCurrentUser
        let roots = [projectRoot.deletingLastPathComponent(), home.appendingPathComponent("Documents")]
        let candidates = roots.map { $0.appendingPathComponent("jade video/jade_lab/server.py") }
        guard let script = candidates.first(where: { files.isReadableFile(atPath: $0.path) }) else {
            throw Failure("未找到 jade video/jade_lab/server.py。请把 jade video 放在 fvideo 旁边或“文稿”目录中。")
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script.path]
        process.currentDirectoryURL = script.deletingLastPathComponent().deletingLastPathComponent()
        var env = ProcessInfo.processInfo.environment
        let paths = [
            home.appendingPathComponent(".local/bin").path,
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS",
            "/opt/homebrew/bin", "/usr/local/bin", env["PATH"] ?? "/usr/bin:/bin"
        ]
        env["PATH"] = paths.joined(separator: ":")
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        for _ in 0..<60 {
            try await Task.sleep(nanoseconds: 200_000_000)
            if try await healthy() { return }
            if !process.isRunning {
                throw Failure("本地视频拆解服务已退出（\(process.terminationStatus)）。请检查 jade_lab/server.py 和端口 18796。")
            }
        }
        throw Failure("本地视频拆解服务启动超时。请稍后重试。")
    }
}

/// A library detail or summary belongs to the same native tab. Preserve a deep link
/// when returning from the studio, including the exact case or live analysis.
enum VideoLabTab: String, CaseIterable {
    case studio, library, live

    var title: String {
        switch self {
        case .studio: return "制作台"
        case .library: return "视频拆解"
        case .live: return "爆款实时拆解"
        }
    }

    static func section(_ name: String) -> Self? {
        switch name {
        case "library", "summary": return .library
        case "live": return .live
        default: return nil
        }
    }

    static func libraryRoute(_ fragment: String?) -> String? {
        guard let fragment, fragment.range(of: #"^(library(/[a-zA-Z0-9_-]+)?|summary)\z"#,
                                           options: .regularExpression) != nil else { return nil }
        return fragment
    }

    func destination(current: String?, lastLibrary: String, pickingReference: Bool = false) -> String? {
        guard self != .studio else { return nil }
        if self == .library && pickingReference {
            if let current, Self.libraryRoute(current) != nil && current != "summary" { return nil }
            return lastLibrary == "summary" ? "library" : Self.libraryRoute(lastLibrary) ?? "library"
        }
        if let current {
            let page = current.split(separator: "/").first.map(String.init) ?? "library"
            if Self.section(page) == self { return nil }
        }
        return self == .library ? Self.libraryRoute(lastLibrary) ?? "library" : rawValue
    }
}
