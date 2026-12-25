import CoreGraphics
import XCTest
@testable import FVideoApp

final class SubtitleRemovalViewTests: XCTestCase {
    func testFitExcludesBlackBarsForVerticalAndHorizontalVideo() {
        let canvas = CGSize(width: 400, height: 320)
        XCTAssertEqual(SubtitleSelection.fit(CGSize(width: 1080, height: 1920), in: canvas),
                       CGSize(width: 180, height: 320))
        XCTAssertEqual(SubtitleSelection.fit(CGSize(width: 1920, height: 1080), in: canvas),
                       CGSize(width: 400, height: 225))
        XCTAssertEqual(SubtitleSelection.fit(.zero, in: canvas), .zero)
    }

    func testReverseDragUsesTopLeftCoordinatesAndClampsToVideo() throws {
        let size = CGSize(width: 200, height: 400)
        let near = CGPoint(x: 20, y: 280), far = CGPoint(x: 180, y: 340)
        let box = try XCTUnwrap(SubtitleSelection.region(from: far, to: near, in: size))
        XCTAssertEqual(box, SubtitleSelection.region(from: near, to: far, in: size))
        XCTAssertEqual(box.minX, 0.1, accuracy: 0.0001)
        XCTAssertEqual(box.minY, 0.7, accuracy: 0.0001)
        XCTAssertEqual(box.width, 0.8, accuracy: 0.0001)
        XCTAssertEqual(box.height, 0.15, accuracy: 0.0001)
        XCTAssertEqual(SubtitleSelection.region(from: CGPoint(x: -40, y: 440), to: CGPoint(x: 240, y: -30), in: size),
                       CGRect(x: 0, y: 0, width: 1, height: 1))
        XCTAssertNil(SubtitleSelection.region(from: near, to: near, in: size))
        XCTAssertNil(SubtitleSelection.region(from: near, to: far, in: .zero))
    }

    func testMinimumRegionIsMeasuredInVideoPixels() {
        let rect = CGRect(x: 0, y: 0, width: 0.1, height: 0.05)
        XCTAssertTrue(SubtitleSelection.isLargeEnough(rect, pixels: CGSize(width: 80, height: 160)))
        XCTAssertFalse(SubtitleSelection.isLargeEnough(rect, pixels: CGSize(width: 79, height: 800)))
        XCTAssertFalse(SubtitleSelection.isLargeEnough(rect, pixels: CGSize(width: 1920, height: 159)))
    }
}
