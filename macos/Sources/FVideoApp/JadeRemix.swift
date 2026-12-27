import Foundation

enum CreationMode: String, CaseIterable {
    case free, template, remix
}

/// A reference is a writing aid, independent from all locked production media.
struct JadeReference: Decodable {
    let id, title, author, region, cover, opening, structure, cta, versionLabel: String
    let featured: Bool
    let duration: Double
    let shotCount: Int
    private var skeleton: [String: Any] = [:]

    enum CodingKeys: String, CodingKey {
        case id, title, author, region, cover, opening, structure, cta, versionLabel, featured, duration, shotCount
    }

    static func decode(_ data: Data, expectedID: String) throws -> Self {
        var result = try JSONDecoder().decode(Self.self, from: data)
        guard VideoLabService.isReference(expectedID),
              expectedID == result.id, result.shotCount > 0, result.duration > 0,
              result.cover.hasPrefix("/frame/\(expectedID)/"),
              let raw = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let sk = raw["skeleton"] as? [String: Any],
              let ref = sk["jadeReference"] as? [String: Any],
              ref["id"] as? String == result.id,
              (sk["id"] as? String)?.range(of: #"^S9[0-9]{2,12}$"#, options: .regularExpression) != nil else {
            throw VideoLabService.Failure("参考片信息不完整，请在拆解页重新分析。")
        }
        result.skeleton = sk
        return result
    }

    /// No library edits, no cursor changes, and no second queue. Pin a single
    /// snapshot for all regions; each variant is given a separate angle by Studio.
    func writingSettings(axes: Set<String>, goal: String) throws -> [String: Any] {
        let intentions = ["评论": "category", "询价": "quote", "到店": "location"]
        let active = ["hook", "pace", "conversion"].filter(axes.contains)
        var sk = skeleton
        guard let intent = intentions[goal], !active.isEmpty,
              var ref = sk["jadeReference"] as? [String: Any],
              var close = sk["spokespersonLogic"] as? [String: Any],
              let label = sk["shortTag"] as? String else {
            throw VideoLabService.Failure("请选好一条参考片、至少一个借鉴维度和转化目标。")
        }
        ref["axes"] = active
        ref["goal"] = goal
        close["ctaIntent"] = [intent]
        sk["spokespersonLogic"] = close
        sk["shortTag"] = "\(label) · \(goal)"
        sk["jadeReference"] = ref
        return ["skeleton_pool": [sk], "skeleton_mode": "sequential", "skeleton_start_index": 0,
                "two_stage_copy": true, "use_fallback_planner": false]
    }
}

extension AppViewModel {
    var canCreateJadeTasks: Bool {
        creationMode != .remix || (!jadeReferenceLoading && jadeReferenceError.isEmpty &&
            jadeReference != nil && !jadeAxes.isEmpty)
    }

    func useJadeReference(id: String) {
        guard VideoLabService.isReference(id) else {
            showNotice("无法识别参考片编号。", isError: true)
            return
        }
        creationMode = .remix
        jadeRequest?.cancel()
        jadeReference = nil
        jadeReferenceLoading = true
        jadeReferenceError = ""
        jadeRequest = Task { [weak self] in
            guard let self else { return }
            defer {
                if !Task.isCancelled { self.jadeReferenceLoading = false }
            }
            do {
                try await VideoLabService.ensureRunning(projectRoot: self.projectRoot)
                try Task.checkCancellation()
                let url = VideoLabService.base.appendingPathComponent("api/remix/\(id)")
                let data = try await VideoLabService.get(url)
                try Task.checkCancellation()
                self.jadeReference = try JadeReference.decode(data, expectedID: id)
            } catch {
                guard !Task.isCancelled else { return }
                self.jadeReferenceError = "未能载入 \(id)。\(error.localizedDescription)"
            }
        }
    }
}
