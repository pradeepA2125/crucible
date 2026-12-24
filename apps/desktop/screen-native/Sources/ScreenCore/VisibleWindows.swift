import Foundation

/// A window as the user may see it. `visible` is the share that no other window covers, 0 to 1.
public struct SeenWindow: Codable, Equatable {
    public var app: String, title: String?, visible: Double, refused: Bool
    public init(app: String, title: String?, visible: Double, refused: Bool) {
        self.app = app; self.title = title; self.visible = visible; self.refused = refused
    }
}

private let samplesPerSide = 16

/// For each ordinary window, front to back, how much of it shows on the displays. Only ordinary
/// windows count as covering: the system keeps transparent ones over the whole screen above them.
public func visibleShares(_ windows: [ScreenWindow], displays: [Rect]) -> [Double] {
    windows.indices.map { index in
        let frame = windows[index].frame
        var shown = 0
        for row in 0..<samplesPerSide {
            for column in 0..<samplesPerSide {
                let x = frame.x + frame.width * (Double(column) + 0.5) / Double(samplesPerSide)
                let y = frame.y + frame.height * (Double(row) + 0.5) / Double(samplesPerSide)
                let isOnADisplay = displays.contains { holds($0, x, y) }
                if isOnADisplay && !windows[..<index].contains(where: { holds($0.frame, x, y) }) { shown += 1 }
            }
        }
        return Double(shown) / Double(samplesPerSide * samplesPerSide)
    }
}

private func holds(_ rect: Rect, _ x: Double, _ y: Double) -> Bool {
    x >= rect.x && x < rect.x + rect.width && y >= rect.y && y < rect.y + rect.height
}

/// The ordinary windows, front to back, apart from Crucible's own. A refused app is named without
/// the title of its window.
public func seenWindows(_ windows: [ScreenWindow], displays: [Rect], refusals: RefusalList, bundleId: (Int32) -> String?) -> [SeenWindow] {
    let ordinary = windows.filter { $0.isOrdinary && !refusals.isCrucible(bundleId: bundleId($0.pid), pid: $0.pid) }
    return zip(ordinary, visibleShares(ordinary, displays: displays)).map { window, visible in
        let isRefused = refusals.reason(bundleId: bundleId(window.pid), pid: window.pid, ownerName: window.ownerName) != nil
        return SeenWindow(app: window.ownerName ?? "An app", title: isRefused ? nil : window.title.flatMap { $0.isEmpty ? nil : $0 },
                          visible: (visible * 100).rounded() / 100, refused: isRefused)
    }
}
