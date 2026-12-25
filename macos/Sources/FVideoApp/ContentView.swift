import SwiftUI

struct ContentView: View {
    @StateObject private var vm = AppViewModel()
    @StateObject private var videoLab = VideoLabController()

    private var selectedModelStatus: (ready: Bool, detail: String) {
        switch vm.activeLLMProvider {
        case "codex": return (vm.health.codexReady, vm.health.codexPath)
        case "agy": return (vm.health.agyReady, vm.health.agyPath)
        case "grok_build": return (vm.health.grokLoggedIn, vm.health.grokDetail)
        default: return (false, "")
        }
    }

    var body: some View {
        let modelStatus = selectedModelStatus
        let connection = modelStatus.ready ? (vm.activeLLMProvider == "agy" ? " · 已连接" : "") : " · 未就绪"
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

                VideoLabTabs(vm: vm, controller: videoLab)
                Divider().frame(height: 20)

                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                StatusPill(
                    title: vm.activeLLMBadgeText + connection,
                    ok: modelStatus.ready
                )
                .help(modelStatus.detail.isEmpty ? "当前左侧文案模型" : "当前左侧文案模型 · \(modelStatus.detail)")
                if vm.activeLLMProvider != "codex" {
                    StatusPill(
                        title: vm.health.codexReady ? "Codex 已连接" : "Codex 未就绪",
                        ok: vm.health.codexReady
                    )
                    .help(vm.health.codexPath.isEmpty ? "本地 Codex CLI Worker" : "本地 Codex CLI：\(vm.health.codexPath)")
                }
                if vm.health.grokLoggedIn {
                    if vm.activeLLMProvider != "grok_build" {
                        StatusPill(title: "Grok 已连接", ok: true)
                    }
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
                if vm.activeLLMProvider != "agy" {
                    StatusPill(
                        title: vm.health.agyReady ? "anti-gravity 已连接" : "anti-gravity 未就绪",
                        ok: vm.health.agyReady
                    )
                    .help(vm.health.agyPath.isEmpty ? "本地 anti-gravity CLI Worker" : "本地 anti-gravity CLI：\(vm.health.agyPath)")
                }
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
                    StatusPill(title: "LibTV 已连接", ok: true)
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
                    StatusPill(title: "dreamina 已连接", ok: true)
                } else {
                    Button(action: { vm.triggerJimengLogin() }) {
                        HStack(spacing: 4) {
                            if vm.isLoggingInJimeng {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "waveform.badge.plus")
                            }
                            Text(vm.isLoggingInJimeng ? "授权中…" : "登录 dreamina")
                                .font(.caption.bold())
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.purple)
                    .controlSize(.small)
                    .help(vm.health.jimengDetail)
                }

                if vm.health.flovaLoggedIn {
                    StatusPill(title: "Flova 已连接", ok: true)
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

                Button(action: { vm.showSeedVoicePlugin = true }) {
                    Label("Seed 语音", systemImage: "waveform.and.mic")
                        .font(.caption.bold())
                }
                .buttonStyle(.borderedProminent)
                .tint(.indigo)
                .controlSize(.small)
                .help("打开独立 Seed 语音合成插件（Doubao-TTS 2.0 / 复刻音色 / 双人对话 / Seed Audio 1.5）")

                Button(action: { vm.showSeedScoringPlugin = true }) {
                    Label("Seed 配乐", systemImage: "music.note.tv.fill")
                        .font(.caption.bold())
                }
                .buttonStyle(.borderedProminent)
                .tint(.pink)
                .controlSize(.small)
                .help("打开独立 Seed Audio 1.5 视频配乐与音效工具（大模型拆解时间戳 → 声画分离 → 静音视频配乐 → 合回原语音）")

                Button(action: { vm.openSubtitleRemoval() }) {
                    Label("FFmpeg 去字幕", systemImage: "captions.bubble")
                        .font(.caption.bold())
                }
                .buttonStyle(.borderedProminent)
                .tint(.teal)
                .controlSize(.small)
                .disabled(vm.isPostEditing || vm.preparingEditroom || vm.postEditJobId != nil)
                .help("本地框选修补硬字幕，或移除独立字幕轨。可导入视频，不消耗积分。")

                Button(action: { vm.openColorFix(videoPath: vm.previewVideoPath ?? "") }) {
                    Label("局部改色", systemImage: "eyedropper.halffull")
                        .font(.caption.bold())
                }
                .buttonStyle(.borderedProminent)
                .tint(.purple)
                .controlSize(.small)
                .help("打开本地局部改色工具（零算力 CIE Lab 色彩限定 · 点选 1 帧自动修复整段偏色翡翠）")

                Button(action: { vm.openSettings() }) {
                    Label("设置", systemImage: "gearshape.fill")
                        .font(.caption.bold())
                }
                .controlSize(.small)
                .help("打开设置（配置 LibTV 1 积分单价、各模型每秒积分费率、账号状态与本地目录）")

                Button(action: { vm.openOutputsInFinder() }) {
                    Label("输出目录", systemImage: "folder.fill")
                        .font(.caption)
                }
                .controlSize(.small)

                Button(action: { Task { await vm.refreshEnvironment() } }) {
                    Image(systemName: "arrow.clockwise")
                        .font(.caption)
                }
                .help("刷新工具、LibTV、dreamina、Flova 与 Grok CLI 登录状态")
                .controlSize(.small)
                    }
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(Color(NSColor.windowBackgroundColor))

            if let change = vm.pricingChangeNotice {
                HStack(spacing: 8) {
                    Label(change, systemImage: "bell.badge").lineLimit(2)
                    Spacer()
                    Button("查看费率") { vm.pricingChangeNotice = nil; vm.openSettings() }
                    Button("关闭") { vm.pricingChangeNotice = nil }
                }
                .font(.caption).buttonStyle(.link)
                .padding(.horizontal, 14).padding(.vertical, 6)
                .background(Color.orange.opacity(0.10))
            }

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

            // Keep both hierarchies mounted so a tab switch cannot discard an edit or a queued import.
            ZStack {
                // Main 3-Column Studio Workbench
                HStack(alignment: .top, spacing: 12) {
                    // Left: LLM Director Selector + 4 Locked References + Region & LibTV Controls
                    ScrollViewReader { scroll in
                        ScrollView {
                            VStack(spacing: 12) {
                                CreationModePanel(vm: vm, openLibrary: {
                                    videoLab.select(.library, model: vm, pickingReference: true)
                                })
                                .id("creation-mode")
                                LLMModelPanel(vm: vm)
                                ReferencePanel(vm: vm)
                                if vm.creationMode == .template {
                                    SkeletonPanelCard(vm: vm)
                                }
                                ControlPanel(vm: vm)
                            }
                            .padding(.vertical, 2)
                        }
                        .onChange(of: videoLab.referenceRevision) { _ in
                            scroll.scrollTo("creation-mode", anchor: .top)
                        }
                        .onChange(of: vm.creationMode == .template) { template in
                            if !template { scroll.scrollTo("creation-mode", anchor: .top) }
                        }
                    }
                    .frame(width: 340)

                    VideoTasksView(vm: vm)
                        .frame(minWidth: 520, maxWidth: .infinity)

                    // Right: Pi Agent Conversation & Context Panel
                    PiChatPanel(vm: vm)
                        .frame(width: 310)
                }
                .padding(12)
                .opacity(videoLab.inStudio ? 1 : 0)
                .allowsHitTesting(videoLab.inStudio)
                .accessibilityHidden(!videoLab.inStudio)
                .disabled(!videoLab.inStudio)

                if videoLab.hasOpened {
                    VideoLabPage(controller: videoLab)
                        .opacity(videoLab.inStudio ? 0 : 1)
                        .allowsHitTesting(!videoLab.inStudio)
                        .accessibilityHidden(videoLab.inStudio)
                }
            }
        }
        .frame(minWidth: 1220, minHeight: 740)
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if vm.health.adkReady { vm.refreshLibTVPricing() }
        }
        .sheet(isPresented: $vm.showSeedVoicePlugin) {
            SeedVoicePluginView(vm: vm)
        }
        .sheet(isPresented: $vm.showSeedScoringPlugin) {
            SeedScoringPluginView(vm: vm)
        }
        .sheet(isPresented: $vm.showColorFixPlugin) {
            ColorFixPluginView(vm: vm)
        }
        .sheet(item: $vm.subtitleRemovalSource) { source in
            SubtitleRemovalView(vm: vm, source: source)
        }
        .sheet(isPresented: $vm.showSettings) {
            SettingsSheet(vm: vm)
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in
            vm.refreshWardrobeFromDisk()
        }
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
