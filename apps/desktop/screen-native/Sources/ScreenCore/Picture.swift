import Foundation

/// The longer side of a picture. Within it no vision model scales the picture down again, so a point
/// in the picture means the same for the model and for Crucible.
public let maxPictureSide = 1280.0

public struct PictureSize: Equatable {
    public let width: Int, height: Int
    public init(width: Int, height: Int) { self.width = width; self.height = height }
}

/// The size of the picture of a window with this frame; nil for one without a size.
public func pictureSize(of frame: Rect) -> PictureSize? {
    guard frame.width >= 1, frame.height >= 1, frame.width.isFinite, frame.height.isFinite else { return nil }
    let scale = min(1, maxPictureSide / max(frame.width, frame.height))
    return PictureSize(width: max(1, Int((frame.width * scale).rounded())), height: max(1, Int((frame.height * scale).rounded())))
}

/// Which of an app's windows is the one that was looked at. Normally their frames are the same. In full
/// screen the toolbar is a window of its own and the page another, so it is the one that fills most of
/// the frame; nil when none fills more than half of it.
public func windowIndex(for looked: Rect, among frames: [Rect]) -> Int? {
    func isNear(_ a: Double, _ b: Double) -> Bool { abs(a - b) <= 1 }
    if let same = frames.firstIndex(where: {
        isNear($0.x, looked.x) && isNear($0.y, looked.y) && isNear($0.width, looked.width) && isNear($0.height, looked.height)
    }) { return same }
    func share(_ frame: Rect) -> Double {
        guard let part = visiblePart(of: frame, within: [looked]) else { return 0 }
        // A window that reaches far beyond the frame is another one behind it.
        return part.width * part.height / max(looked.width * looked.height, frame.width * frame.height)
    }
    guard let best = frames.indices.max(by: { share(frames[$0]) < share(frames[$1]) }), share(frames[best]) > 0.5 else { return nil }
    return best
}

/// Where something on the screen is in the picture of the window, or nil when it isn't in it. A
/// little larger on every side: the picture and the frames can be a moment apart.
public func pictureRect(of rect: Rect, in window: Rect, size: PictureSize, margin: Double = 4) -> Rect? {
    let wide = Rect(x: rect.x - margin, y: rect.y - margin, width: rect.width + 2 * margin, height: rect.height + 2 * margin)
    guard let part = visiblePart(of: wide, within: [window]) else { return nil }
    let x = Double(size.width) / window.width, y = Double(size.height) / window.height
    return Rect(x: (part.x - window.x) * x, y: (part.y - window.y) * y, width: part.width * x, height: part.height * y)
}
