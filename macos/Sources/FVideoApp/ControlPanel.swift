import SwiftUI

struct LLMModelPanel: View {
    @ObservedObject var vm: AppViewModel

    private var llmEngineCaption: String {
        switch vm.activeLLMProvider {
        case "agy":
            return "AG 反重力模型（FMcore 热切换路由）"
        case "grok_build":
            return "Grok Build 模型（FMcore 热切换路由）"
        default:
            return "Codex 模型（FMcore 热切换路由）"
        }
    }

    private func effortDisplayName(_ effort: String) -> String {
        switch effort {
        case "low": return "Low · 极速"
        case "medium": return "Medium · 均衡"
        case "high": return "High · 深度"
        case "xhigh": return "xhigh · 超高（推荐）"
        case "max": return "Max · 极限"
        case "ultra": return "Ultra · 终极"
        default: return effort
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("文案导演模型 & 推理深度", systemImage: "brain.head.profile")
                    .font(.headline)
                Spacer()
                Text("拾花集 2.1 SOP")
                    .font(.system(size: 10, weight: .bold))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Color.purple.opacity(0.14))
                    .foregroundColor(.purple)
                    .clipShape(Capsule())
            }

            // Engine quick toggle: Codex / AG 反重力 / Grok Build
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text("大模型引擎")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    Spacer()
                    Picker("", selection: Binding(
                        get: { vm.activeLLMProvider },
                        set: { vm.switchLLMProvider($0) }
                    )) {
                        Text("Codex").tag("codex")
                        Text("AG 反重力").tag("agy")
                        if vm.llmModels.contains(where: { $0.provider == "grok_build" }) {
                            Text("Grok").tag("grok_build")
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .frame(width: vm.llmModels.contains(where: { $0.provider == "grok_build" }) ? 248 : 175)
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(llmEngineCaption)
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    Picker("", selection: $vm.selectedLLMModel) {
                        ForEach(vm.llmModelsForActiveProvider) { m in
                            Text(m.name).tag(m.id)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .font(.system(size: 12))
                    .onChange(of: vm.selectedLLMModel) { _ in
                        vm.syncReasoningEffortForSelectedLLM()
                    }
                }
            }

            if !vm.currentLLMModelSpec.efforts.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text("推理深度（Reasoning Effort）")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Spacer()
                        Text(vm.reasoningEffort)
                            .font(.caption2.bold().monospaced())
                            .foregroundColor(.accentColor)
                    }
                    Picker("", selection: $vm.reasoningEffort) {
                        ForEach(vm.currentLLMModelSpec.efforts, id: \.self) { effort in
                            Text(effortDisplayName(effort)).tag(effort)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .font(.system(size: 12))
                }
            } else {
                Text(vm.activeLLMProvider == "agy" ? "当前所选 AG 反重力 Orchestrator 使用内置推理档位" : "当前模型使用内置推理档位")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }

            Text("已启用：活人口播防电报体门禁 · 前3秒地区+人群双标识 · 3/4 要素自动兼容")
                .font(.caption2)
                .foregroundColor(.secondary)

            Divider()

            // 24 Verified Master Templates Picker (P01-P12 + Z01-Z12)
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text("24 套终版母版库")
                        .font(.caption.bold())
                        .foregroundColor(.primary)
                    Spacer()
                    if let tpl = vm.selectedTemplate {
                        Text("\(tpl.refMode)要素 · \(tpl.duration)s")
                            .font(.system(size: 10, weight: .semibold))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.green.opacity(0.15))
                            .foregroundColor(.green)
                            .clipShape(Capsule())
                    }
                }

                Picker("", selection: Binding(
                    get: { vm.selectedTemplateId },
                    set: { vm.selectMasterTemplate($0) }
                )) {
                    Text("✨ 原创 2.1 SOP 生成（不指定母版）").tag("")
                    ForEach(vm.masterTemplates) { tpl in
                        Text("\(tpl.id)｜\(tpl.duration)s｜\(tpl.title)").tag(tpl.id)
                    }
                }
                .labelsHidden()
                .controlSize(.small)
                .font(.system(size: 12))

                if let tpl = vm.selectedTemplate {
                    Text("开场钩子：\(tpl.hook)")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .lineLimit(2)
                    Text("选「台湾」0 秒直载终版；选其他 10 国自动按此母版做跨国本土化裂变")
                        .font(.system(size: 10))
                        .foregroundColor(.purple)
                }
            }
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }
}

struct ControlPanel: View {
    @ObservedObject var vm: AppViewModel

    private let regionColumns = [
        GridItem(.adaptive(minimum: 84), spacing: 6)
    ]

    private let ratioColumns = [
        GridItem(.adaptive(minimum: 56), spacing: 6)
    ]

    private func ratioDisplayName(_ val: String) -> String {
        val == "adaptive" ? "Auto" : val
    }

    private func resolutionDisplayName(_ val: String) -> String {
        val.uppercased()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // 1. Region Selection
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Label("目标地区（多选批量 · 前3秒强标识）", systemImage: "globe.asia.australia.fill")
                        .font(.headline)
                    Spacer()
                    Button("全选") {
                        vm.selectedRegions = Set(vm.presetRegions.map(\.name) + vm.customRegions)
                    }
                    .font(.caption)
                    .buttonStyle(.link)
                    Button("清空") {
                        vm.selectedRegions.removeAll()
                    }
                    .font(.caption)
                    .buttonStyle(.link)
                }

                LazyVGrid(columns: regionColumns, spacing: 6) {
                    ForEach(vm.presetRegions) { region in
                        RegionChip(
                            flag: region.flag,
                            name: region.name,
                            isSelected: vm.selectedRegions.contains(region.name)
                        ) {
                            vm.toggleRegion(region.name)
                        }
                    }
                    ForEach(vm.customRegions, id: \.self) { name in
                        RegionChip(
                            flag: "🌏",
                            name: name,
                            isSelected: vm.selectedRegions.contains(name)
                        ) {
                            vm.toggleRegion(name)
                        }
                    }
                }

                HStack(spacing: 6) {
                    TextField("添加其他地区（如：法国、德国、迪拜）", text: $vm.customRegionInput)
                        .textFieldStyle(.roundedBorder)
                        .font(.caption)
                        .onSubmit { vm.addCustomRegion() }
                    Button("添加") { vm.addCustomRegion() }
                        .controlSize(.small)
                }
            }
            .padding(12)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))

            // 2. LibTV Video Model & Exact LibTV Settings + Brief
            VStack(alignment: .leading, spacing: 10) {
                Label("视频模型 & 成片设置", systemImage: "slider.horizontal.3")
                    .font(.headline)

                // Video Model Selector (includes Seedance 2.5 / Flash / Draft / MAGI-2 / Wan 3.0)
                VStack(alignment: .leading, spacing: 4) {
                    Text("视频模型").font(.caption).foregroundColor(.secondary)
                    Picker("", selection: $vm.selectedModelId) {
                        ForEach(vm.models) { model in
                            Text(model.label).tag(model.id)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .font(.system(size: 12))
                    .onChange(of: vm.selectedModelId) { _ in
                        vm.syncVideoParamsForSelectedModel()
                    }
                }

                // Aspect Ratio Grid (mirrors LibTV Auto / 16:9 / 9:16 / 4:3 / 1:1 / 3:4 / 21:9)
                VStack(alignment: .leading, spacing: 5) {
                    Text("比例").font(.caption).foregroundColor(.secondary)
                    LazyVGrid(columns: ratioColumns, spacing: 6) {
                        ForEach(vm.currentModelSpec.ratios, id: \.self) { item in
                            SettingTileButton(
                                title: ratioDisplayName(item),
                                isSelected: vm.ratio == item
                            ) {
                                vm.ratio = item
                            }
                        }
                    }
                }

                // Resolution Buttons (mirrors LibTV per-model resolutions: 480P / 720P / 1080P / 4K)
                VStack(alignment: .leading, spacing: 5) {
                    Text("清晰度").font(.caption).foregroundColor(.secondary)
                    HStack(spacing: 6) {
                        ForEach(vm.currentModelSpec.resolutions, id: \.self) { res in
                            SettingTileButton(
                                title: resolutionDisplayName(res),
                                isSelected: vm.resolution == res
                            ) {
                                vm.resolution = res
                            }
                        }
                    }
                }

                // Linear Duration Control: Dynamic Min-Max Range (default 25-28s under 30s) or Fixed Duration
                VStack(alignment: .leading, spacing: 6) {
                    let minD = vm.currentModelSpec.minDuration
                    let maxD = vm.currentModelSpec.maxDuration

                    if vm.autoDuration {
                        HStack {
                            Text("动态时长范围（\(minD)–\(maxD)s）")
                                .font(.caption)
                                .foregroundColor(.secondary)
                            Spacer()
                            Text("\(vm.minDurationSetting)–\(vm.duration)s")
                                .font(.caption.bold().monospacedDigit())
                                .padding(.horizontal, 8)
                                .padding(.vertical, 2)
                                .background(Color.accentColor.opacity(0.14))
                                .foregroundColor(.accentColor)
                                .clipShape(Capsule())
                        }

                        DurationRangeSlider(
                            low: Binding(
                                get: { vm.minDurationSetting },
                                set: { vm.minDurationSetting = min(vm.duration, max(minD, $0)) }
                            ),
                            high: Binding(
                                get: { vm.duration },
                                set: { vm.duration = max(vm.minDurationSetting, min(maxD, $0)) }
                            ),
                            bounds: minD...maxD
                        )

                        HStack(spacing: 8) {
                            Stepper(
                                "最短 \(vm.minDurationSetting)s",
                                value: Binding(
                                    get: { vm.minDurationSetting },
                                    set: { vm.minDurationSetting = min(vm.duration, max(minD, $0)) }
                                ),
                                in: minD...max(minD, vm.duration)
                            )
                            .font(.caption2.monospacedDigit())
                            .controlSize(.small)

                            Spacer()

                            Stepper(
                                "最大 \(vm.duration)s",
                                value: Binding(
                                    get: { vm.duration },
                                    set: { vm.duration = max(vm.minDurationSetting, min(maxD, $0)) }
                                ),
                                in: min(maxD, vm.minDurationSetting)...maxD
                            )
                            .font(.caption2.monospacedDigit())
                            .controlSize(.small)
                        }

                        let presets: [(Int, Int)] = maxD <= 15
                            ? [(6, 10), (8, 12), (10, 14), (12, 15)]
                            : [(18, 24), (20, 25), (22, 28), (25, 28), (25, 30)]
                        HStack(spacing: 4) {
                            ForEach(presets.indices, id: \.self) { idx in
                                let (lo, hi) = presets[idx]
                                if lo >= minD && hi <= maxD {
                                    let active = vm.minDurationSetting == lo && vm.duration == hi
                                    Button("\(lo)–\(hi)s") {
                                        vm.minDurationSetting = lo
                                        vm.duration = hi
                                    }
                                    .buttonStyle(.plain)
                                    .font(.system(size: 10, weight: active ? .bold : .regular))
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 2)
                                    .background(active ? Color.accentColor.opacity(0.15) : Color.clear)
                                    .foregroundColor(active ? .accentColor : .secondary)
                                    .clipShape(Capsule())
                                    if idx != presets.count - 1 { Spacer() }
                                }
                            }
                        }
                    } else {
                        HStack {
                            Text("固定视频时长（\(minD)–\(maxD)s 线性）")
                                .font(.caption)
                                .foregroundColor(.secondary)
                            Spacer()
                            Text("\(vm.duration)s")
                                .font(.caption.bold().monospacedDigit())
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Color.accentColor.opacity(0.14))
                                .foregroundColor(.accentColor)
                                .clipShape(Capsule())
                            Stepper("", value: $vm.duration, in: minD...maxD, step: 1)
                                .labelsHidden()
                                .controlSize(.small)
                        }

                        Slider(
                            value: Binding(
                                get: { Double(vm.duration) },
                                set: { vm.duration = min(maxD, max(minD, Int($0.rounded()))) }
                            ),
                            in: Double(minD)...Double(maxD),
                            step: 1
                        )

                        let fixedStops = maxD <= 15 ? [4, 6, 8, 10, 12, 15] : [4, 10, 15, 21, 25, 28, 30]
                        HStack {
                            ForEach(fixedStops, id: \.self) { sec in
                                if sec >= minD && sec <= maxD {
                                    Button("\(sec)s") {
                                        vm.duration = sec
                                    }
                                    .buttonStyle(.plain)
                                    .font(.system(size: 10, weight: vm.duration == sec ? .bold : .regular))
                                    .foregroundColor(vm.duration == sec ? .accentColor : .secondary)
                                    if sec != fixedStops.last { Spacer() }
                                }
                            }
                        }
                    }

                    Toggle("随文案自动定秒（在区间内按文案定秒并写入提示词）", isOn: $vm.autoDuration)
                        .font(.system(size: 10.5))
                        .toggleStyle(.checkbox)
                        .foregroundColor(.secondary)
                }

                // Enable Sound (mirrors LibTV 开启 / 关闭 when supported)
                if vm.currentModelSpec.supportsSoundToggle {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("生成音频").font(.caption).foregroundColor(.secondary)
                        HStack(spacing: 6) {
                            SettingTileButton(title: "开启", isSelected: vm.enableSound) {
                                vm.enableSound = true
                            }
                            SettingTileButton(title: "关闭", isSelected: !vm.enableSound) {
                                vm.enableSound = false
                            }
                        }
                    }
                }

                // Linear Distinct Video Count per Region (1-20, each gets unique copywriting & storyboard)
                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text("每地区生成数量（1–20 条线性）")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Spacer()
                        Text("\(vm.variantsPerRegion)条")
                            .font(.caption.bold().monospacedDigit())
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Color.accentColor.opacity(0.14))
                            .foregroundColor(.accentColor)
                            .clipShape(Capsule())
                        Stepper("", value: $vm.variantsPerRegion, in: 1...20, step: 1)
                            .labelsHidden()
                            .controlSize(.small)
                    }

                    Slider(
                        value: Binding(
                            get: { Double(vm.variantsPerRegion) },
                            set: { vm.variantsPerRegion = min(20, max(1, Int($0.rounded()))) }
                        ),
                        in: 1...20,
                        step: 1
                    )

                    HStack {
                        ForEach([1, 4, 8, 12, 16, 20], id: \.self) { num in
                            Button("\(num)条") {
                                vm.variantsPerRegion = num
                            }
                            .buttonStyle(.plain)
                            .font(.system(size: 10, weight: vm.variantsPerRegion == num ? .bold : .regular))
                            .foregroundColor(vm.variantsPerRegion == num ? .accentColor : .secondary)
                            if num != 20 { Spacer() }
                        }
                    }

                    Text("每个地区每 1 条视频自动生成独立口播文案与分镜")
                        .font(.system(size: 10))
                        .foregroundColor(.secondary)
                }

                Divider()

                Toggle("FFmpeg 自动标准化响度（-14 LUFS）", isOn: $vm.normalizeLoudness)
                    .font(.caption)
                    .toggleStyle(.checkbox)

                VStack(alignment: .leading, spacing: 4) {
                    Text("补充卖点 / 主推翡翠品类（可选；留空默认按拾花集 2.1 SOP 全品类直出）")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    TextEditor(text: $vm.brandBrief)
                        .font(.callout)
                        .frame(height: 62)
                        .padding(4)
                        .background(Color(NSColor.textBackgroundColor))
                        .clipShape(RoundedRectangle(cornerRadius: 6))
                        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.primary.opacity(0.12), lineWidth: 1))
                }

                // Primary Action Buttons (custom full-height macOS buttons — never clamped by AppKit bezel)
                let totalCount = vm.orderedSelectedRegions.count * vm.variantsPerRegion
                VStack(spacing: 10) {
                    if vm.isRunningADK {
                        Button(action: { vm.stopRunningADK() }) {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("运行中 · 点击停止")
                                    .font(.system(size: 16, weight: .bold))
                            }
                            .foregroundColor(.white)
                            .frame(maxWidth: .infinity)
                            .frame(height: 48)
                            .background(
                                RoundedRectangle(cornerRadius: 11)
                                    .fill(Color.red)
                            )
                            .contentShape(RoundedRectangle(cornerRadius: 11))
                        }
                        .buttonStyle(.plain)
                    } else {
                        let draftDisabled = totalCount == 0
                        Button(action: { vm.launchADKProduction(planOnly: true) }) {
                            HStack(spacing: 8) {
                                Image(systemName: "doc.text.fill")
                                    .font(.system(size: 15, weight: .bold))
                                Text("一键出文案")
                                    .font(.system(size: 16, weight: .bold))
                            }
                            .foregroundColor(.white)
                            .frame(maxWidth: .infinity)
                            .frame(height: 48)
                            .background(
                                RoundedRectangle(cornerRadius: 11)
                                    .fill(Color.purple.opacity(draftDisabled ? 0.38 : 1.0))
                            )
                            .shadow(color: Color.purple.opacity(draftDisabled ? 0 : 0.22), radius: 5, y: 2)
                            .contentShape(RoundedRectangle(cornerRadius: 11))
                        }
                        .buttonStyle(.plain)
                        .disabled(draftDisabled)

                        let videoDisabled = !vm.coreThreeReferencesLocked || totalCount == 0
                        Button(action: { vm.launchADKProduction(planOnly: false) }) {
                            HStack(spacing: 8) {
                                Image(systemName: "sparkles.tv.fill")
                                    .font(.system(size: 15, weight: .bold))
                                Text("一键出文案生视频")
                                    .font(.system(size: 16, weight: .bold))
                            }
                            .foregroundColor(.white)
                            .frame(maxWidth: .infinity)
                            .frame(height: 48)
                            .background(
                                RoundedRectangle(cornerRadius: 11)
                                    .fill(Color.blue.opacity(videoDisabled ? 0.38 : 1.0))
                            )
                            .shadow(color: Color.blue.opacity(videoDisabled ? 0 : 0.24), radius: 5, y: 2)
                            .contentShape(RoundedRectangle(cornerRadius: 11))
                        }
                        .buttonStyle(.plain)
                        .disabled(videoDisabled)
                    }
                }
            }
            .padding(12)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
        }
    }
}

private struct DurationRangeSlider: View {
    @Binding var low: Int
    @Binding var high: Int
    let bounds: ClosedRange<Int>

    private let thumbSize: CGFloat = 16

    var body: some View {
        GeometryReader { geo in
            let span = max(1, bounds.upperBound - bounds.lowerBound)
            let usableWidth = max(1, geo.size.width - thumbSize)
            let lowRatio = CGFloat(low - bounds.lowerBound) / CGFloat(span)
            let highRatio = CGFloat(high - bounds.lowerBound) / CGFloat(span)
            let lowX = lowRatio * usableWidth + thumbSize / 2
            let highX = highRatio * usableWidth + thumbSize / 2

            ZStack(alignment: .leading) {
                Capsule()
                    .fill(Color.primary.opacity(0.14))
                    .frame(height: 4)
                    .padding(.horizontal, thumbSize / 2)

                Capsule()
                    .fill(Color.accentColor)
                    .frame(width: max(4, highX - lowX), height: 4)
                    .offset(x: lowX)

                Circle()
                    .fill(Color.white)
                    .frame(width: thumbSize, height: thumbSize)
                    .overlay(Circle().stroke(Color.primary.opacity(0.22), lineWidth: 0.75))
                    .shadow(color: Color.black.opacity(0.18), radius: 1.5, y: 1)
                    .position(x: lowX, y: geo.size.height / 2)
                    .gesture(
                        DragGesture(minimumDistance: 0).onChanged { val in
                            let clampedX = min(max(val.location.x - thumbSize / 2, 0), usableWidth)
                            let ratio = clampedX / usableWidth
                            let rawVal = bounds.lowerBound + Int((ratio * CGFloat(span)).rounded())
                            low = min(high, max(bounds.lowerBound, rawVal))
                        }
                    )

                Circle()
                    .fill(Color.white)
                    .frame(width: thumbSize, height: thumbSize)
                    .overlay(Circle().stroke(Color.accentColor.opacity(0.6), lineWidth: 1))
                    .shadow(color: Color.black.opacity(0.18), radius: 1.5, y: 1)
                    .position(x: highX, y: geo.size.height / 2)
                    .gesture(
                        DragGesture(minimumDistance: 0).onChanged { val in
                            let clampedX = min(max(val.location.x - thumbSize / 2, 0), usableWidth)
                            let ratio = clampedX / usableWidth
                            let rawVal = bounds.lowerBound + Int((ratio * CGFloat(span)).rounded())
                            high = max(low, min(bounds.upperBound, rawVal))
                        }
                    )
            }
        }
        .frame(height: 22)
    }
}

private struct SettingTileButton: View {
    let title: String
    let isSelected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.caption.bold())
                .lineLimit(1)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 5)
                .padding(.horizontal, 6)
                .background(isSelected ? Color.accentColor : Color(NSColor.windowBackgroundColor))
                .foregroundColor(isSelected ? .white : .primary)
                .clipShape(RoundedRectangle(cornerRadius: 7))
                .overlay(
                    RoundedRectangle(cornerRadius: 7)
                        .stroke(isSelected ? Color.accentColor : Color.primary.opacity(0.14), lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
    }
}

private struct RegionChip: View {
    let flag: String
    let name: String
    let isSelected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 4) {
                Text(flag)
                Text(name)
                    .font(.caption.bold())
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 6)
            .padding(.horizontal, 6)
            .background(isSelected ? Color.accentColor : Color(NSColor.windowBackgroundColor))
            .foregroundColor(isSelected ? .white : .primary)
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .stroke(isSelected ? Color.accentColor : Color.primary.opacity(0.12), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}
