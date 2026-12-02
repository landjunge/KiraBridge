// Left column: native agent list (Agent Authority measurements: row 29, pitch 34).
// Rows come from /api/cli, which lists every configured agent. One scroll view, only
// when the rows do not fit; bottom buttons stay pinned.
import AppKit

/// One agent row: keyboard-focusable (Up/Down/Home/End move, Return/Space select) with a
/// visible selection bar and a focus ring.
final class AgentRowView: SurfaceView {
    var onKey: ((Int) -> Void)?
    var onChoose: (() -> Void)?
    var isSelected = false { didSet { needsDisplay = true } }
    override var acceptsFirstResponder: Bool { true }
    override func becomeFirstResponder() -> Bool {
        let ok = super.becomeFirstResponder()
        if ok { needsDisplay = true; scrollToVisible(bounds) }
        return ok
    }
    override func resignFirstResponder() -> Bool { let ok = super.resignFirstResponder(); needsDisplay = true; return ok }
    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 125: onKey?(1)
        case 126: onKey?(-1)
        case 119: onKey?(Int.max)
        case 115: onKey?(Int.min)
        case 36, 49, 76: onChoose?()
        default: super.keyDown(with: event)
        }
    }
    override func accessibilityPerformPress() -> Bool {
        guard let onChoose else { return false }
        window?.makeFirstResponder(self)
        onChoose()
        return true
    }
    override func draw(_ dirtyRect: NSRect) {
        (isSelected ? Palette.raised : Palette.surface).setFill()
        bounds.fill()
        if isSelected { Palette.brand.setFill(); NSRect(x: 0, y: 0, width: 3, height: bounds.height).fill() }
        if window?.firstResponder === self {
            NSColor.keyboardFocusIndicatorColor.setStroke()
            let p = NSBezierPath(rect: bounds.insetBy(dx: 1, dy: 1)); p.lineWidth = 2; p.stroke()
        }
    }
}

private final class KirOSTeamSidebar: LayoutView {
    private let heading = label("kiros.teamContext", size: 18, weight: .semibold)
    private let name = wrapping("")
    private let scroll = NSScrollView()
    private let members = NSTextView()
    private var edit: NSButton!
    private var team: KirOSTeam?
    var onEdit: (() -> Void)?

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.surface
        name.font = .systemFont(ofSize: 13, weight: .semibold)
        name.textColor = Palette.accent
        members.font = .systemFont(ofSize: 12)
        members.textColor = Palette.accent
        members.drawsBackground = false
        members.isEditable = false
        members.isRichText = false
        members.textContainerInset = NSSize(width: 0, height: 2)
        members.textContainer?.lineFragmentPadding = 0
        members.textContainer?.widthTracksTextView = true
        members.isHorizontallyResizable = false
        members.isVerticallyResizable = true
        members.autoresizingMask = [.width]
        scroll.documentView = members
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        edit = compactButton(L("kiros.teamEdit"), target: self, action: #selector(editPressed),
                             symbol: "square.and.pencil")
        for element in [heading, name, scroll, edit!] as [NSView] { addSubview(element) }
        arrange = { [weak self] rect in self?.place(rect) }
    }
    required init?(coder: NSCoder) { fatalError() }

    func show(_ team: KirOSTeam?) {
        guard self.team != team || name.stringValue.isEmpty else { return }
        self.team = team
        localize()
    }

    func localize() {
        heading.stringValue = L("kiros.teamContext")
        name.stringValue = team?.name ?? L("kiros.teamNone")
        edit.title = L("kiros.teamEdit")
        edit.setAccessibilityLabel(edit.title)
        edit.isHidden = team == nil
        var rows: [String] = []
        if let thread = team?.threadID { rows.append(L("kiros.teamThread") + "\n" + thread) }
        if let linked = team?.bridgeTeamID { rows.append(L("kiros.teamLinked") + "\n" + linked) }
        for member in team?.members ?? [] {
            let role = L("inspector.role." + member.role.rawValue)
            let cli = member.cli.rawValue
            let title = member.name.isEmpty ? cli : member.name + " · " + cli
            var details = role
            if let model = member.model { details += " · " + model }
            rows.append(title + "\n" + details)
        }
        let text = rows.joined(separator: "\n\n")
        if members.string != text { members.string = text }
        needsLayout = true
    }

    private func place(_ rect: NSRect) {
        let width = max(0, rect.width - 28)
        heading.frame = NSRect(x: 14, y: 14, width: width, height: 24)
        let nameHeight = max(20, name.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: width, height: 80)).height ?? 20)
        name.frame = NSRect(x: 14, y: 45, width: width, height: nameHeight)
        edit.frame = NSRect(x: 14, y: max(45 + nameHeight, rect.height - 42), width: width, height: 28)
        let top = name.frame.maxY + 10
        scroll.frame = NSRect(x: 14, y: top, width: width, height: max(0, edit.frame.minY - 8 - top))
        members.minSize = NSSize(width: 0, height: scroll.contentSize.height)
        members.frame.size.width = scroll.contentSize.width
    }

    @objc private func editPressed() { onEdit?() }
}

final class AgentSidebarViewController: NSViewController {
    private(set) var agents: [AgentInfo] = []
    var onSettings: (() -> Void)?
    var onSystemHost: (() -> Void)?
    var onSelect: ((AgentInfo, Bool) -> Void)?
    private var heading: NSTextField!
    private let agentSurface = LayoutView()
    private let teamSidebar = KirOSTeamSidebar(frame: .zero)
    var onEditKirOSTeam: (() -> Void)? {
        didSet { teamSidebar.onEdit = onEditKirOSTeam }
    }
    private let notice = wrapping("")
    private let scroll = NSScrollView()
    private let document = SurfaceView(frame: .zero)
    private var rows: [AgentRowView] = [], names: [NSTextField] = []
    private var hostButton: NSButton!, settingsButton: NSButton!
    private var status: ConsoleRead<[AgentInfo]> = .loading
    private(set) var selectedID: String?

    override func loadView() {
        let mount = NSView()
        view = mount
        let root = agentSurface
        root.color = Palette.surface
        for surface in [root, teamSidebar] {
            surface.frame = mount.bounds
            surface.autoresizingMask = [.width, .height]
            mount.addSubview(surface)
        }
        teamSidebar.isHidden = true
        heading = label("family.processes", size: 18, weight: .semibold)
        scroll.drawsBackground = false; scroll.hasVerticalScroller = true; scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay; scroll.documentView = document
        document.color = Palette.surface
        hostButton = navigationButton(L("toolbar.permissions"), symbol: "desktopcomputer", action: #selector(hostPressed))
        settingsButton = navigationButton(L("toolbar.settings"), symbol: "gearshape", action: #selector(settingsPressed))
        for v in [heading!, notice, scroll, hostButton!, settingsButton!] as [NSView] { root.addSubview(v) }
        root.arrange = { [weak self] rect in self?.arrange(rect) }
        updateNotice()
    }

    func showKirOS(team: KirOSTeam?, visible: Bool) {
        _ = view
        agentSurface.isHidden = visible
        teamSidebar.isHidden = !visible
        if visible { teamSidebar.show(team) }
    }

    private func arrange(_ rect: NSRect) {
        let h = FamilyLayout.rowHeight, w = max(0, rect.width - 20)
        heading.frame = NSRect(x: 14, y: 14, width: max(0, rect.width - 28), height: 24)
        settingsButton.frame = NSRect(x: 10, y: max(48, rect.height - h - 10), width: w, height: h)
        hostButton.frame = NSRect(x: 10, y: max(48, rect.height - 2 * h - 15), width: w, height: h)
        notice.frame = NSRect(x: 14, y: 44, width: max(0, rect.width - 28), height: 42)
        let top: CGFloat = notice.isHidden ? 48 : 90
        scroll.frame = NSRect(x: 0, y: top, width: rect.width, height: max(0, hostButton.frame.minY - 6 - top))
        let content = CGFloat(rows.count) * FamilyLayout.rowPitch
        document.frame = NSRect(x: 0, y: 0, width: rect.width, height: max(content, scroll.frame.height))
        for i in rows.indices {
            let y = CGFloat(i) * FamilyLayout.rowPitch
            rows[i].frame = NSRect(x: 0, y: y, width: rect.width, height: FamilyLayout.rowHeight)
            names[i].frame = NSRect(x: 27, y: 6, width: max(0, rect.width - 41), height: 17)
        }
    }

    func setAgents(_ data: ConsoleRead<[AgentInfo]>) {
        _ = view
        status = data
        updateNotice()
        let list = data.value ?? []
        if list == agents { return }
        let focusedID = rows.firstIndex { view.window?.firstResponder === $0 }.map { agents[$0].id }
        agents = list
        rows.forEach { $0.removeFromSuperview() }
        rows = []; names = []
        for (i, agent) in list.enumerated() {
            let row = AgentRowView(frame: .zero)
            row.isSelected = agent.id == selectedID
            row.setAccessibilityElement(true)
            row.setAccessibilityRole(.button)
            row.setAccessibilityLabel(agent.name + ", " + agent.stateText)
            row.onKey = { [weak self] delta in self?.move(from: i, delta) }
            row.onChoose = { [weak self] in self?.select(agent, activate: true) }
            let dot = SurfaceView(frame: NSRect(x: 14, y: 11, width: 7, height: 7))
            dot.color = agent.dotColor; dot.rounded = 3.5
            let name = NSTextField(labelWithString: agent.name)
            name.font = .systemFont(ofSize: 12); name.lineBreakMode = .byTruncatingTail
            name.textColor = agent.retired ? Palette.muted : Palette.accent
            name.toolTip = agent.name + " · " + agent.stateText
            row.addSubview(dot); row.addSubview(name)
            row.addGestureRecognizer(NSClickGestureRecognizer(target: self, action: #selector(rowClicked(_:))))
            row.identifier = NSUserInterfaceItemIdentifier(String(i))
            document.addSubview(row); rows.append(row); names.append(name)
        }
        if let focusedID, let i = agents.firstIndex(where: { $0.id == focusedID }) {
            view.window?.makeFirstResponder(rows[i])
        }
        agentSurface.needsLayout = true
    }

    private func updateNotice() {
        let text = status.notice ?? ((status.value ?? []).isEmpty ? L("center.noAgents") : nil)
        notice.stringValue = text ?? ""
        notice.isHidden = text == nil
        agentSurface.needsLayout = true
    }

    @objc private func rowClicked(_ g: NSClickGestureRecognizer) {
        guard let id = g.view?.identifier?.rawValue, let i = Int(id), agents.indices.contains(i) else { return }
        view.window?.makeFirstResponder(rows[i])
        select(agents[i], activate: true)
    }

    private func select(_ agent: AgentInfo, activate: Bool) {
        setSelection(agent.id)
        onSelect?(agent, activate)
    }

    func setSelection(_ id: String?) {
        selectedID = id
        for (i, row) in rows.enumerated() { row.isSelected = agents[i].id == id }
    }

    func focusAgent(_ id: String) -> Bool {
        guard let index = agents.firstIndex(where: { $0.id == id }) else { return false }
        return view.window?.makeFirstResponder(rows[index]) == true
    }

    private func move(from index: Int, _ delta: Int) {
        guard !rows.isEmpty else { return }
        let target = delta == Int.max ? rows.count - 1 : delta == Int.min ? 0 : min(max(index + delta, 0), rows.count - 1)
        view.window?.makeFirstResponder(rows[target])
        select(agents[target], activate: false)
    }

    private func navigationButton(_ text: String, symbol: String, action: Selector) -> NSButton {
        let b = NSButton(title: text, target: self, action: action)
        b.image = NSImage(systemSymbolName: symbol, accessibilityDescription: text)
        b.imagePosition = .imageLeading; b.isBordered = false; b.alignment = .left
        b.font = .systemFont(ofSize: 12); b.contentTintColor = Palette.muted
        return b
    }
    @objc private func hostPressed() { onSystemHost?() }
    @objc private func settingsPressed() { onSettings?() }
    func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("family.processes")
        teamSidebar.localize()
        hostButton.title = L("toolbar.permissions"); settingsButton.title = L("toolbar.settings")
        hostButton.image?.accessibilityDescription = hostButton.title
        settingsButton.image?.accessibilityDescription = settingsButton.title
        for (row, agent) in zip(rows, agents) { row.setAccessibilityLabel(agent.name + ", " + agent.stateText) }
        for (name, agent) in zip(names, agents) { name.toolTip = agent.name + " · " + agent.stateText }
        updateNotice()
    }
}
