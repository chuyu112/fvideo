import SwiftUI

struct LLMModelPanel: View {
    @ObservedObject var vm: AppViewModel

    private var llmEngineCaption: String {
        switch vm.activeLLMProvider {
        case "agy":
            return "anti-gravity 模型（FMcore 热切换路由）"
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
        case "xhigh": return "xhigh · 超高"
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
                Text(vm.creationMode == .free ? "自由文案" : "拾花集 2.1 SOP")
                    .font(.system(size: 10, weight: .bold))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Color.purple.opacity(0.14))
                    .foregroundColor(.purple)
                    .clipShape(Capsule())
            }

            // Engine quick toggle: Codex / anti-gravity / Grok Build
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
                        Text("anti-gravity").tag("agy")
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
                            Text(m.displayName).tag(m.id)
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
                Text(vm.activeLLMProvider == "agy" ? "当前所选 anti-gravity Orchestrator 使用内置推理档位" : "当前模型使用内置推理档位")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }

            Text(vm.creationMode == .free
                 ? "翡翠 · 海外华人大姐姐\n优先让顾客在评论区说出需求，其次看曝光。\n花花的穿搭会跟随当地时节。"
                 : "自动检查首句地区、口播身份、字数和逐镜台词")
                .font(.caption2)
                .foregroundColor(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
    }
}

struct PronunciationPicker: View {
    let vm: AppViewModel
    @State private var showLexicon = false
    @Binding var selection: PronunciationMode
    let hint: String

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Label("口播注音", systemImage: "character.phonetic").font(.caption.bold())
                Spacer()
                Button("易错词库") { showLexicon = true }
                    .buttonStyle(.link).font(.caption)
                    .sheet(isPresented: $showLexicon) { PronunciationLexicon(vm: vm) }
            }
            Picker("口播注音", selection: $selection) {
                ForEach(PronunciationMode.allCases, id: \.self) { mode in
                    Text(mode.title).tag(mode)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .accessibilityHint(hint)
            Text(hint)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct SpokenDurationPicker: View {
    @Binding var seconds: Int
    let minimum: Int
    let maximum: Int
    var characters: Int? = nil
    var freeCopy = false

    var body: some View {
        let required = freeCopy ? 0 : SpokenTiming.minimumSeconds(characters ?? 0)
        let lower = min(maximum, max(minimum, required))
        let current = min(maximum, max(lower, seconds))
        let value = Binding(get: { current }, set: { seconds = min(maximum, max(lower, $0)) })
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                if let characters {
                    Text("\(characters) 字 · \(current) 秒").fontWeight(.semibold)
                } else {
                    Text("时长 \(current) 秒 · 目标 \(current * SpokenTiming.charactersPerSecond) 字")
                }
                Spacer()
                Stepper("时长", value: value, in: lower...maximum)
                    .labelsHidden().controlSize(.small)
            }
            if lower < maximum {
                Slider(value: Binding(get: { Double(current) }, set: { value.wrappedValue = Int($0.rounded()) }),
                       in: Double(lower)...Double(maximum), step: 1)
                    .accessibilityLabel("视频时长")
            }
            if required > maximum {
                Text("需 \(required) 秒，当前模型最多 \(maximum) 秒，请精简至 \(maximum * SpokenTiming.charactersPerSecond) 字以内。")
                    .foregroundStyle(.red)
            }
        }
        .font(.caption.monospacedDigit())
    }
}

struct ControlPanel: View {
    @ObservedObject var vm: AppViewModel

    private var estimatedDuration: Int {
        vm.creationMode == .free ? vm.freeDurationRange.upperBound : vm.duration
    }

    private var creditEstimate: some View {
        let groups = vm.orderedSelectedRegions.count * vm.variantsPerRegion
        let duration = estimatedDuration
        let estimate = vm.estimateVideoCredits(
            modelId: vm.selectedModelId, resolution: vm.resolution,
            duration: duration, count: vm.generateCount
        )
        let price = vm.creditUnitPriceCNY(forPlatform: vm.activeVideoPlatform)
        let sync = vm.refreshingLibTVPricing ? "同步中…" : vm.libtvPricing?.syncLabel ?? "暂未同步"
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Image(systemName: "bitcoinsign.circle.fill").foregroundStyle(.orange)
                Text((vm.creationMode == .free ? "按上限 \(duration) 秒估算" : "预估 \(duration) 秒")
                     + (vm.generateCount > 1 ? " × \(vm.generateCount) 条" : ""))
                if let estimate {
                    Text(String(format: "%g 积分 · ¥%.2f", estimate.credits, estimate.credits * price))
                        .fontWeight(.semibold)
                } else {
                    Text("待核价").fontWeight(.semibold)
                }
                Spacer(minLength: 0)
                Button("费率设置") { vm.openSettings() }.buttonStyle(.link)
            }
            if let estimate, groups > 1 {
                Text(String(format: "%d 条合计 %g 积分 · ¥%.2f",
                            groups * vm.generateCount, estimate.credits * Double(groups), estimate.credits * price * Double(groups)))
            }
            if vm.activeVideoPlatform == "libtv" {
                if let estimate {
                    Text("LibTV \(estimate.discount.label) · \(sync)")
                        .foregroundStyle(estimate.discount.automatic ? Color.green : Color.secondary)
                        .help(vm.libtvPricing?.message ?? sync)
                    Text(estimate.discount.basis)
                } else {
                    if let offer = vm.libtvPricing?.offer(modelId: vm.selectedModelId, resolution: vm.resolution) {
                        Text("LibTV \(offer.label) · \(sync)").foregroundStyle(.green)
                    }
                    Text("当前分辨率暂无基础费率，费用以 LibTV 结算为准。")
                }
                PricingNotice(text: vm.libtvPricing?.notice(modelId: vm.selectedModelId, resolution: vm.resolution))
            }
        }
        .font(.system(size: 11, weight: .medium).monospacedDigit())
        .foregroundStyle(.secondary)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 7))
    }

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
                    Label(vm.creationMode == .free ? "地点（可多选）" : "目标地区（多选批量 · 前3秒强标识）",
                          systemImage: "globe.asia.australia.fill")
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
                if vm.creationMode == .free, vm.orderedSelectedRegions.count == 1 {
                    TextField("具体地点（可选，如奥克兰）", text: $vm.freeCopyPlace)
                        .textFieldStyle(.roundedBorder)
                        .font(.caption)
                        .onSubmit { vm.persistSeparatedModelSelections() }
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

                // Video Platform Selector (LibTV / 即梦 Dreamina / Flova)
                VStack(alignment: .leading, spacing: 4) {
                    Text("视频平台").font(.caption).foregroundColor(.secondary)
                    Picker("", selection: Binding(
                        get: { vm.activeVideoPlatform },
                        set: { vm.selectVideoPlatform($0) }
                    )) {
                        ForEach(vm.availableVideoPlatforms, id: \.id) { plat in
                            Text(plat.label).tag(plat.id)
                        }
                    }
                    .labelsHidden()
                    .controlSize(.small)
                    .font(.system(size: 12))
                }

                // Video Model Selector (filtered by selected platform)
                VStack(alignment: .leading, spacing: 4) {
                    Text("视频模型").font(.caption).foregroundColor(.secondary)
                    Picker("", selection: $vm.selectedModelId) {
                        ForEach(vm.videoModelsForActivePlatform) { model in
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

                if let seconds = vm.referenceDuration(modelId: vm.selectedModelId, resolution: vm.resolution) {
                    let clip = LibTVReferenceVideo.description(seconds: seconds, ratio: vm.ratio)
                    Label("自动附加 " + clip, systemImage: "film")
                        .font(.caption.bold())
                        .foregroundStyle(Color.accentColor)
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

                if vm.creationMode == .free {
                    Label("按内容自动定长，最多 \(estimatedDuration) 秒", systemImage: "timer")
                        .font(.caption)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    SpokenDurationPicker(seconds: $vm.duration, minimum: max(4, vm.currentModelSpec.minDuration),
                                         maximum: vm.currentModelSpec.maxDuration)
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

                if vm.spokenAudioEnabled {
                    let regions = vm.orderedSelectedRegions
                    if PronunciationMode.isHongKongOnly(regions) {
                        Label("香港粤语口播不加普通话拼音", systemImage: "waveform")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        PronunciationPicker(
                            vm: vm, selection: $vm.pronunciationMode,
                            hint: regions.contains(where: PronunciationMode.isHongKong)
                                ? "只为普通话注音，香港粤语和字幕保持原文。"
                                : "注音仅用于视频提示词，字幕保留原文。"
                        )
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

                if vm.creationMode != .free {
                    // Host vs Visitor Perspective Ratio (1:9 ~ 9:1, default 5:5)
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            Text("花花视角比例（主理人 : 访客）")
                                .font(.caption)
                                .foregroundColor(.secondary)
                            Spacer()
                            Text("主理人 \(vm.hostShareTenths) : 访客 \(10 - vm.hostShareTenths)")
                                .font(.caption.bold().monospacedDigit())
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Color.purple.opacity(0.14))
                                .foregroundColor(.purple)
                                .clipShape(Capsule())
                        }

                        Slider(
                            value: Binding(
                                get: { Double(vm.hostShareTenths) },
                                set: { vm.hostShareTenths = min(9, max(1, Int($0.rounded()))) }
                            ),
                            in: 1...9,
                            step: 1
                        )

                        HStack {
                            ForEach([1, 3, 5, 7, 9], id: \.self) { h in
                                Button("\(h):\(10 - h)") {
                                    vm.hostShareTenths = h
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 10, weight: vm.hostShareTenths == h ? .bold : .regular))
                                .foregroundColor(vm.hostShareTenths == h ? .purple : .secondary)
                                if h != 9 { Spacer() }
                            }
                        }

                        Text("默认 5:5 随机混搭；两视角均可展示展厅与 2–3 张货品参考图同框")
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                    }
                }

                Divider()

                VStack(alignment: .leading, spacing: 4) {
                    Toggle("FFmpeg 自动标准化响度（-14 LUFS）", isOn: $vm.normalizeLoudness)
                        .font(.caption)
                        .toggleStyle(.checkbox)
                        .help("只调整音频响度，保留原片分辨率和帧率。")
                    Text("成片后保留原片。需要无字幕底片时，点任务上的「另存 1080P」。字幕独立保存。")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if vm.creationMode != .free {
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
                }

                let totalCount = vm.orderedSelectedRegions.count * vm.variantsPerRegion
                if let offer = vm.referenceOffer(modelId: vm.selectedModelId, resolution: vm.resolution) {
                    LibTVReferenceEstimate(
                        vm: vm, modelId: vm.selectedModelId, resolution: vm.resolution,
                        ratio: vm.ratio, duration: estimatedDuration,
                        count: vm.generateCount, groups: max(1, totalCount), offer: offer
                    )
                } else {
                    creditEstimate
                }

                let draftDisabled = totalCount == 0 || vm.isCreatingVideoTasks || !vm.canCreateJadeTasks
                    || vm.waitingForPrice(vm.selectedModelId)
                let taskType = vm.creationMode == .remix ? "仿创任务" : "任务"
                if vm.creationMode == .remix {
                    if let reference = vm.jadeReference {
                        Text("沿用当前地区与花花素材 · " + reference.title + " · " + vm.jadeGoal)
                            .font(.caption)
                            .lineLimit(2)
                            .foregroundStyle(.secondary)
                    } else {
                        Text(vm.jadeReferenceLoading ? "正在读取参考片…" : "请在上方选择一条爆款参考片")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Button(action: { vm.createVideoTasks() }) {
                    Label(totalCount > 0 ? "创建 \(totalCount) 个\(taskType)" : "创建\(taskType)", systemImage: "doc.text.fill")
                        .font(.system(size: 16, weight: .bold))
                        .foregroundColor(.white)
                        .frame(maxWidth: .infinity)
                        .frame(height: 48)
                        .background(RoundedRectangle(cornerRadius: 11).fill(Color.purple.opacity(draftDisabled ? 0.38 : 1)))
                        .contentShape(RoundedRectangle(cornerRadius: 11))
                }
                .buttonStyle(.plain)
                .disabled(draftDisabled)
            }
            .padding(12)
            .background(Color(NSColor.controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.08), lineWidth: 1))
        }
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
