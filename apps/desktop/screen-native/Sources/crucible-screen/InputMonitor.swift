import AppKit
import Carbon
import ScreenCore

/// Watches the keyboard and the mouse, wherever they go, and macOS's secure input. Main thread only.
///
/// It has two uses, each switched on by itself: noticing that the user takes over while a task drives,
/// and the talk key. For the talk key alone the mouse isn't watched.
///
/// While macOS secure input is on no keys arrive here, Esc included; nothing is acted on then either.
final class InputMonitor {
    private static let secureInputSeconds: TimeInterval = 0.5

    private let control: DriveControl
    private let report: (HelperEvent, InputKind?) -> Void
    private var keys: Any?
    private var mouse: Any?
    private var timer: Timer?
    private var holdTimer: Timer?
    private var secureInput = SecureInputWatch()
    private var isDriving = false
    private var isTalkKeyOn = false
    private var talkKey = TalkKeyDetector()
    /// ⌥ was already up at the last check, though its key-up hadn't come.
    private var seemsReleased = false
    /// Whether a window belongs to Crucible, by the process that owns it.
    var isCrucible: (Int32) -> Bool = { _ in false }

    init(control: DriveControl, report: @escaping (HelperEvent, InputKind?) -> Void) {
        self.control = control
        self.report = report
    }

    /// False when macOS gives no monitor.
    func startDriving() -> Bool {
        if isDriving { return true }
        let events: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel, .mouseMoved,
                                             .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]
        guard watchKeys(), let mouse = watch(events) else {
            stopUnused()
            return false
        }
        self.mouse = mouse
        isDriving = true
        secureInput = SecureInputWatch()
        checkSecureInput()
        return true
    }

    func stopDriving() {
        isDriving = false
        stopUnused()
    }

    /// False when macOS gives no monitor.
    func startTalkKey() -> Bool {
        isTalkKeyOn = watchKeys()
        return isTalkKeyOn
    }

    func stopTalkKey() {
        talk(.lost)
        isTalkKeyOn = false
        stopUnused()
    }

    private func watch(_ events: NSEvent.EventTypeMask) -> Any? {
        NSEvent.addGlobalMonitorForEvents(matching: events) { [weak self] event in self?.note(event) }
    }

    private func watchKeys() -> Bool {
        if keys != nil { return true }
        keys = watch([.keyDown, .flagsChanged])
        guard keys != nil else { return false }
        let timer = Timer(timeInterval: InputMonitor.secureInputSeconds, repeats: true) { [weak self] _ in
            self?.checkSecureInput()
            self?.checkTalkKey()
        }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
        return true
    }

    private func stopUnused() {
        if !isDriving {
            mouse.map(NSEvent.removeMonitor)
            mouse = nil
        }
        if !isDriving && !isTalkKeyOn {
            keys.map(NSEvent.removeMonitor)
            keys = nil
            timer?.invalidate()
            timer = nil
        }
    }

    private func checkSecureInput() {
        if isDriving, let event = secureInput.note(isOn: IsSecureEventInputEnabled()) { report(event, nil) }
    }

    /// The key-up can get lost: secure input hides it, and so does the permission being withdrawn.
    private func checkTalkKey() {
        guard talkKey.isTalking else { return seemsReleased = false }
        let isUp = !NSEvent.modifierFlags.contains(.option)
        // Twice, since the key-up itself may be about to arrive.
        if IsSecureEventInputEnabled() || (isUp && seemsReleased) { talk(.lost) }
        seemsReleased = isUp
    }

    private func talk(_ change: KeyChange) {
        guard isTalkKeyOn else { return }
        holdTimer?.invalidate()
        holdTimer = nil
        if let event = talkKey.note(change, at: ProcessInfo.processInfo.systemUptime) { report(event.helperEvent, nil) }
        guard case .talkKey(isDown: true, isAlone: true) = change else { return }
        // A little late rather than a little early, or the mark would be missed.
        let timer = Timer(timeInterval: TalkKeyDetector.holdSeconds + 0.01, repeats: false) { [weak self] _ in self?.talk(.timePassed) }
        RunLoop.main.add(timer, forMode: .common)
        holdTimer = timer
    }

    private func note(_ event: NSEvent) {
        if let press = keyPress(event) { talk(press.change) }
        guard let input = userInput(event) else { return }
        // The control stops the acting before it answers; only then is the app told.
        // Not the event's own time: one that a program posted can have none.
        guard let takeover = control.note(input, at: ProcessInfo.processInfo.systemUptime) else { return }
        report(takeover.helperEvent, takeover == .userInput ? input.kind : nil)
    }

    private func isOurOwn(_ event: NSEvent) -> Bool {
        event.cgEvent?.getIntegerValueField(.eventSourceUserData) == postedEventTag
    }

    /// Nil when it isn't the user's keyboard.
    private func keyPress(_ event: NSEvent) -> KeyPress? {
        guard event.type == .keyDown || event.type == .flagsChanged, !isOurOwn(event) else { return nil }
        let isModifier = event.type == .flagsChanged
        // `isARepeat` throws for anything but a key event.
        return KeyPress(code: event.keyCode, isModifier: isModifier, isRepeat: !isModifier && event.isARepeat,
                        flags: CGEventFlags(rawValue: UInt64(event.modifierFlags.rawValue)))
    }

    /// Nil for what isn't the user taking over.
    private func userInput(_ event: NSEvent) -> UserInput? {
        if isOurOwn(event) { return nil }
        switch event.type {
        case .keyDown, .flagsChanged:
            return keyPress(event)?.userInput(isTalkKeyOn: isTalkKeyOn)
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
