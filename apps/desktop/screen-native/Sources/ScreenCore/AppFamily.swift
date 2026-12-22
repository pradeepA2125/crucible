import Foundation

/// Apps that build their Accessibility tree only when asked to.
public enum AppFamily: Equatable {
    case electron, chromium

    /// The application attribute that asks for it.
    public var switchAttribute: String {
        switch self {
        case .electron: return "AXManualAccessibility"
        case .chromium: return "AXEnhancedUserInterface"
        }
    }
}

/// The family of an app from what its bundle holds, as paths relative to `Contents/Frameworks`: the
/// frameworks, and what is in each one's `Helpers`. A Chromium browser keeps its renderer helper
/// inside its own framework; Electron and CEF apps keep theirs beside it. CEF apps have no family.
public func appFamily(frameworkPaths: [String]) -> AppFamily? {
    if frameworkPaths.contains("Electron Framework.framework") { return .electron }
    let isBrowser = frameworkPaths.contains {
        $0.contains(".framework/Helpers/") && $0.hasSuffix(" Helper (Renderer).app")
    }
    return isBrowser ? .chromium : nil
}

/// Whether someone else already asked the app for its tree, so the helper must leave its switch
/// alone. Electron answers false for a mode a screen reader turned on, so there readable content
/// counts too. In a browser it doesn't: the browser's own web-based controls can be readable alone.
public func isAlreadyOn(_ family: AppFamily, attribute: Bool?, hasWebContent: Bool) -> Bool {
    attribute == true || (family == .electron && hasWebContent)
}

/// When to look again for web content that is still being built, counted from its creation: right
/// after the switch was set. Both families act on it two seconds later and then build the tree.
public struct ContentWait {
    static let limitSeconds: TimeInterval = 3.5
    static let intervalSeconds: TimeInterval = 0.2

    private let deadline: Date
    private let now: () -> Date

    public init(now: @escaping () -> Date = Date.init) {
        self.now = now
        deadline = now().addingTimeInterval(ContentWait.limitSeconds)
    }

    /// How long to wait before looking again, or nil when there is nothing to wait for.
    /// A list that is full would come out the same again.
    public func pause(hasWebContent: Bool, isListFull: Bool, budget: ReadBudget) -> TimeInterval? {
        let remaining = deadline.timeIntervalSince(now())
        if hasWebContent || isListFull || budget.isSpent || remaining <= 0 { return nil }
        return min(ContentWait.intervalSeconds, remaining)
    }
}

/// When a process started. With its pid this identifies it: pids are used again.
public struct ProcessStart: Equatable {
    public var seconds: Int, microseconds: Int32
    public init(seconds: Int, microseconds: Int32) { self.seconds = seconds; self.microseconds = microseconds }
}

/// The apps the helper switched on, to set back when it exits. Exiting can come from another thread
/// than looking, so every use is locked, and nothing is switched on once they were set back.
public final class SwitchedApps {
    private let restoreLimit: TimeInterval
    private let startOf: (Int32) -> ProcessStart?
    private let set: (Int32, AppFamily, Bool) -> Void
    private let lock = NSLock()
    private var switched: [Int32: (start: ProcessStart, family: AppFamily)] = [:]
    private var isFinished = false

    /// `restoreLimit` is how long setting all of them back may take, in seconds. `set` is called for
    /// several apps at once then.
    public init(restoreLimit: TimeInterval = 0.6, startOf: @escaping (Int32) -> ProcessStart?,
                set: @escaping (Int32, AppFamily, Bool) -> Void) {
        self.restoreLimit = restoreLimit
        self.startOf = startOf
        self.set = set
    }

    /// Once per process: the app restarts its own countdown each time it is asked.
    public func turnOn(pid: Int32, family: AppFamily) {
        lock.lock()
        defer { lock.unlock() }
        guard !isFinished, let start = startOf(pid), switched[pid]?.start != start else { return }
        // Whatever the app answers: Electron can call the attribute unsupported and still honour it.
        switched[pid] = (start, family)
        set(pid, family, true)
    }

    /// All at the same time, so an app that hangs can't use up the others' time.
    public func restoreAll() {
        lock.lock()
        defer { lock.unlock() }
        isFinished = true
        let restoring = DispatchGroup()
        for (pid, app) in switched where startOf(pid) == app.start {
            DispatchQueue.global(qos: .userInitiated).async(group: restoring) { [set] in set(pid, app.family, false) }
        }
        switched = [:]
        // An app still not answering by then has the request queued; there is nothing more to do for it.
        _ = restoring.wait(timeout: .now() + restoreLimit)
    }
}
