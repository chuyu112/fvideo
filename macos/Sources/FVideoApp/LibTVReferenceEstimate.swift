import SwiftUI

struct PricingNotice: View {
    let text: String?
    var body: some View {
        if let text {
            Text(text)
                .font(.caption).foregroundStyle(.orange)
                .fixedSize(horizontal: false, vertical: true)
                .help(text)
        }
    }
}

/// The server chooses the attachment at submission. Its advertised promotion is conditional.
struct LibTVReferenceEstimate: View {
    @ObservedObject var vm: AppViewModel
    let modelId: String
    let resolution: String
    let ratio: String
    let duration: Int
    let count: Int
    let groups: Int
    let offer: LibTVPricing.Offer

    var body: some View {
        if let extra = offer.billableReferenceDuration,
           let rate = vm.creditsPerSecond(modelId: modelId, resolution: resolution),
           let ordinary = vm.estimateVideoCredits(
                modelId: modelId, resolution: resolution, duration: duration, count: count, withoutReference: true
           ) {
            let seconds = Double(duration) + extra
            let base = VideoDiscount(offer: offer, beforeDiscount: true)
            let gross = base.credits(rate: rate, duration: seconds, count: count)
            let condition = VideoDiscount(offer: offer)
            let possible = condition.credits(rate: rate, duration: seconds, count: count)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("有参优惠 · 自动匹配 " + LibTVReferenceVideo.description(seconds: extra, ratio: ratio))
                        .fontWeight(.semibold)
                    Spacer(minLength: 2)
                    Button("费率设置") { vm.openSettings() }.buttonStyle(.link)
                }
                Text("提交时会上传灰片，并在提示词开头说明忽略灰片画面。")
                    .foregroundStyle(.secondary)
                Text("预估 · 成片 \(duration) 秒 + 参考 \(LibTVReferenceVideo.durationText(extra)) · 共 \(count * groups) 条")
                amount("折后预估 · \(offer.label)", credits: possible)
                    .fontWeight(.semibold).foregroundStyle(Color.accentColor)
                Text(condition.basis).font(.caption2).foregroundStyle(.secondary)
                PricingNotice(text: vm.libtvPricing?.notice(modelId: modelId, resolution: resolution))
                Text("优惠资格和费用以 LibTV 结算为准。").foregroundStyle(.secondary)
                DisclosureGroup("查看原价和无视频报价") {
                    amount("带片基础价", credits: gross)
                    Text(base.basis).font(.caption2).foregroundStyle(.secondary)
                    amount("不带片 · \(ordinary.discount.label)", credits: ordinary.credits)
                    Text(ordinary.discount.basis).font(.caption2).foregroundStyle(.secondary)
                }
                if let note = offer.note, !note.isEmpty {
                    DisclosureGroup("查看活动条件") {
                        Text(note).foregroundStyle(.secondary).textSelection(.enabled)
                    }
                }
                Text(vm.refreshingLibTVPricing ? "正在核对 LibTV 优惠…" : vm.libtvPricing?.syncLabel ?? "")
                    .foregroundStyle(.secondary)
            }
            .font(.system(size: 11).monospacedDigit())
            .fixedSize(horizontal: false, vertical: true)
            .padding(8)
            .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 7))
        }
    }

    private func amount(_ title: String, credits: Double) -> some View {
        let sum = credits * Double(groups)
        let cny = sum * vm.creditUnitPriceCNY(forPlatform: "libtv")
        return HStack(alignment: .firstTextBaseline, spacing: 5) {
            Text(title)
            Spacer(minLength: 0)
            Text(String(format: "%g 积分 · ¥%.2f", sum, cny)).fontWeight(.semibold)
        }
    }
}
