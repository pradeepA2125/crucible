import XCTest
@testable import ScreenCore

final class ActionGuardTests: XCTestCase {
    private let refusals = RefusalList(ownPid: 100, ancestry: { [$0] })
    private let frame = Rect(x: 10, y: 20, width: 800, height: 600)
    private let press = ScreenAction.press(element: "e1")

    private var target: ActionTarget { ActionTarget(pid: 7, windowTitle: "Inbox", windowFrame: frame, observation: 7) }

    private func window(pid: Int32 = 7, title: String? = "Inbox", frame: Rect? = nil) -> ScreenWindow {
        ScreenWindow(pid: pid, title: title, frame: frame ?? self.frame, layer: 0, alpha: 1)
    }

    private func refusal(_ action: ScreenAction, target: ActionTarget?, front: ScreenWindow?, latest: Int = 7,
                         secure: Bool = false, halted: Bool = false, bundleId: String? = "com.apple.mail") -> ActionRefusal? {
        actionRefusal(action, target: target, latestObservation: latest, front: front, isSecureInputOn: secure,
                      isHalted: halted, refusals: refusals, bundleId: bundleId)
    }

    func testTheSameWindowIsAllowed() {
        XCTAssertNil(refusal(press, target: target, front: window()))
        // A resize is allowed: a click reads the element's place again right before it.
        XCTAssertNil(refusal(press, target: target, front: window(frame: Rect(x: 10, y: 20, width: 700, height: 500))))
        let untitled = ActionTarget(pid: 7, windowTitle: nil, windowFrame: frame, observation: 7)
        XCTAssertNil(refusal(press, target: untitled, front: window(title: nil)))
    }

    func testADifferentFrontWindowRefuses() {
        let changed = [
            window(pid: 8), window(title: "Drafts"), window(title: nil),
            window(frame: Rect(x: 11, y: 20, width: 800, height: 600)),
            window(frame: Rect(x: 10, y: 21, width: 800, height: 600)),
        ]
        for front in changed { XCTAssertEqual(refusal(press, target: target, front: front)?.reason, .windowChanged) }
        XCTAssertEqual(refusal(press, target: target, front: nil)?.reason, .windowChanged)
        let untitled = ActionTarget(pid: 7, windowTitle: nil, windowFrame: frame, observation: 7)
        XCTAssertEqual(refusal(press, target: untitled, front: window())?.reason, .windowChanged)
    }

    func testAnOldObservationRefuses() {
        let old = ActionTarget(pid: 7, windowTitle: "Inbox", windowFrame: frame, observation: 6)
        XCTAssertEqual(refusal(press, target: old, front: window(), latest: 7)?.reason, .windowChanged)
    }

    func testNothingIsDoneWithoutALook() {
        let actions: [ScreenAction] = [
            press, .type(element: "e1", text: "a", replace: false), .key(KeyChord.parse("return")!),
            .scroll(element: "e1", direction: .down),
        ]
        for action in actions {
            XCTAssertEqual(refusal(action, target: nil, front: window())?.reason, .gone)
        }
    }

    func testHaltedRefusesEverything() {
        XCTAssertEqual(refusal(press, target: target, front: window(), halted: true)?.reason, .paused)
        XCTAssertEqual(refusal(.open(app: "Mail"), target: nil, front: nil, halted: true)?.reason, .paused)
        // Halted is reported even when other rules would refuse too.
        XCTAssertEqual(refusal(press, target: nil, front: nil, secure: true, halted: true)?.reason, .paused)
    }

    func testSecureInputRefusesEverything() {
        XCTAssertEqual(refusal(press, target: target, front: window(), secure: true)?.reason, .secureInput)
        XCTAssertEqual(refusal(.open(app: "Mail"), target: nil, front: nil, secure: true)?.reason, .secureInput)
    }

    func testTerminalIsReadableButNotActedOn() {
        for id in ["com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable", "com.mitchellh.ghostty",
                   "net.kovidgoyal.kitty", "org.alacritty", "com.github.wez.wezterm", "com.microsoft.VSCode",
                   "com.microsoft.VSCodeInsiders", "com.todesktop.230313mzl4w4u92", "com.exafunction.windsurf",
                   "dev.zed.Zed", "com.sublimetext.3", "com.sublimetext.4", "com.apple.dt.Xcode",
                   "com.jetbrains.pycharm", "COM.JETBRAINS.intellij", "com.apple.ScriptEditor2",
                   "com.apple.Automator", "com.apple.systempreferences", "com.google.android.studio",
                   "com.ibm.software.bob"] {
            XCTAssertNil(refusals.reason(bundleId: id, pid: 7), id)
            XCTAssertNotNil(refusals.actingReason(bundleId: id, pid: 7), id)
            XCTAssertEqual(refusal(press, target: target, front: window(), bundleId: id)?.reason, .refused, id)
        }
        XCTAssertNil(refusals.actingReason(bundleId: "com.apple.mail", pid: 7))
    }

    func testPhaseOneRefusalsStillHoldForActing() {
        XCTAssertNotNil(refusals.actingReason(bundleId: "com.apple.keychainaccess", pid: 7))
        XCTAssertNotNil(refusals.actingReason(bundleId: nil, pid: 100))
        XCTAssertNotNil(refusals.actingReason(bundleId: nil, pid: 7, ownerName: "SecurityAgent"))
        XCTAssertEqual(refusal(press, target: target, front: window(), bundleId: "com.apple.Passwords")?.reason, .refused)
    }

    func testAnAppThatCannotBeToldIsNotActedOn() {
        XCTAssertEqual(refusal(press, target: target, front: window(), bundleId: nil)?.reason, .refused)
        XCTAssertEqual(refusal(.open(app: "Mystery"), target: nil, front: nil, bundleId: nil)?.reason, .notPossible)
    }

    func testOpeningARefusedAppIsRefused() {
        XCTAssertEqual(refusal(.open(app: "Keychain Access"), target: nil, front: nil, bundleId: "com.apple.keychainaccess")?.reason, .refused)
        // Only read, never acted in: opening it is what lets it be read.
        XCTAssertNil(refusal(.open(app: "System Settings"), target: nil, front: nil, bundleId: "com.apple.systempreferences"))
        XCTAssertEqual(refusal(.open(app: "Crucible"), target: nil, front: nil, bundleId: "io.crucible.desktop")?.reason, .refused)
    }

    func testOpeningNeedsNoLookEvenWhileCrucibleIsInFront() {
        XCTAssertNil(refusal(.open(app: "Mail"), target: nil, front: window(pid: 100)))
        let own = ActionTarget(pid: 100, windowTitle: "Crucible", windowFrame: frame, observation: 7)
        XCTAssertNil(refusal(.open(app: "Mail"), target: own, front: nil))
    }
}
