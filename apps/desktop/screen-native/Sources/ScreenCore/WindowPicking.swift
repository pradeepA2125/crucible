import Foundation

public let windowListUnavailable = "Crucible couldn't check what is on screen."

/// Whether windows at this level are an app's own: the ordinary ones, and dialogs such as Freeform's
/// welcome, which macOS lifts to the level for modal panels (8) while their app is active.
public func isAppLevel(_ layer: Int) -> Bool { layer == 0 || layer == 8 }

extension ScreenWindow {
    /// An app's normal window, as opposed to menus, panels, the desktop and system overlays.
    /// Some apps keep an invisible one-point window at this level.
    var isOrdinary: Bool { isAppLevel(layer) && alpha > 0 && frame.width > 1 && frame.height > 1 }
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
    guard let window = shown.last, window.layer <= 0 || isAppLevel(window.layer), window.pid == observed.pid else { return covered }
    return nil
}

private let notificationCenterId = "com.apple.notificationcenterui"

/// `pointRefusal`, and also why a click or the wheel would reach something floating over the app: a
/// notification, or another app's small window that stays on top. Windows that let clicks through
/// can't be told from the list, so one filling a display is taken for one of those.
public func pointerRefusal(at rect: Rect, windows: [ScreenWindow]?, displays: [Rect], observed: AppRef, refusals: RefusalList,
                           bundleId: (Int32) -> String?, excluding helperPid: Int32,
                           processShown: (Double, Double) -> Int32? = { _, _ in nil }) -> String? {
    if let reason = pointRefusal(at: rect, windows: windows, observed: observed, refusals: refusals,
                                 bundleId: bundleId, excluding: helperPid) { return reason }
    let isCovered = windowsShown(atCentreOf: rect, frontToBack: windows ?? [], excluding: helperPid).contains { window in
        // The Window Server's own are the menu bar and the mouse cursor itself.
        if window.layer <= 0 || isAppLevel(window.layer) || window.pid == observed.pid || window.ownerName == "Window Server" { return false }
        // Its window is as large as the display while one notification shows, so what matters is
        // whether that is at this very spot. Unknown counts as covered.
        if bundleId(window.pid) == notificationCenterId {
            let shown = processShown(rect.x + rect.width / 2, rect.y + rect.height / 2)
            return shown == nil || shown == window.pid
        }
        return !displays.contains { visiblePart(of: $0, within: [window.frame]) == $0 }
    }
    return isCovered ? "Something floats over that spot in \(observed.name), so nothing was done there." : nil
}
