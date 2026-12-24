import XCTest
@testable import ScreenCore

final class DraggingTests: XCTestCase {
    private let start = Spot(x: 10, y: 20), end = Spot(x: 110, y: 220)

    /// What was done, with an interruption before the move of this number.
    private func drag(interruptedAt: Int? = nil) -> (done: [String], refusal: ActionRefusal?) {
        var done: [String] = [], checks = 0
        do {
            try carryOutDrag(along: dragPath(from: start, to: end, steps: 4), from: start, press: { done.append("press") },
                             move: { done.append("move \(Int($0.x)),\(Int($0.y))") }, release: { done.append("release \(Int($0.x)),\(Int($0.y))") },
                             interruption: {
                                 checks += 1
                                 return checks == interruptedAt ? ActionRefusal(reason: .paused, sentence: "Paused.") : nil
                             }, sleep: { _ in })
            return (done, nil)
        } catch { return (done, error as? ActionRefusal) }
    }

    func testItEndsWhereItWasAskedTo() {
        let path = dragPath(from: start, to: end)
        XCTAssertEqual(path.last, end)
        XCTAssertEqual(path, path.sorted { $0.x < $1.x })
        XCTAssertLessThan(path[0].x - start.x, 5) // gently, or apps miss the beginning
        let (done, refusal) = drag()
        XCTAssertEqual([done.first, done.last], ["press", "release 110,220"])
        XCTAssertNil(refusal)
    }

    func testInterruptedItLetsGoWhereItBegan() {
        for moment in 1...5 {
            let (done, refusal) = drag(interruptedAt: moment)
            XCTAssertEqual(Array(done.suffix(2)), ["move 10,20", "release 10,20"])
            XCTAssertEqual(done.filter { $0.hasPrefix("release") }.count, 1)
            XCTAssertEqual(refusal?.reason, .paused)
        }
    }

    func testRefusedBeforeItBeginsNothingIsLetGo() {
        var isTouched = false
        XCTAssertThrowsError(try carryOutDrag(along: [end], from: start, press: { throw ActionRefusal(reason: .paused, sentence: "Paused.") },
                                              move: { _ in isTouched = true }, release: { _ in isTouched = true }, interruption: { nil }, sleep: { _ in }))
        XCTAssertFalse(isTouched)
    }

    func testTheRequest() {
        XCTAssertEqual(decodeRequest(#"{"type":"act","id":"a","observation":3,"action":"drag","x":1,"y":2,"toX":3,"toY":4}"#),
                       .act(id: "a", observation: 3, action: .drag(x: 1, y: 2, toX: 3, toY: 4)))
        XCTAssertEqual(decodeRequest(#"{"type":"act","id":"a","observation":3,"action":"drag","x":1,"y":2,"toX":3}"#),
                       .invalid(id: "a", error: "The act request has no usable action."))
    }
}
