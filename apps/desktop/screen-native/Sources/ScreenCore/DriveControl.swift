import Foundation

/// Whether the helper may act right now. The user's input arrives on one thread, requests on another
/// and acting happens on a third, so every use is locked.
///
/// A pause ends with `resume`. A stop holds until the task ends (`off`), so that a "continue" sent
/// just before the app heard of the stop can't undo it.
public final class DriveControl {
    private enum Hold { case none, paused, stopped }

    private let lock = NSLock()
    private var detector = TakeoverDetector()
    private var state = DriveState.off
    private var hold = Hold.none
    private var era = 0

    /// Leave to carry out one action, taken when the action is asked for. Whatever interrupts the
    /// driving voids it for good, so an action queued before a pause doesn't run after it.
    public struct Permit: Equatable { fileprivate let era: Int }

    public init() {}

    private var isActing: Bool { state == .on && hold == .none }

    public func permit() -> Permit? {
        lock.lock()
        defer { lock.unlock() }
        return isActing ? Permit(era: era) : nil
    }

    public func allows(_ permit: Permit?) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return isActing && permit?.era == era
    }

    public func set(_ next: DriveState, at time: TimeInterval) {
        lock.lock()
        defer { lock.unlock() }
        if next != .on { era += 1 }
        if next == .off {
            hold = .none
            detector = TakeoverDetector()
        }
        state = next
        followInput(at: time)
    }

    /// False when the task was stopped, which nothing but its end undoes.
    public func resume(at time: TimeInterval) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if hold == .stopped { return false }
        hold = .none
        if state == .resting { state = .on }
        followInput(at: time)
        return true
    }

    /// The app asks to stop. Between tasks there is nothing to stop, and nothing may be left behind
    /// that would hold up the next one.
    public func halt() {
        lock.lock()
        defer { lock.unlock() }
        if state != .off { interrupt(.stopped) }
    }

    /// Acting is already stopped when this returns an event.
    public func note(_ input: UserInput, at time: TimeInterval) -> TakeoverEvent? {
        lock.lock()
        defer { lock.unlock() }
        guard state != .off, let event = detector.note(input, at: time) else { return nil }
        interrupt(event == .stop ? .stopped : .paused)
        return event
    }

    private func interrupt(_ next: Hold) {
        era += 1
        if hold != .stopped { hold = next }
        detector.rested()
    }

    private func followInput(at time: TimeInterval) {
        if isActing { detector.began(at: time) } else { detector.rested() }
    }
}

/// Turns "is a password being entered" into an event when it changes.
public struct SecureInputWatch {
    private var wasOn = false

    public init() {}

    public mutating func note(isOn: Bool) -> HelperEvent? {
        defer { wasOn = isOn }
        if isOn == wasOn { return nil }
        return isOn ? .secureInput : .secureInputEnded
    }
}
