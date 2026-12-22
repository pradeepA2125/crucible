import Foundation

public struct Rect: Codable, Equatable {
    public var x: Double, y: Double, width: Double, height: Double
    public init(x: Double, y: Double, width: Double, height: Double) {
        self.x = x; self.y = y; self.width = width; self.height = height
    }

    private enum CodingKeys: String, CodingKey { case x, y, width, height }

    /// Some apps report infinite or NaN frames, which JSON can't carry; those values become 0.
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        for (value, key) in [(x, CodingKeys.x), (y, .y), (width, .width), (height, .height)] {
            try c.encode(value.isFinite ? value : 0, forKey: key)
        }
    }
}

public protocol RawElement {
    var role: String { get }
    var subrole: String? { get }
    var label: String? { get }
    var value: String? { get }
    var enabled: Bool { get }
    var selected: Bool { get }
    var frame: Rect { get }
    var children: [RawElement] { get }
}

public struct ElementRecord: Codable, Equatable {
    public var id: String
    /// The id of the nearest listed element that holds this one; nil for the first.
    public var parent: String?
    public var role: String
    public var label: String?
    public var value: String?
    public var enabled: Bool
    public var frame: Rect
    public var secure: Bool
    /// True when `label` or `value` was cut: at 1,500 characters, or 4,000 for the value of an editable field.
    public var clipped: Bool
    public var selected: Bool
    public init(id: String, parent: String? = nil, role: String, label: String?, value: String?, enabled: Bool, frame: Rect, secure: Bool, clipped: Bool = false,
                selected: Bool = false) {
        self.id = id; self.parent = parent; self.role = role; self.label = label; self.value = value
        self.enabled = enabled; self.frame = frame; self.secure = secure; self.clipped = clipped; self.selected = selected
    }
}

public let secureSubrole = "AXSecureTextField"
let webAreaRole = "AXWebArea"
public let defaultMaxElements = 400
public let defaultMaxDepth = 30
/// A text editor's value can be a whole document; one element must not carry megabytes.
public let defaultMaxTextLength = 1500
/// What is typed is shown for approval and checked again, so more of a field is kept.
public let defaultMaxEditableTextLength = 4000
/// Lists, tables and outlines say on these which item is selected.
private let selectableRoles: Set<String> = ["AXRow", "AXCell", "AXOutlineRow"]
private let staticTextRole = "AXStaticText"

/// The role an element is listed with: a search field is one by its subrole.
public func listedRole(role: String, subrole: String?) -> String {
    subrole == searchFieldSubrole ? searchFieldSubrole : role
}

public func clip(_ text: String?, maxLength: Int) -> (text: String?, clipped: Bool) {
    guard let text, text.count > maxLength else { return (text, false) }
    return (String(text.prefix(maxLength)), true)
}

/// How long one observation may keep reading an app. It ends early when the app doesn't answer a
/// read, since each further read would wait out the time limit too.
public final class ReadBudget {
    private let deadline: Date
    private let now: () -> Date
    private var isAppHung = false

    public init(seconds: TimeInterval, now: @escaping () -> Date = Date.init) {
        self.now = now
        deadline = now().addingTimeInterval(seconds)
    }
    public func appStoppedAnswering() { isAppHung = true }
    public var isSpent: Bool { isAppHung || now() >= deadline }
}

/// How deep elements may be nested in all, bare groups included, so a tree that loops still ends.
let maxNesting = 200

/// Depth-first walk. A secure field is reported but its value and what is inside it are never read,
/// so a password cannot reach the model whatever the caller does with the result.
///
/// A group without name, value or subrole says nothing, and web pages nest dozens of them: it is
/// left out and counts for neither limit, only for `maxNesting`. The root is always listed.
/// `hasWebContent` is true when a web area had something listed inside it. `onListed` is called for
/// each element as it is listed, so the caller can find it again by its id. `selected` of an element
/// holding static text isn't known yet then; the returned record has it.
public func serialize(root: RawElement, maxElements: Int, maxDepth: Int,
                      maxTextLength: Int = defaultMaxTextLength,
                      shouldStop: () -> Bool = { false },
                      onListed: (ElementRecord, RawElement) -> Void = { _, _ in })
    -> (records: [ElementRecord], truncated: Bool, hasWebContent: Bool) {
    var records: [ElementRecord] = []
    var truncated = false
    var hasWebContent = false
    /// Records whose selection the app was already asked for: each read is a call into the app.
    var askedSelection: Set<Int> = []

    /// `parent` is the listed element this one is directly inside, with its place in `records`;
    /// `holder` is the id of the nearest listed one, also through bare groups.
    func visit(_ element: RawElement, depth: Int, nesting: Int, isInWebArea: Bool, parent: (RawElement, Int)?, holder: String?) {
        if records.count >= maxElements || shouldStop() { truncated = true; return }
        let subrole = element.subrole
        let role = listedRole(role: element.role, subrole: subrole)
        let isSecure = subrole == secureSubrole
        let label = clip(element.label, maxLength: maxTextLength)
        let valueLength = editableRoles.contains(role) ? defaultMaxEditableTextLength : maxTextLength
        let value = clip(isSecure ? nil : element.value, maxLength: valueLength)
        let isBareGroup = nesting > 0 && role == "AXGroup" && subrole == nil && label.text == nil && value.text == nil
        var listed: (RawElement, Int)?
        var childHolder = holder
        if !isBareGroup {
            let record = ElementRecord(
                id: "e\(records.count + 1)", parent: holder, role: role, label: label.text,
                value: value.text, enabled: element.enabled,
                frame: element.frame, secure: isSecure, clipped: label.clipped || value.clipped,
                selected: selectableRoles.contains(role) && element.selected)
            // Stopped part-way through this element: it may be half read, so leave it out.
            if shouldStop() { truncated = true; return }
            records.append(record)
            listed = (element, records.count - 1)
            childHolder = record.id
            if selectableRoles.contains(role) { askedSelection.insert(records.count - 1) }
            onListed(record, element)
            // A list made of other elements marks the selected item on what holds its text.
            if role == staticTextRole, let (holder, index) = parent, askedSelection.insert(index).inserted {
                records[index].selected = holder.selected
            }
            if isInWebArea && role != webAreaRole { hasWebContent = true }
        }
        // An unanswered read can also make a group look bare.
        if shouldStop() { truncated = true; return }
        if isSecure { return }
        let children = element.children
        if children.isEmpty {
            // None, or the read that would have listed them was not answered.
            if shouldStop() { truncated = true }
            return
        }
        if nesting >= maxNesting || (!isBareGroup && depth >= maxDepth) { truncated = true; return }
        for child in children {
            if records.count >= maxElements || shouldStop() { truncated = true; return }
            visit(child, depth: isBareGroup ? depth : depth + 1, nesting: nesting + 1,
                  isInWebArea: isInWebArea || role == webAreaRole, parent: listed, holder: childHolder)
        }
    }
    visit(root, depth: 0, nesting: 0, isInWebArea: false, parent: nil, holder: nil)
    return (records, truncated, hasWebContent)
}
