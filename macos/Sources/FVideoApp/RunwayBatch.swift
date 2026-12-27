import SwiftUI
import Combine

/// Each slot owns its controls and pending requests. Switching the editor never redirects a response.
@MainActor
final class RunwaySlot: ObservableObject, Identifiable {
    let id: Int
    private let vm: AppViewModel

    init(id: Int, vm: AppViewModel) {
        self.id = id
        self.vm = vm
    }

    nonisolated static func path(_ id: Int, _ suffix: String = "") -> String {
        "/api/v1/studio/tvc/runway" + (id == 1 ? "" : "/slots/\(id)") + suffix
    }
    @Published var project: RunwayProject?
    @Published var takeCount = 1
    @Published var postTitles = true
    @Published var switchedFromModelTitles = false
    @Published var approval: RunwayApproval?
    @Published var refreshID = 0
    @Published var activity = ""
    private(set) var submitting = false
    @Published var problem = ""
    @Published var copied = false
    @Published var keywords = ""
    @Published var styleProblem = ""
    @Published var writer = ""
    @Published var pendingWrite: Task<Void, Never>?
    @Published var writeProblem = ""

    var hasKeywords: Bool { !keywords.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    var writers: [LLMModelSpec] {
        vm.llmModels.filter { $0.provider == "codex" || $0.provider == "agy" }
    }

    func currentDraft(_ snapshot: RunwayProject) -> Bool {
        pendingWrite == nil && writeProblem.isEmpty && writer == snapshot.writer && !hasKeywords
    }

    func titleMode(_ project: RunwayProject) -> RunwayTitleMode {
        project.modelTitles == true ? .model : (postTitles ? .post : .clean)
    }

    func plan(_ project: RunwayProject) -> RunwayApproval {
        RunwayApproval(slot: id, project: project, titleMode: titleMode(project), count: takeCount)
    }

    func cancelPending() {
        pendingWrite?.cancel()
        pendingWrite = nil
    }

    func write(_ snapshot: RunwayProject, completion: ((RunwayProject) -> Void)? = nil) {
        cancelPending()
        guard activity.isEmpty, !snapshot.running, snapshot.status != "disconnected",
              snapshot.promptRevision == project?.promptRevision, snapshot.order == project?.order else { return }
        guard writer.isEmpty || writers.contains(where: { $0.id == writer }) else {
            writeProblem = "当前写稿型号不可用，请重新选择。"
            return
        }
        writeProblem = ""
        submit("/write", ["writer": writer, "style_revision": snapshot.styleRevision,
                          "order": snapshot.order, "prompt_revision": snapshot.promptRevision], completion: completion)
    }

    private func scheduleWrite(_ snapshot: RunwayProject, completion: ((RunwayProject) -> Void)?) {
        cancelPending()
        let target = writer
        pendingWrite = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(750))
            guard !Task.isCancelled, writer == target else { return }
            pendingWrite = nil
            write(snapshot, completion: completion)
        }
    }

    private func request(_ suffix: String, _ payload: [String: Any]? = nil) async throws -> RunwayProject {
        let raw = try await vm.apiRequest(method: payload == nil ? "GET" : "POST",
                                          path: Self.path(id, suffix), body: payload, timeout: suffix == "/write" ? 390 : 30)
        // Only the original single-video endpoint can omit the slot number.
        guard (raw["slot"] as? Int ?? 1) == id else { throw URLError(.cannotParseResponse) }
        let decoder = JSONDecoder()
        let state = try decoder.decode(RunwayProject.self, from: JSONSerialization.data(withJSONObject: raw))
        guard let spec = state.spec, spec.ratios.contains(state.ratio),
              spec.resolutions.contains(state.resolution),
              (1...10).contains(state.existingCount), (0...state.existingCount).contains(state.completedCount ?? 0),
              state.duration >= spec.minDuration, state.duration <= spec.maxDuration,
              Set(state.shots.map(\.id)).isSuperset(of: 1...8), Set(state.shots.map(\.id)).count == state.shots.count,
              (1...8).contains(state.order.count), state.promptRevision >= 0,
              state.ordered.count == state.order.count, Set(state.order).count == state.order.count,
              !state.styles.isEmpty, state.styles.count <= 20, Set(state.styles).count == state.styles.count,
              !state.pinGreen || state.order.last == 8,
              state.slotTimings.starts.count == state.order.count, state.slotTimings.lengths.count == state.order.count,
              state.beatFrames.count == state.order.count + 1 else { throw URLError(.cannotParseResponse) }
        return state
    }

    func refresh() async {
        guard activity.isEmpty, pendingWrite == nil else { return }
        let revision = refreshID
        problem = ""
        var retried = false
        do {
            repeat {
                let state: RunwayProject
                do {
                    state = try await request("")
                    retried = false
                } catch is URLError where !retried && !Task.isCancelled {
                    retried = true
                    try await Task.sleep(nanoseconds: 2_000_000_000)
                    continue
                }
                guard !Task.isCancelled, revision == refreshID, activity.isEmpty, pendingWrite == nil else { return }
                if project == nil || state.takeCount == nil || state.status == "failed" {
                    takeCount = state.existingCount
                } else if state.running {
                    takeCount = max(takeCount, state.existingCount)
                }
                if project == nil || project?.modelTitles != state.modelTitles || state.running || state.status == "failed" {
                    postTitles = state.titles
                }
                if project?.prompt != state.prompt { copied = false }
                let finished = project?.running == true && (!state.running || project?.completedCount != state.completedCount)
                let availabilityChanged = (project?.missingFiles ?? []) != (state.missingFiles ?? [])
                writer = state.writer
                writeProblem = ""
                project = state
                if finished || availabilityChanged { await vm.loadBatches() }
                if !state.running { return }
                try await Task.sleep(nanoseconds: 3_000_000_000)
            } while !Task.isCancelled
        } catch {
            guard !Task.isCancelled, revision == refreshID else { return }
            if id > 1 && (error as NSError).code == 404 {
                problem = "当前后台不支持独立选款，请重启新版 FVideo 再刷新。第 1 组仍可使用。"
            } else {
                problem = "状态读取失败，\(error.localizedDescription)"
            }
        }
    }

    func submit(_ suffix: String, _ payload: [String: Any], clearKeywords: Bool = false,
                completion: ((RunwayProject) -> Void)? = nil) {
        guard activity.isEmpty, let previous = project else { return }
        if previous.running {
            guard suffix == "/generate", let existing = previous.takeCount,
                  payload["extend_from"] as? Int == existing,
                  let target = payload["count"] as? Int, target > existing, target <= 10 else { return }
        }
        let wasPending = pendingWrite != nil
        cancelPending()
        submitting = suffix == "/generate"
        switch suffix {
        case "/write": activity = writer.isEmpty ? "恢复模板…" : "撰写提示词…"
        case "/color": activity = "正在加色…"
        case "/order": activity = "正在排列…"
        case "/settings": activity = "更新参数…"
        case "/styles": activity = "更新款式…"
        case "/reconnect": activity = "正在重连…"
        default: activity = "正在提交…"
        }
        problem = ""
        refreshID += 1
        Task {
            defer {
                submitting = false
                activity = ""
                // A job may already exist even if this client timed out waiting for the response.
                if suffix == "/generate" || suffix == "/reconnect" { Task { await vm.loadBatches() } }
            }
            do {
                let state = try await request(suffix, payload)
                if state.status == "failed" {
                    takeCount = state.existingCount
                    postTitles = state.titles
                }
                if suffix == "/generate" { switchedFromModelTitles = false }
                if clearKeywords { keywords = "" }
                project = state
                copied = false
                if suffix == "/write" && state.writer != writer {
                    writeProblem = "稿件与所选型号不一致，请刷新后重试。"
                    return
                }
                let changed = state.styleRevision != previous.styleRevision || Set(state.order) != Set(previous.order)
                if (changed || wasPending) && ["/styles", "/order", "/color", "/settings"].contains(suffix)
                    && !writer.isEmpty && !state.running && state.status != "disconnected" {
                    scheduleWrite(state, completion: completion)
                } else {
                    completion?(state)
                }
                if state.running { refreshID += 1 }
            } catch is URLError where suffix == "/generate" || suffix == "/reconnect" {
                // The server may have accepted the request. Only repeat the status read.
                refreshID += 1
            } catch {
                if suffix == "/write" {
                    writeProblem = "写稿失败，\(error.localizedDescription) 请重试或切换原始模板。"
                } else {
                    problem = "\(error.localizedDescription)  请先刷新状态。"
                }
            }
        }
    }
}

extension AppViewModel {
    func runwayEstimate(_ project: RunwayProject, count: Int = 1) -> String {
        guard let spec = project.spec else { return "" }
        if waitingForPrice(spec.id) { return "正在同步报价…" }
        let key = project.resolution.lowercased()
        let ordinary = libtvPricing?.offer(modelId: spec.id, resolution: key)
        guard let rate = studioSettings.modelCreditRates[spec.id]?[key] ?? spec.creditsPerSec?[key]
                ?? ordinary?.baseCreditsPerSec ?? ordinary?.discountedCreditsPerSec else {
            return (ordinary.map { $0.label + " · " } ?? "") + "费用以\(spec.platformLabel)结算为准"
        }
        func amount(_ discount: VideoDiscount) -> String {
            let credits = discount.credits(rate: rate, duration: Double(project.duration), count: count)
            return String(format: "%g 积分", credits)
        }
        let discount = modelDiscount(modelId: spec.id, resolution: project.resolution)
        if spec.platform == "libtv" {
            if let offer = ordinary {
                let original = amount(VideoDiscount(offer: offer, beforeDiscount: true))
                return "预计 \(amount(discount)) · \(offer.label) · 原价 \(original)"
            }
            if libtvPricing?.status != "synced" && libtvPricing?.status != "inactive" {
                return "原价预估 \(amount(.base)) · 会员优惠未核实"
            }
        }
        return "本地预估 " + amount(discount)
    }

}

extension RunwayProject {
    /// The backend's paid generation inputs exclude the choice of local title overlay.
    func sharesGeneration(with other: RunwayProject) -> Bool {
        model == other.model && ratio == other.ratio && resolution == other.resolution &&
        duration == other.duration && nativeAudio == other.nativeAudio && prompt == other.prompt
    }

    var shortStyle: String {
        if styles.count == 1 { return String(styles[0].prefix(while: { $0 != "：" })) }
        return "混搭×\(styles.count)"
    }
}

extension RunwaySlot {
    var busy: Bool { !activity.isEmpty || pendingWrite != nil }

    var batchIssue: String? {
        if busy { return activity.isEmpty ? "等待写稿" : activity }
        if !problem.isEmpty { return "请刷新状态" }
        guard let project else { return "正在载入" }
        switch project.status {
        case "running": return "生成中"
        case "ready": return "已完成"
        case "disconnected": return "需重新连接"
        case "failed": return project.needsRestore ? "请恢复缺失文件" : "生成失败，请单独重试"
        case "idle": break
        default: return "请刷新状态"
        }
        if !project.error.isEmpty { return project.error }
        if project.staleReference { return "后台报价已过期，请重启 FVideo" }
        if hasKeywords { return "风格尚未应用" }
        if !currentDraft(project) || !styleProblem.isEmpty || approval != nil { return "请先核对当前稿件" }
        if !project.canGenerate { return "请检查素材和提示词" }
        if vm.waitingForPrice(project.model) { return "正在同步报价" }
        return nil
    }

    func matches(_ job: RunwayApproval) -> Bool {
        guard let current = project, job.slot == id, currentDraft(current),
              (1...10).contains(job.count), job.count == takeCount, job.project.takeCount == current.takeCount,
              (job.count == 1 || current.takeCount != nil), !current.running || job.extendFrom > 0,
              current.status != "disconnected", current.titles == job.project.titles,
              current.status != "failed" || (job.count == current.existingCount && job.project.completedCount == current.completedCount),
              !job.localExport || job.count == current.existingCount,
              activity.isEmpty, problem.isEmpty, current.canGenerate, !vm.waitingForPrice(current.model)
        else { return false }
        let old = job.project
        return current.sharesGeneration(with: old) && current.status == old.status &&
            current.styles == old.styles && current.styleRevision == old.styleRevision &&
            current.order == old.order && current.promptRevision == old.promptRevision &&
            current.silentAudio == old.silentAudio && current.modelTitles == old.modelTitles &&
            titleMode(current) == job.titleMode
    }
}

@MainActor
final class RunwayBoard: ObservableObject {
    static let capacity = 8
    let slots: [RunwaySlot]
    private var updates: AnyCancellable?

    init(vm: AppViewModel) {
        slots = (1...Self.capacity).map { RunwaySlot(id: $0, vm: vm) }
        updates = Publishers.MergeMany(slots.map(\.objectWillChange)).sink { [weak self] in
            self?.objectWillChange.send()
        }
    }

    func issue(for jobs: [RunwayApproval]) -> String? {
        guard !jobs.isEmpty else { return "请勾选要生成的视频" }
        for (i, job) in jobs.enumerated() {
            guard let slot = slots.first(where: { $0.id == job.slot }),
                  slot.batchIssue == nil, slot.matches(job) else {
                return "第 \(job.slot) 组已变化，请返回重新核对"
            }
            if let other = jobs.prefix(i).first(where: { job.project.sharesGeneration(with: $0.project) }) {
                return "第 \(other.slot) 和第 \(job.slot) 组内容相同，请取消一条或返回换款"
            }
            if let other = slots.first(where: {
                $0.id != job.slot && ($0.project?.running == true || $0.submitting) &&
                    $0.project?.sharesGeneration(with: job.project) == true
            }) {
                return "第 \(job.slot) 组与生成中的第 \(other.id) 组相同，请先换款"
            }
        }
        return nil
    }

    /// Validate the complete frozen selection before starting any independent request.
    func submit(_ jobs: [RunwayApproval]) -> Bool {
        guard issue(for: jobs) == nil else { return false }
        for job in jobs { slots[job.slot - 1].submit("/generate", job.payload) }
        return true
    }
}
