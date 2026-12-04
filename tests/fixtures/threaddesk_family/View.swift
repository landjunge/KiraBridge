import AppKit

private final class FixtureReads {
    struct Pending {
        let resource: String
        let arguments: [String: String]
        let complete: (Any?) -> Void
    }

    var pending: [Pending] = []

    func get(_ path: String, _ complete: @escaping (Any?) -> Void) {
        let parts = URLComponents(string: path)!
        precondition(parts.scheme == nil && parts.host == nil && parts.path.hasPrefix("/api/family/threaddesk/"))
        pending.append(Pending(resource: parts.path.components(separatedBy: "/").last!,
                               arguments: Dictionary(uniqueKeysWithValues: parts.queryItems!.map { ($0.name, $0.value!) }),
                               complete: complete))
    }

    func take(_ resource: String, _ arguments: [String: String]) -> (Any?) -> Void {
        let index = pending.firstIndex { request in
            request.resource == resource && arguments.allSatisfy { request.arguments[$0.key] == $0.value }
        }
        precondition(index != nil, "Missing request: \(resource) \(arguments)")
        return pending.remove(at: index!).complete
    }
}

private func drain() {
    RunLoop.main.run(until: Date().addingTimeInterval(0.06))
}

private func children(_ view: NSView) -> [NSView] {
    [view] + view.subviews.flatMap(children)
}

private func thread(_ id: String, _ title: String, board: Bool = false) -> [String: Any] {
    ["id": id, "title": title, "kind": "thread", "board": board]
}

private func dependency(_ target: [String: Any]) -> [String: Any] {
    ["target": target, "relation": "depends_on", "direction": "outgoing"]
}

private let snapshot = String(repeating: "a", count: 64)

private func list(_ rows: [[String: Any]], next: Int? = nil, workspace: String = "fixture_workspace") -> [String: Any] {
    ["workspace_id": workspace, "snapshot": snapshot, "items": rows, "total": rows.count + (next == nil ? 0 : 1),
     "next_offset": next.map { $0 as Any } ?? NSNull()]
}

private func document(_ body: String, entries: [String] = [], next: Int? = nil) -> [String: Any] {
    ["workspace_id": "fixture_workspace", "title": "Synthetic document", "description": body, "notes": "",
     "entries": entries.map { ["content": $0] }, "next_offset": next.map { $0 as Any } ?? NSNull()]
}

@main
struct TestThreadDeskFamilyView {
    static func main() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        FamilyLocalization.choose("de")
        let calls = FixtureReads()
        let suite = "ThreadDeskPanelFixture-\(UUID().uuidString)"
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        prefs.set(184, forKey: "family_left_width")
        prefs.set(342, forKey: "kiros_right_width")
        let surface = ThreadDeskFamilyView(read: calls.get, preferences: prefs)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 640),
                              styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        let host = window.contentView!
        host.addSubview(surface.view)
        surface.view.frame = host.bounds
        let find = { (name: String) in children(surface.view).first { $0.identifier?.rawValue == name }! }
        let table = find("ThreadDeskFamilyThreads") as! NSTableView
        let search = find("ThreadDeskFamilySearch") as! NSSearchField
        let outline = find("ThreadDeskFamilyLinks") as! NSOutlineView
        let preview = find("ThreadDeskFamilyDocument") as! NSTextView
        surface.select(.k1)
        surface.select(.k2)
        calls.take("collection", ["slot": "K1"])(list([thread("wrong", "Stale collection")]))
        drain()
        precondition(table.numberOfRows == 0)
        calls.take("collection", ["slot": "K2", "offset": "0"])(list([thread("first", "First")], next: 1))
        drain()
        precondition(table.numberOfRows == 1)

        search.stringValue = "Board"
        surface.controlTextDidChange(Notification(name: NSControl.textDidChangeNotification, object: search))
        calls.take("collection", ["slot": "K2", "offset": "1", "workspace_id": "fixture_workspace", "snapshot": snapshot])(
            list([thread("second", "Board", board: true)]))
        drain()
        precondition(table.numberOfRows == 1)
        search.stringValue = ""
        surface.controlTextDidChange(Notification(name: NSControl.textDidChangeNotification, object: search))
        precondition(table.numberOfRows == 2)

        table.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
        let staleDocument = calls.take("document", ["id": "first", "board": "false", "workspace_id": "fixture_workspace"])
        let staleLinks = calls.take("links", ["id": "first", "workspace_id": "fixture_workspace"])
        table.selectRowIndexes(IndexSet(integer: 1), byExtendingSelection: false)
        staleDocument(document("Wrong content"))
        staleLinks(list([dependency(thread("wrong", "Wrong dependency"))]))
        let literal = "Literal https://example.invalid/?fixture=true"
        calls.take("document", ["id": "second", "board": "true", "offset": "0"])(
            document(literal, entries: ["Original board entry"], next: 1))
        let linkedNode: [String: Any] = ["id": "dependency", "title": "Build prerequisite", "kind": "node"]
        calls.take("links", ["id": "second", "kind": "thread", "offset": "0"])(
            list([dependency(linkedNode)], next: 1))
        drain()
        precondition(preview.string.contains(literal) && preview.string.contains("Original board entry"))
        precondition(!preview.string.contains("Wrong content") && !preview.isEditable)
        precondition(preview.textStorage?.attribute(.link, at: 0, effectiveRange: nil) == nil)
        precondition(outline.numberOfRows == 2)

        let documentMore = children(surface.view).compactMap { $0 as? NSButton }.first { $0.title == "Weitere Beiträge laden" }!
        NSApp.sendAction(documentMore.action!, to: documentMore.target, from: documentMore)
        calls.take("document", ["id": "second", "offset": "1", "workspace_id": "fixture_workspace"])(
            document(literal, entries: ["Later board entry"]))
        drain()
        precondition(preview.string.components(separatedBy: literal).count == 2 && preview.string.contains("Later board entry"))

        outline.selectRowIndexes(IndexSet(integer: 1), byExtendingSelection: false)
        NSApp.sendAction(outline.doubleAction!, to: outline.target, from: outline)
        calls.take("links", ["id": "second", "offset": "1", "workspace_id": "fixture_workspace", "snapshot": snapshot])(
            list([dependency(linkedNode), dependency(["id": "file", "title": "Library label", "kind": "file"])]))
        drain()
        precondition(outline.numberOfRows == 2)
        let branch = outline.item(atRow: 0)!
        outline.expandItem(branch)
        calls.take("links", ["id": "dependency", "kind": "node", "workspace_id": "fixture_workspace"])(
            list([dependency(thread("second", "Existing board", board: true))]))
        drain()
        precondition(outline.numberOfRows == 3)
        precondition(!outline.isExpandable(outline.item(atRow: 1)!))
        outline.expandItem(outline.item(atRow: 2)!)
        calls.take("links", ["id": "file", "kind": "file", "workspace_id": "fixture_workspace"])(
            list([dependency(linkedNode)]))
        drain()
        precondition(outline.numberOfRows == 4)
        precondition(calls.pending.isEmpty)
        let split = surface.splitView
        let leftKey = "family.threaddesk.sidebar.width"
        let rightKey = "family.threaddesk.inspector.width"
        func resize(_ width: CGFloat) {
            surface.view.frame.size.width = width
            surface.view.needsLayout = true
            surface.view.layoutSubtreeIfNeeded()
            drain()
        }
        func widths(_ expectedLeft: CGFloat, _ expectedRight: CGFloat) {
            let left = split.subviews[0].frame.width
            let right = split.subviews[2].frame.width
            precondition(abs(left - expectedLeft) <= 1 && abs(right - expectedRight) <= 1,
                         "Unexpected pane widths: \(left), \(right)")
        }

        resize(1100)
        split.setPosition(270, ofDividerAt: 0)
        surface.recordDividerChange(at: NSPoint(x: split.subviews[0].frame.maxX, y: 200))
        let storedLeft = prefs.double(forKey: leftKey)
        precondition(abs(storedLeft - 270) <= 1 && prefs.object(forKey: rightKey) == nil)
        split.setPosition(split.bounds.width - 320 - split.dividerThickness, ofDividerAt: 1)
        surface.recordDividerChange(at: NSPoint(x: split.subviews[2].frame.minX, y: 200))
        widths(270, 320)
        let storedRight = prefs.double(forKey: rightKey)
        precondition(abs(storedRight - 320) <= 1, "Saved right width: \(storedRight)")

        let windowBounds = window.frame
        surface.toggleSidebar()
        precondition(!surface.sidebarVisible && surface.inspectorVisible)
        surface.toggleSidebar()
        surface.toggleInspector()
        precondition(surface.sidebarVisible && !surface.inspectorVisible)
        surface.toggleInspector()
        widths(270, 320)
        precondition(window.frame == windowBounds)
        precondition(table.selectedRow == 1 && preview.string.contains("Original board entry"))

        resize(820)
        precondition(surface.sidebarVisible && surface.inspectorVisible)
        precondition(split.subviews[1].frame.width >= 300)
        precondition(split.subviews[2].frame.width < 320)
        resize(660)
        precondition(surface.sidebarVisible && !surface.inspectorVisible,
                     "narrow bounds \(surface.view.bounds), \(split.bounds), panes \(split.subviews.map { $0.frame })")
        precondition(prefs.double(forKey: leftKey) == storedLeft)
        precondition(prefs.double(forKey: rightKey) == storedRight)
        surface.toggleInspector()
        precondition(!prefs.bool(forKey: "family.threaddesk.inspector.collapsed"))
        resize(1100)
        widths(270, 320)

        surface.toggleInspector()
        let reopened = ThreadDeskFamilyView(read: calls.get, preferences: prefs)
        surface.view.removeFromSuperview()
        host.addSubview(reopened.view)
        reopened.view.frame = host.bounds
        reopened.view.layoutSubtreeIfNeeded()
        drain()
        precondition(reopened.sidebarVisible && !reopened.inspectorVisible)
        reopened.toggleInspector()
        precondition(abs(reopened.splitView.subviews[0].frame.width - 270) <= 1)
        precondition(abs(reopened.splitView.subviews[2].frame.width - 320) <= 1)
        precondition(prefs.double(forKey: "family_left_width") == 184)
        precondition(prefs.double(forKey: "kiros_right_width") == 342)

        print("ThreadDesk native search, exact scope, delayed responses, document paging and safe link expansion passed")
    }
}
