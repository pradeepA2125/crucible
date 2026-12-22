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

    func testLooksAgainEvery200MillisecondsForThreeAndAHalfSecondsAtMost() {
        let budget = ReadBudget(seconds: 5, now: { self.now })
        let wait = ContentWait(now: { self.now })
        var pauses: [TimeInterval] = []
        while let pause = wait.pause(hasWebContent: false, isListFull: false, budget: budget), pauses.count < 100 {
            pauses.append(pause)
            now += pause
        }
        XCTAssertEqual(pauses.reduce(0, +), 3.5, accuracy: 0.001)
        XCTAssertEqual(pauses.first ?? 0, 0.2, accuracy: 0.001)
        XCTAssertLessThanOrEqual(pauses.max() ?? 1, 0.2)
    }

    func testTheTimeSpentLookingCountsToo() {
        let wait = ContentWait(now: { self.now })
        let budget = ReadBudget(seconds: 5, now: { self.now })
        now += 3.45
        XCTAssertEqual(wait.pause(hasWebContent: false, isListFull: false, budget: budget) ?? 0, 0.05, accuracy: 0.001)
        now += 0.1
        XCTAssertNil(wait.pause(hasWebContent: false, isListFull: false, budget: budget))
    }

    func testStaysInsideTheObserveBudget() {
        let budget = ReadBudget(seconds: 5, now: { self.now })
        now += 3 // a slow first look
        let wait = ContentWait(now: { self.now })
        while let pause = wait.pause(hasWebContent: false, isListFull: false, budget: budget), now.timeIntervalSince1970 < 20 { now += pause }
        XCTAssertEqual(now.timeIntervalSince1970, 5, accuracy: 0.201)
    }

    func testStopsWithContentAFullListOrASpentBudget() {
        let wait = ContentWait(now: { self.now })
        let budget = ReadBudget(seconds: 5, now: { self.now })
        XCTAssertNotNil(wait.pause(hasWebContent: false, isListFull: false, budget: budget))
        XCTAssertNil(wait.pause(hasWebContent: true, isListFull: false, budget: budget))
        // Another look would list the same elements up to the cap.
        XCTAssertNil(wait.pause(hasWebContent: false, isListFull: true, budget: budget))
        budget.appStoppedAnswering()
        XCTAssertNil(wait.pause(hasWebContent: false, isListFull: false, budget: budget))
    }
}

final class SwitchedAppsTests: XCTestCase {
    private var starts: [Int32: ProcessStart] = [7: ProcessStart(seconds: 1, microseconds: 0), 8: ProcessStart(seconds: 2, microseconds: 0)]
    private let logLock = NSLock() // apps are set back concurrently
    private var log: [String] = []
    private func note(_ entry: String) { logLock.withLock { log.append(entry) } }
    private lazy var apps = SwitchedApps(startOf: { self.starts[$0] }, set: { self.note("\($0) \($1) \($2)") })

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

    func testAnAppThatHangsDoesNotKeepTheOthersFromBeingSetBack() {
        let release = DispatchSemaphore(value: 0)
        defer { for _ in 0..<20 { release.signal() } }
        for pid in Int32(100)..<120 { starts[pid] = ProcessStart(seconds: 1, microseconds: 0) }
        let apps = SwitchedApps(restoreLimit: 0.3, startOf: { self.starts[$0] }, set: { pid, _, isOn in
            if !isOn && pid >= 100 { release.wait() }
            self.note("\(pid) \(isOn)")
        })
        for pid in starts.keys { apps.turnOn(pid: pid, family: .electron) }
        logLock.withLock { log = [] }
        let started = Date()
        apps.restoreAll()
        XCTAssertLessThan(Date().timeIntervalSince(started), 1)
        XCTAssertEqual(logLock.withLock { log.sorted() }, ["7 false", "8 false"])
    }
}
