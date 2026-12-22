import XCTest
@testable import ScreenCore

final class RefusalsTests: XCTestCase {
    func testRefusesPasswordManagersAndOwnTree() {
        let list = RefusalList(ownPid: 100, ancestry: { $0 == 555 ? [555, 100, 1] : [$0, 1] })
        XCTAssertNotNil(list.reason(bundleId: "com.1password.1password", pid: 7))
        XCTAssertNotNil(list.reason(bundleId: "com.github.Electron", pid: 555))
        XCTAssertNil(list.reason(bundleId: "com.apple.iCal", pid: 8))
    }

    func testRefusesCrucibleAndSystemPrompts() {
        let list = RefusalList(ownPid: 100, ancestry: { [$0, 1] })
        for id in ["io.crucible.desktop", "io.crucible.desktop.preview", "io.crucible.desktop.helper",
                   "io.crucible.desktop.helper.Renderer", "com.apple.keychainaccess", "com.agilebits.onepassword7",
                   "com.bitwarden.desktop", "com.apple.Passwords", "com.apple.SecurityAgent", "com.apple.coreautha",
                   "com.apple.LocalAuthentication.UIAgent",
                   "com.apple.coreservices.uiagent", "com.apple.UserNotificationCenter"] {
            XCTAssertNotNil(list.reason(bundleId: id, pid: 9), id)
        }
    }

    func testRefusesOtherPasswordManagers() {
        let list = RefusalList(ownPid: 100, ancestry: { [$0, 1] })
        for id in ["com.dashlane.dashlanephonefinal", "com.lastpass.LastPass", "com.lastpass.lastpassmacdesktop",
                   "com.nordsec.nordpass", "com.keepersecurity.passwordmanager", "com.callpod.keepermac.lite",
                   "me.proton.pass.electron", "in.sinew.Enpass-Desktop", "com.SiberSystems.RoboForm", "com.sibersystems.RoboForm",
                   "com.sibersystems.RoboFormMac", "org.keepassxc.keepassxc", "com.markmcguill.strongbox",
                   "com.markmcguill.strongbox.pro", "com.markmcguill.strongbox.mac", "com.markmcguill.strongbox.mac.pro",
                   "com.markmcguill.strongbox.graphene", "com.keepassium.ios", "com.keepassium.ios.pro",
                   "com.hicknhacksoftware.MacPass", "net.antelle.keeweb", "pw.buttercup.desktop", "app.padloc",
                   "design.codeux.authpass", "com.outercorner.Secrets", "app.elpass.macos"] {
            XCTAssertNotNil(list.reason(bundleId: id, pid: 9), id)
        }
    }

    func testSystemPromptsWithoutABundleIdAreRecognisedByTheirWindowOwnerName() {
        let list = RefusalList(ownPid: 100, ancestry: { [$0, 1] })
        for name in ["SecurityAgent", "coreautha", "CoreServicesUIAgent", "UserNotificationCenter", "securityagent"] {
            XCTAssertNotNil(list.reason(bundleId: nil, pid: 9, ownerName: name), name)
        }
        // The Window Server has no bundle id either and owns the menu bar, over every app.
        XCTAssertNil(list.reason(bundleId: nil, pid: 9, ownerName: "Window Server"))
        XCTAssertNil(list.reason(bundleId: nil, pid: 9))
    }
}
