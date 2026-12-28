import AppKit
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
        guard member.host == .mac, stillSelected(), let launch = resolve(), let interpreter = launch.interpreter else { return nil }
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
        if member.cli == .claude && member.claudeSubscription == true {
            arguments.append("--claude-subscription")
            for key in Array(launchEnvironment.keys) where
                key.hasPrefix("ANTHROPIC_") || key.hasPrefix("CLAUDE_CODE_USE_") ||
                ["CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"].contains(key) {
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

    static func linkTimeout(_ operation: String?) -> TimeInterval {
        switch operation {
        case "housekeeper": return 60
        case "status", "latest": return 15
        default: return 35
        }
    }

    func familyLink(_ arguments: [String], input: Data?, completion: @escaping (Data?) -> Void) {
        let environment = ProcessInfo.processInfo.environment.filter {
            ["HOME", "LANG", "LC_ALL", "KIRABRIDGE_FAMILY_HOME", "SSH_AUTH_SOCK"].contains($0.key)
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let frame: Data?
            if let launch = self.resolve(), let python = launch.interpreter,
               let result = try? DesktopBootstrap.runCapture(executable: python,
                   arguments: ["-I", "-B", "-m", "kirabridge.family_link"] + arguments,
                   environment: environment, timeout: Self.linkTimeout(arguments.first),
                   maxStdoutBytes: 512 * 1024,
                   maxStderrBytes: 4096, input: input), self.resolve() == launch {
                frame = result.data
            } else {
                frame = nil
            }
            DispatchQueue.main.async { completion(frame) }
        }
    }

    func readTeamModels(_ query: KirOSTeamModelQuery, completion: @escaping (KirOSTeamModelOptions?) -> Void) {
        if query.host == .server {
            familyLink(["models", "server", query.cli.rawValue], input: nil) { data in
                completion(data.flatMap { try? JSONDecoder().decode(KirOSTeamModelOptions.self, from: $0) })
            }
            return
        }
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

extension KirOSWorkspaceController {
    func presentHousekeeper() {
        guard let parent = view.window ?? editorParentWindow?(), let serverJob else { return }
        HousekeeperPreferences(transport: serverJob).show(parent)
    }
}

/// A single preference outside teams. No session or role is authorized by this dialog.
private final class HousekeeperPreferences: NSObject {
    private struct Profile: Codable, Equatable {
        let host: KirOSExecutionHost
        let cli: KirOSCLI
        let model: String
    }
    private struct Catalog: Decodable {
        let cli: String
        let models: [String]
        let status: String
        let difference: String?
        let missing_capabilities: [String]?
        let reason: String?
    }
    private struct Audit: Decodable {
        let role, status, prompt, thread_id, finding: String
        let revision, pid: Int
    }
    private let thread = NSTextField()
    private let start = NSButton()
    private let result = NSTextField(wrappingLabelWithString: "")
    private let storage = "KirOS.globalHousekeeper.v1"
    private let alert = NSAlert()
    private let site = NSPopUpButton()
    private let cli = NSPopUpButton()
    private let model = NSPopUpButton()
    private let info = NSTextField(wrappingLabelWithString: "")
    private let transport: KirOSJobTransport
    private var revision = 0
    private var saved: Profile?
    private var host: KirOSExecutionHost { site.indexOfSelectedItem == 1 ? .server : .mac }

    init(transport: @escaping KirOSJobTransport) {
        self.transport = transport
        super.init()
        if let data = UserDefaults.standard.data(forKey: storage) {
            saved = try? JSONDecoder().decode(Profile.self, from: data)
        }
    }

    func show(_ parent: NSWindow) {
        alert.messageText = workspaceText("Hausmeister", "Housekeeper")
        alert.informativeText = workspaceText(
            "Ein Profil für alle Teams. Die Freigabe einer Sitzung erfolgt separat in KiraBridge.",
            "One profile for all teams. Session authorization is separate in KiraBridge.")
        alert.addButton(withTitle: workspaceText("Speichern", "Save"))
        alert.addButton(withTitle: workspaceText("Abbrechen", "Cancel"))
        if saved != nil { alert.addButton(withTitle: workspaceText("Profil entfernen", "Remove profile")) }
        site.addItems(withTitles: [workspaceText("Lokal", "Local"), "Server"])
        site.selectItem(at: saved?.host == .server ? 1 : 0)
        cli.addItems(withTitles: KirOSCLI.allCases.map { $0.rawValue })
        cli.selectItem(withTitle: saved?.cli.rawValue ?? "codex")
        for field in [site, cli] {
            field.target = self
            field.action = #selector(reload)
        }
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 460, height: 440))
        let titles = [workspaceText("Einsatzort", "Location"), "CLI", workspaceText("KI-Modell", "Model")]
        for (index, field) in [site, cli, model].enumerated() {
            let label = NSTextField(labelWithString: titles[index])
            let y = 408 - CGFloat(index) * 34
            label.frame = NSRect(x: 0, y: y + 3, width: 98, height: 21)
            field.frame = NSRect(x: 98, y: y, width: 312, height: 28)
            field.setAccessibilityLabel(titles[index])
            box.addSubview(label)
            box.addSubview(field)
        }
        info.font = .systemFont(ofSize: 12)
        info.frame = NSRect(x: 0, y: 220, width: 455, height: 115)
        let title = NSTextField(labelWithString: workspaceText("Lokaler ThreadDesk-Auftrag · nur lesen · ohne KI-Modell",
                                                                "Local ThreadDesk audit · read only · no AI model"))
        title.font = .boldSystemFont(ofSize: 13)
        title.frame = NSRect(x: 0, y: 193, width: 460, height: 22)
        box.addSubview(title)
        thread.placeholderString = "Thread-ID"
        thread.setAccessibilityLabel("ThreadDesk Thread-ID")
        thread.frame = NSRect(x: 0, y: 153, width: 235, height: 26)
        box.addSubview(thread)
        start.title = workspaceText("Hausmeister starten", "Start housekeeper")
        start.bezelStyle = .rounded
        start.target = self
        start.action = #selector(runAudit)
        start.frame = NSRect(x: 240, y: 148, width: 220, height: 34)
        box.addSubview(start)
        result.frame = NSRect(x: 0, y: 0, width: 455, height: 142)
        result.isSelectable = true
        result.stringValue = workspaceText("Prüft Konflikte, Projekt und Spiegel im angegebenen Thread. Die Profilwahl oben bleibt unverändert.",
                                            "Checks conflicts, project and mirror for the given thread. The profile above is unchanged.")
        box.addSubview(result)
        box.addSubview(info)
        alert.accessoryView = box
        reload()
        alert.beginSheetModal(for: parent) { [self] answer in
            revision += 1
            if answer == .alertThirdButtonReturn {
                UserDefaults.standard.removeObject(forKey: storage)
            } else if answer == .alertFirstButtonReturn, alert.buttons[0].isEnabled,
                      let name = cli.titleOfSelectedItem, let selected = KirOSCLI(rawValue: name),
                      let choice = model.titleOfSelectedItem,
                      let data = try? JSONEncoder().encode(Profile(host: host, cli: selected, model: choice)) {
                UserDefaults.standard.set(data, forKey: storage)
            }
        }
    }

    @objc private func runAudit() {
        let id = thread.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard id.range(of: #"\A[A-Za-z0-9_-]{1,128}\z"#, options: .regularExpression) != nil else {
            result.stringValue = workspaceText("Bitte die vollständige Thread-ID eingeben.", "Enter the full thread ID.")
            return
        }
        guard start.isEnabled else { return }
        start.isEnabled = false
        thread.isEnabled = false
        result.stringValue = workspaceText("Hausmeister prüft Thread ", "Housekeeper checking thread ") + id + " …"
        transport(["housekeeper", "mac", id], nil) { [weak self] data in
            guard let self else { return }
            self.start.isEnabled = true
            self.thread.isEnabled = true
            guard let data, let audit = try? JSONDecoder().decode(Audit.self, from: data),
                  audit.status == "ok", audit.role == "housekeeper", audit.thread_id == id,
                  audit.pid > 0, audit.revision >= 0, !audit.prompt.isEmpty, !audit.finding.isEmpty else {
                self.result.stringValue = workspaceText("Kein bestätigtes Ergebnis. Thread-ID und lokalen ThreadDesk-Zugriff prüfen.",
                                                        "No verified result. Check the thread ID and local ThreadDesk access.")
                return
            }
            self.result.stringValue = "housekeeper · PID \(audit.pid) · ThreadDesk \(id) · Rev. \(audit.revision)\n\(audit.prompt)\n\(audit.finding)"
        }
    }

    @objc private func reload() {
        revision += 1
        let expected = revision
        guard let name = cli.titleOfSelectedItem else { return }
        model.removeAllItems()
        model.isEnabled = false
        alert.buttons[0].isEnabled = false
        info.toolTip = nil
        info.stringValue = workspaceText("Modelle werden geprüft …", "Checking models …")
        transport(["models", host.rawValue, name], nil) { [weak self] data in
            guard let self, self.revision == expected else { return }
            guard let data, let catalog = try? JSONDecoder().decode(Catalog.self, from: data),
                  catalog.cli == name else {
                self.info.stringValue = workspaceText("Dienst nicht erreichbar.", "Service unavailable.")
                return
            }
            var notes: [String] = []
            if self.host == .server {
                notes.append(workspaceText("Nur Profilwahl. Serveraufträge warten auf einen isolierten Benutzerraum.",
                                           "Profile only. Server jobs require an isolated workspace."))
                if let difference = catalog.difference { notes.append(difference) }
                if let missing = catalog.missing_capabilities {
                    notes.append("\(missing.count) " + workspaceText("abweichende Rechte (Details per Mauszeiger)", "different permissions (hover for details)"))
                    self.info.toolTip = missing.joined(separator: ", ")
                }
            }
            if catalog.status == "available", !catalog.models.isEmpty {
                self.model.addItems(withTitles: catalog.models)
                if let saved = self.saved, saved.host == self.host, saved.cli.rawValue == name {
                    if catalog.models.contains(saved.model) {
                        self.model.selectItem(withTitle: saved.model)
                    } else {
                        notes.append(workspaceText("Gespeichertes Modell fehlt.", "Saved model unavailable."))
                    }
                }
                self.model.isEnabled = true
                self.alert.buttons[0].isEnabled = true
            } else {
                notes.append(workspaceText("Kein freigegebenes Modell.", "No authorized model."))
            }
            self.info.stringValue = notes.joined(separator: "\n")
        }
    }
}
