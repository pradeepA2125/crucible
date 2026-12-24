import XCTest
@testable import ScreenCore

final class ElementsTests: XCTestCase {
    func testSecureFieldWithholdsValue() {
        let root = FakeElement(role: "AXWindow", children: [FakeElement(role: "AXTextField", subrole: "AXSecureTextField", value: "hunter2")])
        let records = serialize(root: root, maxElements: 400, maxDepth: 30).records
        XCTAssertEqual(records[1].secure, true)
        XCTAssertNil(records[1].value)
    }

    func testDoesNotWalkIntoASecureField() {
        let field = FakeElement(role: "AXTextField", subrole: "AXSecureTextField",
                                children: [FakeElement(role: "AXStaticText", value: "hunter2")])
        let root = FakeElement(role: "AXWindow", children: [field, FakeElement(role: "AXButton", label: "OK")])
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.map(\.role), ["AXWindow", "AXTextField", "AXButton"])
        XCTAssertFalse(truncated)
    }

    func testTruncatesAtMaxElements() {
        let root = FakeElement(role: "AXWindow", children: (0..<1000).map { FakeElement(role: "AXStaticText", value: "row \($0)") })
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.count, 400)
        XCTAssertTrue(truncated)
        XCTAssertEqual(records[0].id, "e1")
    }

    func testDepthLimitTruncates() {
        let deep = FakeElement(role: "AXGroup", label: "a", children: [FakeElement(role: "AXGroup", label: "b", children: [FakeElement(role: "AXButton")])])
        let listing = serialize(root: deep, maxElements: 400, maxDepth: 1)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.count, 2)
        XCTAssertTrue(truncated)
    }

    func testVisitsDepthFirstWithSequentialIds() {
        let root = FakeElement(role: "AXWindow", children: [
            FakeElement(role: "AXGroup", label: "g", children: [FakeElement(role: "AXButton", label: "a")]),
            FakeElement(role: "AXButton", label: "b"),
        ])
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.map { $0.id }, ["e1", "e2", "e3", "e4"])
        XCTAssertEqual(records.map { $0.label }, [nil, "g", "a", "b"])
        XCTAssertFalse(truncated)
        XCTAssertEqual(records[0].secure, false)
    }

    func testClipsLongValueAndLabelAndMarksIt() {
        let long = String(repeating: "x", count: 5000)
        let root = FakeElement(role: "AXStaticText", label: long, value: long)
        let records = serialize(root: root, maxElements: 400, maxDepth: 30).records
        XCTAssertEqual(records[0].value?.count, defaultMaxTextLength)
        XCTAssertEqual(records[0].label?.count, defaultMaxTextLength)
        XCTAssertTrue(records[0].clipped)
    }

    func testShortTextIsNotClipped() {
        let records = serialize(root: FakeElement(role: "AXStaticText", value: "hi"), maxElements: 400, maxDepth: 30).records
        XCTAssertEqual(records[0].value, "hi")
        XCTAssertFalse(records[0].clipped)
    }

    func testStopsAndTruncatesWhenTimeBudgetRunsOut() {
        let root = FakeElement(role: "AXWindow", children: (0..<10).map { FakeElement(role: "AXButton", label: "b\($0)") })
        var calls = 0
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30, shouldStop: { calls += 1; return calls > 3 })
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertLessThan(records.count, 11)
        XCTAssertGreaterThan(records.count, 0)
        XCTAssertTrue(truncated)
    }

    /// An element whose app stops answering while its label is read.
    private struct HungElement: RawElement {
        let budget: ReadBudget
        let role = "AXButton", subrole: String? = nil, value: String? = nil, enabled = true, selected = false
        let frame = Rect(x: 0, y: 0, width: 1, height: 1)
        var label: String? { budget.appStoppedAnswering(); return nil }
        var children: [RawElement] { XCTFail("read a child after the app stopped answering"); return [] }
    }

    func testStopsAtTheFirstReadTheAppDoesNotAnswer() {
        let budget = ReadBudget(seconds: 5)
        let root = FakeElement(role: "AXWindow", children: [
            FakeElement(role: "AXButton", label: "a"), HungElement(budget: budget), FakeElement(role: "AXButton", label: "b"),
        ])
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30, shouldStop: { budget.isSpent })
        let (records, truncated) = (listing.records, listing.truncated)
        // The half-read element is left out: what it did not say must not look like an answer.
        XCTAssertEqual(records.map(\.label), [nil, "a"])
        XCTAssertTrue(truncated)
    }

    func testReadBudgetEndsWithTimeOrAnUnresponsiveApp() {
        var now = Date(timeIntervalSince1970: 0)
        let timed = ReadBudget(seconds: 5, now: { now })
        XCTAssertFalse(timed.isSpent)
        now += 5
        XCTAssertTrue(timed.isSpent)
        let hung = ReadBudget(seconds: 5)
        XCTAssertFalse(hung.isSpent)
        hung.appStoppedAnswering()
        XCTAssertTrue(hung.isSpent)
    }

    private func nested(_ count: Int, _ inner: RawElement) -> RawElement {
        (0..<count).reduce(inner) { child, _ in FakeElement(role: "AXGroup", children: [child]) }
    }

    func testReachesPageContentAfterAToolbarAndInsideManyBareGroups() {
        let toolbar = FakeElement(role: "AXToolbar", children: (0..<60).map { FakeElement(role: "AXButton", label: "t\($0)") })
        let text = nested(25, FakeElement(role: "AXStaticText", value: "Hello from the page"))
        let page = nested(6, FakeElement(role: "AXWebArea", label: "Page", children: [text]))
        let window = FakeElement(role: "AXWindow", children: [toolbar, page])
        let listing = serialize(root: window, maxElements: 400, maxDepth: 30)
        let (records, truncated, hasWebContent) = (listing.records, listing.truncated, listing.hasWebContent)
        XCTAssertEqual(records.last?.value, "Hello from the page")
        XCTAssertEqual(records.count, 64) // window, toolbar and its 60, web area, text
        XCTAssertEqual(records.last?.id, "e64")
        XCTAssertFalse(truncated)
        XCTAssertTrue(hasWebContent)
    }

    func testBareGroupsDoNotUseUpTheElementLimit() {
        let rows = (0..<300).map { nested(3, FakeElement(role: "AXStaticText", value: "row \($0)")) }
        let listing = serialize(root: FakeElement(role: "AXWindow", children: rows), maxElements: 400, maxDepth: 30)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.count, 301)
        XCTAssertFalse(truncated)
    }

    func testKeepsGroupsThatSaySomething() {
        let root = FakeElement(role: "AXWindow", children: [
            FakeElement(role: "AXGroup", label: "Messages"), FakeElement(role: "AXGroup", value: "3"),
            FakeElement(role: "AXGroup", subrole: "AXLandmarkMain"), FakeElement(role: "AXGroup"),
        ])
        XCTAssertEqual(serialize(root: root, maxElements: 400, maxDepth: 30).records.count, 4)
    }

    /// A group that contains itself, as a broken app can report.
    private struct EndlessGroup: RawElement {
        let role = "AXGroup", subrole: String? = nil, label: String? = nil, value: String? = nil, enabled = true, selected = false
        let frame = Rect(x: 0, y: 0, width: 1, height: 1)
        var children: [RawElement] { [EndlessGroup()] }
    }

    func testEndlessBareGroupsEndTheWalk() {
        let listing = serialize(root: EndlessGroup(), maxElements: 400, maxDepth: 30)
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.count, 1) // the root is always listed
        XCTAssertTrue(truncated)
    }

    func testABareGroupWhoseReadsWentUnansweredIsATruncation() {
        let budget = ReadBudget(seconds: 5)
        struct HungGroup: RawElement {
            let budget: ReadBudget
            let role = "AXGroup", subrole: String? = nil, label: String? = nil, enabled = true, selected = false
            let frame = Rect(x: 0, y: 0, width: 1, height: 1)
            var value: String? { budget.appStoppedAnswering(); return nil }
            var children: [RawElement] { XCTFail("read children after the app stopped answering"); return [] }
        }
        let root = FakeElement(role: "AXWindow", children: [HungGroup(budget: budget)])
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30, shouldStop: { budget.isSpent })
        let (records, truncated) = (listing.records, listing.truncated)
        XCTAssertEqual(records.count, 1)
        XCTAssertTrue(truncated)
    }

    func testAnEmptyWebAreaIsNotWebContent() {
        func hasContent(_ children: [RawElement]) -> Bool {
            serialize(root: FakeElement(role: "AXWindow", children: children), maxElements: 400, maxDepth: 30).hasWebContent
        }
        XCTAssertFalse(hasContent([FakeElement(role: "AXButton", label: "Back")]))
        XCTAssertFalse(hasContent([FakeElement(role: "AXWebArea", label: "Page")]))
        XCTAssertFalse(hasContent([FakeElement(role: "AXWebArea", children: [nested(2, FakeElement(role: "AXWebArea"))])]))
        XCTAssertTrue(hasContent([FakeElement(role: "AXWebArea", children: [nested(2, FakeElement(role: "AXLink", label: "a"))])]))
        // What follows the web area is outside it.
        XCTAssertFalse(hasContent([FakeElement(role: "AXWebArea"), FakeElement(role: "AXButton", label: "a")]))
    }

    private func records(_ children: [RawElement],
                         onListed: (ElementRecord, RawElement) -> Void = { _, _ in }) -> [ElementRecord] {
        serialize(root: FakeElement(role: "AXWindow", children: children), maxElements: 400, maxDepth: 30,
                  onListed: onListed).records
    }

    func testSelectionIsReadForRowsCellsAndParentsOfText() {
        let text = FakeElement(role: "AXStaticText", value: "Hello", selected: true)
        let listed = records([
            FakeElement(role: "AXRow", selected: true),
            FakeElement(role: "AXCell", selected: true),
            FakeElement(role: "AXOutlineRow", selected: true),
            FakeElement(role: "AXGroup", label: "Item", selected: true, children: [text]),
            FakeElement(role: "AXButton", label: "Bold", selected: true),
            FakeElement(role: "AXRow"),
        ])
        XCTAssertEqual(listed.map { "\($0.role) \($0.selected)" }, [
            "AXWindow false", "AXRow true", "AXCell true", "AXOutlineRow true",
            "AXGroup true", "AXStaticText false", "AXButton false", "AXRow false",
        ])
    }

    func testEveryListedElementIsReportedWithItsId() {
        var reported: [String] = []
        let bare = FakeElement(role: "AXGroup", children: [FakeElement(role: "AXTextField", label: "B")])
        _ = records([FakeElement(role: "AXButton", label: "A"), bare],
                    onListed: { record, element in reported.append("\(record.id) \(element.label ?? "-")") })
        XCTAssertEqual(reported, ["e1 -", "e2 A", "e3 B"])
    }

    func testASearchFieldIsReportedByItsSubrole() {
        let field = FakeElement(role: "AXTextField", subrole: "AXSearchField")
        XCTAssertEqual(records([field]).last?.role, "AXSearchField")
    }

    func testAnEditableValueIsKeptLonger() {
        let long = String(repeating: "a", count: 4001)
        for role in ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"] {
            let record = records([FakeElement(role: role, value: long)]).last!
            XCTAssertEqual(record.value?.count, 4000, role)
            XCTAssertTrue(record.clipped, role)
            let whole = records([FakeElement(role: role, value: String(long.prefix(4000)))]).last!
            XCTAssertFalse(whole.clipped, role)
        }
        let text = records([FakeElement(role: "AXStaticText", label: long, value: long)]).last!
        XCTAssertEqual(text.value?.count, 1500)
        XCTAssertEqual(records([FakeElement(role: "AXTextArea", label: long)]).last?.label?.count, 1500)
    }

    /// Counts how often the app is asked whether this is selected.
    private struct CountingElement: RawElement {
        let count: () -> Void
        let role = "AXGroup", subrole: String? = nil, label: String? = "Item", value: String? = nil, enabled = true
        let frame = Rect(x: 0, y: 0, width: 1, height: 1)
        var selected: Bool { count(); return false }
        var children: [RawElement] { (0..<3).map { _ in FakeElement(role: "AXStaticText", value: "a") } }
    }

    func testAParentOfSeveralTextsIsAskedOnce() {
        var reads = 0
        _ = records([CountingElement(count: { reads += 1 })])
        XCTAssertEqual(reads, 1)
    }

    func testNamesTheElementThatHoldsEachOne() {
        let root = FakeElement(role: "AXWindow", children: [
            FakeElement(role: "AXRow", children: [
                nested(3, FakeElement(role: "AXCell", children: [FakeElement(role: "AXStaticText", value: "a")])),
                FakeElement(role: "AXButton", label: "b"),
            ]),
            FakeElement(role: "AXButton", label: "c"),
        ])
        var listed: [String?] = []
        let records = serialize(root: root, maxElements: 400, maxDepth: 30, onListed: { record, _ in listed.append(record.parent) }).records
        XCTAssertEqual(records.map(\.role), ["AXWindow", "AXRow", "AXCell", "AXStaticText", "AXButton", "AXButton"])
        // The bare groups around the cell aren't listed, so the row holds it.
        XCTAssertEqual(records.map(\.parent), [nil, "e1", "e2", "e3", "e2", "e1"])
        XCTAssertEqual(listed, records.map(\.parent))
    }

    func testAnEditorWhoseTextIsCutOffByAnyLimitMakesTheLookTruncated() {
        let paragraphs = (0..<5).map { FakeElement(role: "AXStaticText", value: "p\($0)") }
        let editor = FakeElement(role: "AXTextArea", children: paragraphs)
        let root = FakeElement(role: "AXWindow", children: [editor])
        let whole = serialize(root: root, maxElements: 7, maxDepth: 30)
        XCTAssertEqual(whole.records.filter { $0.parent == "e2" }.count, 5)
        XCTAssertFalse(whole.truncated)
        XCTAssertTrue(serialize(root: root, maxElements: 6, maxDepth: 30).truncated)
        XCTAssertTrue(serialize(root: root, maxElements: 400, maxDepth: 1).truncated)
    }

    private func group(_ children: RawElement..., frame: Rect = Rect(x: 0, y: 0, width: 10, height: 10)) -> RawElement {
        FakeElement(role: "AXGroup", frame: frame, children: children)
    }

    func testTellsWhichGroupsItLeftOut() {
        let entry = Rect(x: 1, y: 2, width: 30, height: 40)
        let root = FakeElement(role: "AXWindow", children: [group(
            FakeElement(role: "AXStaticText", value: "Members"),
            group(FakeElement(role: "AXStaticText", value: "Anna"), FakeElement(role: "AXButton", label: "Remove"), frame: entry),
            FakeElement(role: "AXList", children: [group(FakeElement(role: "AXStaticText", value: "a"), FakeElement(role: "AXStaticText", value: "b"))]))])
        let listing = serialize(root: root, maxElements: 400, maxDepth: 30)
        XCTAssertEqual(listing.records.map(\.id), ["e1", "e2", "e3", "e4", "e5", "e6", "e7"])
        XCTAssertEqual(listing.records.map(\.parent), [nil, "e1", "e1", "e1", "e1", "e5", "e5"])
        XCTAssertEqual(listing.records.map(\.group), [nil, "g1", "g2", "g2", "g1", "g3", "g3"])
        XCTAssertEqual(listing.groups.map(\.id), ["g1", "g2", "g3"])
        XCTAssertEqual(listing.groups.map(\.parent), ["e1", "g1", "e5"])
        XCTAssertEqual(listing.groups[1].frame, entry)
    }

    func testAGroupAroundOneThingIsNotMentioned() {
        let one = nested(3, FakeElement(role: "AXStaticText", value: "a"))
        let listing = serialize(root: FakeElement(role: "AXWindow", children: [nested(4, group(one, group(), nested(2, group(one, one))))]),
                                maxElements: 400, maxDepth: 30)
        XCTAssertEqual(listing.groups.map(\.id), ["g1", "g2"])
        XCTAssertEqual(listing.groups.map(\.parent), ["e1", "g1"])
        XCTAssertEqual(listing.records.map(\.group), [nil, "g1", "g2", "g2"])
    }

    /// Each one divides what it holds, so there are fewer of them than elements, whatever the page does.
    func testThereAreFewerGroupsThanElements() {
        func halved(_ count: Int) -> RawElement {
            count == 1 ? nested(5, FakeElement(role: "AXStaticText", value: "a")) : nested(5, group(halved(count / 2), halved(count - count / 2)))
        }
        let listing = serialize(root: FakeElement(role: "AXWindow", children: [halved(1000)]), maxElements: 400, maxDepth: 30)
        XCTAssertEqual(listing.records.count, 400)
        XCTAssertTrue(listing.truncated)
        XCTAssertLessThan(listing.groups.count, 400)
        let known = Set(listing.groups.map(\.id) + listing.records.map(\.id))
        XCTAssertTrue(listing.groups.allSatisfy { known.contains($0.parent) })
        XCTAssertTrue(listing.records.allSatisfy { $0.group.map(known.contains) ?? true })
    }

    func testMarksDialogs() {
        let listed = records([
            FakeElement(role: "AXSheet"), FakeElement(role: "AXGroup", subrole: "AXApplicationDialog"),
            FakeElement(role: "AXWindow", subrole: "AXSystemDialog"), FakeElement(role: "AXGroup", label: "a"),
        ])
        XCTAssertEqual(listed.map(\.dialog), [nil, true, true, true, nil])
        XCTAssertEqual(listed.map(\.role), ["AXWindow", "AXSheet", "AXGroup", "AXWindow", "AXGroup"])
    }

    /// A mail page: a long inbox and, after it, the window for a new message.
    private func inbox(rows: Int, visible: Int) -> FakeElement {
        FakeElement(role: "AXWindow", frame: Rect(x: 0, y: 0, width: 800, height: 600), children: [
            FakeElement(role: "AXScrollArea", frame: Rect(x: 0, y: 0, width: 800, height: 600), children: [
                FakeElement(role: "AXTable", label: "Inbox", frame: Rect(x: 0, y: 0, width: 800, height: 9000), children: (0..<rows).map { row in
                    FakeElement(role: "AXRow", label: "mail \(row)", frame: Rect(x: 0, y: Double(row) * 600 / Double(visible), width: 800, height: 20),
                                children: (0..<4).map { FakeElement(role: "AXStaticText", value: "part \($0)") })
                }),
                FakeElement(role: "AXGroup", subrole: "AXApplicationDialog", label: "New Message", frame: Rect(x: 400, y: 200, width: 300, height: 300),
                            children: [FakeElement(role: "AXTextArea", label: "Message Body", frame: Rect(x: 400, y: 300, width: 300, height: 100))]),
            ]),
        ])
    }

    func testWhatIsScrolledAwayMakesRoomForWhatIsInFront() {
        let all = serialize(root: inbox(rows: 300, visible: 20), maxElements: 400, maxDepth: 30)
        XCTAssertFalse(all.records.contains { $0.label == "Message Body" })
        let seen = serialize(root: inbox(rows: 300, visible: 20), maxElements: 400, maxDepth: 30, onlyVisible: true)
        XCTAssertTrue(seen.records.contains { $0.label == "Message Body" })
        XCTAssertEqual(seen.records.filter { $0.role == "AXRow" }.count, 20)
        XCTAssertTrue(seen.truncated)
    }

    func testOneLongListLeavesRoomForWhatFollowsIt() {
        let seen = serialize(root: inbox(rows: 300, visible: 100), maxElements: 400, maxDepth: 30, onlyVisible: true)
        XCTAssertTrue(seen.records.contains { $0.label == "Message Body" })
        XCTAssertLessThanOrEqual(seen.records.count, maxElementsInOneList + 10)
        XCTAssertTrue(seen.truncated)
        // Every element still names one that is listed.
        let ids = Set(seen.records.map(\.id))
        XCTAssertTrue(seen.records.dropFirst().allSatisfy { $0.parent.map(ids.contains) == true })
    }

    func testSomethingWithoutASizeIsNotTakenForScrolledAway() {
        let empty = Rect(x: 0, y: -50, width: 0, height: 0)
        let root = FakeElement(role: "AXWindow", frame: Rect(x: 0, y: 0, width: 800, height: 600), children: [
            FakeElement(role: "AXGroup", label: "Menu", frame: empty, children: [FakeElement(role: "AXButton", label: "Open", frame: Rect(x: 5, y: 5, width: 9, height: 9))])])
        XCTAssertTrue(serialize(root: root, maxElements: 400, maxDepth: 30, onlyVisible: true).records.contains { $0.label == "Open" })
    }
}
