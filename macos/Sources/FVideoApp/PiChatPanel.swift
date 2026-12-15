import SwiftUI

struct PiChatPanel: View {
    @ObservedObject var vm: AppViewModel

    private struct CreativeGuide: Identifiable {
        let title: String
        let icon: String
        let prompt: String

        var id: String { title }
    }

    private let creativeGuides: [CreativeGuide] = [
        .init(title: "生图指导", icon: "photo", prompt: "引导我写生图提示词。帮我确定主体、构图、光线和参考图用途，先给我一个可套用的例子。"),
        .init(title: "生视频指导", icon: "film", prompt: "引导我写视频生成提示词。帮我明确时长、镜头运动、人物动作和画面连续性，先示范一条单镜头提示词。"),
        .init(title: "音频制作", icon: "waveform", prompt: "引导我设计配音、配乐和音效。给我一个带时间点的音频方案示例，以及可以直接用的提示词。"),
        .init(title: "声音复刻", icon: "mic", prompt: "引导我准备用于声音复刻的本人或已授权样音。请给出录音要求、试读文本和试听验收方法。"),
        .init(title: "剧本创作", icon: "doc.text", prompt: "引导我把一个想法写成可拍摄的剧本。用一小场戏示范场景、动作和台词怎么写。"),
        .init(title: "分镜设计", icon: "rectangle.split.3x1", prompt: "引导我把剧本拆成分镜。给我一个包含时间、画面、景别、机位、运镜和声音的短分镜示例。"),
        .init(title: "摄影与走位", icon: "camera.viewfinder", prompt: "引导我设计摄影与走位。用一场双人戏示范怎么选机位、景深、视角、焦点和人物走位，并说清怎样保持视线和轴线。"),
    ]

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
                    Text("\(vm.directorLLMModelSpec.displayName) · \(vm.directorReasoningEffort)")
                        .font(.caption2)
                        .foregroundColor(.accentColor)
                        .lineLimit(1)
                }
                Spacer()
                if !vm.piMessages.isEmpty {
                    Menu {
                        ForEach(creativeGuides) { guide in
                            Button(action: { vm.sendPiMessage(guide.prompt) }) {
                                Label(guide.title, systemImage: guide.icon)
                            }
                        }
                    } label: {
                        Label("创作引导", systemImage: "sparkles")
                            .font(.caption)
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                    .disabled(vm.isPiThinking)
                }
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
                        Text(model.displayName).tag(model.id)
                    }
                }
                .labelsHidden()
                .controlSize(.small)
                    .onChange(of: vm.directorLLMModel) { _ in
                        vm.syncDirectorReasoningEffort()
                        Task { await vm.pushDirectorSelectionToPi() }
                    }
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
                    .onChange(of: vm.directorReasoningEffort) { _ in
                        Task { await vm.pushDirectorSelectionToPi() }
                    }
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
                                Text("有什么想问的？")
                                    .font(.subheadline.bold())
                                Text("任何问题都可以直接问，也可以从下面的创作示例开始。生成媒体前会先请你确认。")
                                    .font(.caption)
                                    .foregroundColor(.secondary)

                                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                                    ForEach(creativeGuides) { guide in
                                        Button(action: { vm.sendPiMessage(guide.prompt) }) {
                                            Label(guide.title, systemImage: guide.icon)
                                                .font(.caption.weight(.medium))
                                                .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                                                .padding(.horizontal, 8)
                                                .background(Color.accentColor.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
                                        }
                                        .buttonStyle(.plain)
                                        .disabled(vm.isPiThinking)
                                    }
                                }
                                .padding(.vertical, 4)

                                VStack(alignment: .leading, spacing: 6) {
                                    Text("工作台快捷指令")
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
                .onChange(of: vm.piMessages.last?.id) { _ in
                    guard let last = vm.piMessages.last else { return }
                    // A review can be taller than the sidebar. Start at the conclusion.
                    let target = last.kind == "confirm" && vm.piMessages.dropLast().last?.role == "assistant"
                        ? vm.piMessages.dropLast().last ?? last : last
                    withAnimation { proxy.scrollTo(target.id, anchor: target.role == "assistant" ? .top : .bottom) }
                }
            }

            Divider()

            // Composer
            HStack(alignment: .bottom, spacing: 8) {
                TextField("直接提问，或说说你想做什么…", text: $vm.piInput, axis: .vertical)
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
                        DirectorMessageBody(message: message)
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
                    DirectorMessageBody(message: message)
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
            if !isUser { Spacer(minLength: 0) }
        }
    }
}
