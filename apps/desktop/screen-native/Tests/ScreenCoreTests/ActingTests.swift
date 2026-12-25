import XCTest
@testable import ScreenCore

final class ActingTests: XCTestCase {
    func testTextIsCutIntoChunksOfAtMostTwentyUnits() {
        let text = String(repeating: "a", count: 45)
        XCTAssertEqual(typingSteps(text), [.text(String(repeating: "a", count: 20)), .text(String(repeating: "a", count: 20)),
                                           .text("aaaaa")])
        XCTAssertEqual(typingSteps(""), [])
    }

    func testACharacterIsNeverSplit() {
        // 19 units and then a family of 11: it moves to the next chunk whole.
        let family = "👨‍👩‍👧‍👦"
        XCTAssertEqual(typingSteps(String(repeating: "a", count: 19) + family),
                       [.text(String(repeating: "a", count: 19)), .text(family)])
    }

    func testAnOverlongCharacterIsCutBetweenItsScalars() {
        let stacked = "e" + String(repeating: "\u{301}", count: 50)
        let steps = typingSteps(stacked)
        let texts = steps.compactMap { step -> String? in if case let .text(text) = step { return text } else { return nil } }
        XCTAssertTrue(texts.allSatisfy { $0.utf16.count <= 20 })
        XCTAssertEqual(texts.flatMap { Array($0.utf16) }, Array(stacked.utf16))
    }

    func testLineBreaksAreTheirOwnSteps() {
        XCTAssertEqual(typingSteps("a\n\nb\n"), [.text("a"), .lineBreak, .lineBreak, .text("b"), .lineBreak])
    }

    func testTheReasonForNotTyping() {
        XCTAssertNil(typingRefusal("hi", role: "AXTextField", secure: false))
        XCTAssertEqual(typingRefusal("hi", role: "AXTextField", secure: true)?.reason, .refused)
        XCTAssertEqual(typingRefusal("hi", role: "AXButton", secure: false)?.reason, .notPossible)
        XCTAssertEqual(typingRefusal("hi\n", role: "AXTextField", secure: false)?.reason, .notPossible)
    }

    func testVisiblePart() {
        let window = Rect(x: 100, y: 100, width: 400, height: 300)
        XCTAssertEqual(visiblePart(of: Rect(x: 120, y: 350, width: 50, height: 1000), within: [window]),
                       Rect(x: 120, y: 350, width: 50, height: 50))
        XCTAssertNil(visiblePart(of: Rect(x: 120, y: 400, width: 50, height: 20), within: [window]))
        XCTAssertNil(visiblePart(of: Rect(x: 120, y: 120, width: 0, height: 20), within: [window]))
        XCTAssertNil(visiblePart(of: Rect(x: .nan, y: 120, width: 10, height: 20), within: [window]))
        XCTAssertEqual(visiblePart(of: window, within: [window, Rect(x: 0, y: 0, width: 150, height: 150)]),
                       Rect(x: 100, y: 100, width: 50, height: 50))
    }

    func testScrollMovesMostOfWhatShows() {
        let area = Rect(x: 0, y: 0, width: 200, height: 500)
        XCTAssertEqual(scrollDelta(.down, over: area), ScrollDelta(vertical: -400, horizontal: 0))
        XCTAssertEqual(scrollDelta(.up, over: area), ScrollDelta(vertical: 400, horizontal: 0))
        XCTAssertEqual(scrollDelta(.right, over: area), ScrollDelta(vertical: 0, horizontal: -160))
        XCTAssertEqual(scrollDelta(.left, over: area), ScrollDelta(vertical: 0, horizontal: 160))
        // A single line still moves by something.
        XCTAssertEqual(scrollDelta(.down, over: Rect(x: 0, y: 0, width: 200, height: 10)).vertical, -40)
    }

    func testFindingAnInstalledApp() {
        let apps = [InstalledApp(name: "Notes", bundleId: "com.apple.Notes", path: "/System/Applications/Notes.app"),
                    InstalledApp(name: "Notes Plus", bundleId: "x.notes", path: "/Applications/Notes Plus.app"),
                    InstalledApp(name: "Broken", bundleId: nil, path: "/Applications/Broken.app")]
        XCTAssertEqual(installedApp("notes", in: apps)?.path, "/System/Applications/Notes.app")
        XCTAssertEqual(installedApp("X.NOTES", in: apps)?.name, "Notes Plus")
        XCTAssertEqual(installedApp(" Notes.app ", in: apps)?.name, "Notes")
        XCTAssertNil(installedApp("Note", in: apps))
        // Without a bundle id it couldn't be checked against the list of apps to stay out of.
        XCTAssertNil(installedApp("Broken", in: apps))
    }

    func testARunningCopyOfCrucibleCannotBeOpened() {
        // The development app runs in Electron's own bundle, whose id says nothing.
        let refusals = RefusalList(ownPid: 100, ancestry: { [$0] })
        XCTAssertEqual(openingRefusal(bundleId: "com.github.Electron", runningPids: [7, 100], refusals: refusals)?.reason, .refused)
        XCTAssertNil(openingRefusal(bundleId: "com.apple.mail", runningPids: [7], refusals: refusals))
        XCTAssertNil(openingRefusal(bundleId: "com.apple.mail", runningPids: [], refusals: refusals))
    }

    func testAWindowFillsWhatMenuBarAndDockLeave() {
        // Main display 1000 high, 30 for the menu bar at its top and 70 for the Dock at its bottom.
        let visible = Rect(x: 0, y: 70, width: 1600, height: 900)
        XCTAssertEqual(windowFrame(.fill, visible: visible, mainHeight: 1000), Rect(x: 0, y: 30, width: 1600, height: 900))
        XCTAssertEqual(windowFrame(.left, visible: visible, mainHeight: 1000), Rect(x: 0, y: 30, width: 800, height: 900))
        XCTAssertEqual(windowFrame(.right, visible: visible, mainHeight: 1000), Rect(x: 800, y: 30, width: 800, height: 900))
        XCTAssertEqual(windowButtonName("AXFullScreenButton"), "full screen")
        XCTAssertNil(windowButtonName("AXSwitch"))
    }

    func testOnlyAFieldIsTriedThoughItSaysItIsOff() {
        XCTAssertTrue(isUsable(role: "AXTextArea", enabled: false))
        XCTAssertFalse(isUsable(role: "AXButton", enabled: false))
        XCTAssertTrue(isUsable(role: "AXButton", enabled: true))
    }

    func testAnEditorWithOnlyALineBreakIsBlank() {
        for blank in ["", "\n", "\u{200B}", "\u{FEFF}\n"] { XCTAssertTrue(isBlankField(blank)) }
        for text in ["a", " ", "\n\nHi"] { XCTAssertFalse(isBlankField(text)) }
        XCTAssertFalse(isBlankField(nil))
    }
}
