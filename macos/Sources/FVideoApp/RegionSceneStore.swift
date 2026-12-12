import Foundation

/// Change only the requested scene. The generator and the App read the same region packs.
struct RegionSceneStore {
    let root: URL
    private var library: URL { root.appendingPathComponent("assets_library") }
    private var workspace: URL { root.appendingPathComponent("workspace/fvideo_app") }
    private var primary: URL { library.appendingPathComponent("region_packs.json") }
    private var mirror: URL { workspace.appendingPathComponent("region_packs.json") }

    static func folder(region: String, slot: String) -> String? {
        guard ["storefront", "lobby"].contains(slot),
              region.range(of: "^[a-z0-9_-]+$", options: .regularExpression) != nil else { return nil }
        return "assets_library/region_scenes/\(region)/alternatives/\(slot)"
    }

    private func original(_ region: String, _ slot: String) -> URL {
        workspace.appendingPathComponent("region_scene_defaults/\(region)-\(slot).json")
    }

    // An already promoted scene can ship in the repository before this Mac has a workspace.
    private func restoreSource(_ region: String, _ slot: String) -> URL? {
        guard let folder = Self.folder(region: region, slot: slot) else { return nil }
        let local = original(region, slot)
        let fm = FileManager.default
        if fm.fileExists(atPath: local.path) { return local }
        let shipped = library.appendingPathComponent("region_scene_defaults/\(region)-\(slot).json")
        let source = fm.fileExists(atPath: primary.path) ? primary : mirror
        guard fm.fileExists(atPath: shipped.path),
              let data = try? Data(contentsOf: source),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let regions = obj["regions"] as? [String: [String: Any]],
              let scenes = regions[region]?["scenes"] as? [String: [String]],
              scenes.values.joined().contains(where: { $0.hasPrefix(folder + "/") })
        else { return nil }
        return shipped
    }

    func canRestore(_ region: String, _ slot: String) -> Bool {
        restoreSource(region, slot) != nil
    }

    func apply(region: String, slot: String, backup: URL?) throws {
        let fm = FileManager.default
        let keys: [String]
        switch slot {
        case "storefront": keys = ["storefront"]
        case "lobby": keys = ["showroom", "clubhouse"]
        default: throw CocoaError(.fileWriteInvalidFileName)
        }
        guard let folder = Self.folder(region: region, slot: slot) else {
            throw CocoaError(.fileWriteInvalidFileName)
        }
        let originalURL = original(region, slot)
        let source = fm.fileExists(atPath: primary.path) ? primary : mirror
        let data = try Data(contentsOf: source)
        guard var obj = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              var regions = obj["regions"] as? [String: Any],
              var pack = regions[region] as? [String: Any],
              var scenes = pack["scenes"] as? [String: [String]] else {
            throw CocoaError(.fileReadCorruptFile)
        }
        if let backup {
            guard root.appendingPathComponent(folder).standardizedFileURL.path ==
                    backup.deletingLastPathComponent().standardizedFileURL.path else {
                throw CocoaError(.fileReadInvalidFileName)
            }
            let relative = folder + "/" + backup.lastPathComponent
            let info = try backup.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
            guard info.isRegularFile == true,
                  info.isSymbolicLink != true else { throw CocoaError(.fileReadInvalidFileName) }
            if !canRestore(region, slot) {
                let saved = scenes.filter { keys.contains($0.key) }
                try fm.createDirectory(at: originalURL.deletingLastPathComponent(), withIntermediateDirectories: true)
                try JSONEncoder().encode(saved).write(to: originalURL, options: .atomic)
            }
            // Indoor references draw from showroom + clubhouse. A selected lobby must be exclusive.
            for key in keys { scenes[key] = [] }
            scenes[keys[0]] = [relative]
        } else {
            guard let savedURL = restoreSource(region, slot) else { throw CocoaError(.fileReadNoSuchFile) }
            let saved = try JSONDecoder().decode([String: [String]].self, from: Data(contentsOf: savedURL))
            for key in keys {
                let paths = saved[key] ?? []
                guard paths.isEmpty || paths.contains(where: {
                    fm.fileExists(atPath: URL(fileURLWithPath: $0, relativeTo: root).standardizedFileURL.path)
                }) else { throw CocoaError(.fileReadNoSuchFile) }
                scenes[key] = saved[key]
            }
        }
        pack["scenes"] = scenes
        regions[region] = pack
        obj["regions"] = regions
        var result = try JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        result.append(10)
        try fm.createDirectory(at: workspace, withIntermediateDirectories: true)
        let oldMirror = try? Data(contentsOf: mirror)
        guard try Data(contentsOf: source) == data else { throw CocoaError(.fileWriteUnknown) }
        try result.write(to: mirror, options: .atomic)
        do {
            try result.write(to: primary, options: .atomic)
        } catch {
            if let oldMirror { try? oldMirror.write(to: mirror, options: .atomic) }
            throw error
        }
        if backup == nil { try? fm.removeItem(at: originalURL) }
    }
}
