import Foundation

public struct Spot: Equatable {
    public let x: Double, y: Double
    public init(x: Double, y: Double) { self.x = x; self.y = y }
}

/// The way of the mouse from one spot to another, without the first one. Many short moves, slow at both
/// ends: apps start a drag only after a small move, and drop where the last ones were.
public func dragPath(from start: Spot, to end: Spot, steps: Int = 24) -> [Spot] {
    (1...max(1, steps)).map { step in
        let part = Double(step) / Double(max(1, steps)), eased = part * part * (3 - 2 * part)
        return Spot(x: start.x + (end.x - start.x) * eased, y: start.y + (end.y - start.y) * eased)
    }
}

/// Presses, moves and lets go. Once pressed, the button is always let go: at the end, or, when
/// something interrupts, back at the start, so that nothing is dropped halfway.
public func carryOutDrag(along path: [Spot], from start: Spot, press: () throws -> Void, move: (Spot) -> Void, release: (Spot) -> Void,
                         interruption: () -> ActionRefusal?, sleep: (TimeInterval) -> Void = Thread.sleep(forTimeInterval:)) throws {
    try press()
    func letGo(at spot: Spot) { move(spot); release(spot) }
    sleep(0.1) // some apps wait before they take hold
    for spot in path {
        if let refusal = interruption() { letGo(at: start); throw refusal }
        move(spot)
        sleep(0.02)
    }
    sleep(0.1)
    if let refusal = interruption() { letGo(at: start); throw refusal }
    release(path.last ?? start)
}
