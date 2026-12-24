import AppKit
import Carbon
import ScreenCore

/// Every event the helper posts carries this, so the takeover monitor can tell it from the user's.
let postedEventTag: Int64 = 0x43525543

/// Counts changes of the keyboard layout, so a key chosen for one layout isn't sent under another.
/// macOS can switch it with the app in front.
final class LayoutWatch: NSObject {
    private let lock = NSLock()
    private var changes = 0

    /// Call on the main thread, where the notifications then arrive.
    func start() {
        // Distributed notifications are held back from an app that isn't active, which this one never is.
        DistributedNotificationCenter.default().addObserver(
            self, selector: #selector(layoutChanged), name: Notification.Name(kTISNotifySelectedKeyboardInputSourceChanged as String),
            object: nil, suspensionBehavior: .deliverImmediately)
    }

    var version: Int {
        lock.lock()
        defer { lock.unlock() }
        return changes
    }

    @objc private func layoutChanged() {
        lock.lock()
        defer { lock.unlock() }
        changes += 1
    }
}

/// `layout` is the version of the layout it was looked up in; nil for a key that is the same in all.
struct ResolvedKey {
    let code: CGKeyCode
    let layout: Int?
}

/// Events that only have to be sent. They are made before the last checks: making them can wait for
/// the main thread or fail, and nothing may come between the checks and the sending.
struct ReadyInput {
    fileprivate let send: () -> Void
    func post() { send() }
}

/// Makes input events. Its own source: keys the user is holding don't mix into them.
///
/// Nil means macOS didn't make the event.
struct EventPoster {
    private let source: CGEventSource
    private let layout: LayoutWatch

    init?(layout: LayoutWatch) {
        guard let source = CGEventSource(stateID: .privateState) else { return nil }
        source.userData = postedEventTag
        self.source = source
        self.layout = layout
    }

    /// Text and keys go to one process, not to whatever has the keyboard: when the user or a
    /// notification brings another app forward at the last moment, nothing reaches that app.
    func typing(_ step: TypingStep, to pid: pid_t) -> ReadyInput? {
        switch step {
        case let .text(text): return key(0, text: text, flags: [], to: pid)
        // Never a plain Return, which sends in most chat boxes.
        case .lineBreak: return key(CGKeyCode(kVK_Return), text: nil, flags: .maskShift, to: pid)
        }
    }

    /// Nil when the current layout has no such key. Look it up with the app in front.
    func resolve(_ key: KeyChord.Key) -> ResolvedKey? {
        if let code = fixedKeyCode(key) { return ResolvedKey(code: code, layout: nil) }
        // The input source functions are for the main thread; acting happens on another. A change is
        // noted there too, so the version belongs to the layout that is read.
        return DispatchQueue.main.sync {
            letterKeyCode(key.rawValue).map { ResolvedKey(code: $0, layout: layout.version) }
        }
    }

    func isCurrent(_ key: ResolvedKey) -> Bool { key.layout == nil || key.layout == layout.version }

    func chord(_ chord: KeyChord, key resolved: ResolvedKey, to pid: pid_t) -> ReadyInput? {
        var flags: CGEventFlags = []
        if chord.command { flags.insert(.maskCommand) }
        if chord.shift { flags.insert(.maskShift) }
        return key(resolved.code, text: nil, flags: flags, to: pid)
    }

    private func key(_ code: CGKeyCode, text: String?, flags: CGEventFlags, to pid: pid_t) -> ReadyInput? {
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false) else { return nil }
        for event in [down, up] {
            // Arrow and paging keys come with these two set.
            event.flags = event.flags.intersection([.maskNumericPad, .maskSecondaryFn]).union(flags)
            if let text {
                let units = Array(text.utf16)
                event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
            }
        }
        return ReadyInput {
            down.postToPid(pid)
            up.postToPid(pid)
        }
    }

    /// The mouse goes through the system: apps ignore clicks and wheel events sent to the process.
    func mouse(_ type: CGEventType, at point: CGPoint) -> CGEvent? {
        let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point, mouseButton: .left)
        event?.flags = []
        event?.setIntegerValueField(.mouseEventClickState, value: 1)
        return event
    }

    func click(at point: CGPoint) -> ReadyInput? {
        guard let down = mouse(.leftMouseDown, at: point), let up = mouse(.leftMouseUp, at: point) else { return nil }
        return ReadyInput {
            down.post(tap: .cghidEventTap)
            up.post(tap: .cghidEventTap)
        }
    }

    func scroll(at point: CGPoint, by delta: ScrollDelta) -> ReadyInput? {
        guard let event = CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2,
                                  wheel1: delta.vertical, wheel2: delta.horizontal, wheel3: 0) else { return nil }
        event.flags = []
        event.location = point
        return ReadyInput { event.post(tap: .cghidEventTap) }
    }
}

private func fixedKeyCode(_ key: KeyChord.Key) -> CGKeyCode? {
    switch key {
    case .return: return CGKeyCode(kVK_Return)
    case .escape: return CGKeyCode(kVK_Escape)
    case .tab: return CGKeyCode(kVK_Tab)
    case .space: return CGKeyCode(kVK_Space)
    case .up: return CGKeyCode(kVK_UpArrow)
    case .down: return CGKeyCode(kVK_DownArrow)
    case .left: return CGKeyCode(kVK_LeftArrow)
    case .right: return CGKeyCode(kVK_RightArrow)
    case .pageup: return CGKeyCode(kVK_PageUp)
    case .pagedown: return CGKeyCode(kVK_PageDown)
    case .home: return CGKeyCode(kVK_Home)
    case .end: return CGKeyCode(kVK_End)
    case .delete: return CGKeyCode(kVK_Delete)
    case .a, .d, .f, .k, .l, .n, .r, .t, .z: return nil
    }
}

/// The key that gives this letter with ⌘ in the user's layout. Apps read the letter, not the key: on
/// a French keyboard the key that is A on an American one gives ⌘Q.
private func letterKeyCode(_ letter: String) -> CGKeyCode? {
    guard let input = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue(),
          let property = TISGetInputSourceProperty(input, kTISPropertyUnicodeKeyLayoutData) else { return nil }
    let data = Unmanaged<CFData>.fromOpaque(property).takeUnretainedValue() as Data
    return data.withUnsafeBytes { bytes in
        guard let layout = bytes.bindMemory(to: UCKeyboardLayout.self).baseAddress else { return nil }
        return (CGKeyCode(0)..<128).first { code in
            var deadKeys: UInt32 = 0, length = 0
            var characters = [UniChar](repeating: 0, count: 4)
            let status = UCKeyTranslate(layout, code, UInt16(kUCKeyActionDown), UInt32(cmdKey >> 8), UInt32(LMGetKbdType()),
                                        OptionBits(kUCKeyTranslateNoDeadKeysMask), &deadKeys, characters.count, &length, &characters)
            return status == noErr && String(utf16CodeUnits: characters, count: length) == letter
        }
    }
}
