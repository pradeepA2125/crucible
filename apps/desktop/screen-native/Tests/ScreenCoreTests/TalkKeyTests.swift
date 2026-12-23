import CoreGraphics
import XCTest
@testable import ScreenCore

/// `test/screen-talk-key.test.ts` in the desktop app runs the same cases against its own detector.
final class TalkKeyTests: XCTestCase {
    private let down = KeyChange.talkKey(isDown: true, isAlone: true)
    private let up = KeyChange.talkKey(isDown: false, isAlone: true)

    /// What the detector says to each change, in order.
    private func events(_ changes: [(KeyChange, TimeInterval)]) -> [TalkEvent?] {
        var detector = TalkKeyDetector()
        return changes.map { detector.note($0.0, at: $0.1) }
    }

    func testAQuickTapIsNotTalking() {
        XCTAssertEqual(events([(down, 0), (up, 0.1), (.timePassed, 0.2)]), [nil, nil, nil])
    }

    func testHoldingGivesDownThenUp() {
        XCTAssertEqual(events([(down, 0), (.timePassed, 0.1), (.timePassed, 0.2), (.timePassed, 1), (up, 2), (up, 2.1)]),
                       [nil, nil, .down, nil, .up, nil])
    }

    func testAnotherKeyWhileHoldingCancels() {
        XCTAssertEqual(events([(down, 0), (.timePassed, 0.2), (.otherKey, 0.5), (.timePassed, 0.8), (up, 1)]),
                       [nil, .down, .cancelled, nil, nil])
    }

    func testAnotherKeyBeforeTheMarkIsAShortcutNotTalking() {
        XCTAssertEqual(events([(down, 0), (.otherKey, 0.1), (.timePassed, 0.3), (up, 1)]), [nil, nil, nil, nil])
    }

    func testPressedTogetherWithAnotherModifierIsNotTalking() {
        XCTAssertEqual(events([(.talkKey(isDown: true, isAlone: false), 0), (.timePassed, 0.3), (up, 1)]), [nil, nil, nil])
    }

    func testAKeyUpThatNeverCameCancels() {
        XCTAssertEqual(events([(down, 0), (.timePassed, 0.2), (.lost, 5), (up, 6)]), [nil, .down, .cancelled, nil])
        XCTAssertEqual(events([(down, 0), (.lost, 0.1), (.timePassed, 0.3)]), [nil, nil, nil])
        // The next press shows it as well, and counts from its own start.
        XCTAssertEqual(events([(down, 0), (.timePassed, 0.2), (down, 5), (.timePassed, 5.1), (.timePassed, 5.2), (up, 6)]),
                       [nil, .down, .cancelled, nil, .down, .up])
    }

    func testTheNextHoldAfterACancelledOneCounts() {
        XCTAssertEqual(events([(down, 0), (.timePassed, 0.2), (.otherKey, 0.5), (up, 1), (down, 2), (.timePassed, 2.2), (up, 3)]),
                       [nil, .down, .cancelled, nil, nil, .down, .up])
    }

    // MARK: which key it is

    private func modifiers(_ code: UInt16, _ flags: CGEventFlags, device: UInt64 = 0) -> KeyPress {
        KeyPress(code: code, isModifier: true, isRepeat: false, flags: CGEventFlags(rawValue: flags.rawValue | device))
    }
    private let rightOption: UInt16 = 61, leftOption: UInt16 = 58, shift: UInt16 = 56
    private let rightDevice: UInt64 = 0x40, leftDevice: UInt64 = 0x20

    func testLeftOptionIsNotTheTalkKey() {
        XCTAssertEqual(modifiers(leftOption, .maskAlternate, device: leftDevice).change, .otherKey)
        XCTAssertEqual(modifiers(leftOption, []).change, .otherKey)
        // Left ⌥ stays down while the right one is let go.
        XCTAssertEqual(modifiers(rightOption, .maskAlternate, device: leftDevice).change, .talkKey(isDown: false, isAlone: false))
    }

    func testOnlyRightOptionAloneIsTheTalkKey() {
        XCTAssertEqual(modifiers(rightOption, .maskAlternate, device: rightDevice).change, down)
        XCTAssertEqual(modifiers(rightOption, .maskAlternate).change, down, "a keyboard that doesn't say which side")
        XCTAssertEqual(modifiers(rightOption, []).change, up)
        XCTAssertEqual(modifiers(rightOption, [.maskAlternate, .maskAlphaShift], device: rightDevice).change, down, "Caps Lock is on")
        for other in [CGEventFlags.maskShift, .maskCommand, .maskControl, .maskSecondaryFn] {
            XCTAssertEqual(modifiers(rightOption, [.maskAlternate, other], device: rightDevice).change, .talkKey(isDown: true, isAlone: false))
        }
        XCTAssertEqual(modifiers(rightOption, .maskAlternate, device: rightDevice | leftDevice).change, .talkKey(isDown: true, isAlone: false))
        XCTAssertEqual(modifiers(shift, [.maskAlternate, .maskShift], device: rightDevice).change, .otherKey)
        XCTAssertEqual(KeyPress(code: 14, isModifier: false, isRepeat: true, flags: .maskAlternate).change, .otherKey)
    }

    func testEventNames() {
        XCTAssertEqual([TalkEvent.down, .up, .cancelled].map(\.rawValue), ["talk_down", "talk_up", "talk_cancelled"])
        XCTAssertEqual([TalkEvent.down, .up, .cancelled].map(\.helperEvent), [.talkDown, .talkUp, .talkCancelled])
    }
}
