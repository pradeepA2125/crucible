import AppKit
import ScreenCaptureKit
import ScreenCore

/// Takes a picture of one window, never of the desktop.
enum WindowPicture {
    static let permissionError = "Crucible needs the Screen Recording permission. Open System Settings › Privacy & Security › Screen & System Audio Recording."
    private static let seconds: TimeInterval = 3
    private static let maxDisplays = 3

    static var isAllowed: Bool { CGPreflightScreenCaptureAccess() }
    /// macOS asks the user only the first time; later it only lists the app in System Settings.
    static func askForPermission() { _ = CGRequestScreenCaptureAccess() }

    /// PNG of the window that was looked at, with `secret` blacked out. The error is a sentence.
    static func take(_ look: Look) -> Result<(png: Data, size: PictureSize), ScreenError> {
        guard isAllowed else { return .failure(ScreenError(permissionError)) }
        guard let size = pictureSize(of: look.info.frame) else { return .failure(ScreenError("That window has no size.")) }
        let finished = DispatchSemaphore(value: 0)
        let taken = Taken()
        Task.detached {
            defer { finished.signal() }
            do {
                // Also those in another space: a window in full screen has one of its own.
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
                let windows = content.windows.filter { $0.owningApplication?.processID == look.app.pid && isAppLevel($0.windowLayer) }
                let frames = windows.map { Rect(x: $0.frame.minX, y: $0.frame.minY, width: $0.frame.width, height: $0.frame.height) }
                guard let index = windowIndex(for: look.info.frame, among: frames),
                      let place = pictureRect(of: frames[index], in: look.info.frame, size: size, margin: 0) else { return }
                let window = windows[index]
                taken.place = place
                taken.isElsewhere = !window.isOnScreen
                let configuration = SCStreamConfiguration()
                configuration.width = max(1, Int(place.width.rounded()))
                configuration.height = max(1, Int(place.height.rounded()))
                configuration.showsCursor = false
                configuration.ignoreShadowsSingleWindow = true
                taken.image = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: window),
                                                                        configuration: configuration)
            } catch { taken.image = nil }
        }
        guard finished.wait(timeout: .now() + seconds) == .success, let image = taken.image,
              let png = blackened(image, at: taken.place, look: look, size: size) else {
            // macOS takes none of a window in a space that isn't in front.
            return .failure(ScreenError(taken.isElsewhere ? "That window is in another space, so there is no picture of it."
                                                          : "A picture of that window couldn't be taken."))
        }
        return .success((png, size))
    }

    /// Pictures of the displays, without the windows of the apps that are never looked at and
    /// without Crucible's own.
    static func ofDisplays(refusals: RefusalList) -> Result<[DisplayPicture], ScreenError> {
        guard isAllowed else { return .failure(ScreenError(permissionError)) }
        let finished = DispatchSemaphore(value: 0)
        let taken = Taken()
        Task.detached {
            defer { finished.signal() }
            guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true) else { return }
            let hidden = content.windows.filter { window in
                guard let app = window.owningApplication else { return false }
                return refusals.reason(bundleId: app.bundleIdentifier, pid: app.processID, ownerName: app.applicationName) != nil
            }
            for display in content.displays.prefix(maxDisplays) {
                let frame = Rect(x: 0, y: 0, width: Double(display.width), height: Double(display.height))
                guard let size = pictureSize(of: frame) else { continue }
                let configuration = SCStreamConfiguration()
                configuration.width = size.width
                configuration.height = size.height
                configuration.showsCursor = false
                let filter = SCContentFilter(display: display, excludingWindows: hidden)
                guard let image = try? await SCScreenshotManager.captureImage(contentFilter: filter, configuration: configuration),
                      let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else { continue }
                taken.displays.append(DisplayPicture(png: png, size: size))
            }
        }
        guard finished.wait(timeout: .now() + seconds) == .success, !taken.displays.isEmpty else {
            return .failure(ScreenError("A picture of the screen couldn't be taken."))
        }
        return .success(taken.displays)
    }

    private static func blackened(_ image: CGImage, at place: Rect, look: Look, size: PictureSize) -> Data? {
        guard let context = CGContext(data: nil, width: size.width, height: size.height, bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        // The context counts from the bottom.
        func upright(_ rect: Rect) -> CGRect { CGRect(x: rect.x, y: Double(size.height) - rect.y - rect.height, width: rect.width, height: rect.height) }
        context.draw(image, in: upright(place))
        context.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
        for secret in look.secrets {
            guard let rect = pictureRect(of: secret, in: look.info.frame, size: size) else { continue }
            context.fill(upright(rect))
        }
        return context.makeImage().flatMap { NSBitmapImageRep(cgImage: $0).representation(using: .png, properties: [:]) }
    }
}

struct ScreenError: Error {
    let sentence: String
    init(_ sentence: String) { self.sentence = sentence }
}

/// Written once before the semaphore is signalled and read after it.
private final class Taken: @unchecked Sendable { var image: CGImage?; var place = Rect(x: 0, y: 0, width: 0, height: 0); var isElsewhere = false; var displays: [DisplayPicture] = [] }
