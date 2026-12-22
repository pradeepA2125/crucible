import Foundation

public enum Request: Equatable {
    case hello(ownPid: Int32)
    case permissions(id: String)
    case apps(id: String)
    case observe(id: String, app: String?, maxElements: Int)
    case point(id: String, rect: Rect, note: String)
    case clear(id: String)
    case invalid(id: String?, error: String)
}

public func decodeRequest(_ line: String) -> Request {
    guard let data = line.data(using: .utf8),
          let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return .invalid(id: nil, error: "That request was not valid JSON.")
    }
    let id = object["id"] as? String
    guard let type = object["type"] as? String else {
        return .invalid(id: id, error: "The request has no type.")
    }
    func requireId() -> String? { id }
    switch type {
    case "hello":
        // Nothing descends from pid 0 or 1 in the ancestry lookup, so refusing them keeps
        // Crucible's own process tree recognisable.
        guard let pid = (object["ownPid"] as? Int).flatMap(Int32.init(exactly:)), pid > 1 else {
            return .invalid(id: id, error: "The hello request has no usable ownPid.")
        }
        return .hello(ownPid: pid)
    case "permissions", "apps", "observe", "point", "clear":
        guard let id = requireId() else {
            return .invalid(id: nil, error: "The \(type) request has no id.")
        }
        if type == "permissions" { return .permissions(id: id) }
        if type == "apps" { return .apps(id: id) }
        if type == "clear" { return .clear(id: id) }
        if type == "point" {
            guard let rect = decodeRect(object["rect"]) else {
                return .invalid(id: id, error: "The point request has no usable rect.")
            }
            guard let note = object["note"] as? String else {
                return .invalid(id: id, error: "The point request has no note.")
            }
            return .point(id: id, rect: rect, note: note)
        }
        let cap = (object["maxElements"] as? Int).map { max(1, min($0, defaultMaxElements)) } ?? defaultMaxElements
        let app = (object["app"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        return .observe(id: id, app: app, maxElements: cap)
    default:
        return .invalid(id: id, error: "Unknown request type: \(type).")
    }
}

/// A request's rect is `{x, y, w, h}` and must have a size.
private func decodeRect(_ value: Any?) -> Rect? {
    guard let object = value as? [String: Any],
          let x = object["x"] as? Double, let y = object["y"] as? Double,
          let width = object["w"] as? Double, let height = object["h"] as? Double,
          width > 0, height > 0 else { return nil }
    return Rect(x: x, y: y, width: width, height: height)
}

public struct AppInfo: Codable, Equatable {
    public var name: String, bundleId: String?, pid: Int32, frontmost: Bool, refused: Bool
    public init(name: String, bundleId: String?, pid: Int32, frontmost: Bool, refused: Bool) {
        self.name = name; self.bundleId = bundleId; self.pid = pid; self.frontmost = frontmost; self.refused = refused
    }
}

public struct AppRef: Codable, Equatable {
    public var name: String, bundleId: String?, pid: Int32
    public init(name: String, bundleId: String?, pid: Int32) { self.name = name; self.bundleId = bundleId; self.pid = pid }
}

public struct WindowInfo: Codable, Equatable {
    public var title: String?, frame: Rect
    public init(title: String?, frame: Rect) { self.title = title; self.frame = frame }
}

public enum Response: Encodable {
    case ready
    case permissions(id: String, accessibility: Bool)
    case apps(id: String, apps: [AppInfo])
    case observation(id: String, app: AppRef, window: WindowInfo, elements: [ElementRecord], truncated: Bool)
    case pointed(id: String)
    case cleared(id: String)
    case error(id: String?, error: String)

    private enum Keys: String, CodingKey { case type, id, version, accessibility, apps, app, window, elements, truncated, error }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        switch self {
        case .ready:
            try c.encode("ready", forKey: .type); try c.encode(1, forKey: .version)
        case let .permissions(id, accessibility):
            try c.encode("permissions", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(accessibility, forKey: .accessibility)
        case let .apps(id, apps):
            try c.encode("apps", forKey: .type); try c.encode(id, forKey: .id); try c.encode(apps, forKey: .apps)
        case let .observation(id, app, window, elements, truncated):
            try c.encode("observation", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(app, forKey: .app); try c.encode(window, forKey: .window)
            try c.encode(elements, forKey: .elements); try c.encode(truncated, forKey: .truncated)
        case let .pointed(id):
            try c.encode("pointed", forKey: .type); try c.encode(id, forKey: .id)
        case let .cleared(id):
            try c.encode("cleared", forKey: .type); try c.encode(id, forKey: .id)
        case let .error(id, error):
            try c.encode("error", forKey: .type); try c.encodeIfPresent(id, forKey: .id)
            try c.encode(error, forKey: .error)
        }
    }

    private var id: String? {
        switch self {
        case .ready: return nil
        case let .permissions(id, _), let .apps(id, _), let .observation(id, _, _, _, _),
             let .pointed(id), let .cleared(id): return id
        case let .error(id, _): return id
        }
    }

    public func line() -> String { encodedLine(self, id: id) }
}

/// `value` as one JSON line. When it can't be encoded, an error that keeps the request's id:
/// without the id the app could not match it and would wait for its time limit.
func encodedLine(_ value: some Encodable, id: String?) -> String {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    if let data = try? encoder.encode(value) { return String(decoding: data, as: UTF8.self) }
    let fallback = Response.error(id: id, error: "Could not encode the answer.")
    guard let data = try? encoder.encode(fallback) else { return #"{"type":"error","error":"Could not encode the answer."}"# }
    return String(decoding: data, as: UTF8.self)
}
