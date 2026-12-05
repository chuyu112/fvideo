import SwiftUI

struct PiChatPanel: View {
    @ObservedObject var vm: AppViewModel

    private let quickPrompts = [
        "翡翠种水怎么讲才算强信任",
        "现在文案侧用的是什么模型",
        "生成泰国的视频 3 条，衣柜随机，其他都默认"
    ]

    var body: some View {
        VStack(spacing: 0) {
            // Header
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Label("导演台", systemImage: "bubble.left.and.text.bubble.right.fill")
                        .font(.headline)
                    Text("\(vm.directorLLMModelSpec.name) · \(vm.directorReasoningEffort)")
                        .font(.caption2)
                        .foregroundColor(.accentColor)
                        .lineLimit(1)
                }
                Spacer()
                Button(action: { vm.resetPiContext() }) {
                    Image(systemName: "trash")
                        .font(.caption)
                }
                .help("清空这段导演对话")
                .buttonStyle(.borderless)
            }
            .padding(12)
            .background(Color(NSColor.controlBackgroundColor))

            VStack(alignment: .leading, spacing: 6) {
                Text("导演模型")
                    .font(.caption2)
                    .foregroundColor(.secondary)
                Picker("", selection: $vm.directorLLMModel) {
                    ForEach(vm.llmModels) { model in
                        Text(model.name).tag(model.id)
                    }
                }
                .labelsHidden()
                .controlSize(.small)
                    .onChange(of: vm.directorLLMModel, perform: { _ in
                        vm.syncDirectorReasoningEffort()
                        Task { await vm.pushDirectorSelectionToPi() }
                    })
                if !vm.directorLLMModelSpec.efforts.isEmpty {
                    Text("推理档")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    Picker("", selection: $vm.directorReasoningEffort) {
                        ForEach(vm.directorLLMModelSpec.efforts, id: \.self) { effort in
                            Text(effort).tag(effort)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .onChange(of: vm.directorReasoningEffort, perform: { _ in
                        Task { await vm.pushDirectorSelectionToPi() }
                    })
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)

            Divider()

            // Messages
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        if vm.piMessages.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("你好，我是导演台。")
                                    .font(.subheadline.bold())
                                Text("平时只在这里聊天。要改左侧设置、查询批次，或按拾花集批量出片，我会先说清楚再去做。花钱的操作会先给出确认卡。")
                                    .font(.caption)
                                    .foregroundColor(.secondary)

                                VStack(alignment: .leading, spacing: 6) {
                                    Text("快捷指令：")
                                        .font(.caption2.bold())
                                        .foregroundColor(.secondary)
                                    ForEach(quickPrompts, id: \.self) { prompt in
                                        Button(action: { vm.sendPiMessage(prompt) }) {
                                            Text(prompt)
                                                .font(.caption)
                                                .multilineTextAlignment(.leading)
                                                .frame(maxWidth: .infinity, alignment: .leading)
                                                .padding(.horizontal, 8)
                                                .padding(.vertical, 6)
                                                .background(Color.accentColor.opacity(0.1))
                                                .clipShape(RoundedRectangle(cornerRadius: 8))
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                .padding(.top, 4)
                            }
                            .padding(12)
                        }

                        ForEach(vm.piMessages) { msg in
                            PiBubbleView(
                                message: msg,
                                onConfirm: { vm.confirmDirectorCard(msg.card?.id ?? msg.id) },
                                onCancel: { vm.cancelDirectorCard(msg.card?.id ?? msg.id) }
                            )
                                .id(msg.id)
                        }

                        if vm.isPiThinking {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("导演台正在回答…")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                            .padding(.horizontal, 12)
                            .id("pi_thinking")
                        }
                    }
                    .padding(10)
                }
                .onChange(of: vm.piMessages.count) { _ in
                    if let lastId = vm.piMessages.last?.id {
                        withAnimation { proxy.scrollTo(lastId, anchor: .bottom) }
                    }
                }
            }

            Divider()

            // Composer
            HStack(alignment: .bottom, spacing: 8) {
                TextField("问种水、问规则，或说清市场和条数再出片…", text: $vm.piInput, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...4)
                    .font(.callout)
                    .padding(8)
                    .background(Color(NSColor.textBackgroundColor))
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12), lineWidth: 1))
                    .onSubmit { vm.sendPiMessage() }

                Button(action: { vm.sendPiMessage() }) {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.title2)
                }
                .buttonStyle(.plain)
                .foregroundColor(vm.piInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || vm.isPiThinking ? .secondary : .accentColor)
                .disabled(vm.piInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || vm.isPiThinking)
            }
            .padding(10)
            .background(Color(NSColor.controlBackgroundColor))
        }
        .background(Color(NSColor.windowBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }
}

private struct PiBubbleView: View {
    let message: PiChatMessage
    let onConfirm: () -> Void
    let onCancel: () -> Void

    private var isUser: Bool { message.role == "user" }
    private var isStatus: Bool { message.kind == "status" || message.role == "status" }
    private var isConfirm: Bool { message.kind == "confirm" }

    var body: some View {
        HStack {
            if isUser { Spacer(minLength: 32) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: 6) {
                if isConfirm, let card = message.card {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(card.title)
                            .font(.caption.bold())
                        Text(message.text)
                            .font(.callout)
                            .textSelection(.enabled)
                        if card.state == "pending" {
                            HStack(spacing: 8) {
                                Button("确认", action: onConfirm)
                                    .buttonStyle(.borderedProminent)
                                    .controlSize(.small)
                                Button("取消", action: onCancel)
                                    .controlSize(.small)
                            }
                        } else {
                            Text(card.state == "cancelled" ? "已取消" : card.state == "failed" ? "没有执行成功" : "已确认")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                    }
                    .padding(10)
                    .background(Color.orange.opacity(0.12))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                } else {
                    Text(message.text)
                        .font(isStatus ? .caption : .callout)
                        .textSelection(.enabled)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 8)
                        .background(
                            isUser
                                ? Color.accentColor
                                : (isStatus ? Color.orange.opacity(0.10) : Color(NSColor.controlBackgroundColor))
                        )
                        .foregroundColor(isUser ? .white : .primary)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                }
            }
            if !isUser { Spacer(minLength: 24) }
        }
    }
}
