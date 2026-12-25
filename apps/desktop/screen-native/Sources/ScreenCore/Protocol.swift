import Foundation

public enum Request: Equatable {
    case hello(ownPid: Int32)
    case permissions(id: String)
    case apps(id: String)
    case observe(id: String, app: String?, maxElements: Int)
    /// `hold`: the highlight stays until it is cleared.
    case point(id: String, rect: Rect, note: String, hold: Bool = false)
    case clear(id: String)
    case act(id: String, observation: Int, action: ScreenAction)
    case drive(id: String, state: DriveState)
    case resume(id: String)
    case halt(id: String)
    case talkKey(id: String, isOn: Bool)
    /// Of the window the last look saw.
    case picture(id: String, observation: Int)
    case askForPictures(id: String)
    /// The whole screen: which windows show, and a picture of each display.
    case view(id: String)
    case invalid(id: String?, error: String)
}

/// `resting`: a task runs, but nothing is acted on. The app doesn't use it today.
public enum DriveState: String, Equatable { case on, resting, off }

/// What the helper says without being asked.
public enum HelperEvent: String, Equatable {
    case userInput = "user_input", escTwice = "esc_twice", secureInput = "secure_input",
         secureInputEnded = "secure_input_ended",
         talkDown = "talk_down", talkUp = "talk_up", talkCancelled = "talk_cancelled"
}

extension TakeoverEvent {
    public var helperEvent: HelperEvent {
        switch self {
        case .userInput: return .userInput
        case .stop: return .escTwice
        }
    }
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
    case "permissions", "apps", "observe", "point", "clear", "act", "drive", "resume", "halt", "talk_key", "picture", "ask_for_pictures", "view":
        guard let id = requireId() else {
            return .invalid(id: nil, error: "The \(type) request has no id.")
        }
        if type == "permissions" { return .permissions(id: id) }
        if type == "apps" { return .apps(id: id) }
        if type == "clear" { return .clear(id: id) }
        if type == "resume" { return .resume(id: id) }
        if type == "halt" { return .halt(id: id) }
        if type == "view" { return .view(id: id) }
        if type == "ask_for_pictures" { return .askForPictures(id: id) }
        if type == "picture" {
            guard let observation = object["observation"] as? Int else {
                return .invalid(id: id, error: "The picture request has no observation.")
            }
            return .picture(id: id, observation: observation)
        }
        if type == "act" { return decodeAct(object, id: id) }
        if type == "talk_key" {
            guard let isOn = object["on"] as? Bool else {
                return .invalid(id: id, error: "The talk_key request doesn't say on or off.")
            }
            return .talkKey(id: id, isOn: isOn)
        }
        if type == "drive" {
            guard let state = (object["state"] as? String).flatMap(DriveState.init(rawValue:)) else {
                return .invalid(id: id, error: "The drive request has no usable state.")
            }
            return .drive(id: id, state: state)
        }
        if type == "point" {
            guard let rect = decodeRect(object["rect"]) else {
                return .invalid(id: id, error: "The point request has no usable rect.")
            }
            guard let note = object["note"] as? String else {
                return .invalid(id: id, error: "The point request has no note.")
            }
            return .point(id: id, rect: rect, note: note, hold: object["hold"] as? Bool ?? false)
        }
        let cap = (object["maxElements"] as? Int).map { max(1, min($0, defaultMaxElements)) } ?? defaultMaxElements
        let app = (object["app"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        return .observe(id: id, app: app, maxElements: cap)
    default:
        return .invalid(id: id, error: "Unknown request type: \(type).")
    }
}

private func decodeAct(_ object: [String: Any], id: String) -> Request {
    guard let observation = object["observation"] as? Int else {
        return .invalid(id: id, error: "The act request has no observation.")
    }
    guard let action = decodeAction(object) else {
        return .invalid(id: id, error: "The act request has no usable action.")
    }
    return .act(id: id, observation: observation, action: action)
}

private func decodeAction(_ object: [String: Any]) -> ScreenAction? {
    func text(_ key: String) -> String? { object[key] as? String }
    let element = text("element").flatMap { $0.isEmpty ? nil : $0 }
    switch text("action") {
    case "press":
        return element.map { .press(element: $0) }
    case "type":
        // Appending is the harmless reading of a request that doesn't say.
        let replace = object["replace"] == nil ? false : object["replace"] as? Bool
        guard let typed = text("text"), let replace else { return nil }
        guard let element else { return object["element"] == nil && !replace ? .typeAtCursor(text: typed) : nil }
        return .type(element: element, text: typed, replace: replace)
    case "key":
        return text("key").flatMap(KeyChord.parse).map { .key($0) }
    case "scroll":
        guard let element, let direction = text("direction").flatMap(ScrollDirection.init(rawValue:)) else { return nil }
        return .scroll(element: element, direction: direction)
    case "click":
        guard let x = object["x"] as? Double, let y = object["y"] as? Double, x.isFinite, y.isFinite else { return nil }
        return .click(x: x, y: y)
    case "drag":
        let places = ["x", "y", "toX", "toY"].compactMap { object[$0] as? Double }.filter(\.isFinite)
        guard places.count == 4 else { return nil }
        return .drag(x: places[0], y: places[1], toX: places[2], toY: places[3])
    case "window":
        return text("state").flatMap(WindowState.init(rawValue:)).map { .window($0) }
    case "open":
        return text("app").flatMap { $0.isEmpty ? nil : .open(app: $0) }
    default:
        return nil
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

public struct DisplayPicture: Codable, Equatable {
    public var png: String, width: Int, height: Int
    public init(png: Data, size: PictureSize) { self.png = png.base64EncodedString(); width = size.width; height = size.height }
}

public enum Response: Encodable {
    case ready
    case permissions(id: String, accessibility: Bool, pictures: Bool)
    case picture(id: String, png: Data, size: PictureSize)
    case askedForPictures(id: String)
    /// `problem`: why there is no picture.
    case view(id: String, windows: [SeenWindow], pictures: [DisplayPicture], problem: String?)
    case apps(id: String, apps: [AppInfo])
    /// `observation` rises with every look, so an action can say which look it was chosen from.
    case observation(id: String, app: AppRef, window: WindowInfo, elements: [ElementRecord],
                     groups: [GroupRecord], truncated: Bool,
                     focused: String?, observation: Int)
    case pointed(id: String)
    case cleared(id: String)
    case acted(id: String, refusal: ActionRefusal?)
    case driving(id: String)
    case resumed(id: String)
    case halted(id: String)
    case talkKey(id: String, isOn: Bool)
    /// `input`: what kind of input a `user_input` was.
    case event(HelperEvent, input: InputKind? = nil)
    case error(id: String?, error: String)

    private enum Keys: String, CodingKey { case type, id, version, accessibility, apps, app, window, elements, groups, truncated, focused, observation, ok, reason, sentence, event, input, on, error, pictures, png, width, height, windows, problem }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        switch self {
        case .ready:
            try c.encode("ready", forKey: .type); try c.encode(1, forKey: .version)
        case let .permissions(id, accessibility, pictures):
            try c.encode(pictures, forKey: .pictures)
            try c.encode("permissions", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(accessibility, forKey: .accessibility)
        case let .picture(id, png, size):
            try c.encode("picture", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(png.base64EncodedString(), forKey: .png)
            try c.encode(size.width, forKey: .width); try c.encode(size.height, forKey: .height)
        case let .view(id, windows, pictures, problem):
            try c.encode("view", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(windows, forKey: .windows); try c.encode(pictures, forKey: .pictures)
            try c.encodeIfPresent(problem, forKey: .problem)
        case let .askedForPictures(id):
            try c.encode("asked_for_pictures", forKey: .type); try c.encode(id, forKey: .id)
        case let .apps(id, apps):
            try c.encode("apps", forKey: .type); try c.encode(id, forKey: .id); try c.encode(apps, forKey: .apps)
        case let .observation(id, app, window, elements, groups, truncated, focused, observation):
            try c.encode("observation", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(app, forKey: .app); try c.encode(window, forKey: .window)
            try c.encode(elements, forKey: .elements); try c.encode(groups, forKey: .groups); try c.encode(truncated, forKey: .truncated)
            try c.encodeIfPresent(focused, forKey: .focused); try c.encode(observation, forKey: .observation)
        case let .pointed(id):
            try c.encode("pointed", forKey: .type); try c.encode(id, forKey: .id)
        case let .cleared(id):
            try c.encode("cleared", forKey: .type); try c.encode(id, forKey: .id)
        case let .acted(id, refusal):
            try c.encode("acted", forKey: .type); try c.encode(id, forKey: .id)
            try c.encode(refusal == nil, forKey: .ok)
            try c.encodeIfPresent(refusal?.reason.rawValue, forKey: .reason)
            try c.encodeIfPresent(refusal?.sentence, forKey: .sentence)
        case let .driving(id):
            try c.encode("driving", forKey: .type); try c.encode(id, forKey: .id)
        case let .resumed(id):
            try c.encode("resumed", forKey: .type); try c.encode(id, forKey: .id)
        case let .halted(id):
            try c.encode("halted", forKey: .type); try c.encode(id, forKey: .id)
        case let .talkKey(id, isOn):
            try c.encode("talk_key", forKey: .type); try c.encode(id, forKey: .id); try c.encode(isOn, forKey: .on)
        case let .event(event, input):
            try c.encode("event", forKey: .type); try c.encode(event.rawValue, forKey: .event)
            try c.encodeIfPresent(input?.rawValue, forKey: .input)
        case let .error(id, error):
            try c.encode("error", forKey: .type); try c.encodeIfPresent(id, forKey: .id)
            try c.encode(error, forKey: .error)
        }
    }

    private var id: String? {
        switch self {
        case .ready, .event: return nil
        case let .permissions(id, _, _), let .picture(id, _, _), let .askedForPictures(id), let .view(id, _, _, _), let .apps(id, _), let .observation(id, _, _, _, _, _, _, _),
             let .pointed(id), let .cleared(id), let .acted(id, _), let .driving(id), let .resumed(id),
             let .halted(id), let .talkKey(id, _): return id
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
