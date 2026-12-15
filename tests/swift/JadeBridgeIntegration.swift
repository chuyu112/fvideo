// Standalone offline integration test. Link the actual VideoLabPage, VideoLabService
// and JadeRemix sources. No production AppViewModel, queue writes or model calls.
import AppKit
import WebKit
import SwiftUI

@MainActor
final class AppViewModel: ObservableObject {
    var creationMode = CreationMode.template
    var jadeReference: JadeReference?
    var jadeReferenceLoading = false
    var jadeReferenceError = ""
    var jadeRequest: Task<Void, Never>?
    var jadeAxes = Set(["hook", "pace", "conversion"])
    var jadeGoal = "询价"
    let projectRoot = URL(fileURLWithPath: "/nonexistent/test-studio")
    var piInput = "保留这份未发送的稿件"
    var isPlayingRefAudio = false
    func stopAudioPreview() {}
    func showNotice(_ text: String, isError: Bool) { precondition(!isError, text) }
}

@main
struct JadeBridgeIntegration {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        Task { @MainActor in
            do {
                let vm = AppViewModel()
                let controller = VideoLabController()
                controller.select(.library, model: vm)
                let web = controller.makeBrowser()
                defer { controller.detach() }
                @MainActor func until(_ condition: String) async throws {
                    for _ in 0..<140 {
                        guard controller.problem == nil else { throw VideoLabService.Failure(controller.problem!) }
                        if !controller.loading, (try? await web.evaluateJavaScript(condition)) as? Bool == true { return }
                        try await Task.sleep(nanoseconds: 75_000_000)
                    }
                    throw VideoLabService.Failure("Timed out: \(condition) \(web.url?.absoluteString ?? "nil")")
                }
                try await until("!!document.querySelector('body.embedded.remix .case-head [data-action=remix]')")
                precondition(controller.selected == .library)
                // Send a test event through WebKit's real script message channel.
                @MainActor func verifyReference(_ key: String) async throws {
                    guard VideoLabService.isReference(key) else { throw URLError(.badURL) }
                    web.callAsyncJavaScript(
                        "window.webkit.messageHandlers.jadeRemix.postMessage({id:key});return true",
                        arguments: ["key":key], in:nil, in:.page, completionHandler:nil)
                    for _ in 0..<70 {
                        if !vm.jadeReferenceLoading && vm.jadeReference?.id == key { break }
                        try await Task.sleep(nanoseconds: 50_000_000)
                    }
                    guard controller.inStudio && vm.creationMode == .remix && vm.jadeReference?.id == key else {
                        throw VideoLabService.Failure("Missing reference \(key): " + vm.jadeReferenceError)
                    }
                    let body = try vm.jadeReference!.writingSettings(axes: vm.jadeAxes, goal: vm.jadeGoal)
                    let pin = (body["skeleton_pool"] as? [[String:Any]])?.first
                    let control = (pin?["jadeReference"] as? [String:Any])
                    precondition(control?["id"] as? String == key)
                    precondition(control?["goal"] as? String == vm.jadeGoal)
                    precondition(control?["axes"] as? [String] == ["hook","pace","conversion"])
                    precondition(JSONSerialization.isValidJSONObject(body))
                    print("WebKit → Studio:", key, pin?["shortTag"] as? String ?? "")
                }
                try await verifyReference("P04")
                controller.select(.live, model:vm)
                try await until("location.hash === '#live' && !!document.getElementById('lv-upload')")
                vm.jadeGoal = "到店"
                try await verifyReference("N04")
                precondition(vm.piInput == "保留这份未发送的稿件" && controller.referenceRevision == 2)
                controller.select(.library,model:vm,pickingReference:true)
                try await until("location.hash.startsWith('#library') && !!document.getElementById('video')")
                print("PASS: real WebKit navigation, trusted bridge, preserved draft, two different reference snapshots")
                exit(0)
            } catch {
                print("FAIL:",error.localizedDescription)
                exit(1)
            }
        }
        app.run()
    }
}
