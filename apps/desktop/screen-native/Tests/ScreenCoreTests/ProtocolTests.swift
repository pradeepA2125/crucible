import XCTest
@testable import ScreenCore

final class ProtocolTests: XCTestCase {
    func testUnknownRequestTypeIsAnError() {
        XCTAssertEqual(decodeRequest(#"{"type":"click","id":"r1"}"#), .invalid(id: "r1", error: "Unknown request type: click."))
    }

    func testDecodesKnownRequests() {
        XCTAssertEqual(decodeRequest(#"{"type":"hello","ownPid":123}"#), .hello(ownPid: 123))
        XCTAssertEqual(decodeRequest(#"{"type":"permissions","id":"p"}"#), .permissions(id: "p"))
        XCTAssertEqual(decodeRequest(#"{"type":"apps","id":"a"}"#), .apps(id: "a"))
        XCTAssertEqual(decodeRequest(#"{"type":"observe","id":"o","app":"Calendar","maxElements":50}"#), .observe(id: "o", app: "Calendar", maxElements: 50))
        XCTAssertEqual(decodeRequest(#"{"type":"observe","id":"o"}"#), .observe(id: "o", app: nil, maxElements: 400))
    }

    func testMalformedLineIsInvalid() {
        XCTAssertEqual(decodeRequest("not json"), .invalid(id: nil, error: "That request was not valid JSON."))
        XCTAssertEqual(decodeRequest(#"{"id":"x"}"#), .invalid(id: "x", error: "The request has no type."))
        XCTAssertEqual(decodeRequest(#"{"type":"observe"}"#), .invalid(id: nil, error: "The observe request has no id."))
    }

    func testObservationEncodesWithoutNilKeys() throws {
        let record = ElementRecord(id: "e1", role: "AXButton", label: nil, value: nil, enabled: true, frame: Rect(x: 1, y: 2, width: 3, height: 4), secure: false)
        let json = String(data: try JSONEncoder().encode(record), encoding: .utf8)!
        XCTAssertFalse(json.contains("label"))
        XCTAssertTrue(json.contains("\"secure\":false"))
    }
}
