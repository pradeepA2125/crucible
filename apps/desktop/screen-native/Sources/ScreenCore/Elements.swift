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
    /// The nearest left-out group between it and its parent; nil when there is none.
    public var group: String?
    public var role: String
    public var label: String?
    public var value: String?
    public var enabled: Bool
    public var frame: Rect
    public var secure: Bool
    /// True when `label` or `value` was cut: at 1,500 characters, or 4,000 for the value of an editable field.
    public var clipped: Bool
    public var selected: Bool
    /// True for a sheet or a dialog, else nil, so that it is only sent then.
    public var dialog: Bool?
    public init(id: String, parent: String? = nil, role: String, label: String?, value: String?, enabled: Bool, frame: Rect, secure: Bool, clipped: Bool = false,
                selected: Bool = false, dialog: Bool? = nil) {
        self.dialog = dialog
        self.id = id; self.parent = parent; self.role = role; self.label = label; self.value = value
        self.enabled = enabled; self.frame = frame; self.secure = secure; self.clipped = clipped; self.selected = selected
    }
}

/// A group that isn't listed because it says nothing itself, but that tells what belongs together.
public struct GroupRecord: Codable, Equatable {
    public var id: String
    /// The group or listed element it is directly in.
    public var parent: String
    public var frame: Rect
    public init(id: String, parent: String, frame: Rect) { self.id = id; self.parent = parent; self.frame = frame }
}

public struct Listing {
    public var records: [ElementRecord] = []
    /// In reading order. Always fewer than `records`: a group around a single thing is left out here too.
    public var groups: [GroupRecord] = []
    public var truncated = false
    public var hasWebContent = false
}

public let secureSubrole = "AXSecureTextField"
let webAreaRole = "AXWebArea"
public let defaultMaxElements = 800
/// In a window with more than that: how many elements one list, table or outline may take, so that
/// what comes after it, such as a new message over an inbox, is listed too.
public let maxElementsInOneList = 200
private let longRoles: Set<String> = ["AXTable", "AXList", "AXOutline", "AXGrid"]
private let clippingRoles: Set<String> = ["AXScrollArea", "AXWindow"]
public let defaultMaxDepth = 30
/// A text editor's value can be a whole document; one element must not carry megabytes.
public let defaultMaxTextLength = 1500
/// What is typed is shown for approval and checked again, so more of a field is kept.
public let defaultMaxEditableTextLength = 4000
/// Lists, tables and outlines say on these which item is selected.
private let selectableRoles: Set<String> = ["AXRow", "AXCell", "AXOutlineRow"]
private let staticTextRole = "AXStaticText"
private let dialogSubroles: Set<String> = ["AXDialog", "AXSystemDialog", "AXApplicationDialog", "AXApplicationAlertDialog"]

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

/// A bare group met on the walk.
private final class BareGroup {
    let outer: BareGroup?
    /// The listed element it is in.
    let holder: String
    /// How many of its children are listed or hold something listed.
    var branches = 0
    var frame: Rect?
    var id: String?
    init(outer: BareGroup?, holder: String) { self.outer = outer; self.holder = holder }

    /// Whether it tells anything: one around a single thing doesn't.
    var divides: Bool { branches > 1 }
    /// Itself or the nearest one around it that tells something.
    var nearestDividing: BareGroup? { divides ? self : outer?.nearestDividing }
}

/// Depth-first walk. A secure field is reported but its value and what is inside it are never read,
/// so a password cannot reach the model whatever the caller does with the result.
///
/// A group without name, value or subrole says nothing, and web pages nest dozens of them: it is
/// left out and counts for neither limit, only for `maxNesting`. The root is always listed.
/// The ones that hold two or more things are told in `groups`. The frame is read only for those.
/// `hasWebContent` is true when a web area had something listed inside it. `onListed` is called for
/// each element as it is listed, so the caller can find it again by its id. `onlyVisible` leaves out
/// what is scrolled away and caps each long list; the listing then says that it is cut short. `selected` of an element
/// holding static text isn't known yet then; the returned record has it.
public func serialize(root: RawElement, maxElements: Int, maxDepth: Int,
                      maxTextLength: Int = defaultMaxTextLength, onlyVisible: Bool = false,
                      maxInOneList: Int = maxElementsInOneList,
                      shouldStop: () -> Bool = { false },
                      onListed: (ElementRecord, RawElement) -> Void = { _, _ in })
    -> Listing {
    var records: [ElementRecord] = []
    var truncated = false
    var hasWebContent = false
    /// For each record the bare group it is directly in.
    var bareGroups: [BareGroup?] = []
    /// Records whose selection the app was already asked for: each read is a call into the app.
    var askedSelection: Set<Int> = []

    /// `parent` is the listed element this one is directly inside, with its place in `records`;
    /// `holder` is the id of the nearest listed one, also through bare groups.
    func visit(_ element: RawElement, depth: Int, nesting: Int, isInWebArea: Bool, parent: (RawElement, Int)?, holder: String?,
               bareGroup: BareGroup?, clip outer: Rect?, limit: Int) {
        if records.count >= limit || shouldStop() { truncated = true; return }
        let subrole = element.subrole
        let role = listedRole(role: element.role, subrole: subrole)
        let isSecure = subrole == secureSubrole
        let label = clip(element.label, maxLength: maxTextLength)
        let valueLength = editableRoles.contains(role) ? defaultMaxEditableTextLength : maxTextLength
        let value = clip(isSecure ? nil : element.value, maxLength: valueLength)
        let isBareGroup = nesting > 0 && role == "AXGroup" && subrole == nil && label.text == nil && value.text == nil
        var listed: (RawElement, Int)?
        var childHolder = holder
        let ownGroup = isBareGroup ? holder.map { BareGroup(outer: bareGroup, holder: $0) } : nil
        defer {
            if let ownGroup, ownGroup.branches > 0 {
                bareGroup?.branches += 1
                if ownGroup.divides {
                    ownGroup.frame = element.frame
                    if shouldStop() { truncated = true }
                }
            }
        }
        if !isBareGroup {
            let record = ElementRecord(
                id: "e\(records.count + 1)", parent: holder, role: role, label: label.text,
                value: value.text, enabled: element.enabled,
                frame: element.frame, secure: isSecure, clipped: label.clipped || value.clipped,
                selected: selectableRoles.contains(role) && element.selected,
                dialog: role == "AXSheet" || subrole.map(dialogSubroles.contains) == true ? true : nil)
            // Stopped part-way through this element: it may be half read, so leave it out.
            if shouldStop() { truncated = true; return }
            records.append(record)
            bareGroups.append(bareGroup)
            bareGroup?.branches += 1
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
        var inner = outer
        if onlyVisible && clippingRoles.contains(role) {
            let frame = element.frame
            inner = outer.map { visiblePart(of: frame, within: [$0]) ?? $0 } ?? frame
        }
        let isLongList = onlyVisible && longRoles.contains(role)
        let limit = isLongList ? min(limit, records.count + maxInOneList) : limit
        for child in children {
            if records.count >= limit || shouldStop() { truncated = true; return }
            if onlyVisible, let inner, isOutOfView(child.frame, inner) { truncated = true; continue }
            visit(child, depth: isBareGroup ? depth : depth + 1, nesting: nesting + 1,
                  isInWebArea: isInWebArea || role == webAreaRole, parent: listed, holder: childHolder,
                  bareGroup: ownGroup, clip: inner, limit: limit)
        }
    }
    visit(root, depth: 0, nesting: 0, isInWebArea: false, parent: nil, holder: nil, bareGroup: nil, clip: nil, limit: maxElements)
    let groups = numberGroups(of: &records, in: bareGroups)
    return Listing(records: records, groups: groups, truncated: truncated, hasWebContent: hasWebContent)
}

/// Whether nothing of it shows. Something without a size can still hold things that do.
private func isOutOfView(_ frame: Rect, _ clip: Rect) -> Bool {
    frame.width > 1 && frame.height > 1 && visiblePart(of: frame, within: [clip]) == nil
}

/// Gives the groups that tell something their ids, in reading order, and each record its group.
private func numberGroups(of records: inout [ElementRecord], in bareGroups: [BareGroup?]) -> [GroupRecord] {
    var groups: [GroupRecord] = []
    func id(of group: BareGroup) -> String {
        if let id = group.id { return id }
        let parent = group.outer?.nearestDividing.map(id) ?? group.holder
        let record = GroupRecord(id: "g\(groups.count + 1)", parent: parent, frame: group.frame ?? Rect(x: 0, y: 0, width: 0, height: 0))
        groups.append(record)
        group.id = record.id
        return record.id
    }
    for index in records.indices { records[index].group = bareGroups[index]?.nearestDividing.map(id) }
    return groups
}
