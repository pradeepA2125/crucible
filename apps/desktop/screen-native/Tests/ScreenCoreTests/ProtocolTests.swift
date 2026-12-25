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
        XCTAssertEqual(decodeRequest(#"{"type":"observe","id":"o"}"#), .observe(id: "o", app: nil, maxElements: 800))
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
            elements: [record], groups: [GroupRecord(id: "g1", parent: "e1", frame: Rect(x: 1, y: .nan, width: 3, height: 4))], truncated: true, focused: "e1", observation: 7))
        XCTAssertEqual(line, [
            "type": "observation", "id": "o1", "truncated": true, "focused": "e1", "observation": 7,
            "app": ["name": "Calendar", "bundleId": "com.apple.iCal", "pid": 7] as NSDictionary,
            "window": ["title": "December", "frame": ["x": 0, "y": 1, "width": 3, "height": 4]] as NSDictionary,
            "elements": [["id": "e1", "role": "AXButton", "label": "OK", "enabled": true, "secure": false, "clipped": false, "selected": false,
                          "frame": ["x": 0, "y": 2, "width": 0, "height": 0]] as NSDictionary],
            "groups": [["id": "g1", "parent": "e1", "frame": ["x": 1, "y": 0, "width": 3, "height": 4]] as NSDictionary],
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

    func testDecodesActRequests() {
        func act(_ fields: String) -> Request { decodeRequest(#"{"type":"act","id":"a1","observation":7,\#(fields)}"#) }
        XCTAssertEqual(act(#""action":"press","element":"e3""#), .act(id: "a1", observation: 7, action: .press(element: "e3")))
        XCTAssertEqual(act(#""action":"type","element":"e3","text":"hi","replace":true"#),
                       .act(id: "a1", observation: 7, action: .type(element: "e3", text: "hi", replace: true)))
        XCTAssertEqual(act(#""action":"type","element":"e3","text":"hi""#),
                       .act(id: "a1", observation: 7, action: .type(element: "e3", text: "hi", replace: false)))
        XCTAssertEqual(act(#""action":"type","text":"hi""#), .act(id: "a1", observation: 7, action: .typeAtCursor(text: "hi")))
        XCTAssertEqual(act(#""action":"type","text":"hi","replace":true"#), .invalid(id: "a1", error: "The act request has no usable action."))
        XCTAssertEqual(act(#""action":"key","key":"cmd+shift+d""#),
                       .act(id: "a1", observation: 7, action: .key(KeyChord.parse("cmd+shift+d")!)))
        XCTAssertEqual(act(#""action":"scroll","element":"e3","direction":"up""#),
                       .act(id: "a1", observation: 7, action: .scroll(element: "e3", direction: .up)))
        XCTAssertEqual(act(#""action":"window","state":"full_screen""#), .act(id: "a1", observation: 7, action: .window(.fullScreen)))
        XCTAssertEqual(act(#""action":"window","state":"closed""#), .invalid(id: "a1", error: "The act request has no usable action."))
        XCTAssertEqual(act(#""action":"open","app":"Mail""#), .act(id: "a1", observation: 7, action: .open(app: "Mail")))
    }

    func testAnUnusableActRequestIsInvalid() {
        for fields in [#""action":"click","element":"e1""#, #""action":"press""#, #""action":"type","element":"e1""#,
                       #""action":"type","element":"e1","text":"a","replace":"yes""#,
                       #""action":"key","key":"cmd+v""#, #""action":"scroll","element":"e1","direction":"sideways""#,
                       #""action":"open","app":"""#, #""element":"e1""#] {
            guard case .invalid(id: "a1", _) = decodeRequest(#"{"type":"act","id":"a1","observation":7,\#(fields)}"#) else {
                XCTFail(fields); continue
            }
        }
        XCTAssertEqual(decodeRequest(#"{"type":"act","id":"a1","action":"press","element":"e1"}"#),
                       .invalid(id: "a1", error: "The act request has no observation."))
    }

    func testDecodesDriveResumeAndHalt() {
        for (name, state) in [("on", DriveState.on), ("resting", .resting), ("off", .off)] {
            XCTAssertEqual(decodeRequest(#"{"type":"drive","id":"d","state":"\#(name)"}"#), .drive(id: "d", state: state))
        }
        for fields in ["", #","on":true"#, #","state":"paused""#] {
            XCTAssertEqual(decodeRequest(#"{"type":"drive","id":"d"\#(fields)}"#),
                           .invalid(id: "d", error: "The drive request has no usable state."), fields)
        }
        XCTAssertEqual(decodeRequest(#"{"type":"resume","id":"r"}"#), .resume(id: "r"))
        XCTAssertEqual(decodeRequest(#"{"type":"halt","id":"h"}"#), .halt(id: "h"))
    }

    func testTheTalkKeyIsTurnedOnAndOff() throws {
        for isOn in [true, false] {
            XCTAssertEqual(decodeRequest(#"{"type":"talk_key","id":"t","on":\#(isOn)}"#), .talkKey(id: "t", isOn: isOn))
            XCTAssertEqual(try object(.talkKey(id: "t", isOn: isOn)), ["type": "talk_key", "id": "t", "on": isOn])
        }
        XCTAssertEqual(decodeRequest(#"{"type":"talk_key","id":"t"}"#),
                       .invalid(id: "t", error: "The talk_key request doesn't say on or off."))
        XCTAssertEqual(try object(.event(.talkCancelled)), ["type": "event", "event": "talk_cancelled"])
    }

    func testActingAnswersAndEvents() throws {
        XCTAssertEqual(try object(.acted(id: "a1", refusal: nil)), ["type": "acted", "id": "a1", "ok": true])
        let refusal = ActionRefusal(reason: .windowChanged, sentence: "No.")
        XCTAssertEqual(try object(.acted(id: "a1", refusal: refusal)),
                       ["type": "acted", "id": "a1", "ok": false, "reason": "window_changed", "sentence": "No."])
        XCTAssertEqual(ActionRefusal.Reason.secureInput.rawValue, "secure_input")
        XCTAssertEqual(ActionRefusal.Reason.notPossible.rawValue, "not_possible")
        for (response, type) in [(Response.driving(id: "x"), "driving"), (.resumed(id: "x"), "resumed"), (.halted(id: "x"), "halted")] {
            XCTAssertEqual(try object(response), ["type": type, "id": "x"])
        }
        for (event, name) in [(HelperEvent.userInput, "user_input"), (.escTwice, "esc_twice"),
                              (.secureInput, "secure_input"), (.secureInputEnded, "secure_input_ended")] {
            XCTAssertEqual(try object(.event(event)), ["type": "event", "event": name])
        }
        for (input, kind) in [(UserInput.key(isEscape: false), "key"), (.key(isEscape: true), "key"), (.click, "click"),
                              (.scroll, "scroll"), (.mouseMoved(dx: 9, dy: 9), "move")] {
            XCTAssertEqual(try object(.event(.userInput, input: input.kind)),
                           ["type": "event", "event": "user_input", "input": kind])
        }
        XCTAssertEqual(TakeoverEvent.userInput.helperEvent, .userInput)
        XCTAssertEqual(TakeoverEvent.stop.helperEvent, .escTwice)
    }

    func testAPointCanBeHeld() {
        let rect = #""rect":{"x":0,"y":0,"w":10,"h":10},"note":"""#
        XCTAssertEqual(decodeRequest(#"{"type":"point","id":"p","hold":true,"# + rect + "}"),
                       .point(id: "p", rect: Rect(x: 0, y: 0, width: 10, height: 10), note: "", hold: true))
        XCTAssertEqual(decodeRequest(#"{"type":"point","id":"p","# + rect + "}"),
                       .point(id: "p", rect: Rect(x: 0, y: 0, width: 10, height: 10), note: "", hold: false))
    }
}
