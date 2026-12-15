// Read one frame basename per line. Every reply describes only that frame.
import Foundation
import Vision

struct Line: Encodable {
    let text: String
    let confidence: Float
    let x: Double
    let y: Double
    let height: Double
}

struct Reply: Encodable {
    let lines: [Line]
    let failed: Bool
}

func recognize(_ file: String) -> Reply {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
    request.usesLanguageCorrection = false
    request.minimumTextHeight = 0.012
    let image = URL(fileURLWithPath: file)
    do {
        try VNImageRequestHandler(url: image, options: [:]).perform([request])
        let lines = (request.results ?? []).compactMap { observation -> Line? in
            guard let best = observation.topCandidates(1).first else { return nil }
            let text = best.string.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { return nil }
            let box = observation.boundingBox
            return Line(text: text, confidence: best.confidence, x: box.minX,
                        y: 1 - box.midY, height: box.height)
        }
        return Reply(lines: lines, failed: false)
    } catch {
        return Reply(lines: [], failed: true)
    }
}

let encoder = JSONEncoder()
while let file = readLine() {
    autoreleasepool {
        let data = (try? encoder.encode(recognize(file))) ?? Data("{\"lines\":[],\"failed\":true}".utf8)
        FileHandle.standardOutput.write(data + Data([10]))
    }
}
