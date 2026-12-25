import AppKit
import ApplicationServices
import ScreenCore

/// Wraps an AXUIElement as a RawElement. Children are read lazily, only when the walk asks.
struct AXElement: RawElement {
    let element: AXUIElement
    let budget: ReadBudget
    /// For a walk: what was read in one call. Nil where each read must be a new one.
    private let known: Snapshot?

    init(element: AXUIElement, budget: ReadBudget, isForWalk: Bool = false) {
        self.element = element
        self.budget = budget
        known = isForWalk ? Snapshot() : nil
    }

    /// Asking an app for ten things costs nearly as much as ten times asking for one. The value isn't
    /// among them: whether it may be read is only known from the subrole.
    private final class Snapshot {
        static let names = [kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
                            kAXEnabledAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXChildrenAttribute]
        var values: [String: CFTypeRef]?

        func read(_ element: AXUIElement) -> AXError {
            var found: CFArray?
            let status = AXUIElementCopyMultipleAttributeValues(element, Snapshot.names as CFArray, AXCopyMultipleAttributeOptions(), &found)
            guard status == .success, let list = found as? [CFTypeRef], list.count == Snapshot.names.count else { return status }
            values = Dictionary(uniqueKeysWithValues: zip(Snapshot.names, list).filter { _, value in
                // What the element doesn't have comes as an error in its place.
                !(CFGetTypeID(value) == AXValueGetTypeID() && AXValueGetType(value as! AXValue) == .axError) && CFGetTypeID(value) != CFNullGetTypeID()
            })
            return status
        }
    }

    /// Nil when the element doesn't have it, and for every read once the budget is spent. That also
    /// means a value is never read after the read that says whether the field is secure went unanswered.
    private func attribute(_ name: String) -> CFTypeRef? {
        if budget.isSpent { return nil }
        if let known, Snapshot.names.contains(name) {
            if known.values == nil, known.read(element) == .cannotComplete { budget.appStoppedAnswering(); return nil }
            if let values = known.values { return values[name] }
        }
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
    var label: String? {
        string(kAXTitleAttribute) ?? string(kAXDescriptionAttribute) ?? subrole.flatMap(windowButtonName)
    }
    var value: String? {
        // Never read the value of a secure field, not even to discard it.
        if subrole == secureSubrole { return nil }
        return string(kAXValueAttribute)
    }
    var enabled: Bool { (attribute(kAXEnabledAttribute) as? Bool) ?? true }
    var selected: Bool { (attribute(kAXSelectedAttribute) as? Bool) ?? false }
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
        return list.map { AXElement(element: $0, budget: budget, isForWalk: known != nil) }
    }
    /// An app's element that has the keyboard.
    var focusedElement: AXUIElement? {
        guard let focused = attribute(kAXFocusedUIElementAttribute),
              CFGetTypeID(focused) == AXUIElementGetTypeID() else { return nil }
        return (focused as! AXUIElement)
    }
    var parent: AXElement? {
        guard let parent = attribute(kAXParentAttribute), CFGetTypeID(parent) == AXUIElementGetTypeID() else { return nil }
        return AXElement(element: parent as! AXUIElement, budget: budget)
    }
    var canBePressed: Bool {
        if budget.isSpent { return false }
        var names: CFArray?
        guard AXUIElementCopyActionNames(element, &names) == .success else { return false }
        return (names as? [String])?.contains(kAXPressAction) == true
    }
    /// How much text a field holds, in UTF-16 units; nil when it doesn't say.
    var textLength: Int? {
        (attribute(kAXNumberOfCharactersAttribute) as? Int) ?? value?.utf16.count
    }
    /// The selected text, or the cursor when its length is 0.
    var selection: CFRange? {
        guard let value = attribute(kAXSelectedTextRangeAttribute), CFGetTypeID(value) == AXValueGetTypeID() else { return nil }
        var range = CFRange()
        return AXValueGetValue(value as! AXValue, .cfRange, &range) ? range : nil
    }
    /// Whether an app says its family's switch is on; nil when it doesn't say.
    func isSwitchOn(_ family: AppFamily) -> Bool? { attribute(family.switchAttribute) as? Bool }

    /// An app's focused window, else its first window.
    var window: AXElement? {
        if let focused = attribute(kAXFocusedWindowAttribute), CFGetTypeID(focused) == AXUIElementGetTypeID() {
            return AXElement(element: focused as! AXUIElement, budget: budget)
        }
        return (attribute(kAXWindowsAttribute) as? [AXUIElement])?.first.map { AXElement(element: $0, budget: budget) }
    }
}

/// An element as the last look listed it, to find it again and to tell that it is still the same.
struct ListedElement {
    let element: AXUIElement
    let role: String
    let label: String?
}

/// What an action is chosen from.
struct Look {
    let app: AppRef
    let window: AXUIElement
    let info: WindowInfo
    let elements: [String: ListedElement]
    let focused: AXUIElement?
    /// Where the password fields are.
    let secrets: [Rect]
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

    private static func processInfo(_ pid: Int32) -> kinfo_proc? {
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        guard sysctl(&mib, 4, &info, &size, nil, 0) == 0, size > 0 else { return nil }
        return info
    }

    static func parentPid(_ pid: Int32) -> Int32 { processInfo(pid)?.kp_eproc.e_ppid ?? 0 }

    static func processStart(_ pid: Int32) -> ProcessStart? {
        processInfo(pid).map {
            ProcessStart(seconds: $0.kp_proc.p_starttime.tv_sec, microseconds: $0.kp_proc.p_starttime.tv_usec)
        }
    }

    /// From what is in the app's bundle, never its name.
    private static func family(_ pid: Int32) -> AppFamily? {
        guard let bundle = NSRunningApplication(processIdentifier: pid)?.bundleURL else { return nil }
        let frameworks = bundle.appendingPathComponent("Contents/Frameworks").path
        // A folder that isn't there or can't be read holds nothing that tells a family.
        func names(in folder: String) -> [String] { (try? FileManager.default.contentsOfDirectory(atPath: folder)) ?? [] }
        return appFamily(frameworkPaths: names(in: frameworks).filter { $0.hasSuffix(".framework") }.flatMap { framework in
            [framework] + names(in: "\(frameworks)/\(framework)/Helpers").map { "\(framework)/Helpers/\($0)" }
        })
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

    static func appRef(_ app: NSRunningApplication) -> AppRef {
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

    static func observe(id: String, app query: String?, maxElements: Int, observation: Int, refusals: RefusalList,
                        switched: SwitchedApps) -> (answer: Response, look: Look?) {
        func failure(_ sentence: String) -> (Response, Look?) { (.error(id: id, error: sentence), nil) }
        let target: AppRef
        var ownerName: String?
        if let query {
            let lower = query.lowercased()
            guard let app = regularApps().first(where: { $0.bundleIdentifier?.lowercased() == lower })
                ?? regularApps().first(where: { $0.localizedName?.lowercased() == lower }) else {
                return failure("\(query) isn't running.")
            }
            target = appRef(app)
        } else {
            // Not NSWorkspace's frontmost app: while the user types to god mode that is Crucible.
            guard let windows = WindowList.onScreen() else { return failure(windowListUnavailable) }
            guard let window = frontWindow(in: windows, refusals: refusals) else {
                return failure("No app window is open.")
            }
            ownerName = window.ownerName
            target = NSRunningApplication(processIdentifier: window.pid).map(appRef)
                ?? AppRef(name: window.ownerName ?? "That app", bundleId: nil, pid: window.pid)
        }
        if let reason = refusals.reason(bundleId: target.bundleId, pid: target.pid, ownerName: ownerName) {
            return failure(reason)
        }
        let budget = ReadBudget(seconds: observeBudgetSeconds)
        let application = AXElement(element: AXUIElementCreateApplication(target.pid), budget: budget)
        let root = application.window
        let info = root.map { WindowInfo(title: $0.label, frame: $0.frame) }
        // Checked first: a window that could not be asked for is not a missing window.
        if budget.isSpent { return failure("\(target.name) isn't responding.") }
        guard let root, let info else { return failure("\(target.name) has no open window.") }
        // Its own budget: an app slow to say what has the keyboard must not cost the listing.
        let keyboard = AXElement(element: application.element, budget: ReadBudget(seconds: observeBudgetSeconds))
        /// Set once a window turned out to hold too much.
        var onlyVisible = false
        func walk() -> (listing: Listing, focusedId: String?,
                        focused: AXUIElement?, elements: [String: ListedElement]) {
            // Asked for on every walk: a web page's focused element appears with the rest of its tree.
            let focused = keyboard.focusedElement
            var focusedId: String?
            var elements: [String: ListedElement] = [:]
            let listing = serialize(root: AXElement(element: root.element, budget: budget, isForWalk: true),
                                    maxElements: maxElements, maxDepth: defaultMaxDepth, onlyVisible: onlyVisible,
                                    shouldStop: { budget.isSpent }, onListed: { record, element in
                guard let element = (element as? AXElement)?.element else { return }
                elements[record.id] = ListedElement(element: element, role: record.role, label: record.label)
                if let focused, CFEqual(element, focused) { focusedId = record.id }
            })
            return (listing, focusedId, focused, elements)
        }
        var seen = walk()
        if let family = family(target.pid) {
            let isOn = isAlreadyOn(family, attribute: application.isSwitchOn(family), hasWebContent: seen.listing.hasWebContent)
            // An app that stopped answering didn't say whether it was on, so it is left alone.
            if !isOn && !budget.isSpent {
                switched.turnOn(pid: target.pid, family: family)
            }
            let wait = ContentWait()
            while let pause = wait.pause(hasWebContent: seen.listing.hasWebContent, isListFull: seen.listing.records.count >= maxElements, budget: budget) {
                Thread.sleep(forTimeInterval: pause)
                let next = walk()
                // A walk the time limit cut short can hold less than the one before it.
                if !budget.isSpent || next.listing.records.count >= seen.listing.records.count { seen = next }
            }
            if !seen.listing.hasWebContent { seen.listing.truncated = true }
        }
        if seen.listing.records.count >= maxElements && !budget.isSpent {
            onlyVisible = true
            let next = walk()
            if !budget.isSpent { seen = next }
        }
        let answer = Response.observation(id: id, app: target, window: info, elements: seen.listing.records,
                                          groups: seen.listing.groups, truncated: seen.listing.truncated,
                                          focused: seen.focusedId, observation: observation)
        return (answer, Look(app: target, window: root.element, info: info, elements: seen.elements, focused: seen.focused,
                             secrets: seen.listing.records.filter(\.secure).map(\.frame)))
    }
}
