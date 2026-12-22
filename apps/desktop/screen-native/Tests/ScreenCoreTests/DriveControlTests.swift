import XCTest
@testable import ScreenCore

final class DriveControlTests: XCTestCase {
    private let escape = UserInput.key(isEscape: true)
    private let letter = UserInput.key(isEscape: false)

    private func driving() -> DriveControl {
        let control = DriveControl()
        control.set(.on, at: 0)
        return control
    }

    func testActingNeedsDriving() {
        let control = DriveControl()
        XCTAssertNil(control.permit())
        XCTAssertFalse(control.allows(nil))
        control.set(.on, at: 0)
        XCTAssertTrue(control.allows(control.permit()))
        control.set(.resting, at: 1)
        XCTAssertNil(control.permit())
        control.set(.on, at: 2)
        XCTAssertTrue(control.allows(control.permit()))
        control.set(.off, at: 3)
        XCTAssertNil(control.permit())
    }

    func testUserInputPausesUntilResume() {
        let control = driving()
        let permit = control.permit()
        XCTAssertEqual(control.note(letter, at: 5), .userInput)
        XCTAssertFalse(control.allows(permit))
        // Later input is the same takeover, so it isn't reported again.
        XCTAssertNil(control.note(.click, at: 6))
        // A card closing doesn't end a pause; only continuing does.
        control.set(.on, at: 7)
        XCTAssertNil(control.permit())
        XCTAssertTrue(control.resume(at: 8))
        XCTAssertTrue(control.allows(control.permit()))
        XCTAssertNil(control.note(letter, at: 8.5))
        XCTAssertEqual(control.note(letter, at: 9.5), .userInput)
    }

    func testAnActionAskedForBeforeAPauseNeverRunsAfterIt() {
        let control = driving()
        let before = control.permit()
        XCTAssertEqual(control.note(.click, at: 5), .userInput)
        let during = control.permit()
        XCTAssertTrue(control.resume(at: 6))
        XCTAssertFalse(control.allows(before))
        XCTAssertFalse(control.allows(during))
    }

    func testRestingAlsoVoidsWhatWasAskedForBefore() {
        let control = driving()
        let before = control.permit()
        control.set(.resting, at: 1)
        control.set(.on, at: 2)
        XCTAssertFalse(control.allows(before))
    }

    func testAStopHoldsUntilTheTaskEnds() {
        let control = driving()
        XCTAssertEqual(control.note(escape, at: 5), .userInput)
        XCTAssertEqual(control.note(escape, at: 5.4), .stop)
        // Continue was pressed just before the app heard of the stop.
        XCTAssertFalse(control.resume(at: 5.5))
        control.set(.on, at: 5.6)
        XCTAssertNil(control.permit())
        control.set(.off, at: 6)
        control.set(.on, at: 7)
        XCTAssertTrue(control.allows(control.permit()))
    }

    func testEscTwiceStopsWhileACardWaits() {
        let control = driving()
        control.set(.resting, at: 1)
        XCTAssertNil(control.note(letter, at: 5))
        XCTAssertNil(control.note(escape, at: 6))
        XCTAssertEqual(control.note(escape, at: 6.5), .stop)
        control.set(.on, at: 7)
        XCTAssertNil(control.permit())
    }

    func testHaltStopsAtOnceButDoesNotSpoilTheNextTask() {
        let control = driving()
        let permit = control.permit()
        control.halt()
        XCTAssertFalse(control.allows(permit))
        XCTAssertFalse(control.resume(at: 1))
        control.set(.off, at: 2)
        control.halt()
        control.set(.on, at: 3)
        XCTAssertTrue(control.allows(control.permit()))
    }

    func testResumeAfterRestingDrivesButNeverStartsATask() {
        let control = driving()
        control.set(.resting, at: 1)
        XCTAssertTrue(control.resume(at: 2))
        XCTAssertTrue(control.allows(control.permit()))
        control.set(.off, at: 3)
        XCTAssertTrue(control.resume(at: 4))
        XCTAssertNil(control.permit())
        XCTAssertNil(control.note(escape, at: 5))
        XCTAssertNil(control.note(escape, at: 5.1))
    }

    func testAnEscFromTheLastTaskIsForgotten() {
        let control = driving()
        XCTAssertNil(control.note(escape, at: 0.1))
        control.set(.off, at: 0.2)
        control.set(.on, at: 0.3)
        XCTAssertNil(control.note(escape, at: 0.4))
    }

    func testSecureInputIsReportedOnceEachWay() {
        var watch = SecureInputWatch()
        XCTAssertNil(watch.note(isOn: false))
        XCTAssertEqual(watch.note(isOn: true), .secureInput)
        XCTAssertNil(watch.note(isOn: true))
        XCTAssertEqual(watch.note(isOn: false), .secureInputEnded)
        XCTAssertNil(watch.note(isOn: false))
    }
}
