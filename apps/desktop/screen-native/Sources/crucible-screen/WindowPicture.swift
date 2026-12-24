import AppKit
import ScreenCaptureKit
import ScreenCore

/// Takes a picture of one window, never of the desktop.
enum WindowPicture {
    static let permissionError = "Crucible needs the Screen Recording permission. Open System Settings › Privacy & Security › Screen & System Audio Recording."
    private static let seconds: TimeInterval = 3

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
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
                guard let window = content.windows.first(where: { isSame($0, look) }) else { return }
                let configuration = SCStreamConfiguration()
                configuration.width = size.width
                configuration.height = size.height
                configuration.showsCursor = false
                configuration.ignoreShadowsSingleWindow = true
                taken.image = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: window),
                                                                        configuration: configuration)
            } catch { taken.image = nil }
        }
        guard finished.wait(timeout: .now() + seconds) == .success, let image = taken.image,
              let png = blackened(image, look: look, size: size) else {
            return .failure(ScreenError("A picture of that window couldn't be taken."))
        }
        return .success((png, size))
    }

    private static func isSame(_ window: SCWindow, _ look: Look) -> Bool {
        let frame = look.info.frame
        return window.owningApplication?.processID == look.app.pid
            && abs(window.frame.minX - frame.x) <= 1 && abs(window.frame.minY - frame.y) <= 1
            && abs(window.frame.width - frame.width) <= 1 && abs(window.frame.height - frame.height) <= 1
    }

    private static func blackened(_ image: CGImage, look: Look, size: PictureSize) -> Data? {
        guard let context = CGContext(data: nil, width: size.width, height: size.height, bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        context.draw(image, in: CGRect(x: 0, y: 0, width: size.width, height: size.height))
        context.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
        for secret in look.secrets {
            guard let rect = pictureRect(of: secret, in: look.info.frame, size: size) else { continue }
            // The context counts from the bottom.
            context.fill(CGRect(x: rect.x, y: Double(size.height) - rect.y - rect.height, width: rect.width, height: rect.height))
        }
        return context.makeImage().flatMap { NSBitmapImageRep(cgImage: $0).representation(using: .png, properties: [:]) }
    }
}

struct ScreenError: Error {
    let sentence: String
    init(_ sentence: String) { self.sentence = sentence }
}

/// Written once before the semaphore is signalled and read after it.
private final class Taken: @unchecked Sendable { var image: CGImage? }
