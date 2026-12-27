import Darwin
import Foundation

/// Uses the same installed launch authority before both preparing and spawning
/// the original owned terminal.
struct FamilyInstalledKirOS {
    private let authority: FamilyKirOSLaunchAuthority

    init(home: URL, bundle: URL, version: String, commit: String) {
        self.init(authority: FamilyKirOSLaunchAuthority(home: home, bundle: bundle,
                                                        version: version, commit: commit))
    }

    init(authority: FamilyKirOSLaunchAuthority) { self.authority = authority }

    func resolve() -> FamilyKirOSLaunchAuthority.Launch? { authority.resolve() }

    /// The standalone window runs the CLI from the same verified active release
    /// as the embedded workspace. The desktop bundle supplies no executable path.
    static func forActiveRelease(home: URL) -> Self? {
        FamilyKirOSLaunchAuthority.forActiveRelease(home: home).map(Self.init(authority:))
    }

    func standaloneAppBundle(applicationRoot: URL = URL(fileURLWithPath: "/Applications")) -> URL? {
        authority.standaloneAppBundle(applicationRoot: applicationRoot)
    }

    // FamilyPTYChild requires a real PTY and sets TERM=xterm-256color before exec.
    // Only the observed pair (including an explicitly empty COLORTERM) is affected.
    static func interactiveEnvironment(_ environment: [String: String], cli: KirOSCLI) -> [String: String] {
        guard cli == .codex || cli == .claude,
              environment["NO_COLOR"] == "1", environment["COLORTERM"] == "" else { return environment }
        var child = environment
        child.removeValue(forKey: "NO_COLOR")
        return child
    }

    private struct PreparedLaunch: Decodable {
        let executable: String
        let arguments: [String]
        let directory: String
        let environment: [String: String]
        let session: String?
        let reservation: String?
        let control_socket: String?
    }

    private struct StartReceipt: Decodable {
        let confirmed: Bool
        let team: UUID
        let member: UUID
        let session: String
        let pid: pid_t
        let birth: UInt64
        let reservation: String
    }

    private struct EndReceipt: Decodable {
        let session: String
        let ended: Bool
    }

    private struct LaunchError: Decodable {
        let error: String
    }

    func makeTerminal(member: KirOSMember, team: KirOSTeam,
                      localize: @escaping (String) -> String,
                      stillSelected: @escaping () -> Bool = { true },
                      allowsInput: @escaping () -> Bool = { true },
                      allowsTerminalControl: @escaping () -> Bool = { false },
                      allowsWorkerInbox: @escaping () -> Bool = { false },
                      trackUnknownPreparation: Bool = false) -> FamilyTerminal? {
        guard stillSelected(), let launch = resolve(), let interpreter = launch.interpreter else { return nil }
        var arguments = ["prepare", member.cli.rawValue, team.id.uuidString.lowercased(),
                         launch.executable.path,
                         "--member-id=" + member.id.uuidString.lowercased()]
        if let model = member.model { arguments += ["--model=" + model] }
        if let bridgeTeamID = team.bridgeTeamID { arguments += ["--team-id=" + bridgeTeamID] }
        var launchEnvironment = Self.environment()
        if member.cli == .codex && member.codexChatGPTLogin == true {
            arguments.append("--chatgpt-login")
            for key in ["OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"] {
                launchEnvironment.removeValue(forKey: key)
            }
        }
        let environment = launchEnvironment
        return FamilyTerminal(document: launch.document, verifyStart: { stillSelected() && resolve() == launch },
                              allowsInput: allowsInput, localize: localize,
                              allowsWorkerInbox: allowsWorkerInbox,
                              allowsTerminalControl: allowsTerminalControl) { done in
            Self.run(interpreter, arguments: arguments, environment: environment) { data in
                guard let data, let prepared = try? JSONDecoder().decode(PreparedLaunch.self, from: data)
                else {
                    let failure = data.flatMap { try? JSONDecoder().decode(LaunchError.self, from: $0) }
                    let message: String
                    switch failure?.error {
                    case "profile_unavailable", "executable_unavailable":
                        message = "family.kirosProfileUnavailable"
                    case "model_invalid":
                        message = "family.kirosModelInvalid"
                    case "unsafe_state":
                        message = "family.kirosWorkUnavailable"
                    case "team_unavailable":
                        message = "family.kirosTeamUnavailable"
                    case "session_already_running":
                        message = "family.kirosMemberSessionExists"
                    default:
                        message = "family.kirosIdentityUnavailable"
                    }
                    let unknown = trackUnknownPreparation && message == "family.kirosIdentityUnavailable"
                    done(.failure(.init(message: message, cleanupUnconfirmed: unknown)))
                    return
                }
                if trackUnknownPreparation && prepared.session == "" {
                    done(.failure(.init(message: "family.kirosIdentityUnavailable", cleanupUnconfirmed: true)))
                    return
                }
                let command = FamilyTerminal.Command(
                    launcher: launch.launcher, executable: URL(fileURLWithPath: prepared.executable),
                    arguments: prepared.arguments,
                    environment: Self.interactiveEnvironment(
                        environment.merging(prepared.environment) { _, value in value }, cli: member.cli
                    ),
                    directory: URL(fileURLWithPath: prepared.directory, isDirectory: true)
                )
                var terminal = FamilyTerminal.Prepared(command: command, bridgeSessionID: prepared.session)
                terminal.allowsModelPickerKeys = member.cli != .opencode
                    || prepared.environment["XDG_STATE_HOME"] != nil
                terminal.allowsClaudeSessionModelKey = member.cli == .claude
                if let session = prepared.session {
                    terminal.controlSocket = prepared.control_socket
                    terminal.inspectWorkerInput = { frame, completed in
                        guard let input = try? JSONSerialization.data(withJSONObject: frame) else {
                            completed(false); return
                        }
                        Self.run(interpreter, arguments: [member.cli.rawValue], environment: environment,
                                 module: "kirabridge.kiros_terminal_frame", input: input) { data in
                            let proof = data.flatMap {
                                (try? JSONSerialization.jsonObject(with: $0)) as? [String: Bool]
                            }
                            completed(proof?["confirmed"] == true)
                        }
                    }
                    if member.role == .worker, let bridgeTeam = team.bridgeTeamID {
                        terminal.claimWorkerTurn = { message, completed in
                            let nonce = UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")
                            Self.run(interpreter,
                                     arguments: ["claim-worker-turn", bridgeTeam, session, message, nonce],
                                     environment: environment) { data in
                                let proof = data.flatMap {
                                    (try? JSONSerialization.jsonObject(with: $0)) as? [String: Bool]
                                }
                                completed(proof?["confirmed"] == true)
                            }
                        }
                        terminal.readInbox = { completed in
                            Self.run(interpreter, arguments: ["worker-inbox", bridgeTeam, session],
                                     environment: environment) { data in
                                let frame = data.flatMap {
                                    try? JSONDecoder().decode(FamilyTerminal.InboxFrame.self, from: $0)
                                }
                                completed(frame?.session == session ? frame : nil)
                            }
                        }
                    }
                    if let reservation = prepared.reservation {
                        terminal.reportStart = { pid, birth, completed in
                            let report = ["started", team.id.uuidString.lowercased(),
                                          member.id.uuidString.lowercased(), session,
                                          String(pid), String(birth), reservation]
                            Self.run(interpreter, arguments: report, environment: environment) { data in
                                guard let data, let receipt = try? JSONDecoder().decode(StartReceipt.self, from: data)
                                else { completed(false); return }
                                completed(receipt.confirmed && receipt.team == team.id && receipt.member == member.id
                                    && receipt.session == session && receipt.pid == pid && receipt.birth == birth
                                    && receipt.reservation == reservation)
                            }
                        }
                    }
                    terminal.release = { completed in
                        Self.run(interpreter, arguments: ["end", session], environment: environment) { data in
                            let response = data.flatMap { try? JSONDecoder().decode(EndReceipt.self, from: $0) }
                            completed(response?.session == session && response?.ended == true ? 0 : EIO)
                        }
                    }
                }
                done(.success(terminal))
            }
        }
    }

    func readTeamModels(_ query: KirOSTeamModelQuery, completion: @escaping (KirOSTeamModelOptions?) -> Void) {
        guard let launch = resolve(), let interpreter = launch.interpreter else { completion(nil); return }
        let environment = ProcessInfo.processInfo.environment.filter {
            ["HOME", "LANG", "LC_ALL", "KIRABRIDGE_FAMILY_HOME", "CODEX_HOME",
             "TOLLGATE_HOME", "GNOM_WS"].contains($0.key)
        }
        var arguments = ["member-models", query.cli.rawValue]
        if let workspaceID = query.workspaceID, let memberID = query.memberID {
            arguments += ["--workspace-id", workspaceID.uuidString, "--member-id", memberID.uuidString]
        }
        Self.run(interpreter, arguments: arguments, environment: environment) { data in
            guard self.resolve() == launch, let data else { completion(nil); return }
            completion(try? JSONDecoder().decode(KirOSTeamModelOptions.self, from: data))
        }
    }

    /// Separate read-only helper in the verified active release. Never prepare a PTY.
    func readOriginal(_ arguments: [String], completion: @escaping (Data?) -> Void) {
        let environment = ProcessInfo.processInfo.environment.filter {
            ["HOME", "LANG", "LC_ALL", "KIRABRIDGE_FAMILY_HOME"].contains($0.key)
        }
        DispatchQueue.global(qos: .utility).async {
            let frame: Data?
            if let launch = self.resolve(), let python = launch.interpreter,
               let result = try? DesktopBootstrap.runCapture(executable: python,
                   arguments: ["-I", "-B", "-m", "kirabridge.kiros_original"] + arguments,
                   environment: environment, timeout: 15, maxStdoutBytes: 128 * 1024,
                   maxStderrBytes: 4096), result.status == 0, self.resolve() == launch {
                frame = result.data
            } else {
                frame = nil
            }
            DispatchQueue.main.async { completion(frame) }
        }
    }

    private static func environment() -> [String: String] {
        var environment = ProcessInfo.processInfo.environment
        environment.removeValue(forKey: "KIRABRIDGE_SESSION_FILE")
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let path = environment["PATH"] ?? "/usr/bin:/bin"
        environment["PATH"] = [home + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", path]
            .joined(separator: ":")
        return environment
    }

    private static func run(_ interpreter: URL, arguments: [String], environment: [String: String],
                            module: String = "kirabridge.kiros_workspace", input: Data? = nil,
                            completion: @escaping (Data?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let result = try? DesktopBootstrap.runCapture(executable: interpreter,
                arguments: ["-I", "-B", "-m", module] + arguments,
                environment: environment, timeout: 25, maxStdoutBytes: 64 * 1024,
                maxStderrBytes: 16 * 1024, input: input).data
            DispatchQueue.main.async { completion(result) }
        }
    }

}
