import Foundation

@main
struct WorkspaceModelFixture {
    static func main() throws {
        let store = KirOSWorkspaceStore(url: URL(fileURLWithPath: CommandLine.arguments[2]))
        switch CommandLine.arguments[1] {
        case "roundtrip": try roundtrip(store)
        case "server-jobs": try serverJobs(store)
        case "reject-invalid": try rejectInvalid(store)
        case "preserve-file": try preserveFile(store)
        case "stale-writers": try staleWriters(store)
        case "competing-writer": try competingWriter(store, name: CommandLine.arguments[3])
        case "access-assignments": try accessAssignments(store)
        case "verify-access-assignments":
            let members = try store.load().teams[0].members
            precondition(members.map { $0.accessReference?.accessID } == ["a", "a", "b", "b", "a"])
        default: fatalError("Unknown test")
        }
    }

    static func serverJobs(_ store: KirOSWorkspaceStore) throws {
        let local = KirOSMember(cli: .codex, model: "local-model")
        precondition(local.executionHost == nil && local.host == .mac)
        var server = KirOSMember(cli: .claude, model: "remote-model")
        server.executionHost = .server
        let team = KirOSTeam(name: "Split", members: [local, server])
        try store.save(KirOSWorkspace(teams: [team]), expected: KirOSWorkspace())
        let restored = try store.load().teams[0].members
        precondition(restored == [local, server])
        precondition(KirOSJobRequest(member: local)?.arguments == ["latest", "mac", local.id.uuidString.lowercased()])
        let target = server.id.uuidString.lowercased()
        precondition(KirOSJobRequest(member: server)?.arguments == ["latest", "server", target])
        precondition(KirOSJobRequest(member: server, prompt: "   ") == nil)
        precondition(KirOSJobRequest(member: server, prompt: String(repeating: "ä", count: 8001)) == nil)
        let text = String(repeating: "ä", count: 8000)
        let request = KirOSJobRequest(member: server, prompt: text)!
        let id = request.taskID!
        precondition(id.hasPrefix("family-") && UUID(uuidString: String(id.dropFirst(7))) != nil)
        precondition(request.arguments == ["submit", "server", target, "claude", "remote-model", id])
        precondition(request.input == Data(text.utf8))
        for state in ["running", "queued", "unknown", "idle", "completed", "failed", "cancelled"] {
            let frame = KirOSJobReceipt(state: state, task_id: id, result: nil, error: nil)
            precondition(!frame.permitsNewJob(waitingFor: "another"))
            precondition(frame.permitsNewJob(waitingFor: id) == ["completed", "failed", "cancelled"].contains(state))
        }
        let noJob = KirOSJobReceipt(state: "idle", task_id: nil, result: nil, error: nil)
        precondition(noJob.permitsNewJob(waitingFor: nil) && !noJob.permitsNewJob(waitingFor: id))
    }

    static func roundtrip(_ store: KirOSWorkspaceStore) throws {
        let initial = try store.load()
        precondition(initial == KirOSWorkspace())
        let codex = KirOSMember(name: "Bau", cli: .codex, model: "model-a", role: .coordinator)
        let claude = KirOSMember(name: "Prüfung", cli: .claude)
        var first = KirOSTeam(name: "Entwicklung", threadID: "93f71033d45f", bridgeTeamID: "delivery-1",
                              members: [codex, claude])
        let primary = first.layout.appendPane(memberID: codex.id)
        let review = first.layout.appendPane(memberID: claude.id)
        let duplicateProfile = first.layout.appendPane(memberID: codex.id)
        precondition(duplicateProfile.id != primary.id)
        precondition(first.layout.selectedPaneID == duplicateProfile.id)
        first.layout.mode = .free
        first.layout.panes[0].frame = .init(x: 0.1, y: 0.2, width: 0.6, height: 0.5)
        first.layout.panes[0].horizontalWeight = 0.7
        first.layout.panes[0].verticalWeight = 0.3
        var second = KirOSTeam(name: "Betrieb", members: [.init(cli: .qwen)])
        second.layout.mode = .horizontal
        let operations = second.layout.appendPane(memberID: second.members[0].id)
        var workspace = KirOSWorkspace(teams: [first, second], selectedTeamID: second.id)
        try store.save(workspace, expected: initial)
        let restored = KirOSWorkspaceStore(url: store.url)
        let saved = try restored.load()
        precondition(saved == workspace)

        workspace.selectedTeamID = first.id
        workspace.teams[0].members[0].role = .worker
        workspace.teams[0].members[1].role = .coordinator
        workspace.teams[0].layout.removePane(id: duplicateProfile.id)
        try restored.save(workspace, expected: saved)
        let updated = try store.load()
        precondition(updated == workspace)
        precondition(updated.teams[0].layout.panes.map(\.id) == [primary.id, review.id])
        precondition(updated.teams[0].layout.selectedPaneID == review.id)
        precondition(updated.teams[1].layout.selectedPaneID == operations.id)
    }

    static func rejectInvalid(_ store: KirOSWorkspaceStore) throws {
        let member = KirOSMember(cli: .codex, role: .coordinator)
        var team = KirOSTeam(name: "Dev", members: [member])
        team.layout.appendPane(memberID: member.id)
        let valid = KirOSWorkspace(teams: [team], selectedTeamID: team.id)
        try store.save(valid, expected: KirOSWorkspace())

        func expects(_ error: KirOSWorkspaceError, change: (inout KirOSWorkspace) -> Void) throws {
            var invalid = valid
            change(&invalid)
            do {
                try store.save(invalid, expected: valid)
                fatalError("Invalid edit saved")
            } catch let found as KirOSWorkspaceError {
                precondition(found == error)
            }
            let persisted = try store.load()
            precondition(persisted == valid)
        }

        try expects(.emptyTeamName) { $0.teams[0].name = " \n " }
        try expects(.invalidBridgeTeamID) { $0.teams[0].bridgeTeamID = "../another" }
        try expects(.missingTeam) { $0.selectedTeamID = UUID() }
        try expects(.duplicateID) { $0.teams.append(team) }
        try expects(.multipleCoordinators) {
            $0.teams[0].members.append(.init(cli: .claude, role: .coordinator))
        }
        try expects(.missingMember) { $0.teams[0].members.removeAll() }
        try expects(.missingPane) { $0.teams[0].layout.selectedPaneID = UUID() }
        try expects(.invalidFrame) { $0.teams[0].layout.panes[0].frame.width = 3 }
        try expects(.invalidWeight) { $0.teams[0].layout.panes[0].verticalWeight = .infinity }
    }

    static func preserveFile(_ store: KirOSWorkspaceStore) throws {
        do {
            _ = try store.load()
            fatalError("Incompatible workspace loaded")
        } catch { }
        do {
            try store.save(KirOSWorkspace(), expected: KirOSWorkspace())
            fatalError("Incompatible workspace replaced")
        } catch { }
    }

    static func staleWriters(_ store: KirOSWorkspaceStore) throws {
        let otherStore = KirOSWorkspaceStore(url: store.url)
        let original = KirOSTeam(name: "Original")
        let initial = KirOSWorkspace(teams: [original], selectedTeamID: original.id)
        try store.save(initial, expected: KirOSWorkspace())
        let first = try store.load()
        let second = try otherStore.load()
        var saved = first
        saved.teams.append(.init(name: "New team"))
        try store.save(saved, expected: first)
        var edit = second
        edit.teams[0].name = "Edited name"
        do {
            try otherStore.save(edit, expected: second)
            fatalError("Stale edit overwrote a newly saved team")
        } catch KirOSWorkspaceError.workspaceChanged { }
        let persisted = try store.load()
        precondition(persisted == saved)
        edit.teams.append(persisted.teams[1])
        try otherStore.save(edit, expected: persisted)
        let recovered = try store.load()
        precondition(recovered == edit)
    }

    static func competingWriter(_ store: KirOSWorkspaceStore, name: String) throws {
        do {
            try store.save(.init(teams: [.init(name: name)]), expected: KirOSWorkspace())
            print("saved \(name)")
        } catch KirOSWorkspaceError.workspaceChanged {
            print("stale \(name)")
        }
    }

    static func accessAssignments(_ store: KirOSWorkspaceStore) throws {
        let workers = (1...5).map { KirOSMember(name: "Worker \($0)", cli: .kiros, model: "model-a") }
        var team = KirOSTeam(name: "Team", members: workers)
        for worker in workers { team.layout.appendPane(memberID: worker.id) }
        let outside = KirOSMember(name: "Worker 5", cli: .kiros, model: "model-a")
        let otherTeam = KirOSTeam(name: "Other", members: [outside])
        let initial = KirOSWorkspace(teams: [team, otherTeam], selectedTeamID: team.id)
        try store.save(initial, expected: KirOSWorkspace())

        let a = KirOSAccessReference(providerID: "openrouter", accessID: "a")
        let b = KirOSAccessReference(providerID: "openrouter", accessID: "b")
        let c = KirOSAccessReference(providerID: "openrouter", accessID: "c")
        func choice(_ member: KirOSMember, _ ref: KirOSAccessReference) -> KirOSAccessChoice {
            .init(memberID: member.id, cli: member.cli, model: member.model, reference: ref)
        }
        let initiallyApproved = zip(workers, [a, a, b, b, c]).map { choice($0.0, $0.1) }
        let choices = Set(initiallyApproved + [choice(workers[4], a), choice(outside, a)])
        let first = try store.saveAccessAssignments(
            Dictionary(uniqueKeysWithValues: zip(workers.map(\.id), [a, a, b, b, c])),
            for: team.id, approvedChoices: choices, expected: initial
        )
        precondition(first.teams[0].members.map(\.accessReference) == [a, a, b, b, c])
        precondition(first.teams[0].layout == team.layout && first.teams[1] == otherTeam)

        let second = try store.saveAccessAssignments([workers[4].id: a], for: team.id,
                                                     approvedChoices: choices, expected: first)
        precondition(second.teams[0].members.prefix(4) == first.teams[0].members.prefix(4))
        precondition(second.teams[0].members[4].accessReference == a)
        precondition(second.teams[0].layout == team.layout && second.teams[1] == otherTeam)
        let saved = try Data(contentsOf: store.url)

        func rejects(_ error: KirOSWorkspaceError, _ requested: [UUID: KirOSAccessReference],
                     choices: Set<KirOSAccessChoice>, expected: KirOSWorkspace) throws {
            do {
                _ = try store.saveAccessAssignments(requested, for: team.id,
                                                    approvedChoices: choices, expected: expected)
                fatalError("Rejected assignment was saved")
            } catch let found as KirOSWorkspaceError {
                precondition(found == error)
            }
            let after = try Data(contentsOf: store.url)
            precondition(after == saved)
        }
        try rejects(.missingMember, [outside.id: a], choices: choices, expected: second)
        try rejects(.accessNotApproved, [workers[0].id: b, workers[4].id: c], choices: choices, expected: second)
        let otherModel = KirOSAccessChoice(memberID: workers[4].id, cli: .kiros, model: "other-model", reference: c)
        try rejects(.accessNotApproved, [workers[4].id: c], choices: [otherModel], expected: second)
        try rejects(.workspaceChanged, [workers[4].id: c], choices: choices, expected: first)
    }
}
