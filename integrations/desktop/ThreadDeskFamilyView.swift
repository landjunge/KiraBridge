import AppKit

private enum ThreadDeskObjectKind: String {
    case thread, node, file
}

private struct ThreadDeskObjectID: Hashable {
    let kind: ThreadDeskObjectKind
    let id: String
}

private struct ThreadDeskObject {
    let key: ThreadDeskObjectID
    let title: String
    let board: Bool

    init?(_ value: Any) {
        guard let fields = value as? [String: Any], let id = safeThreadDeskID(fields["id"]),
              let name = fields["kind"] as? String, let kind = ThreadDeskObjectKind(rawValue: name),
              let title = fields["title"] as? String else { return nil }
        key = ThreadDeskObjectID(kind: kind, id: id)
        self.title = title
        board = fields["board"] as? Bool == true
    }

    var typeTitle: String {
        switch key.kind {
        case .thread: return board ? "Whiteboard" : "Thread"
        case .file: return workspaceText("Bibliotheksdatei", "Library file")
        case .node: return workspaceText("Verknüpftes Objekt", "Linked object")
        }
    }
}

private struct ThreadDeskPage {
    let fields: [String: Any]
    let workspace: String
    let snapshot: String?
    let next: Int?

    init?(_ raw: Any?, workspace expected: String?, snapshot expectedSnapshot: String? = nil, offset: Int) {
        guard let value = raw as? [String: Any], let workspace = safeThreadDeskID(value["workspace_id"]),
              expected == nil || workspace == expected else { return nil }
        if let observed = value["snapshot"] {
            guard let digest = observed as? String,
                  digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
            snapshot = digest
        } else {
            snapshot = nil
        }
        guard expectedSnapshot == nil || snapshot == expectedSnapshot else { return nil }
        if let position = value["next_offset"], !(position is NSNull) {
            guard let next = position as? Int, next > offset else { return nil }
            self.next = next
        } else {
            next = nil
        }
        fields = value
        self.workspace = workspace
    }
}

private func safeThreadDeskID(_ value: Any?) -> String? {
    guard let id = value as? String,
          id.range(of: #"\A[A-Za-z0-9_-]{1,128}\z"#, options: .regularExpression) != nil else { return nil }
    return id
}

private final class ThreadDeskLink: NSObject {
    struct Identity: Hashable {
        let target: ThreadDeskObjectID
        let relationship: String
        let direction: String
    }

    let object: ThreadDeskObject
    let identity: Identity
    let children: ThreadDeskBranch?

    init?(_ value: Any, ancestors: Set<ThreadDeskObjectID>) {
        guard let fields = value as? [String: Any], let target = fields["target"],
              let object = ThreadDeskObject(target), let relation = fields["relation"] as? String,
              let direction = fields["direction"] as? String, ["incoming", "outgoing"].contains(direction) else { return nil }
        self.object = object
        identity = Identity(target: object.key, relationship: relation, direction: direction)
        children = ancestors.contains(object.key) ? nil : ThreadDeskBranch(object: object, ancestors: ancestors)
    }

    var relationshipTitle: String {
        let incoming = identity.direction == "incoming"
        switch identity.relationship {
        case "contains":
            return incoming ? workspaceText("Enthalten in", "Contained in") : workspaceText("Enthält", "Contains")
        case "depends_on":
            return incoming ? workspaceText("Wird benötigt von", "Required by") : workspaceText("Benötigt", "Requires")
        case "blocks":
            return incoming ? workspaceText("Blockiert durch", "Blocked by") : workspaceText("Blockiert", "Blocks")
        case "references":
            return incoming ? workspaceText("Referenziert von", "Referenced by") : workspaceText("Verweist auf", "References")
        default:
            return workspaceText("Verknüpft", "Related")
        }
    }
}

private final class ThreadDeskBranch {
    let object: ThreadDeskObject
    let ancestors: Set<ThreadDeskObjectID>
    var rows: [ThreadDeskLink] = []
    var next: Int? = 0
    var snapshot: String?
    var loading = false
    var failed = false
    lazy var more = ThreadDeskMore(self)

    init(object: ThreadDeskObject, ancestors: Set<ThreadDeskObjectID> = []) {
        self.object = object
        self.ancestors = ancestors.union([object.key])
    }
}

private final class ThreadDeskMore: NSObject {
    weak var branch: ThreadDeskBranch?
    init(_ branch: ThreadDeskBranch) { self.branch = branch }
}

/// One retained read-only work area. Each read is pinned to the workspace that
/// supplied the collection, including resources revealed later by expansion.
final class ThreadDeskFamilyView: NSSplitViewController, NSTableViewDataSource, NSTableViewDelegate,
                                  NSOutlineViewDataSource, NSOutlineViewDelegate, NSSearchFieldDelegate {
    private let read: (String, @escaping (Any?) -> Void) -> Void
    private let preferences: UserDefaults?
    private static let sidebarMinimum: CGFloat = 176
    private static let inspectorMinimum: CGFloat = 220
    private static let documentMinimum: CGFloat = 300
    private static let sidebarWidthKey = "family.threaddesk.sidebar.width"
    private static let inspectorWidthKey = "family.threaddesk.inspector.width"
    private static let sidebarCollapsedKey = "family.threaddesk.sidebar.collapsed"
    private static let inspectorCollapsedKey = "family.threaddesk.inspector.collapsed"
    private var sidebarWidth: CGFloat
    private var inspectorWidth: CGFloat
    private var sidebarCollapsed: Bool
    private var inspectorCollapsed: Bool
    private var fittedWidth: CGFloat?
    private var fittingColumns = false
    private let navigation = NSViewController()
    private let document = NSViewController()
    private let dependencies = NSViewController()
    private let search = NSSearchField()
    private let threads = NSTableView()
    private let outline = NSOutlineView()
    private let threadTitle = NSTextField(labelWithString: "")
    private let documentTitle = NSTextField(labelWithString: "")
    private let documentType = NSTextField(labelWithString: "")
    private let linksTitle = NSTextField(labelWithString: "")
    private let collectionStatus = wrapping("")
    private let documentStatus = wrapping("")
    private let linksStatus = wrapping("")
    private let previewScroll = NSTextView.scrollableTextView()
    private var preview: NSTextView { previewScroll.documentView as! NSTextView }
    private lazy var collectionMore = compactButton("", target: self, action: #selector(loadMoreCollection))
    private lazy var documentMore = compactButton("", target: self, action: #selector(loadMoreDocument))
    private lazy var openLink = compactButton("", target: self, action: #selector(openSelectedLink))
    private lazy var back = compactButton("", target: self, action: #selector(goBack), symbol: "chevron.left")
    private lazy var refresh = compactButton("", target: self, action: #selector(reloadCollection), symbol: "arrow.clockwise")
    private var collection: FamilyCollection?
    private var workspace: String?
    private var rows: [ThreadDeskObject] = []
    private var matches: [ThreadDeskObject] = []
    private var queries: [FamilyCollection: String] = [:]
    private var remembered: [FamilyCollection: (String, ThreadDeskObjectID)] = [:]
    private var collectionNext: Int? = 0
    private var collectionSnapshot: String?
    private var collectionTotal: Int?
    private var collectionFailed = false
    private var collectionLoading = false
    private var epoch = UUID()
    private var detailEpoch = UUID()
    private var restoringTableSelection = false
    private var selected: ThreadDeskObject?
    private var restoreSelection: ThreadDeskObjectID?
    private var history: [ThreadDeskObject] = []
    private var branches: ThreadDeskBranch?
    private var documentNext: Int? = nil
    private var documentLoading = false
    private var documentFailed = false
    private var documentHeading: String?
    private var documentBody: String?
    private var entries: [String] = []

    init(read: @escaping (String, @escaping (Any?) -> Void) -> Void, preferences: UserDefaults?) {
        self.read = read
        self.preferences = preferences
        sidebarWidth = Self.savedWidth(preferences, key: Self.sidebarWidthKey,
                                       minimum: Self.sidebarMinimum, fallback: 220)
        inspectorWidth = Self.savedWidth(preferences, key: Self.inspectorWidthKey,
                                         minimum: Self.inspectorMinimum, fallback: 290)
        sidebarCollapsed = preferences?.bool(forKey: Self.sidebarCollapsedKey) ?? false
        inspectorCollapsed = preferences?.bool(forKey: Self.inspectorCollapsedKey) ?? false
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    override func viewDidLoad() {
        super.viewDidLoad()
        splitView.isVertical = true
        splitView.dividerStyle = .thin
        threads.identifier = NSUserInterfaceItemIdentifier("ThreadDeskFamilyThreads")
        outline.identifier = NSUserInterfaceItemIdentifier("ThreadDeskFamilyLinks")
        search.identifier = NSUserInterfaceItemIdentifier("ThreadDeskFamilySearch")
        preview.identifier = NSUserInterfaceItemIdentifier("ThreadDeskFamilyDocument")
        search.delegate = self
        search.sendsSearchStringImmediately = true
        threads.delegate = self
        threads.dataSource = self
        outline.delegate = self
        outline.dataSource = self
        outline.target = self
        outline.doubleAction = #selector(openSelectedLink)
        outline.outlineTableColumn = setupTable(outline, column: "dependency")
        _ = setupTable(threads, column: "thread")

        preview.isEditable = false
        preview.isSelectable = true
        preview.isAutomaticLinkDetectionEnabled = false
        preview.isRichText = false
        preview.drawsBackground = false
        preview.textColor = Palette.accent
        preview.font = .systemFont(ofSize: 13)
        preview.textContainerInset = NSSize(width: 0, height: 6)
        previewScroll.drawsBackground = false
        previewScroll.hasVerticalScroller = true
        previewScroll.autohidesScrollers = true
        [threadTitle, documentTitle, linksTitle].forEach { label in
            label.font = .systemFont(ofSize: 17, weight: .semibold)
            label.textColor = FamilyWorkArea.threaddesk.accent
            label.lineBreakMode = .byTruncatingTail
            label.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        }
        documentType.textColor = Palette.muted
        documentType.font = .systemFont(ofSize: 12, weight: .medium)
        navigation.view = pane(top: [row(threadTitle, refresh), search], body: scroller(threads),
                               bottom: [collectionStatus, collectionMore])
        document.view = pane(top: [row(documentTitle, back), documentType],
                             body: previewScroll, bottom: [documentStatus, documentMore])
        dependencies.view = pane(top: [linksTitle], body: scroller(outline), bottom: [linksStatus, openLink])

        let sidebar = NSSplitViewItem(sidebarWithViewController: navigation)
        sidebar.canCollapse = true
        sidebar.minimumThickness = Self.sidebarMinimum
        let main = NSSplitViewItem(viewController: document)
        main.minimumThickness = Self.documentMinimum
        let inspector = NSSplitViewItem(viewController: dependencies)
        inspector.canCollapse = true
        inspector.minimumThickness = Self.inspectorMinimum
        for item in [sidebar, main, inspector] { addSplitViewItem(item) }
        localize()
    }

    var sidebarVisible: Bool { splitViewItems.first.map { !$0.isCollapsed } ?? true }
    var inspectorVisible: Bool { splitViewItems.last.map { !$0.isCollapsed } ?? true }

    override func viewDidLayout() {
        super.viewDidLayout()
        fitColumns()
    }

    private static func savedWidth(_ preferences: UserDefaults?, key: String,
                                   minimum: CGFloat, fallback: CGFloat) -> CGFloat {
        guard let value = preferences?.object(forKey: key) as? NSNumber else { return fallback }
        let width = CGFloat(value.doubleValue)
        return width.isFinite && width >= minimum ? width : fallback
    }

    func toggleSidebar() {
        let required = Self.documentMinimum + Self.sidebarMinimum + splitView.dividerThickness
        guard view.bounds.width >= required else { return }
        sidebarCollapsed = sidebarVisible
        preferences?.set(sidebarCollapsed, forKey: Self.sidebarCollapsedKey)
        fittedWidth = nil
        fitColumns()
    }

    func toggleInspector() {
        let divider = splitView.dividerThickness
        let reserved = sidebarVisible ? Self.sidebarMinimum + divider : 0
        guard view.bounds.width >= Self.documentMinimum + reserved + Self.inspectorMinimum + divider else { return }
        inspectorCollapsed = inspectorVisible
        preferences?.set(inspectorCollapsed, forKey: Self.inspectorCollapsedKey)
        fittedWidth = nil
        fitColumns()
    }

    private func fitColumns() {
        // The split view can exceed its host while both pane minimums apply.
        let width = view.bounds.width
        guard splitViewItems.count == 3, width > 0, fittedWidth != width else { return }
        fittedWidth = width
        fittingColumns = true
        defer { fittingColumns = false }
        let divider = splitView.dividerThickness
        let room = width - Self.documentMinimum
        let left = splitViewItems[0]
        let right = splitViewItems[2]
        let showLeft = !sidebarCollapsed && room >= Self.sidebarMinimum + divider
        let leftMinimum = showLeft ? Self.sidebarMinimum + divider : 0
        let showRight = !inspectorCollapsed && room >= leftMinimum + Self.inspectorMinimum + divider
        if left.isCollapsed == showLeft { left.isCollapsed = !showLeft }
        if right.isCollapsed == showRight { right.isCollapsed = !showRight }
        splitView.layoutSubtreeIfNeeded()

        let rightMinimum = showRight ? Self.inspectorMinimum + divider : 0
        let fittedLeft = showLeft ? min(sidebarWidth, room - rightMinimum - divider) : 0
        let leftSpace = showLeft ? fittedLeft + divider : 0
        if showLeft { splitView.setPosition(fittedLeft, ofDividerAt: 0) }
        if showRight {
            let fittedRight = min(inspectorWidth, room - leftSpace - divider)
            splitView.setPosition(width - fittedRight - divider, ofDividerAt: 1)
        }
    }

    override func splitViewDidResizeSubviews(_ notification: Notification) {
        super.splitViewDidResizeSubviews(notification)
        guard !fittingColumns, splitViewItems.count == 3,
              let event = NSApp.currentEvent, let window = splitView.window,
              event.window === window, !window.inLiveResize,
              [.leftMouseDragged, .leftMouseUp].contains(event.type) else { return }
        recordDividerChange(at: splitView.convert(event.locationInWindow, from: nil))
    }

    func recordDividerChange(at point: NSPoint) {
        let panes = splitView.arrangedSubviews
        guard panes.count == 3, (0...splitView.bounds.height).contains(point.y) else { return }
        let left = panes[0].frame
        let right = panes[2].frame
        if sidebarVisible && abs(point.x - left.maxX) <= 8 {
            let width = left.width
            guard width.isFinite, width >= Self.sidebarMinimum else { return }
            sidebarWidth = width
            preferences?.set(Double(width), forKey: Self.sidebarWidthKey)
        } else if inspectorVisible && abs(point.x - right.minX) <= 8 {
            let width = right.width
            guard width.isFinite, width >= Self.inspectorMinimum else { return }
            inspectorWidth = width
            preferences?.set(Double(width), forKey: Self.inspectorWidthKey)
        }
    }

    func localize() {
        guard isViewLoaded else { return }
        search.placeholderString = workspaceText("Markierte Threads suchen", "Find marked threads")
        search.setAccessibilityLabel(search.placeholderString)
        threads.setAccessibilityLabel(workspaceText("Markierte Threads und Whiteboards", "Marked threads and whiteboards"))
        outline.setAccessibilityLabel(workspaceText("ThreadDesk-Abhängigkeiten", "ThreadDesk dependencies"))
        linksTitle.stringValue = workspaceText("Verknüpfungen", "Links")
        refresh.title = workspaceText("Aktualisieren", "Refresh")
        refresh.toolTip = refresh.title
        back.title = workspaceText("Zurück", "Back")
        back.toolTip = back.title
        updateCollectionStatus()
        updateDocumentStatus()
        updateLinksStatus()
        threads.reloadData()
        outline.reloadData()
    }

    private func setupTable(_ table: NSTableView, column: String) -> NSTableColumn {
        table.headerView = nil
        table.rowHeight = 29
        table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.backgroundColor = Palette.surface
        table.allowsEmptySelection = true
        let item = NSTableColumn(identifier: NSUserInterfaceItemIdentifier(column))
        item.resizingMask = .autoresizingMask
        table.addTableColumn(item)
        return item
    }

    private func scroller(_ table: NSTableView) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.documentView = table
        return scroll
    }

    private func row(_ leading: NSView, _ trailing: NSButton) -> NSStackView {
        let stack = NSStackView(views: [leading, trailing])
        stack.alignment = .centerY
        stack.spacing = 8
        trailing.setContentHuggingPriority(.required, for: .horizontal)
        trailing.setContentCompressionResistancePriority(.required, for: .horizontal)
        return stack
    }

    private func pane(top: [NSView], body: NSView, bottom: [NSView]) -> NSView {
        let surface = SurfaceView(frame: .zero)
        let stack = NSStackView(views: top + [body] + bottom)
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.translatesAutoresizingMaskIntoConstraints = false
        body.setContentHuggingPriority(.defaultLow, for: .vertical)
        body.setContentCompressionResistancePriority(.defaultLow, for: .vertical)
        surface.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: surface.leadingAnchor, constant: 12),
            stack.trailingAnchor.constraint(equalTo: surface.trailingAnchor, constant: -12),
            stack.topAnchor.constraint(equalTo: surface.topAnchor, constant: 12),
            stack.bottomAnchor.constraint(equalTo: surface.bottomAnchor, constant: -12),
            body.widthAnchor.constraint(equalTo: stack.widthAnchor),
        ])
        for component in top + bottom where !(component is NSButton) {
            component.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        return surface
    }

    func select(_ slot: FamilyCollection) {
        _ = view
        if let collection { queries[collection] = search.stringValue }
        collection = slot
        search.stringValue = queries[slot] ?? ""
        reloadCollection()
    }

    @objc private func reloadCollection() {
        guard collection != nil else { return }
        epoch = UUID()
        workspace = nil
        rows = []
        collectionTotal = nil
        collectionNext = 0
        collectionSnapshot = nil
        collectionFailed = false
        collectionLoading = false
        restoreSelection = nil
        history = []
        display(nil)
        filterRows()
        loadMoreCollection()
    }

    private func selectionKey(_ slot: FamilyCollection) -> String {
        "family.threaddesk.selection." + slot.rawValue
    }

    private func persistSelection(_ object: ThreadDeskObject) {
        guard let collection, let workspace, rows.contains(where: { $0.key == object.key }) else { return }
        remembered[collection] = (workspace, object.key)
        preferences?.set(["workspace": workspace, "thread": object.key.id], forKey: selectionKey(collection))
        restoreSelection = nil
    }

    private func queryPath(_ resource: String, _ query: [URLQueryItem]) -> String {
        var url = URLComponents()
        url.path = "/api/family/threaddesk/" + resource
        url.queryItems = query
        return url.string ?? ""
    }

    private func offsetItem(_ offset: Int) -> URLQueryItem {
        URLQueryItem(name: "offset", value: String(offset))
    }

    @objc private func loadMoreCollection() {
        guard let collection, let offset = collectionNext, !collectionLoading else { return }
        if offset > 0 && collectionFailed {
            reloadCollection()
            return
        }
        let token = epoch
        let expected = workspace
        let expectedSnapshot = collectionSnapshot
        var query = [URLQueryItem(name: "slot", value: collection.rawValue), offsetItem(offset)]
        if let expected { query.append(URLQueryItem(name: "workspace_id", value: expected)) }
        if let expectedSnapshot { query.append(URLQueryItem(name: "snapshot", value: expectedSnapshot)) }
        collectionLoading = true
        collectionFailed = false
        updateCollectionStatus()
        read(queryPath("collection", query)) { [weak self] raw in
            DispatchQueue.main.async {
                guard let self, self.epoch == token, self.collectionLoading, self.collectionNext == offset else { return }
                self.collectionLoading = false
                guard let page = ThreadDeskPage(raw, workspace: expected, snapshot: expectedSnapshot, offset: offset),
                      let values = page.fields["items"] as? [Any] else {
                    self.collectionFailed = true
                    self.updateCollectionStatus()
                    return
                }
                if offset == 0 {
                    self.workspace = page.workspace
                    if let cached = self.remembered[collection], cached.0 == page.workspace {
                        self.restoreSelection = cached.1
                    } else if let remembered = self.preferences?.dictionary(forKey: self.selectionKey(collection)),
                       remembered["workspace"] as? String == page.workspace,
                       let id = safeThreadDeskID(remembered["thread"]) {
                        self.restoreSelection = ThreadDeskObjectID(kind: .thread, id: id)
                    }
                }
                var existing = Set(self.rows.map(\.key))
                self.rows += values.compactMap(ThreadDeskObject.init).filter {
                    $0.key.kind == .thread && existing.insert($0.key).inserted
                }
                self.collectionTotal = page.fields["total"] as? Int
                self.collectionNext = page.next
                self.collectionSnapshot = page.snapshot
                if let restore = self.restoreSelection, let entry = self.rows.first(where: { $0.key == restore }) {
                    self.restoreSelection = nil
                    self.display(entry)
                }
                self.filterRows()
                if !self.searchText.isEmpty || self.restoreSelection != nil { self.loadMoreCollection() }
            }
        }
    }

    private var searchText: String { search.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) }

    func controlTextDidChange(_ notification: Notification) {
        filterRows()
        if !searchText.isEmpty { loadMoreCollection() }
    }

    private func filterRows() {
        let needle = searchText
        matches = needle.isEmpty ? rows : rows.filter { $0.title.localizedStandardContains(needle) }
        restoringTableSelection = true
        threads.reloadData()
        if let target = selected?.key, let index = matches.firstIndex(where: { $0.key == target }) {
            threads.selectRowIndexes(IndexSet(integer: index), byExtendingSelection: false)
        } else {
            threads.deselectAll(nil)
        }
        restoringTableSelection = false
        updateCollectionStatus()
    }

    private func updateCollectionStatus() {
        threadTitle.stringValue = collection.map { "ThreadDesk · " + $0.rawValue } ?? "ThreadDesk"
        let status: String
        if collectionLoading {
            status = searchText.isEmpty ? workspaceText("Wird geladen …", "Loading…")
                : workspaceText("Suche in weiteren Einträgen …", "Searching remaining items…")
        } else if collectionFailed {
            status = workspaceText("ThreadDesk-Daten konnten nicht geladen werden.", "ThreadDesk data could not be loaded.")
        } else if collectionNext == nil && matches.isEmpty {
            status = searchText.isEmpty ? workspaceText("Keine markierten Threads oder Whiteboards.", "No marked threads or whiteboards.")
                : workspaceText("Keine Treffer.", "No matches.")
        } else if let total = collectionTotal, rows.count < total && searchText.isEmpty {
            status = workspaceText("\(rows.count) von \(total) geladen", "Loaded \(rows.count) of \(total)")
        } else {
            status = ""
        }
        collectionStatus.stringValue = status
        collectionStatus.isHidden = status.isEmpty
        collectionMore.title = collectionFailed ? workspaceText("Neu laden", "Reload") : workspaceText("Weitere laden", "Load more")
        collectionMore.toolTip = collectionMore.title
        collectionMore.isHidden = collectionNext == nil || collectionLoading
        refresh.isEnabled = collection != nil
    }

    func numberOfRows(in tableView: NSTableView) -> Int { matches.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row index: Int) -> NSView? {
        guard matches.indices.contains(index) else { return nil }
        let entry = matches[index]
        return cell(entry.title, detail: entry.typeTitle)
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        let row = threads.selectedRow
        guard !restoringTableSelection, matches.indices.contains(row) else { return }
        history = []
        let entry = matches[row]
        persistSelection(entry)
        display(entry)
    }

    private func display(_ entry: ThreadDeskObject?) {
        detailEpoch = UUID()
        selected = entry
        documentNext = entry?.key.kind == .thread ? 0 : nil
        documentLoading = false
        documentFailed = false
        documentHeading = nil
        documentBody = nil
        entries = []
        preview.string = ""
        branches = entry.map { ThreadDeskBranch(object: $0) }
        outline.reloadData()
        updateLinksStatus()
        updateDocumentStatus()
        if let root = branches { loadLinks(root, item: nil) }
        loadMoreDocument()
    }

    @objc private func loadMoreDocument() {
        guard let selected, selected.key.kind == .thread, let workspace, let offset = documentNext,
              !documentLoading else { return }
        let token = detailEpoch
        let query = [
            URLQueryItem(name: "id", value: selected.key.id), URLQueryItem(name: "workspace_id", value: workspace),
            URLQueryItem(name: "board", value: selected.board ? "true" : "false"), offsetItem(offset),
        ]
        documentLoading = true
        documentFailed = false
        updateDocumentStatus()
        read(queryPath("document", query)) { [weak self] raw in
            DispatchQueue.main.async {
                guard let self, self.detailEpoch == token, self.documentLoading, self.documentNext == offset else { return }
                self.documentLoading = false
                guard let page = ThreadDeskPage(raw, workspace: workspace, offset: offset),
                      let leading = page.fields["description"] as? String, let notes = page.fields["notes"] as? String,
                      let values = page.fields["entries"] as? [[String: Any]] else {
                    self.documentFailed = true
                    self.updateDocumentStatus()
                    return
                }
                if offset == 0 {
                    self.documentHeading = page.fields["title"] as? String
                    self.documentBody = [leading, notes].filter { !$0.isEmpty }.joined(separator: "\n\n")
                }
                self.entries += values.compactMap { $0["content"] as? String }
                self.documentNext = page.next
                let oldOrigin = self.previewScroll.contentView.bounds.origin
                self.preview.string = ([self.documentBody ?? ""] + self.entries).filter { !$0.isEmpty }.joined(separator: "\n\n")
                if offset > 0 { self.previewScroll.contentView.scroll(to: oldOrigin) }
                self.updateDocumentStatus()
            }
        }
    }

    private func updateDocumentStatus() {
        documentTitle.stringValue = documentHeading ?? selected?.title ?? workspaceText("Thread auswählen", "Select a thread")
        documentType.stringValue = selected?.typeTitle ?? ""
        documentType.isHidden = selected == nil
        back.isHidden = history.isEmpty
        if documentLoading {
            documentStatus.stringValue = workspaceText("Vorschau wird geladen …", "Loading preview…")
        } else if documentFailed {
            documentStatus.stringValue = workspaceText("Vorschau ist momentan nicht verfügbar.", "Preview is currently unavailable.")
        } else if selected?.key.kind == .thread, documentNext == nil, preview.string.isEmpty {
            documentStatus.stringValue = workspaceText("Keine lesbaren Inhalte.", "No readable content.")
        } else {
            documentStatus.stringValue = ""
        }
        documentStatus.isHidden = documentStatus.stringValue.isEmpty
        documentMore.title = documentFailed ? workspaceText("Erneut versuchen", "Try again")
            : workspaceText("Weitere Beiträge laden", "Load more entries")
        documentMore.toolTip = documentMore.title
        documentMore.isHidden = documentNext == nil || documentLoading
    }

    private func loadLinks(_ branch: ThreadDeskBranch, item: ThreadDeskLink?) {
        guard let workspace, !branch.loading else { return }
        if branch.failed {
            branch.rows = []
            branch.next = 0
            branch.snapshot = nil
        }
        guard let offset = branch.next else { return }
        let token = detailEpoch
        let expectedSnapshot = branch.snapshot
        var query = [
            URLQueryItem(name: "id", value: branch.object.key.id),
            URLQueryItem(name: "kind", value: branch.object.key.kind.rawValue),
            URLQueryItem(name: "workspace_id", value: workspace), offsetItem(offset),
        ]
        if let expectedSnapshot { query.append(URLQueryItem(name: "snapshot", value: expectedSnapshot)) }
        branch.loading = true
        branch.failed = false
        reloadLinks(item)
        read(queryPath("links", query)) { [weak self, weak branch, weak item] raw in
            DispatchQueue.main.async {
                guard let self, self.detailEpoch == token, let branch, branch.loading, branch.next == offset else { return }
                branch.loading = false
                guard let page = ThreadDeskPage(raw, workspace: workspace, snapshot: expectedSnapshot, offset: offset),
                      let values = page.fields["items"] as? [Any] else {
                    branch.failed = true
                    self.reloadLinks(item)
                    return
                }
                var existing = Set(branch.rows.map(\.identity))
                branch.rows += values.compactMap { ThreadDeskLink($0, ancestors: branch.ancestors) }
                    .filter { existing.insert($0.identity).inserted }
                branch.next = page.next
                branch.snapshot = page.snapshot
                self.reloadLinks(item)
            }
        }
    }

    private func reloadLinks(_ item: ThreadDeskLink?) {
        if let item { outline.reloadItem(item, reloadChildren: true) }
        else { outline.reloadData() }
        updateLinksStatus()
    }

    private func updateLinksStatus() {
        if let root = branches, root.rows.isEmpty {
            if root.loading { linksStatus.stringValue = workspaceText("Verknüpfungen werden geladen …", "Loading links…") }
            else if root.failed { linksStatus.stringValue = workspaceText("Verknüpfungen sind vorübergehend nicht verfügbar.", "Links are temporarily unavailable.") }
            else if root.next == nil { linksStatus.stringValue = workspaceText("Keine sichtbaren Verknüpfungen.", "No visible links.") }
            else { linksStatus.stringValue = "" }
        } else {
            linksStatus.stringValue = ""
        }
        linksStatus.isHidden = linksStatus.stringValue.isEmpty
        let item = outline.selectedRow >= 0 ? outline.item(atRow: outline.selectedRow) : nil
        if let more = item as? ThreadDeskMore, let branch = more.branch {
            openLink.title = pagingLabel(branch)
            openLink.isEnabled = !branch.loading
        } else {
            openLink.title = workspaceText("Auswahl anzeigen", "Show selection")
            openLink.isEnabled = item is ThreadDeskLink
        }
        openLink.toolTip = openLink.title
        openLink.isHidden = item == nil
    }

    private func pagingLabel(_ branch: ThreadDeskBranch) -> String {
        if branch.loading { return workspaceText("Wird geladen …", "Loading…") }
        if branch.failed { return workspaceText("Verknüpfungen neu laden", "Reload links") }
        return workspaceText("Weitere Verknüpfungen laden", "Load more links")
    }

    private func branch(for item: Any?) -> ThreadDeskBranch? {
        item == nil ? branches : (item as? ThreadDeskLink)?.children
    }

    func outlineView(_ outlineView: NSOutlineView, numberOfChildrenOfItem item: Any?) -> Int {
        guard let branch = branch(for: item) else { return 0 }
        return branch.rows.count + (branch.next == nil ? 0 : 1)
    }

    func outlineView(_ outlineView: NSOutlineView, child index: Int, ofItem item: Any?) -> Any {
        guard let branch = branch(for: item) else { return NSObject() }
        return branch.rows.indices.contains(index) ? branch.rows[index] : branch.more
    }

    func outlineView(_ outlineView: NSOutlineView, isItemExpandable item: Any) -> Bool {
        guard let branch = branch(for: item) else { return false }
        return !branch.rows.isEmpty || branch.next != nil
    }

    func outlineView(_ outlineView: NSOutlineView, viewFor tableColumn: NSTableColumn?, item: Any) -> NSView? {
        if let link = item as? ThreadDeskLink { return cell(link.object.title, detail: link.relationshipTitle) }
        if let action = item as? ThreadDeskMore, let branch = action.branch { return cell(pagingLabel(branch), detail: nil) }
        return nil
    }

    func outlineViewItemDidExpand(_ notification: Notification) {
        guard let item = notification.userInfo?["NSObject"] as? ThreadDeskLink,
              let branch = item.children, branch.next == 0 else { return }
        loadLinks(branch, item: item)
    }

    func outlineViewSelectionDidChange(_ notification: Notification) { updateLinksStatus() }

    @objc private func openSelectedLink() {
        guard outline.selectedRow >= 0 else { return }
        let item = outline.item(atRow: outline.selectedRow)
        if let more = item as? ThreadDeskMore, let branch = more.branch {
            loadLinks(branch, item: outline.parent(forItem: more) as? ThreadDeskLink)
        } else if let link = item as? ThreadDeskLink, let previous = selected, link.object.key != previous.key {
            history.append(previous)
            display(link.object)
            filterRows()
        }
    }

    @objc private func goBack() {
        guard let previous = history.popLast() else { return }
        display(previous)
        filterRows()
    }

    private func cell(_ title: String, detail: String?) -> NSView {
        let label = NSTextField(labelWithString: detail.map { title + " · " + $0 } ?? title)
        label.font = .systemFont(ofSize: 12)
        label.lineBreakMode = .byTruncatingTail
        label.toolTip = label.stringValue
        let view = NSTableCellView()
        view.textField = label
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 5),
            label.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -5),
            label.centerYAnchor.constraint(equalTo: view.centerYAnchor),
        ])
        return view
    }
}
