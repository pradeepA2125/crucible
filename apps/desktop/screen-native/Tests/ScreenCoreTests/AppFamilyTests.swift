import XCTest
@testable import ScreenCore

final class AppFamilyTests: XCTestCase {
    func testElectronIsRecognisedByItsFramework() {
        XCTAssertEqual(appFamily(frameworkPaths: [
            "Mantle.framework", "Electron Framework.framework", "Electron Framework.framework/Helpers/chrome_crashpad_handler",
            "Slack Helper (Renderer).app",
        ]), .electron)
    }

    func testAChromiumBrowserKeepsItsRendererHelperInsideItsOwnFramework() {
        for path in ["Google Chrome Framework.framework/Helpers/Google Chrome Helper (Renderer).app",
                     "ArcCore.framework/Helpers/Browser Helper (Renderer).app"] {
            XCTAssertEqual(appFamily(frameworkPaths: ["Sparkle.framework", path]), .chromium, path)
        }
    }

    func testOtherAppsHaveNoFamily() {
        XCTAssertNil(appFamily(frameworkPaths: []))
        XCTAssertNil(appFamily(frameworkPaths: ["Sparkle.framework", "Sparkle.framework/Helpers/Updater.app"]))
        // An app that embeds Chromium (CEF) is not a browser: its renderer helper is outside the framework.
        XCTAssertNil(appFamily(frameworkPaths: ["Chromium Embedded Framework.framework", "Spotify Helper (Renderer).app"]))
    }

    func testEachFamilyHasItsOwnSwitch() {
        XCTAssertEqual(AppFamily.electron.switchAttribute, "AXManualAccessibility")
        XCTAssertEqual(AppFamily.chromium.switchAttribute, "AXEnhancedUserInterface")
    }

    func testAlreadyOn() {
        for family in [AppFamily.electron, .chromium] {
            XCTAssertTrue(isAlreadyOn(family, attribute: true, hasWebContent: false))
            XCTAssertFalse(isAlreadyOn(family, attribute: false, hasWebContent: false))
            XCTAssertFalse(isAlreadyOn(family, attribute: nil, hasWebContent: false))
        }
        // Electron answers false while a screen reader's mode is on; the content shows that it is.
        XCTAssertTrue(isAlreadyOn(.electron, attribute: false, hasWebContent: true))
        XCTAssertFalse(isAlreadyOn(.chromium, attribute: false, hasWebContent: true))
    }
}

final class ContentWaitTests: XCTestCase {
    private var now = Date(timeIntervalSince1970: 0)

    func testLooksAgainEvery200MillisecondsForTwoSecondsAtMost() {
        let budget = ReadBudget(seconds: 5, now: { self.now })
        let wait = ContentWait(now: { self.now })
        var pauses: [TimeInterval] = []
        while let pause = wait.pause(hasWebContent: false, budget: budget), pauses.count < 100 {
            pauses.append(pause)
            now += pause
        }
        XCTAssertEqual(pauses.reduce(0, +), 2, accuracy: 0.001)
        XCTAssertEqual(pauses.first ?? 0, 0.2, accuracy: 0.001)
        XCTAssertLessThanOrEqual(pauses.max() ?? 1, 0.2)
    }

    func testTheTimeSpentLookingCountsToo() {
        let wait = ContentWait(now: { self.now })
        let budget = ReadBudget(seconds: 5, now: { self.now })
        now += 1.95
        XCTAssertEqual(wait.pause(hasWebContent: false, budget: budget) ?? 0, 0.05, accuracy: 0.001)
        now += 0.1
        XCTAssertNil(wait.pause(hasWebContent: false, budget: budget))
    }

    func testStopsWithContentOrASpentBudget() {
        let wait = ContentWait(now: { self.now })
        let budget = ReadBudget(seconds: 5, now: { self.now })
        XCTAssertNotNil(wait.pause(hasWebContent: false, budget: budget))
        XCTAssertNil(wait.pause(hasWebContent: true, budget: budget))
        budget.appStoppedAnswering()
        XCTAssertNil(wait.pause(hasWebContent: false, budget: budget))
    }
}

final class SwitchedAppsTests: XCTestCase {
    private var starts: [Int32: ProcessStart] = [7: ProcessStart(seconds: 1, microseconds: 0), 8: ProcessStart(seconds: 2, microseconds: 0)]
    private var log: [String] = []
    private lazy var apps = SwitchedApps(startOf: { self.starts[$0] }, set: { self.log.append("\($0) \($1) \($2)") })

    func testSwitchesOnceAndSetsBack() {
        // Setting it again would restart the app's own countdown to the switch.
        apps.turnOn(pid: 7, family: .electron)
        apps.turnOn(pid: 7, family: .electron)
        apps.turnOn(pid: 8, family: .chromium)
        XCTAssertEqual(log, ["7 electron true", "8 chromium true"])
        log = []
        apps.restoreAll()
        XCTAssertEqual(log.sorted(), ["7 electron false", "8 chromium false"])
    }

    func testNeverTouchesAnotherProcessThatGotTheSamePid() {
        apps.turnOn(pid: 7, family: .electron)
        apps.turnOn(pid: 8, family: .electron)
        starts[7] = ProcessStart(seconds: 9, microseconds: 0)
        starts[8] = nil
        log = []
        apps.restoreAll()
        XCTAssertEqual(log, [])
    }

    func testAnAppRestartedUnderTheSamePidIsSwitchedAgain() {
        apps.turnOn(pid: 7, family: .electron)
        starts[7] = ProcessStart(seconds: 9, microseconds: 0)
        apps.turnOn(pid: 7, family: .electron)
        XCTAssertEqual(log.count, 2)
    }

    func testNothingIsSwitchedOnAfterRestoringOrForAProcessThatIsGone() {
        apps.turnOn(pid: 99, family: .electron)
        apps.restoreAll()
        apps.turnOn(pid: 7, family: .electron)
        apps.restoreAll()
        XCTAssertEqual(log, [])
    }
}
