import SwiftUI

struct PronunciationLexicon: View {
    let vm: AppViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var notes: [String: String] = [:]
    @State private var word = ""
    @State private var reading = ""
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
                TextField("词语，如 画册", text: $word).frame(width: 145)
                TextField("huà cè 或 hua4 ce4", text: $reading)
                Button("保存读音") {
                    Task { await request(["word": word, "pinyin": reading]) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(word.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                          reading.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            Text("一个字对应一个音节，用空格分开。保存同一个词会更新读音。")
                .font(.caption).foregroundStyle(.secondary)
            if !error.isEmpty { Text(error).foregroundStyle(.red).font(.callout) }
            Divider()
            TextField("搜索词语或拼音", text: $query)
            List(matches, id: \.self) { key in
                HStack {
                    Text(key).fontWeight(.medium).frame(width: 140, alignment: .leading)
                    Text(notes[key] ?? "").foregroundStyle(.secondary)
                    Spacer()
                    Button("编辑") {
                        word = key
                        reading = notes[key] ?? ""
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
                if change?["pinyin"] is String || change?["word"] as? String == word {
                    word = ""
                    reading = ""
                }
            }
        } catch {
            self.error = error.localizedDescription
        }
    }
}
