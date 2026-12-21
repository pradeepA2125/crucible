import XCTest
@testable import ScreenCore

final class ElementsTests: XCTestCase {
    func testSecureFieldWithholdsValue() {
        let root = FakeElement(role: "AXWindow", children: [FakeElement(role: "AXTextField", subrole: "AXSecureTextField", value: "hunter2")])
        let (records, _) = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(records[1].secure, true)
        XCTAssertNil(records[1].value)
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
}
