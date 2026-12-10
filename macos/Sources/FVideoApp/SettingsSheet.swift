import AppKit
import SwiftUI

struct SettingsSheet: View {
    @ObservedObject var vm: AppViewModel
    @State private var draft: StudioAppSettings = .defaults
    @State private var unitPriceTexts: [String: String] = [:]
    @State private var rateTexts: [String: String] = [:]
    @State private var discountTexts: [String: String] = [:]
    @State private var packagePriceText: String = "736"
    @State private var packageCreditsText: String = "92000"
    @State private var hasLocalEdits: Bool = false

    private var libtvPrimaryModels: [VideoModelSpec] {
        let libtv = vm.models.filter { $0.platform == "libtv" }
        let primaries = libtv.filter { $0.tier == "primary" || ["seedance_2_5_flash", "magi_2", "happywan", "happywan_prime"].contains($0.id) }
        return primaries.isEmpty ? libtv : primaries
    }

    private var libtvBackupModels: [VideoModelSpec] {
        let libtv = vm.models.filter { $0.platform == "libtv" }
        let primaryIds = Set(libtvPrimaryModels.map(\.id))
        return libtv.filter { !primaryIds.contains($0.id) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("FVideo Studio 设置", systemImage: "gearshape.fill")
                    .font(.title3.bold())
                Spacer()
                if vm.isSavingSettings { ProgressView().controlSize(.small) }
                Button("取消") { vm.showSettings = false }
                Button("保存设置") {
                    NSApp.keyWindow?.makeFirstResponder(nil)
                    flushAllTextFieldsToDraft()
                    vm.saveStudioSettings(draft)
                    vm.showSettings = false
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(vm.isSavingSettings)
            }
            Divider()

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    creditUnitPriceSection
                    modelCreditRatesSection
                    defaultsAndDirsSection
                    platformStatusSection
                }
                .padding(.vertical, 2)
            }
        }
        .padding(18)
        .frame(width: 720, height: 640)
        .onAppear {
            loadFromSettings(vm.studioSettings)
        }
        .onChange(of: vm.studioSettings) { latest in
            if !hasLocalEdits {
                loadFromSettings(latest)
            }
        }
    }

    private func formatNumber(_ v: Double, maxDecimals: Int = 6) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.usesGroupingSeparator = false
        f.minimumFractionDigits = 0
        f.maximumFractionDigits = maxDecimals
        return f.string(from: NSNumber(value: v)) ?? String(format: "%.\(maxDecimals)g", v)
    }

    private func loadFromSettings(_ s: StudioAppSettings) {
        draft = s
        hasLocalEdits = false
        unitPriceTexts = [
            "libtv": formatNumber(s.creditUnitPriceCny["libtv"] ?? 0.008, maxDecimals: 6),
            "dreamina": formatNumber(s.creditUnitPriceCny["dreamina"] ?? 0.01, maxDecimals: 6),
            "flova": formatNumber(s.creditUnitPriceCny["flova"] ?? 0.05, maxDecimals: 6),
        ]
        packagePriceText = formatNumber(s.libtvPackagePriceCny, maxDecimals: 2)
        packageCreditsText = formatNumber(s.libtvPackageCredits, maxDecimals: 2)
        var rTexts: [String: String] = [:]
        var dTexts: [String: String] = [:]
        for model in vm.models where model.platform == "libtv" {
            for res in model.resolutions {
                let key = res.lowercased()
                let val = s.modelCreditRates[model.id]?[key] ?? model.creditsPerSec?[key] ?? 12.0
                rTexts["\(model.id)|\(key)"] = formatNumber(val, maxDecimals: 3)
            }
            let zhe = (min(1.0, max(0.0, s.modelDiscounts[model.id] ?? 1.0)) * 10.0 * 100).rounded() / 100.0
            dTexts[model.id] = formatNumber(zhe, maxDecimals: 2)
        }
        rateTexts = rTexts
        discountTexts = dTexts
    }

    private func flushAllTextFieldsToDraft() {
        for plat in ["libtv", "dreamina", "flova"] {
            if let raw = unitPriceTexts[plat],
               let parsed = Double(raw.trimmingCharacters(in: .whitespaces)),
               parsed >= 0 {
                draft.creditUnitPriceCny[plat] = (parsed * 1_000_000).rounded() / 1_000_000
            }
        }
        if let pPrice = Double(packagePriceText.trimmingCharacters(in: .whitespaces)), pPrice >= 0 {
            draft.libtvPackagePriceCny = (pPrice * 100).rounded() / 100
        }
        if let pCredits = Double(packageCreditsText.trimmingCharacters(in: .whitespaces)), pCredits > 0 {
            draft.libtvPackageCredits = (pCredits * 100).rounded() / 100
        }
        for (compound, raw) in rateTexts {
            let parts = compound.split(separator: "|", maxSplits: 1)
            guard parts.count == 2,
                  let parsed = Double(raw.trimmingCharacters(in: .whitespaces)),
                  parsed >= 0 else { continue }
            let mid = String(parts[0])
            let resKey = String(parts[1])
            var m = draft.modelCreditRates[mid] ?? [:]
            m[resKey] = (parsed * 1000).rounded() / 1000
            draft.modelCreditRates[mid] = m
        }
        for (mid, raw) in discountTexts {
            if let zhe = Double(raw.trimmingCharacters(in: .whitespaces)), zhe >= 0, zhe <= 10 {
                draft.modelDiscounts[mid] = (zhe / 10.0 * 10000).rounded() / 10000.0
            }
        }
    }

    // MARK: - 1. 每一积分单价（元/积分）

    private var creditUnitPriceSection: some View {
        GroupBox(label: Label("积分单价设置（1 积分 = 多少钱）", systemImage: "yensign.circle.fill")) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 14) {
                    unitPriceField(title: "LibTV（1 积分 = ¥）", platform: "libtv")
                    unitPriceField(title: "即梦（1 积分 = ¥）", platform: "dreamina")
                    unitPriceField(title: "Flova（1 积分 = ¥）", platform: "flova")
                }

                Divider()

                // Quick calculator for LibTV monthly package (e.g. ¥736 / 92000 积分)
                HStack(spacing: 8) {
                    Text("LibTV 套餐快速换算：")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    TextField("套餐总价(元)", text: Binding(
                        get: { packagePriceText },
                        set: { newVal in
                            hasLocalEdits = true
                            packagePriceText = newVal
                            if let p = Double(newVal.trimmingCharacters(in: .whitespaces)), p >= 0 {
                                draft.libtvPackagePriceCny = p
                            }
                        }
                    ))
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 82)
                    Text("元 ÷")
                        .font(.caption)
                    TextField("总积分", text: Binding(
                        get: { packageCreditsText },
                        set: { newVal in
                            hasLocalEdits = true
                            packageCreditsText = newVal
                            if let c = Double(newVal.trimmingCharacters(in: .whitespaces)), c > 0 {
                                draft.libtvPackageCredits = c
                            }
                        }
                    ))
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 90)
                    Text("积分")
                        .font(.caption)
                    Button("套用到 LibTV 单价") {
                        if let totalPrice = Double(packagePriceText.trimmingCharacters(in: .whitespaces)),
                           let totalCredits = Double(packageCreditsText.trimmingCharacters(in: .whitespaces)),
                           totalPrice >= 0, totalCredits > 0 {
                            hasLocalEdits = true
                            let perCredit = (totalPrice / totalCredits * 1_000_000).rounded() / 1_000_000
                            draft.libtvPackagePriceCny = totalPrice
                            draft.libtvPackageCredits = totalCredits
                            draft.creditUnitPriceCny["libtv"] = perCredit
                            unitPriceTexts["libtv"] = formatNumber(perCredit, maxDecimals: 6)
                        }
                    }
                    .controlSize(.small)
                    Spacer()
                }

                let libtvPrice = draft.creditUnitPriceCny["libtv"] ?? 0.008
                Text(String(format: "当前换算：LibTV 每 100 积分 ≈ ¥%.2f｜每 1000 积分 ≈ ¥%.2f（修改后所有任务卡片自动重算金额）", libtvPrice * 100, libtvPrice * 1000))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            .padding(8)
        }
    }

    private func unitPriceField(title: String, platform: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption.bold())
            TextField("0.008", text: Binding(
                get: {
                    if let txt = unitPriceTexts[platform] { return txt }
                    let v = draft.creditUnitPriceCny[platform] ?? (platform == "libtv" ? 0.008 : 0.01)
                    return formatNumber(v, maxDecimals: 6)
                },
                set: { raw in
                    hasLocalEdits = true
                    unitPriceTexts[platform] = raw
                    if let parsed = Double(raw.trimmingCharacters(in: .whitespaces)), parsed >= 0 {
                        draft.creditUnitPriceCny[platform] = parsed
                    }
                }
            ))
            .textFieldStyle(.roundedBorder)
            .font(.system(size: 12).monospacedDigit())
        }
    }

    // MARK: - 2. LibTV 主力 / 替补模型每秒积分费率表

    private var modelCreditRatesSection: some View {
        GroupBox(label: Label("LibTV 模型每秒积分费率 & 折扣（可按实扣随时微调）", systemImage: "film.stack")) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("主力模型：Seedance 2.5 Flash · MAGI-2 · HappyWan（折扣填 10 = 原价，5 = 5折，7.5 = 7.5折）")
                        .font(.caption.bold())
                        .foregroundStyle(.orange)
                    Spacer()
                    Button("恢复默认费率") {
                        hasLocalEdits = true
                        draft.modelCreditRates = StudioAppSettings.defaults.modelCreditRates
                        draft.modelDiscounts = StudioAppSettings.defaults.modelDiscounts
                        for model in vm.models where model.platform == "libtv" {
                            for res in model.resolutions {
                                let key = res.lowercased()
                                let val = draft.modelCreditRates[model.id]?[key] ?? model.creditsPerSec?[key] ?? 12.0
                                rateTexts["\(model.id)|\(key)"] = formatNumber(val, maxDecimals: 3)
                            }
                            discountTexts[model.id] = "10"
                        }
                    }
                    .controlSize(.mini)
                }
                ForEach(libtvPrimaryModels) { model in
                    modelRateRow(model)
                }

                Divider()

                Text("替补模型：Seedance 2.5 · Wan 3.0")
                    .font(.caption.bold())
                    .foregroundStyle(.secondary)
                ForEach(libtvBackupModels) { model in
                    modelRateRow(model)
                }
            }
            .padding(8)
        }
    }

    private func modelRateRow(_ model: VideoModelSpec) -> some View {
        let currentDisc = min(1.0, max(0.0, draft.modelDiscounts[model.id] ?? 1.0))
        let isDiscounted = currentDisc < 0.999
        return HStack(spacing: 8) {
            Text(model.name)
                .font(.caption.bold())
                .frame(width: 132, alignment: .leading)
            ForEach(model.resolutions, id: \.self) { res in
                let key = res.lowercased()
                let compound = "\(model.id)|\(key)"
                HStack(spacing: 3) {
                    Text(res.uppercased())
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    TextField("12", text: Binding(
                        get: {
                            if let txt = rateTexts[compound] { return txt }
                            let val = draft.modelCreditRates[model.id]?[key]
                                ?? model.creditsPerSec?[key]
                                ?? 12.0
                            return formatNumber(val, maxDecimals: 3)
                        },
                        set: { raw in
                            hasLocalEdits = true
                            rateTexts[compound] = raw
                            if let parsed = Double(raw.trimmingCharacters(in: .whitespaces)), parsed >= 0 {
                                var m = draft.modelCreditRates[model.id] ?? [:]
                                m[key] = parsed
                                draft.modelCreditRates[model.id] = m
                            }
                        }
                    ))
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 11).monospacedDigit())
                    .frame(width: 48)
                    Text("分/s")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 4)
            HStack(spacing: 3) {
                Text("折扣")
                    .font(.caption2.weight(isDiscounted ? .bold : .regular))
                    .foregroundStyle(isDiscounted ? .orange : .secondary)
                TextField("10", text: Binding(
                    get: {
                        if let txt = discountTexts[model.id] { return txt }
                        let zhe = (min(1.0, max(0.0, draft.modelDiscounts[model.id] ?? 1.0)) * 10.0 * 100).rounded() / 100.0
                        return formatNumber(zhe, maxDecimals: 2)
                    },
                    set: { raw in
                        hasLocalEdits = true
                        discountTexts[model.id] = raw
                        if let zhe = Double(raw.trimmingCharacters(in: .whitespaces)), zhe >= 0, zhe <= 10 {
                            draft.modelDiscounts[model.id] = (zhe / 10.0 * 10000).rounded() / 10000.0
                        }
                    }
                ))
                .textFieldStyle(.roundedBorder)
                .font(.system(size: 11, weight: isDiscounted ? .bold : .regular).monospacedDigit())
                .frame(width: 42)
                Text("折")
                    .font(.caption2)
                    .foregroundStyle(isDiscounted ? .orange : .secondary)
            }
        }
    }

    // MARK: - 3. 默认生成偏好与目录

    private var defaultsAndDirsSection: some View {
        GroupBox(label: Label("默认偏好与本地目录", systemImage: "slider.horizontal.3")) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("默认花花视角比例（主理人 : 访客）")
                        .font(.caption)
                    Spacer()
                    Stepper(
                        "主理人 \(draft.defaultHostShareTenths) : 访客 \(10 - draft.defaultHostShareTenths)",
                        value: $draft.defaultHostShareTenths,
                        in: 1...9
                    )
                    .font(.caption.monospacedDigit())
                }
                Toggle("成片完成后自动导出 1080P 与中英双语字幕（SRT）", isOn: $draft.autoExportSubtitles)
                    .font(.caption)
                Divider()
                HStack(spacing: 8) {
                    Text("输出目录：\(vm.health.outputsDir.isEmpty ? "output/" : vm.health.outputsDir)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer()
                    Button("打开输出目录") { vm.openOutputsInFinder() }
                        .controlSize(.small)
                    Button("打开模板库文件") { vm.openProjectSubfolder("assets_library/skeletons.json") }
                        .controlSize(.small)
                    Button("打开 99 条语料库") { vm.openProjectSubfolder("docs/101条锦蝉珠宝完整文案合集.md") }
                        .controlSize(.small)
                }
            }
            .padding(8)
        }
    }

    // MARK: - 4. 平台账号与后台状态

    private var platformStatusSection: some View {
        GroupBox(label: Label("平台账号与内核状态", systemImage: "person.2.badge.gearshape.fill")) {
            VStack(alignment: .leading, spacing: 8) {
                statusRow(
                    name: "LibTV（主力生视频）",
                    ok: vm.health.libtvLoggedIn,
                    detail: vm.health.libtvDetail.isEmpty ? (vm.health.libtvLoggedIn ? "已连接" : "未登录") : vm.health.libtvDetail,
                    actionTitle: vm.health.libtvLoggedIn ? nil : "登录 LibTV",
                    action: { vm.triggerLibTVLogin() }
                )
                statusRow(
                    name: "即梦 (Dreamina)",
                    ok: vm.health.jimengLoggedIn,
                    detail: vm.health.jimengDetail.isEmpty ? (vm.health.jimengLoggedIn ? "已连接" : "未登录") : vm.health.jimengDetail,
                    actionTitle: vm.health.jimengLoggedIn ? nil : "登录即梦",
                    action: { vm.triggerJimengLogin() }
                )
                statusRow(
                    name: "Flova",
                    ok: vm.health.flovaLoggedIn,
                    detail: vm.health.flovaDetail.isEmpty ? (vm.health.flovaLoggedIn ? "已连接" : "未登录") : vm.health.flovaDetail,
                    actionTitle: vm.health.flovaLoggedIn ? nil : "登录 Flova",
                    action: { vm.triggerFlovaLogin() }
                )
                statusRow(
                    name: "FMcore 后台内核",
                    ok: vm.health.adkReady,
                    detail: vm.health.backendBuild.isEmpty ? vm.health.adkVersion : "版本 \(vm.health.backendBuild) · \(vm.serverBaseURL.absoluteString)",
                    actionTitle: "刷新状态",
                    action: { Task { await vm.refreshEnvironment() } }
                )
            }
            .padding(8)
        }
    }

    private func statusRow(
        name: String,
        ok: Bool,
        detail: String,
        actionTitle: String?,
        action: @escaping () -> Void
    ) -> some View {
        HStack(spacing: 8) {
            Circle()
                .fill(ok ? Color.green : Color.orange)
                .frame(width: 8, height: 8)
            Text(name)
                .font(.caption.bold())
                .frame(width: 140, alignment: .leading)
            Text(detail)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            Spacer()
            if let actionTitle {
                Button(actionTitle, action: action)
                    .controlSize(.mini)
            }
        }
    }
}
