import AppKit
import Carbon
import ScreenCore

/// Carries out one action in the app that was last looked at. Runs on the worker queue only.
///
/// Whatever changes something goes through `guarded`, which checks again right before: another
/// window, the cursor in another field, a password being entered and, last, the user taking over.
struct Actor {
    let control: DriveControl
    let refusals: RefusalList
    let poster: EventPoster
    /// Shows where Crucible acts.
    let mark: (Rect) -> Void

    private static let readSeconds: TimeInterval = 2
    private static let settleSeconds: TimeInterval = 1.5
    /// For macOS to switch the keyboard layout after another app came to the front.
    private static let layoutSettleSeconds: TimeInterval = 0.2
    /// Slow enough that Esc stops a longer text on its way.
    private static let chunkPauseSeconds: TimeInterval = 0.03
    private static let launchSeconds: TimeInterval = 15
    /// An app's tree could loop.
    private static let maxAncestors = 200
    private static let hoverSeconds: TimeInterval = 0.15

    /// Nil when it was done. `look` is nil when nothing was looked at yet.
    func perform(_ action: ScreenAction, look: Look?, observation: Int, latestObservation: Int,
                 permit: DriveControl.Permit?) -> ActionRefusal? {
        let step = Step(action: action, permit: permit, look: look, observation: observation, latestObservation: latestObservation)
        do {
            if case let .open(app) = action { try open(app, step) } else { try act(step) }
            return nil
        } catch let refusal as ActionRefusal {
            return refusal
        } catch {
            return impossible("Crucible couldn't do that.")
        }
    }

    private struct Step {
        let action: ScreenAction
        let permit: DriveControl.Permit?
        let look: Look?
        let observation: Int
        let latestObservation: Int
    }

    private func impossible(_ sentence: String) -> ActionRefusal { ActionRefusal(reason: .notPossible, sentence: sentence) }
    private func newBudget() -> ReadBudget { ReadBudget(seconds: Actor.readSeconds) }

    // MARK: Checks

    /// Throws why the step may not go on now.
    private func check(_ step: Step) throws {
        let target = step.look.map {
            ActionTarget(pid: $0.app.pid, windowTitle: $0.info.title, windowFrame: $0.info.frame, observation: step.observation)
        }
        let refusal = actionRefusal(step.action, target: target, latestObservation: step.latestObservation,
                                    front: try step.look.flatMap(frontWindow), isSecureInputOn: IsSecureEventInputEnabled(),
                                    isHalted: !control.allows(step.permit), refusals: refusals, bundleId: step.look?.app.bundleId)
        if let refusal { throw refusal }
    }

    /// `quickChecks` ask no app anything, so nothing slow lies between them and `post`.
    private func guarded(_ step: Step, slowChecks: () throws -> Void = {}, quickChecks: () throws -> Void = {},
                         post: () throws -> Void) throws {
        try guardedPost(slowChecks: slowChecks, quickChecks: quickChecks, isSecureInputOn: IsSecureEventInputEnabled,
                        isAllowed: { control.allows(step.permit) }, post: post)
    }

    private func ready(_ input: ReadyInput?) throws -> ReadyInput {
        guard let input else { throw impossible("macOS didn't let Crucible send that.") }
        return input
    }

    /// The front window as Accessibility describes it, or nil when it isn't the very window that was
    /// looked at: two windows of an app can have the same title and place.
    private func frontWindow(_ look: Look) throws -> ScreenWindow? {
        guard let windows = WindowList.onScreen() else { throw impossible(windowListUnavailable) }
        guard var front = ScreenCore.frontWindow(in: windows, refusals: refusals), front.pid == look.app.pid else { return nil }
        let budget = newBudget()
        guard let window = AXElement(element: AXUIElementCreateApplication(look.app.pid), budget: budget).window else {
            if budget.isSpent { throw notResponding(look) }
            return nil
        }
        guard CFEqual(window.element, look.window) else { return nil }
        front.title = window.label
        front.frame = window.frame
        if budget.isSpent { throw notResponding(look) }
        return front
    }

    private func notResponding(_ look: Look) -> ActionRefusal { impossible("\(look.app.name) isn't responding.") }

    /// The element, if it is still the one that was listed.
    private func element(_ id: String, in look: Look) throws -> AXElement {
        let gone = ActionRefusal(reason: .gone, sentence: "That control isn't there any more.")
        guard let listed = look.elements[id] else { throw gone }
        let element = AXElement(element: listed.element, budget: newBudget())
        let role = listedRole(role: element.role, subrole: element.subrole)
        let label = clip(element.label, maxLength: defaultMaxTextLength).text
        if element.budget.isSpent { throw notResponding(look) }
        guard role == listed.role, label == listed.label else { throw gone }
        guard isUsable(role: role, enabled: element.enabled) else { throw impossible("That control is switched off right now.") }
        return element
    }

    /// Crucible itself is often in front, since that is where the user asked. The checks before this
    /// make sure nothing but Crucible is in front of the app.
    private func bringForward(_ look: Look, _ step: Step) throws {
        if isInFront(look) { return }
        try guarded(step) { NSRunningApplication(processIdentifier: look.app.pid)?.activate() }
        // macOS can ignore that request, since it comes from an app in the background. Opening the app
        // again isn't ignored. Should that bring up another process of it, this still isn't in front.
        let isForward = try wait(step, until: { isInFront(look) })
        if !isForward, let path = NSRunningApplication(processIdentifier: look.app.pid)?.bundleURL?.path {
            try check(step)
            _ = try openInFront(path, step)
        }
        guard try isForward || wait(step, until: { isInFront(look) }) else {
            throw impossible("\(look.app.name) couldn't be brought to the front.")
        }
        // A window in full screen slides in first.
        _ = try wait(step, until: { (try? frontWindow(look)).flatMap { $0 } != nil })
        Thread.sleep(forTimeInterval: Actor.layoutSettleSeconds)
        try check(step)
    }

    private func isInFront(_ look: Look) -> Bool {
        NSWorkspace.shared.frontmostApplication?.processIdentifier == look.app.pid
    }

    private func interrupted(_ step: Step) -> ActionRefusal? {
        interruption(isSecureInputOn: IsSecureEventInputEnabled, isAllowed: { control.allows(step.permit) })
    }

    private func wait(_ step: Step, until isDone: () -> Bool) throws -> Bool {
        try waitUntil(seconds: Actor.settleSeconds, interruption: { interrupted(step) }, isDone: isDone)
    }

    // MARK: Actions

    private func act(_ step: Step) throws {
        // The app that was looked at can be behind others, or in full screen in a space of its own.
        // The user taking over is noticed elsewhere, so it isn't fought over.
        if let look = step.look, step.observation == step.latestObservation,
           refusals.actingReason(bundleId: look.app.bundleId, pid: look.app.pid) == nil { try bringForward(look, step) }
        try check(step)
        guard let look = step.look else { return }
        switch step.action {
        case let .press(id): try press(id, look, step)
        case let .type(id, text, replace): try type(text, into: id, replace: replace, look, step)
        case let .typeAtCursor(text): try typeAtCursor(text, look, step)
        case let .key(chord): try send(chord, look, step)
        case let .scroll(id, direction): try scroll(id, direction, look, step)
        case let .click(x, y): try click(x: x, y: y, look, step)
        case let .drag(x, y, toX, toY): try drag(from: Spot(x: x, y: y), to: Spot(x: toX, y: toY), look, step)
        case let .window(state): try setWindow(state, look, step)
        case .open: break
        }
    }

    private func press(_ id: String, _ look: Look, _ step: Step) throws {
        _ = try element(id, in: look)
        try bringForward(look, step)
        let element = try element(id, in: look)
        mark(element.frame)
        guard element.canBePressed else { return try click(element, look, step) }
        var status = AXError.failure
        try guarded(step, slowChecks: { try check(step) }) {
            status = AXUIElementPerformAction(element.element, kAXPressAction as CFString)
        }
        switch status {
        case .success, .cannotComplete:
            // Not answering in time is what a button that opens a dialog does: it was pressed, and
            // calling that a failure would get it pressed twice.
            return
        case .invalidUIElement:
            throw ActionRefusal(reason: .gone, sentence: "That control isn't there any more.")
        default:
            throw impossible("\(look.app.name) didn't accept the press.")
        }
    }

    private func click(_ element: AXElement, _ look: Look, _ step: Step) throws {
        let visible = try visibleFrame(element, look)
        let point = centre(visible)
        let click = try ready(poster.click(at: point))
        if shown(element, at: point, in: look) == .other { throw impossible("That control is covered or out of view, so nothing was clicked.") }
        try hover(point, over: visible, look, step)
        // Some pages show a row's own controls only under the mouse, where a text stood before.
        let isOther = ActionRefusal(reason: .gone, sentence: "Something else shows there now that the mouse is over it, so nothing was clicked. Choose from the new listing.")
        try guarded(step, slowChecks: {
            // Still only what holds it: then a click there is one on the text too.
            guard shown(element, at: point, in: look) != .other else { throw isOther }
            try check(step)
        }, quickChecks: { try checkPointer(at: visible, look) }, post: click.post)
    }

    /// On a spot of the window that no control is known for.
    private func click(x: Double, y: Double, _ look: Look, _ step: Step) throws {
        let spot = try place(Spot(x: x, y: y), in: look)
        try bringForward(look, step)
        let click = try ready(poster.click(at: CGPoint(x: x, y: y)))
        try hover(CGPoint(x: x, y: y), over: spot, look, step)
        mark(Rect(x: x - 12, y: y - 12, width: 24, height: 24))
        try guarded(step, slowChecks: { try check(step) }, quickChecks: { try checkPointer(at: spot, look) }, post: click.post)
    }

    /// The mouse arrives before it is pressed, as a hand does it: many pages react only then.
    private func hover(_ point: CGPoint, over visible: Rect, _ look: Look, _ step: Step) throws {
        guard let move = poster.mouse(.mouseMoved, at: point) else { throw impossible("macOS didn't let Crucible send that.") }
        try guarded(step, slowChecks: { try check(step) }, quickChecks: { try checkPointer(at: visible, look) },
                    post: { move.post(tap: .cghidEventTap) })
        Thread.sleep(forTimeInterval: Actor.hoverSeconds)
    }

    private func place(_ spot: Spot, in look: Look) throws -> Rect {
        let place = Rect(x: spot.x - 1, y: spot.y - 1, width: 2, height: 2)
        guard visiblePart(of: place, within: [look.info.frame]) == place else { throw impossible("That spot isn't in the window.") }
        return place
    }

    private func drag(from start: Spot, to end: Spot, _ look: Look, _ step: Step) throws {
        let places = try [place(start, in: look), place(end, in: look)]
        try bringForward(look, step)
        func point(_ spot: Spot) -> CGPoint { CGPoint(x: spot.x, y: spot.y) }
        // Without these two the button could stay down.
        guard let down = poster.mouse(.leftMouseDown, at: point(start)), poster.mouse(.leftMouseUp, at: point(end)) != nil else {
            throw impossible("macOS didn't let Crucible send that.")
        }
        try hover(point(start), over: places[0], look, step)
        mark(Rect(x: start.x - 12, y: start.y - 12, width: 24, height: 24))
        try carryOutDrag(along: dragPath(from: start, to: end), from: start, press: {
            try guarded(step, slowChecks: { try check(step) }, quickChecks: { for place in places { try checkPointer(at: place, look) } },
                        post: { down.post(tap: .cghidEventTap) })
        }, move: { poster.mouse(.leftMouseDragged, at: point($0))?.post(tap: .cghidEventTap) },
           release: { poster.mouse(.leftMouseUp, at: point($0))?.post(tap: .cghidEventTap) },
           interruption: { interrupted(step) })
    }

    private func scroll(_ id: String, _ direction: ScrollDirection, _ look: Look, _ step: Step) throws {
        _ = try element(id, in: look)
        try bringForward(look, step)
        let element = try element(id, in: look)
        let visible = try visibleFrame(element, look)
        let wheel = try ready(poster.scroll(at: centre(visible), by: scrollDelta(direction, over: visible)))
        try guarded(step, slowChecks: { try check(step) }, quickChecks: { try checkPointer(at: visible, look) }, post: wheel.post)
    }

    private func visibleFrame(_ element: AXElement, _ look: Look) throws -> Rect {
        var containers: [Rect] = []
        var ancestor = element.parent
        for _ in 0..<Actor.maxAncestors {
            guard let current = ancestor else { break }
            let role = current.role
            if role == kAXScrollAreaRole || role == kAXWindowRole { containers.append(current.frame) }
            if role == kAXWindowRole { break }
            ancestor = current.parent
        }
        let frame = element.frame
        if element.budget.isSpent { throw notResponding(look) }
        guard let visible = visiblePart(of: frame, within: containers) else {
            throw impossible("That control is out of view. Scroll to it first.")
        }
        return visible
    }

    private func centre(_ rect: Rect) -> CGPoint { CGPoint(x: rect.x + rect.width / 2, y: rect.y + rect.height / 2) }

    /// Clicks and the wheel go to whatever shows at the point: throws when that isn't the app.
    private func checkPointer(at visible: Rect, _ look: Look) throws {
        if let reason = pointerRefusal(at: visible, windows: WindowList.onScreen(), displays: WindowList.displays(),
                                       observed: look.app, refusals: refusals, bundleId: Observer.bundleId, excluding: getpid(), processShown: Actor.processShown) {
            throw impossible(reason)
        }
    }

    /// Whose element macOS finds at a point, whatever lies on top.
    private static func processShown(_ x: Double, _ y: Double) -> Int32? {
        var found: AXUIElement?, pid: pid_t = 0
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(x), Float(y), &found) == .success, let found,
              AXUIElementGetPid(found, &pid) == .success else { return nil }
        return pid
    }

    private enum Shown { case itself, holder, other }

    /// What the app itself says is at `point`: the element, only what holds it, or something else, such
    /// as a dialog over it.
    private func shown(_ element: AXElement, at point: CGPoint, in look: Look) -> Shown {
        var found: AXUIElement?
        let application = AXUIElementCreateApplication(look.app.pid)
        guard AXUIElementCopyElementAtPosition(application, Float(point.x), Float(point.y), &found) == .success, let found else {
            return .other
        }
        // A text can be reported as what holds it.
        if element.role == kAXStaticTextRole, let holder = element.parent, CFEqual(holder.element, found) { return .itself }
        func isWithin(_ inner: AXElement, _ outer: AXUIElement) -> Bool {
            var current: AXElement? = inner
            for _ in 0..<Actor.maxAncestors {
                guard let candidate = current else { return false }
                if CFEqual(candidate.element, outer) { return true }
                current = candidate.parent
            }
            return false
        }
        if isWithin(AXElement(element: found, budget: element.budget), element.element) { return .itself }
        return isWithin(element, found) ? .holder : .other
    }

    // MARK: The window

    private func setWindow(_ state: WindowState, _ look: Look, _ step: Step) throws {
        try bringForward(look, step)
        let cannot = impossible("\(look.app.name) doesn't let that window be changed this way.")
        let fullScreen = "AXFullScreen" as CFString
        var isFull: CFTypeRef?, canChange: DarwinBoolean = false
        AXUIElementCopyAttributeValue(look.window, fullScreen, &isFull)
        if state == .fullScreen || state == .normal || isFull as? Bool == true {
            guard AXUIElementIsAttributeSettable(look.window, fullScreen, &canChange) == .success, canChange.boolValue else { throw cannot }
            var status = AXError.failure
            try guarded(step, slowChecks: { try check(step) }) {
                status = AXUIElementSetAttributeValue(look.window, fullScreen, state == .fullScreen ? kCFBooleanTrue : kCFBooleanFalse)
            }
            // Leaving full screen takes a moment, so filling comes with the next look.
            guard status == .success else { throw cannot }
            return
        }
        let screens = NSScreen.screens
        guard let main = screens.first else { throw cannot }
        let middle = CGPoint(x: look.info.frame.x + look.info.frame.width / 2, y: main.frame.height - look.info.frame.y - look.info.frame.height / 2)
        let visible = (screens.first { $0.frame.contains(middle) } ?? main).visibleFrame
        let frame = windowFrame(state, visible: Rect(x: visible.minX, y: visible.minY, width: visible.width, height: visible.height), mainHeight: main.frame.height)
        var origin = CGPoint(x: frame.x, y: frame.y), size = CGSize(width: frame.width, height: frame.height)
        guard let place = AXValueCreate(.cgPoint, &origin), let extent = AXValueCreate(.cgSize, &size) else { throw cannot }
        var status = AXError.failure
        try guarded(step, slowChecks: { try check(step) }) {
            AXUIElementSetAttributeValue(look.window, kAXPositionAttribute as CFString, place)
            status = AXUIElementSetAttributeValue(look.window, kAXSizeAttribute as CFString, extent)
            // A window that was too wide for its new place is moved back by some apps.
            AXUIElementSetAttributeValue(look.window, kAXPositionAttribute as CFString, place)
        }
        guard status == .success else { throw cannot }
    }

    // MARK: Keyboard

    private func send(_ chord: KeyChord, _ look: Look, _ step: Step) throws {
        try bringForward(look, step)
        // Only now: the layout can be another one for each app, and ⌘A of one is ⌘Q of another.
        guard let key = poster.resolve(chord.key) else { throw impossible("That key isn't on this keyboard layout.") }
        let keys = try ready(poster.chord(chord, key: key, to: look.app.pid))
        try guarded(step, slowChecks: {
            try checkFocus(look)
            try check(step)
        }, quickChecks: {
            guard poster.isCurrent(key) else {
                throw ActionRefusal(reason: .windowChanged, sentence: "The keyboard layout changed, so Crucible did nothing.")
            }
        }, post: keys.post)
    }

    /// Like keys, it goes wherever the app has its cursor, which must still be where it was seen. The
    /// first character can move it, since a cell opens an editor; a password field is refused all along.
    private func typeAtCursor(_ text: String, _ look: Look, _ step: Step) throws {
        if let refusal = typingRefusal(text, role: "AXTextField", secure: false) { throw refusal }
        try bringForward(look, step)
        for (at, part) in typingSteps(text).enumerated() {
            let input = try ready(poster.typing(part, to: look.app.pid))
            try guarded(step, slowChecks: {
                if at == 0 {
                    try checkFocus(look)
                    try check(step)
                } else {
                    _ = try focusedForKeys(look)
                    guard isInFront(look) else {
                        throw ActionRefusal(reason: .windowChanged, sentence: "Another app came to the front, so Crucible didn't type on.")
                    }
                }
            }, post: input.post)
            Thread.sleep(forTimeInterval: Actor.chunkPauseSeconds)
        }
    }

    /// What a key does depends on where the cursor is, and that was judged from the look.
    private func checkFocus(_ look: Look) throws {
        guard isSame(try focusedForKeys(look), look.focused) else {
            throw ActionRefusal(reason: .windowChanged, sentence: "The cursor moved since Crucible looked, so it did nothing.")
        }
    }

    /// What has the cursor now. Throws when that is a password field.
    private func focusedForKeys(_ look: Look) throws -> AXUIElement? {
        let application = AXElement(element: AXUIElementCreateApplication(look.app.pid), budget: newBudget())
        let focused = application.focusedElement
        if let focused, AXElement(element: focused, budget: application.budget).subrole == secureSubrole {
            throw ActionRefusal(reason: .refused, sentence: "Crucible sends no keys while a password field is selected.")
        }
        if application.budget.isSpent { throw notResponding(look) }
        return focused
    }

    private func isSame(_ one: AXUIElement?, _ other: AXUIElement?) -> Bool {
        guard let one, let other else { return one == nil && other == nil }
        return CFEqual(one, other)
    }

    private func type(_ text: String, into id: String, replace: Bool, _ look: Look, _ step: Step) throws {
        try refuseTyping(text, into: element(id, in: look))
        try bringForward(look, step)
        let field = try element(id, in: look)
        try refuseTyping(text, into: field)
        mark(field.frame)
        // Not where it already is: a page can close the field on that, and Safari's page then crashes
        // (the name of an item in Monday, December 2026).
        if !hasCursor(field, look) {
            try guarded(step, slowChecks: { try check(step) }) {
                AXUIElementSetAttributeValue(field.element, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            }
        }
        guard try wait(step, until: { hasCursor(field, look) }) else {
            throw impossible("The cursor couldn't be put in that field, so nothing was typed.")
        }
        let hadText = try placeCursor(in: field, selectAll: replace, look, step)
        if text.isEmpty {
            // Emptying a field that already is empty needs no key.
            guard replace, hadText else { return }
            guard let chord = KeyChord.parse("delete"), let key = poster.resolve(chord.key) else {
                throw impossible("Crucible couldn't do that.")
            }
            let clear = try ready(poster.chord(chord, key: key, to: look.app.pid))
            return try guarded(step, slowChecks: { try checkCursor(in: field, look) }, post: clear.post)
        }
        for part in typingSteps(text) {
            let input = try ready(poster.typing(part, to: look.app.pid))
            try guarded(step, slowChecks: { try checkCursor(in: field, look) }, post: input.post)
            Thread.sleep(forTimeInterval: Actor.chunkPauseSeconds)
        }
    }

    private func refuseTyping(_ text: String, into field: AXElement) throws {
        let subrole = field.subrole
        let role = listedRole(role: field.role, subrole: subrole)
        if let refusal = typingRefusal(text, role: role, secure: subrole == secureSubrole) { throw refusal }
    }

    private func hasCursor(_ field: AXElement, _ look: Look) -> Bool {
        let application = AXElement(element: AXUIElementCreateApplication(look.app.pid), budget: newBudget())
        return application.focusedElement.map { CFEqual($0, field.element) } ?? false
    }

    /// Cheaper than `check`, for between two parts of a text. The events go to the app's process, so
    /// what matters is where its own cursor is.
    private func checkCursor(in field: AXElement, _ look: Look) throws {
        guard isInFront(look), hasCursor(field, look) else {
            throw ActionRefusal(reason: .windowChanged, sentence: "The cursor moved, so Crucible didn't type on.")
        }
    }

    /// Focusing a one-line field selects its text, so typing right away would replace what the user
    /// wrote there. Either all of it is selected on purpose, or the cursor goes to its end.
    /// False when the field is empty.
    private func placeCursor(in field: AXElement, selectAll: Bool, _ look: Look, _ step: Step) throws -> Bool {
        let field = AXElement(element: field.element, budget: newBudget())
        guard let length = field.textLength else { throw impossible("That field's text couldn't be read, so nothing was typed.") }
        if length == 0 || isBlankField(field.value) { return false }
        var wanted = selectAll ? CFRange(location: 0, length: length) : CFRange(location: length, length: 0)
        guard let value = AXValueCreate(.cfRange, &wanted) else { throw impossible("Crucible couldn't do that.") }
        try guarded(step, slowChecks: { try checkCursor(in: field, look) }) {
            AXUIElementSetAttributeValue(field.element, kAXSelectedTextRangeAttribute as CFString, value)
        }
        let isPlaced = try wait(step, until: {
            field.selection.map { $0.location == wanted.location && $0.length == wanted.length } ?? false
        })
        if !isPlaced { try placeCursorByKey(in: field, selectAll: selectAll, look, step) }
        return true
    }

    /// An editor on a web page can have the cursor and still not let it be set.
    private func placeCursorByKey(in field: AXElement, selectAll: Bool, _ look: Look, _ step: Step) throws {
        let chord = selectAll ? KeyChord.selectAll : .toTheEnd
        guard let key = poster.resolve(chord.key) else {
            throw impossible("The cursor couldn't be placed in that field, so nothing was typed.")
        }
        let keys = try ready(poster.chord(chord, key: key, to: look.app.pid))
        try guarded(step, slowChecks: { try checkCursor(in: field, look) }, post: keys.post)
        Thread.sleep(forTimeInterval: Actor.chunkPauseSeconds)
    }

    // MARK: Opening

    private func open(_ query: String, _ step: Step) throws {
        let running = Observer.regularApps()
        let lower = query.lowercased()
        let app = running.first { $0.bundleIdentifier?.lowercased() == lower || $0.localizedName?.lowercased() == lower }
        let found = app.flatMap { app in
            app.bundleURL.map { InstalledApp(name: app.localizedName ?? query, bundleId: app.bundleIdentifier, path: $0.path) }
        } ?? installedApp(query, in: InstalledApps.all())
        func check() throws {
            if let refusal = actionRefusal(step.action, target: nil, latestObservation: step.latestObservation, front: nil,
                                           isSecureInputOn: IsSecureEventInputEnabled(), isHalted: !control.allows(step.permit),
                                           refusals: refusals, bundleId: found?.bundleId) { throw refusal }
        }
        try check()
        guard let found else { return }
        // Every process of that app: opening it brings up whichever the system picks.
        let pids = NSWorkspace.shared.runningApplications.filter { $0.bundleIdentifier == found.bundleId }.map(\.processIdentifier)
        if let refusal = openingRefusal(bundleId: found.bundleId, runningPids: pids, refusals: refusals) { throw refusal }
        try launch(found, step)
    }

    private func launch(_ app: InstalledApp, _ step: Step) throws {
        guard let pid = try openInFront(app.path, step) else {
            throw interrupted(step) ?? impossible("\(app.name) didn't open.")
        }
        // An app without a window yet is still an opened app; the next look tells.
        // A takeover doesn't undo that, so it isn't a refusal here; the next action gets it.
        _ = try? wait(step, until: { NSWorkspace.shared.frontmostApplication?.processIdentifier == pid })
    }

    /// The process the system opened or brought up, or nil when it didn't in time.
    private func openInFront(_ path: String, _ step: Step) throws -> pid_t? {
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        configuration.addsToRecentItems = false
        // No dialog about a damaged or unknown app: nobody asked for one, and Crucible couldn't answer it.
        configuration.promptsUserIfNeeded = false
        let finished = DispatchSemaphore(value: 0)
        let opened = OpenedApp()
        try guarded(step) {
            NSWorkspace.shared.openApplication(at: URL(fileURLWithPath: path), configuration: configuration) { running, _ in
                opened.pid = running?.processIdentifier
                finished.signal()
            }
        }
        return finished.wait(timeout: .now() + Actor.launchSeconds) == .success ? opened.pid : nil
    }
}

/// Written once before the semaphore is signalled and read after it.
private final class OpenedApp { var pid: pid_t? }

enum InstalledApps {
    private static let folders = ["/Applications", "/Applications/Utilities", "/System/Applications",
                                  "/System/Applications/Utilities", NSHomeDirectory() + "/Applications"]

    static func all() -> [InstalledApp] {
        folders.flatMap { folder in
            // A folder that isn't there holds no apps.
            ((try? FileManager.default.contentsOfDirectory(atPath: folder)) ?? []).sorted().filter { $0.hasSuffix(".app") }.map {
                let path = "\(folder)/\($0)"
                return InstalledApp(name: String($0.dropLast(4)), bundleId: Bundle(path: path)?.bundleIdentifier, path: path)
            }
        }
    }
}
