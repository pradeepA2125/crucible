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

    func testDecodesPointAndClear() {
        XCTAssertEqual(decodeRequest(#"{"type":"point","id":"p1","rect":{"x":1,"y":2.5,"w":3,"h":4},"note":"Here"}"#),
                       .point(id: "p1", rect: Rect(x: 1, y: 2.5, width: 3, height: 4), note: "Here"))
        XCTAssertEqual(decodeRequest(#"{"type":"clear","id":"c1"}"#), .clear(id: "c1"))
    }

    func testPointNeedsARectAndANote() {
        for rect in ["", #""rect":{"x":1,"y":2,"w":3},"#, #""rect":{"x":1,"y":2,"w":0,"h":4},"#] {
            XCTAssertEqual(decodeRequest(#"{"type":"point","id":"p1",\#(rect)"note":"n"}"#),
                           .invalid(id: "p1", error: "The point request has no usable rect."), rect)
        }
        XCTAssertEqual(decodeRequest(#"{"type":"point","id":"p1","rect":{"x":1,"y":2,"w":3,"h":4}}"#),
                       .invalid(id: "p1", error: "The point request has no note."))
    }

    func testPointedAndClearedEncodeTypeAndId() throws {
        for (response, type) in [(Response.pointed(id: "p1"), "pointed"), (Response.cleared(id: "p1"), "cleared")] {
            let object = try JSONSerialization.jsonObject(with: Data(response.line().utf8)) as? [String: String]
            XCTAssertEqual(object, ["type": type, "id": "p1"])
        }
    }

    private func object(_ response: Response) throws -> NSDictionary {
        try XCTUnwrap(JSONSerialization.jsonObject(with: Data(response.line().utf8)) as? NSDictionary)
    }

    func testReadyAndErrorLines() throws {
        XCTAssertEqual(try object(.ready), ["type": "ready", "version": 1])
        XCTAssertEqual(try object(.error(id: "r1", error: "No.")), ["type": "error", "id": "r1", "error": "No."])
        XCTAssertEqual(try object(.error(id: nil, error: "No.")), ["type": "error", "error": "No."])
    }

    func testObservationLineReplacesNonFiniteFrameValuesWithZero() throws {
        let record = ElementRecord(id: "e1", role: "AXButton", label: "OK", value: nil, enabled: true,
                                   frame: Rect(x: .infinity, y: 2, width: .nan, height: -.infinity), secure: false)
        let line = try object(.observation(
            id: "o1", app: AppRef(name: "Calendar", bundleId: "com.apple.iCal", pid: 7),
            window: WindowInfo(title: "December", frame: Rect(x: .nan, y: 1, width: 3, height: 4)),
            elements: [record], truncated: true))
        XCTAssertEqual(line, [
            "type": "observation", "id": "o1", "truncated": true,
            "app": ["name": "Calendar", "bundleId": "com.apple.iCal", "pid": 7] as NSDictionary,
            "window": ["title": "December", "frame": ["x": 0, "y": 1, "width": 3, "height": 4]] as NSDictionary,
            "elements": [["id": "e1", "role": "AXButton", "label": "OK", "enabled": true, "secure": false, "clipped": false,
                          "frame": ["x": 0, "y": 2, "width": 0, "height": 0]] as NSDictionary],
        ])
    }

    func testAnAnswerThatCannotBeEncodedKeepsItsId() throws {
        let line = encodedLine(["value": Double.nan], id: "o1")
        XCTAssertEqual(try JSONSerialization.jsonObject(with: Data(line.utf8)) as? NSDictionary,
                       ["type": "error", "id": "o1", "error": "Could not encode the answer."])
    }

    func testHelloNeedsAUsablePid() {
        // Nothing descends from these, so Crucible's own windows would not be recognised.
        for pid in ["0", "1", "-5", "4294967296"] {
            XCTAssertEqual(decodeRequest(#"{"type":"hello","ownPid":\#(pid)}"#),
                           .invalid(id: nil, error: "The hello request has no usable ownPid."), pid)
        }
    }
}
