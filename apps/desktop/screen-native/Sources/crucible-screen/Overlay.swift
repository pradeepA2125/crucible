import AppKit
import ScreenCore

/// What is on screen, front to back.
enum WindowList {
    static let unavailable = "Crucible couldn't check what is on screen."

    /// Nil when the list, or an entry in it, can't be read: whoever asks must then refuse, since
    /// a window missing from the list could be one Crucible must stay away from.
    /// Owner names, unlike window titles, need no Screen Recording permission.
    static func onScreen() -> [ScreenWindow]? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] else { return nil }
        var windows: [ScreenWindow] = []
        for info in list {
            guard let pid = (info[kCGWindowOwnerPID as String] as? Int).flatMap(Int32.init(exactly:)),
                  let bounds = info[kCGWindowBounds as String] as? NSDictionary,
                  let frame = CGRect(dictionaryRepresentation: bounds) else { return nil }
            windows.append(ScreenWindow(
                pid: pid, ownerName: info[kCGWindowOwnerName as String] as? String,
                frame: Rect(x: frame.minX, y: frame.minY, width: frame.width, height: frame.height),
                layer: info[kCGWindowLayer as String] as? Int ?? 0,
                alpha: info[kCGWindowAlpha as String] as? Double ?? 1))
        }
        return windows
    }

    /// Why `rect` is off limits, or nil. The helper's own highlight is not counted.
    static func refusalReason(for rect: Rect, refusals: RefusalList) -> String? {
        guard let windows = onScreen() else { return unavailable }
        for window in windowsShown(atCentreOf: rect, frontToBack: windows, excluding: getpid()) {
            let bundleId = NSRunningApplication(processIdentifier: window.pid)?.bundleIdentifier
            if let reason = refusals.reason(bundleId: bundleId, pid: window.pid, ownerName: window.ownerName) { return reason }
        }
        return nil
    }
}

private let accent = NSColor(srgbRed: 0xa8 / 255, green: 0x98 / 255, blue: 0xf0 / 255, alpha: 1)

/// The highlight around `target` and, under it, the note in a pill.
private final class HighlightView: NSView {
    private let target: NSRect
    private let note: String

    init(frame: NSRect, target: NSRect, note: String) {
        self.target = target
        self.note = note
        super.init(frame: frame)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override func draw(_ dirtyRect: NSRect) {
        // The stroke sits outside the target, and stays on screen when the target touches an edge.
        let outline = target.insetBy(dx: -1.5, dy: -1.5).intersection(bounds.insetBy(dx: 1.5, dy: 1.5))
        let path = NSBezierPath(roundedRect: outline, xRadius: 6, yRadius: 6)
        path.lineWidth = 3
        accent.setStroke()
        path.stroke()
        if !note.isEmpty { drawPill(below: outline) }
    }

    private func drawPill(below outline: NSRect) {
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineBreakMode = .byTruncatingTail
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 13, weight: .medium),
            .foregroundColor: NSColor.black,
            .paragraphStyle: paragraph,
        ]
        let text = note.replacingOccurrences(of: "\n", with: " ") as NSString
        let size = text.size(withAttributes: attributes)
        let width = min(ceil(size.width) + 24, 420, bounds.width - 8)
        let height = ceil(size.height) + 10
        let x = min(max(outline.midX - width / 2, 4), bounds.width - width - 4)
        // Above the highlight only when there is no room under it.
        let under = outline.minY - height - 8
        let y = under >= 4 ? under : min(outline.maxY + 8, bounds.height - height - 4)
        let pill = NSRect(x: x, y: y, width: width, height: height)
        accent.setFill()
        NSBezierPath(roundedRect: pill, xRadius: height / 2, yRadius: height / 2).fill()
        text.draw(in: pill.insetBy(dx: 12, dy: 5), withAttributes: attributes)
    }
}

/// One highlight at a time, on a click-through panel per screen it falls on.
final class Overlay {
    private static let lifetime: TimeInterval = 8
    private var panels: [NSPanel] = []
    private var expiry: DispatchWorkItem?

    /// False when `rect` is on no screen, so nothing was drawn.
    func show(_ rect: Rect, note: String) -> Bool {
        clear()
        guard let primary = NSScreen.screens.first else { return false }
        let flipped = appKitRect(fromAX: rect, primaryScreenHeight: primary.frame.height)
        let target = NSRect(x: flipped.x, y: flipped.y, width: flipped.width, height: flipped.height)
        let screens = NSScreen.screens.filter { $0.frame.intersects(target) }
        // The note is shown once, on the screen holding the centre of the target.
        let centre = NSPoint(x: target.midX, y: target.midY)
        let noteScreen = screens.first { $0.frame.contains(centre) } ?? screens.first
        panels = screens.map { screen in
            makePanel(on: screen, target: target, note: screen == noteScreen ? note : "")
        }
        guard !panels.isEmpty else { return false }
        let work = DispatchWorkItem { [weak self] in self?.clear() }
        expiry = work
        DispatchQueue.main.asyncAfter(deadline: .now() + Overlay.lifetime, execute: work)
        return true
    }

    func clear() {
        expiry?.cancel()
        expiry = nil
        panels.forEach { $0.close() }
        panels = []
    }

    private func makePanel(on screen: NSScreen, target: NSRect, note: String) -> NSPanel {
        let panel = NSPanel(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel],
                            backing: .buffered, defer: false)
        panel.isReleasedWhenClosed = false
        // Panels hide while their app is inactive by default, and this app is never active.
        panel.hidesOnDeactivate = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = true
        panel.level = .screenSaver
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.contentView = HighlightView(
            frame: NSRect(origin: .zero, size: screen.frame.size),
            target: target.offsetBy(dx: -screen.frame.minX, dy: -screen.frame.minY),
            note: note)
        panel.orderFrontRegardless()
        return panel
    }
}
