import Foundation

public enum TypingStep: Equatable {
    case text(String)
    case lineBreak
}

/// macOS drops what is beyond the first units of a longer key event.
private let maxChunkUnits = 20

/// `text` as the key events that type it. A character stays whole unless it alone is too long.
public func typingSteps(_ text: String) -> [TypingStep] {
    var steps: [TypingStep] = []
    var chunk = ""
    func flush() {
        if !chunk.isEmpty { steps.append(.text(chunk)) }
        chunk = ""
    }
    for character in text {
        if character == "\n" {
            flush()
            steps.append(.lineBreak)
            continue
        }
        let piece = String(character)
        let pieces = piece.utf16.count <= maxChunkUnits ? [piece] : piece.unicodeScalars.map { String($0) }
        for piece in pieces {
            if chunk.utf16.count + piece.utf16.count > maxChunkUnits { flush() }
            chunk += piece
        }
    }
    flush()
    return steps
}

/// `textRefusal` with the reason it is answered with.
public func typingRefusal(_ text: String, role: String, secure: Bool) -> ActionRefusal? {
    textRefusal(text, role: role, secure: secure).map {
        ActionRefusal(reason: secure ? .refused : .notPossible, sentence: $0)
    }
}
