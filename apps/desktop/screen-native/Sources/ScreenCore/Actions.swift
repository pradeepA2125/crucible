import Foundation

public enum ScrollDirection: String, Equatable { case up, down, left, right }

public enum WindowState: String, Equatable {
    case fullScreen = "full_screen", normal
    /// As large as the display allows beside the menu bar and the Dock, or one half of that.
    case fill, left, right
}

public enum ScreenAction: Equatable {
    case press(element: String)
    case type(element: String, text: String, replace: Bool)
    /// Where the cursor is, for what no listed field stands for: a cell that is only drawn.
    case typeAtCursor(text: String)
    case key(KeyChord)
    case scroll(element: String, direction: ScrollDirection)
    case open(app: String)
    /// The window itself, without its buttons, which some apps ignore.
    case window(WindowState)
    /// On something that is only drawn, in the coordinates of `frame`.
    case click(x: Double, y: Double)
    /// From one spot of the window to another, with the button held.
    case drag(x: Double, y: Double, toX: Double, toY: Double)
}

/// A key the agent may send. Anything that reaches the clipboard, the system or another app isn't one.
public struct KeyChord: Equatable {
    public enum Key: String {
        case `return`, escape, tab, space, up, down, left, right, pageup, pagedown, home, end, delete
        case a, d, f, k, l, n, r, t, z
    }
    public let key: Key
    public let command: Bool
    public let shift: Bool

    private static let plain: Set<Key> = [.return, .escape, .tab, .space, .up, .down, .left, .right,
                                          .pageup, .pagedown, .home, .end, .delete]
    private static let withCommand: Set<Key> = [.a, .f, .k, .l, .n, .r, .t, .z, .return, .delete]
    /// ⌘D alone is "Don't Save" in a save dialog.
    private static let withCommandShiftOnly: Set<Key> = [.d]

    /// For placing the cursor in a field: the app's own, which no request can ask for.
    public static let selectAll = KeyChord(key: .a, command: true, shift: false)
    public static let toTheEnd = KeyChord(key: .down, command: true, shift: false)

    /// `return`, or `cmd+k`, or `cmd+shift+d`; nil for every other chord.
    public static func parse(_ text: String) -> KeyChord? {
        var parts = text.components(separatedBy: "+")
        guard let key = Key(rawValue: parts.removeLast()) else { return nil }
        let modifiers = Set(parts)
        guard modifiers.count == parts.count, modifiers.isSubset(of: ["cmd", "shift"]) else { return nil }
        let command = modifiers.contains("cmd"), shift = modifiers.contains("shift")
        let isAllowed = command
            ? withCommand.contains(key) || (shift && withCommandShiftOnly.contains(key))
            : !shift && plain.contains(key)
        return isAllowed ? KeyChord(key: key, command: command, shift: shift) : nil
    }
}

public let textAreaRole = "AXTextArea"
let searchFieldSubrole = "AXSearchField"
public let editableRoles: Set<String> = ["AXTextField", textAreaRole, "AXComboBox", searchFieldSubrole]

/// Why `text` may not be typed into an element of this role, or nil.
public func textRefusal(_ text: String, role: String, secure: Bool) -> String? {
    if secure { return "Crucible never types into a password field." }
    if !editableRoles.contains(role) { return "Crucible can only type into a text field." }
    // U+2028 and U+2029 break a line without being control characters.
    let isUnsendable = text.unicodeScalars.contains { scalar in
        scalar != "\n" && [.control, .lineSeparator, .paragraphSeparator].contains(scalar.properties.generalCategory)
    }
    if isUnsendable { return "That text has a tab or another control character, so it wasn't typed." }
    // In a one-line field a line break can send what was typed.
    if role != textAreaRole && text.unicodeScalars.contains("\n") {
        return "A line break only works in a larger text area, so nothing was typed."
    }
    return nil
}
