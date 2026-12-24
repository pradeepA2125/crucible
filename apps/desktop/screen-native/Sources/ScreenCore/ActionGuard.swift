import Foundation

/// The window the last look saw, and that look's number.
public struct ActionTarget: Equatable {
    public var pid: Int32, windowTitle: String?, windowFrame: Rect, observation: Int
    public init(pid: Int32, windowTitle: String?, windowFrame: Rect, observation: Int) {
        self.pid = pid; self.windowTitle = windowTitle; self.windowFrame = windowFrame; self.observation = observation
    }
}

public struct ActionRefusal: Error, Equatable {
    public enum Reason: String {
        case paused, windowChanged = "window_changed", secureInput = "secure_input", refused, gone,
             notPossible = "not_possible"
    }
    public let reason: Reason
    public let sentence: String
    public init(reason: Reason, sentence: String) { self.reason = reason; self.sentence = sentence }
}

private let windowChanged = ActionRefusal(
    reason: .windowChanged, sentence: "The window changed since Crucible looked, so it did nothing.")

/// Why `action` may not be carried out now, or nil. `bundleId` is that of the app acted on: the one
/// to open, or else the target's. `front` is the front window with the title Accessibility gives it.
public func actionRefusal(_ action: ScreenAction, target: ActionTarget?, latestObservation: Int,
                          front: ScreenWindow?, isSecureInputOn: Bool, isHalted: Bool,
                          refusals: RefusalList, bundleId: String?) -> ActionRefusal? {
    if isHalted {
        return ActionRefusal(reason: .paused, sentence: "Crucible is paused, so it did nothing.")
    }
    if isSecureInputOn {
        return ActionRefusal(reason: .secureInput, sentence: "A password is being entered, so Crucible did nothing.")
    }
    if case .open = action {
        // Opening looks at no window, and the app has no process yet.
        guard bundleId != nil else {
            return ActionRefusal(reason: .notPossible, sentence: "Crucible couldn't find that app.")
        }
        // An app Crucible only reads may be opened, to read it.
        return refusals.reason(bundleId: bundleId, pid: 0).map { ActionRefusal(reason: .refused, sentence: $0) }
    }
    guard let target else {
        return ActionRefusal(reason: .gone, sentence: "Crucible has to look at the app before it acts.")
    }
    let ownerName = front?.pid == target.pid ? front?.ownerName : nil
    if let reason = refusals.actingReason(bundleId: bundleId, pid: target.pid, ownerName: ownerName) {
        return ActionRefusal(reason: .refused, sentence: reason)
    }
    // Without an identity the app can't be checked against the list.
    if bundleId == nil {
        return ActionRefusal(reason: .refused, sentence: "Crucible can't tell which app that is, so it won't act in it.")
    }
    guard target.observation == latestObservation, let front, front.pid == target.pid,
          front.title == target.windowTitle,
          front.frame.x == target.windowFrame.x, front.frame.y == target.windowFrame.y else {
        return windowChanged
    }
    return nil
}
