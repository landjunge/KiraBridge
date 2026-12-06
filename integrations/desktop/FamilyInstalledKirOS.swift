import CryptoKit
import Darwin
import Foundation

/// Resolves only the standard installer's active native release. A copied app,
/// stale release, PATH entry, option or legacy shim cannot select a command.
struct FamilyInstalledKirOS {
    let home: URL
    let bundle: URL
    let version: String
    let commit: String

    private struct App: Decodable, Equatable {
        let schema: String
        let path: String
        let source_commit: String
        let binary_sha256: String
        let bundle_id: String?
        let executable: String?
        let signing: String?
        let architecture: String?
    }

    private struct Activation: Decodable {
        let release: String
        let version: String
        let commit: String
        let native_app: App
        let native_apps: [String: App]?
        let native_apps_required: Bool?
        let files: [String: String]
        let file_modes: [String: Int]?
        let kiros: String
    }

    private struct Installed: Decodable {
        let version: String
        let commit: String
        let native_app: App
        let native_apps: [String: App]?
        let native_apps_required: Bool?
        let files: [String: String]
        let file_modes: [String: Int]?
        let kiros: String
        let kiros_launcher_sha256: String
    }

    struct Launch: Equatable {
        let document: URL
        let launcher: URL
        let executable: URL
        let executableHash: String
    }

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

    /// The standalone window runs the CLI from the same verified active release
    /// as the embedded workspace. The desktop bundle supplies no executable path.
    static func forActiveRelease(home: URL) -> Self? {
        let reader = Self(home: home, bundle: home, version: "", commit: "")
        let prefix = home.appendingPathComponent(".local/share/kirabridge/install")
        guard let active: Activation = reader.receipt(prefix.appendingPathComponent("current.json")),
              active.version.range(of: #"^[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?$"#,
                                   options: .regularExpression) != nil,
              active.commit.range(of: #"^[0-9a-f]{40}$"#, options: .regularExpression) != nil else { return nil }
        let bundle = prefix.appendingPathComponent("releases")
            .appendingPathComponent(active.version + "-" + active.commit.prefix(12))
            .appendingPathComponent("native/KiraBridge.app")
        return Self(home: home, bundle: bundle, version: active.version, commit: active.commit)
    }

    func makeTerminal(member: KirOSMember, team: KirOSTeam) -> FamilyTerminal? {
        guard let launch = resolve() else { return nil }
        let interpreter = launch.executable.deletingLastPathComponent().appendingPathComponent("python")
        guard FileManager.default.isExecutableFile(atPath: interpreter.path) else { return nil }
        var arguments = ["prepare", member.cli.rawValue, team.id.uuidString.lowercased(),
                         launch.executable.path,
                         "--member-id=" + member.id.uuidString.lowercased()]
        if let model = member.model { arguments += ["--model=" + model] }
        if let bridgeTeamID = team.bridgeTeamID { arguments += ["--team-id=" + bridgeTeamID] }
        let environment = Self.environment()
        return FamilyTerminal(document: launch.document, verifyStart: { resolve() == launch }) { done in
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
                    done(.failure(.init(message: message)))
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

    func resolve() -> Launch? {
        guard version.range(of: #"^[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?$"#,
                            options: .regularExpression) != nil,
              commit.range(of: "^[0-9a-f]{40}$", options: .regularExpression) != nil else { return nil }

        guard let homePath = canonicalPath(home), let bundlePath = canonicalPath(bundle) else { return nil }
        let home = URL(fileURLWithPath: homePath, isDirectory: true)
        let bundle = URL(fileURLWithPath: bundlePath, isDirectory: true)
        let prefix = home.appendingPathComponent(".local/share/kirabridge/install")
        let releases = prefix.appendingPathComponent("releases")
        let release = releases.appendingPathComponent(version + "-" + commit.prefix(12))
        let bin = release.appendingPathComponent("source/.venv/bin")
        let executable = bin.appendingPathComponent("kiros")
        guard [prefix, releases, release].allSatisfy({ safeDirectory($0, privateOwner: true) }),
              [bin.deletingLastPathComponent().deletingLastPathComponent(),
               bin.deletingLastPathComponent(), bin].allSatisfy({ safeDirectory($0) }),
              let active: Activation = receipt(prefix.appendingPathComponent("current.json")),
              let installed: Installed = receipt(release.appendingPathComponent("release.json")),
              active.release == release.path,
              active.commit == commit, installed.commit == commit,
              active.version == version, installed.version == version,
               active.kiros == installed.kiros,
               installed.kiros.range(of: "^[0-9a-f]{40}$", options: .regularExpression) != nil,
               active.native_app == installed.native_app,
               active.native_apps == installed.native_apps,
               active.native_apps_required == installed.native_apps_required,
               active.file_modes == installed.file_modes,
               active.native_app.schema == "kirabridge.native-app.v1",
               active.native_app.path == "native/KiraBridge.app",
               active.native_app.source_commit == commit,
               let data = regularFile(executable, maximum: 65536, owner: true, executable: true),
               digest(data) == installed.kiros_launcher_sha256 else { return nil }
        if let apps = active.native_apps {
            guard active.native_apps_required == true,
                  Set(apps.keys) == Set(["kirabridge", "kiros"]),
                  let companion = apps["kirabridge"], let standalone = apps["kiros"],
                  companion.schema == active.native_app.schema,
                  companion.path == active.native_app.path,
                  companion.source_commit == active.native_app.source_commit,
                  companion.binary_sha256 == active.native_app.binary_sha256,
                  companion.bundle_id == "de.netzwerkpunkt.kirabridge",
                  companion.executable == "KiraBridge",
                  companion.signing == "ad-hoc",
                  standalone.schema == "kirabridge.native-app.v1",
                  standalone.path == "native/KirOS.app",
                  standalone.source_commit == commit,
                  standalone.bundle_id == "de.netzwerkpunkt.kiros",
                  standalone.executable == "KirOS",
                  standalone.signing == "ad-hoc",
                  standalone.architecture == companion.architecture else { return nil }
        } else if active.native_apps_required == true {
            return nil
        }

        // Match the native build actually in use, including the dedicated
        // launcher and local scripts that can submit bytes to the PTY.
        let members = [
            "Contents/MacOS/KiraBridge",
            "Contents/MacOS/FamilyPTYChild",
            "Contents/Resources/FamilyTerminal/index.html",
            "Contents/Resources/FamilyTerminal/terminal.js",
            "Contents/Resources/FamilyTerminal/terminal.css",
            "Contents/Resources/FamilyTerminal/xterm.js",
            "Contents/Resources/FamilyTerminal/xterm.css",
        ]
        for member in members {
            let key = active.native_app.path + "/" + member
            let url = bundle.appendingPathComponent(member)
            guard let expected = active.files[key], installed.files[key] == expected,
                  let data = regularFile(url, maximum: 32 * 1024 * 1024,
                                         executable: member.hasPrefix("Contents/MacOS/")),
                  digest(data) == expected else { return nil }
            if member == members[0], expected != active.native_app.binary_sha256 { return nil }
        }
        return Launch(document: bundle.appendingPathComponent(members[2]),
                      launcher: bundle.appendingPathComponent(members[1]),
                      executable: executable, executableHash: installed.kiros_launcher_sha256)
    }

    func standaloneAppBundle() -> URL? {
        guard resolve() != nil else { return nil }
        let prefix = home.appendingPathComponent(".local/share/kirabridge/install")
        guard let active: Activation = receipt(prefix.appendingPathComponent("current.json")),
              let apps = active.native_apps,
              let descriptor = apps["kiros"],
              !version.isEmpty, !commit.isEmpty else { return nil }
        let release = prefix.appendingPathComponent("releases")
            .appendingPathComponent(version + "-" + commit.prefix(12))
        guard let installed: Installed = receipt(release.appendingPathComponent("release.json")),
              installed.native_apps == active.native_apps,
              installed.file_modes == active.file_modes,
              descriptor.source_commit == commit,
              descriptor.path == "native/KirOS.app" else { return nil }
        let memberPrefix = descriptor.path + "/"
        let installedFiles = installed.files.filter { $0.key.hasPrefix(memberPrefix) }
        let activeFiles = active.files.filter { $0.key.hasPrefix(memberPrefix) }
        guard !installedFiles.isEmpty, installedFiles == activeFiles,
              let modes = installed.file_modes else { return nil }
        let bundle = release.appendingPathComponent(descriptor.path)
        guard safeDirectory(bundle, privateOwner: true),
              let enumerator = FileManager.default.enumerator(
                at: bundle, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey]
              ) else { return nil }
        var actual = Set<String>()
        for case let path as URL in enumerator {
            guard let values = try? path.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
                  values.isSymbolicLink != true else { return nil }
            if values.isDirectory == true { continue }
            let relative = String(path.path.dropFirst(release.path.count + 1))
            actual.insert(relative)
        }
        guard actual == Set(installedFiles.keys) else { return nil }
        for (name, expected) in installedFiles {
            let path = release.appendingPathComponent(name)
            guard let mode = modes[name], mode == 0o644 || mode == 0o755,
                  let data = regularFile(path, maximum: 32 * 1024 * 1024, owner: true),
                  digest(data) == expected else { return nil }
            var info = stat()
            guard lstat(path.path, &info) == 0, Int(info.st_mode & 0o777) == mode else { return nil }
        }
        let executablePath = release.appendingPathComponent(memberPrefix + "Contents/MacOS/KirOS")
        guard let executableData = regularFile(
            executablePath, maximum: 32 * 1024 * 1024, owner: true, executable: true
        ), digest(executableData) == descriptor.binary_sha256,
              executableData.count >= 32,
              executableData.prefix(4) == Data([0xcf, 0xfa, 0xed, 0xfe]),
              let architecture = descriptor.architecture,
              architecture == "x86_64" || architecture == "arm64" else { return nil }
        let cpuType = UInt32(executableData[4])
            | (UInt32(executableData[5]) << 8)
            | (UInt32(executableData[6]) << 16)
            | (UInt32(executableData[7]) << 24)
        guard cpuType == (architecture == "x86_64" ? 0x01000007 : 0x0100000c) else { return nil }
        let infoPath = release.appendingPathComponent(memberPrefix + "Contents/Info.plist")
        guard let infoData = regularFile(infoPath, maximum: 65536, owner: true),
              let infoValue = try? PropertyListSerialization.propertyList(from: infoData, format: nil),
              let info = infoValue as? [String: Any],
              info["CFBundleIdentifier"] as? String == descriptor.bundle_id,
              info["CFBundleExecutable"] as? String == descriptor.executable,
              info["KiraBridgeSourceCommit"] as? String == commit,
              info["KiraBridgeVersion"] as? String == version else { return nil }
        return bundle
    }

    private func receipt<T: Decodable>(_ path: URL) -> T? {
        guard let data = regularFile(path, maximum: 4 * 1024 * 1024, owner: true, privateOwner: true)
        else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }

    private func safeDirectory(_ url: URL, privateOwner: Bool = false) -> Bool {
        guard canonicalPath(url) == url.path else { return false }
        var info = stat()
        return lstat(url.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR &&
            info.st_uid == getuid() && info.st_mode & (privateOwner ? 0o077 : 0o022) == 0
    }

    private func regularFile(_ url: URL, maximum: Int, owner: Bool = false,
                             privateOwner: Bool = false, executable: Bool = false) -> Data? {
        guard canonicalPath(url) == url.path else { return nil }
        let fd = open(url.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { return nil }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              (info.st_uid == getuid() || (!owner && info.st_uid == 0)),
              info.st_mode & (privateOwner ? 0o077 : 0o022) == 0,
              !executable || info.st_mode & 0o100 != 0,
              info.st_size > 0, info.st_size <= maximum,
              let data = try? handle.read(upToCount: maximum + 1), data.count == info.st_size else { return nil }
        return data
    }

    private func canonicalPath(_ url: URL) -> String? {
        guard let path = realpath(url.path, nil) else { return nil }
        defer { free(path) }
        return String(validatingUTF8: path)
    }

    private func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
}
