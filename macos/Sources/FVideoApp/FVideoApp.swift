import AppKit
import SwiftUI

@main
struct FVideoApp: App {
    init() {
        _ = EditroomBridge.launchExecutableID
        NSApplication.shared.setActivationPolicy(.regular)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    var body: some Scene {
        let preview = Bundle.main.bundleIdentifier == "com.fvideo.studio.editroompreview"
        WindowGroup(preview ? "FVideo · Editroom" : "FVideo Studio") {
            if preview {
                EditroomTaskPicker()
            } else {
                ContentView()
            }
        }
        .windowStyle(.titleBar)
        .defaultSize(width: preview ? 820 : 1320, height: preview ? 580 : 820)
    }
}
