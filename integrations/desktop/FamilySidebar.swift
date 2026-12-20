// Left column: native agent cards.
// Rows come from /api/cli, which lists every configured agent. One scroll view, only
// when the rows do not fit. Window-level actions belong in the title bar.
import AppKit

/// One agent row: keyboard-focusable (Up/Down/Home/End move, Return/Space select) with a
/// visible selection bar and a focus ring.
final class AgentRowView: SurfaceView {
    var onKey: ((Int) -> Void)?
    var onChoose: (() -> Void)?
    var isSelected = false { didSet { needsDisplay = true } }
    var drawsSurface = true
    var identityTint: NSColor?
    var cliTint: NSColor?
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
        if drawsSurface {
            let card = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 5, yRadius: 5)
            (isSelected ? Palette.raised : Palette.background).setFill()
            card.fill()
            (cliTint ?? (isSelected ? Palette.brand : Palette.border)).setStroke()
            card.lineWidth = isSelected ? 2 : 1
            if let identityTint {
                identityTint.setFill()
                NSBezierPath(roundedRect: NSRect(x: 5, y: 7, width: 3, height: max(0, bounds.height-14)), xRadius: 1.5, yRadius: 1.5).fill()
            }
            card.stroke()
        }
        if window?.firstResponder === self {
            NSColor.keyboardFocusIndicatorColor.setStroke()
            let p = NSBezierPath(rect: bounds.insetBy(dx: 1, dy: 1)); p.lineWidth = 2; p.stroke()
        }
    }
}

private final class KirOSCardRoleButton: NSButton {
    static let side: CGFloat = 25
    private let configured: Bool
    private let tint: NSColor
    private let onEdit: (() -> Void)?

    init(_ title: String, role: String, configured: Bool, tint: NSColor, onEdit: (() -> Void)? = nil) {
        self.configured = configured
        self.tint = tint
        self.onEdit = onEdit
        super.init(frame: .zero)
        self.title = title
        font = .systemFont(ofSize: 11, weight: .semibold)
        isBordered = false
        focusRingType = .none
        target = self
        action = #selector(editTeam)
        isEnabled = onEdit != nil
        let status = onEdit == nil ? workspaceText("Globale Rolle außerhalb von Teams", "Global role outside teams")
            : configured ? workspaceText("Konfigurierte Rolle", "Configured role")
                         : workspaceText("Inaktiv", "Inactive")
        let edit = onEdit == nil ? "" : " · " + workspaceText("Teamprofil bearbeiten", "Edit team profile")
        setAccessibilityLabel(role)
        setAccessibilityValue(status)
        toolTip = role + " · " + status + edit
        setAccessibilityHelp(toolTip)
    }

    required init?(coder: NSCoder) { nil }
    @objc private func editTeam() { onEdit?() }
    override func becomeFirstResponder() -> Bool { needsDisplay = true; return super.becomeFirstResponder() }
    override func resignFirstResponder() -> Bool { needsDisplay = true; return super.resignFirstResponder() }

    override func draw(_ dirtyRect: NSRect) {
        let color = configured ? tint : Palette.muted
        let bezel = NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: 3, yRadius: 3)
        if configured {
            tint.withAlphaComponent(0.16).setFill()
            NSBezierPath(roundedRect: bounds, xRadius: 5, yRadius: 5).fill()
        }
        color.withAlphaComponent(cell?.isHighlighted == true ? 0.30 : configured ? 0.20 : 0.09).setFill()
        bezel.fill()
        color.withAlphaComponent(configured ? 0.88 : 0.45).setStroke()
        bezel.stroke()
        if window?.firstResponder === self {
            NSColor.keyboardFocusIndicatorColor.setStroke()
            NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 4, yRadius: 4).stroke()
        }
        let attributes: [NSAttributedString.Key: Any] = [
            .font: font ?? NSFont.systemFont(ofSize: 11), .foregroundColor: color,
        ]
        let size = (title as NSString).size(withAttributes: attributes)
        (title as NSString).draw(at: NSPoint(x: (bounds.width - size.width) / 2,
                                             y: (bounds.height - size.height) / 2), withAttributes: attributes)
    }
}

private final class KirOSMemberCard: SurfaceView {
    static let height: CGFloat = 84
    let header = AgentRowView(frame: .zero)
    private let name: NSTextField
    private let detail: NSTextField
    private let process = NSTextField(labelWithString: "")
    private let work = NSTextField(labelWithString: workspaceText("Arbeit unbestätigt", "Work unverified"))
    private let profileTip: String
    private let border: NSColor
    private let roleButtons: [KirOSCardRoleButton]
    private let solo: Bool
    var isSelected = false { didSet { needsDisplay = true } }

    private static let cliBorders: [KirOSCLI: NSColor] = [
        .codex: Palette.adaptive("79cbd5", "217a85"),
        .claude: Palette.adaptive("e8a77c", "9c502b"),
        .qwen: Palette.adaptive("b3a5f4", "6651a4"),
        .grok: Palette.adaptive("bac4d0", "657386"),
        .kiros: Palette.adaptive("e99abe", "9c4472"),
    ]

    init(member: KirOSMember, solo: Bool, editTeam: @escaping () -> Void) {
        self.solo = solo
        profileTip = member.displayName + " · " + member.profileDetail
        name = NSTextField(labelWithString: member.displayName)
        let model = member.model ?? workspaceText("Standardmodell", "Default model")
        detail = NSTextField(labelWithString: member.name.isEmpty ? model : member.cli.displayName + " · " + model)
        border = Self.cliBorders[member.cli] ?? Palette.muted
        roleButtons = solo ? [] : [
            KirOSCardRoleButton("W", role: "Worker", configured: member.role == .worker,
                               tint: Palette.green, onEdit: editTeam),
            KirOSCardRoleButton("K", role: workspaceText("Koordinator", "Coordinator"),
                               configured: member.role == .coordinator,
                               tint: Palette.adaptive("9fc6ff", "255ba8"), onEdit: editTeam),
            KirOSCardRoleButton("H", role: workspaceText("Hausmeister", "Caretaker"),
                               configured: false, tint: Palette.risk),
        ]
        super.init(frame: .zero)
        header.drawsSurface = false
        header.setAccessibilityElement(true)
        header.setAccessibilityRole(.button)
        header.setAccessibilityLabel(member.displayName + ", " + member.profileDetail)
        process.font = .systemFont(ofSize: 11, weight: .medium)
        work.font = .systemFont(ofSize: 11)
        work.textColor = Palette.muted
        work.alignment = .right
        work.lineBreakMode = .byTruncatingTail
        addSubview(work)
        name.font = .systemFont(ofSize: 12, weight: .semibold)
        name.textColor = FamilyIdentityColor.color("agent", member.id.uuidString.lowercased())
        detail.font = .systemFont(ofSize: 11)
        detail.textColor = Palette.muted
        for label in [name, detail, process] {
            label.lineBreakMode = .byTruncatingTail
            header.addSubview(label)
        }
        addSubview(header)
        roleButtons.forEach { addSubview($0) }
    }

    required init?(coder: NSCoder) { nil }

    func updateProcesses(_ states: [KirOSProfileProcess]) {
        process.stringValue = solo && states.allSatisfy({ $0 == .saved })
            ? workspaceText("Nicht gestartet", "Not started") : KirOSProfileProcess.summary(states)
        process.textColor = states.contains(.unverified) ? Palette.risk : Palette.accent
        let description = process.stringValue + " · " + work.stringValue
        header.setAccessibilityValue(description)
        header.setAccessibilityHelp(description)
        header.toolTip = profileTip + " · " + description
        process.toolTip = description
        work.toolTip = description
    }

    override func mouseDown(with event: NSEvent) {
        _ = header.accessibilityPerformPress()
    }

    override func layout() {
        super.layout()
        header.frame = NSRect(x: 3, y: 3, width: max(0, bounds.width - 6), height: 50)
        let labelWidth = max(0, header.bounds.width - 12)
        name.frame = NSRect(x: 6, y: 1, width: labelWidth, height: 16)
        detail.frame = NSRect(x: 6, y: 17, width: labelWidth, height: 15)
        process.frame = NSRect(x: 6, y: 33, width: labelWidth, height: 16)
        let side = KirOSCardRoleButton.side
        let workX = 8 + CGFloat(roleButtons.count) * (side + 4)
        work.frame = NSRect(x: workX, y: 59, width: max(0, bounds.width - workX - 9), height: 16)
        for (index, button) in roleButtons.enumerated() {
            button.frame = NSRect(x: 8 + CGFloat(index) * (side + 4), y: 54, width: side, height: side)
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        let frame = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 6, yRadius: 6)
        (isSelected ? Palette.raised : Palette.surface).setFill()
        frame.fill()
        border.withAlphaComponent(isSelected ? 1 : 0.85).setStroke()
        frame.lineWidth = isSelected ? 2 : 1
        frame.stroke()
    }
}

private final class KirOSTeamSidebar: LayoutView {
    private let teams = NSPopUpButton()
    private let scroll = NSScrollView()
    private let document = SurfaceView(frame: .zero)
    private var rows: [KirOSMemberCard] = []
    private let links = wrapping("")
    private lazy var edit = KirOSActionButton(title: "", symbol: "square.and.pencil", showsTitle: true) {
        [weak self] in self?.onEdit?()
    }
    private lazy var create = KirOSActionButton(title: "", symbol: "person.2", showsTitle: true) {
        [weak self] in
        if let self { (self.solo ? self.onAddWorker : self.onCreate)?() }
    }
    private var choices: [(id: UUID, title: String)] = []
    private var team: KirOSTeam?
    private var selectedMember: UUID?
    private var processes: [UUID: [KirOSProfileProcess]] = [:]
    private var inKirOS = true
    weak var agentSurface: LayoutView?
    var onEdit: (() -> Void)?
    var onEditMember: ((UUID) -> Void)?
    var onCreate: (() -> Void)?
    var onAddWorker: (() -> Void)?
    private var solo: Bool { inKirOS && team?.isSolo != false }
    var onTeam: ((UUID?) -> Void)?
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

    func show(_ team: KirOSTeam?, choices: [(id: UUID, title: String)], selectedMember: UUID?,
              inKirOS: Bool, processes: [UUID: [KirOSProfileProcess]]) {
        self.processes = processes
        let changed = self.team?.id != team?.id || self.team?.members != team?.members
            || self.team?.threadID != team?.threadID || self.team?.bridgeTeamID != team?.bridgeTeamID
            || !self.choices.elementsEqual(choices, by: { $0.id == $1.id && $0.title == $1.title })
            || self.inKirOS != inKirOS || teams.numberOfItems == 0
        self.team = team
        self.choices = choices
        self.selectedMember = selectedMember
        self.inKirOS = inKirOS
        let showsAllAgents = !inKirOS && team == nil
        scroll.isHidden = showsAllAgents
        agentSurface?.isHidden = !showsAllAgents
        if changed { localize(); return }
        for (row, member) in zip(rows, team?.members ?? []) {
            row.isSelected = selectedMember == member.id
            row.updateProcesses(processes[member.id] ?? [])
        }
    }

    func localize() {
        teams.removeAllItems()
        teams.menu?.autoenablesItems = false
        teams.addItem(withTitle: inKirOS ? workspaceText("Einzelmodus", "Single-user mode")
                                       : workspaceText("Alle Agenten", "All agents"))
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
        teams.isHidden = solo
        let createTitle = solo ? workspaceText("Worker hinzufügen", "Add worker") : newTeam
        create.title = createTitle
        create.setAccessibilityLabel(createTitle)
        create.toolTip = createTitle
        create.isHidden = !teams.isHidden
        edit.title = team?.members.isEmpty == true
            ? workspaceText("Teammitglieder bearbeiten", "Edit team members") : L("kiros.teamEdit")
        edit.setAccessibilityLabel(edit.title)
        edit.toolTip = edit.title
        edit.isHidden = team == nil || solo
        var linkedProducts: [String] = []
        if team?.threadID != nil { linkedProducts.append(L("kiros.teamThread")) }
        if team?.bridgeTeamID != nil { linkedProducts.append(L("kiros.teamLinked")) }
        links.stringValue = linkedProducts.joined(separator: " · ")
        links.isHidden = linkedProducts.isEmpty
        rows.forEach { $0.removeFromSuperview() }
        rows = (team?.members ?? []).enumerated().map { index, member in
            let card = KirOSMemberCard(member: member, solo: solo) { [weak self] in self?.onEditMember?(member.id) }
            card.isSelected = member.id == selectedMember
            card.updateProcesses(processes[member.id] ?? [])
            let row = card.header
            row.identifier = NSUserInterfaceItemIdentifier(String(index))
            if let team = team?.id.uuidString.lowercased() {
                row.setAccessibilityIdentifier("kiros.profile.\(team).\(member.id.uuidString.lowercased())")
            }
            row.addGestureRecognizer(NSClickGestureRecognizer(target: self, action: #selector(memberClicked(_:))))
            row.onChoose = { [weak self] in self?.onMember?(member.id) }
            row.onKey = { [weak self] delta in self?.moveMemberFocus(from: index, by: delta) }
            document.addSubview(card)
            return card
        }
        needsLayout = true
    }

    private func place(_ rect: NSRect) {
        let width = max(0, rect.width - 28)
        teams.frame = NSRect(x: 14, y: 13, width: width, height: 26)
        create.frame = teams.frame
        edit.frame = NSRect(x: 14, y: 47, width: width, height: 26)
        let top: CGFloat = edit.isHidden ? 47 : 81
        if let agentSurface, !agentSurface.isHidden {
            agentSurface.frame = NSRect(x: 0, y: top, width: rect.width, height: max(0, rect.height - top))
            agentSurface.needsLayout = true
        }
        let linksHeight = links.isHidden ? 0 : max(20, links.cell?.cellSize(
            forBounds: NSRect(x: 0, y: 0, width: width, height: 60)
        ).height ?? 20) + 10
        links.frame = NSRect(x: 14, y: max(top, rect.height - linksHeight), width: width, height: linksHeight)
        scroll.frame = NSRect(x: 14, y: top, width: width, height: max(0, rect.height - top - linksHeight))
        let rowWidth = scroll.contentSize.width
        let pitch = KirOSMemberCard.height + 5
        document.frame = NSRect(x: 0, y: 0, width: rowWidth,
                                height: max(scroll.contentSize.height, CGFloat(rows.count) * pitch))
        for (index, row) in rows.enumerated() {
            row.frame = NSRect(x: 0, y: CGFloat(index) * pitch, width: rowWidth, height: KirOSMemberCard.height)
        }
    }

    @objc private func teamChosen(_ sender: NSPopUpButton) {
        let selected = sender.selectedItem
        let current = choices.firstIndex { $0.id == team?.id }.map { $0 + 1 } ?? 0
        sender.selectItem(at: current)
        if let id = selected?.representedObject as? UUID { onTeam?(id) }
        else if selected?.tag == 1 { onCreate?() }
        else if selected != nil { onTeam?(nil) }
    }

    @objc private func memberClicked(_ gesture: NSClickGestureRecognizer) {
        guard let row = gesture.view as? AgentRowView else { return }
        window?.makeFirstResponder(row)
        row.onChoose?()
    }

    private func moveMemberFocus(from index: Int, by delta: Int) {
        let next = delta == .min ? 0 : delta == .max ? rows.count - 1 : index + delta
        if rows.indices.contains(next) { window?.makeFirstResponder(rows[next].header) }
    }
}

final class AgentSidebarViewController: NSViewController {
    private(set) var agents: [AgentInfo] = []
    var onSelect: ((AgentInfo, Bool) -> Void)?
    private var heading: NSTextField!
    private let agentSurface = LayoutView()
    private let teamSidebar = KirOSTeamSidebar(frame: .zero)
    var onEditKirOSTeam: (() -> Void)? {
        didSet { teamSidebar.onEdit = onEditKirOSTeam }
    }
    var onEditKirOSMember: ((UUID) -> Void)? {
        didSet { teamSidebar.onEditMember = onEditKirOSMember }
    }
    var onAddSoloWorker: (() -> Void)? {
        didSet { teamSidebar.onAddWorker = onAddSoloWorker }
    }
    var onCreateKirOSTeam: (() -> Void)? {
        didSet { teamSidebar.onCreate = onCreateKirOSTeam }
    }
    var onSelectKirOSTeam: ((UUID?) -> Void)? {
        didSet { teamSidebar.onTeam = onSelectKirOSTeam }
    }
    var onSelectKirOSMember: ((UUID) -> Void)? {
        didSet { teamSidebar.onMember = onSelectKirOSMember }
    }
    private let notice = wrapping("")
    private let scroll = NSScrollView()
    private let document = SurfaceView(frame: .zero)
    private var rows: [AgentRowView] = [], names: [NSTextField] = []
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
        heading = label("family.agents", size: 12, weight: .semibold)
        scroll.drawsBackground = false; scroll.hasVerticalScroller = true; scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay; scroll.documentView = document
        document.color = Palette.surface
        for v in [heading!, notice, scroll] as [NSView] { root.addSubview(v) }
        root.arrange = { [weak self] rect in self?.arrange(rect) }
        updateNotice()
    }

    func showKirOS(team: KirOSTeam?, choices: [(id: UUID, title: String)], member: UUID?,
                   visible: Bool, workspaceAvailable: Bool = true,
                   processes: [UUID: [KirOSProfileProcess]] = [:]) {
        _ = view
        teamSidebar.isHidden = !workspaceAvailable
        if workspaceAvailable {
            if agentSurface.superview !== teamSidebar {
                agentSurface.autoresizingMask = []
                teamSidebar.addSubview(agentSurface)
                teamSidebar.agentSurface = agentSurface
            }
            teamSidebar.show(team, choices: choices, selectedMember: member, inKirOS: visible,
                             processes: processes)
        } else {
            agentSurface.isHidden = false
        }
    }

    private func arrange(_ rect: NSRect) {
        heading.frame = NSRect(x: 14, y: 14, width: max(0, rect.width - 28), height: 24)
        notice.frame = NSRect(x: 14, y: 44, width: max(0, rect.width - 28), height: 42)
        let top: CGFloat = notice.isHidden ? 48 : 90
        scroll.frame = NSRect(x: 0, y: top, width: rect.width, height: max(0, rect.height - 10 - top))
        let content = CGFloat(rows.count) * FamilyLayout.rowPitch
        document.frame = NSRect(x: 0, y: 0, width: rect.width, height: max(content, scroll.frame.height))
        for i in rows.indices {
            let y = CGFloat(i) * FamilyLayout.rowPitch
            rows[i].frame = NSRect(x: 14, y: y, width: max(0, rect.width - 28), height: FamilyLayout.rowHeight)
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
            row.identityTint = FamilyIdentityColor.color("agent", agent.id)
            row.cliTint = FamilyIdentityColor.cli(agent.kind)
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
        guard !agentSurface.isHiddenOrHasHiddenAncestor,
              let index = agents.firstIndex(where: { $0.id == id }) else { return false }
        return view.window?.makeFirstResponder(rows[index]) == true
    }

    private func move(from index: Int, _ delta: Int) {
        guard !rows.isEmpty else { return }
        let target = delta == Int.max ? rows.count - 1 : delta == Int.min ? 0 : min(max(index + delta, 0), rows.count - 1)
        view.window?.makeFirstResponder(rows[target])
        select(agents[target], activate: false)
    }

    func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("family.agents")
        teamSidebar.localize()
        for (row, agent) in zip(rows, agents) { row.setAccessibilityLabel(agent.name + ", " + agent.stateText) }
        for (name, agent) in zip(names, agents) { name.toolTip = agent.name + " · " + agent.stateText }
        updateNotice()
    }
}
