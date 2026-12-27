import AppKit
import Darwin
import WebKit

// The sidebar fixture uses local data and does not connect to the console.
enum KiraBridgeApp {
    static func isConsoleURL(_ url: URL?) -> Bool { false }
}

@main
struct SessionFixture {
    static func main() throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        FamilyLocalization.choose("en")
        let arguments = CommandLine.arguments
        let store = KirOSWorkspaceStore(url: URL(fileURLWithPath: arguments[1]))
        let launcher = URL(fileURLWithPath: arguments[2])
        let document = URL(fileURLWithPath: arguments[3])
        let executable = URL(fileURLWithPath: arguments[4])
        if let location = ProcessInfo.processInfo.environment["KIROS_BUDGET_FIXTURE_STATE"] {
            try testRealKirOSBudget(launcher: launcher, document: document, executable: executable,
                                    state: URL(fileURLWithPath: location))
            return
        }
        if let cli = ProcessInfo.processInfo.environment["KIROS_REAL_MODEL_PROBE"] {
            try testRealModelPicker(launcher: launcher, document: document, executable: executable, cli: cli)
            return
        }
        let hidden = FamilyTerminal(document: document, verifyStart: { true }) { _ in
            preconditionFailure("An offscreen terminal must not prepare a launch")
        }
        hidden.show(focus: false)
        precondition(wait { hidden.exitMessage == "family.kirosVisibleStartRequired" })
        precondition(hidden.processID == nil)
        let legacyStore = KirOSWorkspaceStore(url: store.url.deletingLastPathComponent()
            .appendingPathComponent("legacy-workspace.json"))
        let legacyWorkspace = KirOSWorkspaceController(store: legacyStore) { _, _, _ in
            preconditionFailure("A profile without a model must not prepare a terminal")
        }
        let legacyProfile = KirOSMember(cli: .codex)
        precondition(legacyProfile.profileDetail == "Codex · No model selected · Worker")
        precondition(KirOSMember(cli: .codex, model: "  ").launchModelLabel == "No model selected")
        let legacyTeam = KirOSTeam(name: "Legacy", members: [legacyProfile])
        precondition(legacyWorkspace.saveTeam(legacyTeam, expectedOriginal: nil))
        precondition(legacyWorkspace.addPane(for: legacyProfile.id) != nil)
        precondition(legacyWorkspace.selectedTeam?.members.first?.model == nil)
        precondition(controls(in: legacyWorkspace.view, as: NSTextField.self).contains {
            !$0.isHidden && $0.stringValue == "Choose a model for this profile in the team editor."
        })
        var created: [FamilyTerminal] = []
        var released: Set<String> = []
        var confirmFirstStart: (() -> Void)?
        let inboxMessageID = "tm-0123456789abcdef0123456789abcdef"
        var sendInboxProbe = false
        var probeAcknowledged = false
        let socketDirectory = ProcessInfo.processInfo.environment["KIROS_FIXTURE_SOCKET_DIR"]!
        var births: [String: UInt64] = [:]
        func controlPath(_ route: String) -> String {
            socketDirectory + "/" + route.replacingOccurrences(of: "#", with: "-") + ".sock"
        }
        let workspace = KirOSWorkspaceController(store: store) { _, _, _ in
            let route = "codex#\(created.count + 1)"
            let command = FamilyTerminal.Command(launcher: launcher, executable: executable,
                                                 arguments: [], environment: nil)
            let result = FamilyTerminal(document: document, verifyStart: { true }, localize: { L($0) },
                                        startSurface: { $0.window != nil && !$0.isHiddenOrHasHiddenAncestor },
                                        allowsWorkerInbox: { true }, allowsTerminalControl: { true },
                                        readClipboard: { "clipboard-draft" }) { complete in
                var prepared = FamilyTerminal.Prepared(command: command, bridgeSessionID: route) { done in
                    DispatchQueue.main.async {
                        released.insert(route)
                        done(0)
                    }
                }
                prepared.controlSocket = controlPath(route)
                prepared.readInbox = { completed in
                    let messages: [FamilyTerminal.InboxMessage] = route == "codex#1" && sendInboxProbe
                        ? [.init(id: inboxMessageID, sender: "chatgpt", body: "Native direct probe",
                                 acknowledged: probeAcknowledged, fresh: !probeAcknowledged)] : []
                    completed(.init(session: route, messages: messages))
                }
                prepared.inspectWorkerInput = { frame, completed in
                    if frame["confirm_model_label"] != nil {
                        completed((try? inspectFrame(frame)["confirmed"] as? Bool) == true)
                        return
                    }
                    let compact = { (value: String) in value.filter { !$0.isWhitespace } }
                    completed(frame["after"].map { compact($0).contains(compact(frame["prompt"]!)) } ?? true)
                }
                prepared.claimWorkerTurn = { message, completed in
                    completed(route == "codex#1" && message == inboxMessageID)
                }
                prepared.reportStart = { pid, birth, done in
                    births[route] = birth
                    let confirm = { done(pid > 1 && birth > 0) }
                    if route == "codex#1" {
                        confirmFirstStart = confirm
                    } else {
                        DispatchQueue.main.async { confirm() }
                    }
                }
                complete(.success(prepared))
            }
            created.append(result)
            return result
        }
        let owner = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: 610),
                             styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        owner.isReleasedWhenClosed = false
        let surface = NSViewController()
        surface.view = SurfaceView(frame: .zero)
        let sidebar = AgentSidebarViewController()
        let inspector = InspectorViewController()
        for controller in [sidebar, workspace, inspector] {
            surface.addChild(controller)
            surface.view.addSubview(controller.view)
        }
        func resize(_ width: CGFloat, height: CGFloat, showsSidebar: Bool = true, showsInspector: Bool = true) {
            owner.setContentSize(NSSize(width: width, height: height))
            let left: CGFloat = showsSidebar ? 292 : 0
            let right: CGFloat = showsInspector ? 292 : 0
            sidebar.view.isHidden = !showsSidebar
            sidebar.view.frame = NSRect(x: 0, y: 0, width: left, height: height)
            workspace.showsTeamMenuInCenter = true
            workspace.view.frame = NSRect(x: left, y: 0, width: width - left - right, height: height)
            inspector.view.isHidden = !showsInspector
            inspector.view.frame = NSRect(x: width - right, y: 0, width: right, height: height)
            surface.view.layoutSubtreeIfNeeded()
        }
        owner.contentViewController = surface
        let workFolder = store.url.deletingLastPathComponent().appendingPathComponent("results")
        try FileManager.default.createDirectory(at: workFolder, withIntermediateDirectories: true)
        try "Fixture output\n".write(to: workFolder.appendingPathComponent("result.txt"),
                                     atomically: true, encoding: .utf8)
        sidebar.onCreateKirOSTeam = { workspace.createTeam() }
        sidebar.onAddSoloWorker = { workspace.addSoloWorker() }
        sidebar.onSelectKirOSTeam = { workspace.selectTeam($0) }
        sidebar.onSelectKirOSMember = { workspace.selectProfile($0) }
        sidebar.onEditKirOSTeam = { workspace.editSelectedTeam() }
        sidebar.onEditKirOSMember = { workspace.editTeamMember($0) }
        workspace.onContextChanged = { [weak workspace] team, member in
            workspace?.showsTeamMenuInCenter = true
            sidebar.showKirOS(team: team, choices: workspace?.workspace.teamChoices ?? [],
                              member: member?.id, visible: true,
                              processes: workspace?.profileProcesses ?? [:])
            inspector.showKirOS(team == nil ? nil : workFolder, team: team, member: member, visible: true)
        }
        sidebar.showKirOS(team: nil, choices: [], member: nil, visible: true)
        inspector.showKirOS(nil, team: nil, member: nil, visible: true)
        resize(1484, height: 610)
        workspace.show()
        let worker = KirOSMember(name: "Review", cli: .codex, model: "fixture-model")
        let coordinator = KirOSMember(cli: .claude, model: "fixture-coordinator-model", role: .coordinator)
        let team = KirOSTeam(name: "Source", threadID: "fixture-thread", bridgeTeamID: "test-team",
                             members: [worker, coordinator])
        precondition(!button("New team", in: owner).isHiddenOrHasHiddenAncestor)
        precondition(!button("Add solo worker", in: owner).isHiddenOrHasHiddenAncestor)
        var firstQuery: KirOSTeamModelQuery?
        var latestQuery: KirOSTeamModelQuery?
        workspace.readTeamModels = { query, done in
            if firstQuery == nil { firstQuery = query }
            latestQuery = query
            if query.cli == .qwen { done(nil); return }
            done(KirOSTeamModelOptions(cli: query.cli, status: "available",
                                       models: ["catalogue-model", "paid-model", "unpriced-model"],
                                       pricing: [
                                           "catalogue-model": KirOSModelPrice(free: true, input: "0", output: "0"),
                                           "paid-model": KirOSModelPrice(free: false, input: "1", output: "2"),
                                       ], credential_status: "unverified",
                                       account_balance: KirOSAccountBalance(
                                           account_id: "B", status: "unavailable",
                                           remaining_microusd: nil, as_of: nil, certain: nil)))
        }
        precondition(workspace.isSolo && workspace.selectedTeam == nil)
        precondition(controls(in: sidebar.view, as: AgentRowView.self).isEmpty)
        func snapshot(_ view: NSView, _ file: String) throws {
            guard let path = ProcessInfo.processInfo.environment["KIROS_WORKSPACE_CAPTURE"] else { return }
            let directory = URL(fileURLWithPath: path, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try capture(view, terminals: [], to: directory.appendingPathComponent(file))
        }
        try snapshot(surface.view, "entry.png")
        button("Add solo worker", in: owner).performClick(nil)
        let soloSheet = owner.attachedSheet!
        precondition(firstQuery?.cli == .codex && firstQuery?.workspaceID == nil && firstQuery?.memberID == nil)
        precondition(workspace.selectedTeam == nil && created.isEmpty)
        controls(in: soloSheet.contentView!, as: NSComboBox.self).first!.selectItem(at: 0)
        button("Confirm selection", in: soloSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        precondition(workspace.selectedTeam?.isSolo == true && workspace.workspace.teamChoices.isEmpty)
        let soloID = workspace.selectedTeam!.members[0].id
        button("Edit profile", in: owner).performClick(nil)
        let soloEdit = owner.attachedSheet!
        precondition(latestQuery?.workspaceID == KirOSTeam.soloID && latestQuery?.memberID == soloID)
        field("Member name", in: soloEdit).stringValue = "Solo fixture"
        button("Confirm selection", in: soloEdit).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        precondition(workspace.selectedTeam?.members.count == 1 && workspace.selectedProfile?.id == soloID)
        precondition(workspace.selectedProfile?.name == "Solo fixture" && workspace.selectedProfile?.role == .worker)
        precondition(workspace.selectedTeam?.bridgeTeamID == nil && created.isEmpty)
        let soloCard = controls(in: sidebar.view, as: AgentRowView.self).first!
        precondition((soloCard.accessibilityValue() as? String)?.contains("Not started") == true)
        precondition(soloCard.accessibilityPerformPress() && created.isEmpty)
        precondition(!button("Start", in: owner).isHiddenOrHasHiddenAncestor)
        print("Solo shows Add worker, confirms the card, and offers a separate visible Start")
        workspace.createTeam()
        let createSheet = owner.attachedSheet!
        precondition(field("ThreadDesk link", in: createSheet).isHiddenOrHasHiddenAncestor)
        precondition(field("KiraBridge link", in: createSheet).isHiddenOrHasHiddenAncestor)
        button("Show optional links", in: createSheet).performClick(nil)
        precondition(!field("ThreadDesk link", in: createSheet).isHiddenOrHasHiddenAncestor)
        button("Show optional links", in: createSheet).performClick(nil)
        field("Team name", in: createSheet).stringValue = "Other"
        button("Add worker", in: createSheet).performClick(nil)
        let modelPicker = controls(in: createSheet.contentView!, as: NSComboBox.self).first!
        precondition(!modelPicker.isEditable && modelPicker.numberOfItems == 1)
        precondition(modelPicker.itemObjectValue(at: 0) as? String == "catalogue-model — free")
        precondition(modelPicker.stringValue.isEmpty)
        precondition(controls(in: createSheet.contentView!, as: NSTextField.self).contains {
            $0.stringValue == "B: balance unavailable" && !$0.isHiddenOrHasHiddenAncestor
        })
        button("Save", in: createSheet).performClick(nil)
        precondition(owner.attachedSheet === createSheet && created.isEmpty)
        let cliPicker = controls(in: createSheet.contentView!, as: NSPopUpButton.self).first {
            $0.accessibilityLabel() == "CLI"
        }!
        cliPicker.selectItem(withTitle: "Qwen")
        NSApp.sendAction(cliPicker.action!, to: cliPicker.target, from: cliPicker)
        precondition(!modelPicker.isEnabled)
        precondition(controls(in: createSheet.contentView!, as: NSTextField.self).contains {
            $0.stringValue.hasPrefix("No catalogue.") && !$0.isHiddenOrHasHiddenAncestor
        })
        try snapshot(createSheet.contentView!, "qwen.png")
        cliPicker.selectItem(withTitle: "Codex")
        NSApp.sendAction(cliPicker.action!, to: cliPicker.target, from: cliPicker)
        let initialWidth = createSheet.frame.width
        modelPicker.selectItem(at: 0)
        precondition(wait {
            !controls(in: createSheet.contentView!, as: NSTextField.self).contains {
                $0.stringValue.hasPrefix("Choose a confirmed") && !$0.isHiddenOrHasHiddenAncestor
            }
        })
        button("Show costs", in: createSheet).performClick(nil)
        createSheet.contentView?.layoutSubtreeIfNeeded()
        precondition(createSheet.frame.width == initialWidth)
        try snapshot(createSheet.contentView!, "costs.png")
        button("Save", in: createSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let second = workspace.selectedTeam!
        precondition(second.name == "Other" && second.members.count == 1)
        precondition(second.members[0].model == "catalogue-model" && second.members[0].role == .worker)
        precondition(created.isEmpty)
        workspace.readTeamModels = nil
        precondition(workspace.saveTeam(team, expectedOriginal: nil))
        workspace.createTeam()
        let duplicateSheet = owner.attachedSheet!
        field("Team name", in: duplicateSheet).stringValue = "  other "
        button("Save", in: duplicateSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let duplicate = workspace.selectedTeam!
        precondition(duplicate.id != second.id && duplicate.name == "other" && created.isEmpty)
        let teamPicker = controls(in: sidebar.view, as: NSPopUpButton.self).first!
        precondition(teamPicker.titleOfSelectedItem == "other · 2")
        teamPicker.selectItem(withTitle: "Other · 1")
        NSApp.sendAction(teamPicker.action!, to: teamPicker.target, from: teamPicker)
        precondition(workspace.selectedTeam?.id == second.id)
        teamPicker.selectItem(withTitle: "Source")
        NSApp.sendAction(teamPicker.action!, to: teamPicker.target, from: teamPicker)
        precondition(teamPicker.titleOfSelectedItem == "Source")
        let row = controls(in: sidebar.view, as: AgentRowView.self).first {
            $0.accessibilityLabel() == "Review, Codex · fixture-model · Worker"
        }!
        sidebar.view.layoutSubtreeIfNeeded()
        precondition(row.accessibilityValue() as? String == "No local session · Work unverified")
        let workerRoles = controls(in: row.superview!, as: NSButton.self)
        precondition(workerRoles.map(\.title) == ["Change role"] && workerRoles[0].isEnabled)
        precondition(workerRoles[0].frame.width >= 110)
        let coordinatorRow = controls(in: sidebar.view, as: AgentRowView.self).first {
            $0.accessibilityLabel() == "Claude, Claude · fixture-coordinator-model · Coordinator"
        }!
        let coordinatorRoles = controls(in: coordinatorRow.superview!, as: NSButton.self)
        precondition(coordinatorRoles.map(\.title) == ["Change role"])
        workerRoles[0].performClick(nil)
        let roleSheet = owner.attachedSheet!
        precondition((roleSheet.initialFirstResponder as? NSTextField)?.stringValue == "Review")
        precondition(workspace.selectedTeam == team && created.isEmpty)
        button("Cancel", in: roleSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        precondition(row.accessibilityPerformPress() && workspace.selectedProfile == worker && created.isEmpty)
        let properties = controls(in: workspace.view, as: NSSegmentedControl.self).first {
            $0.accessibilityLabel() == "Profile properties"
        }!
        precondition((0..<properties.segmentCount).compactMap { properties.label(forSegment: $0) } == [
            "Overview", "Configuration", "Sessions", "Communication", "Permissions",
        ])
        func chooseProperties(_ index: Int) {
            properties.selectedSegment = index
            NSApp.sendAction(properties.action!, to: properties.target, from: properties)
        }
        func propertyText(_ value: String) -> Bool {
            controls(in: workspace.view, as: NSTextField.self).contains {
                $0.stringValue == value && !$0.isHiddenOrHasHiddenAncestor
            }
        }
        precondition(properties.selectedSegment == 0 && propertyText("Launch model · fixture-model"))
        chooseProperties(1)
        let editProfile = controls(in: workspace.view, as: NSButton.self).first {
            $0.title == "Edit team" && !$0.isHiddenOrHasHiddenAncestor
        }!
        editProfile.performClick(nil)
        let profileSheet = owner.attachedSheet!
        precondition((profileSheet.initialFirstResponder as? NSTextField)?.stringValue == "Review")
        button("Cancel", in: profileSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        chooseProperties(2)
        precondition(propertyText("No owned sessions in this workspace."))
        chooseProperties(3)
        precondition(propertyText("KiraBridge team link saved."))
        precondition(propertyText("Messaging status for this profile is unavailable here."))
        chooseProperties(4)
        precondition(propertyText("Approval status for this profile is unavailable here."))
        button("Back to terminals", in: owner).performClick(nil)
        precondition(properties.isHiddenOrHasHiddenAncestor && workspace.selectedTeam == team && created.isEmpty)
        let newSession = controls(in: workspace.view, as: NSPopUpButton.self).first {
            $0.accessibilityLabel() == "New session"
        }!
        let workerSession = newSession.item(at: 1)!
        precondition(workerSession.title == "Review · Codex · fixture-model · Worker")
        NSApp.sendAction(workerSession.action!, to: workerSession.target, from: workerSession)
        let first = workspace.selectedPane!.id
        let a = created[0]
        let pidA = awaitPID(a)
        let uuidA = a.sessionID
        precondition(wait { row.accessibilityValue() as? String == "Process unverified · Work unverified" })
        precondition(workspace.selectedTerminal === a && a.view.window === owner && !a.view.isHiddenOrHasHiddenAncestor)
        precondition(workspace.addPane(for: worker.id) == first)
        precondition(created.count == 1 && a.processID == pidA)
        precondition(confirmFirstStart != nil)
        confirmFirstStart?()
        confirmFirstStart = nil
        precondition(wait { row.accessibilityValue() as? String == "Process running · Work unverified" })
        precondition(coordinatorRow.accessibilityValue() as? String == "No local session · Work unverified")
        precondition(awaitText("owned-fixture: \(pidA)", in: a))
        workspace.editTeamMember(worker.id)
        let activeSheet = owner.attachedSheet!
        let runningModel = controls(in: activeSheet.contentView!, as: NSComboBox.self)
            .first { $0.stringValue == "fixture-model" }!
        precondition(!runningModel.isEnabled)
        precondition(runningModel.toolTip == "This running CLI cannot change models here.")
        button("Cancel", in: activeSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let beforeModelEdit = workspace.selectedTeam!
        var changedModel = beforeModelEdit
        changedModel.members[0].model = "replacement-model"
        precondition(!workspace.saveTeam(changedModel, expectedOriginal: beforeModelEdit))
        precondition(workspace.selectedTeam == beforeModelEdit && a.processID == pidA)
        precondition(row.accessibilityPerformPress() && properties.selectedSegment == 0)
        chooseProperties(2)
        precondition(!button("Review · Running · codex#1", in: owner).isHiddenOrHasHiddenAncestor)
        precondition(a.view.window === owner && a.processID == pidA && a.view.isHiddenOrHasHiddenAncestor)
        precondition(workspace.selectedPane?.id == first && workspace.selectedTerminal === a)
        button("Back to terminals", in: owner).performClick(nil)
        precondition(!a.view.isHiddenOrHasHiddenAncestor && a.sessionID == uuidA && a.processID == pidA)
        precondition(row.accessibilityPerformPress())
        func visibleTeamPickers() -> [NSButton] {
            controls(in: workspace.view, as: NSButton.self).filter {
                $0.accessibilityLabel() == "Choose team" && !$0.isHiddenOrHasHiddenAncestor
            }
        }
        func chooseCenterTeam(_ id: UUID, showing title: String) {
            let pickers = visibleTeamPickers()
            precondition(pickers.map(\.title) == [title])
            let item = pickers[0].menu!.items.first { $0.representedObject as? UUID == id }!
            NSApp.sendAction(item.action!, to: item.target, from: item)
        }
        precondition(visibleTeamPickers().map(\.title) == ["Source"])
        resize(820, height: 610, showsSidebar: false, showsInspector: false)
        precondition(!properties.isHiddenOrHasHiddenAncestor && visibleTeamPickers().map(\.title) == ["Source"])
        chooseCenterTeam(second.id, showing: "Source")
        precondition(workspace.selectedTeam?.id == second.id && properties.isHiddenOrHasHiddenAncestor)
        precondition(a.processID == pidA && a.sessionID == uuidA && created.count == 1)
        chooseCenterTeam(team.id, showing: "Other · 1")
        precondition(workspace.selectedTeam?.id == team.id && workspace.selectedPane?.id == first)
        precondition(workspace.selectedTerminal === a && a.processID == pidA && a.sessionID == uuidA)
        resize(1484, height: 610)
        precondition(visibleTeamPickers().map(\.title) == ["Source"])
        let currentRow = controls(in: sidebar.view, as: AgentRowView.self).first {
            $0.accessibilityLabel() == "Review, Codex · fixture-model · Worker"
        }!
        precondition(currentRow.accessibilityPerformPress())
        chooseProperties(2)
        let startSession = controls(in: workspace.view, as: NSButton.self).first {
            $0.title == "New session" && !$0.isHiddenOrHasHiddenAncestor
        }!
        let profileKey = team.id.uuidString.lowercased() + "." + worker.id.uuidString.lowercased()
        precondition(currentRow.accessibilityIdentifier() == "kiros.profile." + profileKey)
        precondition(properties.accessibilityIdentifier() == "kiros.profile-tabs." + profileKey)
        precondition(startSession.accessibilityIdentifier().hasPrefix("kiros.start." + profileKey + "."))
        startSession.performClick(nil)
        precondition(workspace.selectedPane?.id == first && created.count == 1)

        workspace.selectProfile(coordinator.id)
        chooseProperties(2)
        let coordinatorKey = team.id.uuidString.lowercased() + "." + coordinator.id.uuidString.lowercased()
        let staleStart = controls(in: workspace.view, as: NSButton.self).first {
            $0.accessibilityIdentifier().hasPrefix("kiros.start." + coordinatorKey + ".")
        }!
        let staleStartID = staleStart.accessibilityIdentifier()
        let previous = try store.load()
        var edited = previous
        let teamIndex = edited.teams.firstIndex { $0.id == team.id }!
        let memberIndex = edited.teams[teamIndex].members.firstIndex { $0.id == coordinator.id }!
        edited.teams[teamIndex].members[memberIndex].model = "fixture-fresh-model"
        try store.save(edited, expected: previous)
        staleStart.performClick(nil)
        precondition(created.count == 1)
        precondition(workspace.selectedProfile?.model == "fixture-fresh-model")
        let freshStart = controls(in: workspace.view, as: NSButton.self).first {
            $0.accessibilityIdentifier().hasPrefix("kiros.start." + coordinatorKey + ".")
        }!
        precondition(freshStart.accessibilityIdentifier() != staleStartID)
        let secondPane = workspace.addPane(for: coordinator.id)!
        precondition(secondPane != first && properties.isHiddenOrHasHiddenAncestor)
        let b = created[1]
        let pidB = awaitPID(b)
        precondition(wait { currentRow.accessibilityValue() as? String == "Process running · Work unverified" })
        precondition(pidB != pidA && b.sessionID != uuidA && b.view !== a.view)
        precondition(awaitText("owned-fixture: \(pidB)", in: b))
        precondition(a.view.window == nil && b.view.window === owner)

        workspace.setLayout(.grid)
        layout(workspace)
        let aHost = a.view.superview!.superview!
        let bHost = b.view.superview!.superview!
        let canvas = aHost.superview!
        precondition(a.view.window === owner && b.view.window === owner && aHost.frame.width > 150)
        precondition(aHost.frame.maxX < bHost.frame.minX)
        precondition(a.bridgeSessionID == "codex#1" && b.bridgeSessionID == "codex#2")
        sendInboxProbe = true
        precondition(wait { workerInboxText(a).contains("Native direct probe") }, "Missing worker inbox")
        precondition(awaitText("owned-echo:", in: a), "The worker never received Return")
        precondition(!workerInboxText(b).contains("Native direct probe"))
        precondition(workerInboxText(a).contains("Awaiting acknowledgement"))
        probeAcknowledged = true
        precondition(wait { workerInboxText(a).contains("Acknowledged") })
        print("Exact visible worker received a direct inbox probe and reflected its acknowledgement")

        func command(_ route: String, _ pid: pid_t, _ action: String,
                     _ args: [String: Any] = [:]) throws -> [String: Any] {
            let birth = births[route]!
            let request: [String: Any] = [
                "session": route, "expected_pid": Int(pid), "action": action,
                "generation": "fixture:\(pid):\(birth / 1_000_000)."
                    + String(format: "%06llu", birth % 1_000_000),
            ]
            return try terminalRequest(controlPath(route), request.merging(args) { _, value in value })
        }
        let readA = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        let readB = try command("codex#2", pidB, "bridge.read", ["tail": 65536])
        precondition((readA["text"] as? String)?.contains("owned-fixture: \(pidA)") == true)
        precondition((readB["text"] as? String)?.contains("owned-fixture: \(pidB)") == true)
        let stale = try command("codex#1", pidA, "bridge.input",
                                 ["expected_pid": Int(pidB), "text": "wrong-worker", "submit": true])
        precondition(stale["error"] as? String == "session_selection_changed")
        let sentA = try command("codex#1", pidA, "bridge.input", ["text": "first-only", "submit": true])
        let stagedB = try command("codex#2", pidB, "bridge.input",
                                  ["text": "second-only", "submit": false])
        precondition(sentA["return_sent"] as? Bool == true, "\(sentA)")
        precondition(stagedB["return_sent"] as? Bool == false, "\(stagedB)")
        let draftB = try command("codex#2", pidB, "bridge.read", ["tail": 65536])
        precondition((draftB["text"] as? String)?.contains("owned-echo: second-only") == false)
        let staleReturn = try command("codex#2", pidB, "bridge.input",
                                      ["key": "enter", "cursor": String(repeating: "0", count: 64)])
        precondition(staleReturn["error"] as? String == "visible_input_changed")
        let sentB = try command("codex#2", pidB, "bridge.input",
                                ["key": "enter", "cursor": draftB["next_cursor"] as! String])
        precondition(sentB["return_sent"] as? Bool == true, "\(sentB)")
        precondition(awaitText("owned-echo: first-only", in: a))
        precondition(awaitText("owned-echo: second-only", in: b))
        let aAfter = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        let bAfter = try command("codex#2", pidB, "bridge.read", ["tail": 65536])
        precondition((aAfter["text"] as? String)?.contains("second-only") == false)
        precondition((bAfter["text"] as? String)?.contains("first-only") == false)
        print("Both exact KirOS terminal endpoints respected process identity")
        let menuOpened = try command("codex#1", pidA, "bridge.input", ["text": "model-menu", "submit": true])
        precondition(menuOpened["return_sent"] as? Bool == true)
        precondition(awaitText("enter select · esc back", in: a))
        let menu = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        let menuCursor = menu["next_cursor"] as! String
        let wrongModel = try command("codex#1", pidA, "bridge.input",
                                     ["key": "enter", "cursor": menuCursor, "model_label": "GPT-Fixture"])
        precondition(wrongModel["error"] as? String == "session_busy", "\(wrongModel)")
        let moved = try command("codex#1", pidA, "bridge.input",
                                ["key": "up", "cursor": menuCursor, "model_label": "GPT-Fixture"])
        precondition(moved["navigation_key_sent"] as? String == "up" && moved["return_sent"] as? Bool == false,
                     "\(moved); frame: \(menu["text"] ?? "")")
        precondition(awaitText("Ready choice.", in: a))
        let highlighted = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        let highlightedCursor = highlighted["next_cursor"] as! String
        let replayedArrow = try command("codex#1", pidA, "bridge.input",
                                        ["key": "up", "cursor": menuCursor, "model_label": "GPT-Fixture"])
        precondition(replayedArrow["error"] as? String == "visible_input_changed")
        let rightModel = try command("codex#1", pidA, "bridge.input",
                                     ["key": "enter", "cursor": highlightedCursor, "model_label": "GPT-Fixture"])
        precondition(rightModel["return_sent"] as? Bool == true,
                     "\(rightModel); frame: \(highlighted["text"] ?? "")")
        precondition(awaitText("enter default · s session · esc back", in: a))
        let reasoning = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        let reasoningCursor = reasoning["next_cursor"] as! String
        let wouldSetDefault = try command("codex#1", pidA, "bridge.input",
                                          ["key": "enter", "cursor": reasoningCursor, "model_label": "GPT-Fixture"])
        precondition(wouldSetDefault["error"] as? String == "session_busy")
        let wrongEffort = try command("codex#1", pidA, "bridge.input",
                                      ["key": "session", "cursor": reasoningCursor,
                                       "model_label": "GPT-Fixture", "model_effort": "medium"])
        precondition(wrongEffort["error"] as? String == "session_busy")
        let sessionOnly = try command("codex#1", pidA, "bridge.input",
                                       ["key": "session", "cursor": reasoningCursor,
                                        "model_label": "GPT-Fixture", "model_effort": "low"])
        precondition(sessionOnly["session_key_sent"] as? Bool == true
                     && sessionOnly["return_sent"] as? Bool == false,
                     "\(sessionOnly); frame: \(reasoning["text"] ?? "")")
        precondition(awaitText("fixture-model-confirmed", in: a))
        let replayedModel = try command("codex#1", pidA, "bridge.input",
                                        ["key": "enter", "cursor": highlightedCursor, "model_label": "GPT-Fixture"])
        precondition(replayedModel["error"] as? String == "visible_input_changed")
        let updatedMenu = try command("codex#1", pidA, "bridge.read", ["tail": 65536])
        precondition((updatedMenu["text"] as? String)?.components(separatedBy: "fixture-model-confirmed").count == 2)
        print("Native model confirmation wrote Return once for the exact highlighted choice")
        let paste = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
                                     timestamp: 0, windowNumber: owner.windowNumber, context: nil,
                                     characters: "v", charactersIgnoringModifiers: "v",
                                     isARepeat: false, keyCode: 9)!
        precondition(b.view.performKeyEquivalent(with: paste))
        precondition(awaitText("clipboard-draft", in: b))
        let pasted = try command("codex#2", pidB, "bridge.read", ["tail": 65536])
        precondition((pasted["text"] as? String)?.contains("owned-echo: clipboard-draft") == false)
        b.view.evaluateJavaScript("terminal.input('\\r', true)")
        precondition(awaitText("owned-echo: clipboard-draft", in: b))
        print("Command-V filled the visible terminal and waited for explicit Return")

        if let location = ProcessInfo.processInfo.environment["KIROS_WORKSPACE_CAPTURE"] {
            let directory = URL(fileURLWithPath: location, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try capture(surface.view, terminals: [a, b], to: directory.appendingPathComponent("workspace-wide.png"))
            resize(670, height: 565, showsSidebar: false, showsInspector: false)
            layout(workspace)
            precondition(controls(in: workspace.view, as: NSButton.self).contains {
                $0.title == "Source" && !$0.isHiddenOrHasHiddenAncestor
            })
            try capture(surface.view, terminals: [a, b], to: directory.appendingPathComponent("workspace-narrow.png"))
            resize(1484, height: 610)
        }

        workspace.setLayout(.horizontal)
        layout(workspace)
        let beforeSplit = aHost.frame.width
        let oldColumns = expectPTYSize(a).columns
        let divider = canvas.subviews.first { $0.frame.width == 6 && $0.frame.height == canvas.bounds.height }!
        drag(divider, by: NSPoint(x: 45, y: 0), in: owner)
        layout(workspace)
        precondition(aHost.frame.width > beforeSplit + 40)
        // The WebKit renderer handles ResizeObserver after AppKit has resized the host.
        var resizedColumns = 0
        var readingColumns = false
        precondition(wait {
            if resizedColumns > oldColumns { return true }
            if !readingColumns {
                readingColumns = true
                a.view.evaluateJavaScript("terminal.cols") { result, _ in
                    resizedColumns = result as? Int ?? 0
                    readingColumns = false
                }
            }
            return false
        })
        precondition(expectPTYSize(a).columns > oldColumns)
        let horizontalWeight = workspace.selectedTeam!.layout.panes[0].horizontalWeight

        workspace.setLayout(.vertical)
        layout(workspace)
        precondition(aHost.frame.maxY < bHost.frame.minY)
        let beforeVertical = aHost.frame.height
        let horizontalDivider = canvas.subviews.first { $0.frame.height == 6 && $0.frame.width == canvas.bounds.width }!
        drag(horizontalDivider, by: NSPoint(x: 0, y: 35), in: owner)
        layout(workspace)
        precondition(aHost.frame.height > beforeVertical + 30,
                     "Vertical split before=\(beforeVertical) after=\(aHost.frame.height) canvas=\(canvas.bounds)")

        workspace.setLayout(.free)
        layout(workspace)
        precondition(aHost.frame.intersects(bHost.frame))
        let start = aHost.frame
        let move = aHost.subviews.first { $0.toolTip == "Drag to move" }!
        drag(move, by: NSPoint(x: 40, y: 28), in: owner)
        layout(workspace)
        precondition(aHost.frame.minX > start.minX + 30 && aHost.frame.minY > start.minY + 18)
        let handle = aHost.subviews.first { $0.toolTip == "Drag to resize" }!
        drag(handle, by: NSPoint(x: 35, y: 26), in: owner)
        layout(workspace)
        precondition(aHost.frame.width > start.width + 25 && aHost.frame.height > start.height + 16)
        let freeFrame = workspace.selectedTeam!.layout.panes[0].frame

        workspace.selectPane(first, focus: false)
        workspace.toggleMaximize()
        layout(workspace)
        precondition(aHost.frame == canvas.bounds && b.view.window == nil)
        workspace.toggleMaximize()
        layout(workspace)
        precondition(aHost.frame != canvas.bounds && b.view.window === owner)

        workspace.detachSelected()
        let floating = a.view.window!
        let visibleWorker = controls(in: sidebar.view, as: AgentRowView.self).first {
            $0.accessibilityIdentifier() == "kiros.profile." + profileKey
        }!
        precondition(visibleWorker.accessibilityValue() as? String ==
                     "Process running separately · Work unverified")
        precondition(floating !== owner && a.processID == pidA && a.sessionID == uuidA)
        precondition(floating.contentView === a.view && floating.title.contains("codex#1"))
        a.view.evaluateJavaScript("terminal.paste('detached-state\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: detached-state", in: a))
        teamPicker.selectItem(withTitle: "Other · 1")
        NSApp.sendAction(teamPicker.action!, to: teamPicker.target, from: teamPicker)
        precondition(workspace.selectedTeam?.id == second.id)
        precondition(a.view.window === floating && b.view.window == nil && b.processID == pidB)
        b.view.evaluateJavaScript("terminal.paste('hidden-team\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: hidden-team", in: b))
        teamPicker.selectItem(withTitle: "Source")
        NSApp.sendAction(teamPicker.action!, to: teamPicker.target, from: teamPicker)
        precondition(workspace.selectedTeam?.id == team.id)
        precondition(a.view.window === floating && b.view.window === owner)
        precondition(workspace.windowShouldClose(floating) == false && a.view.window === owner)
        a.view.evaluateJavaScript("terminal.paste('attached-state\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: attached-state", in: a))
        precondition(awaitText("owned-echo: detached-state", in: a))

        let roleControl = controls(in: sidebar.view, as: NSButton.self).first { $0.title == "Change role" }!
        roleControl.performClick(nil)
        let editSheet = owner.attachedSheet!
        let roles = controls(in: editSheet.contentView!, as: NSPopUpButton.self).filter {
            $0.accessibilityLabel() == "Team role"
        }
        precondition(roles.count == 2 && roles[1].indexOfSelectedItem == 1)
        roles[0].selectItem(at: 1)
        NSApp.sendAction(roles[0].action!, to: roles[0].target, from: roles[0])
        precondition(roles[1].indexOfSelectedItem == 0)
        field("Team name", in: editSheet).stringValue = "Source renamed"
        button("Save", in: editSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        precondition(a.processID == pidA && b.processID == pidB && a.sessionID == uuidA && created.count == 2)
        precondition(workspace.selectedPane?.id == first && workspace.selectedTerminal === a)

        let reloaded = KirOSWorkspaceController(store: store) { _, _, _ in
            preconditionFailure("Restoring a layout must not launch a child")
        }
        reloaded.show()
        let restored = reloaded.selectedTeam!
        precondition(restored.name == "Source renamed" && restored.members[0].role == .coordinator)
        precondition(restored.members[0].model == worker.model && restored.members[1].role == .worker)
        precondition(restored.bridgeTeamID == "test-team" && restored.threadID == "fixture-thread")
        precondition(restored.layout.mode == .free && restored.layout.selectedPaneID == first)
        precondition(restored.layout.panes.map(\.id) == [first, secondPane])
        precondition(restored.layout.panes[0].frame == freeFrame)
        precondition(restored.layout.panes[0].horizontalWeight == horizontalWeight)
        precondition(reloaded.selectedTerminal == nil)
        precondition(reloaded.profileProcesses[worker.id] == [.saved]
                     && reloaded.profileProcesses[coordinator.id] == [.saved])

        workspace.editSelectedTeam()
        let staleSheet = owner.attachedSheet!
        field("Team name", in: staleSheet).stringValue = "Stale edit"
        let otherHost = KirOSWorkspaceController(store: store) { _, _, _ in
            preconditionFailure("Refreshing another host must not launch a child")
        }
        otherHost.show()
        let originalConcurrent = otherHost.selectedTeam!
        var concurrent = originalConcurrent
        concurrent.name = "Edited elsewhere"
        precondition(otherHost.saveTeam(concurrent, expectedOriginal: originalConcurrent))
        precondition(wait { workspace.selectedTeam?.name == "Edited elsewhere" })
        precondition(a.processID == pidA && b.processID == pidB)
        button("Save", in: staleSheet).performClick(nil)
        precondition(owner.attachedSheet === staleSheet)
        precondition(controls(in: staleSheet.contentView!, as: NSTextField.self).contains {
            !$0.isHiddenOrHasHiddenAncestor && $0.stringValue.contains("This team changed in another app")
        })
        button("Cancel", in: staleSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let persisted = try store.load()
        precondition(persisted.teams.first { $0.id == team.id } == concurrent &&
                     workspace.selectedTeam?.name == "Edited elsewhere")
        precondition(a.processID == pidA && b.processID == pidB)
        workspace.editSelectedTeam()
        let freshSheet = owner.attachedSheet!
        field("Team name", in: freshSheet).stringValue = "Edited after refresh"
        button("Save", in: freshSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let preserved = try store.load()
        precondition(preserved.teams.first { $0.id == team.id }?.name == "Edited after refresh")
        precondition(workspace.selectedTeam?.name == "Edited after refresh")
        precondition(a.processID == pidA && b.processID == pidB)

        workspace.selectTeam(nil)
        precondition(workspace.isSolo && workspace.selectedTeam?.bridgeTeamID == nil)
        let savedSoloCard = controls(in: sidebar.view, as: AgentRowView.self).first!
        precondition(savedSoloCard.accessibilityPerformPress() && created.count == 2)
        button("Start", in: owner).performClick(nil)
        precondition(created.count == 3)
        let soloTerminal = created[2]
        let soloPID = awaitPID(soloTerminal)
        precondition(soloTerminal.view.window === owner && !soloTerminal.view.isHiddenOrHasHiddenAncestor)
        precondition(awaitText("owned-fixture: \(soloPID)", in: soloTerminal))
        precondition(a.processID == pidA && b.processID == pidB)
        let order = try command("codex#3", soloPID, "bridge.input",
                                ["text": "sum 17 25", "submit": true])
        precondition(order["return_sent"] as? Bool == true)
        precondition(awaitText("owned-sum: 42", in: soloTerminal))
        let result = try command("codex#3", soloPID, "bridge.read", ["tail": 65536])
        precondition((result["text"] as? String)?.contains("owned-sum: 42") == true)
        if let path = ProcessInfo.processInfo.environment["KIROS_WORKSPACE_CAPTURE"] {
            try capture(surface.view, terminals: [soloTerminal],
                        to: URL(fileURLWithPath: path).appendingPathComponent("solo-result.png"))
        }
        print("Explicit Start opened the solo worker terminal in the same workspace")

        var closed = false
        workspace.closeTerminals { closed = true }
        precondition(wait { closed && absent(pidA) && absent(pidB) && absent(soloPID) })
        precondition(released == ["codex#1", "codex#2", "codex#3"])
        owner.close()
        print("Two real PTYs retained across layouts, detach, reattach and team changes")
    }

    static func controls<T: NSView>(in view: NSView, as type: T.Type) -> [T] {
        (view as? T).map { [$0] } ?? view.subviews.flatMap { controls(in: $0, as: type) }
    }

    static func field(_ label: String, in window: NSWindow) -> NSTextField {
        controls(in: window.contentView!, as: NSTextField.self).first { $0.accessibilityLabel() == label }!
    }

    static func button(_ title: String, in window: NSWindow) -> NSButton {
        controls(in: window.contentView!, as: NSButton.self).first { $0.title == title }!
    }

    static func capture(_ view: NSView, terminals: [FamilyTerminal], to url: URL) throws {
        view.layoutSubtreeIfNeeded()
        guard let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { throw CocoaError(.fileWriteUnknown) }
        view.cacheDisplay(in: view.bounds, to: bitmap)
        for terminal in terminals {
            var snapshot: NSImage?
            var finished = false
            terminal.view.takeSnapshot(with: nil) { image, _ in snapshot = image; finished = true }
            let end = Date().addingTimeInterval(2)
            while !finished && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
            guard let snapshot, let context = NSGraphicsContext(bitmapImageRep: bitmap) else { continue }
            let frame = terminal.view.convert(terminal.view.bounds, to: view)
            let unflipped = NSRect(x: frame.minX, y: view.bounds.height - frame.maxY,
                                  width: frame.width, height: frame.height)
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = context
            snapshot.draw(in: unflipped, from: .zero, operation: .sourceOver, fraction: 1)
            NSGraphicsContext.restoreGraphicsState()
        }
        guard let png = bitmap.representation(using: .png, properties: [:]) else { throw CocoaError(.fileWriteUnknown) }
        try png.write(to: url)
    }

    static func expectPTYSize(_ terminal: FamilyTerminal) -> (rows: Int, columns: Int) {
        var value: String?
        terminal.view.evaluateJavaScript("terminal.rows + ' ' + terminal.cols") { result, _ in
            value = result as? String
        }
        precondition(wait { value != nil })
        terminal.view.evaluateJavaScript("terminal.paste('size\\n');", completionHandler: nil)
        precondition(awaitText("owned-size: \(value!)", in: terminal))
        let parts = value!.split(separator: " ").compactMap { Int($0) }
        return (parts[0], parts[1])
    }

    static func layout(_ controller: KirOSWorkspaceController) {
        controller.view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.06))
        controller.view.layoutSubtreeIfNeeded()
    }

    static func inspectFrame(_ frame: [String: String], cli: String = "codex") throws -> [String: Any] {
        let process = Process()
        process.executableURL = URL(fileURLWithPath:
            ProcessInfo.processInfo.environment["KIROS_FIXTURE_PYTHON"]!)
        process.arguments = ["-B", "-m", "kirabridge.kiros_terminal_frame", cli]
        let input = Pipe(), output = Pipe()
        process.standardInput = input
        process.standardOutput = output
        try process.run()
        try input.fileHandleForWriting.write(contentsOf: JSONSerialization.data(withJSONObject: frame))
        try input.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        precondition(process.terminationStatus == 0)
        return try JSONSerialization.jsonObject(with: result) as! [String: Any]
    }

    static func testRealKirOSBudget(launcher: URL, document: URL, executable: URL, state: URL) throws {
        let terminal = FamilyTerminal(document: document, verifyStart: { true },
                                      startSurface: { $0.window != nil && !$0.isHiddenOrHasHiddenAncestor }) {
            complete in
            complete(.success(.init(command: .init(
                launcher: launcher, executable: executable, arguments: [], environment: nil
            ))))
        }
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 640),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = terminal.view
        window.orderFrontRegardless()
        terminal.show(focus: false)
        let pid = awaitPID(terminal)
        precondition(awaitText("kiros>", in: terminal, timeout: 20),
                     "KirOS never showed its initial prompt (PTY PID \(pid))")
        terminal.view.evaluateJavaScript("terminal.input('/model', true)")
        precondition(awaitText("/model", in: terminal))
        terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
        precondition(awaitText("KiraBridge access: openrouter", in: terminal))
        precondition(awaitText("paid, USD per 1M tokens: input 0.0498 / output 0.1992", in: terminal))
        terminal.view.evaluateJavaScript("terminal.input('synthetic desktop turn', true)")
        precondition(awaitText("synthetic desktop turn", in: terminal))
        terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
        precondition(awaitText("press Enter to continue", in: terminal))
        try String(pid).write(to: state.appendingPathComponent("paused"), atomically: true, encoding: .utf8)
        let allowed = state.appendingPathComponent("approved").path
        precondition(wait { FileManager.default.fileExists(atPath: allowed) })
        terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
        precondition(awaitText("Synthetic answer", in: terminal))
        precondition(terminal.processID == pid)
        try String(pid).write(to: state.appendingPathComponent("completed"), atomically: true, encoding: .utf8)
        terminal.close()
        precondition(wait { absent(pid) })
    }

    static func testRealModelPicker(launcher: URL, document: URL, executable: URL, cli: String) throws {
        let environment = ProcessInfo.processInfo.environment
        let socket = environment["KIROS_FIXTURE_SOCKET_DIR"]! + "/real-model.sock"
        let route = "\(cli)#1"
        var birth: UInt64 = 0
        let terminal = FamilyTerminal(document: document, verifyStart: { true },
                                      startSurface: { $0.window != nil && !$0.isHiddenOrHasHiddenAncestor },
                                      allowsTerminalControl: { true }) { complete in
            var prepared = FamilyTerminal.Prepared(
                command: .init(launcher: launcher, executable: executable, arguments: [], environment: nil),
                bridgeSessionID: route
            )
            prepared.controlSocket = socket
            prepared.allowsClaudeSessionModelKey = cli == "claude"
            prepared.inspectWorkerInput = { frame, completed in
                completed((try? inspectFrame(frame, cli: cli)["confirmed"] as? Bool) == true)
            }
            prepared.reportStart = { pid, started, done in
                birth = started
                done(pid > 1 && started > 0)
            }
            complete(.success(prepared))
        }
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 680),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = terminal.view
        window.orderFrontRegardless()
        terminal.show(focus: false)
        precondition(wait { terminal.processID != nil },
                     "Offline CLI did not start: \(terminal.exitMessage ?? "no terminal error")")
        let pid = terminal.processID!
        precondition(wait { birth > 0 && terminal.processConfirmed })
        let generation = "fixture:\(pid):\(birth / 1_000_000)."
            + String(format: "%06llu", birth % 1_000_000)
        func request(_ action: String, _ details: [String: Any]) throws -> [String: Any] {
            let identity: [String: Any] = [
                "session": route, "expected_pid": Int(pid), "generation": generation, "action": action,
            ]
            return try terminalRequest(socket, identity.merging(details) { _, rhs in rhs })
        }
        func screen() throws -> [String: Any] {
            let result = try request("bridge.read", ["tail": 65536])
            precondition(result["next_cursor"] is String, "\(result)")
            return result
        }
        if cli == "claude" {
            let readyBy = Date().addingTimeInterval(35)
            while Date() < readyBy && !awaitText("Sonnet 5.5 · API Usage Billing", in: terminal) {}
            precondition(awaitText("Sonnet 5.5 · API Usage Billing", in: terminal))
            let capability = try request("bridge.model_capabilities", [:])
            precondition(capability["claude_session_model_key_available"] as? Bool == true)
            terminal.view.evaluateJavaScript("terminal.input('/model', true)")
            precondition(awaitText("Switch model (currently Sonnet 5.5)", in: terminal))
            terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
            precondition(awaitText("s to use this session only", in: terminal))
            let menu = try screen()
            let moved = try request("bridge.input", [
                "key": "down", "cursor": menu["next_cursor"]!, "model_label": "Haiku 5.5",
            ])
            precondition(moved["navigation_key_sent"] as? String == "down", "\(moved); \(menu)")
            precondition(awaitText("❯ 5. Haiku", in: terminal))
            let highlighted = try screen()
            let requestFields: [String: Any] = [
                "cursor": highlighted["next_cursor"]!, "model_label": "Haiku 5.5",
            ]
            let wrongScope = try request("bridge.input", requestFields.merging(["key": "enter"]) { _, rhs in rhs })
            precondition(wrongScope["error"] as? String == "session_busy", "\(wrongScope)")
            let selected = try request("bridge.input", requestFields.merging(["key": "session"]) { _, rhs in rhs })
            precondition(selected["session_key_sent"] as? Bool == true, "\(selected)")
            precondition(awaitText("Set model to Haiku 5.5 for this session only", in: terminal))
            let result = try screen()
            let observed = try inspectFrame([
                "before": result["text"] as! String, "observe_model_menu": "true",
            ], cli: cli)
            precondition(observed["current_model_footer"] as? [String: String] == ["label": "Haiku 5.5"], "\(observed)")
            precondition(terminal.processID == pid)
            terminal.close()
            print("Real Claude changed model in the same native KirOS PTY without changing defaults")
            return
        }
        if cli == "opencode" {
            let initial = "Big Pickle OpenCode Zen"
            let readyBy = Date().addingTimeInterval(35)
            while Date() < readyBy && !awaitText(initial, in: terminal) {}
            precondition(awaitText(initial, in: terminal))
            terminal.view.evaluateJavaScript("terminal.input('/models', true)")
            precondition(awaitText("/models", in: terminal))
            terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
            precondition(awaitText("Select model", in: terminal))
            let picker = try screen()
            precondition(picker["opencode_model_highlight"] as? String == "Big Pickle", "\(picker)")
            let moved = try request("bridge.input", [
                "key": "down", "cursor": picker["next_cursor"]!,
                "model_label": "MiniMax M2.5 Free",
            ])
            precondition(moved["navigation_key_sent"] as? String == "down", "\(moved); \(picker["text"] ?? "")")
            var highlighted = try screen()
            precondition(wait {
                if highlighted["opencode_model_highlight"] as? String == "MiniMax M2.5 Free" { return true }
                if let frame = try? screen() { highlighted = frame }
                return false
            })
            let selected = try request("bridge.input", [
                "key": "enter", "cursor": highlighted["next_cursor"]!,
                "model_label": "MiniMax M2.5 Free",
            ])
            precondition(selected["return_sent"] as? Bool == true, "\(selected)")
            precondition(awaitText("MiniMax M2.5 Free OpenCode Zen", in: terminal))
            let result = try screen()
            let observed = try inspectFrame([
                "before": result["text"] as! String, "observe_model_menu": "true",
            ], cli: cli)
            let footer = observed["current_model_footer"] as? [String: String]
            precondition(footer == ["label": "MiniMax M2.5 Free"], "\(observed); \(result["text"] ?? "")")
            precondition(terminal.processID == pid)
            terminal.close()
            precondition(wait { absent(pid) })
            print("Real OpenCode changed model in the same native KirOS PTY")
            return
        }
        let readyBy = Date().addingTimeInterval(35)
        while Date() < readyBy && !awaitText("GPT-6.3-Astra default", in: terminal) {}
        precondition(awaitText("GPT-6.3-Astra default", in: terminal))
        terminal.view.evaluateJavaScript("terminal.input('/model', true)")
        precondition(awaitText("choose what model and reasoning effort to use", in: terminal))
        terminal.view.evaluateJavaScript("terminal.input('\\r', true)")
        precondition(awaitText("Select Model and Effort", in: terminal))
        let picker = try screen()
        let moved = try request("bridge.input", [
            "key": "down", "cursor": picker["next_cursor"]!,
            "model_label": "GPT-6.2-Sol",
        ])
        precondition(moved["navigation_key_sent"] as? String == "down", "\(moved); \(picker["text"] ?? "")")
        precondition(awaitText("› 2. GPT-6.2-Sol", in: terminal))
        let highlighted = try screen()
        let enter = try request("bridge.input", [
            "key": "enter", "cursor": highlighted["next_cursor"]!,
            "model_label": "GPT-6.2-Sol",
        ])
        precondition(enter["return_sent"] as? Bool == true, "\(enter)")
        precondition(awaitText("enter default · s session · esc back", in: terminal))
        let choices = try screen()
        let selected = try request("bridge.input", [
            "key": "session", "cursor": choices["next_cursor"]!,
            "model_label": "GPT-6.2-Sol", "model_effort": "low",
        ])
        precondition(selected["session_key_sent"] as? Bool == true, "\(selected); \(choices["text"] ?? "")")
        precondition(awaitText("Model changed to gpt-6.2-sol low for this session only", in: terminal))
        let result = try screen()
        let observed = try inspectFrame([
            "before": result["text"] as! String, "observe_model_menu": "true",
        ])
        let footer = observed["current_model_footer"] as? [String: String]
        precondition(footer == ["label": "GPT-6.2-Sol", "effort": "low"], "\(observed); \(result["text"] ?? "")")
        precondition(terminal.processID == pid)
        terminal.close()
        precondition(wait { absent(pid) })
        print("Real Codex changed model in the same native KirOS PTY without changing defaults")
    }

    static func wait(timeout: TimeInterval = 8, _ condition: () -> Bool) -> Bool {
        let end = Date().addingTimeInterval(timeout)
        repeat {
            if condition() { return true }
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        } while Date() < end
        return condition()
    }

    static func absent(_ pid: pid_t) -> Bool { kill(pid, 0) != 0 && errno == ESRCH }

    static func awaitPID(_ terminal: FamilyTerminal) -> pid_t {
        precondition(wait { terminal.processID != nil })
        return terminal.processID!
    }

    static func terminalRequest(_ path: String, _ request: [String: Any]) throws -> [String: Any] {
        let bytes = try JSONSerialization.data(withJSONObject: request)
        let process = Process()
        process.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["KIROS_FIXTURE_PYTHON"]!)
        process.arguments = ["-c", """
            import socket, sys
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(10)
                connection.connect(sys.argv[1])
                connection.sendall(sys.argv[2].encode() + b'\\n')
                print(connection.makefile().readline(), end='')
            """, path, String(decoding: bytes, as: UTF8.self)]
        let output = Pipe()
        process.standardOutput = output
        try process.run()
        precondition(wait { !process.isRunning }, "KirOS socket request timed out")
        let result = output.fileHandleForReading.readDataToEndOfFile()
        return try JSONSerialization.jsonObject(with: result) as! [String: Any]
    }

    static func workerInboxText(_ terminal: FamilyTerminal) -> String {
        var result: String?
        terminal.view.evaluateJavaScript("document.getElementById('worker-inbox')?.textContent") { value, _ in
            result = value as? String ?? ""
        }
        let end = Date().addingTimeInterval(0.5)
        while result == nil && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        return result ?? ""
    }

    static func awaitText(_ text: String, in terminal: FamilyTerminal, timeout: TimeInterval = 8) -> Bool {
        wait(timeout: timeout) {
            var result: String?
            terminal.view.evaluateJavaScript("typeof terminal === 'undefined' ? '' : Array.from({length: terminal.buffer.active.length}, (_, i) => terminal.buffer.active.getLine(i)?.translateToString(true) ?? '').join('\\n')") { value, _ in
                result = value as? String ?? ""
            }
            let end = Date().addingTimeInterval(0.5)
            while result == nil && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
            return result?.contains(text) == true
        }
    }

    static func drag(_ view: NSView, by delta: NSPoint, in window: NSWindow) {
        let start = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
        let end = NSPoint(x: start.x + delta.x, y: start.y - delta.y)
        func event(_ type: NSEvent.EventType, _ location: NSPoint) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: location, modifierFlags: [], timestamp: 0,
                               windowNumber: window.windowNumber, context: nil, eventNumber: 1,
                               clickCount: 1, pressure: 1)!
        }
        view.mouseDown(with: event(.leftMouseDown, start))
        view.mouseDragged(with: event(.leftMouseDragged, end))
        view.mouseUp(with: event(.leftMouseUp, end))
    }
}
