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

/// Whether a control may be tried. Word calls its page switched off although it can be written in, so
/// for a field that isn't taken as an answer: nothing is typed unless the cursor gets there.
public func isUsable(role: String, enabled: Bool) -> Bool { enabled || editableRoles.contains(role) }

/// `textRefusal` with the reason it is answered with.
public func typingRefusal(_ text: String, role: String, secure: Bool) -> ActionRefusal? {
    textRefusal(text, role: role, secure: secure).map {
        ActionRefusal(reason: secure ? .refused : .notPossible, sentence: $0)
    }
}

/// Whether a field that isn't empty shows nothing all the same: an editor on a web page holds a line
/// break, or a character without a width, where its first line will be.
public func isBlankField(_ value: String?) -> Bool {
    guard let value else { return false }
    return value.unicodeScalars.allSatisfy { ["\n", "\r", "\u{200B}", "\u{FEFF}"].contains($0) }
}

/// What a window's own buttons are called, since they come without a name.
public func windowButtonName(_ subrole: String) -> String? {
    ["AXCloseButton": "close window", "AXMinimizeButton": "minimise window",
     "AXFullScreenButton": "full screen", "AXZoomButton": "zoom window"][subrole]
}

/// Where a window goes in what a display leaves free (`visible`), in coordinates counted from the top of the main
/// display. AppKit's count from its bottom.
public func windowFrame(_ state: WindowState, visible: Rect, mainHeight: Double) -> Rect {
    let isHalf = state == .left || state == .right
    let width = isHalf ? (visible.width / 2).rounded(.down) : visible.width
    return Rect(x: state == .right ? visible.x + visible.width - width : visible.x,
                y: mainHeight - visible.y - visible.height, width: width, height: visible.height)
}
