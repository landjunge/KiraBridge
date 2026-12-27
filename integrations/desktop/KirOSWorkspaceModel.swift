import Foundation

enum KirOSCLI: String, Codable, CaseIterable {
    case codex, claude, qwen, grok, kiros, opencode
}

enum KirOSExecutionHost: String, Codable {
    case mac, server
}

enum KirOSRole: String, Codable, CaseIterable {
    case coordinator, worker
}

enum KirOSLayoutMode: String, Codable, CaseIterable {
    case single, grid, horizontal, vertical, free
}

struct KirOSModelPrice: Decodable {
    let free: Bool
    let input: String
    let output: String
    var cache_read: String? = nil
    var cache_write: String? = nil
}

struct KirOSAccessReference: Codable, Hashable {
    let providerID: String
    let accessID: String

    fileprivate var isValid: Bool {
        providerID.range(of: #"\A[a-z0-9][a-z0-9_.-]{0,63}\z"#, options: .regularExpression) != nil &&
        accessID.range(of: #"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\z"#, options: .regularExpression) != nil
    }
}

/// One compatible metadata choice for a particular worker and its current profile.
/// The saved reference does not authorize an API call.
struct KirOSAccessChoice: Hashable {
    let memberID: UUID
    let cli: KirOSCLI
    let model: String?
    let reference: KirOSAccessReference
}

struct KirOSMember: Codable, Equatable, Identifiable {
    let id: UUID
    var name: String
    var cli: KirOSCLI
    var model: String?
    var role: KirOSRole
    var executionHost: KirOSExecutionHost?
    var host: KirOSExecutionHost { executionHost ?? .mac }
    var codexChatGPTLogin: Bool?
    var claudeSubscription: Bool?
    var wakeKiraOnCompletion: Bool?
    fileprivate(set) var accessReference: KirOSAccessReference?

    init(id: UUID = UUID(), name: String = "", cli: KirOSCLI, model: String? = nil,
         role: KirOSRole = .worker) {
        self.id = id
        self.name = name
        self.cli = cli
        self.model = model
        self.role = role
    }
}

/// A fraction of the available terminal canvas, measured from its upper-left corner.
struct KirOSPaneFrame: Codable, Equatable {
    var x: Double = 0.05
    var y: Double = 0.06
    var width: Double = 0.68
    var height: Double = 0.68

    fileprivate var fitsCanvas: Bool {
        x >= 0 && y >= 0 && width > 0 && height > 0 &&
            x + width <= 1.0 + 1e-9 && y + height <= 1.0 + 1e-9
    }
}

/// A reusable layout slot. The live process and its session identity reside in the host.
struct KirOSPane: Codable, Equatable, Identifiable {
    let id: UUID
    let memberID: UUID
    var frame: KirOSPaneFrame
    var horizontalWeight: Double
    var verticalWeight: Double

    init(id: UUID = UUID(), memberID: UUID, frame: KirOSPaneFrame = .init(),
         horizontalWeight: Double = 1, verticalWeight: Double = 1) {
        self.id = id
        self.memberID = memberID
        self.frame = frame
        self.horizontalWeight = horizontalWeight
        self.verticalWeight = verticalWeight
    }
}

struct KirOSLayout: Codable, Equatable {
    var mode: KirOSLayoutMode = .single
    var panes: [KirOSPane] = []
    var selectedPaneID: UUID?

    @discardableResult
    mutating func appendPane(memberID: UUID) -> KirOSPane {
        let offset = Double(panes.count % 5) * 0.05
        let pane = KirOSPane(memberID: memberID, frame: .init(x: 0.05 + offset, y: 0.06 + offset))
        panes.append(pane)
        selectedPaneID = pane.id
        return pane
    }

    mutating func removePane(id: UUID) {
        guard let index = panes.firstIndex(where: { $0.id == id }) else { return }
        panes.remove(at: index)
        if selectedPaneID == id {
            selectedPaneID = panes.isEmpty ? nil : panes[min(index, panes.count - 1)].id
        }
    }
}

/// A saved launch profile. An optional bridge team link addresses the existing Team service.
struct KirOSTeam: Codable, Equatable, Identifiable {
    // The local layout reuses saved panes and profiles. It has no Bridge team link.
    static let soloID = UUID(uuidString: "00000000-0000-4000-8000-000000000156")!
    var isSolo: Bool { id == Self.soloID }

    let id: UUID
    var name: String
    var threadID: String?
    var bridgeTeamID: String?
    var members: [KirOSMember]
    var layout: KirOSLayout

    init(id: UUID = UUID(), name: String, threadID: String? = nil, bridgeTeamID: String? = nil,
         members: [KirOSMember] = [], layout: KirOSLayout = .init()) {
        self.id = id
        self.name = name
        self.threadID = threadID
        self.bridgeTeamID = bridgeTeamID
        self.members = members
        self.layout = layout
    }
}

struct KirOSWorkspace: Codable, Equatable {
    var teams: [KirOSTeam] = []
    var selectedTeamID: UUID?

    private static func teamNameKey(_ name: String) -> String {
        name.trimmingCharacters(in: .whitespacesAndNewlines)
            .folding(options: [.caseInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
    }

    var teamChoices: [(id: UUID, title: String)] {
        let teams = teams.filter { !$0.isSolo }
        let keys = teams.map { Self.teamNameKey($0.name) }
        let totals = Dictionary(grouping: keys, by: { $0 }).mapValues(\.count)
        var counts: [String: Int] = [:]
        var used = Set(keys)
        return zip(teams, keys).map { team, key in
            let name = team.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard totals[key, default: 0] > 1 else { return (team.id, name) }
            var title: String
            repeat {
                counts[key, default: 0] += 1
                title = "\(name) · \(counts[key, default: 0])"
            } while !used.insert(Self.teamNameKey(title)).inserted
            return (team.id, title)
        }
    }

    fileprivate func validate() throws {
        try Self.requireUnique(teams.map(\.id))
        try Self.requireUnique(teams.flatMap { $0.members.map(\.id) })
        try Self.requireUnique(teams.flatMap { $0.layout.panes.map(\.id) })
        if let selectedTeamID, !teams.contains(where: { $0.id == selectedTeamID }) {
            throw KirOSWorkspaceError.missingTeam
        }

        for team in teams {
            if team.isSolo && (team.bridgeTeamID != nil || team.threadID != nil ||
                               team.members.contains(where: { $0.role != .worker })) {
                throw KirOSWorkspaceError.invalidFile
            }
            guard !team.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw KirOSWorkspaceError.emptyTeamName
            }
            if let bridgeTeamID = team.bridgeTeamID,
               bridgeTeamID.range(of: #"\A[A-Za-z0-9_-]{1,128}\z"#, options: .regularExpression) == nil {
                throw KirOSWorkspaceError.invalidBridgeTeamID
            }
            guard team.members.filter({ $0.role == .coordinator }).count <= 1 else {
                throw KirOSWorkspaceError.multipleCoordinators
            }

            guard team.members.allSatisfy({ $0.accessReference?.isValid != false }) else {
                throw KirOSWorkspaceError.invalidAccessReference
            }
            let memberIDs = Set(team.members.map(\.id))
            for pane in team.layout.panes {
                guard memberIDs.contains(pane.memberID) else { throw KirOSWorkspaceError.missingMember }
                guard pane.frame.fitsCanvas else { throw KirOSWorkspaceError.invalidFrame }
                guard [pane.horizontalWeight, pane.verticalWeight].allSatisfy({ $0.isFinite && $0 > 0 }) else {
                    throw KirOSWorkspaceError.invalidWeight
                }
            }
            if let selectedPaneID = team.layout.selectedPaneID,
               !team.layout.panes.contains(where: { $0.id == selectedPaneID }) {
                throw KirOSWorkspaceError.missingPane
            }
        }
    }

    private static func requireUnique(_ ids: [UUID]) throws {
        guard Set(ids).count == ids.count else { throw KirOSWorkspaceError.duplicateID }
    }
}

enum KirOSWorkspaceError: Error, Equatable {
    case emptyTeamName, invalidBridgeTeamID, multipleCoordinators
    case duplicateID, missingTeam, missingMember, missingPane, invalidFrame, invalidWeight
    case invalidFile, unsupportedVersion(Int), workspaceChanged
    case invalidAccessReference, accessNotApproved
}

struct KirOSWorkspaceStore {
    static var defaultURL: URL {
        let home = FileManager.default.homeDirectoryForCurrentUser
#if FAMILY_WINDOW_BROKER
        let path = FamilyConfiguration.registrationPath(home: home.path,
            familyHome: ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"])
        return URL(fileURLWithPath: path).deletingLastPathComponent()
            .appendingPathComponent("kiros-workspace.json")
#else
        return home.appendingPathComponent(".config/kirabridge/kiros-workspace.json")
#endif
    }

    let url: URL

    init(url: URL = Self.defaultURL) {
        self.url = url
    }

    func load() throws -> KirOSWorkspace {
        let descriptor = open(url.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
        if descriptor < 0 && errno == ENOENT { return KirOSWorkspace() }
        guard descriptor >= 0 else { throw Self.ioError() }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        try Self.requirePrivateFile(descriptor)

        let data = try file.readToEnd() ?? Data()
        let decoder = JSONDecoder()
        let version = try decoder.decode(FileVersion.self, from: data).version
        guard version == Self.currentVersion else { throw KirOSWorkspaceError.unsupportedVersion(version) }
        let workspace = try decoder.decode(WorkspaceFile.self, from: data).workspace
        try workspace.validate()
        return workspace
    }

    func save(_ workspace: KirOSWorkspace, expected: KirOSWorkspace) throws {
        try workspace.validate()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(WorkspaceFile(version: Self.currentVersion, workspace: workspace))
        let folder = url.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        // The sidecar has a stable inode across replacement of the actual workspace.
        let lockURL = folder.appendingPathComponent(".\(url.lastPathComponent).lock")
        let lock = open(lockURL.path, O_RDWR | O_CREAT | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0o600)
        guard lock >= 0 else { throw Self.ioError() }
        defer { close(lock) }
        try Self.requirePrivateFile(lock)
        while flock(lock, LOCK_EX) != 0 {
            if errno != EINTR { throw Self.ioError() }
        }
        // A newer or unreadable snapshot must survive a save from an old window.
        guard try load() == expected else { throw KirOSWorkspaceError.workspaceChanged }

        let temporary = folder.appendingPathComponent(".\(url.lastPathComponent).\(UUID()).tmp")
        let descriptor = open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw Self.ioError() }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? FileManager.default.removeItem(at: temporary) }
        try file.write(contentsOf: data)
        try file.synchronize()
        try file.close()
        guard rename(temporary.path, url.path) == 0 else { throw Self.ioError() }
    }

    func saveAccessAssignments(_ assignments: [UUID: KirOSAccessReference], for teamID: UUID,
                               approvedChoices: Set<KirOSAccessChoice>,
                               expected: KirOSWorkspace) throws -> KirOSWorkspace {
        guard let teamIndex = expected.teams.firstIndex(where: { $0.id == teamID }) else {
            throw KirOSWorkspaceError.missingTeam
        }
        var updated = expected
        for (memberID, reference) in assignments {
            guard let index = expected.teams[teamIndex].members.firstIndex(where: { $0.id == memberID }) else {
                throw KirOSWorkspaceError.missingMember
            }
            let member = expected.teams[teamIndex].members[index]
            let choice = KirOSAccessChoice(memberID: memberID, cli: member.cli, model: member.model,
                                           reference: reference)
            guard approvedChoices.contains(choice) else { throw KirOSWorkspaceError.accessNotApproved }
            updated.teams[teamIndex].members[index].accessReference = reference
        }
        try save(updated, expected: expected)
        return updated
    }

    private static let currentVersion = 1

    private struct FileVersion: Decodable {
        let version: Int
    }

    private struct WorkspaceFile: Codable {
        let version: Int
        let workspace: KirOSWorkspace
    }

    private static func requirePrivateFile(_ descriptor: Int32) throws {
        var attributes = stat()
        guard fstat(descriptor, &attributes) == 0 else { throw Self.ioError() }
        guard attributes.st_mode & S_IFMT == S_IFREG, attributes.st_uid == getuid(),
              attributes.st_mode & 0o077 == 0 else { throw KirOSWorkspaceError.invalidFile }
    }

    private static func ioError() -> POSIXError {
        POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
    }
}

/// The member identity is stable across launches. A submission gets its own ID.
struct KirOSJobRequest {
    let arguments: [String]
    let input: Data?
    let taskID: String?

    init?(member: KirOSMember, prompt: String? = nil) {
        let target = [member.host.rawValue, member.id.uuidString.lowercased()]
        guard let prompt else {
            arguments = ["latest"] + target
            input = nil
            taskID = nil
            return
        }
        guard !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              prompt.utf8.count <= 16_000, let model = member.model, !model.isEmpty else { return nil }
        let id = "family-" + UUID().uuidString.lowercased()
        arguments = ["submit"] + target + [member.cli.rawValue, model, id]
        input = Data(prompt.utf8)
        taskID = id
    }
}

struct KirOSJobReceipt: Decodable {
    let state: String
    let task_id: String?
    let result: String?
    let error: String?

    func permitsNewJob(waitingFor id: String?) -> Bool {
        if let id, task_id != id { return false }
        if state == "idle" { return id == nil && task_id == nil && error == nil }
        return ["completed", "failed", "cancelled"].contains(state) && task_id?.isEmpty == false
    }
}
