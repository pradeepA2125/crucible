import Foundation

/// Something the user did; events the helper posted itself never become one.
public enum UserInput: Equatable {
    case key(isEscape: Bool)
    case click
    case scroll
    case mouseMoved(dx: Double, dy: Double)

    public var kind: InputKind {
        switch self {
        case .key: return .key
        case .click: return .click
        case .scroll: return .scroll
        case .mouseMoved: return .move
        }
    }
}

/// All that is told of the input that paused the task: never which key, or where.
public enum InputKind: String {
    case key, click, scroll, move
}

public enum TakeoverEvent: String {
    case userInput = "user_input", stop = "esc_twice"
}

/// Tells when the user takes over. Esc twice is noticed for as long as the detector exists; other
/// input only while driving.
public struct TakeoverDetector {
    private static let grace: TimeInterval = 1
    /// Longer, since driving often starts with a click on a card or on Continue, and the hand then
    /// moves away.
    private static let moveGrace: TimeInterval = 3
    private static let escapeWindow: TimeInterval = 1
    private static let moveWindow: TimeInterval = 0.5
    private static let moveDistance = 12.0

    private var drivingSince: TimeInterval?
    private var lastEscape: TimeInterval?
    private var moves: [(at: TimeInterval, dx: Double, dy: Double)] = []

    public init() {}

    /// Driving started or continued.
    public mutating func began(at time: TimeInterval) {
        drivingSince = time
        moves = []
    }

    /// A card is waiting or the task is paused.
    public mutating func rested() {
        drivingSince = nil
        moves = []
    }

    public mutating func note(_ input: UserInput, at time: TimeInterval) -> TakeoverEvent? {
        if input == .key(isEscape: true) {
            if let last = lastEscape, time - last <= Self.escapeWindow {
                lastEscape = nil
                return .stop
            }
            lastEscape = time
        }
        guard let since = drivingSince, time - since >= Self.grace else { return nil }
        if case let .mouseMoved(dx, dy) = input {
            guard time - since >= Self.moveGrace else { return nil }
            return isDeliberateMove(dx: dx, dy: dy, at: time) ? .userInput : nil
        }
        return .userInput
    }

    /// True when the pointer ended up far enough from where it was at some moment in the last half
    /// second, so that shaking in place never adds up.
    private mutating func isDeliberateMove(dx: Double, dy: Double, at time: TimeInterval) -> Bool {
        moves.removeAll { time - $0.at > Self.moveWindow }
        moves.append((time, dx, dy))
        var x = 0.0, y = 0.0
        return moves.reversed().contains { move in
            x += move.dx
            y += move.dy
            return (x * x + y * y).squareRoot() >= Self.moveDistance
        }
    }
}
