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

    func standaloneAppBundle() -> URL? { authority.standaloneAppBundle() }

    private struct PreparedLaunch: Decodable {
        let executable: String
        let arguments: [String]
        let directory: String
        let environment: [String: String]
        let session: String?
    }

    private struct LaunchError: Decodable {
        let error: String
    }

    func makeTerminal(member: KirOSMember, team: KirOSTeam,
                      localize: @escaping (String) -> String,
                      stillSelected: @escaping () -> Bool = { true },
                      allowsInput: @escaping () -> Bool = { true },
                      trackUnknownPreparation: Bool = false) -> FamilyTerminal? {
        guard stillSelected(), let launch = resolve(), let interpreter = launch.interpreter else { return nil }
        var arguments = ["prepare", member.cli.rawValue, team.id.uuidString.lowercased(),
                         launch.executable.path,
                         "--member-id=" + member.id.uuidString.lowercased()]
        if let model = member.model { arguments += ["--model=" + model] }
        if let bridgeTeamID = team.bridgeTeamID { arguments += ["--team-id=" + bridgeTeamID] }
        let environment = Self.environment()
        return FamilyTerminal(document: launch.document, verifyStart: { stillSelected() && resolve() == launch },
                              allowsInput: allowsInput, localize: localize) { done in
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
                    environment: environment.merging(prepared.environment) { _, value in value },
                    directory: URL(fileURLWithPath: prepared.directory, isDirectory: true)
                )
                var terminal = FamilyTerminal.Prepared(command: command, bridgeSessionID: prepared.session)
                if let session = prepared.session {
                    terminal.release = { completed in
                        Self.run(interpreter, arguments: ["end", session], environment: environment) { data in
                            let result = data.flatMap { try? JSONSerialization.jsonObject(with: $0) }
                            let response = result as? [String: Any]
                            completed(response?["session"] as? String == session &&
                                      response?["ended"] is Bool ? 0 : EIO)
                        }
                    }
                }
                done(.success(terminal))
            }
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
                            completion: @escaping (Data?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let result = try? DesktopBootstrap.runCapture(executable: interpreter,
                arguments: ["-I", "-B", "-m", "kirabridge.kiros_workspace"] + arguments,
                environment: environment, timeout: 25, maxStdoutBytes: 64 * 1024,
                maxStderrBytes: 16 * 1024).data
            DispatchQueue.main.async { completion(result) }
        }
    }

}
