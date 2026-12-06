import SwiftUI

struct ContentView: View {
    @StateObject private var vm = AppViewModel()

    var body: some View {
        VStack(spacing: 0) {
            // Top Studio Status Bar
            HStack(spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "film.stack.fill")
                        .font(.title2)
                        .foregroundColor(.accentColor)
                    VStack(alignment: .leading, spacing: 1) {
                        Text("FVideo Studio")
                            .font(.headline.bold())
                        Text("自研多模态 FMcore 平台 × ContextCompiler 长期记忆")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                }

                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                StatusPill(
                    title: (vm.health.codexReady || vm.health.agyReady || vm.health.grokLoggedIn) ? vm.activeLLMBadgeText : "LLM 未就绪",
                    ok: vm.health.codexReady || vm.health.agyReady || vm.health.grokLoggedIn
                )
                .help("当前左侧文案模型")
                StatusPill(
                    title: vm.health.codexReady ? "Codex 已连接" : "Codex 未就绪",
                    ok: vm.health.codexReady
                )
                .help(vm.health.codexPath.isEmpty ? "本地 Codex CLI Worker" : "本地 Codex CLI：\(vm.health.codexPath)")

                if vm.health.grokLoggedIn {
                    StatusPill(title: "Grok 已登录", ok: true)
                } else if vm.health.grokInstalled {
                    Button(action: { vm.triggerGrokLogin() }) {
                        HStack(spacing: 4) {
                            if vm.isLoggingInGrok {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "sparkles")
                            }
                            Text(vm.isLoggingInGrok ? "授权中…" : "登录 Grok")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.teal)
                    .controlSize(.small)
                    .help(vm.health.grokDetail)
                }

                StatusPill(
                    title: vm.health.agyReady ? "AGY 已连接" : "AGY 未就绪",
                    ok: vm.health.agyReady
                )
                .help(vm.health.agyPath.isEmpty ? "本地 AG 反重力 CLI Worker" : "本地 AG 反重力 CLI：\(vm.health.agyPath)")
                StatusPill(
                    title: vm.health.adkReady
                        ? "FMcore 后台 \(vm.health.backendBuild.isEmpty ? "版本未知" : vm.health.backendBuild)"
                        : "FMcore 未连接",
                    ok: vm.health.adkReady
                )
                .help(vm.health.adkVersion)
                .help("本地微内核控制面 Worker（\(vm.serverBaseURL.absoluteString)）")
                StatusPill(
                    title: vm.health.directorReady ? "Pi 导演台" : "Pi 未连接",
                    ok: vm.health.directorReady
                )
                .help(vm.health.directorDetail)
                StatusPill(title: "FFmpeg", ok: vm.health.ffmpegReady)

                if vm.health.libtvLoggedIn {
                    StatusPill(title: "LibTV 已登录", ok: true)
                } else {
                    Button(action: { vm.triggerLibTVLogin() }) {
                        HStack(spacing: 4) {
                            if vm.isLoggingInLibTV {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "person.badge.key.fill")
                            }
                            Text(vm.isLoggingInLibTV ? "登录中…" : "登录 LibTV")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.orange)
                    .controlSize(.small)
                    .help(vm.health.libtvDetail)
                }

                if vm.health.jimengLoggedIn {
                    StatusPill(title: "即梦已登录", ok: true)
                } else {
                    Button(action: { vm.triggerJimengLogin() }) {
                        HStack(spacing: 4) {
                            if vm.isLoggingInJimeng {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "waveform.badge.plus")
                            }
                            Text(vm.isLoggingInJimeng ? "授权中…" : "登录即梦")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.purple)
                    .controlSize(.small)
                    .help(vm.health.jimengDetail)
                }

                if vm.health.flovaLoggedIn {
                    StatusPill(title: "Flova 已登录", ok: true)
                } else {
                    Button(action: { vm.triggerFlovaLogin() }) {
                        HStack(spacing: 4) {
                            if vm.isLoggingInFlova {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "film.stack")
                            }
                            Text(vm.isLoggingInFlova ? "授权中…" : "登录 Flova")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.indigo)
                    .controlSize(.small)
                    .help(vm.health.flovaDetail)
                }

                Button(action: { vm.openOutputsInFinder() }) {
                    Label("输出目录", systemImage: "folder.fill")
                        .font(.caption)
                }
                .controlSize(.small)

                Button(action: { Task { await vm.refreshEnvironment() } }) {
                    Image(systemName: "arrow.clockwise")
                        .font(.caption)
                }
                .help("刷新工具、LibTV、即梦、Flova 与 Grok CLI 登录状态")
                .controlSize(.small)
                    }
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(Color(NSColor.windowBackgroundColor))

            if let notice = vm.bannerNotice {
                HStack(spacing: 8) {
                    Image(systemName: vm.bannerIsError ? "exclamationmark.triangle.fill" : "info.circle.fill")
                    Text(notice)
                        .font(.caption)
                        .lineLimit(2)
                    Spacer()
                    Button("关闭") { vm.bannerNotice = nil }
                        .font(.caption2)
                        .buttonStyle(.link)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 6)
                .background(vm.bannerIsError ? Color.red.opacity(0.14) : Color.accentColor.opacity(0.12))
                .foregroundColor(vm.bannerIsError ? .red : .primary)
            }

            Divider()

            // Main 3-Column Studio Workbench
            HStack(alignment: .top, spacing: 12) {
                // Left: LLM Director Selector + 4 Locked References + Region & LibTV Controls
                ScrollView {
                    VStack(spacing: 12) {
                        LLMModelPanel(vm: vm)
                        ReferencePanel(vm: vm)
                        SkeletonPanelCard(vm: vm)
                        ControlPanel(vm: vm)
                    }
                    .padding(.vertical, 2)
                }
                .frame(width: 340)

                VideoTasksView(vm: vm)
                    .frame(minWidth: 520, maxWidth: .infinity)

                // Right: Pi Agent Conversation & Context Panel
                PiChatPanel(vm: vm)
                    .frame(width: 310)
            }
            .padding(12)
        }
        .frame(minWidth: 1220, minHeight: 740)
    }
}

private struct StatusPill: View {
    let title: String
    let ok: Bool

    var body: some View {
        HStack(spacing: 5) {
            Circle()
                .fill(ok ? Color.green : Color.orange)
                .frame(width: 7, height: 7)
            Text(title)
                .font(.caption2.bold())
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(Capsule())
        .overlay(Capsule().stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }
}
