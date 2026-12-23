import CoreGraphics
import XCTest
@testable import ScreenCore

final class TakeoverTests: XCTestCase {
    private func driving() -> TakeoverDetector {
        var detector = TakeoverDetector()
        detector.began(at: 0)
        return detector
    }
    private let escape = UserInput.key(isEscape: true)
    private let letter = UserInput.key(isEscape: false)

    func testAnyKeyClickOrScrollIsTakeover() {
        for input in [letter, escape, .click, .scroll] {
            var detector = driving()
            XCTAssertEqual(detector.note(input, at: 5), .userInput)
        }
    }

    func testMouseJitterIsNotTakeover() {
        var short = driving()
        XCTAssertNil(short.note(.mouseMoved(dx: 6, dy: 0), at: 5))
        XCTAssertNil(short.note(.mouseMoved(dx: 5, dy: 0), at: 5.5))
        var enough = driving()
        XCTAssertNil(enough.note(.mouseMoved(dx: 6, dy: 0), at: 5))
        XCTAssertEqual(enough.note(.mouseMoved(dx: 6, dy: 0), at: 5.5), .userInput)
        var slow = driving()
        XCTAssertNil(slow.note(.mouseMoved(dx: 11, dy: 0), at: 5))
        XCTAssertNil(slow.note(.mouseMoved(dx: 11, dy: 0), at: 5.6))
        var shaking = driving()
        for step in 0..<20 {
            XCTAssertNil(shaking.note(.mouseMoved(dx: step.isMultiple(of: 2) ? 6 : -6, dy: 0), at: 5 + Double(step) * 0.02))
        }
        var diagonal = driving()
        XCTAssertEqual(diagonal.note(.mouseMoved(dx: 9, dy: 9), at: 5), .userInput)
    }

    func testAMoveAfterJitterStillCounts() {
        var detector = driving()
        XCTAssertNil(detector.note(.mouseMoved(dx: -8, dy: 0), at: 5))
        XCTAssertEqual(detector.note(.mouseMoved(dx: 12, dy: 0), at: 5.1), .userInput)
    }

    func testNothingInTheFirstSecondOrAtRest() {
        var detector = driving()
        XCTAssertNil(detector.note(letter, at: 0.9))
        XCTAssertNil(detector.note(.click, at: 0.9))
        XCTAssertNil(detector.note(.mouseMoved(dx: 50, dy: 0), at: 0.9))
        // What moved during the grace second isn't added to a later move.
        XCTAssertNil(detector.note(.mouseMoved(dx: 1, dy: 0), at: 1.1))
        XCTAssertEqual(detector.note(.click, at: 1), .userInput)
        detector.rested()
        XCTAssertNil(detector.note(letter, at: 5))
        XCTAssertNil(detector.note(.scroll, at: 5))
        XCTAssertNil(detector.note(.mouseMoved(dx: 50, dy: 0), at: 5))
        detector.began(at: 10)
        XCTAssertNil(detector.note(.click, at: 10.5))
        XCTAssertEqual(detector.note(.click, at: 11.5), .userInput)
    }

    /// The hand leaves the mouse after a click on a card or on Continue.
    func testMovingAwayAfterAClickIsNotTakeover() {
        var detector = driving()
        for at in [1.1, 2, 2.9] {
            XCTAssertNil(detector.note(.mouseMoved(dx: 200, dy: 50), at: at))
        }
        XCTAssertNil(detector.note(.mouseMoved(dx: 1, dy: 0), at: 3), "the earlier moves don't add up")
        XCTAssertEqual(detector.note(.mouseMoved(dx: 20, dy: 0), at: 3.1), .userInput)
        for input in [letter, .click, .scroll] {
            var other = driving()
            XCTAssertEqual(other.note(input, at: 1.1), .userInput)
        }
    }

    func testEscTwiceStopsEvenAtRest() {
        var quick = driving()
        quick.rested()
        XCTAssertNil(quick.note(escape, at: 5))
        XCTAssertEqual(quick.note(escape, at: 5.9), .stop)
        var slow = driving()
        slow.rested()
        XCTAssertNil(slow.note(escape, at: 5))
        XCTAssertNil(slow.note(escape, at: 6.1))
        XCTAssertEqual(slow.note(escape, at: 6.5), .stop)
    }

    func testEscTwiceStopsInTheFirstSecondAndAfterThePause() {
        var early = driving()
        XCTAssertNil(early.note(escape, at: 0.1))
        XCTAssertEqual(early.note(escape, at: 0.5), .stop)
        var paused = driving()
        XCTAssertEqual(paused.note(escape, at: 5), .userInput)
        XCTAssertEqual(paused.note(escape, at: 5.3), .stop)
    }

    func testTalkKeyIsNotTakeoverOnlyWhileItIsOn() {
        func press(_ code: UInt16, _ flags: CGEventFlags, device: UInt64 = 0, isModifier: Bool = true, isRepeat: Bool = false) -> KeyPress {
            KeyPress(code: code, isModifier: isModifier, isRepeat: isRepeat, flags: CGEventFlags(rawValue: flags.rawValue | device))
        }
        let talk = press(61, .maskAlternate, device: 0x40)
        XCTAssertNil(talk.userInput(isTalkKeyOn: true))
        XCTAssertEqual(talk.userInput(isTalkKeyOn: false), letter)
        // Everything else is the same with the key on: left ⌥, ⌥ with another modifier, and what is typed with it.
        for isOn in [true, false] {
            XCTAssertEqual(press(58, .maskAlternate, device: 0x20).userInput(isTalkKeyOn: isOn), letter)
            XCTAssertEqual(press(61, [.maskAlternate, .maskCommand], device: 0x40).userInput(isTalkKeyOn: isOn), letter)
            XCTAssertEqual(press(56, [.maskAlternate, .maskShift], device: 0x40).userInput(isTalkKeyOn: isOn), letter)
            XCTAssertEqual(press(14, .maskAlternate, isModifier: false).userInput(isTalkKeyOn: isOn), letter)
            XCTAssertEqual(press(53, [], isModifier: false).userInput(isTalkKeyOn: isOn), escape)
            XCTAssertNil(press(53, [], isModifier: false, isRepeat: true).userInput(isTalkKeyOn: isOn))
            XCTAssertNil(press(61, []).userInput(isTalkKeyOn: isOn), "letting go")
            XCTAssertNil(press(57, .maskAlphaShift).userInput(isTalkKeyOn: isOn), "Caps Lock")
        }
    }

    func testEventNames() {
        XCTAssertEqual(TakeoverEvent.userInput.rawValue, "user_input")
        XCTAssertEqual(TakeoverEvent.stop.rawValue, "esc_twice")
    }
}
