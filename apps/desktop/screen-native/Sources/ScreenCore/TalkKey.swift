import CoreGraphics
import Foundation

/// What the keyboard says about the talk key, right ⌥. No other key is told apart, let alone reported.
public enum KeyChange: Equatable {
    /// `isAlone`: no other modifier is down with it.
    case talkKey(isDown: Bool, isAlone: Bool)
    /// Any other key or modifier.
    case otherKey
    /// Nothing happened; `TalkKeyDetector.holdSeconds` after the talk key went down.
    case timePassed
    /// The key is up, or can't be watched any more, and its key-up never came.
    case lost
}

public enum TalkEvent: String {
    case down = "talk_down", up = "talk_up", cancelled = "talk_cancelled"

    public var helperEvent: HelperEvent {
        switch self {
        case .down: return .talkDown
        case .up: return .talkUp
        case .cancelled: return .talkCancelled
        }
    }
}

/// Tells when right ⌥, held by itself, means talking. The desktop app has the same rules for its own
/// windows in `src/screen/talk-key.ts`: change both, and the cases both are tested with.
public struct TalkKeyDetector {
    /// Shorter is a tap, or the start of a shortcut.
    public static let holdSeconds: TimeInterval = 0.2

    private enum State: Equatable { case idle, pressed(TimeInterval), talking }
    private var state = State.idle

    public init() {}

    public var isTalking: Bool { state == .talking }

    public mutating func note(_ change: KeyChange, at time: TimeInterval) -> TalkEvent? {
        let wasTalking = isTalking
        switch change {
        case .timePassed:
            guard case let .pressed(since) = state, time - since >= Self.holdSeconds else { return nil }
            state = .talking
            return .down
        case .talkKey(isDown: false, _):
            state = .idle
            return wasTalking ? .up : nil
        case let .talkKey(isDown: true, isAlone):
            // While talking this is a second press, so the first one's key-up was lost.
            state = isAlone ? .pressed(time) : .idle
        case .otherKey, .lost:
            state = .idle
        }
        return wasTalking ? .cancelled : nil
    }
}

/// One keyboard event, as far as anything here needs to know it.
public struct KeyPress {
    private static let rightOption: UInt16 = 61, escape: UInt16 = 53
    /// Which ⌥ is down, in the part of the flags that is about the device (`NX_DEVICERALTKEYMASK`, `…LALT…`).
    private static let rightDevice: UInt64 = 0x40, leftDevice: UInt64 = 0x20

    private let code: UInt16, isModifier: Bool, isRepeat: Bool, flags: CGEventFlags

    public init(code: UInt16, isModifier: Bool, isRepeat: Bool, flags: CGEventFlags) {
        self.code = code; self.isModifier = isModifier; self.isRepeat = isRepeat; self.flags = flags
    }

    public var change: KeyChange {
        guard isModifier, code == Self.rightOption else { return .otherKey }
        let isRight = flags.rawValue & Self.rightDevice != 0, isLeft = flags.rawValue & Self.leftDevice != 0
        // Not every keyboard says which side it is; then the key that changed tells.
        let isDown = flags.contains(.maskAlternate) && (isRight || !isLeft)
        return .talkKey(isDown: isDown, isAlone: !isLeft && flags.isDisjoint(with: [.maskShift, .maskCommand, .maskControl, .maskSecondaryFn]))
    }

    /// Nil for what isn't the user taking over.
    public func userInput(isTalkKeyOn: Bool) -> UserInput? {
        // A held key is one press, or holding Esc would count as pressing it twice.
        if !isModifier { return isRepeat ? nil : .key(isEscape: code == Self.escape) }
        // Talking to god mode while it works is no reason for it to stop.
        if isTalkKeyOn, change == .talkKey(isDown: true, isAlone: true) { return nil }
        // Letting go of a modifier, and Caps Lock staying on, are no key press.
        return flags.isDisjoint(with: [.maskCommand, .maskShift, .maskAlternate, .maskControl, .maskSecondaryFn]) ? nil : .key(isEscape: false)
    }
}
