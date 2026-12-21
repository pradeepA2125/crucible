import Foundation

public struct Rect: Codable, Equatable {
    public var x: Double, y: Double, width: Double, height: Double
    public init(x: Double, y: Double, width: Double, height: Double) {
        self.x = x; self.y = y; self.width = width; self.height = height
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
    public init(id: String, role: String, label: String?, value: String?, enabled: Bool, frame: Rect, secure: Bool) {
        self.id = id; self.role = role; self.label = label; self.value = value
        self.enabled = enabled; self.frame = frame; self.secure = secure
    }
}

public let secureSubrole = "AXSecureTextField"
public let defaultMaxElements = 400
public let defaultMaxDepth = 30

/// Depth-first walk. A secure field is reported but its value is never read into a record,
/// so a password cannot reach the model whatever the caller does with the result.
public func serialize(root: RawElement, maxElements: Int, maxDepth: Int) -> (records: [ElementRecord], truncated: Bool) {
    var records: [ElementRecord] = []
    var truncated = false

    func visit(_ element: RawElement, depth: Int) {
        if records.count >= maxElements { truncated = true; return }
        let isSecure = element.subrole == secureSubrole
        records.append(ElementRecord(
            id: "e\(records.count + 1)", role: element.role, label: element.label,
            value: isSecure ? nil : element.value, enabled: element.enabled,
            frame: element.frame, secure: isSecure))
        let children = element.children
        if children.isEmpty { return }
        if depth >= maxDepth { truncated = true; return }
        for child in children {
            if records.count >= maxElements { truncated = true; return }
            visit(child, depth: depth + 1)
        }
    }
    visit(root, depth: 0)
    return (records, truncated)
}
