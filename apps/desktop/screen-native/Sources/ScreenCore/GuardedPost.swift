import Foundation

/// Runs `post` only when nothing speaks against it, with the checks in the order that matters: the
/// ones that ask an app can take a second each, so whether the user took over is read after them,
/// as the very last thing. A takeover is also the reason given when a check fails because of it.
public func guardedPost(slowChecks: () throws -> Void, quickChecks: () throws -> Void, isSecureInputOn: () -> Bool,
                        isAllowed: () -> Bool, post: () throws -> Void) throws {
    func interruption() -> ActionRefusal? {
        let isSecure = isSecureInputOn()
        if !isAllowed() { return ActionRefusal(reason: .paused, sentence: "Crucible is paused, so it didn't go on.") }
        return isSecure
            ? ActionRefusal(reason: .secureInput, sentence: "A password is being entered, so Crucible didn't go on.") : nil
    }
    do {
        try slowChecks()
        try quickChecks()
    } catch {
        throw interruption() ?? error
    }
    if let refusal = interruption() { throw refusal }
    try post()
}
