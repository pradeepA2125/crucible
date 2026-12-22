import AppKit
import ApplicationServices
import Foundation
import ScreenCore

// stdin is read on a background thread; every request is handled on the main thread, which
// owns AppKit and the overlay windows.
setvbuf(stdout, nil, _IOLBF, 0)

var refusals = RefusalList(ownPid: 0, ancestry: Observer.ancestry)
let overlay = Overlay()

func send(_ response: Response) {
    print(response.line())
    fflush(stdout)
}

func handle(_ request: Request) {
    switch request {
    case let .hello(ownPid):
        refusals = RefusalList(ownPid: ownPid, ancestry: Observer.ancestry)
        send(.ready)
    case let .permissions(id):
        send(.permissions(id: id, accessibility: AXIsProcessTrusted()))
    case let .apps(id):
        guard AXIsProcessTrusted() else { return send(.error(id: id, error: Observer.permissionError)) }
        send(.apps(id: id, apps: Observer.appInfos(refusals: refusals)))
    case let .observe(id, app, maxElements):
        guard AXIsProcessTrusted() else { return send(.error(id: id, error: Observer.permissionError)) }
        send(Observer.observe(id: id, app: app, maxElements: maxElements, refusals: refusals))
    case let .point(id, rect, note):
        if let reason = WindowList.refusalReason(for: rect, refusals: refusals) {
            return send(.error(id: id, error: reason))
        }
        guard overlay.show(rect, note: note) else {
            return send(.error(id: id, error: "That spot isn't on any screen."))
        }
        send(.pointed(id: id))
    case let .clear(id):
        overlay.clear()
        send(.cleared(id: id))
    case let .invalid(id, error):
        send(.error(id: id, error: error))
    }
}

let application = NSApplication.shared
application.setActivationPolicy(.accessory)

Thread.detachNewThread {
    while let line = readLine(strippingNewline: true) {
        if line.isEmpty { continue }
        DispatchQueue.main.async { handle(decodeRequest(line)) }
    }
    DispatchQueue.main.async { exit(0) }
}

application.run()
