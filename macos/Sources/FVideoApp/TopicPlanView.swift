import SwiftUI

/// Use a popover in fixed-height rows and an inline disclosure in the full task.
struct TopicPlanView: View {
    let plan: CopyTopicPlan
    var compact = false
    @State private var expanded = false

    var body: some View {
        if compact {
            Button { expanded.toggle() } label: {
                Label("查看选题依据", systemImage: "lightbulb.fill")
                    .labelStyle(.iconOnly)
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 20, height: 18)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("查看选题依据和备选题")
            .popover(isPresented: $expanded) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        Label("选题依据", systemImage: "lightbulb")
                            .font(.headline)
                        field("选题", plan.subject)
                        details
                    }
                    .padding(14)
                }
                .frame(width: 348, height: 300)
            }
        } else {
            VStack(alignment: .leading, spacing: 7) {
                Button { expanded.toggle() } label: {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                            .font(.caption2.weight(.bold))
                            .frame(width: 10)
                        Text("选题依据")
                            .fontWeight(.semibold)
                            .fixedSize()
                        Text(plan.subject ?? "")
                            .lineLimit(expanded ? nil : 1)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)
                            .foregroundStyle(.primary)
                    }
                    .foregroundStyle(Color.accentColor)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityValue(expanded ? "已展开" : "已收起")
                if expanded {
                    details.padding(.leading, 16)
                }
            }
            .font(.caption)
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(Color.accentColor.opacity(0.055), in: RoundedRectangle(cornerRadius: 7))
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 7) {
            field("目标人群", plan.audience)
            field("选题理由", plan.reason)
            field("参考案例", plan.reference)
            field("预期留言", plan.reply.map { "（模型预测）" + $0 })
            if let alternatives = plan.alternatives, !alternatives.isEmpty {
                Divider()
                field("备选题", alternatives.map { "• " + $0 }.joined(separator: "\n"))
            }
        }
        .font(.callout)
        .textSelection(.enabled)
    }

    @ViewBuilder
    private func field(_ name: String, _ value: String?) -> some View {
        if let value, !value.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(name)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.secondary)
                    .frame(width: 52, alignment: .leading)
                Text(value)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}
