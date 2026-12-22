import AppKit
import ApplicationServices
import Foundation
import ScreenCore

// stdin is read on a background thread; every request is handled on the main thread, which
// owns AppKit and the overlay windows.

// The desktop app can go away while an answer is written; the helper must live on to set its switches back.
signal(SIGPIPE, SIG_IGN)
setvbuf(stdout, nil, _IOLBF, 0)

/// Unknown until `hello` says which process tree is Crucible's; nothing is looked at before that.
var refusals: RefusalList?
/// The app of the last observation: the frames a point uses come from it.
var observed: AppRef?
/// The number of the last look that was answered with an observation.
var lookCount = 0
let noHello = "The screen helper has not been told which app is Crucible."
let overlay = Overlay()
let switched = SwitchedApps(startOf: Observer.processStart, set: setAccessibilitySwitch)
Observer.limitReadTime()

func send(_ response: Response) {
    print(response.line())
    fflush(stdout)
}

func handle(_ request: Request) {
    switch request {
    case let .hello(ownPid):
        refusals = RefusalList(ownPid: ownPid, ancestry: Observer.ancestry)
        observed = nil
        send(.ready)
    case let .permissions(id):
        send(.permissions(id: id, accessibility: AXIsProcessTrusted()))
    case let .apps(id):
        guard let refusals else { return send(.error(id: id, error: noHello)) }
        guard AXIsProcessTrusted() else { return send(.error(id: id, error: Observer.permissionError)) }
        send(Observer.apps(id: id, refusals: refusals))
    case let .observe(id, app, maxElements):
        guard let refusals else { return send(.error(id: id, error: noHello)) }
        guard AXIsProcessTrusted() else { return send(.error(id: id, error: Observer.permissionError)) }
        let answer = Observer.observe(id: id, app: app, maxElements: maxElements, observation: lookCount + 1,
                                      refusals: refusals, switched: switched)
        if case let .observation(_, app, _, _, _, _, number) = answer {
            observed = app
            lookCount = number
        }
        send(answer)
    case let .point(id, rect, note):
        guard let refusals else { return send(.error(id: id, error: noHello)) }
        if let reason = pointRefusal(at: rect, windows: WindowList.onScreen(), observed: observed, refusals: refusals,
                                     bundleId: Observer.bundleId, excluding: getpid()) {
            return send(.error(id: id, error: reason))
        }
        guard overlay.show(rect, note: note) else {
            return send(.error(id: id, error: "That spot isn't on any screen."))
        }
        send(.pointed(id: id))
    case let .clear(id):
        overlay.clear()
        send(.cleared(id: id))
    case let .act(id, _, _), let .drive(id, _), let .resume(id), let .halt(id):
        send(.error(id: id, error: "Not available yet."))
    case let .invalid(id, error):
        send(.error(id: id, error: error))
    }
}

let application = NSApplication.shared
application.setActivationPolicy(.accessory)

// The desktop app closes stdin and sends SIGTERM right after. Not handled on the main thread, which
// can be busy with an observation for longer than the desktop app waits before it kills the helper.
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
        DispatchQueue.main.async { handle(decodeRequest(line)) }
    }
    // Here and not on the main thread, where an observation can be running. Exiting waits for that one.
    switched.restoreAll()
    DispatchQueue.main.async { exit(0) }
}

application.run()
