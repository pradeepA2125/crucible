import XCTest
@testable import ScreenCore

final class ActionsTests: XCTestCase {
    func testLineBreakOutsideATextAreaIsRefused() {
        XCTAssertNotNil(textRefusal("hi\n", role: "AXTextField", secure: false))
        XCTAssertNotNil(textRefusal("hi\nthere", role: "AXSearchField", secure: false))
        XCTAssertNotNil(textRefusal("hi\nthere", role: "AXComboBox", secure: false))
        XCTAssertNil(textRefusal("hi\nthere", role: "AXTextArea", secure: false))
    }

    func testControlCharactersAndSecureFieldsAreRefused() {
        for text in ["a\tb", "a\rb", "a\r\nb", "a\u{1b}", "a\u{7f}", "a\u{85}b", "a\u{2028}b", "a\u{2029}b"] {
            XCTAssertNotNil(textRefusal(text, role: "AXTextArea", secure: false), String(reflecting: text))
        }
        XCTAssertNotNil(textRefusal("a", role: "AXTextField", secure: true))
        XCTAssertNil(textRefusal("Héllo 👩‍👩‍👧 – ok", role: "AXTextField", secure: false))
    }

    func testOnlyEditableRolesTakeText() {
        for role in ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"] {
            XCTAssertNil(textRefusal("a", role: role, secure: false), role)
        }
        for role in ["AXButton", "AXStaticText", "AXGroup", "AXWebArea", "AXUnknown", ""] {
            XCTAssertNotNil(textRefusal("a", role: role, secure: false), role)
        }
    }

    func testClipboardAndSystemChordsAreUnknown() {
        for chord in ["cmd+v", "cmd+c", "cmd+x", "cmd+space", "cmd+tab", "cmd+q", "cmd+w", "cmd+alt+escape",
                      "cmd+d", "ctrl+a", "shift+return", "shift+a", "a", "d", "cmd", "cmd+", "+return", "",
                      "cmd+cmd+a", "cmd+escape", "cmd+up", "f1", "cmd++a"] {
            XCTAssertNil(KeyChord.parse(chord), chord)
        }
        XCTAssertNotNil(KeyChord.parse("cmd+shift+d"))
    }

    func testAllowedChordsParse() {
        for name in ["return", "escape", "tab", "space", "up", "down", "left", "right", "pageup", "pagedown",
                     "home", "end", "delete"] {
            let chord = KeyChord.parse(name)
            XCTAssertEqual(chord?.key.rawValue, name)
            XCTAssertEqual(chord?.command, false, name)
            XCTAssertEqual(chord?.shift, false, name)
        }
        for name in ["a", "f", "k", "l", "n", "r", "t", "z", "return", "delete"] {
            XCTAssertEqual(KeyChord.parse("cmd+\(name)")?.command, true, name)
            XCTAssertEqual(KeyChord.parse("cmd+shift+\(name)")?.shift, true, name)
        }
    }
}
