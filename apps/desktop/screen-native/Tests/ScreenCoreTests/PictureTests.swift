import XCTest
@testable import ScreenCore

final class PictureTests: XCTestCase {
    func testALargeWindowIsScaledDownAndASmallOneIsNot() {
        XCTAssertEqual(pictureSize(of: Rect(x: 5, y: 5, width: 2560, height: 1440)), PictureSize(width: 1280, height: 720))
        XCTAssertEqual(pictureSize(of: Rect(x: 0, y: 0, width: 600, height: 400)), PictureSize(width: 600, height: 400))
        XCTAssertNil(pictureSize(of: Rect(x: 0, y: 0, width: 0, height: 400)))
    }

    func testAPasswordFieldIsCoveredWhereItIsInThePicture() {
        let window = Rect(x: 100, y: 200, width: 2560, height: 1440), size = PictureSize(width: 1280, height: 720)
        XCTAssertEqual(pictureRect(of: Rect(x: 300, y: 400, width: 200, height: 40), in: window, size: size, margin: 0),
                       Rect(x: 100, y: 100, width: 100, height: 20))
        let wider = pictureRect(of: Rect(x: 300, y: 400, width: 200, height: 40), in: window, size: size)!
        XCTAssertLessThan(wider.x, 100)
        XCTAssertGreaterThan(wider.width, 100)
        XCTAssertNil(pictureRect(of: Rect(x: 0, y: 0, width: 50, height: 50), in: window, size: size))
    }

    func testItsRequestsAndAnswers() {
        XCTAssertEqual(decodeRequest(#"{"type":"picture","id":"p","observation":3}"#), .picture(id: "p", observation: 3))
        XCTAssertEqual(decodeRequest(#"{"type":"picture","id":"p"}"#), .invalid(id: "p", error: "The picture request has no observation."))
        XCTAssertEqual(decodeRequest(#"{"type":"act","id":"a","observation":3,"action":"click","x":10,"y":20.5}"#),
                       .act(id: "a", observation: 3, action: .click(x: 10, y: 20.5)))
        XCTAssertEqual(decodeRequest(#"{"type":"act","id":"a","observation":3,"action":"click","x":10}"#),
                       .invalid(id: "a", error: "The act request has no usable action."))
        let line = Response.picture(id: "p", png: Data([1, 2]), size: PictureSize(width: 4, height: 3)).line()
        for part in [#""png":"AQI=""#, #""width":4"#, #""height":3"#, #""type":"picture""#] { XCTAssertTrue(line.contains(part), line) }
    }

    func testTheWindowThatWasLookedAtIsFoundAlsoInFullScreen() {
        let looked = Rect(x: 0, y: 39, width: 2056, height: 1290)
        let toolbar = Rect(x: 0, y: 39, width: 2056, height: 90), popover = Rect(x: 528, y: 91, width: 999, height: 351)
        XCTAssertEqual(windowIndex(for: looked, among: [toolbar, popover, looked]), 2)
        // The frame that apps report in full screen can include the menu bar's place.
        let whole = Rect(x: 0, y: 0, width: 2056, height: 1329)
        XCTAssertEqual(windowIndex(for: whole, among: [toolbar, looked, popover]), 1)
        XCTAssertNil(windowIndex(for: whole, among: [toolbar, popover]))
        XCTAssertNil(windowIndex(for: popover, among: [whole])) // another window, behind it
        XCTAssertNil(windowIndex(for: whole, among: []))
    }
}
