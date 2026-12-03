import AppKit
import SwiftUI

@main
struct FVideoApp: App {
    init() {
        NSApplication.shared.setActivationPolicy(.regular)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    var body: some Scene {
        WindowGroup("FVideo Studio") {
            ContentView()
        }
        .windowStyle(.titleBar)
        .defaultSize(width: 1320, height: 820)
    }
}
