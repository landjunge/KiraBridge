import Foundation

/// Local selection only. This host cannot replace a team, member or pane layout.
enum KirOSWorkspaceSelection {
    case team(UUID?)
    case pane(team: UUID, id: UUID)

    func save(in store: KirOSWorkspaceStore, expected: KirOSWorkspace) throws -> KirOSWorkspace {
        var next = expected
        switch self {
        case .team(let id):
            if let id, !next.teams.contains(where: { $0.id == id }) { throw KirOSWorkspaceError.missingTeam }
            next.selectedTeamID = id
        case .pane(let teamID, let id):
            guard next.selectedTeamID == teamID,
                  let team = next.teams.firstIndex(where: { $0.id == teamID })
            else { throw KirOSWorkspaceError.missingTeam }
            guard next.teams[team].layout.panes.contains(where: { $0.id == id }) else {
                throw KirOSWorkspaceError.missingPane
            }
            next.teams[team].layout.selectedPaneID = id
        }
        guard next != expected else { return expected }
        try store.save(next, expected: expected)
        return next
    }

    static func store(home: String, familyHome: String?) -> KirOSWorkspaceStore {
        let registration = FamilyConfiguration.registrationPath(home: home, familyHome: familyHome)
        let config = URL(fileURLWithPath: registration).deletingLastPathComponent()
        return KirOSWorkspaceStore(url: config.appendingPathComponent("kiros-workspace.json"))
    }
}
