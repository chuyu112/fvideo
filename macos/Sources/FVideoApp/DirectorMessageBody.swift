import Foundation
import SwiftUI

struct DirectorText {
    let body: String
    let title: String?
    let lines: [String]
    static let tags = ["关键问题", "影响", "直接改成", "可以生成"]
    static let shot = #"^镜头\s*\d+[^：:]{0,42}[：:]"#

    init(_ raw: String, user: Bool) {
        var content = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if !user {
            for _ in 0..<3 {
                guard content.hasPrefix("{"),
                      let object = try? JSONSerialization.jsonObject(with: Data(content.utf8)) as? [String: Any],
                      let value = object["text"] as? String, object["toolCalls"] is [Any] else { break }
                content = value.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        if content.hasPrefix("【送审工作区任务】") || (!user && (content.contains("审核结论") ||
            content.contains("【关键问题】") || content.contains("【逐镜分镜】"))) {
            content = content.replacingOccurrences(of: #"\r\n"#, with: "\n")
                .replacingOccurrences(of: #"\n"#, with: "\n")
        }
        if !user {
            for tag in Self.tags {
                content = content.replacingOccurrences(of: "【\(tag)】", with: "\n【\(tag)】")
            }
        }
        let rows = content.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        lines = rows
        body = rows.joined(separator: "\n")
        if user, rows.first == "【送审工作区任务】", let idx = rows.firstIndex(of: "【标题】"), rows.indices.contains(idx + 1) {
            title = rows[idx + 1]
        } else {
            title = nil
        }
    }
}

struct DirectorMessageBody: View {
    let message: PiChatMessage
    private var user: Bool { message.role == "user" }

    var body: some View {
        let parsed = DirectorText(message.text, user: user)
        VStack(alignment: .leading, spacing: 10) {
            if let title = parsed.title {
                Text("导演审核").font(.caption.bold()).opacity(0.85)
                Text(verbatim: title).fontWeight(.semibold)
                DisclosureGroup("查看送审原文") {
                    Text(verbatim: parsed.body).font(.callout).padding(.top, 6)
                }.tint(.white)
            } else if !user && message.kind == "chat" {
                response(parsed)
            } else {
                Text(verbatim: message.text)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .font(.system(size: 14))
        .lineSpacing(4)
        .fixedSize(horizontal: false, vertical: true)
        .textSelection(.enabled)
    }

    @ViewBuilder private func response(_ parsed: DirectorText) -> some View {
        let lines = parsed.lines
        if let first = lines.first, first.hasPrefix("审核结论：") || first.hasPrefix("审核结论:") {
            let conclusion = String(first.dropFirst(5))
            let split = conclusion.firstIndex(of: "。").map { conclusion.index(after: $0) } ?? conclusion.endIndex
            highlight("审核结论", text: String(conclusion[..<split]), color: .red)
            let more = String(conclusion[split...]).split(separator: "；").map(String.init) + Array(lines.dropFirst())
            if !more.isEmpty {
                DisclosureGroup("展开分析与改稿") { paragraphs(more) }
            }
        } else if parsed.body.count > 520 && lines.count > 1 {
            paragraph(lines[0])
            DisclosureGroup("展开全文") { paragraphs(Array(lines.dropFirst())) }
        } else {
            paragraphs(lines)
        }
    }

    private func paragraphs(_ lines: [String]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(lines.indices, id: \.self) { index in
                paragraph(lines[index])
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func paragraph(_ line: String) -> some View {
        if let tag = DirectorText.tags.first(where: { line.hasPrefix("【\($0)】") }) {
            let value = String(line.dropFirst(tag.count + 2)).trimmingCharacters(in: .whitespaces)
            if tag == "影响" {
                Text("影响  ").foregroundColor(.secondary).bold() + Text(verbatim: value)
            } else {
                highlight(tag, text: value, color: tag == "关键问题" ? .red : tag == "可以生成" ? .green : .accentColor)
            }
        } else if let end = line.range(of: DirectorText.shot, options: .regularExpression) {
            Divider()
            Text(verbatim: String(line[end])).bold().foregroundColor(.accentColor)
            Text(verbatim: String(line[end.upperBound...]))
        } else if (line.hasPrefix("【") && line.hasSuffix("】")) || line.hasPrefix("一、") || line.hasPrefix("二、") {
            Text(verbatim: line).fontWeight(.bold).padding(.top, 5)
        } else if line.contains("**"), let styled = try? AttributedString(markdown: line, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)) {
            Text(styled)
        } else {
            Text(verbatim: line)
        }
    }

    private func highlight(_ title: String, text: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(title).font(.caption.bold()).foregroundColor(color)
                Spacer()
                if title == "直接改成" && !text.isEmpty {
                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(text, forType: .string)
                    } label: {
                        Label("复制", systemImage: "doc.on.doc").font(.caption)
                    }.buttonStyle(.borderless)
                }
            }
            Text(verbatim: text).fontWeight(.semibold)
                .foregroundColor(title == "关键问题" ? .red : .primary)
        }
        .padding(9)
        .background(color.opacity(0.09), in: RoundedRectangle(cornerRadius: 7))
    }
}
