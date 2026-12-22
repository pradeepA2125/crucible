import AppKit
import Carbon
import ScreenCore

/// Watches the keyboard and the mouse, wherever they go, and macOS's secure input. Main thread only.
///
/// While macOS secure input is on no keys arrive here, Esc included; nothing is acted on then either.
final class InputMonitor {
    private static let secureInputSeconds: TimeInterval = 0.5

    private let control: DriveControl
    private let report: (HelperEvent) -> Void
    private var monitor: Any?
    private var timer: Timer?
    private var secureInput = SecureInputWatch()
    /// Whether a window belongs to Crucible, by the process that owns it.
    var isCrucible: (Int32) -> Bool = { _ in false }

    init(control: DriveControl, report: @escaping (HelperEvent) -> Void) {
        self.control = control
        self.report = report
    }

    /// False when macOS gives no monitor.
    func start() -> Bool {
        if monitor != nil { return true }
        let mouse: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel, .mouseMoved,
                                            .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]
        monitor = NSEvent.addGlobalMonitorForEvents(matching: mouse.union([.keyDown, .flagsChanged])) { [weak self] event in
            self?.note(event)
        }
        guard monitor != nil else { return false }
        secureInput = SecureInputWatch()
        checkSecureInput()
        let timer = Timer(timeInterval: InputMonitor.secureInputSeconds, repeats: true) { [weak self] _ in self?.checkSecureInput() }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
        return true
    }

    func stop() {
        monitor.map(NSEvent.removeMonitor)
        monitor = nil
        timer?.invalidate()
        timer = nil
    }

    private func checkSecureInput() {
        if let event = secureInput.note(isOn: IsSecureEventInputEnabled()) { report(event) }
    }

    private func note(_ event: NSEvent) {
        guard let input = userInput(event) else { return }
        // The control stops the acting before it answers; only then is the app told.
        // Not the event's own time: one that a program posted can have none.
        if let takeover = control.note(input, at: ProcessInfo.processInfo.systemUptime) { report(takeover.helperEvent) }
    }

    /// Nil for what isn't the user taking over.
    private func userInput(_ event: NSEvent) -> UserInput? {
        if event.cgEvent?.getIntegerValueField(.eventSourceUserData) == postedEventTag { return nil }
        switch event.type {
        case .keyDown:
            // A held key is one press, or holding Esc would count as pressing it twice.
            return event.isARepeat ? nil : .key(isEscape: event.keyCode == UInt16(kVK_Escape))
        case .flagsChanged:
            // Letting go of a modifier, and Caps Lock staying on, are no key press.
            return event.modifierFlags.intersection([.command, .shift, .option, .control, .function]).isEmpty ? nil : .key(isEscape: false)
        case .leftMouseDown, .rightMouseDown, .otherMouseDown:
            // Stop, Pause and the approval buttons are in Crucible's own windows.
            return isOverCrucible(event) ? nil : .click
        case .scrollWheel:
            // A list still coasting from before the task started.
            return event.momentumPhase.isEmpty && (event.scrollingDeltaX != 0 || event.scrollingDeltaY != 0) ? .scroll : nil
        case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged:
            return .mouseMoved(dx: event.deltaX, dy: event.deltaY)
        default:
            return nil
        }
    }

    /// Anything that can't be told counts as another app's: a pause too many is harmless.
    private func isOverCrucible(_ event: NSEvent) -> Bool {
        guard let number = event.cgEvent?.getIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent),
              let window = CGWindowID(exactly: number), window != kCGNullWindowID,
              let list = CGWindowListCopyWindowInfo([.optionIncludingWindow], window) as? [[String: Any]],
              let pid = (list.first?[kCGWindowOwnerPID as String] as? Int).flatMap(Int32.init(exactly:)) else { return false }
        return isCrucible(pid)
    }
}
