import AppKit
import ApplicationServices
import Foundation
import ScreenCore

// Three threads. stdin's reader answers what must not wait: halt, drive, resume and talk_key. The worker queue
// looks and acts, one request at a time, which can take seconds. The main thread owns AppKit, the
// overlay windows and the takeover monitor, and never waits for the other two.

// The desktop app can go away while an answer is written; the helper must live on to set its switches back.
signal(SIGPIPE, SIG_IGN)
setvbuf(stdout, nil, _IOLBF, 0)

let worker = DispatchQueue(label: "io.crucible.screen.worker", qos: .userInitiated)
let noHello = "The screen helper has not been told which app is Crucible."
let overlay = Overlay()
let switched = SwitchedApps(startOf: Observer.processStart, set: setAccessibilitySwitch)
let control = DriveControl()
let monitor = InputMonitor(control: control) { event, input in
    if event == .userInput || event == .escTwice { overlay.hideMarker() }
    send(.event(event, input: input))
}
let answers = NSLock()
let layoutWatch = LayoutWatch()
layoutWatch.start()
Observer.limitReadTime()

func send(_ response: Response) {
    answers.lock()
    defer { answers.unlock() }
    print(response.line())
    fflush(stdout)
}

func uptime() -> TimeInterval { ProcessInfo.processInfo.systemUptime }

/// Looks and acts. Used on the worker queue only.
final class Worker {
    /// Unknown until `hello` says which process tree is Crucible's; nothing is looked at before that.
    private var refusals: RefusalList?
    /// The last look that was answered with an observation: a point and an action are chosen from it.
    private var look: Look?
    private var lookCount = 0
    private let poster = EventPoster(layout: layoutWatch)

    func handle(_ request: Request, permit: DriveControl.Permit?) {
        switch request {
        case let .hello(ownPid):
            let list = RefusalList(ownPid: ownPid, ancestry: Observer.ancestry)
            refusals = list
            look = nil
            DispatchQueue.main.async { monitor.isCrucible = { list.isCrucible(bundleId: Observer.bundleId($0), pid: $0) } }
            send(.ready)
        case let .permissions(id):
            send(.permissions(id: id, accessibility: AXIsProcessTrusted(), pictures: WindowPicture.isAllowed))
        case let .apps(id):
            guard let refusals = ready(id) else { return }
            send(Observer.apps(id: id, refusals: refusals))
        case let .observe(id, app, maxElements):
            guard let refusals = ready(id) else { return }
            let seen = Observer.observe(id: id, app: app, maxElements: maxElements, observation: lookCount + 1,
                                        refusals: refusals, switched: switched)
            if let next = seen.look {
                look = next
                lookCount += 1
            }
            send(seen.answer)
        case let .act(id, observation, action):
            guard let refusals = ready(id) else { return }
            guard let poster else { return send(.error(id: id, error: "Crucible can't send input on this Mac.")) }
            let actor = Actor(control: control, refusals: refusals, poster: poster) { frame in
                // Not after a takeover, which has just hidden it.
                DispatchQueue.main.async { if control.allows(permit) { overlay.mark(frame) } }
            }
            send(.acted(id: id, refusal: actor.perform(action, look: look, observation: observation,
                                                       latestObservation: lookCount, permit: permit)))
        case let .picture(id, observation):
            guard ready(id) != nil else { return }
            guard let look, observation == lookCount else {
                return send(.error(id: id, error: "The window changed since Crucible looked."))
            }
            switch WindowPicture.take(look) {
            case let .success((png, size)): send(.picture(id: id, png: png, size: size))
            case let .failure(error): send(.error(id: id, error: error.sentence))
            }
        case let .view(id):
            guard let refusals = ready(id) else { return }
            guard let windows = WindowList.onScreen(withTitles: true) else { return send(.error(id: id, error: windowListUnavailable)) }
            let seen = seenWindows(windows, displays: WindowList.displays(), refusals: refusals, bundleId: Observer.bundleId)
            switch WindowPicture.ofDisplays(refusals: refusals) {
            case let .success(pictures): send(.view(id: id, windows: seen, pictures: pictures, problem: nil))
            case let .failure(error): send(.view(id: id, windows: seen, pictures: [], problem: error.sentence))
            }
        case let .askForPictures(id):
            DispatchQueue.main.async { WindowPicture.askForPermission() }
            send(.askedForPictures(id: id))
        case let .point(id, rect, note, hold):
            point(id, rect, note: note, hold: hold)
        case let .clear(id):
            // In the same queue as `point`, so that a clear sent after it also comes after it.
            DispatchQueue.main.sync { overlay.clear() }
            send(.cleared(id: id))
        case let .invalid(id, error):
            send(.error(id: id, error: error))
        case .drive, .resume, .halt, .talkKey:
            break
        }
    }

    /// Nil, with the error answered, when nothing may be looked at.
    private func ready(_ id: String) -> RefusalList? {
        guard let refusals else {
            send(.error(id: id, error: noHello))
            return nil
        }
        guard AXIsProcessTrusted() else {
            send(.error(id: id, error: Observer.permissionError))
            return nil
        }
        return refusals
    }

    private func point(_ id: String, _ rect: Rect, note: String, hold: Bool) {
        guard let refusals else { return send(.error(id: id, error: noHello)) }
        if let reason = pointRefusal(at: rect, windows: WindowList.onScreen(), observed: look?.app, refusals: refusals,
                                     bundleId: Observer.bundleId, excluding: getpid()) {
            return send(.error(id: id, error: reason))
        }
        guard DispatchQueue.main.sync(execute: { overlay.show(rect, note: note, hold: hold) }) else {
            return send(.error(id: id, error: "That spot isn't on any screen."))
        }
        send(.pointed(id: id))
    }
}
let work = Worker()

/// Runs on stdin's thread, in the order of the requests, so a halt is never behind a look or a text
/// being typed.
func receive(_ request: Request) {
    switch request {
    case let .halt(id):
        control.halt()
        DispatchQueue.main.async { overlay.hideMarker() }
        send(.halted(id: id))
    case let .resume(id):
        send(control.resume(at: uptime()) ? .resumed(id: id) : .error(id: id, error: "The task was stopped."))
    case let .drive(id, state):
        drive(id, state)
    case let .talkKey(id, isOn):
        watchTalkKey(id, isOn)
    default:
        let permit = control.permit()
        worker.async { work.handle(request, permit: permit) }
    }
}

/// `drive` failed: nothing may go on acting in the state before it either.
func refuseDriving(_ id: String, _ sentence: String) {
    control.halt()
    DispatchQueue.main.async { overlay.hideMarker() }
    send(.error(id: id, error: sentence))
}

func drive(_ id: String, _ state: DriveState) {
    // For `resting` too: Esc must be seen while a card waits, and `resume` goes on to acting from there.
    // So whenever the state isn't `off`, the monitor runs.
    if state != .off {
        guard AXIsProcessTrusted() else { return refuseDriving(id, Observer.permissionError) }
        // Watching first: nothing may be done that the user couldn't interrupt.
        guard DispatchQueue.main.sync(execute: { monitor.startDriving() }) else {
            return refuseDriving(id, "Crucible couldn't watch for you taking over, so it won't act.")
        }
    }
    control.set(state, at: uptime())
    DispatchQueue.main.async {
        if state == .off { monitor.stopDriving() }
        if state != .on { overlay.hideMarker() }
    }
    send(.driving(id: id))
}

/// Apart from driving: a task neither starts nor ends it.
func watchTalkKey(_ id: String, _ isOn: Bool) {
    if isOn {
        guard AXIsProcessTrusted() else { return send(.error(id: id, error: Observer.permissionError)) }
        guard DispatchQueue.main.sync(execute: { monitor.startTalkKey() }) else {
            return send(.error(id: id, error: "Crucible couldn't watch for the talk key."))
        }
    } else {
        DispatchQueue.main.sync { monitor.stopTalkKey() }
    }
    send(.talkKey(id: id, isOn: isOn))
}

let application = NSApplication.shared
application.setActivationPolicy(.accessory)

// The desktop app closes stdin and sends SIGTERM right after. Not handled on the worker
// queue, which can be busy for longer than the desktop app waits before it kills the helper.
let terminations = [SIGTERM, SIGINT, SIGHUP].map { number in
    signal(number, SIG_IGN)
    let termination = DispatchSource.makeSignalSource(signal: number, queue: .global(qos: .userInitiated))
    termination.setEventHandler {
        switched.restoreAll()
        _exit(0)
    }
    termination.resume()
    return termination
}

Thread.detachNewThread {
    while let line = readLine(strippingNewline: true) {
        if line.isEmpty { continue }
        receive(decodeRequest(line))
    }
    // Nobody can stop it any more, so it stops by itself.
    control.halt()
    // Here and not on the worker queue, where a look can be running. Exiting waits for that one.
    switched.restoreAll()
    worker.async { DispatchQueue.main.async { exit(0) } }
}

application.run()
