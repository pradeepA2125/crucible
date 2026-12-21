import Foundation

public struct RefusalList {
    private let ownPid: Int32
    private let ancestry: (Int32) -> [Int32]

    /// `ancestry(pid)` returns the pid followed by its parents, nearest first.
    public init(ownPid: Int32, ancestry: @escaping (Int32) -> [Int32]) {
        self.ownPid = ownPid
        self.ancestry = ancestry
    }

    private static let exact: [String: String] = [
        "com.apple.keychainaccess": "Keychain Access",
        "com.1password.1password": "1Password",
        "com.agilebits.onepassword7": "1Password",
        "com.bitwarden.desktop": "Bitwarden",
        "com.apple.Passwords": "Passwords",
        "com.apple.SecurityAgent": "the system security prompt",
        "com.apple.coreautha": "the system authentication prompt",
        "com.apple.coreservices.uiagent": "a system permission prompt",
        "com.apple.UserNotificationCenter": "a system notification prompt",
    ]

    /// One sentence naming why the app is off limits, or nil when it may be used.
    public func reason(bundleId: String?, pid: Int32) -> String? {
        if let id = bundleId {
            if id == "io.crucible.desktop" || id == "io.crucible.desktop.preview"
                || id.hasPrefix("io.crucible.desktop.helper") || id.hasPrefix("io.crucible.desktop.preview.helper") {
                return "Crucible can't look at or control itself."
            }
            if let name = RefusalList.exact[id] {
                return "Crucible never looks at or controls \(name)."
            }
        }
        if ancestry(pid).contains(ownPid) {
            return "Crucible can't look at or control itself."
        }
        return nil
    }
}
