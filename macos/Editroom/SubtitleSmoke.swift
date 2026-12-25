import AppKit

// Exercise the actual helper CLI without opening the app or touching a user's media.
@main
struct SubtitleSmoke {
    typealias Object = [String: Any]

    static func main() throws {
        let dir = URL(fileURLWithPath: CommandLine.arguments[1])
        let helper = URL(fileURLWithPath: CommandLine.arguments[2])
        let portrait = dir.appendingPathComponent("竖屏 01.mp4")
        let landscape = dir.appendingPathComponent("横屏.mp4")
        let srt = dir.appendingPathComponent("简繁 双语.srt")
        let original = try Data(contentsOf: portrait)
        func run(_ media: URL, srt data: Data?, english: String? = nil,
                 splits: String? = nil, expected: Int32 = 0) throws -> Object {
            let output = dir.appendingPathComponent(UUID().uuidString + ".room")
            let child = Process(), errors = Pipe()
            child.executableURL = helper
            child.standardError = errors
            child.arguments = ["--fvideo-project", media.path, output.path]
            if let english {
                let file = dir.appendingPathComponent("English.srt")
                try Data(english.utf8).write(to: file)
                child.arguments! += ["--srt-en", file.path]
            }
            if let splits {
                let file = dir.appendingPathComponent("分割点.json")
                try Data(splits.utf8).write(to: file)
                child.arguments! += ["--splits", file.path]
            }
            if let data {
                try data.write(to: srt)
                child.arguments! += ["--srt", srt.path]
            }
            try child.run()
            let message = String(decoding: errors.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
            child.waitUntilExit()
            precondition(child.terminationStatus == expected, "Unexpected exit \(child.terminationStatus) \(message)")
            if let data {
                let unchanged = try Data(contentsOf: srt)
                precondition(data == unchanged)
            }
            if expected != 0 {
                precondition(message.contains(expected == 66 ? "分割点" : "SRT"))
                precondition(!FileManager.default.fileExists(atPath: output.path))
                return [:]
            }
            let document = try JSONSerialization.jsonObject(with: Data(contentsOf: output)) as! Object
            return document["project"] as! Object
        }

        let plain = try run(portrait, srt: nil)
        precondition((plain["clips"] as! [Object]).count == 2)
        let first = "臺灣，試戴手鐲！\n台湾，试戴手镯！"
        let second = "一整盘翡翠手镯，每一只都独立分格摆放，完整成圈。"
        let cue = "1\n00:00:00,123 --> 00:00:01,017\n" + first
        let text = "\u{feff}" + cue + "\n\n2\n00:00:01.017 --> 00:00:02.500\n" + second
            + "\n\n3\n00:00:03,000 --> 00:00:04,000\n片尾以外"
        let project = try run(portrait, srt: Data(text.replacingOccurrences(of: "\n", with: "\r\n").utf8))
        let clips = project["clips"] as! [Object], tracks = project["videoTracks"] as! [Object]
        precondition(clips.compactMap { $0["kind"] as? String } == ["video", "audio", "text", "text"])
        precondition(clips[0]["linkID"] != nil && clips[0]["linkID"] as? String == clips[1]["linkID"] as? String)
        precondition(clips[0]["trackID"] as? String == tracks[0]["id"] as? String)
        precondition(tracks[1]["name"] as? String == "字幕" && tracks[1]["locked"] as? Bool == false)
        let times = [(0.123, 1.017), (1.017, 2.0)]
        for (i, clip) in clips.dropFirst(2).enumerated() {
            precondition(clip["trackID"] as? String == tracks[1]["id"] as? String && clip["linkID"] == nil)
            let start = clip["start"] as! Double, end = start + (clip["duration"] as! Double)
            precondition(abs(start - times[i].0) < 1e-6 && abs(end - times[i].1) < 1e-6)
            let style = clip["text"] as! Object
            precondition(style["string"] as? String == [first, second][i])
            precondition(style["outline"] != nil && (0.7...0.9).contains(style["y"] as! Double))
            let size = style["size"] as! Double
            precondition(abs(size - 36.45) < 0.001)
            let font = NSFont.systemFont(ofSize: size * 320 / 1080, weight: .bold)
            let bounds = ([first, second][i] as NSString).boundingRect(
                with: CGSize(width: 180 * 0.94, height: CGFloat.greatestFiniteMagnitude),
                options: [.usesLineFragmentOrigin, .usesFontLeading], attributes: [.font: font])
            precondition(bounds.width <= 180 * 0.94 && bounds.height <= 320 * 0.2)
        }
        let silent = try run(landscape, srt: cue.data(using: .utf16)!)
        let silentClips = silent["clips"] as! [Object]
        precondition(silentClips.compactMap { $0["kind"] as? String } == ["video", "text"])
        precondition((silentClips[1]["text"] as! Object)["string"] as? String == first)
        let en = "1\n00:00:00,211 --> 00:00:01,452\nLook at the color\nin daylight"
        let splitJSON = #"{"video":[1.5,0.5,1.0,0.5,0,2,3,-1],"audio":[0.5,1.5]}"#
        let dual = try run(portrait, srt: Data(text.utf8), english: en, splits: splitJSON)
        let dualTracks = dual["videoTracks"] as! [Object], dualClips = dual["clips"] as! [Object]
        precondition(dualTracks.count == 3 && dualTracks[1]["name"] as? String == "中文字幕")
        precondition(dualTracks[2]["name"] as? String == "英文字幕")
        let titles = dualClips.filter { $0["kind"] as? String == "text" }
        precondition(titles.count == 3 && titles.allSatisfy { $0["linkID"] == nil })
        precondition(titles[0]["trackID"] as? String == dualTracks[1]["id"] as? String)
        precondition(titles[2]["trackID"] as? String == dualTracks[2]["id"] as? String)
        precondition(abs((titles[0]["start"] as! Double) - 0.123) < 1e-6)
        precondition(abs((titles[2]["start"] as! Double) - 0.211) < 1e-6)
        precondition(abs((titles[2]["duration"] as! Double) - 1.241) < 1e-6)
        let zhStyle = titles[0]["text"] as! Object, enStyle = titles[2]["text"] as! Object
        precondition(zhStyle["string"] as? String == first)
        precondition(zhStyle["size"] as! Double == (titles[1]["text"] as! Object)["size"] as! Double)
        precondition(enStyle["string"] as? String == "Look at the color\nin daylight")
        func verticalExtent(_ style: Object) -> ClosedRange<Double> {
            let font = NSFont.systemFont(ofSize: (style["size"] as! Double) * 320 / 1080, weight: .bold)
            let bounds = (style["string"] as! NSString).boundingRect(
                with: CGSize(width: 180 * 0.94, height: CGFloat.greatestFiniteMagnitude),
                options: [.usesLineFragmentOrigin, .usesFontLeading], attributes: [.font: font])
            let y = (style["y"] as! Double) * 320
            return (y - bounds.height / 2)...(y + bounds.height / 2)
        }
        precondition(verticalExtent(zhStyle).upperBound + 2 < verticalExtent(enStyle).lowerBound)
        precondition(verticalExtent(enStyle).upperBound < 320)
        let video = dualClips.filter { $0["kind"] as? String == "video" }
        let audio = dualClips.filter { $0["kind"] as? String == "audio" }
        precondition(video.compactMap { $0["start"] as? Double } == [0, 0.5, 1, 1.5])
        precondition(audio.compactMap { $0["start"] as? Double } == [0, 0.5, 1.5])
        for track in [video, audio] {
            var cursor = 0.0
            for item in track {
                precondition(item["sourceStart"] as? Double == cursor && item["start"] as? Double == cursor)
                cursor += item["duration"] as! Double
            }
            precondition(cursor == 2)
        }
        let firstLink = video[0]["linkID"] as! String, lastLink = video[3]["linkID"] as! String
        precondition(firstLink != lastLink && firstLink == audio[0]["linkID"] as? String)
        precondition(lastLink == audio[2]["linkID"] as? String)
        precondition(video[1]["linkID"] == nil && video[2]["linkID"] == nil && audio[1]["linkID"] == nil)
        let englishOnly = try run(landscape, srt: nil, english: en, splits: splitJSON)
        precondition((englishOnly["videoTracks"] as! [Object])[1]["name"] as? String == "英文字幕")
        let englishClips = englishOnly["clips"] as! [Object]
        precondition(englishClips.count == 5 && englishClips.allSatisfy { $0["linkID"] == nil })
        // Only the renderer should wrap. The editor must keep the source lines,
        // size and outline, even on a very narrow canvas.
        let long = "I just tried this bracelet on at this jade showroom in Taiwan"
        let alternating = "1\n00:00:00,000 --> 00:00:01,000\nJade\n\n2\n00:00:01,000 --> 00:00:02,000\n" + long
        for movie in [portrait, landscape] {
            for chinese: Data? in [nil, Data(cue.utf8)] {
                let doc = try run(movie, srt: chinese, english: alternating)
                let all = doc["clips"] as! [Object]
                let english = all.suffix(2).map { $0["text"] as! Object }
                precondition(english.map { $0["string"] as! String } == ["Jade", long])
                let sizes = english.map { $0["size"] as! Double }
                let widths = english.map { ($0["outline"] as! Object)["width"] as! Double }
                precondition(sizes[0] == sizes[1] && widths[0] == widths[1])
                if movie == portrait && chinese != nil {
                    precondition(abs(sizes[0] - 28.431) < 0.001)
                    precondition(verticalExtent(english[1]).upperBound > verticalExtent(english[0]).upperBound)
                    precondition(verticalExtent(english[1]).upperBound < 320)
                }
            }
        }
        _ = try run(portrait, srt: Data(cue.utf8), english: "invalid", expected: 65)
        _ = try run(portrait, srt: nil, splits: #"{"video":["bad"],"audio":[]}"#, expected: 66)
        for invalid in ["", "00:00:02,000 --> 00:00:03,000\n片尾以外",
                        cue + "\n\n2\n时间错误\n错误", cue + "\n\n00:00:00,300 --> 00:00:00,500\n重叠",
                        "00:00:01,000 --> 00:00:00,900\n倒序", "00:00:00,000 --> 00:00:01,000\n"] {
            _ = try run(portrait, srt: Data(invalid.utf8), expected: 65)
        }
        let after = try Data(contentsOf: portrait)
        precondition(after == original)
        print("PASS: SRT independent bilingual tracks, UTF-8/16, multiline, timing, clipping, separate cuts, source links, error handling")
    }
}
