import XCTest
@testable import ScreenCore

final class WindowPickingTests: XCTestCase {
    // Crucible is pid 100 and its helpers are its children.
    private let refusals = RefusalList(ownPid: 100, ancestry: { $0 == 101 ? [101, 100, 1] : [$0, 1] })
    private let bundleIds: [Int32: String] = [2: "com.apple.iCal", 3: "com.apple.Safari", 4: "com.1password.1password"]
    private let full = Rect(x: 0, y: 0, width: 2000, height: 1300)
    private let target = Rect(x: 100, y: 100, width: 50, height: 20)
    private let calendar = AppRef(name: "Calendar", bundleId: "com.apple.iCal", pid: 2)
    private let behind = "Calendar is behind another window. Bring it to the front."

    private func window(_ pid: Int32, _ frame: Rect? = nil, name: String? = nil, layer: Int = 0, alpha: Double = 1) -> ScreenWindow {
        ScreenWindow(pid: pid, ownerName: name, frame: frame ?? full, layer: layer, alpha: alpha)
    }
    private func refusal(_ windows: [ScreenWindow]?, observed: AppRef?) -> String? {
        pointRefusal(at: target, windows: windows, observed: observed, refusals: refusals,
                     bundleId: { bundleIds[$0] }, excluding: 99)
    }

    // MARK: the app in front

    func testFrontWindowSkipsCruciblesWholeTree() {
        XCTAssertEqual(frontWindow(in: [window(100), window(101), window(2), window(3)], refusals: refusals)?.pid, 2)
    }

    func testFrontWindowIsAnOrdinaryVisibleOne() {
        let windows = [window(5, layer: 25), window(6, alpha: 0), window(7, Rect(x: 0, y: 0, width: 1, height: 1)),
                       window(2), window(8, layer: -2147483603)]
        XCTAssertEqual(frontWindow(in: windows, refusals: refusals)?.pid, 2)
    }

    func testADialogOfAnActiveAppIsItsFrontWindow() {
        // Freeform's welcome: macOS lifts such a dialog above the ordinary windows.
        let windows = [window(5, layer: 25), window(2, layer: 8), window(3)]
        XCTAssertEqual(frontWindow(in: windows, refusals: refusals)?.pid, 2)
        XCTAssertEqual(windowsShown(atCentreOf: full, frontToBack: windows, excluding: 99).map(\.pid), [5, 2])
    }

    func testFrontWindowNeverSkipsARefusedApp() {
        XCTAssertEqual(frontWindow(in: [window(100), window(4), window(2)], refusals: refusals)?.pid, 4)
    }

    func testNoFrontWindowWhenOnlyCrucibleIsOpen() {
        XCTAssertNil(frontWindow(in: [window(100), window(8, layer: -2147483603)], refusals: refusals))
    }

    // MARK: the app list

    func testAppsFollowTheirWindowsAndTheFirstOutsideCrucibleIsInFront() {
        func app(_ pid: Int32, _ name: String) -> AppInfo {
            AppInfo(name: name, bundleId: nil, pid: pid, frontmost: false, refused: false)
        }
        let apps = [app(9, "Music"), app(3, "Safari"), app(2, "Calendar"), app(100, "Crucible")]
        let listed = appsFrontToBack(apps, windows: [window(100), window(2), window(3), window(2)], refusals: refusals)
        XCTAssertEqual(listed.map(\.name), ["Crucible", "Calendar", "Safari", "Music"])
        XCTAssertEqual(listed.map(\.frontmost), [false, true, false, false])
        // An app without a window is not in front of anything.
        XCTAssertEqual(appsFrontToBack(apps, windows: [], refusals: refusals), apps)
    }

    // MARK: pointing

    func testPointsAtTheObservedAppUnderSystemOverlays() {
        XCTAssertNil(refusal([window(5, layer: 20), window(2), window(3)], observed: calendar))
    }

    func testRefusesWhenAnotherWindowCoversTheTarget() {
        XCTAssertEqual(refusal([window(3), window(2)], observed: calendar), behind)
        XCTAssertEqual(refusal([], observed: calendar), behind)
    }

    func testCrucibleOverTheTargetIsAnotherWindowAndNotASelfRefusal() {
        XCTAssertEqual(refusal([window(100), window(2)], observed: calendar), behind)
        XCTAssertEqual(refusal([window(101, layer: 101), window(2)], observed: calendar), behind)
    }

    func testARefusedAppOverTheTargetGivesItsOwnReason() {
        XCTAssertEqual(refusal([window(4), window(2)], observed: calendar), "Crucible never looks at or controls 1Password.")
        XCTAssertEqual(refusal([window(6, name: "coreautha", layer: 1000), window(2)], observed: calendar),
                       "Crucible never looks at or controls the system authentication prompt.")
    }

    func testNeedsAnObservationAndAWindowList() {
        XCTAssertEqual(refusal([window(2)], observed: nil), "Look at the app first.")
        XCTAssertEqual(refusal(nil, observed: calendar), "Crucible couldn't check what is on screen.")
    }
}
