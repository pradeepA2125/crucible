import AppKit
import ApplicationServices
import ScreenCore

/// Wraps an AXUIElement as a RawElement. Children are read lazily, only when the walk asks.
struct AXElement: RawElement {
    let element: AXUIElement
    let budget: ReadBudget

    /// Nil when the element doesn't have it, and for every read once the budget is spent. That also
    /// means a value is never read after the read that says whether the field is secure went unanswered.
    private func attribute(_ name: String) -> CFTypeRef? {
        if budget.isSpent { return nil }
        var value: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(element, name as CFString, &value)
        if status == .cannotComplete { budget.appStoppedAnswering() }
        return status == .success ? value : nil
    }
    private func string(_ name: String) -> String? {
        guard let value = attribute(name) else { return nil }
        if let text = value as? String { return text.isEmpty ? nil : text }
        if let number = value as? NSNumber { return number.stringValue }
        return nil
    }

    var role: String { string(kAXRoleAttribute) ?? "AXUnknown" }
    var subrole: String? { string(kAXSubroleAttribute) }
    var label: String? { string(kAXTitleAttribute) ?? string(kAXDescriptionAttribute) }
    var value: String? {
        // Never read the value of a secure field, not even to discard it.
        if subrole == secureSubrole { return nil }
        return string(kAXValueAttribute)
    }
    var enabled: Bool { (attribute(kAXEnabledAttribute) as? Bool) ?? true }
    var frame: Rect {
        var point = CGPoint.zero, size = CGSize.zero
        if let p = attribute(kAXPositionAttribute), CFGetTypeID(p) == AXValueGetTypeID() {
            AXValueGetValue(p as! AXValue, .cgPoint, &point)
        }
        if let s = attribute(kAXSizeAttribute), CFGetTypeID(s) == AXValueGetTypeID() {
            AXValueGetValue(s as! AXValue, .cgSize, &size)
        }
        return Rect(x: point.x, y: point.y, width: size.width, height: size.height)
    }
    var children: [RawElement] {
        guard let list = attribute(kAXChildrenAttribute) as? [AXUIElement] else { return [] }
        return list.map { AXElement(element: $0, budget: budget) }
    }
    /// An app's focused window, else its first window.
    var window: AXElement? {
        if let focused = attribute(kAXFocusedWindowAttribute), CFGetTypeID(focused) == AXUIElementGetTypeID() {
            return AXElement(element: focused as! AXUIElement, budget: budget)
        }
        return (attribute(kAXWindowsAttribute) as? [AXUIElement])?.first.map { AXElement(element: $0, budget: budget) }
    }
}

enum Observer {
    static let messagingTimeoutSeconds: Float = 1
    static let observeBudgetSeconds: TimeInterval = 5
    static let permissionError = "Crucible needs the Accessibility permission. Open System Settings › Privacy & Security › Accessibility."

    /// Without this a hung app would block each read for the system's own, longer limit. Set on the
    /// system-wide element it holds for the whole process; on any other, for that object only.
    static func limitReadTime() {
        let status = AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), messagingTimeoutSeconds)
        if status != .success {
            FileHandle.standardError.write(Data("could not set the Accessibility time limit: \(status.rawValue)\n".utf8))
        }
    }

    static func parentPid(_ pid: Int32) -> Int32 {
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        guard sysctl(&mib, 4, &info, &size, nil, 0) == 0, size > 0 else { return 0 }
        return info.kp_eproc.e_ppid
    }

    static func ancestry(_ pid: Int32) -> [Int32] {
        var chain: [Int32] = []
        var current = pid
        while current > 1 && chain.count < 64 {
            chain.append(current)
            current = parentPid(current)
        }
        return chain
    }

    static func regularApps() -> [NSRunningApplication] {
        NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
    }

    static func bundleId(_ pid: Int32) -> String? {
        NSRunningApplication(processIdentifier: pid)?.bundleIdentifier
    }

    private static func appRef(_ app: NSRunningApplication) -> AppRef {
        AppRef(name: app.localizedName ?? app.bundleIdentifier ?? "Unknown", bundleId: app.bundleIdentifier, pid: app.processIdentifier)
    }

    static func apps(id: String, refusals: RefusalList) -> Response {
        guard let windows = WindowList.onScreen() else { return .error(id: id, error: windowListUnavailable) }
        let infos = regularApps().map(appRef).map {
            AppInfo(name: $0.name, bundleId: $0.bundleId, pid: $0.pid, frontmost: false,
                    refused: refusals.reason(bundleId: $0.bundleId, pid: $0.pid) != nil)
        }
        return .apps(id: id, apps: appsFrontToBack(infos, windows: windows, refusals: refusals))
    }

    static func observe(id: String, app query: String?, maxElements: Int, refusals: RefusalList) -> Response {
        let target: AppRef
        var ownerName: String?
        if let query {
            let lower = query.lowercased()
            guard let app = regularApps().first(where: { $0.bundleIdentifier?.lowercased() == lower })
                ?? regularApps().first(where: { $0.localizedName?.lowercased() == lower }) else {
                return .error(id: id, error: "\(query) isn't running.")
            }
            target = appRef(app)
        } else {
            // Not NSWorkspace's frontmost app: while the user types to god mode that is Crucible.
            guard let windows = WindowList.onScreen() else { return .error(id: id, error: windowListUnavailable) }
            guard let window = frontWindow(in: windows, refusals: refusals) else {
                return .error(id: id, error: "No app window is open.")
            }
            ownerName = window.ownerName
            target = NSRunningApplication(processIdentifier: window.pid).map(appRef)
                ?? AppRef(name: window.ownerName ?? "That app", bundleId: nil, pid: window.pid)
        }
        if let reason = refusals.reason(bundleId: target.bundleId, pid: target.pid, ownerName: ownerName) {
            return .error(id: id, error: reason)
        }
        let budget = ReadBudget(seconds: observeBudgetSeconds)
        let root = AXElement(element: AXUIElementCreateApplication(target.pid), budget: budget).window
        let info = root.map { WindowInfo(title: $0.label, frame: $0.frame) }
        // Checked first: a window that could not be asked for is not a missing window.
        if budget.isSpent { return .error(id: id, error: "\(target.name) isn't responding.") }
        guard let root, let info else { return .error(id: id, error: "\(target.name) has no open window.") }
        let (records, truncated) = serialize(root: root, maxElements: maxElements, maxDepth: defaultMaxDepth,
                                             shouldStop: { budget.isSpent })
        return .observation(id: id, app: target, window: info, elements: records, truncated: truncated)
    }
}
