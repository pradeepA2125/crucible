import XCTest
@testable import ScreenCore

final class GeometryTests: XCTestCase {
    private let target = Rect(x: 100, y: 100, width: 50, height: 20)
    private let full = Rect(x: 0, y: 0, width: 2000, height: 1300)

    private func window(_ pid: Int32, _ frame: Rect, layer: Int = 0, alpha: Double = 1) -> ScreenWindow {
        ScreenWindow(pid: pid, frame: frame, layer: layer, alpha: alpha)
    }

    func testFlipsYAgainstPrimaryScreen() {
        XCTAssertEqual(appKitRect(fromAX: Rect(x: 10, y: 20, width: 100, height: 50), primaryScreenHeight: 1000),
                       Rect(x: 10, y: 930, width: 100, height: 50))
    }

    func testFrontAppWindowHidesTheOnesBehindIt() {
        let windows = [window(1, full), window(2, full)]
        XCTAssertEqual(windowsShown(atCentreOf: target, frontToBack: windows, excluding: 99).map(\.pid), [1])
    }

    func testReadsPastSystemOverlaysToTheAppWindow() {
        // The Dock keeps a transparent full-screen window above every app.
        let windows = [window(5, full, layer: 20), window(2, full), window(3, full)]
        XCTAssertEqual(windowsShown(atCentreOf: target, frontToBack: windows, excluding: 99).map(\.pid), [5, 2])
    }

    func testIgnoresOwnInvisibleAndElsewhereWindows() {
        let windows = [
            window(99, full, layer: 1000),
            window(4, full, alpha: 0),
            window(6, Rect(x: 500, y: 500, width: 100, height: 100)),
            window(2, full),
        ]
        XCTAssertEqual(windowsShown(atCentreOf: target, frontToBack: windows, excluding: 99).map(\.pid), [2])
    }

    func testUsesTheCentreOfTheRect() {
        // Overlaps the rect's corner but not its centre.
        let windows = [window(1, Rect(x: 0, y: 0, width: 110, height: 105))]
        XCTAssertEqual(windowsShown(atCentreOf: target, frontToBack: windows, excluding: 99).map(\.pid), [])
    }
}
