import AppKit
import ApplicationServices
import ScreenCore

/// Wraps an AXUIElement as a RawElement. Children are read lazily, only when the walk asks.
struct AXElement: RawElement {
    let element: AXUIElement

    private func attribute(_ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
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
        return list.map { AXElement(element: $0) }
    }
}

enum Observer {
    static let messagingTimeoutSeconds: Float = 1
    static let walkBudgetSeconds: TimeInterval = 5
    static let permissionError = "Crucible needs the Accessibility permission. Open System Settings › Privacy & Security › Accessibility."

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

    static func appInfos(refusals: RefusalList) -> [AppInfo] {
        let frontPid = NSWorkspace.shared.frontmostApplication?.processIdentifier
        return regularApps().map {
            AppInfo(name: $0.localizedName ?? $0.bundleIdentifier ?? "Unknown", bundleId: $0.bundleIdentifier,
                    pid: $0.processIdentifier, frontmost: $0.processIdentifier == frontPid,
                    refused: refusals.reason(bundleId: $0.bundleIdentifier, pid: $0.processIdentifier) != nil)
        }
    }

    static func observe(id: String, app query: String?, maxElements: Int, refusals: RefusalList) -> Response {
        let target: NSRunningApplication?
        if let query {
            let lower = query.lowercased()
            target = regularApps().first { $0.bundleIdentifier?.lowercased() == lower }
                ?? regularApps().first { $0.localizedName?.lowercased() == lower }
        } else {
            target = NSWorkspace.shared.frontmostApplication
        }
        guard let target else {
            return .error(id: id, error: "\(query ?? "That app") isn't running.")
        }
        let name = target.localizedName ?? target.bundleIdentifier ?? "That app"
        if let reason = refusals.reason(bundleId: target.bundleIdentifier, pid: target.processIdentifier) {
            return .error(id: id, error: reason)
        }
        let application = AXUIElementCreateApplication(target.processIdentifier)
        // A hung app must not block the helper: bound each call and the whole walk.
        AXUIElementSetMessagingTimeout(application, messagingTimeoutSeconds)
        let windowRef = AXElement(element: application).windowElement()
        guard let window = windowRef else {
            return .error(id: id, error: "\(name) has no open window.")
        }
        let root = AXElement(element: window)
        let deadline = Date().addingTimeInterval(walkBudgetSeconds)
        let (records, truncated) = serialize(root: root, maxElements: maxElements, maxDepth: defaultMaxDepth,
                                             shouldStop: { Date() >= deadline })
        return .observation(
            id: id, app: AppRef(name: name, bundleId: target.bundleIdentifier, pid: target.processIdentifier),
            window: WindowInfo(title: root.label, frame: root.frame), elements: records, truncated: truncated)
    }
}

extension AXElement {
    /// The app's focused window, else its first window.
    func windowElement() -> AXUIElement? {
        func copy(_ name: String) -> CFTypeRef? {
            var value: CFTypeRef?
            return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
        }
        if let focused = copy(kAXFocusedWindowAttribute), CFGetTypeID(focused) == AXUIElementGetTypeID() {
            return (focused as! AXUIElement)
        }
        if let windows = copy(kAXWindowsAttribute) as? [AXUIElement], let first = windows.first { return first }
        return nil
    }
}
