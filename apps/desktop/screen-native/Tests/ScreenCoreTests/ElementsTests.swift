import XCTest
@testable import ScreenCore

final class ElementsTests: XCTestCase {
    func testSecureFieldWithholdsValue() {
        let root = FakeElement(role: "AXWindow", children: [FakeElement(role: "AXTextField", subrole: "AXSecureTextField", value: "hunter2")])
        let (records, _) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records[1].secure, true)
        XCTAssertNil(records[1].value)
    }

    func testDoesNotWalkIntoASecureField() {
        let field = FakeElement(role: "AXTextField", subrole: "AXSecureTextField",
                                children: [FakeElement(role: "AXStaticText", value: "hunter2")])
        let root = FakeElement(role: "AXWindow", children: [field, FakeElement(role: "AXButton", label: "OK")])
        let (records, truncated) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records.map(\.role), ["AXWindow", "AXTextField", "AXButton"])
        XCTAssertFalse(truncated)
    }

    func testTruncatesAtMaxElements() {
        let root = FakeElement(role: "AXWindow", children: (0..<1000).map { FakeElement(role: "AXStaticText", value: "row \($0)") })
        let (records, truncated) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records.count, 400)
        XCTAssertTrue(truncated)
        XCTAssertEqual(records[0].id, "e1")
    }

    func testDepthLimitTruncates() {
        let deep = FakeElement(role: "AXGroup", children: [FakeElement(role: "AXGroup", children: [FakeElement(role: "AXButton")])])
        let (records, truncated) = serialize(root: deep, maxElements: 400, maxDepth: 1)
        XCTAssertEqual(records.count, 2)
        XCTAssertTrue(truncated)
    }

    func testVisitsDepthFirstWithSequentialIds() {
        let root = FakeElement(role: "AXWindow", children: [
            FakeElement(role: "AXGroup", children: [FakeElement(role: "AXButton", label: "a")]),
            FakeElement(role: "AXButton", label: "b"),
        ])
        let (records, truncated) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records.map { $0.id }, ["e1", "e2", "e3", "e4"])
        XCTAssertEqual(records.map { $0.label }, [nil, nil, "a", "b"])
        XCTAssertFalse(truncated)
        XCTAssertEqual(records[0].secure, false)
    }

    func testClipsLongValueAndLabelAndMarksIt() {
        let long = String(repeating: "x", count: 5000)
        let root = FakeElement(role: "AXTextArea", label: long, value: long)
        let (records, _) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records[0].value?.count, defaultMaxTextLength)
        XCTAssertEqual(records[0].label?.count, defaultMaxTextLength)
        XCTAssertTrue(records[0].clipped)
    }

    func testShortTextIsNotClipped() {
        let (records, _) = serialize(root: FakeElement(role: "AXStaticText", value: "hi"), maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records[0].value, "hi")
        XCTAssertFalse(records[0].clipped)
    }

    func testStopsAndTruncatesWhenTimeBudgetRunsOut() {
        let root = FakeElement(role: "AXWindow", children: (0..<10).map { FakeElement(role: "AXButton", label: "b\($0)") })
        var calls = 0
        let (records, truncated) = serialize(root: root, maxElements: 400, maxDepth: 30, shouldStop: { calls += 1; return calls > 3 })
        XCTAssertLessThan(records.count, 11)
        XCTAssertGreaterThan(records.count, 0)
        XCTAssertTrue(truncated)
    }
}
