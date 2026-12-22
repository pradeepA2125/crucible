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
    var frame: Rect { get }
    var children: [RawElement] { get }
}

public struct ElementRecord: Codable, Equatable {
    public var id: String
    public var role: String
    public var label: String?
    public var value: String?
    public var enabled: Bool
    public var frame: Rect
    public var secure: Bool
    /// True when `label` or `value` was cut to `defaultMaxTextLength` characters.
    public var clipped: Bool
    public init(id: String, role: String, label: String?, value: String?, enabled: Bool, frame: Rect, secure: Bool, clipped: Bool = false) {
        self.id = id; self.role = role; self.label = label; self.value = value
        self.enabled = enabled; self.frame = frame; self.secure = secure; self.clipped = clipped
    }
}

public let secureSubrole = "AXSecureTextField"
public let defaultMaxElements = 400
public let defaultMaxDepth = 30
/// A text editor's value can be a whole document; one element must not carry megabytes.
public let defaultMaxTextLength = 1500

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

/// Depth-first walk. A secure field is reported but its value and what is inside it are never read,
/// so a password cannot reach the model whatever the caller does with the result.
public func serialize(root: RawElement, maxElements: Int, maxDepth: Int,
                      maxTextLength: Int = defaultMaxTextLength,
                      shouldStop: () -> Bool = { false }) -> (records: [ElementRecord], truncated: Bool) {
    var records: [ElementRecord] = []
    var truncated = false

    func visit(_ element: RawElement, depth: Int) {
        if records.count >= maxElements || shouldStop() { truncated = true; return }
        let isSecure = element.subrole == secureSubrole
        let label = clip(element.label, maxLength: maxTextLength)
        let value = clip(isSecure ? nil : element.value, maxLength: maxTextLength)
        let record = ElementRecord(
            id: "e\(records.count + 1)", role: element.role, label: label.text,
            value: value.text, enabled: element.enabled,
            frame: element.frame, secure: isSecure, clipped: label.clipped || value.clipped)
        // Stopped part-way through this element: it may be half read, so leave it out.
        if shouldStop() { truncated = true; return }
        records.append(record)
        if isSecure { return }
        let children = element.children
        if children.isEmpty {
            // None, or the read that would have listed them was not answered.
            if shouldStop() { truncated = true }
            return
        }
        if depth >= maxDepth { truncated = true; return }
        for child in children {
            if records.count >= maxElements || shouldStop() { truncated = true; return }
            visit(child, depth: depth + 1)
        }
    }
    visit(root, depth: 0)
    return (records, truncated)
}
