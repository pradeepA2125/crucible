import XCTest
@testable import ScreenCore

final class VisibleWindowsTests: XCTestCase {
    private let display = Rect(x: 0, y: 0, width: 1000, height: 800)
    private func window(_ pid: Int32, _ frame: Rect, name: String, title: String? = nil, layer: Int = 0) -> ScreenWindow {
        ScreenWindow(pid: pid, ownerName: name, title: title, frame: frame, layer: layer, alpha: 1)
    }

    func testHowMuchOfEachWindowShows() {
        let left = Rect(x: 0, y: 0, width: 500, height: 800), right = Rect(x: 500, y: 0, width: 500, height: 800)
        let shares = visibleShares([window(1, left, name: "Slack"), window(2, display, name: "Chrome"), window(3, right, name: "Notes"),
                                    window(4, Rect(x: 2000, y: 0, width: 100, height: 100), name: "Away")], displays: [display])
        XCTAssertEqual(shares, [1, 0.5, 0, 0])
    }

    func testCrucibleIsLeftOutAndARefusedAppHasNoTitle() {
        let ids: [Int32: String] = [2: "com.1password.1password", 3: "com.apple.Safari", 9: "io.crucible.desktop"]
        let list = RefusalList(ownPid: 9, ancestry: { [$0] })
        let seen = seenWindows([window(9, display, name: "Crucible", title: "God mode"), window(5, display, name: "Dock", layer: 20),
                                window(2, Rect(x: 0, y: 0, width: 500, height: 800), name: "1Password", title: "My bank"),
                                window(3, display, name: "Safari", title: "News")],
                               displays: [display], refusals: list, bundleId: { ids[$0] })
        XCTAssertEqual(seen, [SeenWindow(app: "1Password", title: nil, visible: 1, refused: true),
                              SeenWindow(app: "Safari", title: "News", visible: 0.5, refused: false)])
    }

    func testItsRequestAndAnswer() {
        XCTAssertEqual(decodeRequest(#"{"type":"view","id":"v"}"#), .view(id: "v"))
        let line = Response.view(id: "v", windows: [SeenWindow(app: "Safari", title: "News", visible: 0.5, refused: false)],
                                 pictures: [DisplayPicture(png: Data([1, 2]), size: PictureSize(width: 4, height: 3))], problem: nil).line()
        for part in [#""app":"Safari""#, #""visible":0.5"#, #""png":"AQI=""#] { XCTAssertTrue(line.contains(part), line) }
        XCTAssertFalse(line.contains("problem"))
    }
}
