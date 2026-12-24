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
        if window.layer <= 0 || isAppLevel(window.layer) { break }
    }
    return shown
}

/// What shows of `rect` inside all of `containers`, or nil when nothing does.
public func visiblePart(of rect: Rect, within containers: [Rect]) -> Rect? {
    var left = rect.x, top = rect.y, right = rect.x + rect.width, bottom = rect.y + rect.height
    for container in containers {
        left = max(left, container.x)
        top = max(top, container.y)
        right = min(right, container.x + container.width)
        bottom = min(bottom, container.y + container.height)
    }
    guard [left, top, right, bottom].allSatisfy(\.isFinite), right > left, bottom > top else { return nil }
    return Rect(x: left, y: top, width: right - left, height: bottom - top)
}

/// Wheel movement in points; negative moves on through the content.
public struct ScrollDelta: Equatable {
    public var vertical: Int32, horizontal: Int32
    public init(vertical: Int32, horizontal: Int32) { self.vertical = vertical; self.horizontal = horizontal }
}

/// Most of what shows, so that a line or two stays in view.
public func scrollDelta(_ direction: ScrollDirection, over visible: Rect) -> ScrollDelta {
    func step(_ length: Double) -> Int32 { Int32(min(max(length * 0.8, 40), 2000)) }
    switch direction {
    case .up: return ScrollDelta(vertical: step(visible.height), horizontal: 0)
    case .down: return ScrollDelta(vertical: -step(visible.height), horizontal: 0)
    case .left: return ScrollDelta(vertical: 0, horizontal: step(visible.width))
    case .right: return ScrollDelta(vertical: 0, horizontal: -step(visible.width))
    }
}
