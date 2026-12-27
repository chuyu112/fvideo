enum VideoTaskRefresh {
    /// Studio also sends events for other workflows. Only load video task IDs.
    static func needsSnapshot(event: String, runID: String, node: String, known: Bool) -> Bool {
        guard runID.hasPrefix("shj_"), runID.count > 4,
              runID.utf8.allSatisfy({ (48...57).contains($0) || (97...122).contains($0) || $0 == 95 })
        else { return false }
        if event == "node_start" {
            // An existing draft can be submitted separately by another client.
            return !known || node == "produce_videos"
        }
        guard !known else { return false }
        switch event {
        case "plan_progress", "plan_ready", "job_update", "run_completed", "run_escalated":
            return true
        default:
            return false
        }
    }
}
