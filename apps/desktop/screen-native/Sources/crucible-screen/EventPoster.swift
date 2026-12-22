import AppKit
import Carbon
import ScreenCore

/// Every event the helper posts carries this, so the takeover monitor can tell it from the user's.
let postedEventTag: Int64 = 0x43525543

/// Posts input events. Its own source: keys the user is holding don't mix into them.
struct EventPoster {
    private let source: CGEventSource

    init?() {
        guard let source = CGEventSource(stateID: .privateState) else { return nil }
        source.userData = postedEventTag
        self.source = source
    }

    /// Text and keys go to one process, not to whatever has the keyboard: when the user or a
    /// notification brings another app forward at the last moment, nothing reaches that app.
    func type(_ step: TypingStep, to pid: pid_t) {
        switch step {
        case let .text(text):
            key(0, text: text, flags: [], to: pid)
        case .lineBreak:
            // Never a plain Return, which sends in most chat boxes.
            key(CGKeyCode(kVK_Return), text: nil, flags: .maskShift, to: pid)
        }
    }

    /// False when the user's keyboard layout has no key for it.
    func press(_ chord: KeyChord, to pid: pid_t) -> Bool {
        guard let code = keyCode(chord.key) else { return false }
        var flags: CGEventFlags = []
        if chord.command { flags.insert(.maskCommand) }
        if chord.shift { flags.insert(.maskShift) }
        key(code, text: nil, flags: flags, to: pid)
        return true
    }

    private func key(_ code: CGKeyCode, text: String?, flags: CGEventFlags, to pid: pid_t) {
        for isDown in [true, false] {
            guard let event = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: isDown) else { continue }
            // Arrow and paging keys come with these two set.
            event.flags = event.flags.intersection([.maskNumericPad, .maskSecondaryFn]).union(flags)
            if let text {
                let units = Array(text.utf16)
                event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
            }
            event.postToPid(pid)
        }
    }

    /// The mouse goes through the system: apps ignore clicks and wheel events sent to the process.
    func click(at point: CGPoint) {
        for type in [CGEventType.leftMouseDown, .leftMouseUp] {
            guard let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point,
                                      mouseButton: .left) else { continue }
            event.flags = []
            event.setIntegerValueField(.mouseEventClickState, value: 1)
            event.post(tap: .cghidEventTap)
        }
    }

    func scroll(at point: CGPoint, by delta: ScrollDelta) {
        guard let event = CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2,
                                  wheel1: delta.vertical, wheel2: delta.horizontal, wheel3: 0) else { return }
        event.flags = []
        event.location = point
        event.post(tap: .cghidEventTap)
    }
}

private func keyCode(_ key: KeyChord.Key) -> CGKeyCode? {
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
    case .a, .d, .f, .k, .l, .n, .r, .t, .z:
        // The input source functions are for the main thread; acting happens on another.
        return Thread.isMainThread ? letterKeyCode(key.rawValue) : DispatchQueue.main.sync { letterKeyCode(key.rawValue) }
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
