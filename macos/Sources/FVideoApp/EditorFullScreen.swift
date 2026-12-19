import AppKit
import SwiftUI

/// A document sheet cannot enter its own macOS full-screen space. Keep one
/// hosting view mounted for the entire edit, including both space transitions.
@MainActor
final class EditorFullScreen: NSObject, ObservableObject, NSWindowDelegate {
    @Published private(set) var size = CGSize(width: 1000, height: 820)
    @Published private(set) var isFullScreen = false
    @Published private(set) var closeRequest = 0
    private weak var window: NSWindow?
    private var transitioning = false

    fileprivate func attach(to window: NSWindow) {
        self.window = window
        window.delegate = self
        updateSize()
    }

    func toggle() {
        guard !transitioning, let window, window.attachedSheet == nil else { return }
        window.toggleFullScreen(nil)
    }

    func exit() {
        if isFullScreen { toggle() }
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard !transitioning, sender.attachedSheet == nil else { return false }
        // Route the red stoplight and Cmd-W through the editor's discard checks.
        if isFullScreen { exit() } else { closeRequest &+= 1 }
        return false
    }

    private func updateSize() {
        guard let bounds = window?.contentView?.bounds, !bounds.isEmpty,
              bounds.size != size else { return }
        size = bounds.size
    }

    func windowDidResize(_ notification: Notification) { updateSize() }

    func windowWillEnterFullScreen(_ notification: Notification) {
        transitioning = true
        isFullScreen = true
    }

    func windowWillExitFullScreen(_ notification: Notification) { transitioning = true }

    private func completeTransition(_ fullScreen: Bool) {
        transitioning = false
        if isFullScreen != fullScreen { isFullScreen = fullScreen }
        updateSize()
    }

    func windowDidEnterFullScreen(_ notification: Notification) { completeTransition(true) }
    func windowDidExitFullScreen(_ notification: Notification) { completeTransition(false) }
    func windowDidFailToEnterFullScreen(_ window: NSWindow) { completeTransition(false) }
    func windowDidFailToExitFullScreen(_ window: NSWindow) { completeTransition(true) }
}

@MainActor
struct EditorWindowPresenter<Content: View>: NSViewRepresentable {
    let jobID: String?
    @ViewBuilder let content: (String, EditorFullScreen) -> Content

    func makeNSView(context: Context) -> NSView { NSView() }
    func makeCoordinator() -> Coordinator { Coordinator() }

    func updateNSView(_ view: NSView, context: Context) {
        let coordinator = context.coordinator
        guard jobID != coordinator.jobID else { return }
        coordinator.jobID = jobID
        // Wait until this anchor has a window and SwiftUI has finished updating.
        DispatchQueue.main.async { [weak coordinator, weak view] in
            guard let coordinator, coordinator.jobID == jobID else { return }
            coordinator.dismiss()
            guard let jobID, let owner = view?.window else { return }
            coordinator.present(owner: owner) { content(jobID, $0) }
        }
    }

    static func dismantleNSView(_ nsView: NSView, coordinator: Coordinator) {
        coordinator.jobID = nil
        coordinator.dismiss()
    }

    @MainActor
    final class Coordinator {
        var jobID: String?
        private var editor: NSWindow?
        private weak var owner: NSWindow?
        private var ownerMonitor: Any?

        func present(owner: NSWindow, content: (EditorFullScreen) -> Content) {
            self.owner = owner
            let screen = owner.screen ?? NSScreen.main
            let area = screen?.visibleFrame ?? owner.frame
            let initial = CGSize(width: min(1000, area.width - 50), height: min(880, area.height - 64))
            let window = NSWindow(contentRect: NSRect(origin: .zero, size: initial),
                                  styleMask: [.titled, .closable, .resizable],
                                  backing: .buffered, defer: false, screen: screen)
            window.title = "FVideo 后期工具"
            window.isReleasedWhenClosed = false
            window.collectionBehavior = [.fullScreenPrimary]
            let state = EditorFullScreen()
            state.attach(to: window)
            let hosting = NSHostingView(rootView: content(state))
            // A fixed-size SwiftUI root must not constrain the full-screen frame.
            hosting.sizingOptions = []
            window.contentView = hosting
            window.contentMinSize = CGSize(width: min(initial.width, 920), height: min(initial.height, 660))
            window.setFrameOrigin(NSPoint(x: area.midX - window.frame.width / 2,
                                          y: area.midY - window.frame.height / 2))
            editor = window
            // Retain the sheet's guard against opening another job over unsaved edits.
            ownerMonitor = NSEvent.addLocalMonitorForEvents(
                matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown]
            ) { [weak owner, weak window] event in
                guard let owner, let window, event.window === owner else { return event }
                window.makeKeyAndOrderFront(nil)
                return nil
            }
            window.makeKeyAndOrderFront(nil)
        }

        func dismiss() {
            if let ownerMonitor { NSEvent.removeMonitor(ownerMonitor) }
            ownerMonitor = nil
            editor?.delegate = nil
            editor?.close()
            editor = nil
            owner?.makeKeyAndOrderFront(nil)
            owner = nil
        }
    }
}
