import AppKit
import WebKit

@MainActor
func probeAuthenticatedProductConsole(_ view: WKWebView, frame: WKFrameInfo?, reply: @escaping (Bool) -> Void) {
    preconditionFailure("The detached fixture must not use a console")
}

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
        for path in ["collection?slot=K2", "document?id=fixture", "links?id=fixture"] {
            precondition(isThreadDeskFamilyRead("/api/family/threaddesk/" + path))
        }
        for path in ["/api/control/status", "/api/family/threaddesk/collection/", "/api/family/threaddesk/edit",
                     "/api/family/threaddesk/document#preview", "//127.0.0.1/api/family/threaddesk/links",
                     "http://127.0.0.1:8766/api/family/threaddesk/document"] {
            precondition(!isThreadDeskFamilyRead(path))
        }
        FamilyLocalization.choose("de")
        let calls = FixtureReads()
        let suite = "ThreadDeskPanelFixture-\(UUID().uuidString)"
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        prefs.set(184, forKey: "family_left_width")
        prefs.set(342, forKey: "kiros_right_width")
        let surface = ThreadDeskFamilyView(read: calls.get, preferences: prefs)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1400, height: 640),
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
        let side = FamilyLayout.sidePanelWidth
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

        // Both side columns have the fixed Family width and the center keeps the Family minimum.
        resize(1400)
        precondition(surface.sidebarVisible && surface.inspectorVisible)
        widths(side, side)
        precondition(split.subviews[1].frame.width >= FamilyLayout.mainMin)
        // Dividers offer no drag area, and no width is stored.
        for index in 0...1 {
            precondition(surface.splitView(split, effectiveRect: NSRect(x: 0, y: 0, width: 1, height: 100),
                                           forDrawnRect: NSRect(x: 0, y: 0, width: 1, height: 100),
                                           ofDividerAt: index) == .zero)
        }
        precondition(prefs.object(forKey: leftKey) == nil && prefs.object(forKey: rightKey) == nil)

        let windowBounds = window.frame
        surface.toggleSidebar()
        precondition(!surface.sidebarVisible && surface.inspectorVisible)
        surface.toggleSidebar()
        surface.toggleInspector()
        precondition(surface.sidebarVisible && !surface.inspectorVisible)
        surface.toggleInspector()
        widths(side, side)
        precondition(window.frame == windowBounds)
        precondition(table.selectedRow == 1 && preview.string.contains("Original board entry"))

        // Narrow windows collapse the panels automatically: one fits from 962, two from about 1254.
        resize(1100)
        precondition(surface.sidebarVisible && !surface.inspectorVisible,
                     "mid bounds \(surface.view.bounds), panes \(split.subviews.map { $0.frame })")
        precondition(split.subviews[1].frame.width >= FamilyLayout.mainMin)
        resize(820)
        precondition(!surface.sidebarVisible && !surface.inspectorVisible,
                     "narrow bounds \(surface.view.bounds), panes \(split.subviews.map { $0.frame })")
        resize(1400)
        precondition(surface.sidebarVisible && surface.inspectorVisible)
        widths(side, side)
        precondition(prefs.object(forKey: leftKey) == nil && prefs.object(forKey: rightKey) == nil)

        surface.toggleInspector()
        precondition(prefs.bool(forKey: "family.threaddesk.inspector.collapsed"))
        let reopened = ThreadDeskFamilyView(read: calls.get, preferences: prefs)
        surface.view.removeFromSuperview()
        host.addSubview(reopened.view)
        reopened.view.frame = host.bounds
        reopened.view.layoutSubtreeIfNeeded()
        drain()
        precondition(reopened.sidebarVisible && !reopened.inspectorVisible)
        reopened.toggleInspector()
        precondition(abs(reopened.splitView.subviews[0].frame.width - side) <= 1)
        precondition(abs(reopened.splitView.subviews[2].frame.width - side) <= 1)
        precondition(prefs.double(forKey: "family_left_width") == 184)
        precondition(prefs.double(forKey: "kiros_right_width") == 342)

        print("ThreadDesk native search, exact scope, delayed responses, document paging and safe link expansion passed")
    }
}
