import XCTest
@testable import FVideoApp

final class FlashPricingTests: XCTestCase {
    private func quote(seconds: Int = 2, now: Int = 100, noClip: Bool = false,
                       duration: Int = 30, count: Int = 1) throws -> (Double, Double) {
        let data = """
        {"status":"synced","message":"","membership":"","checked_at":99,"expires_at":120,
         "discounts":{"seedance_2_5_flash":{"480p":{"discount":0.6,"ends_at":120,"base_credits_per_sec":13}}},
         "reference_offers":{"seedance_2_5_flash":{"480p":{"discount":0.26,"ends_at":120,
             "base_credits_per_sec":13,"reference_seconds":\(seconds)}}}}
        """
        let pricing = try JSONDecoder().decode(LibTVPricing.self, from: Data(data.utf8))
        let result = LibTVPricing.estimate(
            pricing: pricing, modelId: LibTVPricing.flash, resolution: "480P",
            rate: 12, duration: duration, count: count, withoutReference: noClip, now: now
        )
        return (result.credits, result.discount.factor)
    }

    func testCloudDownloadAndDraftStagesAreVisible() throws {
        let json = """
        {"id":"job","index":1,"region":"台湾","variant":1,"title":"文案","hook":"",
         "copywriting":"","video_prompt":"","status":"running","progress":15,"cached":false,
         "detail":"","cloud_completed":true}
        """
        var job = try JSONDecoder().decode(BatchJob.self, from: Data(json.utf8))
        XCTAssertEqual(job.displayStatus, "已生成 · 下载中")
        job.status = "drafting"
        job.adkStage = "copy_ready"
        XCTAssertEqual(job.displayStatus, "文案已出 · 分镜生成中")
        job.status = "pending"
        job.detail = "正在同步参考素材到 LibTV"
        XCTAssertEqual(job.displayStatus, "上传素材中")
    }

    func testOldFlashReferenceDiscountCannotAddFootage() throws {
        let (credits, factor) = try quote()
        XCTAssertEqual(credits, 234)
        XCTAssertEqual(factor, 0.6)
        XCTAssertEqual(try quote(noClip: true).0, 234)
    }

    func testMultipleTakesRoundEachQuoteBeforeAdding() throws {
        // 26 seconds at 13 × 0.6 = 202.8 per take. Expired reference pricing is ignored.
        XCTAssertEqual(try quote(duration: 26, count: 3).0, 609)
    }

    func testNoForcedReferenceAtExpiryOrOffline() throws {
        XCTAssertEqual(try quote(seconds: 4).0, 234)
        XCTAssertEqual(try quote(now: 120).0, 360)
        let offline = LibTVPricing.estimate(
            pricing: nil, modelId: LibTVPricing.flash, resolution: "720p",
            rate: 24, duration: 30, count: 2, withoutReference: false
        )
        XCTAssertEqual(offline.credits, 1440)
        XCTAssertEqual(offline.discount.factor, 1)
    }

    func testCLIUsesVerifiedQuoteInsteadOfAdvertisedOffer() throws {
        let json = """
        {"status":"synced","message":"","membership":"","checked_at":99,"expires_at":120,
         "discounts":{"seedance_2_6_flash":{"480p":{"discount":0.8,"ends_at":120},"720p":{"discount":0.8,"ends_at":120,"base_credits_per_sec":18}}},
         "notices":{"seedance_2_6_flash":{"720p":"4 折暂不适用于 CLI"}},
         "reference_offers":{"seedance_2_6_flash":{"720p":{"discount":0.4,"ends_at":120,
             "note":"本活动暂不适用于 CLI","reference_seconds":2}},
             "seedance_2_5":{"720p":{"discount":0.5,"ends_at":120,"reference_seconds":4}}}}
        """
        let decode = { (s: String) in try JSONDecoder().decode(LibTVPricing.self, from: Data(s.utf8)) }
        let pricing = try decode(json)
        let spec = try XCTUnwrap(VideoModelSpec.defaults.first { $0.id == LibTVPricing.seedance26 })
        XCTAssertEqual(spec.id, "seedance_2_6_flash")
        XCTAssertEqual(spec.defaultResolution, "480p")
        XCTAssertEqual(spec.creditsPerSec, ["480p": 9, "720p": 18])
        XCTAssertEqual(pricing.notice(modelId: spec.id, resolution: "720P", now: 100), "4 折暂不适用于 CLI")
        XCTAssertNil(pricing.notice(modelId: spec.id, resolution: "720p", now: 120))
        XCTAssertNil(pricing.referenceOffer(modelId: spec.id, resolution: "720p", now: 100))
        XCTAssertEqual(pricing.referenceOffer(modelId: "seedance_2_5", resolution: "720p", now: 100)?.referenceSeconds, 4)
        let result = LibTVPricing.estimate(pricing: pricing, modelId: spec.id, resolution: "720p",
                                           rate: 18, duration: 15, count: 1, withoutReference: false, now: 100)
        XCTAssertEqual(result.credits, 216)
        let rate = try XCTUnwrap(spec.creditsPerSec?["480p"])
        for (now, expected) in [(100, 187.0), (120, 234.0)] {
            let quote = LibTVPricing.estimate(pricing: pricing, modelId: spec.id, resolution: "480p",
                                             rate: rate, duration: 26, count: 1, withoutReference: false, now: now)
            XCTAssertEqual(quote.credits, expected)
        }
        let latest = try decode(json.replacingOccurrences(of: "0.8", with: "0.7"))
        let refresh = try decode(json.replacingOccurrences(of: "99", with: "101"))
        let extensionOnly = try decode(json.replacingOccurrences(of: #""ends_at":120"#, with: #""ends_at":150"#))
        XCTAssertEqual(extensionOnly.changedModels(since: pricing, models: [spec]), [spec.name])
        XCTAssertEqual(latest.changedModels(since: pricing, models: [spec]), [spec.name])
        XCTAssertTrue(refresh.changedModels(since: pricing, models: [spec]).isEmpty)
    }

    @MainActor func testNewLibTVTaskDefaultsToFlash26At480p() {
        let vm = AppViewModel(runwayScoringOnly: true)
        XCTAssertEqual(vm.selectedModelId, "seedance_2_6_flash")
        XCTAssertEqual(vm.currentModelSpec.key, "star-video2.6-flash")
        XCTAssertEqual(vm.resolution, "480p")
    }

    @MainActor func testUnknownResolutionDoesNotBorrowAnotherPrice() {
        let vm = AppViewModel(runwayScoringOnly: true)
        XCTAssertEqual(vm.creditsPerSecond(modelId: LibTVPricing.seedance26, resolution: "720P"), 18)
        XCTAssertEqual(vm.creditsPerSecond(modelId: LibTVPricing.seedance26, resolution: "480P"), 9)
        XCTAssertNil(vm.estimateVideoCredits(modelId: LibTVPricing.seedance26, resolution: "1080p", duration: 30))
        XCTAssertNil(vm.referenceDuration(modelId: LibTVPricing.flash, resolution: "480p"))
    }
}
