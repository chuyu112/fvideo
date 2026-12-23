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

    func testFlashUsesMixedInputRateAndRoundsOnce() throws {
        let (credits, factor) = try quote()
        XCTAssertEqual(credits, 108)
        XCTAssertEqual(factor, 0.26)
        XCTAssertEqual(try quote(noClip: true).0, 234)
    }

    func testMultipleTakesRoundEachReferenceQuoteBeforeAdding() throws {
        XCTAssertEqual(try quote(duration: 26, count: 3).0, 285)
    }

    func testMissingOrWrongDiscountStillCountsTwoSeconds() throws {
        for result in [try quote(seconds: 4), try quote(now: 120)] {
            XCTAssertEqual(result.0, 384)
            XCTAssertEqual(result.1, 1)
        }
        let offline = LibTVPricing.estimate(
            pricing: nil, modelId: LibTVPricing.flash, resolution: "720p",
            rate: 24, duration: 30, count: 2, withoutReference: false
        )
        XCTAssertEqual(offline.credits, 1536)
        XCTAssertEqual(offline.discount.factor, 1)
    }
}
