import Foundation

public let windowListUnavailable = "Crucible couldn't check what is on screen."

extension ScreenWindow {
    /// An app's normal window, as opposed to menus, panels, the desktop and system overlays.
    /// Some apps keep an invisible one-point window at this level.
    var isOrdinary: Bool { layer == 0 && alpha > 0 && frame.width > 1 && frame.height > 1 }
}

/// The front-most ordinary window outside Crucible's own process tree. A window of an app on the
/// refusal list is returned like any other: the caller refuses, and must not try the next app.
public func frontWindow(in frontToBack: [ScreenWindow], refusals: RefusalList) -> ScreenWindow? {
    frontToBack.first { $0.isOrdinary && !refusals.isOwnProcess($0.pid) }
}

/// Apps in front-to-back order of their windows, then the ones without a window. The first with a
/// window outside Crucible's tree is marked as in front.
public func appsFrontToBack(_ apps: [AppInfo], windows: [ScreenWindow], refusals: RefusalList) -> [AppInfo] {
    var remaining = apps
    var ordered: [AppInfo] = []
    for window in windows where window.isOrdinary {
        guard let index = remaining.firstIndex(where: { $0.pid == window.pid }) else { continue }
        ordered.append(remaining.remove(at: index))
    }
    if let front = ordered.firstIndex(where: { !refusals.isOwnProcess($0.pid) }) { ordered[front].frontmost = true }
    return ordered + remaining
}

/// Why nothing may be drawn at the centre of `rect`, or nil. What shows there must be the app that
/// was last observed, whose frames `rect` comes from. `windows` is nil when it couldn't be read.
public func pointRefusal(at rect: Rect, windows: [ScreenWindow]?, observed: AppRef?, refusals: RefusalList,
                         bundleId: (Int32) -> String?, excluding helperPid: Int32) -> String? {
    guard let observed else { return "Look at the app first." }
    guard let windows else { return windowListUnavailable }
    let covered = "\(observed.name) is behind another window. Bring it to the front."
    let shown = windowsShown(atCentreOf: rect, frontToBack: windows, excluding: helperPid)
    for window in shown {
        let id = bundleId(window.pid)
        // Crucible is where the user is typing, so it often covers the app; that is no refusal.
        if refusals.isCrucible(bundleId: id, pid: window.pid) { return covered }
        if let reason = refusals.reason(bundleId: id, pid: window.pid, ownerName: window.ownerName) { return reason }
    }
    guard let window = shown.last, window.layer <= 0, window.pid == observed.pid else { return covered }
    return nil
}
