import SwiftUI

struct PiChatPanel: View {
    @ObservedObject var vm: AppViewModel

    private let quickPrompts = [
        "把大模型切到 AG 反重力 Claude Opus 5.5，重新生成台湾 21 秒活人口播文案",
        "用 Z05 掀黑绒布母版裂变新加坡和加拿大 22 秒文案先看效果",
        "把视频模型切到 MAGI-2，直接载入 P04 台湾终版母版",
        "检查当前批次的状态和失败原因"
    ]

    var body: some View {
        VStack(spacing: 0) {
            // Header
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Label("FMcore 导演台", systemImage: "bubble.left.and.text.bubble.right.fill")
                        .font(.headline)
                    Text(vm.directorLLMModelSpec.name)
                        .font(.caption2)
                        .foregroundColor(.accentColor)
                        .lineLimit(1)
                }
                Spacer()
                Button(action: { vm.resetPiContext() }) {
                    Image(systemName: "trash")
                        .font(.caption)
                }
                .help("清空导演对话上下文（历史仍保留可检索）")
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
                .onChange(of: vm.directorLLMModel) { _ in
                    vm.syncDirectorReasoningEffort()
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
                                Text("👋 你好，我是 FMcore 首席导演助手。")
                                    .font(.subheadline.bold())
                                Text("由 FMcore ContextCompiler 与有界长期记忆驱动：支持在 Codex 与 AG 反重力之间无损热切换，同步修改左侧母版/地区/参数并触发批量生产。")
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
                            PiBubbleView(message: msg)
                                .id(msg.id)
                        }

                        if vm.isPiThinking {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("FMcore 导演助手正在编译上下文并路由执行…")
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
                TextField("和 FMcore 导演助手聊卖点、切模型/母版，或说「生成文案看看」…", text: $vm.piInput, axis: .vertical)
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

    private var isUser: Bool { message.role == "user" }
    private var isSystem: Bool { message.role == "system" }

    var body: some View {
        HStack {
            if isUser { Spacer(minLength: 32) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: 4) {
                if !message.toolCalls.isEmpty {
                    HStack(spacing: 4) {
                        Image(systemName: "wrench.and.screwdriver.fill")
                            .font(.system(size: 10))
                        Text("FMcore 动作：\(message.toolCalls.joined(separator: ", "))")
                            .font(.system(size: 10, weight: .semibold))
                    }
                    .foregroundColor(.purple)
                }
                Text(message.text)
                    .font(.callout)
                    .textSelection(.enabled)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                    .background(
                        isUser
                            ? Color.accentColor
                            : (isSystem ? Color.red.opacity(0.14) : Color(NSColor.controlBackgroundColor))
                    )
                    .foregroundColor(isUser ? .white : (isSystem ? .red : .primary))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
            }
            if !isUser { Spacer(minLength: 24) }
        }
    }
}
