import Foundation

/// Accessibility coordinates start at the primary screen's top-left; AppKit's at its bottom-left.
public func appKitRect(fromAX rect: Rect, primaryScreenHeight: Double) -> Rect {
    Rect(x: rect.x, y: primaryScreenHeight - rect.y - rect.height, width: rect.width, height: rect.height)
}

/// One on-screen window, its frame in Accessibility coordinates.
public struct ScreenWindow: Equatable {
    /// `title` is what Accessibility says, and is filled only for the front window before acting.
    public var pid: Int32, ownerName: String?, title: String?, frame: Rect, layer: Int, alpha: Double
    public init(pid: Int32, ownerName: String? = nil, title: String? = nil, frame: Rect, layer: Int, alpha: Double) {
        self.pid = pid; self.ownerName = ownerName; self.title = title; self.frame = frame; self.layer = layer; self.alpha = alpha
    }
}

/// The windows that may be what shows at the centre of `rect`, front to back.
/// The walk ends at the first ordinary app window (layer 0 or below). Windows above that layer
/// do not end it: the system keeps transparent full-screen ones there (the Dock's, for one),
/// which would otherwise hide every app from the lookup.
public func windowsShown(atCentreOf rect: Rect, frontToBack windows: [ScreenWindow], excluding ownPid: Int32) -> [ScreenWindow] {
    let x = rect.x + rect.width / 2, y = rect.y + rect.height / 2
    var shown: [ScreenWindow] = []
    for window in windows where window.pid != ownPid && window.alpha > 0 {
        let frame = window.frame
        guard x >= frame.x, x < frame.x + frame.width, y >= frame.y, y < frame.y + frame.height else { continue }
        shown.append(window)
        if window.layer <= 0 { break }
    }
    return shown
}
