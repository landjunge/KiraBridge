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
    private let teams = NSPopUpButton()
    private let scroll = NSScrollView()
    private let document = SurfaceView(frame: .zero)
    private var rows: [AgentRowView] = []
    private var memberNames: [NSTextField] = []
    private var memberDetails: [NSTextField] = []
    private let links = wrapping("")
    private lazy var edit = KirOSActionButton(title: "", symbol: "square.and.pencil", showsTitle: true) {
        [weak self] in self?.onEdit?()
    }
    private lazy var create = KirOSActionButton(title: "", symbol: "person.2", showsTitle: true) {
        [weak self] in self?.onCreate?()
    }
    private var choices: [(id: UUID, title: String)] = []
    private var team: KirOSTeam?
    private var selectedMember: UUID?
    var onEdit: (() -> Void)?
    var onCreate: (() -> Void)?
    var onTeam: ((UUID) -> Void)?
    var onMember: ((UUID) -> Void)?

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.surface
        teams.target = self
        teams.action = #selector(teamChosen(_:))
        teams.controlSize = .small
        teams.cell?.lineBreakMode = .byTruncatingTail
        scroll.documentView = document
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        for element in [teams, create, scroll, links, edit] as [NSView] { addSubview(element) }
        arrange = { [weak self] rect in self?.place(rect) }
    }
    required init?(coder: NSCoder) { fatalError() }

    func show(_ team: KirOSTeam?, choices: [(id: UUID, title: String)], selectedMember: UUID?) {
        let changed = self.team?.id != team?.id || self.team?.members != team?.members
            || self.team?.threadID != team?.threadID || self.team?.bridgeTeamID != team?.bridgeTeamID
            || !self.choices.elementsEqual(choices, by: { $0.id == $1.id && $0.title == $1.title })
            || teams.numberOfItems == 0
        self.team = team
        self.choices = choices
        self.selectedMember = selectedMember
        if changed { localize() }
        for (row, member) in zip(rows, team?.members ?? []) { row.isSelected = selectedMember == member.id }
    }

    func localize() {
        teams.removeAllItems()
        teams.menu?.autoenablesItems = false
        teams.addItem(withTitle: workspaceText("Team wählen", "Choose team"))
        teams.lastItem?.isEnabled = false
        var selectedIndex = 0
        for (index, choice) in choices.enumerated() {
            let item = NSMenuItem(title: choice.title, action: nil, keyEquivalent: "")
            item.representedObject = choice.id
            teams.menu?.addItem(item)
            if choice.id == team?.id { selectedIndex = index + 1 }
        }
        teams.menu?.addItem(.separator())
        let newTeam = workspaceText("Neues Team", "New team")
        let newItem = NSMenuItem(title: newTeam, action: nil, keyEquivalent: "")
        newItem.tag = 1
        teams.menu?.addItem(newItem)
        teams.selectItem(at: selectedIndex)
        teams.setAccessibilityLabel(L("kiros.teamContext"))
        teams.toolTip = teams.selectedItem?.title
        teams.isHidden = choices.isEmpty
        create.title = newTeam
        create.setAccessibilityLabel(newTeam)
        create.toolTip = newTeam
        create.isHidden = !choices.isEmpty
        edit.title = team?.members.isEmpty == true
            ? workspaceText("Teammitglieder bearbeiten", "Edit team members") : L("kiros.teamEdit")
        edit.setAccessibilityLabel(edit.title)
        edit.toolTip = edit.title
        edit.isHidden = team == nil
        var linkedProducts: [String] = []
        if team?.threadID != nil { linkedProducts.append(L("kiros.teamThread")) }
        if team?.bridgeTeamID != nil { linkedProducts.append(L("kiros.teamLinked")) }
        links.stringValue = linkedProducts.joined(separator: " · ")
        links.isHidden = linkedProducts.isEmpty
        rows.forEach { $0.removeFromSuperview() }
        rows = []; memberNames = []; memberDetails = []
        for (index, member) in (team?.members ?? []).enumerated() {
            let row = AgentRowView(frame: .zero)
            row.isSelected = member.id == selectedMember
            row.setAccessibilityElement(true)
            row.setAccessibilityRole(.button)
            row.setAccessibilityLabel(member.displayName + ", " + member.profileDetail)
            row.toolTip = member.displayName + " · " + member.profileDetail
            row.identifier = NSUserInterfaceItemIdentifier(String(index))
            row.addGestureRecognizer(NSClickGestureRecognizer(target: self, action: #selector(memberClicked(_:))))
            row.onChoose = { [weak self] in self?.onMember?(member.id) }
            row.onKey = { [weak self] delta in self?.moveMemberFocus(from: index, by: delta) }
            let badge = NSTextField(labelWithString: member.role == .coordinator ? "K" : "W")
            badge.font = .systemFont(ofSize: 11, weight: .bold)
            badge.textColor = member.role == .coordinator ? Palette.amber : .systemBlue
            badge.frame = NSRect(x: 8, y: 7, width: 14, height: 15)
            let name = NSTextField(labelWithString: member.displayName)
            name.font = .systemFont(ofSize: 12, weight: .semibold)
            name.textColor = Palette.accent
            name.lineBreakMode = .byTruncatingTail
            let model = member.model ?? workspaceText("Standardmodell", "Default model")
            let detail = NSTextField(labelWithString: member.name.isEmpty ? model : member.cli.displayName + " · " + model)
            detail.font = .systemFont(ofSize: 11)
            detail.textColor = Palette.muted
            detail.lineBreakMode = .byTruncatingTail
            for view in [badge, name, detail] { row.addSubview(view) }
            document.addSubview(row)
            rows.append(row); memberNames.append(name); memberDetails.append(detail)
        }
        needsLayout = true
    }

    private func place(_ rect: NSRect) {
        let width = max(0, rect.width - 28)
        teams.frame = NSRect(x: 14, y: 13, width: width, height: 26)
        create.frame = teams.frame
        edit.frame = NSRect(x: 14, y: 47, width: width, height: 26)
        let top: CGFloat = edit.isHidden ? 47 : 81
        let linksHeight = links.isHidden ? 0 : max(20, links.cell?.cellSize(
            forBounds: NSRect(x: 0, y: 0, width: width, height: 60)
        ).height ?? 20) + 10
        links.frame = NSRect(x: 14, y: max(top, rect.height - linksHeight), width: width, height: linksHeight)
        scroll.frame = NSRect(x: 14, y: top, width: width, height: max(0, rect.height - top - linksHeight))
        let rowWidth = scroll.contentSize.width
        document.frame = NSRect(x: 0, y: 0, width: rowWidth,
                                height: max(scroll.contentSize.height, CGFloat(rows.count) * 43))
        for (index, row) in rows.enumerated() {
            row.frame = NSRect(x: 0, y: CGFloat(index) * 43, width: rowWidth, height: 40)
            let labelWidth = max(0, rowWidth - 31)
            memberNames[index].frame = NSRect(x: 23, y: 4, width: labelWidth, height: 16)
            memberDetails[index].frame = NSRect(x: 23, y: 21, width: labelWidth, height: 15)
        }
    }

    @objc private func teamChosen(_ sender: NSPopUpButton) {
        let selected = sender.selectedItem
        let current = choices.firstIndex { $0.id == team?.id }.map { $0 + 1 } ?? 0
        sender.selectItem(at: current)
        if let id = selected?.representedObject as? UUID { onTeam?(id) }
        else if selected?.tag == 1 { onCreate?() }
    }

    @objc private func memberClicked(_ gesture: NSClickGestureRecognizer) {
        guard let row = gesture.view as? AgentRowView else { return }
        window?.makeFirstResponder(row)
        row.onChoose?()
    }

    private func moveMemberFocus(from index: Int, by delta: Int) {
        let next = delta == .min ? 0 : delta == .max ? rows.count - 1 : index + delta
        if rows.indices.contains(next) { window?.makeFirstResponder(rows[next]) }
    }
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
    var onCreateKirOSTeam: (() -> Void)? {
        didSet { teamSidebar.onCreate = onCreateKirOSTeam }
    }
    var onSelectKirOSTeam: ((UUID) -> Void)? {
        didSet { teamSidebar.onTeam = onSelectKirOSTeam }
    }
    var onSelectKirOSMember: ((UUID) -> Void)? {
        didSet { teamSidebar.onMember = onSelectKirOSMember }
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

    func showKirOS(team: KirOSTeam?, choices: [(id: UUID, title: String)], member: UUID?, visible: Bool) {
        _ = view
        agentSurface.isHidden = visible
        teamSidebar.isHidden = !visible
        if visible { teamSidebar.show(team, choices: choices, selectedMember: member) }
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
