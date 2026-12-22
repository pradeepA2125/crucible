@testable import ScreenCore

struct FakeElement: RawElement {
    var role: String
    var subrole: String? = nil
    var label: String? = nil
    var value: String? = nil
    var enabled: Bool = true
    var selected: Bool = false
    var frame: Rect = Rect(x: 0, y: 0, width: 10, height: 10)
    var children: [RawElement] = []
}
