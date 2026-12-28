import AppKit
import CryptoKit

extension KirOSCLI {
    var displayName: String {
        switch self {
        case .codex: return "Codex"
        case .claude: return "Claude"
        case .qwen: return "Qwen"
        case .opencode: return "OpenCode"
        case .grok: return "Grok Build"
        case .kiros: return "KirOS"
        }
    }
}

extension KirOSMember {
    var displayName: String { name.isEmpty ? cli.displayName : name }
    var roleTitle: String {
        role == .coordinator ? workspaceText("Koordinator", "Coordinator") : "Worker"
    }
    fileprivate var hasLaunchModel: Bool {
        model.map { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } ?? false
    }
    var launchModelLabel: String {
        (hasLaunchModel ? model : nil) ?? workspaceText("Kein Modell gewählt", "No model selected")
    }
    var profileDetail: String {
        [cli.displayName, launchModelLabel, roleTitle]
            .joined(separator: " · ")
    }
}

/// Transient, host-local evidence only. A PTY cannot report model activity.
enum KirOSProfileProcess: CaseIterable {
    case unverified, starting, closing, running, detached, ended, saved

    static func observed(closed: Bool?, closing: Bool, startedPID: Int32?, currentPID: Int32?,
                         sameSession: Bool, detached: Bool) -> Self {
        if let closed { return closed ? .ended : .unverified }
        if closing { return .closing }
        guard let startedPID else { return currentPID == nil ? .starting : .unverified }
        guard startedPID > 1, startedPID == currentPID, sameSession else { return .unverified }
        return detached ? .detached : .running
    }

    var label: String {
        switch self {
        case .unverified: return workspaceText("ungeklärt", "unverified")
        case .starting: return workspaceText("startet", "starting")
        case .closing: return workspaceText("wird beendet", "closing")
        case .running: return workspaceText("läuft", "running")
        case .detached: return workspaceText("läuft im Fenster", "running separately")
        case .ended: return workspaceText("beendet", "ended")
        case .saved: return workspaceText("nur gespeichert", "saved only")
        }
    }

    static func summary(_ states: [Self]) -> String {
        if states.isEmpty { return workspaceText("Keine eigene Sitzung", "No local session") }
        if states == [.saved] { return workspaceText("Gespeichert · kein eigener Prozess", "Saved · no local process") }
        if states.count == 1 { return workspaceText("Prozess ", "Process ") + states[0].label }
        let counts = Dictionary(grouping: states, by: { $0 }).mapValues(\.count)
        let parts = allCases.compactMap { state in counts[state].map { "\($0) \(state.label)" } }
        return workspaceText("Sitzungen · ", "Sessions · ") + parts.joined(separator: " · ")
    }
}

@MainActor
final class KirOSWorkspaceDrain {
    private var waiting: Set<UUID>?
    private var observers: [(Bool) -> Void] = []
    private var confirmed = true

    var acceptsWork: Bool { waiting == nil }

    func begin(_ owners: Set<UUID>, complete: @escaping (Bool) -> Void) -> Bool {
        if let waiting {
            if waiting.isEmpty { reply(complete, confirmed) }
            else { observers.append(complete) }
            return false
        }
        waiting = owners
        observers.append(complete)
        finishIfReady()
        return true
    }

    func completed(_ owner: UUID, confirmed: Bool) {
        guard waiting?.remove(owner) != nil else { return }
        self.confirmed = self.confirmed && confirmed
        finishIfReady()
    }

    private func finishIfReady() {
        guard waiting?.isEmpty == true else { return }
        let callbacks = observers
        observers.removeAll()
        for callback in callbacks { reply(callback, confirmed) }
    }

    private func reply(_ callback: @escaping (Bool) -> Void, _ value: Bool) {
        DispatchQueue.main.async { callback(value) }
    }
}

@MainActor
final class KirOSPaneLifetime {
    struct Identity: Equatable {
        let pid: Int32
        let bridgeSessionID: String?
    }

    private(set) var identity: Identity?
    private(set) var isClosing = false
    private(set) var closed: Bool?
    private var waiters: [(Bool) -> Void] = []

    func recordStart(pid: Int32, bridgeSessionID: String?) {
        guard identity == nil, !isClosing, closed == nil, pid > 1 else { return }
        identity = Identity(pid: pid, bridgeSessionID: bridgeSessionID)
    }

    func requestClose(_ completion: ((Bool) -> Void)?) -> Bool {
        if let closed { completion?(closed); return false }
        if let completion { waiters.append(completion) }
        guard !isClosing else { return false }
        isClosing = true
        return true
    }

    func finishClose(confirmed: Bool) -> [(Bool) -> Void] {
        guard isClosing, closed == nil else { return [] }
        isClosing = false
        closed = confirmed
        let callbacks = waiters
        waiters.removeAll()
        return callbacks
    }
}

/// The saved pane is a layout slot. Its runtime owns one child and one renderer
/// for the lifetime of that launch, including while its view is in another window.
final class KirOSWorkspaceController: NSViewController, NSWindowDelegate {
    @MainActor
    private final class Session {
        let terminal: FamilyTerminal
        let member: KirOSMember
        let teamID: UUID
        let lifetime = KirOSPaneLifetime()
        var window: NSWindow?
        var ended: Bool { lifetime.closed == true }
        var closing: Bool { lifetime.isClosing }
        var cleanupUnverified: Bool { lifetime.closed == false }

        init(terminal: FamilyTerminal, member: KirOSMember, teamID: UUID) {
            self.teamID = teamID
            self.terminal = terminal
            self.member = member
        }
    }

    private let store: KirOSWorkspaceStore
    var readTeamModels: KirOSTeamModelReader?
    var serverJob: KirOSJobTransport?
    var manageHousekeeper: (() -> Void)? {
        didSet { if isViewLoaded { updateControls() } }
    }
    private var jobSheet: KirOSJobSheet?
    private var pendingJobs: [String: String] = [:]
    private let makeTerminal: (KirOSMember, KirOSTeam, KirOSPane) -> FamilyTerminal?
    private let admitsWorkspaceActions: () -> Bool
    private let drain = KirOSWorkspaceDrain()
    private(set) var workspace = KirOSWorkspace()
    private var sessions: [UUID: Session] = [:]
    private var maximized: [UUID: UUID] = [:]
    private var hosts: [UUID: KirOSPaneView] = [:]
    private var original: KirOSOriginal?
    var readOriginal: (([String], @escaping (Data?) -> Void) -> Void)?
    private var dragPreview: KirOSLayout?
    private var editor: KirOSTeamEditor?
    private var workspaceMonitor: DispatchSourceFileSystemObject?
    private var workspaceMonitorDirectory: URL?
    private var workspaceMonitorTarget: URL?
    private var alert: String?
    private var statusConfirmed = false
    private var selectedProfileID: UUID?
    private var propertiesTab: KirOSPropertiesTab?
    private weak var terminalSurface: NSView?
    private lazy var properties = KirOSProfileProperties(back: { [weak self] in self?.showTerminals() }) {
        [weak self] tab in
        self?.propertiesTab = tab
        self?.updateProperties()
    }
    private let cliTabs = KirOSTabStrip()
    // Embedded/Tauri hosts keep the original inline row.
    var usesWindowActionBar = false
    let launchTools = NSStackView()
    private let cliTools = NSStackView()
    private let canvas = KirOSCanvas()
    private let status = NSTextField(wrappingLabelWithString: "")
    private var splitHandles: [KirOSDragRegion] = []
    private var canvasMessage: FamilyMainNotice?
    var showsTeamMenuInCenter = false {
        didSet {
            if oldValue != showsTeamMenuInCenter, isViewLoaded {
                updateControls()
                configurePanes()
                updateProperties()
            }
        }
    }

    var onContextChanged: ((KirOSTeam?, KirOSMember?) -> Void)?
    var editorParentWindow: (() -> NSWindow?)?
    var launchError: (() -> String?)?
    var checkInstalledLauncher: (() -> Void)?
    var selectedTeam: KirOSTeam? {
        let id = workspace.selectedTeamID ?? KirOSTeam.soloID
        return workspace.teams.first { $0.id == id }
    }
    var isSolo: Bool { selectedTeam?.isSolo != false }

    var selectedPane: KirOSPane? {
        selectedTeam?.layout.panes.first { $0.id == selectedTeam?.layout.selectedPaneID }
    }
    var selectedMember: KirOSMember? { selectedPane.flatMap { pane in member(for: pane) } }
    var selectedProfile: KirOSMember? {
        selectedTeam?.members.first { $0.id == selectedProfileID } ?? selectedMember
    }
    var profileProcesses: [UUID: [KirOSProfileProcess]] {
        guard let team = selectedTeam else { return [:] }
        var result: [UUID: [KirOSProfileProcess]] = [:]
        for pane in team.layout.panes {
            guard let session = sessions[pane.id], session.teamID == team.id,
                  session.member.id == pane.memberID else {
                result[pane.memberID, default: []].append(.saved)
                continue
            }
            let identity = session.lifetime.identity
            let state = KirOSProfileProcess.observed(
                closed: session.lifetime.closed, closing: session.closing,
                startedPID: identity?.pid, currentPID: session.terminal.processID,
                sameSession: session.terminal.processConfirmed &&
                    identity?.bridgeSessionID == session.terminal.bridgeSessionID,
                detached: session.window != nil)
            result[pane.memberID, default: []].append(state)
        }
        return result
    }

    var selectedTerminal: FamilyTerminal? { selectedPane.flatMap { sessions[$0.id]?.terminal } }

    init(store: KirOSWorkspaceStore,
         admitsWorkspaceActions: @escaping () -> Bool = { true },
         makeTerminal: @escaping (KirOSMember, KirOSTeam, KirOSPane) -> FamilyTerminal?) {
        self.store = store
        self.admitsWorkspaceActions = admitsWorkspaceActions
        self.makeTerminal = makeTerminal
        super.init(nibName: nil, bundle: nil)
        do { workspace = try store.load() }
        catch { alert = workspaceText("Gespeicherte Teams konnten nicht geladen werden.",
                                      "Saved teams could not be loaded.") }
    }

    required init?(coder: NSCoder) { nil }

    deinit {
        workspaceMonitor?.setEventHandler {}
        workspaceMonitor?.cancel()
    }

    override func loadView() {
        let root = FamilyMainFrame(frame: .zero)
        let cliRow = NSStackView(views: [cliTabs, cliTools])
        cliRow.orientation = .horizontal
        cliRow.alignment = .centerY
        cliRow.spacing = 8
        cliRow.heightAnchor.constraint(equalToConstant: 36).isActive = true
        cliTabs.widthAnchor.constraint(greaterThanOrEqualToConstant: 0).isActive = true
        for controls in [launchTools, cliTools] {
            controls.orientation = .horizontal
            controls.spacing = 6
            controls.alignment = .centerY
        }
        cliTools.setContentCompressionResistancePriority(.required, for: .horizontal)
        let stack = NSStackView(views: [cliRow, status, canvas])
        if !usesWindowActionBar {
            stack.insertArrangedSubview(launchTools, at: 0)
            launchTools.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 0
        stack.translatesAutoresizingMaskIntoConstraints = false
        status.font = .systemFont(ofSize: 12)
        status.textColor = Palette.risk
        status.isHidden = true
        canvas.onLayout = { [weak self] in self?.placePanes() }
        root.pinContent(stack)
        terminalSurface = stack
        properties.translatesAutoresizingMaskIntoConstraints = false
        properties.isHidden = true
        root.addSubview(properties)
        NSLayoutConstraint.activate([
            cliRow.widthAnchor.constraint(equalTo: stack.widthAnchor),
            canvas.widthAnchor.constraint(equalTo: stack.widthAnchor),
            status.widthAnchor.constraint(equalTo: stack.widthAnchor),
            properties.leadingAnchor.constraint(equalTo: stack.leadingAnchor),
            properties.trailingAnchor.constraint(equalTo: stack.trailingAnchor),
            properties.topAnchor.constraint(equalTo: stack.topAnchor),
            properties.bottomAnchor.constraint(equalTo: stack.bottomAnchor),
        ])
        view = root
        refresh()
        startWorkspaceMonitor()
    }

    override func viewDidDisappear() {
        super.viewDidDisappear()
        discardOriginal()
    }

    func show() {
        guard acceptsWork else { return }
        _ = view
        updateControls()
        configurePanes()
        focusSelection(activateDetached: false)
    }

    func localize() {
        if isViewLoaded { refresh() }
    }

    @objc func createTeam() { presentEditor(for: nil) }
    @objc func editSelectedTeam() {
        if let selectedTeam, !selectedTeam.isSolo { presentEditor(for: selectedTeam) }
    }
    @objc func addSoloWorker() { presentSoloEditor() }

    private func presentSoloEditor(editing member: KirOSMember? = nil) {
        guard isSolo, acceptsWork, editor == nil, let window = view.window ?? editorParentWindow?() else { return }
        let original = workspace.teams.first(where: \.isSolo)
        if let member, original?.members.contains(member) != true { return }
        let profile = member ?? KirOSMember(cli: .codex)
        let draft = KirOSTeam(id: KirOSTeam.soloID, name: "Solo", members: [profile])
        let protected = Set((original?.layout.panes ?? []).filter { sessions[$0.id]?.ended == false }.map(\.memberID))
        let editor = KirOSTeamEditor(team: draft, running: protected, focusedMember: profile.id,
                                     readModels: readTeamModels, singleWorker: true, editingSolo: member != nil)
        guard let sheet = editor.window else { return }
        self.editor = editor
        editor.onSave = { [weak self] edited in
            guard let self, self.acceptsWork else {
                return workspaceText("Worker konnte nicht gespeichert werden.", "Worker could not be saved.")
            }
            var solo = original ?? KirOSTeam(id: KirOSTeam.soloID, name: "Solo")
            guard let updated = edited.members.first, updated.id == profile.id, updated.role == .worker else {
                return workspaceText("Ungültiges Einzelprofil.", "Invalid solo profile.")
            }
            if let index = solo.members.firstIndex(where: { $0.id == updated.id }) {
                solo.members[index] = updated
            } else {
                solo.members.append(updated)
            }
            if self.saveTeam(solo, expectedOriginal: original) {
                self.selectProfile(updated.id)
                return nil
            }
            return self.alert ?? workspaceText("Worker konnte nicht gespeichert werden.", "Worker could not be saved.")
        }
        window.beginSheet(sheet) { [weak self] _ in self?.editor = nil }
    }

    func editTeamMember(_ id: UUID) {
        guard let team = selectedTeam, let member = team.members.first(where: { $0.id == id }) else { return }
        if team.isSolo { presentSoloEditor(editing: member) }
        else { presentEditor(for: team, focusedMember: id) }
    }

    func closeTerminals(completion: (() -> Void)? = nil) {
        drainTerminals { _ in completion?() }
    }

    /// App close and Quit share the same close receipt for each pane, including
    /// a pane already closing or waiting for the installed preparation call.
    func drainTerminals(_ complete: @escaping (Bool) -> Void) {
        discardOriginal()
        let owned = sessions
        guard drain.begin(Set(owned.values.map { $0.terminal.sessionID }), complete: complete) else { return }
        for (id, session) in owned {
            closeWindow(for: session)
            let owner = session.terminal.sessionID
            observeClose(session, id: id) { [weak self, weak session] confirmed in
                guard let self, let session else { return }
                if confirmed, self.sessions[id] === session {
                    self.sessions.removeValue(forKey: id)
                    self.hosts[id]?.show(nil)
                }
                self.drain.completed(owner, confirmed: confirmed)
            }
        }
        maximized.removeAll()
        if isViewLoaded { refresh() }
    }

    private var acceptsWork: Bool { drain.acceptsWork && admitsWorkspaceActions() }

    private func localProfile(_ session: Session) -> Bool {
        guard let team = workspace.teams.first(where: { $0.id == session.teamID }) else { return false }
        return team.members.contains { $0.id == session.member.id && $0.host == .mac }
    }

    func permitsInput(in paneID: UUID) -> Bool {
        guard acceptsWork, selectedPane?.id == paneID, let session = sessions[paneID],
              localProfile(session), !session.closing, !session.cleanupUnverified, let identity = session.lifetime.identity,
              session.terminal.processID == identity.pid, session.terminal.bridgeSessionID == identity.bridgeSessionID,
              !session.terminal.view.isHiddenOrHasHiddenAncestor,
              let window = session.terminal.view.window, window.isKeyWindow else { return false }
        return window === (session.window ?? view.window) &&
            familyTerminalHasFocus(session.terminal.view, in: window)
    }

    func permitsTerminalControl(in paneID: UUID) -> Bool {
        guard acceptsWork, let session = sessions[paneID], localProfile(session),
              !session.closing, !session.cleanupUnverified, let identity = session.lifetime.identity else { return false }
        return session.terminal.processID == identity.pid &&
            session.terminal.bridgeSessionID == identity.bridgeSessionID
    }

    func permitsWorkerInbox(in paneID: UUID, teamID: UUID, bridgeTeamID: String?) -> Bool {
        guard acceptsWork, let session = sessions[paneID], !session.closing, !session.cleanupUnverified,
              let team = workspace.teams.first(where: { $0.id == teamID }),
              team.bridgeTeamID == bridgeTeamID,
              team.members.contains(where: { $0.id == session.member.id && $0.role == .worker && $0.host == .mac }),
              let window = session.terminal.view.window else { return false }
        return window === (session.window ?? view.window)
    }

    func suspendPresentation() {
        discardOriginal()
        for session in sessions.values { session.window?.orderOut(nil) }
    }

    /// Loads the shared workspace saved by another host; the selection is kept
    /// while it still exists, as with the live file monitor.
    @discardableResult
    func reloadWorkspace() -> Bool {
        discardOriginal()
        guard acceptsWork, let current = try? store.load() else { return false }
        if current != workspace { installWorkspace(current) }
        refreshWorkspaceMonitorIfNeeded()
        return true
    }

    @discardableResult
    func saveTeam(_ team: KirOSTeam, expectedOriginal: KirOSTeam?) -> Bool {
        let current = workspace.teams.first { $0.id == team.id }
        guard current == expectedOriginal else {
            report(workspaceText(
                "Dieses Team wurde in einer anderen App geändert. Schließe den Dialog und öffne ihn erneut, um den aktuellen Stand zu bearbeiten.",
                "This team changed in another app. Close and reopen the editor to work from the current version."
            ))
            return false
        }
        let remainingPaneIDs = Set(team.layout.panes.map(\.id))
        let removed = workspace.teams.first { $0.id == team.id }?.layout.panes.filter {
            !remainingPaneIDs.contains($0.id)
        } ?? []
        guard !removed.contains(where: { sessions[$0.id]?.ended == false }) else {
            report(workspaceText("Schließe zuerst die laufenden Sitzungen dieser Teammitglieder.",
                                 "Close the running sessions for these team members first."))
            return false
        }
        let activeMembers = Set((current?.layout.panes ?? []).filter {
            sessions[$0.id]?.ended == false
        }.map(\.memberID))
        if (current?.members ?? []).contains(where: { original in
            guard activeMembers.contains(original.id),
                  let updated = team.members.first(where: { $0.id == original.id }) else {
                return false
            }
            return updated.host != original.host || updated.cli != original.cli || (original.cli != .kiros && updated.model != original.model)
        }) {
            report(workspaceText("Die laufende Sitzung kann diesen CLI- oder Modellwechsel nicht übernehmen.",
                                 "The running session cannot apply this CLI or model change."))
            return false
        }
        let switchingTeam = team.id != selectedTeam?.id
        guard commit({ draft in
            if let index = draft.teams.firstIndex(where: { $0.id == team.id }) {
                draft.teams[index] = team
            } else {
                draft.teams.append(team)
            }
            draft.selectedTeamID = team.isSolo ? nil : team.id
        }) else { return false }
        if switchingTeam {
            selectedProfileID = nil
            propertiesTab = nil
        }
        for pane in removed {
            if let session = sessions.removeValue(forKey: pane.id) { closeWindow(for: session) }
            hosts.removeValue(forKey: pane.id)?.removeFromSuperview()
            if maximized[team.id] == pane.id { maximized.removeValue(forKey: team.id) }
        }
        refresh()
        startWorkspaceMonitor()
        return true
    }

    func selectTeam(_ id: UUID?) {
        guard id != workspace.selectedTeamID else { return }
        if let id, !workspace.teams.contains(where: { $0.id == id }) { return }
        guard commit({ $0.selectedTeamID = id }) else { return }
        selectedProfileID = nil
        propertiesTab = nil
        if isViewLoaded { refresh() }
        else { onContextChanged?(selectedTeam, selectedProfile) }
        focusSelection(activateDetached: false)
    }

    @discardableResult
    func addPane(for memberID: UUID) -> UUID? {
        guard acceptsWork, let team = selectedTeam,
              team.members.contains(where: { $0.id == memberID }) else { return nil }
        if let existing = team.layout.panes.first(where: {
            $0.memberID == memberID && sessions[$0.id]?.ended == false
        }) {
            selectPane(existing.id)
            return existing.id
        }
        if let saved = team.layout.panes.first(where: { $0.memberID == memberID }) {
            startPane(saved.id)
            return saved.id
        }
        var layout = team.layout
        let pane = layout.appendPane(memberID: memberID)
        guard saveLayout(layout, for: team.id) else { return nil }
        propertiesTab = nil
        if maximized[team.id] != nil { maximized[team.id] = pane.id }
        refresh()
        startPane(pane.id)
        return pane.id
    }

    func selectPane(_ id: UUID, focus: Bool = true) {
        guard let team = selectedTeam, let pane = team.layout.panes.first(where: { $0.id == id }) else { return }
        if team.layout.selectedPaneID != id {
            var layout = team.layout
            layout.selectedPaneID = id
            guard saveLayout(layout, for: team.id) else { return }
            if maximized[team.id] != nil { maximized[team.id] = id }
            selectedProfileID = pane.memberID
            propertiesTab = nil
            refresh()
        } else if selectedProfileID != pane.memberID || propertiesTab != nil {
            selectedProfileID = pane.memberID
            propertiesTab = nil
            refresh()
        }
        if focus { focusSelection(activateDetached: true) }
    }

    func selectProfile(_ id: UUID) {
        guard acceptsWork, let team = selectedTeam, team.members.contains(where: { $0.id == id }) else { return }
        _ = view
        let changedProfile = selectedProfileID != id || propertiesTab == nil
        selectedProfileID = id
        if changedProfile {
            discardOriginal()
            propertiesTab = .overview
        }
        updateProperties()
        onContextChanged?(team, selectedProfile)
        if changedProfile { properties.focusTabs() }
    }

    private func showTerminals() {
        propertiesTab = nil
        refresh()
        focusSelection(activateDetached: false)
    }

    func startPane(_ id: UUID) {
        guard acceptsWork, let team = selectedTeam, let pane = team.layout.panes.first(where: { $0.id == id }),
              let member = member(for: pane), sessions[id]?.ended != false else { return }
        if let existing = team.layout.panes.first(where: {
            $0.id != id && $0.memberID == member.id && sessions[$0.id]?.ended == false
        }) {
            selectPane(existing.id)
            return
        }
        guard member.hasLaunchModel else {
            report(team.isSolo
                ? workspaceText("Wähle unter „Einzelworker bearbeiten“ ein Modell.", "Choose a model in Edit solo worker.")
                : workspaceText("Wähle im Teamdialog ein Modell für dieses Profil.",
                                 "Choose a model for this profile in the team editor."))
            return
        }
        selectPane(id, focus: false)
        guard selectedTeam?.id == team.id, selectedPane?.id == id else { return }
        if member.host == .server {
            if let previous = sessions[id], previous.ended {
                closeWindow(for: previous)
                sessions.removeValue(forKey: id)
                refresh()
            }
            presentServerJob(for: member) { [weak self] in
                guard let self, self.selectedTeam?.id == team.id, self.selectedPane?.id == id,
                      self.member(for: pane) == member else { return false }
                return (try? self.store.load()) == self.workspace
            }
            return
        }
        guard let terminal = makeTerminal(member, team, pane) else {
            report(launchError?() ?? workspaceText("Diese CLI ist gerade nicht verfügbar.",
                                                   "This CLI is currently unavailable."))
            return
        }
        if let old = sessions[id] { closeWindow(for: old) }
        let current = Session(terminal: terminal, member: member, teamID: team.id)
        sessions[id] = current
        terminal.onStart = { [weak self, weak current] in
            guard let self, let current, self.sessions[id] === current else { return }
            if let pid = current.terminal.processID {
                current.lifetime.recordStart(pid: pid, bridgeSessionID: current.terminal.bridgeSessionID)
            }
            self.refresh()
        }
        terminal.onProcessConfirmed = { [weak self, weak current] in
            guard let self, let current, self.sessions[id] === current, !current.closing else { return }
            self.refresh()
        }
        terminal.onExit = { [weak self, weak current] _ in
            guard let self, let current, self.sessions[id] === current else { return }
            self.observeClose(current, id: id)
        }
        terminal.onFailure = { [weak self, weak current] in
            guard let self, let current, self.sessions[id] === current else { return }
            self.report(workspaceText("Die Terminalansicht ist ausgefallen.", "The terminal view failed."))
            self.observeClose(current, id: id)
        }
        alert = nil
        refresh()
        terminal.show(focus: true)
    }

    func presentServerJob(for member: KirOSMember, stillCurrent: @escaping () -> Bool = { true }) {
        guard acceptsWork, jobSheet == nil, stillCurrent(), let parent = view.window ?? editorParentWindow?(),
              let serverJob else {
            report(workspaceText("Auftragsdialog nicht verfügbar. Profil prüfen.",
                                 "Job window unavailable. Check the profile."))
            return
        }
        let key = member.host.rawValue + "." + member.id.uuidString
        let sheet = KirOSJobSheet(member: member, transport: serverJob,
                                  pending: pendingJobs[key], remember: { [weak self] in
            self?.pendingJobs[key] = $0
        }, stillCurrent: { [weak self] in self?.acceptsWork == true && stillCurrent() })
        jobSheet = sheet
        parent.beginSheet(sheet.panel) { [weak self] _ in self?.jobSheet = nil }
        sheet.refresh()
    }

    private func observeClose(_ session: Session, id: UUID, completion: ((Bool) -> Void)? = nil) {
        guard sessions[id] === session else { completion?(false); return }
        guard session.lifetime.requestClose(completion) else { return }
        refresh()
        session.terminal.close { [weak self, weak session] status in
            guard let self, let session, self.sessions[id] === session else { return }
            let waiters = session.lifetime.finishClose(confirmed: status == 0)
            self.refresh()
            waiters.forEach { $0(status == 0) }
        }
    }

    func setLayout(_ mode: KirOSLayoutMode) {
        guard let team = selectedTeam, mode != team.layout.mode || maximized[team.id] != nil else { return }
        var layout = team.layout
        layout.mode = mode
        guard saveLayout(layout, for: team.id) else { return }
        maximized.removeValue(forKey: team.id)
        refresh()
        focusSelection(activateDetached: false)
    }

    func toggleMaximize() {
        guard let team = selectedTeam, let selectedPane else { return }
        maximized[team.id] = maximized[team.id] == selectedPane.id ? nil : selectedPane.id
        refresh()
        focusSelection(activateDetached: false)
    }

    func detachSelected() {
        guard acceptsWork, let pane = selectedPane, let session = sessions[pane.id], session.window == nil else { return }
        let terminalView = session.terminal.view
        hosts[pane.id]?.show(nil)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 760, height: 480),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = windowTitle(teamName: selectedTeam?.name ?? "", session: session)
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 350, height: 220)
        window.delegate = self
        window.contentView = terminalView
        session.window = window
        window.center()
        window.makeKeyAndOrderFront(nil)
        refresh()
        session.terminal.show(focus: true)
    }

    func reattach(_ id: UUID) {
        guard let session = sessions[id], session.window != nil else { return }
        closeWindow(for: session)
        refresh()
        if acceptsWork, selectedPane?.id == id, let owner = view.window, owner.isVisible,
           !view.isHiddenOrHasHiddenAncestor {
            owner.makeKeyAndOrderFront(nil)
            session.terminal.show(focus: true)
        }
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard let pane = sessions.first(where: { $0.value.window === sender })?.key else { return true }
        reattach(pane)
        return false
    }

    private func closeWindow(for session: Session) {
        guard let window = session.window else { return }
        session.window = nil
        window.delegate = nil
        window.contentView = NSView()
        window.close()
    }

    private func removePane(_ id: UUID, in teamID: UUID) {
        if let session = sessions[id], !session.ended {
            guard !session.closing, !session.cleanupUnverified else { return }
            observeClose(session, id: id) { [weak self] confirmed in
                if confirmed { self?.forgetPane(id, in: teamID) }
            }
        } else { forgetPane(id, in: teamID) }
    }

    private func forgetPane(_ id: UUID, in teamID: UUID) {
        guard var layout = workspace.teams.first(where: { $0.id == teamID })?.layout else { return }
        layout.removePane(id: id)
        guard saveLayout(layout, for: teamID) else { return }
        if let session = sessions.removeValue(forKey: id) { closeWindow(for: session) }
        hosts.removeValue(forKey: id)?.removeFromSuperview()
        if maximized[teamID] == id { maximized.removeValue(forKey: teamID) }
        refresh()
        if selectedTeam?.id == teamID { focusSelection(activateDetached: false) }
    }

    private func focusSelection(activateDetached: Bool) {
        guard acceptsWork, propertiesTab == nil, let selectedPane, let session = sessions[selectedPane.id] else { return }
        if let window = session.window {
            if activateDetached {
                window.makeKeyAndOrderFront(nil)
                session.terminal.show(focus: true)
            }
        } else if session.terminal.view.superview != nil {
            session.terminal.show(focus: true)
        }
    }

    private func member(for pane: KirOSPane) -> KirOSMember? {
        selectedTeam?.members.first { $0.id == pane.memberID }
    }

    private func saveLayout(_ layout: KirOSLayout, for teamID: UUID) -> Bool {
        commit { draft in
            if let index = draft.teams.firstIndex(where: { $0.id == teamID }) {
                draft.teams[index].layout = layout
            }
        }
    }

    private func commit(_ change: (inout KirOSWorkspace) -> Void) -> Bool {
        guard acceptsWork else { return false }
        let latest: KirOSWorkspace
        do {
            latest = try store.load()
        } catch {
            report(workspaceText("Gespeicherte Teams konnten nicht aktualisiert werden.",
                                "Saved teams could not be refreshed."))
            return false
        }
        refreshWorkspaceMonitorIfNeeded()
        guard latest == workspace else {
            installWorkspace(latest)
            report(workspaceText(
                "Eine andere App hat den Arbeitsbereich geändert. Der aktuelle Stand wurde geladen; prüfe ihn und wiederhole deine Änderung.",
                "Another app changed the workspace. The current version was loaded; review it and retry your change."
            ))
            return false
        }
        var draft = workspace
        change(&draft)
        do {
            try store.save(draft, expected: workspace)
            workspace = draft
            alert = nil
            startWorkspaceMonitor()
            return true
        } catch KirOSWorkspaceError.workspaceChanged {
            reloadWorkspaceFromStore()
            report(workspaceText(
                "Eine andere App hat den Arbeitsbereich während des Speicherns geändert. Der aktuelle Stand wurde geladen; prüfe ihn und wiederhole deine Änderung.",
                "Another app changed the workspace while it was being saved. The current version was loaded; review it and retry your change."
            ))
            return false
        } catch {
            report(workspaceText("Die Änderung konnte nicht gespeichert werden.",
                                 "The change could not be saved."))
            return false
        }
    }

    func reloadWorkspaceFromStore(restartMonitor: Bool = false) {
        guard drain.acceptsWork else { return }
        do {
            let latest = try store.load()
            if latest != workspace { installWorkspace(latest) }
        } catch {
            report(workspaceText("Gespeicherte Teams konnten nicht aktualisiert werden.",
                                "Saved teams could not be refreshed."))
        }
        if restartMonitor {
            restartWorkspaceMonitor()
        } else {
            refreshWorkspaceMonitorIfNeeded()
        }
    }

    private func installWorkspace(_ latest: KirOSWorkspace) {
        workspace = latest
        alert = nil
        if let selectedProfileID,
           selectedTeam?.members.contains(where: { $0.id == selectedProfileID }) != true {
            self.selectedProfileID = nil
            propertiesTab = nil
        }
        if isViewLoaded {
            refresh()
        } else {
            onContextChanged?(selectedTeam, selectedProfile)
        }
    }

    private func startWorkspaceMonitor() {
        guard workspaceMonitor == nil else { return }
        let configuredDirectory = store.url.deletingLastPathComponent()
        var directory = configuredDirectory
        var descriptor = open(directory.path, O_EVTONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
        while descriptor < 0 {
            let parent = directory.deletingLastPathComponent()
            guard parent.path != directory.path else { return }
            directory = parent
            descriptor = open(directory.path, O_EVTONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
        }
        let monitor = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: descriptor,
            eventMask: [.write, .delete, .rename],
            queue: .main
        )
        workspaceMonitorDirectory = directory
        workspaceMonitorTarget = configuredDirectory
        monitor.setEventHandler { [weak self, monitor] in
            guard let self else { return }
            let events = monitor.data
            self.reloadWorkspaceFromStore(
                restartMonitor: events.contains(.delete) || events.contains(.rename)
            )
        }
        monitor.setCancelHandler { close(descriptor) }
        workspaceMonitor = monitor
        monitor.resume()
    }

    private func refreshWorkspaceMonitorIfNeeded() {
        guard workspaceMonitor == nil || workspaceMonitorDirectory != workspaceMonitorTarget else {
            return
        }
        restartWorkspaceMonitor()
    }

    private func restartWorkspaceMonitor() {
        if let monitor = workspaceMonitor {
            monitor.setEventHandler {}
            monitor.cancel()
        }
        workspaceMonitor = nil
        workspaceMonitorDirectory = nil
        workspaceMonitorTarget = nil
        startWorkspaceMonitor()
    }

    func reportLauncherCheck(_ message: String, confirmed: Bool = false) {
        guard acceptsWork else { return }
        report(message, confirmed: confirmed)
    }

    private func report(_ message: String, confirmed: Bool = false) {
        alert = message
        statusConfirmed = confirmed
        if isViewLoaded { updateStatus() }
    }

    private func updateStatus() {
        status.stringValue = alert ?? ""
        status.isHidden = alert == nil
        status.textColor = statusConfirmed ? Palette.green : Palette.risk
    }

    private func refresh() {
        guard isViewLoaded else { return }
        let team = selectedTeam
        let panes = team?.layout.panes ?? []
        cliTabs.render(panes.compactMap { pane in
            guard let member = member(for: pane) else { return nil }
            let detail = [paneStatus(pane.id), sessions[pane.id]?.terminal.bridgeSessionID]
                .compactMap { $0 }.joined(separator: " · ")
            return (pane.id, paneTitle(pane, member: member), detail)
        }, selected: selectedPane?.id, label: workspaceText("Sitzungen", "Sessions")) {
            [weak self] in self?.selectPane($0)
        }
        updateControls()
        updateStatus()
        configurePanes()
        updateProperties()
        for profile in workspace.teams {
            for pane in profile.layout.panes {
                if let session = sessions[pane.id], let window = session.window {
                    window.title = windowTitle(teamName: profile.name, session: session)
                }
            }
        }
        onContextChanged?(team, selectedProfile)
    }

    private func windowTitle(teamName: String, session: Session) -> String {
        ["KirOS", teamName, session.member.displayName, session.terminal.bridgeSessionID]
            .compactMap { $0 }.joined(separator: " · ")
    }

    private func paneTitle(_ pane: KirOSPane, member: KirOSMember) -> String {
        let original = sessions[pane.id]?.member ?? member
        let matching = selectedTeam?.layout.panes.filter { $0.memberID == pane.memberID } ?? []
        if matching.count > 1, let index = matching.firstIndex(where: { $0.id == pane.id }) {
            return "\(original.displayName) · \(index + 1)"
        }
        return original.displayName
    }

    private func paneStatus(_ id: UUID) -> String {
        guard let session = sessions[id] else { return workspaceText("Gespeichert", "Saved") }
        if session.cleanupUnverified { return workspaceText("Sitzungsabschluss ungeklärt", "Session closure unverified") }
        if session.closing { return workspaceText("Wird beendet …", "Closing …") }
        if session.ended { return workspaceText("Beendet", "Ended") }
        if session.terminal.processID == nil { return workspaceText("Startet …", "Starting …") }
        guard session.terminal.processConfirmed else {
            return workspaceText("Prozess ungeklärt", "Process unverified")
        }
        return session.window == nil ? workspaceText("Läuft", "Running") : workspaceText("Eigenes Fenster", "Separate window")
    }

    private func updateProperties() {
        guard let tab = propertiesTab, let team = selectedTeam,
              let member = team.members.first(where: { $0.id == selectedProfileID }) else {
            propertiesTab = nil
            terminalSurface?.isHidden = false
            properties.isHidden = true
            return
        }
        var rows: [NSView]
        switch tab {
        case .overview:
            rows = [propertiesText("CLI · \(member.cli.displayName)"),
                    propertiesText(workspaceText("Ausführungsort", "Run on") + " · " + member.host.label),
                    propertiesText(workspaceText("Startmodell · \(member.launchModelLabel)",
                                                 "Launch model · \(member.launchModelLabel)")),
                    propertiesText(workspaceText("Gespeicherte Teamrolle · \(member.roleTitle)",
                                                 "Saved team role · \(member.roleTitle)"))]
            if team.isSolo {
                rows.removeLast()
                rows.append(profileStart(for: member, in: team))
            }
        case .configuration:
            if team.isSolo {
                rows = [propertiesText(workspaceText("Nächster Start · ", "Next launch · ") +
                                       "\(member.cli.displayName) · \(member.launchModelLabel)"),
                        action(workspaceText("Einzelworker bearbeiten", "Edit solo worker"), "square.and.pencil",
                               { [weak self] in self?.presentSoloEditor(editing: member) }, showsTitle: true)]
            } else {
                let edit = action(workspaceText("Team bearbeiten", "Edit team"), "square.and.pencil", { [weak self] in
                    self?.editTeamMember(member.id)
                }, showsTitle: true)
                rows = [edit]
            }
        case .sessions:
            rows = propertySessionRows(for: member, in: team)
        case .communication:
            if member.host == .server {
                rows = [propertiesText(workspaceText("Aufträge und Antworten im Serverdialog öffnen.",
                                                     "Open the server dialog for jobs and replies."))]
                break
            }
            if team.isSolo {
                rows = [propertiesText(workspaceText("Aufträge direkt im Terminal eingeben. Antworten erscheinen dort.",
                                                     "Enter tasks directly in the terminal and read replies there."))]
                break
            }
            let link = team.bridgeTeamID == nil
                ? workspaceText("KiraBridge-Teamverknüpfung fehlt.", "A KiraBridge team link is missing.")
                : workspaceText("KiraBridge-Teamverknüpfung gespeichert.", "KiraBridge team link saved.")
            rows = [propertiesText(link),
                    propertiesText(workspaceText("Der Nachrichtenstatus dieses Profils ist hier nicht verfügbar.",
                                                 "Messaging status for this profile is unavailable here."))]
        case .permissions:
            let evidence = propertiesText(workspaceText("Der Freigabestatus dieses Profils ist hier nicht verfügbar.",
                                                        "Approval status for this profile is unavailable here."))
            if let item = view.window?.toolbar?.items.first(where: { $0.itemIdentifier.rawValue == "toolbar.permissions" }),
               item.isEnabled, let selector = item.action {
                rows = [evidence, action(workspaceText("KiraBridge-Rechte öffnen", "Open KiraBridge permissions"),
                                         "lock.shield", { [weak item] in
                    guard let item, item.isEnabled else { return }
                    NSApp.sendAction(selector, to: item.target, from: item)
                }, showsTitle: true)]
            } else {
                rows = [evidence]
            }
        }
        let wake = NSButton(checkboxWithTitle: workspaceText("Kira bei Abschluss wecken",
            "Wake Kira on completion"), target: self, action: #selector(toggleKiraWake(_:)))
        wake.state = member.wakeKiraOnCompletion == true ? .on : .off
        wake.identifier = NSUserInterfaceItemIdentifier(member.id.uuidString)
        rows.append(wake)
        let key = team.id.uuidString.lowercased() + "." + member.id.uuidString.lowercased()
        properties.render(name: member.displayName, key: key, tab: tab, rows: rows,
                          teamPicker: showsTeamMenuInCenter && !usesWindowActionBar ? makeTeamPicker() : nil)
        terminalSurface?.isHidden = true
        properties.isHidden = false
    }

    @objc private func toggleKiraWake(_ sender: NSButton) {
        guard let teamID = selectedTeam?.id, let memberID = selectedProfileID,
              sender.identifier?.rawValue == memberID.uuidString else { return }
        let enabled = sender.state == .on
        let saved = commit { draft in
            guard let t = draft.teams.firstIndex(where: { $0.id == teamID }),
                  let m = draft.teams[t].members.firstIndex(where: { $0.id == memberID }) else { return }
            draft.teams[t].members[m].wakeKiraOnCompletion = enabled
        }
        if !saved { updateProperties() }
    }

    private func propertiesText(_ title: String) -> NSTextField {
        let field = NSTextField(wrappingLabelWithString: title)
        field.font = .systemFont(ofSize: 13)
        field.textColor = Palette.accent
        return field
    }

    private func propertySessionRows(for member: KirOSMember, in team: KirOSTeam) -> [NSView] {
        if member.host == .server { return [profileStart(for: member, in: team)] }
        let panes = team.layout.panes.filter { $0.memberID == member.id }
        var rows: [NSView] = []
        if panes.isEmpty {
            rows.append(propertiesText(workspaceText("Keine eigenen Sitzungen in diesem Arbeitsbereich.",
                                                     "No owned sessions in this workspace.")))
        }
        for pane in panes {
            let identity = sessions[pane.id]?.terminal.bridgeSessionID
            let detail = [paneTitle(pane, member: member), paneStatus(pane.id), identity]
                .compactMap { $0 }.joined(separator: " · ")
            rows.append(action(detail, "terminal", { [weak self] in
                self?.selectPane(pane.id)
            }, showsTitle: true))
        }
        rows.append(profileStart(for: member, in: team))
        return rows
    }

    private func profileStart(for member: KirOSMember, in team: KirOSTeam) -> NSButton {
        let title = member.host == .server ? workspaceText("Serverauftrag öffnen", "Open server job")
                               : team.isSolo ? workspaceText("Starten", "Start")
                               : workspaceText("Neue Sitzung", "New session")
        let start = action(title, "plus", { [weak self] in
            guard let self, self.selectedTeam == team, self.selectedProfile == member,
                  self.propertiesTab == .sessions || (team.isSolo && self.propertiesTab == .overview)
            else { return }
            guard (try? self.store.load()) == self.workspace else {
                self.reloadWorkspaceFromStore()
                self.report(workspaceText("Das Team wurde geändert. Lies die aktuelle Zuordnung erneut.",
                                          "The team changed. Read the current profile again."))
                return
            }
            self.addPane(for: member.id)
        }, showsTitle: true)
        if let model = member.model, !model.isEmpty {
            let input = [member.cli.rawValue, member.role.rawValue, model].joined(separator: "\0")
            let signature = SHA256.hash(data: Data(input.utf8)).map { String(format: "%02x", $0) }.joined()
            let key = team.id.uuidString.lowercased() + "." + member.id.uuidString.lowercased()
            start.setAccessibilityIdentifier("kiros.start.\(key).\(signature)")
        }
        return start
    }

    private func action(_ title: String, _ symbol: String, _ handler: @escaping () -> Void,
                        showsTitle: Bool = false) -> NSButton {
        let button = KirOSActionButton(title: title, symbol: symbol, showsTitle: showsTitle, handler: handler)
        button.heightAnchor.constraint(equalToConstant: 26).isActive = true
        return button
    }

    private func showServerAgents() {
        guard let serverJob, let parent = view.window ?? editorParentWindow?(), parent.attachedSheet == nil else { return }
        let sheet = NSAlert()
        sheet.messageText = workspaceText("Server-Agenten", "Server agents")
        sheet.informativeText = workspaceText("Team · Profil · CLI · Modell · Profilstatus (keine Arbeitsbestätigung)",
                                              "Team · Profile · CLI · Model · Profile status (not proof of work)")
        let output = NSTextView(frame: NSRect(x: 0, y: 0, width: 510, height: 190))
        output.isEditable = false
        output.drawsBackground = false
        output.font = .systemFont(ofSize: 13)
        output.string = workspaceText("Server wird abgefragt …", "Reading server inventory …")
        let scroll = NSScrollView(frame: output.frame)
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.documentView = output
        sheet.accessoryView = scroll
        sheet.addButton(withTitle: workspaceText("Schließen", "Close"))
        sheet.beginSheetModal(for: parent)
        serverJob(["agents", "server"], nil) { data in
            guard let data, let rows = try? JSONDecoder().decode([String: [String]].self, from: data)["agents"] else {
                output.string = workspaceText("Serverinventar nicht verfügbar.", "Server inventory unavailable.")
                return
            }
            output.string = rows.isEmpty ? workspaceText("Keine bestätigten Profile.", "No confirmed profiles.")
                                        : rows.joined(separator: "\n\n")
        }
    }

    private func updateControls() {
        if let original, originalTeamID != original.teamID || propertiesTab != nil { discardOriginal() }
        clear(launchTools)
        clear(cliTools)
        launchTools.isHidden = !showsTeamMenuInCenter && selectedTeam?.members.isEmpty != false
        cliTools.isHidden = selectedTeam == nil
        if showsTeamMenuInCenter { launchTools.addArrangedSubview(makeTeamPicker()) }
        if let serverJob {
            launchTools.isHidden = false
            launchTools.addArrangedSubview(action(workspaceText("API-Profil", "API profile"),
                "key", { [weak self] in
                    guard let self, let parent = self.view.window ?? self.editorParentWindow?(),
                          parent.attachedSheet == nil else { return }
                    KirOSAccountSheet(serverJob).show(parent)
                }, showsTitle: true))
            launchTools.addArrangedSubview(action(workspaceText("Server-Agenten", "Server agents"),
                "server.rack", { [weak self] in self?.showServerAgents() }, showsTitle: true))
        }
        if let manageHousekeeper {
            launchTools.isHidden = false
            launchTools.addArrangedSubview(action(workspaceText("Hausmeister", "Housekeeper"),
                "wrench.and.screwdriver", manageHousekeeper, showsTitle: true))
        }
        guard let team = selectedTeam else { return }
        if !team.members.isEmpty { launchTools.addArrangedSubview(newSessionMenu(for: team)) }
        if originalTeamID != nil {
            launchTools.isHidden = false
            let title = original == nil ? workspaceText("Codex-Original", "Codex original")
                                        : workspaceText("Original schließen", "Close original")
            let toggle = action(title, original == nil ? "eye" : "eye.slash",
                                { [weak self] in self?.toggleOriginal() }, showsTitle: true)
            toggle.refusesFirstResponder = true
            launchTools.addArrangedSubview(toggle)
        }
        if selectedPane != nil, let checkInstalledLauncher {
            launchTools.addArrangedSubview(action(workspaceText("Launcher prüfen", "Check launcher"),
                                                  "checkmark.shield", checkInstalledLauncher, showsTitle: true))
        }
        let layout = NSPopUpButton()
        layout.controlSize = .small
        layout.setAccessibilityLabel(workspaceText("Terminalanordnung", "Terminal layout"))
        for mode in KirOSLayoutMode.allCases { layout.addItem(withTitle: mode.title) }
        layout.selectItem(withTitle: team.layout.mode.title)
        layout.target = self
        layout.action = #selector(chooseLayout(_:))
        cliTools.addArrangedSubview(layout)
        guard let pane = selectedPane else { return }
        let isMaximized = maximized[team.id] == pane.id
        cliTools.addArrangedSubview(action(isMaximized ? workspaceText("Maximieren beenden", "Restore layout")
            : workspaceText("Terminal maximieren", "Maximize terminal"),
            isMaximized ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right", { [weak self] in
                self?.toggleMaximize()
            }))
        if let session = sessions[pane.id] {
            if let identity = session.terminal.bridgeSessionID {
                let button = action(workspaceText("Sitzungskennung kopieren", "Copy session ID"), "doc.on.doc", {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(identity, forType: .string)
                })
                button.toolTip = "\(workspaceText("Sitzungskennung kopieren", "Copy session ID")) · \(identity)"
                cliTools.addArrangedSubview(button)
            }
            if session.ended {
                cliTools.addArrangedSubview(action(workspaceText("Sitzung neu starten", "Restart session"), "play", { [weak self] in
                    self?.startPane(pane.id)
                }))
            }
            let isDetached = session.window != nil
            cliTools.addArrangedSubview(action(isDetached ? workspaceText("Terminal einkoppeln", "Reattach terminal")
                : workspaceText("Terminal auskoppeln", "Detach terminal"), isDetached ? "arrow.down.left.square"
                : "arrow.up.right.square", { [weak self] in
                    if isDetached { self?.reattach(pane.id) } else { self?.detachSelected() }
                }))
        }
        let close = action(workspaceText("CLI-Tab schließen", "Close CLI tab"), "xmark", { [weak self] in
            self?.requestRemovePane(pane.id)
        })
        close.isEnabled = sessions[pane.id]?.closing != true && sessions[pane.id]?.cleanupUnverified != true
        cliTools.addArrangedSubview(close)
    }

    @objc private func chooseLayout(_ sender: NSPopUpButton) {
        let index = sender.indexOfSelectedItem
        guard KirOSLayoutMode.allCases.indices.contains(index) else { return }
        setLayout(KirOSLayoutMode.allCases[index])
    }

    private func clear(_ stack: NSStackView) {
        for child in stack.arrangedSubviews {
            stack.removeArrangedSubview(child)
            child.removeFromSuperview()
        }
    }

    private func newSessionMenu(for team: KirOSTeam) -> NSPopUpButton {
        let button = NSPopUpButton(frame: .zero, pullsDown: true)
        let label = workspaceText("Neue Sitzung", "New session")
        button.addItem(withTitle: label)
        button.setAccessibilityLabel(label)
        button.controlSize = .small
        let members = team.members
        let preferred = selectedProfile?.id
        let ordered = members.filter { $0.id == preferred } + members.filter { $0.id != preferred }
        for member in ordered {
            let title = member.name.isEmpty ? member.profileDetail : member.name + " · " + member.profileDetail
            let item = NSMenuItem(title: title, action: #selector(startMember(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = member.id
            button.menu?.addItem(item)
        }
        return button
    }

    @objc private func startMember(_ sender: NSMenuItem) {
        if let id = sender.representedObject as? UUID { addPane(for: id) }
    }

    private func makeTeamPicker() -> NSButton {
        let title = workspace.teamChoices.first { $0.id == selectedTeam?.id }?.title
            ?? workspaceText("Einzelworker · Team wählen", "Solo worker · Choose team")
        let button = NSButton(title: title, target: self, action: #selector(showTeamMenu(_:)))
        button.image = NSImage(systemSymbolName: "chevron.down", accessibilityDescription: nil)
        button.imagePosition = .imageTrailing
        button.controlSize = .small
        button.lineBreakMode = .byTruncatingTail
        button.setAccessibilityLabel(workspaceText("Team wählen", "Choose team"))
        button.setAccessibilityValue(title)
        button.toolTip = title
        button.widthAnchor.constraint(lessThanOrEqualToConstant: 210).isActive = true
        button.heightAnchor.constraint(equalToConstant: 26).isActive = true
        let menu = NSMenu()
        let noTeam = NSMenuItem(title: workspaceText("Einzelmodus", "Single-user mode"), action: #selector(chooseTeam(_:)), keyEquivalent: "")
        noTeam.target = self
        noTeam.state = isSolo ? .on : .off
        menu.addItem(noTeam)
        if let solo = workspace.teams.first(where: \.isSolo), !solo.members.isEmpty {
            let item = NSMenuItem(title: workspaceText("Einzelworker wählen", "Choose solo worker"),
                                  action: nil, keyEquivalent: "")
            let profiles = NSMenu()
            for member in solo.members {
                let profile = NSMenuItem(title: member.displayName + " · " + member.launchModelLabel,
                                         action: #selector(chooseSoloProfile(_:)), keyEquivalent: "")
                profile.target = self
                profile.representedObject = member.id
                profiles.addItem(profile)
            }
            item.submenu = profiles
            menu.addItem(item)
        }
        for choice in workspace.teamChoices {
            let item = NSMenuItem(title: choice.title, action: #selector(chooseTeam(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = choice.id
            item.state = choice.id == selectedTeam?.id ? .on : .off
            menu.addItem(item)
        }
        menu.addItem(.separator())
        func add(_ title: String, _ action: Selector) {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
            item.target = self
            menu.addItem(item)
        }
        add(workspaceText("Neues Team", "New team"), #selector(createTeam))
        if isSolo {
            add(workspaceText("Worker hinzufügen", "Add worker"), #selector(addSoloWorker))
        } else {
            add(workspaceText("Team bearbeiten", "Edit team"), #selector(editSelectedTeam))
        }
        button.menu = menu
        return button
    }

    @objc private func showTeamMenu(_ sender: NSButton) {
        sender.menu?.popUp(positioning: nil, at: .zero, in: sender)
    }

    @objc private func chooseSoloProfile(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? UUID else { return }
        selectTeam(nil)
        if isSolo { selectProfile(id) }
    }

    @objc private func chooseTeam(_ sender: NSMenuItem) {
        selectTeam(sender.representedObject as? UUID)
    }

    private func requestRemovePane(_ id: UUID) {
        guard let teamID = selectedTeam?.id else { return }
        guard sessions[id]?.ended == false, let window = view.window else { removePane(id, in: teamID); return }
        let confirmation = NSAlert()
        confirmation.messageText = workspaceText("Sitzung beenden?", "End session?")
        confirmation.informativeText = workspaceText("Das Terminal und sein CLI-Prozess werden geschlossen.",
                                                     "The terminal and its CLI process will close.")
        confirmation.addButton(withTitle: workspaceText("Sitzung beenden", "End session"))
        confirmation.addButton(withTitle: workspaceText("Abbrechen", "Cancel"))
        confirmation.beginSheetModal(for: window) { [weak self] response in
            if response == .alertFirstButtonReturn { self?.removePane(id, in: teamID) }
        }
    }

    private func presentEditor(for team: KirOSTeam?, focusedMember: UUID? = nil) {
        guard acceptsWork, editor == nil, let window = view.window ?? editorParentWindow?() else { return }
        let protected = Set((team?.layout.panes ?? []).filter { sessions[$0.id]?.ended == false }.map(\.memberID))
        let editor = KirOSTeamEditor(team: team, running: protected, focusedMember: focusedMember,
                                     readModels: readTeamModels)
        let original = team
        self.editor = editor
        editor.onSave = { [weak self] team in
            guard let self, self.acceptsWork else {
                return workspaceText("Das Team konnte nicht gespeichert werden.", "The team could not be saved.")
            }
            if self.saveTeam(team, expectedOriginal: original) { return nil }
            return self.alert ?? workspaceText("Das Team konnte nicht gespeichert werden.",
                                               "The team could not be saved.")
        }
        guard let sheet = editor.window else { self.editor = nil; return }
        window.beginSheet(sheet) { [weak self] _ in self?.editor = nil }
    }
}

private enum KirOSPropertiesTab: Int, CaseIterable {
    case overview, configuration, sessions, communication, permissions

    var title: String {
        switch self {
        case .overview: return workspaceText("Übersicht", "Overview")
        case .configuration: return workspaceText("Konfiguration", "Configuration")
        case .sessions: return workspaceText("Sitzungen", "Sessions")
        case .communication: return workspaceText("Kommunikation", "Communication")
        case .permissions: return workspaceText("Berechtigungen", "Permissions")
        }
    }
}

private final class KirOSProfileProperties: SurfaceView {
    private let title = NSTextField(labelWithString: "")
    private let tabs = NSSegmentedControl(labels: KirOSPropertiesTab.allCases.map(\.title), trackingMode: .selectOne,
                                          target: nil, action: nil)
    private let rows = NSStackView()
    private let scroll = NSScrollView()
    private let back: KirOSActionButton
    private let navigation = NSStackView()
    private var teamPicker: NSButton?
    private let onTab: (KirOSPropertiesTab) -> Void
    private var displayedTab: KirOSPropertiesTab?

    init(back onBack: @escaping () -> Void, onTab: @escaping (KirOSPropertiesTab) -> Void) {
        back = KirOSActionButton(title: "", symbol: "chevron.left", showsTitle: true, handler: onBack)
        self.onTab = onTab
        super.init(frame: .zero)
        title.font = .systemFont(ofSize: 20, weight: .semibold)
        title.textColor = Palette.accent
        title.lineBreakMode = .byTruncatingTail
        tabs.target = self
        tabs.action = #selector(tabChosen)
        tabs.segmentStyle = .rounded
        tabs.controlSize = .regular
        navigation.orientation = .horizontal
        navigation.alignment = .centerY
        navigation.spacing = 8
        navigation.addArrangedSubview(back)
        for item in [tabs, title, navigation, scroll] as [NSView] { item.translatesAutoresizingMaskIntoConstraints = false }
        let document = SurfaceView()
        document.translatesAutoresizingMaskIntoConstraints = false
        scroll.documentView = document
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        rows.translatesAutoresizingMaskIntoConstraints = false
        rows.orientation = .vertical
        rows.alignment = .leading
        rows.spacing = 12
        document.addSubview(rows)
        for item in [navigation, title, tabs, scroll] as [NSView] { addSubview(item) }
        NSLayoutConstraint.activate([
            navigation.topAnchor.constraint(equalTo: topAnchor, constant: 12),
            navigation.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 6),
            navigation.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
            title.topAnchor.constraint(equalTo: navigation.bottomAnchor, constant: 14),
            title.leadingAnchor.constraint(equalTo: navigation.leadingAnchor),
            title.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
            tabs.topAnchor.constraint(equalTo: title.bottomAnchor, constant: 12),
            tabs.leadingAnchor.constraint(equalTo: navigation.leadingAnchor),
            tabs.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
            scroll.topAnchor.constraint(equalTo: tabs.bottomAnchor, constant: 12),
            scroll.leadingAnchor.constraint(equalTo: navigation.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -6),
            scroll.bottomAnchor.constraint(equalTo: bottomAnchor),
            document.widthAnchor.constraint(equalTo: scroll.contentView.widthAnchor),
            rows.topAnchor.constraint(equalTo: document.topAnchor, constant: 6),
            rows.leadingAnchor.constraint(equalTo: document.leadingAnchor),
            rows.trailingAnchor.constraint(equalTo: document.trailingAnchor),
            rows.bottomAnchor.constraint(equalTo: document.bottomAnchor, constant: -6),
        ])
    }

    required init?(coder: NSCoder) { nil }

    @objc private func tabChosen() {
        if let tab = KirOSPropertiesTab(rawValue: tabs.selectedSegment) { onTab(tab) }
    }

    func focusTabs() { window?.makeFirstResponder(tabs) }

    func render(name: String, key: String, tab: KirOSPropertiesTab, rows newRows: [NSView],
                teamPicker: NSButton?) {
        let isNewTab = displayedTab != tab || title.stringValue != name
        displayedTab = tab
        title.stringValue = name
        let backTitle = workspaceText("Zurück zu den Terminals", "Back to terminals")
        back.title = backTitle
        back.setAccessibilityLabel(backTitle)
        back.toolTip = backTitle
        if let previous = self.teamPicker {
            navigation.removeArrangedSubview(previous)
            previous.removeFromSuperview()
        }
        self.teamPicker = teamPicker
        if let teamPicker { navigation.addArrangedSubview(teamPicker) }
        tabs.setAccessibilityLabel(workspaceText("Profileigenschaften", "Profile properties"))
        tabs.setAccessibilityIdentifier("kiros.profile-tabs." + key)
        for item in KirOSPropertiesTab.allCases { tabs.setLabel(item.title, forSegment: item.rawValue) }
        tabs.selectedSegment = tab.rawValue
        for row in rows.arrangedSubviews {
            rows.removeArrangedSubview(row)
            row.removeFromSuperview()
        }
        for row in newRows {
            rows.addArrangedSubview(row)
            if let label = row as? NSTextField { label.widthAnchor.constraint(equalTo: rows.widthAnchor).isActive = true }
        }
        if isNewTab {
            scroll.contentView.scroll(to: .zero)
            scroll.reflectScrolledClipView(scroll.contentView)
        }
    }
}

private extension KirOSLayoutMode {
    var title: String {
        switch self {
        case .single: return workspaceText("Einzeln", "Single")
        case .grid: return workspaceText("Raster", "Grid")
        case .horizontal: return workspaceText("Nebeneinander", "Side by side")
        case .vertical: return workspaceText("Untereinander", "Stacked")
        case .free: return workspaceText("Frei anordnen", "Free arrangement")
        }
    }
}

/// A transient grid cell, never a saved pane, terminal, member or message recipient.
@MainActor
private final class KirOSOriginal {
    struct Frame: Decodable {
        struct Line: Decodable {
            enum Phase: String, Decodable { case commentary, finalAnswer = "final_answer" }
            let phase: Phase
            let text: String
        }
        let selection: String
        let directory: String?
        let thread: UUID
        let session: UUID
        let state: String
        let lines: [Line]
    }

    let teamID: UUID
    var directory: String?
    let host = KirOSPaneView()
    private let scroll = NSTextView.scrollableTextView()
    private var text: NSTextView? { scroll.documentView as? NSTextView }
    private var heading: String { workspaceText("Codex-Original · Nur Lesen", "Codex original · Read only") }

    init(teamID: UUID) {
        self.teamID = teamID
        text?.isEditable = false
        text?.isSelectable = false
        text?.isRichText = false
        text?.allowsUndo = false
        text?.isAutomaticLinkDetectionEnabled = false
        text?.isAutomaticDataDetectionEnabled = false
        text?.isAutomaticTextCompletionEnabled = false
        text?.isContinuousSpellCheckingEnabled = false
        text?.isGrammarCheckingEnabled = false
        text?.font = .systemFont(ofSize: 13)
        text?.textContainerInset = NSSize(width: 10, height: 8)
        text?.drawsBackground = false
        scroll.drawsBackground = false
        host.setFreeControls(false)
        beginReading()
    }

    private func display(_ status: String, _ body: String) {
        host.configure(title: heading, status: status, selected: false)
        if scroll.superview != nil && !scroll.translatesAutoresizingMaskIntoConstraints {
            scroll.removeFromSuperview()
            scroll.translatesAutoresizingMaskIntoConstraints = true
        }
        host.show(scroll)
        if text?.string != body {
            text?.string = body
            text?.scrollToEndOfDocument(nil)
        }
    }

    func unknown() {
        display(workspaceText("Unbekannt", "Unknown"),
                workspaceText("Keine bestätigte lokale Bindung. Ansicht schließen und erneut wählen.",
                              "No verified local binding. Close this view and select again."))
    }

    func offer(_ frame: Frame, choose: @escaping () -> Void) {
        host.configure(title: heading, status: workspaceText("Auswahl", "Selection"), selected: false)
        let thread = "Thread\n" + frame.thread.uuidString.lowercased()
        let session = workspaceText("Sitzung", "Session") + "\n" + frame.session.uuidString.lowercased()
        let panel = NSView()
        let button = KirOSActionButton(title: workspaceText("Original anzeigen", "Show original"),
                                       symbol: "eye", showsTitle: true, handler: choose)
        button.refusesFirstResponder = true
        text?.string = thread + "\n\n" + session
        host.show(panel)
        for child in [scroll as NSView, button] {
            child.translatesAutoresizingMaskIntoConstraints = false
            panel.addSubview(child)
        }
        NSLayoutConstraint.activate([
            scroll.topAnchor.constraint(equalTo: panel.topAnchor),
            scroll.leadingAnchor.constraint(equalTo: panel.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: panel.trailingAnchor),
            scroll.bottomAnchor.constraint(equalTo: button.topAnchor, constant: -4),
            button.centerXAnchor.constraint(equalTo: panel.centerXAnchor),
            button.bottomAnchor.constraint(equalTo: panel.bottomAnchor, constant: -6),
        ])
    }

    func beginReading() {
        display(workspaceText("Prüfung läuft", "Checking"), "")
    }

    func render(_ frame: Frame) {
        let state = frame.state == "active" ? workspaceText("Aktiv", "Active") : workspaceText("Inaktiv", "Idle")
        let blocks = frame.lines.map { line in
            let kind = line.phase == .commentary ? workspaceText("Fortschritt", "Progress") : workspaceText("Antwort", "Answer")
            return kind + "\n" + line.text
        }
        let body = blocks.isEmpty ? workspaceText("Keine öffentliche Antwort in dieser Runde.",
                                                   "No public response in this turn.") : blocks.joined(separator: "\n\n")
        display(state, "Thread " + frame.thread.uuidString.lowercased() + "\n\n" + body)
    }

    func clear() {
        text?.string = ""
        host.show(nil)
        host.removeFromSuperview()
    }
}

extension KirOSWorkspaceController {
    private var originalTeamID: UUID? {
        guard let team = selectedTeam, [.grid, .horizontal].contains(team.layout.mode),
              maximized[team.id] == nil, readOriginal != nil else { return nil }
        return team.id
    }

    private func discardOriginal() {
        original?.clear()
        original = nil
    }

    private func toggleOriginal() {
        guard acceptsWork, let teamID = originalTeamID else { return }
        if original != nil {
            discardOriginal()
            updateControls()
            configurePanes()
            return
        }
        let cell = KirOSOriginal(teamID: teamID)
        original = cell
        updateControls()
        configurePanes()
        refreshOriginal(cell, selected: nil)
    }

    private func stillSelected(_ cell: KirOSOriginal) -> Bool {
        original === cell && acceptsWork && originalTeamID == cell.teamID && propertiesTab == nil &&
            canvas.window != nil && !canvas.isHiddenOrHasHiddenAncestor && (try? store.load()) == workspace
    }

    private func refreshOriginal(_ cell: KirOSOriginal, selected: KirOSOriginal.Frame?) {
        guard original === cell else { return }
        guard stillSelected(cell), let readOriginal else { cell.unknown(); return }
        var arguments = [cell.teamID.uuidString.lowercased()]
        if let selected {
            arguments.append(selected.selection)
            if let directory = cell.directory { arguments.append(directory) }
        }
        readOriginal(arguments) { [weak self, weak cell] data in
            guard let self, let cell, self.original === cell else { return }
            guard self.stillSelected(cell), let data,
                  let frame = try? JSONDecoder().decode(KirOSOriginal.Frame.self, from: data),
                  frame.selection.count == 64,
                  frame.lines.count <= 12 else { cell.unknown(); return }
            guard let selected else {
                guard frame.state == "candidate", frame.lines.isEmpty else { cell.unknown(); return }
                cell.offer(frame) { [weak self, weak cell] in
                    guard let self, let cell, self.original === cell else { return }
                    guard self.stillSelected(cell) else { cell.unknown(); return }
                    cell.beginReading()
                    self.refreshOriginal(cell, selected: frame)
                }
                return
            }
            guard frame.selection == selected.selection, frame.thread == selected.thread,
                  frame.session == selected.session, ["active", "idle"].contains(frame.state),
                  let directory = frame.directory, directory.count == 64,
                  cell.directory == nil || cell.directory == directory else { cell.unknown(); return }
            cell.directory = directory
            cell.render(frame)
            DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self, weak cell] in
                guard let self, let cell else { return }
                self.refreshOriginal(cell, selected: selected)
            }
        }
    }
}

extension KirOSWorkspaceController {
    private var displayedPanes: [KirOSPane] {
        guard let team = selectedTeam else { return [] }
        if let one = maximized[team.id] ?? (team.layout.mode == .single ? team.layout.selectedPaneID : nil) {
            return team.layout.panes.filter { $0.id == one }
        }
        return team.layout.panes
    }

    private func configurePanes() {
        let panes = displayedPanes
        let displayed = Set(panes.map(\.id))
        for (id, host) in hosts where !displayed.contains(id) { host.removeFromSuperview() }
        canvasMessage?.removeFromSuperview()
        canvasMessage = nil
        if panes.isEmpty && original == nil {
            if isSolo {
                showEmpty(selectedTeam?.members.isEmpty != false
                    ? workspaceText("Starte ohne Team oder Koordinator.", "Work without a team or coordinator.")
                    : workspaceText("Einzelworker unter „Neue Sitzung“ starten.", "Start a solo worker under New session."))
            } else if let team = selectedTeam {
                let hint = team.members.isEmpty
                    ? workspaceText("Mitglieder über „Team bearbeiten“ hinzufügen.", "Add members under Edit team.")
                    : workspaceText("Mitglied unter „Neue Sitzung“ starten.", "Start a member under New session.")
                showEmpty(team.name + " · " + hint)
            }
        }
        if let original, original.host.superview !== canvas { canvas.addSubview(original.host) }
        for pane in panes {
            guard let member = member(for: pane) else { continue }
            let id = pane.id
            let host = hosts[id] ?? KirOSPaneView()
            hosts[id] = host
            if host.superview !== canvas { canvas.addSubview(host) }
            let session = sessions[id]
            let state = [paneStatus(id), session?.terminal.bridgeSessionID].compactMap { $0 }.joined(separator: " · ")
            host.configure(title: paneTitle(pane, member: member), status: state, selected: selectedPane?.id == id)
            host.header.onClick = { [weak self] in self?.selectPane(id) }
            if session?.window != nil {
                host.showPlaceholder(title: workspaceText("Terminal ist ausgekoppelt", "Terminal is detached"),
                                     action: workspaceText("Einkoppeln", "Reattach"), symbol: "arrow.down.left.square") {
                    [weak self] in self?.reattach(id)
                }
            } else if member.host == .server && session?.ended != false {
                host.showPlaceholder(title: member.cli.displayName + " · Server",
                                     action: workspaceText("Serverauftrag öffnen", "Open server job"), symbol: "server.rack") {
                    [weak self] in self?.startPane(id)
                }
            } else if let session {
                host.show(session.terminal.view)
            } else {
                host.showPlaceholder(title: workspaceText("Gespeicherte CLI-Sitzung", "Saved CLI session"),
                                     action: workspaceText("Sitzung starten", "Start session"), symbol: "play") {
                    [weak self] in self?.startPane(id)
                }
            }
            let free = selectedTeam.map { $0.layout.mode == .free && maximized[$0.id] == nil } ?? false
            host.setFreeControls(free)
            host.header.onDrag = free ? { [weak self] in self?.dragPane(id, by: $0, resize: false, finished: $1) } : nil
            host.resizeHandle.onDrag = free ? { [weak self] in self?.dragPane(id, by: $0, resize: true, finished: $1) } : nil
        }
        if selectedTeam?.layout.mode == .free, let selected = selectedPane,
           displayed.contains(selected.id), let host = hosts[selected.id], canvas.subviews.last !== host {
            canvas.addSubview(host, positioned: .above, relativeTo: nil)
        }
        let layout = selectedTeam?.layout
        let vertical = layout?.mode == .vertical
        let split = vertical || layout?.mode == .horizontal
        let count = split ? max(0, panes.count - 1) : 0
        if splitHandles.count != count {
            splitHandles.forEach { $0.removeFromSuperview() }
            splitHandles = (0..<count).map { _ in KirOSDragRegion() }
        }
        for (index, handle) in splitHandles.enumerated() {
            handle.dragCursor = vertical ? .resizeUpDown : .resizeLeftRight
            handle.onDrag = { [weak self] in self?.dragDivider(at: index, by: $0, finished: $1) }
            canvas.addSubview(handle, positioned: .above, relativeTo: nil)
        }
        placePanes()
    }

    private func showEmpty(_ message: String) {
        var buttons: [NSButton] = []
        if isSolo {
            buttons.append(action(workspaceText("Einzelworker hinzufügen", "Add solo worker"),
                "person.badge.plus", { [weak self] in self?.addSoloWorker() }, showsTitle: true))
            buttons.append(action(workspaceText("Neues Team", "New team"),
                "person.2", { [weak self] in self?.createTeam() }, showsTitle: true))
        } else {
            buttons.append(action(workspaceText("Team bearbeiten", "Edit team"),
                "square.and.pencil", { [weak self] in self?.editSelectedTeam() }, showsTitle: true))
        }
        let notice = FamilyMainNotice(message: message, actions: buttons)
        canvas.addSubview(notice)
        canvasMessage = notice
    }

    private func placePanes() {
        let bounds = canvas.bounds
        canvasMessage?.frame = bounds
        guard let team = selectedTeam else { return }
        let layout = dragPreview ?? team.layout
        let panes = displayedPanes.compactMap { visible in layout.panes.first { $0.id == visible.id } }
        guard !panes.isEmpty || original != nil else { return }
        if maximized[team.id] != nil || layout.mode == .single {
            hosts[panes[0].id]?.frame = bounds
        } else if layout.mode == .free {
            for pane in panes { hosts[pane.id]?.frame = pane.frame.inBounds(bounds) }
        } else if layout.mode == .grid {
            let count = panes.count + (original == nil ? 0 : 1)
            let columns = Int(ceil(sqrt(Double(count))))
            let rows = (count + columns - 1) / columns
            let spacing: CGFloat = 6
            let width = max(0, (bounds.width - CGFloat(columns - 1) * spacing) / CGFloat(columns))
            let height = max(0, (bounds.height - CGFloat(rows - 1) * spacing) / CGFloat(rows))
            func cell(_ index: Int) -> NSRect {
                NSRect(x: CGFloat(index % columns) * (width + spacing),
                       y: CGFloat(index / columns) * (height + spacing), width: width, height: height)
            }
            for (index, pane) in panes.enumerated() { hosts[pane.id]?.frame = cell(index) }
            original?.host.frame = cell(panes.count)
        } else if layout.mode == .horizontal, let original {
            // Keep the entire split axis for existing terminals and their dividers.
            let gap = panes.isEmpty ? 0 : min(6, bounds.height / 10)
            let available = bounds.height - gap
            let height = panes.isEmpty ? available : min(300, available * 0.4)
            let terminals = NSRect(x: 0, y: 0, width: bounds.width, height: available - height)
            placeSplit(panes, in: terminals, vertical: false)
            original.host.frame = NSRect(x: 0, y: terminals.maxY + gap,
                                         width: bounds.width, height: height)
        } else {
            placeSplit(panes, in: bounds, vertical: layout.mode == .vertical)
        }
    }

    private func placeSplit(_ panes: [KirOSPane], in bounds: NSRect, vertical: Bool) {
        let gap: CGFloat = 6
        let axis = vertical ? bounds.height : bounds.width
        let available = max(0, axis - CGFloat(panes.count - 1) * gap)
        let weights = splitWeights(panes, vertical: vertical)
        let total = weights.reduce(0, +)
        var position: CGFloat = 0
        for (index, pane) in panes.enumerated() {
            let length = available * weights[index] / total
            hosts[pane.id]?.frame = axisRect(position: position, length: length, bounds: bounds, vertical: vertical)
            position += length
            if splitHandles.indices.contains(index) {
                splitHandles[index].frame = axisRect(position: position, length: gap, bounds: bounds, vertical: vertical)
            }
            position += gap
        }
    }

    private func axisRect(position: CGFloat, length: CGFloat, bounds: NSRect, vertical: Bool) -> NSRect {
        vertical ? NSRect(x: 0, y: position, width: bounds.width, height: length)
                 : NSRect(x: position, y: 0, width: length, height: bounds.height)
    }

    private func splitWeights(_ panes: [KirOSPane], vertical: Bool) -> [Double] {
        let values = panes.map { vertical ? $0.verticalWeight : $0.horizontalWeight }
        let largest = values.max() ?? 1
        return values.map { max($0 / largest, 1e-6) }
    }

    private func dragDivider(at index: Int, by delta: NSPoint, finished: Bool) {
        guard let team = selectedTeam else { return }
        var layout = team.layout
        let vertical = layout.mode == .vertical
        let weights = splitWeights(layout.panes, vertical: vertical)
        guard weights.indices.contains(index + 1) else { return }
        let axis = vertical ? canvas.bounds.height : canvas.bounds.width
        let available = axis - CGFloat(weights.count - 1) * 6
        guard available > 0 else { return }
        let total = weights.reduce(0, +)
        let pair = weights[index] + weights[index + 1]
        let minimum = min((vertical ? 80.0 : 132.0) * total / available, pair / 2)
        let movement = (vertical ? delta.y : delta.x) * total / available
        let first = min(max(weights[index] + movement, minimum), pair - minimum)
        for ix in layout.panes.indices {
            let weight = ix == index ? first : ix == index + 1 ? pair - first : weights[ix]
            if vertical { layout.panes[ix].verticalWeight = weight }
            else { layout.panes[ix].horizontalWeight = weight }
        }
        updateDrag(layout, teamID: team.id, finished: finished)
    }

    private func dragPane(_ id: UUID, by delta: NSPoint, resize: Bool, finished: Bool) {
        guard let team = selectedTeam, canvas.bounds.width > 0, canvas.bounds.height > 0 else { return }
        var layout = team.layout
        guard let index = layout.panes.firstIndex(where: { $0.id == id }) else { return }
        var frame = layout.panes[index].frame
        let dx = delta.x / canvas.bounds.width
        let dy = delta.y / canvas.bounds.height
        if resize {
            let minimumWidth = min(132 / canvas.bounds.width, 1 - frame.x)
            let minimumHeight = min(80 / canvas.bounds.height, 1 - frame.y)
            frame.width = min(max(frame.width + dx, minimumWidth), 1 - frame.x)
            frame.height = min(max(frame.height + dy, minimumHeight), 1 - frame.y)
        } else {
            frame.x = min(max(0, frame.x + dx), 1 - frame.width)
            frame.y = min(max(0, frame.y + dy), 1 - frame.height)
        }
        layout.selectedPaneID = id
        layout.panes[index].frame = frame
        updateDrag(layout, teamID: team.id, finished: finished)
    }

    private func updateDrag(_ layout: KirOSLayout, teamID: UUID, finished: Bool) {
        if finished {
            dragPreview = nil
            _ = saveLayout(layout, for: teamID)
            refresh()
        } else {
            dragPreview = layout
            placePanes()
        }
    }
}

private extension KirOSPaneFrame {
    func inBounds(_ bounds: NSRect) -> NSRect {
        NSRect(x: x * bounds.width, y: y * bounds.height,
               width: width * bounds.width, height: height * bounds.height)
    }
}

private final class KirOSCanvas: SurfaceView {
    var onLayout: (() -> Void)?
    override func layout() { super.layout(); onLayout?() }
}

final class KirOSActionButton: NSButton {
    private let handler: () -> Void

    init(title: String, symbol: String?, showsTitle: Bool, handler: @escaping () -> Void) {
        self.handler = handler
        super.init(frame: .zero)
        self.title = showsTitle ? title : ""
        image = symbol.flatMap { NSImage(systemSymbolName: $0, accessibilityDescription: nil) }
        if image != nil { imagePosition = showsTitle ? .imageLeading : .imageOnly }
        bezelStyle = .rounded
        controlSize = .small
        font = .systemFont(ofSize: 12, weight: .medium)
        setAccessibilityLabel(title)
        toolTip = title
        target = self
        action = #selector(activate)
    }

    required init?(coder: NSCoder) { nil }
    @objc private func activate() { handler() }
}

private final class KirOSTabStrip: NSScrollView {
    private let tabs = NSStackView()

    init() {
        super.init(frame: .zero)
        drawsBackground = false
        hasHorizontalScroller = true
        scrollerStyle = .overlay
        autohidesScrollers = true
        tabs.orientation = .horizontal
        tabs.alignment = .centerY
        tabs.spacing = 4
        tabs.translatesAutoresizingMaskIntoConstraints = false
        let document = NSView()
        document.translatesAutoresizingMaskIntoConstraints = false
        documentView = document
        document.addSubview(tabs)
        NSLayoutConstraint.activate([
            document.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            document.topAnchor.constraint(equalTo: contentView.topAnchor),
            document.heightAnchor.constraint(equalTo: contentView.heightAnchor),
            tabs.leadingAnchor.constraint(equalTo: document.leadingAnchor),
            tabs.trailingAnchor.constraint(equalTo: document.trailingAnchor),
            tabs.centerYAnchor.constraint(equalTo: document.centerYAnchor),
            heightAnchor.constraint(equalToConstant: 34),
        ])
        setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    }

    required init?(coder: NSCoder) { nil }

    func render(_ items: [(UUID, String, String)], selected: UUID?, label: String, select: @escaping (UUID) -> Void) {
        setAccessibilityLabel(label)
        for button in tabs.arrangedSubviews {
            tabs.removeArrangedSubview(button)
            button.removeFromSuperview()
        }
        var current: NSButton?
        for (id, title, detail) in items {
            let button = KirOSActionButton(title: title, symbol: nil, showsTitle: true) { select(id) }
            button.setButtonType(.pushOnPushOff)
            button.bezelStyle = .recessed
            button.state = id == selected ? .on : .off
            if id == selected {
                button.attributedTitle = NSAttributedString(string: title, attributes: [
                    .foregroundColor: Palette.kirosBrand,
                    .font: NSFont.systemFont(ofSize: 12, weight: .semibold),
                ])
            }
            button.toolTip = "\(title) · \(detail)"
            button.setAccessibilityLabel(detail == title ? title : "\(title), \(detail)")
            button.cell?.lineBreakMode = .byTruncatingTail
            button.widthAnchor.constraint(lessThanOrEqualToConstant: 210).isActive = true
            button.heightAnchor.constraint(equalToConstant: 26).isActive = true
            tabs.addArrangedSubview(button)
            if id == selected { current = button }
        }
        layoutSubtreeIfNeeded()
        if let current { current.scrollToVisible(current.bounds) }
    }
}

private final class KirOSPaneView: SurfaceView {
    let header = KirOSDragRegion()
    let resizeHandle = KirOSDragRegion()
    private let title = NSTextField(labelWithString: "")
    private let status = NSTextField(labelWithString: "")
    private let body = SurfaceView()
    private var hostedView: NSView?
    private var selected = false

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.raised
        body.color = Palette.background
        title.font = .systemFont(ofSize: 12, weight: .semibold)
        status.font = .systemFont(ofSize: 11)
        title.lineBreakMode = .byTruncatingTail
        status.lineBreakMode = .byTruncatingTail
        status.textColor = Palette.muted
        status.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let labels = NSStackView(views: [title, status])
        labels.alignment = .centerY
        labels.spacing = 8
        labels.translatesAutoresizingMaskIntoConstraints = false
        header.addSubview(labels)
        NSLayoutConstraint.activate([
            labels.leadingAnchor.constraint(equalTo: header.leadingAnchor, constant: 8),
            labels.trailingAnchor.constraint(lessThanOrEqualTo: header.trailingAnchor, constant: -8),
            labels.centerYAnchor.constraint(equalTo: header.centerYAnchor),
        ])
        header.dragCursor = .openHand
        resizeHandle.dragCursor = .crosshair
        resizeHandle.drawHandle = true
        addSubview(body)
        addSubview(header)
        addSubview(resizeHandle)
        resizeHandle.isHidden = true
    }

    required init?(coder: NSCoder) { nil }

    func configure(title: String, status: String, selected: Bool) {
        self.title.stringValue = title
        self.status.stringValue = status
        self.selected = selected
        setAccessibilityLabel("\(title), \(status)")
        needsDisplay = true
    }

    func show(_ view: NSView?) {
        if hostedView === view { return }
        hostedView?.removeFromSuperview()
        hostedView = view
        if let view { body.addSubview(view) }
        needsLayout = true
    }

    func showPlaceholder(title: String, action: String, symbol: String, perform: @escaping () -> Void) {
        if let previous = hostedView as? NSStackView,
           (previous.arrangedSubviews.first as? NSTextField)?.stringValue == title,
           (previous.arrangedSubviews.last as? NSButton)?.title == action { return }
        let message = NSTextField(wrappingLabelWithString: title)
        message.font = .systemFont(ofSize: 12)
        message.textColor = Palette.muted
        message.alignment = .center
        let button = KirOSActionButton(title: action, symbol: symbol, showsTitle: true, handler: perform)
        let stack = NSStackView(views: [message, button])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 6
        show(stack)
    }

    func setFreeControls(_ free: Bool) {
        resizeHandle.isHidden = !free
        header.toolTip = free ? workspaceText("Zum Verschieben ziehen", "Drag to move") : nil
        resizeHandle.toolTip = free ? workspaceText("Zum Vergrößern oder Verkleinern ziehen", "Drag to resize") : nil
    }

    override func layout() {
        super.layout()
        let headerHeight = min(26, bounds.height)
        header.frame = NSRect(x: 1, y: 1, width: max(0, bounds.width - 2), height: max(0, headerHeight - 1))
        body.frame = NSRect(x: 1, y: headerHeight, width: max(0, bounds.width - 2),
                            height: max(0, bounds.height - headerHeight - 1))
        if let stack = hostedView as? NSStackView {
            let size = stack.fittingSize
            let width = min(size.width, max(0, body.bounds.width - 12))
            stack.frame = NSRect(x: (body.bounds.width - width) / 2, y: max(0, (body.bounds.height - size.height) / 2),
                                 width: width, height: size.height)
        } else { hostedView?.frame = body.bounds }
        resizeHandle.frame = NSRect(x: max(0, bounds.width - 19), y: max(0, bounds.height - 19),
                                    width: 18, height: 18)
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        (selected ? Palette.green : Palette.border).setStroke()
        NSBezierPath(rect: bounds.insetBy(dx: 0.5, dy: 0.5)).stroke()
    }
}

private final class KirOSDragRegion: NSView {
    var onClick: (() -> Void)?
    var onDrag: ((NSPoint, Bool) -> Void)? { didSet { window?.invalidateCursorRects(for: self) } }
    var dragCursor: NSCursor = .arrow
    var drawHandle = false
    private var origin: NSPoint?
    private var dragged = false

    override func hitTest(_ point: NSPoint) -> NSView? {
        super.hitTest(point) == nil ? nil : self
    }

    override func resetCursorRects() {
        if onDrag != nil { addCursorRect(bounds, cursor: dragCursor) }
    }

    override func mouseDown(with event: NSEvent) {
        origin = event.locationInWindow
        dragged = false
    }

    override func mouseDragged(with event: NSEvent) {
        guard let delta = displacement(event), let onDrag, dragged || hypot(delta.x, delta.y) >= 3 else { return }
        dragged = true
        onDrag(delta, false)
    }

    override func mouseUp(with event: NSEvent) {
        if dragged, let delta = displacement(event) { onDrag?(delta, true) }
        else { onClick?() }
        origin = nil
        dragged = false
    }

    private func displacement(_ event: NSEvent) -> NSPoint? {
        guard let origin else { return nil }
        return NSPoint(x: event.locationInWindow.x - origin.x, y: origin.y - event.locationInWindow.y)
    }

    override func draw(_ dirtyRect: NSRect) {
        guard drawHandle else { return }
        Palette.raised.setFill()
        NSBezierPath(rect: bounds).fill()
        Palette.muted.setStroke()
        let lines = NSBezierPath()
        for offset in [5.0, 9.0, 13.0] {
            lines.move(to: NSPoint(x: bounds.maxX - offset, y: bounds.minY + 3))
            lines.line(to: NSPoint(x: bounds.maxX - 3, y: bounds.minY + offset))
        }
        lines.stroke()
    }
}

extension KirOSExecutionHost {
    var label: String { self == .server ? "Server" : workspaceText("Lokal", "Local") }
}

struct KirOSTeamModelQuery: Hashable {
    let cli: KirOSCLI
    let workspaceID: UUID?
    let memberID: UUID?
    var host: KirOSExecutionHost = .mac
}

struct KirOSAccountBalance: Decodable {
    let account_id: String
    let status: String
    let remaining_microusd: Int64?
    let as_of: String?
    let certain: Bool?

    var label: String {
        guard status == "observed", let remaining_microusd else {
            return workspaceText("\(account_id): Guthaben nicht verfügbar", "\(account_id): balance unavailable")
        }
        let amount = NSDecimalNumber(decimal: Decimal(remaining_microusd) / 1_000_000).stringValue
        let qualifier = certain == true ? "" : workspaceText(" (unsicher)", " (uncertain)")
        return workspaceText("\(account_id): Guthaben USD \(amount)\(qualifier)",
                             "\(account_id): balance USD \(amount)\(qualifier)")
    }
}

struct KirOSTeamModelOptions: Decodable {
    let cli: KirOSCLI
    let status: String
    let models: [String]
    let pricing: [String: KirOSModelPrice]?
    let credential_status: String?
    let account_balance: KirOSAccountBalance?
    var reason: String? = nil
}

typealias KirOSTeamModelReader = (KirOSTeamModelQuery, @escaping (KirOSTeamModelOptions?) -> Void) -> Void

private final class KirOSMemberList: NSView {
    override var isFlipped: Bool { true }
}

private final class KirOSTeamEditor: NSWindowController {
    private var draft: KirOSTeam
    private let running: Set<UUID>
    private let savedMembers: [UUID: KirOSMember]
    private let nameField = NSTextField(string: "")
    private let threadField = NSTextField(string: "")
    private let bridgeField = NSTextField(string: "")
    private var links: NSGridView!
    private let memberHint = NSTextField(wrappingLabelWithString: "")
    private let members = NSStackView()
    private let feedback = NSTextField(wrappingLabelWithString: "")
    private var rows: [KirOSMemberRow] = []
    private var hasModelError = false
    private let singleWorker: Bool
    private let readModels: KirOSTeamModelReader?
    private var modelRequests: [KirOSTeamModelQuery: [(KirOSTeamModelOptions?) -> Void]] = [:]
    private var modelResults: [KirOSTeamModelQuery: KirOSTeamModelOptions] = [:]
    /// On failure, return the text to show in the open editor.
    var onSave: ((KirOSTeam) -> String?)?

    init(team: KirOSTeam?, running: Set<UUID>, focusedMember: UUID?, readModels: KirOSTeamModelReader?,
         singleWorker: Bool = false, editingSolo: Bool = false) {
        draft = team ?? KirOSTeam(name: "")
        self.running = running
        self.singleWorker = singleWorker
        // Only a previously saved profile can use an existing account binding.
        self.savedMembers = singleWorker && !editingSolo ? [:] : Dictionary(
            uniqueKeysWithValues: (team?.members ?? []).map { ($0.id, $0) }
        )
        self.readModels = readModels
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 650, height: 410),
                            styleMask: [.titled], backing: .buffered, defer: false)
        panel.title = editingSolo ? workspaceText("Einzelworker bearbeiten", "Edit solo worker")
            : singleWorker ? workspaceText("Worker hinzufügen", "Add worker")
            : team == nil ? workspaceText("Neues Team", "New team")
                          : workspaceText("Team bearbeiten", "Edit team")
        super.init(window: panel)
        let form = buildForm()
        panel.contentView = form
        renderRows()
        if let focusedMember, let index = draft.members.firstIndex(where: { $0.id == focusedMember }) {
            let row = rows[index]
            panel.initialFirstResponder = row.nameField
            form.layoutSubtreeIfNeeded()
            row.scrollToVisible(row.bounds)
        } else {
            panel.initialFirstResponder = nameField
        }
    }

    required init?(coder: NSCoder) { nil }

    private func buildForm() -> NSView {
        let root = NSView()
        nameField.stringValue = draft.name
        threadField.stringValue = draft.threadID ?? ""
        bridgeField.stringValue = draft.bridgeTeamID ?? ""
        let form = NSGridView(views: [labeled(workspaceText("Teamname", "Team name"), field: nameField)])
        links = NSGridView(views: [
            labeled(workspaceText("ThreadDesk-Verknüpfung", "ThreadDesk link"), field: threadField, optional: true),
            labeled(workspaceText("KiraBridge-Verknüpfung", "KiraBridge link"), field: bridgeField, optional: true),
        ])
        for grid in [form, links!] {
            grid.columnSpacing = 12
            grid.rowSpacing = 8
            grid.column(at: 0).xPlacement = .leading
            grid.column(at: 1).xPlacement = .fill
        }
        links.isHidden = true
        let linksToggle = NSButton(checkboxWithTitle: workspaceText("Optionale Verknüpfungen anzeigen", "Show optional links"),
                                   target: self, action: #selector(toggleLinks(_:)))
        members.orientation = .vertical
        members.alignment = .leading
        members.spacing = 4
        members.translatesAutoresizingMaskIntoConstraints = false
        let scroller = NSScrollView()
        scroller.hasVerticalScroller = true
        scroller.autohidesScrollers = true
        scroller.borderType = .bezelBorder
        let rowsView = KirOSMemberList()
        rowsView.translatesAutoresizingMaskIntoConstraints = false
        scroller.documentView = rowsView
        rowsView.addSubview(members)
        let add = KirOSActionButton(title: workspaceText("Worker hinzufügen", "Add worker"), symbol: "person.badge.plus", showsTitle: true) {
            [weak self] in self?.addMember()
        }
        let heading = NSTextField(labelWithString: workspaceText("Teammitglieder", "Team members"))
        heading.font = .systemFont(ofSize: 13, weight: .semibold)
        let memberControls = NSStackView(views: [heading, NSView(), add])
        memberControls.alignment = .centerY
        let cancel = NSButton(title: workspaceText("Abbrechen", "Cancel"), target: self, action: #selector(cancelSheet))
        cancel.keyEquivalent = "\u{1b}"
        let save = NSButton(title: singleWorker ? workspaceText("Auswahl bestätigen", "Confirm selection")
                                              : workspaceText("Speichern", "Save"),
                            target: self, action: #selector(saveSheet))
        save.keyEquivalent = "\r"
        let actions = NSStackView(views: [NSView(), cancel, save])
        actions.alignment = .centerY
        actions.spacing = 8
        feedback.font = .systemFont(ofSize: 12)
        feedback.textColor = Palette.risk
        feedback.isHidden = true
        memberHint.stringValue = workspaceText("Wähle CLI, Modell und Rolle. Ein Mitglied kann Koordinator sein.",
                                              "Choose a CLI, model and role. One member can be the coordinator.")
        memberHint.font = .systemFont(ofSize: 12)
        memberHint.textColor = Palette.muted
        let stack = NSStackView(views: [form, memberControls, memberHint, scroller, linksToggle, links, feedback, actions])
        if singleWorker {
            for group in [form, memberControls, linksToggle, links!] as [NSView] { group.isHidden = true }
            memberHint.stringValue = workspaceText("Wähle CLI und Modell.", "Choose a CLI and model.")
        }
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 18),
            stack.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -18),
            stack.topAnchor.constraint(equalTo: root.topAnchor, constant: 18),
            stack.bottomAnchor.constraint(equalTo: root.bottomAnchor, constant: -18),
            form.widthAnchor.constraint(equalTo: stack.widthAnchor),
            links.widthAnchor.constraint(equalTo: stack.widthAnchor),
            memberControls.widthAnchor.constraint(equalTo: stack.widthAnchor),
            memberHint.widthAnchor.constraint(equalTo: stack.widthAnchor),
            scroller.widthAnchor.constraint(equalTo: stack.widthAnchor),
            scroller.heightAnchor.constraint(greaterThanOrEqualToConstant: 80),
            rowsView.widthAnchor.constraint(equalTo: scroller.contentView.widthAnchor),
            members.leadingAnchor.constraint(equalTo: rowsView.leadingAnchor, constant: 8),
            members.trailingAnchor.constraint(equalTo: rowsView.trailingAnchor, constant: -8),
            members.topAnchor.constraint(equalTo: rowsView.topAnchor, constant: 8),
            members.bottomAnchor.constraint(equalTo: rowsView.bottomAnchor, constant: -8),
            feedback.widthAnchor.constraint(equalTo: stack.widthAnchor),
            actions.widthAnchor.constraint(equalTo: stack.widthAnchor),
        ])
        return root
    }

    @objc private func toggleLinks(_ sender: NSButton) { links.isHidden = sender.state != .on }

    private func labeled(_ title: String, field: NSTextField, optional: Bool = false) -> [NSView] {
        let label = NSTextField(labelWithString: title)
        field.setAccessibilityLabel(title)
        if optional { field.placeholderString = workspaceText("Optional", "Optional") }
        return [label, field]
    }

    private func renderRows() {
        for row in rows {
            members.removeArrangedSubview(row)
            row.removeFromSuperview()
        }
        rows = draft.members.map { member in
            let row = KirOSMemberRow(member: member, canRemove: !running.contains(member.id),
                                    workspaceID: savedMembers[member.id] == nil ? nil : draft.id,
                                    savedCLI: savedMembers[member.id]?.cli, singleWorker: singleWorker,
                                    activeSession: running.contains(member.id),
                                    readModels: readModels == nil ? nil : modelsForMember)
            row.onModelChange = { [weak self] in self?.clearResolvedModelError() }
            row.onRemove = { [weak self] in self?.removeMember(member.id) }
            row.onRoleChange = { [weak self] in self?.chooseCoordinator(member.id) }
            members.addArrangedSubview(row)
            row.widthAnchor.constraint(equalTo: members.widthAnchor).isActive = true
            return row
        }
        clearResolvedModelError()
    }

    private var invalidModelRow: KirOSMemberRow? {
        guard readModels != nil else { return nil }
        return rows.first { row in
            let current = row.value
            if let original = savedMembers[current.id],
               current.host == original.host, current.cli == original.cli, current.model == original.model { return false }
            return !row.modelConfirmed
        }
    }

    private func clearResolvedModelError() {
        guard hasModelError, invalidModelRow == nil else { return }
        feedback.isHidden = true
        hasModelError = false
    }

    private func modelsForMember(_ query: KirOSTeamModelQuery, done: @escaping (KirOSTeamModelOptions?) -> Void) {
        if let options = modelResults[query] { done(options); return }
        if modelRequests[query] != nil { modelRequests[query]?.append(done); return }
        modelRequests[query] = [done]
        readModels?(query) { [weak self] options in
            guard let self else { return }
            if options?.status == "available" { self.modelResults[query] = options }
            let callbacks = self.modelRequests.removeValue(forKey: query) ?? []
            callbacks.forEach { $0(options) }
        }
    }

    private func addMember() {
        window?.makeFirstResponder(nil)
        draft.members = rows.map(\.value) + [KirOSMember(cli: .codex)]
        renderRows()
        if let latest = rows.last {
            window?.makeFirstResponder(latest.nameField)
            window?.contentView?.layoutSubtreeIfNeeded()
            latest.scrollToVisible(latest.bounds)
        }
    }

    private func removeMember(_ id: UUID) {
        window?.makeFirstResponder(nil)
        draft.members = rows.map(\.value).filter { $0.id != id }
        renderRows()
    }

    private func chooseCoordinator(_ id: UUID) {
        guard let chosen = rows.first(where: { $0.id == id }), chosen.value.role == .coordinator else { return }
        for row in rows where row.id != id { row.setRole(.worker) }
    }

    @objc private func saveSheet() {
        window?.makeFirstResponder(nil)
        let trim = CharacterSet.whitespacesAndNewlines
        draft.name = nameField.stringValue.trimmingCharacters(in: trim)
        let threadID = threadField.stringValue.trimmingCharacters(in: trim)
        let bridgeID = bridgeField.stringValue.trimmingCharacters(in: trim)
        draft.threadID = threadID.isEmpty ? nil : threadID
        draft.bridgeTeamID = bridgeID.isEmpty ? nil : bridgeID
        draft.members = rows.map(\.value)
        let remainingIDs = Set(draft.members.map(\.id))
        for pane in draft.layout.panes where !remainingIDs.contains(pane.memberID) { draft.layout.removePane(id: pane.id) }
        if draft.name.isEmpty {
            showError(workspaceText("Gib einen Teamnamen ein.", "Enter a team name."))
            window?.makeFirstResponder(nameField)
        } else if let id = draft.bridgeTeamID, id.range(of: #"\A[A-Za-z0-9_-]{1,128}\z"#, options: .regularExpression) == nil {
            links.isHidden = false
            showError(workspaceText("Die KiraBridge-Team-ID darf Buchstaben, Ziffern, Bindestriche und Unterstriche enthalten.",
                                    "The KiraBridge team ID can contain letters, numbers, hyphens and underscores."))
            window?.makeFirstResponder(bridgeField)
        } else if let row = invalidModelRow {
            showError(row.value.host == .server
                ? workspaceText("Wähle ein vom Server bestätigtes Modell.", "Choose a model confirmed by the server.")
                : workspaceText("Wähle für jedes neue oder geänderte Profil ein bestätigtes TollGate-Modell.",
                                    "Choose a confirmed TollGate model for each new or changed profile."))
            hasModelError = true
            row.scrollToVisible(row.bounds)
        } else if let save = onSave {
            if let error = save(draft) { showError(error) }
            else { endSheet(.OK) }
        }
    }

    private func showError(_ message: String) {
        hasModelError = false
        feedback.stringValue = message
        feedback.isHidden = false
    }

    @objc private func cancelSheet() { endSheet(.cancel) }

    private func endSheet(_ response: NSApplication.ModalResponse) {
        if let window, let parent = window.sheetParent { parent.endSheet(window, returnCode: response) }
    }
}

private final class KirOSMemberRow: NSStackView, NSComboBoxDelegate {
    let id: UUID
    let nameField = NSTextField(string: "")
    private let original: KirOSMember
    private let cli = NSPopUpButton()
    private let hostPicker = NSPopUpButton()
    private var selectedHost: KirOSExecutionHost { hostPicker.indexOfSelectedItem == 1 ? .server : .mac }
    private let model = NSComboBox()
    private let modelHint = NSTextField(wrappingLabelWithString: "")
    private let costs = NSButton(checkboxWithTitle: workspaceText("Kosten anzeigen", "Show costs"),
                                 target: nil, action: nil)
    private let costDetail = NSTextField(wrappingLabelWithString: "")
    private var prices: [String: String] = [:]
    private let savedCLI: KirOSCLI?
    var onModelChange: (() -> Void)?
    private let balanceLabel = NSTextField(labelWithString: "")
    private let role = NSPopUpButton()
    private let wake = NSButton(checkboxWithTitle: workspaceText("Kira bei Abschluss wecken",
        "Wake Kira on completion"), target: nil, action: nil)
    var onRemove: (() -> Void)?
    var onRoleChange: (() -> Void)?
    private let readModels: KirOSTeamModelReader?
    private let workspaceID: UUID?
    private var chatGPTLogin = false
    private var claudeSubscription = false
    private var confirmedModels: Set<String> = []
    private var modelByLabel: [String: String] = [:]
    private var selectedModelID: String { modelByLabel[model.stringValue] ?? model.stringValue }
    private var requestID = UUID()

    init(member: KirOSMember, canRemove: Bool, workspaceID: UUID?, savedCLI: KirOSCLI?, singleWorker: Bool = false,
         activeSession: Bool, readModels: KirOSTeamModelReader?) {
        id = member.id
        original = member
        self.workspaceID = workspaceID
        self.savedCLI = savedCLI
        self.readModels = readModels
        super.init(frame: .zero)
        orientation = .horizontal
        alignment = .top
        spacing = 7
        nameField.stringValue = member.name
        nameField.placeholderString = workspaceText("Name (optional)", "Name (optional)")
        nameField.setAccessibilityLabel(workspaceText("Name des Teammitglieds", "Member name"))
        cli.addItems(withTitles: KirOSCLI.allCases.map(\.displayName))
        cli.selectItem(withTitle: member.cli.displayName)
        cli.setAccessibilityLabel("CLI")
        cli.isEnabled = !activeSession && member.accessReference == nil
        if member.accessReference != nil {
            cli.toolTip = workspaceText("Der Zugang ist an diese CLI gebunden.", "Access is bound to this CLI.")
        }
        cli.target = self
        cli.action = #selector(changeCLI)
        hostPicker.addItems(withTitles: [KirOSExecutionHost.mac.label, KirOSExecutionHost.server.label])
        hostPicker.setAccessibilityLabel(workspaceText("Ausführungsort", "Run on"))
        hostPicker.selectItem(at: member.host == .server ? 1 : 0)
        hostPicker.isEnabled = !activeSession && readModels != nil
        hostPicker.target = self
        hostPicker.action = #selector(changeCLI)
        model.isEditable = readModels == nil
        model.completes = false
        model.delegate = self
        costs.controlSize = .small
        costs.target = self
        costs.action = #selector(updateCost)
        costs.isHidden = true
        for label in [modelHint, costDetail] {
            label.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
            label.textColor = .secondaryLabelColor
            label.isHidden = true
        }
        model.stringValue = member.model ?? ""
        model.placeholderString = workspaceText("Modell auswählen", "Choose model")
        balanceLabel.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        balanceLabel.textColor = .secondaryLabelColor
        balanceLabel.lineBreakMode = .byTruncatingTail
        balanceLabel.isHidden = true
        if activeSession && member.cli != .kiros {
            model.isEnabled = false
            let explanation = workspaceText("Diese laufende CLI unterstützt hier keinen Modellwechsel.",
                                            "This running CLI cannot change models here.")
            showModelHint(explanation)
            model.setAccessibilityHelp(explanation)
        } else {
            updateModelChoices()
        }
        model.setAccessibilityLabel(workspaceText("Modell", "Model"))
        role.addItems(withTitles: [workspaceText("Worker", "Worker"), workspaceText("Koordinator", "Coordinator")])
        setRole(member.role)
        role.setAccessibilityLabel(workspaceText("Teamrolle", "Team role"))
        role.target = self
        role.action = #selector(roleChanged)
        let remove = KirOSActionButton(title: workspaceText("Mitglied entfernen", "Remove member"), symbol: "minus", showsTitle: false) {
            [weak self] in self?.onRemove?()
        }
        remove.isEnabled = canRemove
        if !canRemove { remove.toolTip = workspaceText("Das Mitglied hat eine laufende Sitzung.", "This member has a running session.") }
        for control in [nameField, cli, hostPicker, model, role, remove] {
            control.controlSize = .small
        }
        wake.controlSize = .small
        wake.state = member.wakeKiraOnCompletion == true ? .on : .off
        wake.toolTip = workspaceText("Die Antwort geht an den ursprünglichen Chat.",
                                     "Send the reply to the originating chat.")
        let modelColumn = NSStackView(views: [model, modelHint, balanceLabel, costs, costDetail, wake])
        modelColumn.orientation = .vertical
        modelColumn.alignment = .leading
        modelColumn.spacing = 2
        let launchColumn = NSStackView(views: [cli, hostPicker])
        launchColumn.orientation = .vertical
        launchColumn.spacing = 3
        hostPicker.widthAnchor.constraint(equalTo: cli.widthAnchor).isActive = true
        for view in [nameField, launchColumn, modelColumn, role, remove] as [NSView] {
            addArrangedSubview(view)
        }
        nameField.setContentHuggingPriority(.defaultLow, for: .horizontal)
        nameField.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        cli.widthAnchor.constraint(equalToConstant: 100).isActive = true
        modelColumn.widthAnchor.constraint(equalToConstant: singleWorker ? 290 : 200).isActive = true
        for view in [model, modelHint, balanceLabel, costDetail] as [NSView] {
            view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            view.widthAnchor.constraint(equalTo: modelColumn.widthAnchor).isActive = true
        }
        if singleWorker {
            role.isHidden = true
            remove.isHidden = true
        } else {
            role.widthAnchor.constraint(equalToConstant: 110).isActive = true
        }
    }

    required init?(coder: NSCoder) { nil }

    private var selectedCLI: KirOSCLI { KirOSCLI.allCases[max(0, cli.indexOfSelectedItem)] }

    @objc private func changeCLI() {
        model.stringValue = ""
        updateModelChoices()
    }

    private func showModelHint(_ text: String) {
        model.toolTip = text
        modelHint.stringValue = text
        modelHint.isHidden = false
    }

    @objc private func updateCost() {
        let detail = prices[selectedModelID]
        costDetail.stringValue = detail ?? ""
        costDetail.isHidden = costs.state != .on || detail == nil
        costs.isHidden = detail == nil
    }

    func comboBoxSelectionDidChange(_ notification: Notification) {
        // AppKit updates the combo box text after sending the selection notification.
        DispatchQueue.main.async { [weak self] in
            self?.updateCost()
            self?.onModelChange?()
        }
    }

    private func updateModelChoices() {
        guard let readModels else { return }
        let current = selectedCLI
        let host = selectedHost
        wake.isHidden = host == .server
        let request = UUID()
        requestID = request
        let saved = selectedModelID
        chatGPTLogin = false
        claudeSubscription = false
        confirmedModels = []
        modelByLabel = [:]
        model.removeAllItems()
        model.stringValue = saved
        model.isEnabled = false
        prices = [:]
        updateCost()
        showModelHint(host == .server ? workspaceText("Servermodelle werden geladen.", "Loading server models.")
            : workspaceText("TollGate-Katalog wird gelesen.", "Reading the TollGate catalogue."))
        balanceLabel.isHidden = true
        balanceLabel.toolTip = nil
        if host == .server && current != .codex && current != .claude {
            showModelHint(workspaceText("Für Server Codex oder Claude auswählen.", "Select Codex or Claude for server jobs."))
            return
        }
        let binding = host == .mac && current == savedCLI ? workspaceID : nil
        let query = KirOSTeamModelQuery(cli: current, workspaceID: binding,
                                        memberID: binding == nil ? nil : id, host: host)
        readModels(query) { [weak self] options in
            guard let self, self.requestID == request, self.selectedCLI == current, self.selectedHost == host else { return }
            if host == .server {
                guard let options, options.cli == current, options.status == "available",
                      !options.models.isEmpty, options.models.allSatisfy({
                          !$0.isEmpty && $0 == $0.trimmingCharacters(in: .whitespacesAndNewlines)
                      }) else {
                    self.showModelHint(workspaceText("Keine bestätigten Servermodelle verfügbar.",
                                                     "No confirmed server models available."))
                    return
                }
                self.confirmedModels = Set(options.models)
                self.model.addItems(withObjectValues: options.models)
                if let index = options.models.firstIndex(of: saved) { self.model.selectItem(at: index) }
                self.model.isEnabled = true
                self.modelHint.isHidden = true
                self.model.toolTip = workspaceText("Vom Server bestätigte Modelle.", "Models confirmed by the server.")
                self.onModelChange?()
                return
            }
            if let options, options.cli == current, let balance = options.account_balance {
                self.balanceLabel.stringValue = balance.label
                self.balanceLabel.toolTip = [balance.label, balance.as_of].compactMap { $0 }.joined(separator: "\n")
                self.balanceLabel.isHidden = false
            }
            if current == .codex && options?.credential_status == "chatgpt_login_required" {
                self.showModelHint(workspaceText("Codex benötigt eine Anmeldung mit ChatGPT.", "Sign into Codex using ChatGPT."))
                return
            }
            if options?.reason == "tollgate_package_mismatch" {
                self.showModelHint(workspaceText("Die TollGate-Version passt nicht zur KiraBridge-Konfiguration.",
                                                 "The TollGate package differs from the KiraBridge configuration."))
                return
            }
            if options?.reason == "opencode_provider_unsupported" {
                self.showModelHint(workspaceText("OpenCode benötigt ein Profil für Zen oder Go.",
                                                 "OpenCode requires a Zen or Go profile."))
                return
            }
            guard let options, options.cli == current, options.status == "available" else {
                self.showModelHint(workspaceText("Kein Katalog. CLI und TollGate prüfen oder CLI wechseln.",
                                                 "No catalogue. Check the CLI and TollGate or switch CLI."))
                return
            }
            self.chatGPTLogin = current == .codex && options.credential_status == "chatgpt_login"
            self.claudeSubscription = current == .claude && options.credential_status == "claude_subscription"
            let selectable = options.models.filter { id in
                guard let price = options.pricing?[id] else { return false }
                return price.free || self.chatGPTLogin || self.claudeSubscription || options.credential_status == "configured_access"
            }
            self.confirmedModels = Set(selectable)
            let details = selectable.compactMap { id -> String? in
                guard let price = options.pricing?[id] else { return nil }
                if self.claudeSubscription {
                    let cacheRead = price.cache_read.map { " · Cache Read " + $0 } ?? ""
                    let cacheWrite = price.cache_write.map { " · Cache Write " + $0 } ?? ""
                    return id + " — Claude · " + workspaceText(
                        "API-Referenz je 1 Mio. Token in USD, höchste Preisstufe · Ein " + price.input + " · Aus " + price.output,
                        "API reference per 1M tokens in USD, highest tier · In " + price.input + " · Out " + price.output
                    ) + cacheRead + cacheWrite
                }
                if self.chatGPTLogin {
                    let cache = price.cache_read.map { " · Cache " + $0 } ?? ""
                    return "\(id) — ChatGPT · " + workspaceText(
                        "API-Referenz je 1 Mio. Token in USD · Ein \(price.input) · Aus \(price.output)\(cache)",
                        "API reference per 1M tokens in USD · In \(price.input) · Out \(price.output)\(cache)")
                }
                let suffix = price.free ? workspaceText("kostenlos", "free") : workspaceText(
                    "kostenpflichtig · USD \(price.input) Eingabe / \(price.output) Ausgabe je 1 Mio. Token",
                    "paid · USD \(price.input) input / \(price.output) output per 1M tokens"
                )
                return "\(id) — \(suffix)"
            }
            self.prices = Dictionary(uniqueKeysWithValues: zip(selectable, details))
            let labels = selectable.map { id in
                let kind = self.claudeSubscription ? workspaceText("Claude-Abo", "Claude subscription")
                    : self.chatGPTLogin ? "ChatGPT"
                    : options.pricing?[id]?.free == true ? workspaceText("kostenlos", "free")
                    : workspaceText("kostenpflichtig", "paid")
                return id + " — " + kind
            }
            self.modelByLabel = Dictionary(uniqueKeysWithValues: zip(labels, selectable))
            self.model.addItems(withObjectValues: labels)
            if let index = selectable.firstIndex(of: saved) {
                self.model.selectItem(at: index)
                self.model.stringValue = labels[index]
            } else {
                self.model.stringValue = saved
            }
            self.model.isEnabled = !selectable.isEmpty
            self.updateCost()
            self.onModelChange?()
            self.modelHint.isHidden = true
            if selectable.isEmpty {
                self.showModelHint(options.models.isEmpty
                    ? workspaceText("Keine Modelle. CLI wechseln oder TollGate prüfen.",
                                    "No models. Switch CLI or check TollGate.")
                    : workspaceText("Preis oder Zugang fehlt. TollGate und 4AllPass prüfen oder CLI wechseln.",
                                    "Price or access missing. Check TollGate and 4AllPass or switch CLI."))
            } else if selectable.count < options.models.count {
                self.model.toolTip = workspaceText(
                    "Nur Modelle mit bestätigtem Preis. Kostenpflichtige Modelle brauchen einen freigegebenen Zugang.",
                    "Models need a confirmed price. Paid models require an authorized access."
                )
            } else {
                self.model.toolTip = workspaceText("Modelle und Preise aus TollGate.", "Models and prices from TollGate.")
            }
        }
    }

    var modelConfirmed: Bool { confirmedModels.contains(selectedModelID) }

    var value: KirOSMember {
        let trim = CharacterSet.whitespacesAndNewlines
        let text = selectedModelID.trimmingCharacters(in: trim)
        var member = original
        member.name = nameField.stringValue.trimmingCharacters(in: trim)
        member.cli = selectedCLI
        member.model = text.isEmpty ? nil : text
        if selectedHost != original.host { member.executionHost = selectedHost }
        if member.host != original.host || member.model != original.model || member.cli != original.cli {
            member.codexChatGPTLogin = member.cli == .codex && chatGPTLogin ? true : nil
            member.claudeSubscription = member.cli == .claude && claudeSubscription ? true : nil
        }
        member.role = role.indexOfSelectedItem == 1 ? .coordinator : .worker
        if (member.wakeKiraOnCompletion == true) != (wake.state == .on) {
            member.wakeKiraOnCompletion = wake.state == .on
        }
        return member
    }

    func setRole(_ value: KirOSRole) { role.selectItem(at: value == .coordinator ? 1 : 0) }
    @objc private func roleChanged() { onRoleChange?() }
}

typealias KirOSJobTransport = ([String], Data?, @escaping (Data?) -> Void) -> Void

@MainActor
private final class KirOSJobSheet: NSObject {
    let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 440),
                        styleMask: [.titled], backing: .buffered, defer: false)
    private let member: KirOSMember
    private let transport: KirOSJobTransport
    private let remember: (String?) -> Void
    private let stillCurrent: () -> Bool
    private let input = NSTextView.scrollableTextView()
    private let output = NSTextView.scrollableTextView()
    private let status = NSTextField(wrappingLabelWithString: "")
    private let send = NSButton(title: workspaceText("Senden", "Send"), target: nil, action: nil)
    private let check = NSButton(title: workspaceText("Status aktualisieren", "Refresh status"),
                                 target: nil, action: nil)
    private var waitingFor: String?
    private var pending = false

    init(member: KirOSMember, transport: @escaping KirOSJobTransport, pending: String?,
         remember: @escaping (String?) -> Void, stillCurrent: @escaping () -> Bool) {
        self.member = member
        self.transport = transport
        self.waitingFor = pending
        self.remember = remember
        self.stillCurrent = stillCurrent
        super.init()
        panel.title = [member.displayName, member.host.label, member.launchModelLabel].joined(separator: " · ")
        let close = NSButton(title: workspaceText("Schließen", "Close"), target: self, action: #selector(dismiss))
        close.keyEquivalent = "\u{1b}"
        send.target = self
        send.action = #selector(submit)
        send.isEnabled = false
        check.target = self
        check.action = #selector(refresh)
        let actions = NSStackView(views: [close, NSView(), check, send])
        let prompt = workspaceText("Auftrag", "Job")
        let answer = workspaceText("Ergebnis", "Result")
        for (box, title) in [(input, prompt), (output, answer)] {
            box.borderType = .bezelBorder
            let field = box.documentView as? NSTextView
            field?.isRichText = false
            field?.isEditable = box === input
            field?.font = .systemFont(ofSize: 13)
            field?.textContainerInset = NSSize(width: 6, height: 5)
            field?.setAccessibilityLabel(title)
        }
        let stack = NSStackView(views: [NSTextField(labelWithString: prompt), input, status,
                                        NSTextField(labelWithString: answer), output, actions])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.edgeInsets = NSEdgeInsets(top: 16, left: 18, bottom: 16, right: 18)
        for view in [input, status, output, actions] as [NSView] {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -36).isActive = true
        }
        input.heightAnchor.constraint(equalToConstant: 94).isActive = true
        output.heightAnchor.constraint(greaterThanOrEqualToConstant: 120).isActive = true
        output.setContentHuggingPriority(.defaultLow, for: .vertical)
        panel.contentView = stack
        panel.initialFirstResponder = input.documentView
    }

    @objc private func dismiss() { panel.sheetParent?.endSheet(panel) }

    @objc func refresh() {
        guard !pending, let request = KirOSJobRequest(member: member) else { return }
        run(request)
    }

    @objc private func submit() {
        guard send.isEnabled, !pending, let editor = input.documentView as? NSTextView else { return }
        guard stillCurrent() else {
            send.isEnabled = false
            status.stringValue = workspaceText("Das Profil hat sich geändert. Dialog neu öffnen.",
                                               "The profile changed. Reopen this dialog.")
            return
        }
        guard let request = KirOSJobRequest(member: member, prompt: editor.string) else {
            status.stringValue = workspaceText("Modell und Auftrag erforderlich. Maximal 16.000 UTF-8-Bytes.",
                                               "Model and job required. Maximum 16,000 UTF-8 bytes.")
            return
        }
        waitingFor = request.taskID
        remember(waitingFor)
        editor.string = ""
        (output.documentView as? NSTextView)?.string = ""
        run(request)
    }

    private func run(_ request: KirOSJobRequest) {
        pending = true
        send.isEnabled = false
        check.isEnabled = false
        status.stringValue = request.input == nil ? workspaceText("Status wird gelesen …", "Reading status …")
                                                 : workspaceText("Auftrag wird gesendet …", "Sending job …")
        transport(request.arguments, request.input) { [weak self] data in
            guard let self else { return }
            self.pending = false
            self.check.isEnabled = true
            let receipt = data.flatMap { try? JSONDecoder().decode(KirOSJobReceipt.self, from: $0) }
            guard let receipt, self.waitingFor == nil || self.waitingFor == receipt.task_id else {
                self.status.stringValue = workspaceText("Status unklar. Nur Status aktualisieren.",
                                                        "Status unknown. Refresh status only.")
                (self.output.documentView as? NSTextView)?.string = receipt?.error ?? ""
                return
            }
            let labels = ["idle": workspaceText("Kein Auftrag", "No job"),
                          "completed": workspaceText("Abgeschlossen", "Completed"),
                          "failed": workspaceText("Fehlgeschlagen", "Failed"),
                          "cancelled": workspaceText("Abgebrochen", "Cancelled"),
                          "running": workspaceText("Läuft", "Running"),
                          "queued": workspaceText("Eingereiht", "Queued"),
                          "unknown": workspaceText("Status unklar. Nur Status aktualisieren.",
                                                   "Status unknown. Refresh status only.")]
            self.status.stringValue = [labels[receipt.state] ?? receipt.state, receipt.task_id]
                .compactMap { $0 }.joined(separator: " · ")
            (self.output.documentView as? NSTextView)?.string = [receipt.error, receipt.result]
                .compactMap { $0 }.joined(separator: "\n")
            if receipt.permitsNewJob(waitingFor: self.waitingFor) {
                self.waitingFor = nil
                self.remember(nil)
                self.send.isEnabled = self.stillCurrent()
            }
        }
    }
}

/// Only the local KirOS process reads the clipboard, after a dedicated user click.
private final class KirOSAccountSheet: NSObject {
    private let transport: KirOSJobTransport
    private let alert = NSAlert()
    private let name = NSTextField()
    private let vault = NSPopUpButton()
    private var hasAccounts = false
    private let choose = NSButton()
    private let paste = NSButton()
    private let feedback = NSTextField(wrappingLabelWithString: "")
    private var busy = false

    init(_ transport: @escaping KirOSJobTransport) {
        self.transport = transport
        super.init()
    }

    func show(_ window: NSWindow) {
        alert.messageText = workspaceText("API-Profil · OpenRouter", "API profile · OpenRouter")
        alert.informativeText = workspaceText(
            "Wähle ein freigegebenes Konto oder speichere einen eigenen Schlüssel im macOS-Schlüsselbund. Der Profilname muss zur freigegebenen Route passen.",
            "Choose an approved account or store your key in macOS Keychain. Use the profile name assigned to the approved route.")
        alert.addButton(withTitle: workspaceText("Schließen", "Close"))
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 510, height: 208))
        vault.frame = NSRect(x: 0, y: 170, width: 225, height: 30)
        vault.setAccessibilityLabel(workspaceText("4AllPass-Konto", "4AllPass account"))
        vault.addItem(withTitle: workspaceText("Konten werden geprüft …", "Checking accounts …"))
        vault.isEnabled = false
        choose.title = workspaceText("Aus 4AllPass auswählen", "Select from 4AllPass")
        choose.frame = NSRect(x: 232, y: 166, width: 278, height: 36)
        choose.isEnabled = false
        let label = NSTextField(labelWithString: workspaceText("Lokales Profil ohne 4AllPass", "Local profile without 4AllPass"))
        label.frame = NSRect(x: 3, y: 125, width: 500, height: 22)
        name.placeholderString = workspaceText("Profilname, kein Schlüssel", "Profile name, no key")
        name.setAccessibilityLabel(workspaceText("Lokaler Profilname", "Local profile name"))
        name.frame = NSRect(x: 3, y: 90, width: 220, height: 26)
        paste.title = workspaceText("Aus Zwischenablage übernehmen", "Import from clipboard")
        paste.frame = NSRect(x: 232, y: 84, width: 278, height: 36)
        for button in [choose, paste] {
            button.bezelStyle = .rounded
            button.target = self
            button.action = #selector(save(_:))
        }
        feedback.frame = NSRect(x: 3, y: 0, width: 500, height: 78)
        feedback.stringValue = workspaceText("Kopiere den OpenRouter-Schlüssel erst vor der Übernahme. Bestehende Konten bleiben unverändert.",
                                              "Copy your OpenRouter key just before importing. Existing accounts are kept.")
        for field: NSView in [vault, choose, label, name, paste, feedback] { box.addSubview(field) }
        alert.accessoryView = box
        alert.beginSheetModal(for: window) { [self] _ in _ = self }
        transport(["accounts", "mac"], nil) { [weak self] data in
            guard let self else { return }
            self.vault.removeAllItems()
            if let data, let choices = try? JSONDecoder().decode([String: [String]].self, from: data)["accounts"],
               !choices.isEmpty {
                self.vault.addItems(withTitles: choices)
                self.hasAccounts = true
                self.vault.isEnabled = !self.busy
                self.choose.isEnabled = !self.busy
            } else {
                self.vault.addItem(withTitle: workspaceText("Keine bestätigten Konten", "No confirmed accounts"))
            }
        }
    }

    @objc private func save(_ sender: NSButton) {
        guard !busy, sender.isEnabled else { return }
        let local = sender === paste
        let account = local ? name.stringValue : (vault.titleOfSelectedItem ?? "")
        guard account.range(of: #"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\z"#, options: .regularExpression) != nil,
              !account.lowercased().hasPrefix("sk-") else {
            feedback.stringValue = workspaceText("Gib nur einen gültigen Profilnamen ein.", "Enter a valid profile name only.")
            return
        }
        busy = true
        vault.isEnabled = false
        choose.isEnabled = false
        paste.isEnabled = false
        name.isEnabled = false
        alert.buttons[0].isEnabled = false
        feedback.stringValue = workspaceText("Profil wird eingerichtet …", "Setting up profile …")
        transport(["account-add", "mac", local ? "clipboard" : "4allpass", account], nil) { [weak self] data in
            guard let self else { return }
            self.busy = false
            self.vault.isEnabled = self.hasAccounts
            self.choose.isEnabled = self.hasAccounts
            self.paste.isEnabled = true
            self.name.isEnabled = true
            self.alert.buttons[0].isEnabled = true
            let receipt = data.flatMap { try? JSONDecoder().decode([String: String].self, from: $0) }
            switch receipt?["status"] {
            case "ok":
                self.feedback.stringValue = workspaceText("Profil gespeichert. Für Modellaufrufe gelten weiterhin die freigegebene Route und das Budget.",
                                                         "Profile saved. Model calls still require an approved route and budget.")
            case "exists":
                self.feedback.stringValue = workspaceText("Profil bereits vorhanden. Es wurde nichts überschrieben.", "Profile already exists. Nothing was overwritten.")
            default:
                self.feedback.stringValue = workspaceText("Speicherung nicht bestätigt. Profilstatus in KirOS prüfen.", "Save unconfirmed. Check account status in KirOS.")
            }
        }
    }
}
