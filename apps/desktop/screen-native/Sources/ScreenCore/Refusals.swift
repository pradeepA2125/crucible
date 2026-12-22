import Foundation

public struct RefusalList {
    private let ownPid: Int32
    private let ancestry: (Int32) -> [Int32]

    /// `ancestry(pid)` returns the pid followed by its parents, nearest first.
    public init(ownPid: Int32, ancestry: @escaping (Int32) -> [Int32]) {
        self.ownPid = ownPid
        self.ancestry = ancestry
    }

    /// By lowercased bundle id: the same app can be published with different capitals.
    private static let exact: [String: String] = Dictionary(uniqueKeysWithValues: named.map { ($0.lowercased(), $1) })

    private static let named: [String: String] = [
        "com.apple.keychainaccess": "Keychain Access",
        "com.1password.1password": "1Password",
        "com.agilebits.onepassword7": "1Password",
        "com.bitwarden.desktop": "Bitwarden",
        "com.apple.Passwords": "Passwords",
        "com.dashlane.dashlanephonefinal": "Dashlane",
        "com.lastpass.LastPass": "LastPass",
        "com.lastpass.lastpassmacdesktop": "LastPass",
        "com.nordsec.nordpass": "NordPass",
        "com.keepersecurity.passwordmanager": "Keeper",
        "com.callpod.keepermac.lite": "Keeper",
        "me.proton.pass.electron": "Proton Pass",
        "in.sinew.Enpass-Desktop": "Enpass",
        "com.SiberSystems.RoboForm": "RoboForm",
        "com.sibersystems.RoboFormMac": "RoboForm",
        "org.keepassxc.keepassxc": "KeePassXC",
        "com.markmcguill.strongbox": "Strongbox",
        "com.markmcguill.strongbox.pro": "Strongbox",
        "com.markmcguill.strongbox.mac": "Strongbox",
        "com.markmcguill.strongbox.mac.pro": "Strongbox",
        "com.markmcguill.strongbox.graphene": "Strongbox",
        "com.keepassium.ios": "KeePassium",
        "com.keepassium.ios.pro": "KeePassium",
        "com.hicknhacksoftware.MacPass": "MacPass",
        "net.antelle.keeweb": "KeeWeb",
        "pw.buttercup.desktop": "Buttercup",
        "app.padloc": "Padloc",
        "design.codeux.authpass": "AuthPass",
        "com.outercorner.Secrets": "Secrets",
        "app.elpass.macos": "Elpass",
        "com.apple.SecurityAgent": "the system security prompt",
        "com.apple.LocalAuthentication.UIAgent": "the system authentication prompt",
        // Not the installed bundle on macOS 26 (that is the line above); kept as well.
        "com.apple.coreautha": "the system authentication prompt",
        "com.apple.coreservices.uiagent": "a system permission prompt",
        "com.apple.UserNotificationCenter": "a system notification prompt",
    ]

    /// The same system prompts by process name, lowercased: the system can fail to give a bundle id for them.
    private static let systemProcesses: [String: String] = [
        "securityagent": "the system security prompt",
        "coreautha": "the system authentication prompt",
        "coreservicesuiagent": "a system permission prompt",
        "usernotificationcenter": "a system notification prompt",
    ]

    /// One sentence naming why the app is off limits, or nil when it may be used. `ownerName` is
    /// the process name the window list gives. An app with neither name nor bundle id is not
    /// refused for that alone: the Window Server's windows, which lie over every app, have no bundle id.
    public func reason(bundleId: String?, pid: Int32, ownerName: String? = nil) -> String? {
        if isCrucible(bundleId: bundleId, pid: pid) { return "Crucible can't look at or control itself." }
        let name = bundleId.flatMap { RefusalList.exact[$0.lowercased()] }
            ?? ownerName.flatMap { RefusalList.systemProcesses[$0.lowercased()] }
        return name.map { "Crucible never looks at or controls \($0)." }
    }

    /// Apps that run whatever is typed into them, and the system's settings. They may be read.
    private static let readOnly: [String: String] = Dictionary(uniqueKeysWithValues: [
        ("com.apple.Terminal", "Terminal"),
        ("com.googlecode.iterm2", "iTerm"),
        ("dev.warp.Warp-Stable", "Warp"),
        ("com.mitchellh.ghostty", "Ghostty"),
        ("net.kovidgoyal.kitty", "kitty"),
        ("org.alacritty", "Alacritty"),
        ("com.github.wez.wezterm", "WezTerm"),
        ("com.microsoft.VSCode", "Visual Studio Code"),
        ("com.microsoft.VSCodeInsiders", "Visual Studio Code"),
        ("com.todesktop.230313mzl4w4u92", "Cursor"),
        ("com.exafunction.windsurf", "Windsurf"),
        ("dev.zed.Zed", "Zed"),
        ("com.sublimetext.3", "Sublime Text"),
        ("com.sublimetext.4", "Sublime Text"),
        ("com.apple.dt.Xcode", "Xcode"),
        ("com.google.android.studio", "Android Studio"),
        ("com.ibm.software.bob", "IBM Bob"),
        ("com.apple.ScriptEditor2", "Script Editor"),
        ("com.apple.Automator", "Automator"),
        ("com.apple.systempreferences", "System Settings"),
    ].map { ($0.0.lowercased(), $0.1) })

    /// Why the app may not be acted in, or nil: the reason it may not even be looked at, else that
    /// it is one Crucible only reads.
    public func actingReason(bundleId: String?, pid: Int32, ownerName: String? = nil) -> String? {
        if let reason = reason(bundleId: bundleId, pid: pid, ownerName: ownerName) { return reason }
        let id = bundleId?.lowercased()
        let name = id.flatMap { RefusalList.readOnly[$0] }
            ?? (id?.hasPrefix("com.jetbrains.") == true ? "JetBrains apps" : nil)
        return name.map { "Crucible only reads \($0). It never clicks or types there." }
    }

    /// This Crucible: the desktop app that said hello, or a process it started.
    func isOwnProcess(_ pid: Int32) -> Bool { ancestry(pid).contains(ownPid) }

    /// This Crucible or another copy of it.
    public func isCrucible(bundleId: String?, pid: Int32) -> Bool {
        let ids = ["io.crucible.desktop", "io.crucible.desktop.preview"]
        return ids.contains { bundleId == $0 || bundleId?.hasPrefix("\($0).helper") == true } || isOwnProcess(pid)
    }
}
