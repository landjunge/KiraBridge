import Foundation

struct KirOSSelectedSlot: Equatable {
    struct Key: Equatable {
        let team: UUID
        let pane: UUID
        let member: UUID
    }

    let key: Key
    let team: KirOSTeam
    let member: KirOSMember

    init?(_ workspace: KirOSWorkspace) {
        guard let teamID = workspace.selectedTeamID,
              let team = workspace.teams.first(where: { $0.id == teamID }),
              let paneID = team.layout.selectedPaneID,
              let pane = team.layout.panes.first(where: { $0.id == paneID }),
              let member = team.members.first(where: { $0.id == pane.memberID }) else { return nil }
        key = Key(team: team.id, pane: pane.id, member: member.id)
        self.team = team
        self.member = member
    }
}

@MainActor
protocol KirOSOwnedTerminal: AnyObject {
    var processID: Int32? { get }
    var bridgeSessionID: String? { get }
    var onStart: (() -> Void)? { get set }
    var onExit: ((String) -> Void)? { get set }
    var onFailure: (() -> Void)? { get set }
    func show(focus: Bool)
    func close(onClosed: ((Int32) -> Void)?)
}

/// Owns the one PTY opened by this native window. A late callback is only
/// accepted for its entry token. The terminal performs the actual reap and
/// acknowledges the same bridge lease before reporting a successful close.
@MainActor
final class KirOSOwnedSession {
    struct Lease: Equatable {
        let pid: Int32
        let session: String?
    }

    enum Phase: Equatable {
        case idle, preparing, running(Lease), closing, cleanupUnconfirmed
    }

    private final class Entry {
        let token = UUID()
        let key: KirOSSelectedSlot.Key
        let terminal: KirOSOwnedTerminal
        var closeWaiters: [(Bool) -> Void] = []

        init(key: KirOSSelectedSlot.Key, terminal: KirOSOwnedTerminal) {
            self.key = key
            self.terminal = terminal
        }
    }

    private var entry: Entry?
    private(set) var phase: Phase = .idle
    private(set) var exitMessage: String?
    var changed: (() -> Void)?

    var key: KirOSSelectedSlot.Key? { entry?.key }
    var terminal: KirOSOwnedTerminal? { entry?.terminal }

    @discardableResult
    func start(for key: KirOSSelectedSlot.Key, make: () -> KirOSOwnedTerminal?) -> Bool {
        guard phase == .idle, entry == nil, let terminal = make() else { return false }
        let entry = Entry(key: key, terminal: terminal)
        let token = entry.token
        self.entry = entry
        exitMessage = nil
        terminal.onStart = { [weak self] in self?.started(token) }
        terminal.onExit = { [weak self] message in self?.ended(token, message: message) }
        terminal.onFailure = { [weak self] in self?.ended(token, message: "family.kirosUnavailable") }
        phase = .preparing
        changed?()
        terminal.show(focus: true)
        return true
    }

    func close(_ completed: @escaping (Bool) -> Void = { _ in }) {
        guard let entry else { completed(true); return }
        if phase == .cleanupUnconfirmed { completed(false); return }
        entry.closeWaiters.append(completed)
        guard phase != .closing else { return }
        phase = .closing
        changed?()
        let token = entry.token
        entry.terminal.close { [weak self] status in self?.closed(token, status: status) }
    }

    private func started(_ token: UUID) {
        guard let entry, entry.token == token, phase == .preparing else { return }
        guard let pid = entry.terminal.processID, pid > 1, entry.terminal.bridgeSessionID != "" else {
            ended(token, message: "family.kirosIdentityUnavailable")
            return
        }
        phase = .running(Lease(pid: pid, session: entry.terminal.bridgeSessionID))
        changed?()
    }

    private func ended(_ token: UUID, message: String) {
        guard entry?.token == token, phase != .closing, phase != .cleanupUnconfirmed else { return }
        exitMessage = message
        close()
    }

    private func closed(_ token: UUID, status: Int32) {
        guard let entry, entry.token == token, phase == .closing else { return }
        let complete = status == 0
        let waiters = entry.closeWaiters
        entry.closeWaiters.removeAll()
        if complete {
            self.entry = nil
            phase = .idle
        } else {
            phase = .cleanupUnconfirmed
            exitMessage = "family.kirosCleanupUnknown"
        }
        changed?()
        waiters.forEach { $0(complete) }
    }
}
