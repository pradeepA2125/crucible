import Foundation

public struct InstalledApp: Equatable {
    public var name: String, bundleId: String?, path: String
    public init(name: String, bundleId: String?, path: String) {
        self.name = name; self.bundleId = bundleId; self.path = path
    }
}

/// The app with exactly this name or bundle id, in any capitals; the first of `apps` wins. An app
/// without a bundle id is skipped: it can't be checked against the apps Crucible stays out of.
public func installedApp(_ query: String, in apps: [InstalledApp]) -> InstalledApp? {
    var wanted = query.trimmingCharacters(in: .whitespaces).lowercased()
    if wanted.hasSuffix(".app") { wanted.removeLast(4) }
    return apps.first { $0.bundleId != nil && ($0.name.lowercased() == wanted || $0.bundleId?.lowercased() == wanted) }
}

/// Why an app that is already running may not be brought up, or nil. Its bundle id can't tell a
/// development copy of Crucible, which runs in Electron's own bundle; its process does.
public func openingRefusal(bundleId: String?, runningPids: [Int32], refusals: RefusalList) -> ActionRefusal? {
    runningPids.lazy.compactMap { refusals.actingReason(bundleId: bundleId, pid: $0) }.first
        .map { ActionRefusal(reason: .refused, sentence: $0) }
}
