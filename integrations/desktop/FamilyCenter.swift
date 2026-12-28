// Middle column: workspace with the existing console, native status and inbox.
// Measurements as in Agent Authority: segmented control 25, metric cards 66, rows 29/34,
// padding 16. Each native page has exactly one scroll view, shown only when content overflows.
import AppKit
import WebKit

struct InboxItem: Equatable {
    let sender: String, recipient: String, kind: String, body: String, acknowledged: Bool
    static func parse(_ payload: Any?) -> [InboxItem]? {
        guard let rows = (payload as? [String: Any])?["messages"] as? [[String: Any]] else { return nil }
        return rows.reversed().map {
            InboxItem(sender: ($0["sender"] as? String) ?? "?", recipient: ($0["recipient"] as? String) ?? "?",
                      kind: ($0["kind"] as? String) ?? "", body: ($0["body"] as? String) ?? "",
                      acknowledged: !($0["acknowledged"] is NSNull) && $0["acknowledged"] != nil)
        }
    }
    static let sample: [InboxItem] = [
        InboxItem(sender: "codex", recipient: "claude", kind: "result", body: "Build finished, 3 checks green.", acknowledged: true),
        InboxItem(sender: "claude", recipient: "coordinator", kind: "question", body: "Which branch should the next slice use?", acknowledged: false),
    ]
}

enum FamilyServiceStatus: Equatable {
    case checking, unknown, ready, working, agentWorking, paused, maintenance, failed

    var presentation: (String, NSColor) {
        let key: String, color: NSColor
        switch self {
        case .checking: key = "status.loading"; color = Palette.muted
        case .unknown: key = "status.unknown"; color = Palette.muted
        case .ready: key = "status.running"; color = Palette.green
        case .agentWorking: key = "status.agentWorking"; color = Palette.green
        case .working: key = "status.working"; color = Palette.green
        case .paused: key = "status.inactive"; color = Palette.amber
        case .maintenance: key = "status.maintenance"; color = Palette.amber
        case .failed: key = "status.failed"; color = Palette.risk
        }
        return (key, color)
    }

    static func pendingCount(_ status: [String: Any]?) -> Int? {
        status?["pending_count"] as? Int ?? (status?["pending"] as? [[String: Any]])?.count
    }

    init(snapshot: [String: Any]?) {
        guard let snapshot, let bridge = snapshot["bridge"] as? [String: Any] else { self = .unknown; return }
        if snapshot["maintenance"] as? Bool == true { self = .maintenance; return }
        if bridge["error"] != nil { self = .failed; return }
        guard let active = bridge["dispatcher_active"] as? Bool else { self = .unknown; return }
        if !active { self = .paused; return }
        let busy = snapshot["busy"] as? [String: Int] ?? [:]
        if busy["agent_running", default: 0] > 0 { self = .agentWorking; return }
        self = ["tasks", "message_jobs", "team_work"].contains { busy[$0, default: 0] > 0 } ? .working : .ready
    }
}

struct OverviewState: Equatable {
    var bridge: FamilyServiceStatus = .checking
    var pending: ConsoleRead<Int> = .loading
    var coordinator: ConsoleRead<String> = .loading
    var agents: ConsoleRead<[AgentInfo]> = .loading
    /// Agent CLI sessions observed in terminals, not configured profiles or services.
    var sessions: ConsoleRead<Int> = .loading
    var inbox: ConsoleRead<[InboxItem]> = .loading
}

enum ConsolePageState: Equatable { case loading, ready, unavailable, destinationUnavailable }

/// A titled value tile (Agent Authority metric card).
final class MetricCard: SurfaceView {
    let title = NSTextField(labelWithString: ""), value = NSTextField(labelWithString: "")
    let actionButton = NSButton(frame: .zero)
    override init(frame: NSRect) {
        super.init(frame: frame); color = Palette.raised; rounded = 0
        title.font = .systemFont(ofSize: 11); title.textColor = Palette.muted
        value.font = .systemFont(ofSize: 18, weight: .semibold); value.textColor = Palette.accent
        for f in [title, value] { f.lineBreakMode = .byTruncatingTail; addSubview(f) }
        actionButton.bezelStyle = .rounded
        actionButton.controlSize = .small
        addSubview(actionButton)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func layout() {
        super.layout()
        title.frame = NSRect(x: 12, y: 8, width: max(0, bounds.width - 24), height: 15)
        value.frame = NSRect(x: 12, y: 28, width: max(0, bounds.width - 24), height: 26)
        actionButton.frame = NSRect(x: 10, y: 55, width: min(max(0, bounds.width - 20), actionButton.fittingSize.width + 16), height: FamilyLayout.buttonHeight)
    }
}

/// A flipped list with one scroll view; rows wrap at the current width, optionally led by a status dot.
final class ListPage: LayoutView {
    let scroll = NSScrollView(), document = SurfaceView(frame: .zero)
    private var lines: [NSTextField] = [], dots: [SurfaceView?] = []
    private var dotted = false
    private var noticeOnly = false
    override init(frame: NSRect) {
        super.init(frame: frame); color = Palette.surface
        scroll.drawsBackground = false; scroll.hasVerticalScroller = true; scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay; scroll.documentView = document; document.color = Palette.surface
        addSubview(scroll)
    }
    required init?(coder: NSCoder) { fatalError() }
    func setLines(_ items: [(String, NSColor)], dots colors: [NSColor?] = [], noticeOnly: Bool = false) {
        self.noticeOnly = noticeOnly
        lines.forEach { $0.removeFromSuperview() }
        dots.forEach { $0?.removeFromSuperview() }
        lines = items.map { text, color in
            let f = NSTextField(labelWithString: text)
            f.alignment = noticeOnly ? .center : .natural
            f.font = .systemFont(ofSize: noticeOnly ? 13 : 12); f.textColor = color; f.lineBreakMode = .byWordWrapping
            f.cell?.wraps = true
            f.cell?.usesSingleLineMode = false
            f.maximumNumberOfLines = 0
            f.isSelectable = true
            document.addSubview(f); return f
        }
        dotted = !colors.isEmpty
        dots = items.indices.map { i in
            guard i < colors.count, let color = colors[i] else { return nil }
            let d = SurfaceView(frame: .zero); d.color = color; d.rounded = 3.5
            document.addSubview(d); return d
        }
        needsLayout = true
    }
    func place(in rect: NSRect) {
        scroll.frame = rect
        let width = scroll.contentSize.width
        let inset: CGFloat = dotted ? 17 : 0
        let textWidth = max(1, width - inset - 10)
        var y: CGFloat = 0
        for (i, f) in lines.enumerated() {
            let size = NSSize(width: textWidth, height: .greatestFiniteMagnitude)
            let height = max(18, ceil(f.cell?.cellSize(forBounds: NSRect(origin: .zero, size: size)).height ?? 18))
            dots[i]?.frame = NSRect(x: 0, y: y + 11, width: 7, height: 7)
            let top = noticeOnly ? max(0, floor((rect.height - height) / 2)) : y + 6
            f.frame = NSRect(x: noticeOnly ? (width - textWidth) / 2 : inset, y: top, width: textWidth, height: height)
            y += max(FamilyLayout.rowPitch, height + 12)
        }
        document.frame = NSRect(x: 0, y: 0, width: width, height: max(y, rect.height))
    }
}

final class CenterViewController: NSViewController {
    enum Page: Int { case workspace, status, inbox }
    let webView: WKWebView
    var api: ConsoleAPI?
    private let heading = NSTextField(labelWithString: "")
    private let tabs = FamilyActionSegments()
    let toolsMenu = NSPopUpButton(frame: .zero, pullsDown: true)
    private let inboxPicker = NSPopUpButton(frame: .zero, pullsDown: false)
    private var previewTeam: String?
    private var workspaceTeamID: UUID?
    private var unlinked: Bool { hasSelectedWorkspaceTeam && selectedBridgeTeam == nil }
    private var refreshButton: NSButton!
    private var doctorButton: NSButton!, protocolButton: NSButton!
    private var webRetry: NSButton!
    private var cards: [MetricCard] = []
    private let agentList = ListPage(frame: .zero), inboxList = ListPage(frame: .zero)
    private let workspaceSurface = FamilyMainFrame(frame: .zero)
    private var terminalSurface: NSView?
    private let webHost = SurfaceView(frame: .zero)
    private lazy var webFallback = FamilyMainNotice(message: "", actions: [webRetry])
    private(set) var consoleState: ConsolePageState = .loading
    var serviceState: FamilyServiceStatus { state.bridge }
    var onStatusChanged: (() -> Void)?
    private var state = OverviewState()
    private(set) var page: Page = .workspace
    private var timer: Timer?
    private var refreshID: UUID?
    var onAgents: ((ConsoleRead<[AgentInfo]>) -> Void)?
    var onBridge: ((FamilyServiceStatus) -> Void)?
    var onDestination: ((ConsoleDestination) -> Void)?
    var onProtocol: (() -> Void)?
    var onConsoleRetry: (() -> Void)?

    init(webView: WKWebView) { self.webView = webView; super.init(nibName: nil, bundle: nil) }
    required init?(coder: NSCoder) { fatalError() }

    override func loadView() {
        let root = workspaceSurface
        let mount = NSView()
        view = mount
        root.frame = mount.bounds
        root.autoresizingMask = [.width, .height]
        mount.addSubview(root)
        tabs.trackingMode = .selectOne
        tabs.segmentCount = 3; tabs.controlSize = .small; tabs.segmentStyle = .rounded
        tabs.target = self; tabs.action = #selector(tabChanged)
        tabs.selectedSegment = 0
        toolsMenu.controlSize = .small
        toolsMenu.target = self; toolsMenu.action = #selector(toolChanged)
        refreshButton = compactButton(L("center.refresh"), target: self, action: #selector(refreshPressed), symbol: "arrow.clockwise")
        doctorButton = compactButton(L("workspace.doctor"), target: self, action: #selector(doctorPressed), symbol: "stethoscope")
        protocolButton = compactButton(L("workspace.protocol"), target: self, action: #selector(protocolPressed), symbol: "list.bullet.rectangle")
        root.addSubview(doctorButton)
        root.addSubview(protocolButton)
        for index in 0..<3 {
            let card = MetricCard(frame: .zero)
            card.actionButton.tag = index
            card.actionButton.target = self
            card.actionButton.action = #selector(openCard(_:))
            cards.append(card)
            root.addSubview(card)
        }
        webHost.color = Palette.surface
        webView.translatesAutoresizingMaskIntoConstraints = true
        webView.autoresizingMask = [.width, .height]
        webHost.addSubview(webView)
        webRetry = compactButton(L("center.retryConsole"), target: self, action: #selector(retryConsole), symbol: "arrow.clockwise")
        inboxPicker.target = self
        inboxPicker.action = #selector(pickInbox)
        for v in [heading, tabs, toolsMenu, refreshButton, inboxPicker, agentList, inboxList, webHost, webFallback] as [NSView] { root.addSubview(v) }
        localize()
        root.arrange = { [weak self] r in self?.arrange(r) }
        show(.workspace)
    }

    func showTerminal(_ terminal: NSView) {
        if terminal.superview !== view {
            terminal.frame = view.bounds
            terminal.autoresizingMask = [.width, .height]
            view.addSubview(terminal, positioned: .above, relativeTo: nil)
        }
        terminalSurface = terminal
        workspaceSurface.isHidden = true
        terminal.isHidden = false
    }

    var terminalVisible: Bool { terminalSurface.map { !$0.isHidden } ?? false }

    @discardableResult
    func returnFromTerminal() -> Bool {
        guard let terminalSurface, !terminalSurface.isHidden else { return false }
        terminalSurface.isHidden = true
        workspaceSurface.isHidden = false
        return true
    }

    func discardTerminal() {
        returnFromTerminal()
        terminalSurface?.removeFromSuperview()
        terminalSurface = nil
    }

    // Standalone center views keep their local controls. A Family window
    // moves the same instances and their targets into the full-width row.
    lazy var windowActions: NSStackView = {
        _ = view
        let group = NSStackView(views: [tabs, refreshButton, toolsMenu])
        group.orientation = .horizontal
        group.alignment = .centerY
        group.spacing = 6
        tabs.segmentDistribution = .fillEqually
        tabs.selectedSegmentBezelColor = Palette.brand
        NSLayoutConstraint.activate([
            tabs.widthAnchor.constraint(equalToConstant: 360),
            tabs.heightAnchor.constraint(equalToConstant: FamilyLayout.fieldHeight),
            toolsMenu.widthAnchor.constraint(equalToConstant: 160),
            refreshButton.widthAnchor.constraint(equalToConstant: 124),
            refreshButton.heightAnchor.constraint(equalToConstant: FamilyLayout.fieldHeight)
        ])
        workspaceSurface.needsLayout = true
        return group
    }()

    private func arrange(_ r: NSRect) {
        let pad = FamilyMainFrame.horizontal, w = max(0, r.width - 2 * pad)
        var top: CGFloat = page == .workspace ? 0 : FamilyMainFrame.vertical
        if tabs.superview === workspaceSurface {
            tabs.frame = NSRect(x: pad, y: 12, width: min(360, w), height: FamilyLayout.fieldHeight)
            let compact = w < 650
            let toolsY: CGFloat = compact ? 16 + FamilyLayout.fieldHeight : 11
            let toolsWidth: CGFloat = 160
            toolsMenu.frame = NSRect(x: r.width - pad - toolsWidth, y: toolsY, width: toolsWidth, height: FamilyLayout.buttonHeight)
            refreshButton.frame = NSRect(x: toolsMenu.frame.minX - 132, y: toolsY, width: 124, height: FamilyLayout.buttonHeight)
            top = toolsY + FamilyLayout.buttonHeight + 12
        }
        if page == .workspace {
            webHost.frame = NSRect(x: 0, y: top, width: r.width, height: max(0, r.height - top))
            webView.frame = webHost.bounds
            webFallback.frame = webHost.frame
            return
        }
        heading.frame = NSRect(x: pad, y: top, width: w, height: 22)
        top += 30
        if page == .status {
            let h = FamilyLayout.buttonHeight
            doctorButton.frame = NSRect(x: pad, y: top, width: doctorButton.fittingSize.width, height: h)
            protocolButton.frame = NSRect(x: doctorButton.frame.maxX + 8, y: top,
                                          width: protocolButton.fittingSize.width, height: h)
            top += h + 10
        }
        let gap: CGFloat = 10, cw = (w - 2 * gap) / 3
        let cardHeight: CGFloat = 90
        for (i, c) in cards.enumerated() {
            c.frame = NSRect(x: pad + CGFloat(i) * (cw + gap), y: top, width: cw, height: cardHeight)
        }
        let listTop = top + cardHeight + 10
        let bottom = FamilyMainFrame.vertical
        let list = NSRect(x: pad, y: 0, width: w, height: max(0, r.height - listTop - bottom))
        agentList.frame = NSRect(x: 0, y: listTop, width: r.width, height: list.height + bottom)
        agentList.place(in: NSRect(x: pad, y: 0, width: w, height: list.height))
        inboxPicker.frame = NSRect(x: pad, y: top, width: w, height: FamilyLayout.buttonHeight)
        let inboxTop = top + (unlinked ? FamilyLayout.buttonHeight + gap : 0)
        inboxList.frame = NSRect(x: 0, y: inboxTop, width: r.width, height: max(0, r.height - inboxTop - bottom))
        inboxList.place(in: NSRect(x: pad, y: 0, width: w, height: inboxList.frame.height))
    }

    func show(_ p: Page) {
        page = p; tabs.selectedSegment = p.rawValue
        let native = p == .status
        doctorButton.isHidden = !native
        protocolButton.isHidden = !native
        cards.forEach { $0.isHidden = !native }
        heading.isHidden = p == .workspace
        updateHeading()
        agentList.isHidden = !native
        inboxList.isHidden = p != .inbox
        inboxPicker.isHidden = p != .inbox || !unlinked
        refreshButton.isHidden = p == .workspace
        renderConsole()
        workspaceSurface.needsLayout = true
    }
    @objc private func tabChanged() {
        let destination = Page(rawValue: tabs.selectedSegment) ?? .workspace
        show(destination)
        // The Workspace tab always leads back to the overview, from every tool view.
        if destination == .workspace { onDestination?(.overview) }
        else {
            showWorkspaceDestination(nil)
            refresh()
        }
    }
    @objc private func doctorPressed() { onDestination?(.doctor) }
    @objc private func protocolPressed() { onProtocol?() }
    func showStatus() {
        show(.status)
        showWorkspaceDestination(nil)
        refresh()
    }
    @objc private func toolChanged() {
        let index = toolsMenu.indexOfSelectedItem - 1
        if ConsoleDestination.tools.indices.contains(index) { onDestination?(ConsoleDestination.tools[index]) }
        else if index == ConsoleDestination.tools.count { onProtocol?() }
        toolsMenu.selectItem(at: 0)
    }
    func showWorkspaceDestination(_ destination: ConsoleDestination?) {
        let title = destination.flatMap {
            $0 != .overview && ConsoleDestination.tools.contains($0) ? $0.label : nil
        } ?? L("workspace.tools")
        // Diagnostics belong to Status; its segment leads back there.
        if destination == .doctor { tabs.selectedSegment = Page.status.rawValue }
        toolsMenu.item(at: 0)?.title = title
        toolsMenu.synchronizeTitleAndSelectedItem()
        toolsMenu.setAccessibilityLabel(L("workspace.tools"))
        toolsMenu.setAccessibilityValue(title)
    }
    @objc private func refreshPressed() {
        if consoleState == .unavailable || !KiraBridgeApp.isConsoleURL(webView.url) {
            onConsoleRetry?()
        } else {
            refresh()
        }
    }
    @objc private func retryConsole() { onConsoleRetry?() }
    @objc private func openCard(_ sender: NSButton) {
        let destinations: [ConsoleDestination] = [.team, .terminals, .permissions]
        guard destinations.indices.contains(sender.tag) else { return }
        onDestination?(destinations[sender.tag])
    }

    func localize() {
        guard isViewLoaded else { return }
        tabs.setLabel(L("center.workspace"), forSegment: Page.workspace.rawValue)
        tabs.setLabel(L("center.status"), forSegment: Page.status.rawValue)
        inboxPicker.setAccessibilityLabel(L("center.chooseInbox"))
        inboxPicker.itemArray.first?.title = L("center.chooseInbox")
        tabs.setLabel(L("center.inbox"), forSegment: Page.inbox.rawValue)
        toolsMenu.removeAllItems()
        toolsMenu.addItems(withTitles: [L("workspace.tools")] + ConsoleDestination.tools.map(\.label)
                           + [L("workspace.protocol")])
        showWorkspaceDestination(nil)
        refreshButton.title = L("center.refresh")
        doctorButton.title = L("workspace.doctor")
        protocolButton.title = L("workspace.protocol")
        refreshButton.toolTip = refreshButton.title
        webRetry.title = L("center.retryConsole")
        webRetry.toolTip = webRetry.title
        render()
        renderConsole()
    }

    func apply(_ s: OverviewState) {
        guard state != s else { return }
        let agentChange = s.agents != state.agents
        let bridgeChange = s.bridge != state.bridge
        state = s
        if agentChange { onAgents?(s.agents) }
        if bridgeChange {
            onBridge?(s.bridge)
            onStatusChanged?()
        }
        render()
    }

    func setConsoleState(_ state: ConsolePageState, newPage: Bool = false) {
        consoleState = state
        onStatusChanged?()
        if newPage {
            refreshID = nil
            if state == .unavailable {
                apply(OverviewState(bridge: .unknown, pending: self.state.pending.read(nil), coordinator: self.state.coordinator.read(nil),
                                    agents: self.state.agents.readAgents(nil), sessions: self.state.sessions.read(nil),
                                    inbox: self.state.inbox.read(nil)))
            }
            refreshButton.isEnabled = true
        }
        renderConsole()
        render()
    }

    private func renderConsole() {
        guard isViewLoaded else { return }
        webHost.isHidden = page != .workspace || consoleState != .ready
        webFallback.isHidden = page != .workspace || consoleState == .ready
        let message: String
        switch consoleState {
        case .loading: message = L("center.consoleLoading")
        case .ready: return
        case .unavailable: message = L("center.consoleUnavailable")
        case .destinationUnavailable: message = L("center.destinationUnavailable")
        }
        let failed = consoleState != .loading
        webFallback.update(message: message, failed: failed, allowsRetry: failed)
    }

    private func metric<Value>(_ read: ConsoleRead<Value>, format: (Value) -> String) -> String {
        switch read {
        case .loading: return workspaceText("Wird geladen …", "Loading …")
        case .unavailable: return L("center.metricUnavailable")
        case .available(let value): return format(value)
        }
    }

    private func coordinatorName(_ id: String) -> String {
        if id.isEmpty { return L("center.noCoordinator") }
        return state.agents.value?.first { $0.id == id }?.name ?? displayPrincipal(id)
    }

    private func list<Value>(_ read: ConsoleRead<[Value]>, empty: String,
                             row: (Value) -> (String, NSColor), dot: ((Value) -> NSColor)? = nil,
                             in view: ListPage) {
        let values = read.value ?? []
        let notice = read.notice ?? (values.isEmpty ? L(empty) : nil)
        let noticeColor: NSColor
        if case .unavailable = read { noticeColor = Palette.risk } else { noticeColor = Palette.muted }
        let status: [(String, NSColor)] = notice.map { [($0, noticeColor)] } ?? []
        let dots: [NSColor?] = dot.map { color in status.map { _ in nil } + values.map { color($0) } } ?? []
        view.setLines(status + values.map(row), dots: dots, noticeOnly: values.isEmpty)
    }

    private func updateHeading() {
        heading.stringValue = page == .status ? L(state.bridge.presentation.0) :
            workspaceText("Postfach · Die letzten 30 Teamnachrichten", "Inbox · Latest 30 team messages")
    }

    private func render() {
        updateHeading()
        guard isViewLoaded else { return }
        let cardData: [(String, String, String, String?)] = [
            ("center.coordinator", unlinked ? L("center.unlinked") : metric(state.coordinator, format: coordinatorName), "center.openTeam", state.coordinator.notice),
            ("center.agents", metric(state.sessions) { String($0) }, "center.openSessions", state.sessions.notice),
            ("center.pending", metric(state.pending) { String($0) }, "center.openApprovals", state.pending.notice),
        ]
        for (card, data) in zip(cards, cardData) {
            card.title.stringValue = L(data.0)
            card.value.stringValue = data.1
            card.value.toolTip = data.3
            card.actionButton.title = L(data.2)
            card.actionButton.toolTip = card.actionButton.title
        }
        list(state.agents, empty: "center.noAgents", row: {
            ($0.name + "  ·  " + $0.stateText, $0.retired ? Palette.muted : FamilyIdentityColor.color("agent", $0.id))
        }, dot: { $0.dotColor }, in: agentList)
        if unlinked && previewTeam == nil {
            let notice: String
            if consoleState == .unavailable { notice = "center.consoleUnavailable" }
            else if consoleState == .loading || inboxCatalog == .loading { notice = "center.loading" }
            else if inboxCatalog == .unavailable { notice = "center.inboxCatalogUnavailable" }
            else if inboxPicker.numberOfItems <= 1 { notice = "center.noInboxes" }
            else { notice = "center.unlinkedHint" }
            inboxPicker.isEnabled = notice == "center.unlinkedHint"
            let failed = notice == "center.consoleUnavailable" || notice == "center.inboxCatalogUnavailable"
            inboxList.setLines([(L(notice), failed ? Palette.risk : Palette.muted)], noticeOnly: true)
            workspaceSurface.needsLayout = true
            return
        }
        list(state.inbox, empty: "center.noMessages", row: {
            (displayPrincipal($0.sender) + " → " + displayPrincipal($0.recipient) + "  ·  " +
             ($0.acknowledged ? workspaceText("Bestätigt", "Acknowledged") : workspaceText("Offen", "Pending")) + "\n" + $0.body,
             $0.acknowledged ? Palette.muted : Palette.accent)
        }, in: inboxList)
        workspaceSurface.needsLayout = true
    }

    func startPolling(sample: DesktopSnapshotScenario?) {
        _ = view
        if let sample {
            if sample != .workspace { show(.status) }
            switch sample {
            case .overview:
                apply(OverviewState(bridge: .working, pending: .available(1), coordinator: .available("claude"),
                                    agents: .available(AgentInfo.sample), sessions: .available(2),
                                    inbox: .available(InboxItem.sample)))
            case .empty:
                apply(OverviewState(pending: .available(0), coordinator: .available(""),
                                    agents: .available([]), sessions: .available(0), inbox: .available([])))
            case .unavailable: setConsoleState(.unavailable, newPage: true)
            case .loading, .workspace: break
            }
            return
        }
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.refresh() }
    }
    deinit { timer?.invalidate() }

    @objc private func pickInbox() {
        guard unlinked, page == .inbox else { return }
        previewTeam = inboxPicker.selectedItem?.representedObject as? String
        refreshID = nil
        inboxTeam = ""
        var next = state
        next.inbox = .loading
        apply(next)
        render()
        refresh()
    }

    private enum InboxCatalog { case loading, available, unavailable }
    private var inboxCatalog: InboxCatalog = .loading

    private func updateInboxChoices(_ teams: [[String: Any]]) {
        inboxCatalog = .available
        let ids = teams.compactMap { $0["id"] as? String }.filter { !$0.isEmpty }
        if let id = previewTeam, !ids.contains(id) { previewTeam = nil }
        if inboxPicker.numberOfItems == 0 || inboxPicker.itemArray.compactMap({ $0.representedObject as? String }) != ids {
            inboxPicker.removeAllItems()
            inboxPicker.addItem(withTitle: L("center.chooseInbox"))
            for id in ids {
                let item = NSMenuItem(title: id, action: nil, keyEquivalent: "")
                item.representedObject = id
                inboxPicker.menu?.addItem(item)
            }
        }
        inboxPicker.selectItem(at: previewTeam.flatMap { ids.firstIndex(of: $0) }.map { $0 + 1 } ?? 0)
        inboxPicker.isEnabled = !ids.isEmpty
        render()
    }

    private var inboxTeam = ""
    private var selectedBridgeTeam: String?
    private var hasSelectedWorkspaceTeam = false

    @discardableResult
    func setWorkspaceTeam(_ team: KirOSTeam?) -> Bool {
        let link = team?.bridgeTeamID
        let selected = team != nil
        guard link != selectedBridgeTeam || team?.id != workspaceTeamID else { return false }
        inboxCatalog = .loading
        workspaceTeamID = team?.id
        previewTeam = nil
        inboxPicker.removeAllItems()
        inboxPicker.addItem(withTitle: L("center.chooseInbox"))
        inboxPicker.isEnabled = false
        inboxPicker.isHidden = page != .inbox || !selected || link != nil
        selectedBridgeTeam = link
        hasSelectedWorkspaceTeam = selected
        inboxTeam = ""
        refreshID = nil
        var next = state
        next.coordinator = selected && link == nil ? .unavailable(nil) : .loading
        next.inbox = .loading
        apply(next)
        render()
        refresh()
        return true
    }

    func refresh() {
        guard let api, refreshID == nil, !webView.isLoading, KiraBridgeApp.isConsoleURL(webView.url) else { return }
        let id = UUID()
        refreshID = id
        refreshButton.isEnabled = false
        let requests = DispatchGroup()

        requests.enter()
        api.get("/api/control/status?view=header") { [weak self] status in
            DispatchQueue.main.async {
                defer { requests.leave() }
                guard let self, self.refreshID == id else { return }
                var next = self.state
                let status = status as? [String: Any]
                next.bridge = FamilyServiceStatus(snapshot: status)
                next.pending = next.pending.read(FamilyServiceStatus.pendingCount(status))
                self.apply(next)
            }
        }
        requests.enter()
        api.get("/api/cli") { [weak self] payload in
            DispatchQueue.main.async {
                defer { requests.leave() }
                guard let self, self.refreshID == id else { return }
                var next = self.state
                next.agents = next.agents.readAgents(AgentInfo.parse(payload))
                self.apply(next)
            }
        }
        if page == .status {
            requests.enter()
            api.get("/api/control/workers") { [weak self] payload in
                DispatchQueue.main.async {
                    defer { requests.leave() }
                    guard let self, self.refreshID == id else { return }
                    var next = self.state
                    let data = payload as? [String: Any]
                    // A partial inventory proves no count.
                    let workers = data?["complete"] as? Bool == true ? data?["workers"] as? [[String: Any]] : nil
                    next.sessions = next.sessions.read(workers?.count)
                    self.apply(next)
                }
            }
        }
        // Bridge and CLI state feed the persistent header and sidebar.
        // Team and inbox data belong only to their visible native pages.
        let requestedPage = page
        if requestedPage != .workspace {
            requests.enter()
            api.get("/api/team") { [weak self] payload in
                DispatchQueue.main.async {
                    guard let self, self.refreshID == id else { return requests.leave() }
                    var next = self.state
                    guard let teams = (payload as? [String: Any])?["teams"] as? [[String: Any]] else {
                        if self.unlinked && self.page == .inbox {
                            self.inboxCatalog = .unavailable
                            self.inboxPicker.isEnabled = false
                            self.render()
                        }
                        next.coordinator = next.coordinator.read(nil)
                        next.inbox = next.inbox.read(nil)
                        self.apply(next)
                        return requests.leave()
                    }
                    if self.unlinked && self.page == .inbox { self.updateInboxChoices(teams) }
                    let lookupID = self.selectedBridgeTeam ?? (self.page == .inbox ? self.previewTeam : nil)
                    let team = self.hasSelectedWorkspaceTeam
                        ? lookupID.flatMap { id in teams.first { $0["id"] as? String == id } }
                        : teams.first { $0["id"] as? String == "kirabridge-team" } ?? teams.first
                    let emptyDefault = !self.hasSelectedWorkspaceTeam && teams.isEmpty
                    if team == nil && !emptyDefault {
                        next.coordinator = .unavailable(nil)
                    } else {
                        next.coordinator = next.coordinator.read(team?["coordinator"] as? String ?? (emptyDefault ? "" : nil))
                    }
                    guard let teamID = team?["id"] as? String, !teamID.isEmpty,
                          let pathID = teamID.addingPercentEncoding(withAllowedCharacters: .alphanumerics
                            .union(CharacterSet(charactersIn: "-._~"))) else {
                        self.inboxTeam = ""
                        next.inbox = emptyDefault ? .available([]) : .unavailable(nil)
                        self.apply(next)
                        return requests.leave()
                    }
                    if teamID != self.inboxTeam {
                        self.inboxTeam = teamID
                        next.inbox = .loading
                    }
                    self.apply(next)
                    guard self.page == .inbox else { return requests.leave() }
                    // Re-read the newest page so changes to acknowledged state appear on each poll.
                    api.get("/api/team/" + pathID + "/messages?latest=1&limit=30") { [weak self] payload in
                        DispatchQueue.main.async {
                            defer { requests.leave() }
                            guard let self, self.refreshID == id else { return }
                            var next = self.state
                            next.inbox = next.inbox.read(InboxItem.parse(payload))
                            self.apply(next)
                        }
                    }
                }
            }
        }
        requests.notify(queue: .main) { [weak self] in
            guard let self, self.refreshID == id else { return }
            self.refreshID = nil
            self.refreshButton.isEnabled = true
            if self.page != requestedPage && self.page != .workspace { self.refresh() }
        }
    }
}
