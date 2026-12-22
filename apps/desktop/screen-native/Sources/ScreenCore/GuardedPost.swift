import Foundation

/// Why Crucible must not go on, whatever it is doing, or nil. The takeover is read last.
public func interruption(isSecureInputOn: () -> Bool, isAllowed: () -> Bool) -> ActionRefusal? {
    let isSecure = isSecureInputOn()
    if !isAllowed() { return ActionRefusal(reason: .paused, sentence: "Crucible is paused, so it didn't go on.") }
    return isSecure
        ? ActionRefusal(reason: .secureInput, sentence: "A password is being entered, so Crucible didn't go on.") : nil
}

/// Polls until `isDone`; false when that takes longer than `seconds`. Throws what interrupts it.
public func waitUntil(seconds: TimeInterval, now: () -> Date = Date.init, sleep: (TimeInterval) -> Void = Thread.sleep(forTimeInterval:),
                      interruption: () -> ActionRefusal?, isDone: () -> Bool) throws -> Bool {
    let deadline = now().addingTimeInterval(seconds)
    while !isDone() {
        if let refusal = interruption() { throw refusal }
        if now() >= deadline { return false }
        sleep(0.05)
    }
    return true
}

/// Runs `post` only when nothing speaks against it, with the checks in the order that matters: the
/// ones that ask an app can take a second each, so whether the user took over is read after them,
/// as the very last thing. A takeover is also the reason given when a check fails because of it.
public func guardedPost(slowChecks: () throws -> Void, quickChecks: () throws -> Void, isSecureInputOn: () -> Bool,
                        isAllowed: () -> Bool, post: () throws -> Void) throws {
    func interrupted() -> ActionRefusal? { interruption(isSecureInputOn: isSecureInputOn, isAllowed: isAllowed) }
    do {
        try slowChecks()
        try quickChecks()
    } catch {
        throw interrupted() ?? error
    }
    if let refusal = interrupted() { throw refusal }
    try post()
}
