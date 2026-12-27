import AppKit

/// Native host for the retained AppKit workspace. The Tauri window decides
/// which authenticated navigation generation may present it.
@MainActor
final class KirOSTauriWorkspaceAdapter: NSObject, NSPopoverDelegate {
    private let isAuthorized: (Int) -> Bool
    private var generation: Int?
    private var closing = false
    private var workspace: KirOSWorkspaceController?
    private var launcherCheck: UUID?
    private var resultsPopover: NSPopover?
    private var resultsView: KirOSPreviewView?

    init(isAuthorized: @escaping (Int) -> Bool) {
        self.isAuthorized = isAuthorized
        super.init()
    }

    func present(generation requested: Int?, language: String) -> NSView? {
        let previous = generation
        guard let requested, !closing, isAuthorized(requested),
              let home = installedKiraBridgeFamilyHome() else {
            generation = nil
            launcherCheck = nil
            closeResults()
            workspace?.suspendPresentation()
            return nil
        }
        generation = requested
        if previous != requested { closeResults() }
        if FamilyLocalization.language != language { FamilyLocalization.choose(language) }
        let controller: KirOSWorkspaceController
        if let workspace {
            controller = workspace
            if previous != requested { controller.reloadWorkspace() }
        } else {
            controller = makeWorkspace(home: home)
        }
        controller.localize()
        return controller.view
    }

    func drain(_ complete: @escaping (Bool) -> Void) {
        closing = true
        generation = nil
        launcherCheck = nil
        closeResults()
        guard let workspace else { complete(true); return }
        workspace.drainTerminals(complete)
    }

    func toggleResults(relativeTo anchor: NSView) {
        if resultsPopover != nil { closeResults(); return }
        guard let generation, permitsWork(generation), let workspace, let window = workspace.view.window,
              anchor.window === window, !anchor.isHiddenOrHasHiddenAncestor else { return }
        let view = KirOSPreviewView(frame: .zero)
        view.canUseResults = { [weak self] in self?.permitsWork(generation) == true }
        let controller = NSViewController()
        controller.view = view
        let popover = NSPopover()
        popover.behavior = .transient
        popover.contentViewController = controller
        popover.contentSize = NSSize(width: 350, height: 600)
        popover.delegate = self
        resultsView = view
        resultsPopover = popover
        updateResults(team: workspace.selectedTeam, member: workspace.selectedProfile)
        popover.show(relativeTo: anchor.bounds, of: anchor, preferredEdge: .minY)
    }

    func popoverDidClose(_ notification: Notification) {
        guard let popover = notification.object as? NSPopover, popover === resultsPopover else { return }
        clearResults()
    }

    private func closeResults() {
        let popover = resultsPopover
        clearResults()
        popover?.close()
    }

    private func clearResults() {
        resultsView?.show(folder: nil, team: nil, member: nil)
        resultsView?.stop()
        resultsView = nil
        resultsPopover = nil
    }

    private func updateResults(team: KirOSTeam?, member: KirOSMember?) {
        guard let resultsView, let generation, permitsWork(generation) else { return }
        resultsView.show(folder: team.flatMap { KirOSWorkFolder.url(team: $0.id) }, team: team, member: member)
    }

    private func permitsWork(_ expected: Int) -> Bool {
        !closing && generation == expected && isAuthorized(expected)
    }

    private func makeWorkspace(home: URL) -> KirOSWorkspaceController {
        let store = KirOSWorkspaceSelection.store(home: home.path,
            familyHome: ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"])
        let controller = KirOSWorkspaceController(store: store, admitsWorkspaceActions: { [weak self] in
            guard let self, let generation = self.generation else { return false }
            return self.permitsWork(generation)
        }) { [weak self] member, team, pane in
            guard let self, let generation = self.generation, let workspace = self.workspace,
                  self.permitsWork(generation), let authority = KirOSTauriLauncherCheck.productAuthority() else { return nil }
            let expected = workspace.workspace
            return FamilyInstalledKirOS(authority: authority).makeTerminal(member: member, team: team, localize: { L($0) },
                stillSelected: { [weak self, weak workspace] in
                    guard let self, let workspace, self.permitsWork(generation), workspace.workspace == expected,
                          workspace.selectedTeam?.id == team.id, workspace.selectedPane?.id == pane.id else { return false }
                    return (try? store.load()) == expected
                }, allowsInput: { [weak self, weak workspace] in
                    guard let self, let current = self.generation, self.permitsWork(current) else { return false }
                    return workspace?.permitsInput(in: pane.id) == true
                }, allowsTerminalControl: { [weak workspace] in
                    workspace?.permitsTerminalControl(in: pane.id) == true
                }, allowsWorkerInbox: { [weak workspace] in
                    workspace?.permitsWorkerInbox(in: pane.id, teamID: team.id,
                                                  bridgeTeamID: team.bridgeTeamID) == true
                }, trackUnknownPreparation: true)
        }
        controller.manageHousekeeper = { [weak controller] in controller?.presentHousekeeper() }
        controller.serverJob = { [weak self] arguments, input, done in
            guard let self, let generation = self.generation, self.permitsWork(generation),
                  let authority = KirOSTauriLauncherCheck.productAuthority() else { done(nil); return }
            FamilyInstalledKirOS(authority: authority).familyLink(arguments, input: input) { [weak self] frame in
                done(self?.permitsWork(generation) == true ? frame : nil)
            }
        }
        controller.readTeamModels = { [weak self] query, done in
            guard let self, let generation = self.generation, self.permitsWork(generation),
                  let authority = KirOSTauriLauncherCheck.productAuthority() else { done(nil); return }
            FamilyInstalledKirOS(authority: authority).readTeamModels(query) { options in
                done(self.permitsWork(generation) ? options : nil)
            }
        }
        controller.readOriginal = { [weak self] arguments, done in
            guard let self, let generation = self.generation, self.permitsWork(generation),
                  let authority = KirOSTauriLauncherCheck.productAuthority() else { done(nil); return }
            FamilyInstalledKirOS(authority: authority).readOriginal(arguments) { [weak self] frame in
                done(self?.permitsWork(generation) == true ? frame : nil)
            }
        }
        controller.showsTeamMenuInCenter = true
        controller.onContextChanged = { [weak self] team, member in self?.updateResults(team: team, member: member) }
        controller.launchError = { L("family.kirosInstallUnavailable") }
        controller.checkInstalledLauncher = { [weak self, weak controller] in
            guard let self, let controller else { return }
            self.checkLauncher(for: controller, in: store)
        }
        workspace = controller
        return controller
    }

    private func checkLauncher(for controller: KirOSWorkspaceController, in store: KirOSWorkspaceStore) {
        guard let generation, permitsWork(generation), launcherCheck == nil else { return }
        let expected = controller.workspace
        guard KirOSTauriLauncherCheck.hasSavedSlot(expected) else { return }
        let request = UUID()
        launcherCheck = request
        DispatchQueue.global(qos: .userInitiated).async {
            let result = KirOSTauriLauncherCheck.check(store: store, expected: expected,
                                                        verifyRelease: KirOSTauriLauncherCheck.verifyProductRelease)
            DispatchQueue.main.async { [weak self, weak controller] in
                guard let self, self.launcherCheck == request else { return }
                self.launcherCheck = nil
                guard let controller, self.permitsWork(generation), controller.workspace == expected else { return }
                switch result.outcome {
                case .verified:
                    controller.reportLauncherCheck(workspaceText("Installierter Launcher bestätigt.",
                                                                  "Installed launcher verified."), confirmed: true)
                case .workspaceChanged:
                    controller.reloadWorkspace()
                    controller.reportLauncherCheck(workspaceText("Der gespeicherte Arbeitsbereich wurde geändert.",
                                                                  "The saved workspace changed."))
                default:
                    controller.reportLauncherCheck(L("family.kirosInstallUnavailable"))
                }
            }
        }
    }
}
