import XCTest
@testable import ScreenCore

final class GuardedPostTests: XCTestCase {
    private let moved = ActionRefusal(reason: .windowChanged, sentence: "Moved.")
    private var calls: [String] = []
    private var isAllowed = true
    private var isSecure = false

    private func run(slow: () throws -> Void = {}, quick: () throws -> Void = {}) -> ActionRefusal? {
        calls = []
        do {
            try guardedPost(
                slowChecks: { calls.append("slow"); try slow() }, quickChecks: { calls.append("quick"); try quick() },
                isSecureInputOn: { calls.append("secure"); return isSecure },
                isAllowed: { calls.append("allowed"); return isAllowed }, post: { calls.append("post") })
            return nil
        } catch { return error as? ActionRefusal }
    }

    func testTheTakeoverIsReadLastBeforePosting() {
        XCTAssertNil(run())
        XCTAssertEqual(calls, ["slow", "quick", "secure", "allowed", "post"])
    }

    func testATakeoverDuringAnyCheckPostsNothing() {
        XCTAssertEqual(run(slow: { isAllowed = false })?.reason, .paused)
        XCTAssertFalse(calls.contains("post"))
        isAllowed = true
        XCTAssertEqual(run(quick: { isAllowed = false })?.reason, .paused)
        XCTAssertFalse(calls.contains("post"))
    }

    func testAPasswordFieldDuringTheChecksPostsNothing() {
        XCTAssertEqual(run(slow: { isSecure = true })?.reason, .secureInput)
        XCTAssertFalse(calls.contains("post"))
    }

    func testAFailedCheckPostsNothing() {
        XCTAssertEqual(run(slow: { throw moved }), moved)
        XCTAssertEqual(run(quick: { throw moved }), moved)
        XCTAssertFalse(calls.contains("post"))
    }

    /// Switching to another app is taking over, and that is what the app must hear.
    func testATakeoverIsTheReasonEvenWhenACheckFailsToo() {
        XCTAssertEqual(run(slow: { isAllowed = false; throw moved })?.reason, .paused)
        isAllowed = true
        XCTAssertEqual(run(slow: { isSecure = true; throw moved })?.reason, .secureInput)
    }

    // MARK: Waiting

    private func wait(interruptedAt: Int? = nil, doneAt: Int? = nil) throws -> (isDone: Bool, polls: Int) {
        var time = 0.0, polls = 0
        let isDone = try waitUntil(seconds: 1, now: { Date(timeIntervalSince1970: time) }, sleep: { time += $0; polls += 1 },
                                   interruption: { interruptedAt.map { polls >= $0 } == true ? moved : nil },
                                   isDone: { doneAt.map { polls >= $0 } == true })
        return (isDone, polls)
    }

    func testWaitingEndsWhenDoneOrOutOfTime() throws {
        XCTAssertTrue(try wait(doneAt: 0) == (true, 0))
        XCTAssertTrue(try wait(doneAt: 3) == (true, 3))
        XCTAssertFalse(try wait().isDone)
    }

    func testATakeoverEndsTheWaitWithItsOwnReason() {
        XCTAssertThrowsError(try wait(interruptedAt: 2)) { XCTAssertEqual($0 as? ActionRefusal, moved) }
    }

    func testWhatInterrupts() {
        XCTAssertNil(interruption(isSecureInputOn: { false }, isAllowed: { true }))
        XCTAssertEqual(interruption(isSecureInputOn: { true }, isAllowed: { true })?.reason, .secureInput)
        XCTAssertEqual(interruption(isSecureInputOn: { true }, isAllowed: { false })?.reason, .paused)
    }

    // MARK: The pointer

    private let refusals = RefusalList(ownPid: 100, ancestry: { [$0] })
    private let display = Rect(x: 0, y: 0, width: 1000, height: 800)
    private let spot = Rect(x: 700, y: 60, width: 20, height: 20)

    private func pointer(_ above: ScreenWindow..., ids: [Int32: String] = [:], shown: Int32? = nil) -> String? {
        let app = ScreenWindow(pid: 7, frame: Rect(x: 100, y: 40, width: 800, height: 700), layer: 0, alpha: 1)
        return pointerRefusal(at: spot, windows: above + [app], displays: [display],
                              observed: AppRef(name: "Mail", bundleId: "com.apple.mail", pid: 7), refusals: refusals,
                              bundleId: { ids[$0] }, excluding: 200, processShown: { _, _ in shown })
    }
    private func floating(_ pid: Int32, owner: String? = nil, frame: Rect? = nil) -> ScreenWindow {
        ScreenWindow(pid: pid, ownerName: owner, frame: frame ?? Rect(x: 650, y: 50, width: 300, height: 80), layer: 25, alpha: 1)
    }

    func testABannerOverTheSpotRefuses() {
        XCTAssertNil(pointer())
        XCTAssertNotNil(pointer(floating(8, owner: "Notification Center")))
        XCTAssertNotNil(pointer(floating(8, frame: display), ids: [8: "com.apple.notificationcenterui"]))
        // One notification makes a window as large as the display: only its own spot is covered.
        XCTAssertNotNil(pointer(floating(8, frame: display), ids: [8: "com.apple.notificationcenterui"], shown: 8))
        XCTAssertNil(pointer(floating(8, frame: display), ids: [8: "com.apple.notificationcenterui"], shown: 1))
        XCTAssertNil(pointer(floating(8, frame: Rect(x: 0, y: 700, width: 50, height: 50))))
    }

    func testWhatLetsClicksThroughDoesNot() {
        // The mouse cursor and the menu bar, a see-through window over the whole display, the app's
        // own menus (the app says itself what is there), and the helper's marker.
        XCTAssertNil(pointer(floating(9, owner: "Window Server")))
        XCTAssertNil(pointer(floating(8, frame: display)))
        XCTAssertNil(pointer(floating(7)))
        XCTAssertNil(pointer(floating(200)))
    }

    func testThePhaseOneRulesHoldForThePointer() {
        XCTAssertNotNil(pointer(floating(100)))
        XCTAssertNotNil(pointer(floating(8, owner: "SecurityAgent", frame: display)))
    }
}
