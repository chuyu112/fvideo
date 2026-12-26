import SwiftUI

struct PronunciationEntry {
    let word: String
    var syllables: [String]
    var wholeReading: String

    var byCharacter: Bool {
        ["画册", "图册", "缅甸", "畫冊", "圖冊", "緬甸"].contains(word)
    }

    init(_ word: String = "", reading: String = "") {
        self.word = word.trimmingCharacters(in: .whitespacesAndNewlines)
        wholeReading = reading
        let parts = reading.split(whereSeparator: \.isWhitespace).map(String.init)
        syllables = self.word.enumerated().map { index, _ in
            parts.indices.contains(index) ? parts[index] : ""
        }
    }

    var annotated: String {
        guard byCharacter else { return "\(word)（\(wholeReading)）" }
        return zip(word, syllables).map { "\($0)（\($1)）" }.joined()
    }

    var reading: String? {
        if !byCharacter {
            let value = wholeReading.trimmingCharacters(in: .whitespacesAndNewlines)
            return (1...24).contains(word.count) && !value.isEmpty ? value : nil
        }
        let parts = syllables.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        guard (1...24).contains(word.count), parts.count == word.count,
              parts.allSatisfy({ !$0.isEmpty && !$0.contains(where: \.isWhitespace) }) else { return nil }
        return parts.joined(separator: " ")
    }
}

struct PronunciationLexicon: View {
    let vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var notes: [String: String] = [:]
    @State private var entry = PronunciationEntry()
    @State private var query = ""
    @State private var busy = false
    @State private var error = ""
    @State private var removing: String?

    private var matches: [String] {
        notes.keys.filter { key in
            query.isEmpty || key.contains(query) || notes[key]?.localizedStandardContains(query) == true
        }.sorted()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("易错词库", systemImage: "character.phonetic").font(.title2.bold())
                Text("\(notes.count) 个词").foregroundStyle(.secondary)
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Text("普通话读音备注只写在台词上方，保留原文和字幕。简繁通用，保存后生成提示词或提交视频时生效。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                TextField("输入词语，如画册", text: Binding(
                    get: { entry.word },
                    set: { value in
                        entry = PronunciationEntry(value, reading: notes[value] ?? "")
                    }
                ))
                Button("保存读音") {
                    guard let reading = entry.reading else { return }
                    let change = ["word": entry.word, "pinyin": reading]
                    Task { await request(change) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(entry.reading == nil)
            }
            if entry.word.count > 24 {
                Text("每条最多 24 个汉字。").foregroundStyle(.red)
            } else if !entry.byCharacter {
                TextField("整词读音，如 chóng qìng 或 chong2 qing4", text: $entry.wholeReading)
            } else {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 68), spacing: 8)], spacing: 6) {
                    ForEach(Array(entry.word.enumerated()), id: \.offset) { index, character in
                        VStack(spacing: 4) {
                            Text(String(character)).font(.headline)
                            TextField("拼音", text: Binding(
                                get: { entry.syllables.indices.contains(index) ? entry.syllables[index] : "" },
                                set: { if entry.syllables.indices.contains(index) { entry.syllables[index] = $0 } }
                            ))
                            .multilineTextAlignment(.center)
                            .accessibilityLabel("\(String(character))的读音")
                        }
                    }
                }
            }
            Text("仅画册、图册、缅甸逐字标音。其他词按整词标音，口播自然连读。")
                .font(.caption).foregroundStyle(.secondary)
            if !error.isEmpty { Text(error).foregroundStyle(.red).font(.callout) }
            Divider()
            TextField("搜索词语或拼音", text: $query)
            List(matches, id: \.self) { key in
                HStack {
                    Text(PronunciationEntry(key, reading: notes[key] ?? "").annotated)
                        .font(.body.weight(.medium))
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button("编辑") {
                        entry = PronunciationEntry(key, reading: notes[key] ?? "")
                    }
                    Button("删除", role: .destructive) { removing = key }
                }
                .buttonStyle(.borderless)
                .padding(.vertical, 4)
            }
            .frame(height: 218)
        }
        .padding(20).frame(width: 520)
        .disabled(busy)
        .interactiveDismissDisabled(busy)
        .task { await request() }
        .alert("删除「\(removing ?? "")」的读音备注？", isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }
        ), presenting: removing) { key in
            Button("取消", role: .cancel) {}
            Button("删除", role: .destructive) {
                Task { await request(["word": key, "pinyin": NSNull()]) }
            }
        }
    }

    @MainActor
    private func request(_ change: [String: Any]? = nil) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            let response = try await vm.apiRequest(
                method: change == nil ? "GET" : "PUT",
                path: "/api/v1/studio/pronunciation-terms", body: change, timeout: 10
            )
            guard let terms = response["terms"] as? [String: String] else {
                throw URLError(.cannotParseResponse)
            }
            notes = terms
            error = ""
            if change != nil {
                query = ""
                if change?["pinyin"] is String || change?["word"] as? String == entry.word {
                    entry = PronunciationEntry()
                }
            }
        } catch {
            self.error = error.localizedDescription
        }
    }
}
