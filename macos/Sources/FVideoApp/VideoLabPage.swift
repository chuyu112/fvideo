import AVKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

struct VideoLabTabs: View {
    let vm: AppViewModel
    @ObservedObject var controller: VideoLabController

    var body: some View {
        HStack(spacing: 6) {
            Picker("工作区", selection: Binding(
                get: { controller.selected },
                set: { controller.select($0, model: vm) }
            )) {
                ForEach(VideoLabTab.allCases, id: \.self) { tab in
                    Text(tab.title).tag(tab)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            .help("在制作台创作，查看视频库与全库评价，或实时拆解新片")

            if controller.running > 0 {
                Text("\(controller.running)")
                    .font(.caption2.bold().monospacedDigit())
                    .foregroundStyle(.teal)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 3)
                    .background(.teal.opacity(0.13), in: Capsule())
                    .help("拆解与创作任务进行中")
                    .accessibilityLabel("进行中任务 \(controller.running) 个")
            }
        }
    }
}

struct VideoLabPage: View {
    @ObservedObject var controller: VideoLabController

    var body: some View {
        ZStack {
            VideoLabBrowser(controller: controller, hidden: controller.inStudio || controller.loading || controller.problem != nil)
            if let message = controller.problem {
                VStack(spacing: 15) {
                    Label("视频工作区暂时无法打开", systemImage: "exclamationmark.triangle").font(.headline)
                    Text(message).foregroundStyle(.secondary).multilineTextAlignment(.center).textSelection(.enabled)
                    Button("重新连接") { controller.connect() }.buttonStyle(.borderedProminent)
                }
                .padding(24)
            } else if controller.loading {
                ProgressView("正在连接本地视频库…")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(NSColor.windowBackgroundColor))
    }
}

private struct VideoLabBrowser: NSViewRepresentable {
    let controller: VideoLabController
    let hidden: Bool

    func makeNSView(context: Context) -> WKWebView { controller.makeBrowser() }

    func updateNSView(_ view: WKWebView, context: Context) {
        if view.isHidden != hidden { view.isHidden = hidden }
    }

    static func dismantleNSView(_ view: WKWebView, coordinator: ()) {
        (view.navigationDelegate as? VideoLabController)?.detach()
        view.configuration.userContentController.removeAllScriptMessageHandlers()
        view.navigationDelegate = nil
        view.uiDelegate = nil
        view.stopLoading()
        view.pauseAllMediaPlayback()
    }
}

@MainActor
final class VideoLabController: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    @Published private(set) var selected: VideoLabTab = .studio
    @Published private(set) var running = 0
    @Published private(set) var referenceRevision = 0
    @Published private(set) var loading = true
    @Published private(set) var problem: String?
    private(set) var hasOpened = false
    var inStudio: Bool { selected == .studio }

    // WKUserContentController retains its handlers. Keep the reverse references weak.
    private weak var browser: WKWebView?
    private weak var vm: AppViewModel?
    private var startup: Task<Void, Never>?
    private var lastLibrary = "library"
    private var requested = VideoLabTab.library
    private var choosingReference = false

    func select(_ tab: VideoLabTab, model: AppViewModel, pickingReference: Bool = false) {
        guard selected != tab else { return }
        vm = model
        let window = browser?.window ?? NSApp?.keyWindow
        window?.makeFirstResponder(nil)
        if tab == .studio {
            browser?.pauseAllMediaPlayback()
            if let web = browser, VideoLabService.isPage(web.url) {
                web.callAsyncJavaScript("window.JadeHost?.pause?.()", arguments: [:], in: nil, in: .page, completionHandler: nil)
            }
            selected = .studio
            return
        }
        if inStudio {
            if model.isPlayingRefAudio { model.stopAudioPreview() }
            if let root = window?.contentView { pauseStudioPlayers(in: root) }
        }
        hasOpened = true
        requested = tab
        choosingReference = pickingReference && tab == .library
        if choosingReference && lastLibrary == "summary" { lastLibrary = "library" }
        selected = tab
        if !loading && problem == nil {
            routeToRequestedTab()
        }
    }

    private func pauseStudioPlayers(in view: NSView) {
        if view === browser { return }
        if let player = view as? AVPlayerView {
            player.player?.pause()
            return
        }
        for child in view.subviews { pauseStudioPlayers(in: child) }
    }

    private func routeToRequestedTab() {
        guard let web = browser, VideoLabService.isPage(web.url) else { return }
        let current = web.url?.fragment ?? ""
        if let saved = VideoLabTab.libraryRoute(current) { lastLibrary = saved }
        let next = requested.destination(current: current, lastLibrary: lastLibrary, pickingReference: choosingReference)
        guard next != nil || choosingReference else { return }
        choosingReference = false
        web.pauseAllMediaPlayback()
        // Only a fixed tab slug or a validated library ID is passed to the page.
        web.callAsyncJavaScript("""
            document.querySelector('dialog[open]')?.close();
            if (next) location.hash = next;
            """, arguments: ["next": next ?? ""], in: nil, in: .page, completionHandler: nil)
    }

    func makeBrowser() -> WKWebView {
        let config = WKWebViewConfiguration()
        for name in ["jadeDraft", "jadeRoute", "jadeActivity", "jadeRemix"] {
            config.userContentController.add(self, name: name)
        }
        config.mediaTypesRequiringUserActionForPlayback = .audio
        config.preferences.isElementFullscreenEnabled = true
        if #available(macOS 14, *) { config.preferences.inactiveSchedulingPolicy = .throttle }
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        browser = web
        connect()
        return web
    }

    func detach() {
        startup?.cancel()
        startup = nil
        browser = nil
    }

    func connect() {
        guard let root = vm?.projectRoot else { return }
        startup?.cancel()
        browser?.stopLoading()
        if problem != nil { problem = nil }
        if !loading { loading = true }
        startup = Task { [weak self] in
            do {
                try await VideoLabService.ensureRunning(projectRoot: root)
                try Task.checkCancellation()
                guard let self, let web = self.browser else { return }
                var url = URLComponents(url: VideoLabService.base, resolvingAgainstBaseURL: false)!
                url.fragment = self.requested.destination(current: nil, lastLibrary: self.lastLibrary)
                web.load(URLRequest(url: url.url!, cachePolicy: .reloadIgnoringLocalCacheData))
            } catch {
                if !Task.isCancelled { self?.fail(error.localizedDescription) }
            }
        }
    }

    private func fail(_ message: String) {
        problem = message
        loading = false
        browser?.pauseAllMediaPlayback()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard VideoLabService.isPage(webView.url), problem == nil else { return }
        let wasLoading = loading
        loading = false
        if wasLoading && !inStudio { routeToRequestedTab() }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.targetFrame?.isMainFrame == true, VideoLabService.isPage(action.request.url) {
            decisionHandler(.allow)
            return
        }
        decisionHandler(.cancel)
        guard !inStudio, let url = action.request.url, VideoLabService.isExport(url),
              action.sourceFrame.isMainFrame, VideoLabService.isPage(webView.url),
              let window = webView.window else { return }
        saveMarkdown(url, in: window)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard response.isForMainFrame, VideoLabService.isPage(response.response.url),
              (response.response as? HTTPURLResponse)?.statusCode == 200,
              response.response.mimeType == "text/html" else {
            decisionHandler(.cancel)
            if response.isForMainFrame { fail("本地服务未返回有效的工作区页面。") }
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { fail(error.localizedDescription) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { fail(error.localizedDescription) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        fail("页面进程已结束，重新连接即可查看本地视频库。")
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard !inStudio, let window = webView.window, frame.isMainFrame, VideoLabService.isPage(webView.url) else {
            completionHandler(nil)
            return
        }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.allowedContentTypes = ["mp4", "mov", "m4v", "webm"].compactMap { UTType(filenameExtension: $0) }
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.urls : nil)
        }
    }

    private func saveMarkdown(_ url: URL, in window: NSWindow) {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [UTType(filenameExtension: "md") ?? .plainText]
        let kind: String
        if url.path.hasPrefix("/api/generator/") { kind = "爆款文案与提示词" }
        else if url.path.hasPrefix("/api/live/") { kind = "实时拆解" }
        else { kind = "视频拆解" }
        panel.nameFieldStringValue = url.lastPathComponent == "all" ? "全库视频拆解.md" : "\(url.lastPathComponent) \(kind).md"
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let destination = panel.url else { return }
            Task { @MainActor in
                do {
                    let data = try await VideoLabService.get(url)
                    try data.write(to: destination, options: .atomic)
                } catch {
                    _ = await NSAlert(error: error).beginSheetModal(for: window)
                }
            }
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        let origin = message.frameInfo.securityOrigin
        guard let web = browser, message.frameInfo.isMainFrame,
              origin.protocol == VideoLabService.base.scheme, origin.host == VideoLabService.base.host,
              origin.port == VideoLabService.base.port, message.webView === web,
              VideoLabService.isPage(web.url), let fields = message.body as? [String: Any] else { return }
        receiveTrustedMessage(message.name, fields: fields)
    }

    private func receiveTrustedMessage(_ name: String, fields: [String: Any]) {
        guard let vm else { return }
        switch name {
        case "jadeActivity":
            if let count = fields["running"] as? Int, count >= 0 && count != running {
                running = count
                if #available(macOS 14, *) {
                    browser?.configuration.preferences.inactiveSchedulingPolicy = count > 0 ? .none : .throttle
                }
            }
        case "jadeRoute":
            guard let page = fields["page"] as? String, let tab = VideoLabTab.section(page) else { return }
            let hash = (fields["hash"] as? String)?.trimmingCharacters(in: CharacterSet(charactersIn: "#")) ?? browser?.url?.fragment
            if tab == .library, let saved = VideoLabTab.libraryRoute(hash) { lastLibrary = saved }
            guard !inStudio, !loading else { return }
            // This is a notification, not a request to re-render the user's form.
            requested = tab
            if selected != tab { selected = tab }
        case "jadeRemix":
            guard !inStudio, let id = fields["id"] as? String, VideoLabService.isReference(id) else { return }
            select(.studio, model: vm)
            vm.useJadeReference(id: id)
            referenceRevision &+= 1
        case "jadeDraft":
            guard !inStudio, let title = fields["title"] as? String, let copy = fields["copy"] as? String,
                  let prompt = fields["prompt"] as? String, !copy.isEmpty || !prompt.isEmpty else { return }
            let draft = "【视频拆解 · \(title)】\n\n口播文案\n\(copy)\n\n分镜提示词\n\(prompt)"
            vm.piInput += (vm.piInput.isEmpty ? "" : "\n\n") + draft
            vm.showNotice("草稿已追加到导演台输入框，可编辑后再发送。", isError: false)
            select(.studio, model: vm)
        default:
            break
        }
    }
}
