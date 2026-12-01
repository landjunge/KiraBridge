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
    }

    private struct Activation: Decodable {
        let release: String
        let version: String
        let commit: String
        let native_app: App
        let files: [String: String]
        let kiros: String
    }

    private struct Installed: Decodable {
        let version: String
        let commit: String
        let native_app: App
        let files: [String: String]
        let kiros: String
        let kiros_launcher_sha256: String
    }

    struct Launch: Equatable {
        let document: URL
        let launcher: URL
        let executable: URL
        let executableHash: String
    }

    func makeTerminal() -> FamilyTerminal? {
        guard let launch = resolve() else { return nil }
        return FamilyTerminal(document: launch.document, command: .init(
            launcher: launch.launcher, executable: launch.executable,
            // The KirOS work folder, where its file tools are allowed; the app's own folder is "/".
            arguments: KirOSWorkFolder.url(home: home).map { ["--workdir", $0.path] } ?? [],
            environment: nil
        ), verifyStart: { resolve() == launch })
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
              active.native_app.schema == "kirabridge.native-app.v1",
              active.native_app.path == "native/KiraBridge.app",
              active.native_app.source_commit == commit,
              let data = regularFile(executable, maximum: 65536, owner: true, executable: true),
              digest(data) == installed.kiros_launcher_sha256 else { return nil }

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
