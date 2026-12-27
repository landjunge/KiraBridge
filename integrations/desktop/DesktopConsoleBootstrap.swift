import Foundation
import Darwin

struct DesktopBootstrapFailure: LocalizedError {
    enum Kind: String { case timeout, outputLimit = "output_limit", processFailed = "process_failed", readFailed = "read_failed", cleanupUnknown = "cleanup_unknown" }
    let kind: Kind
    let cleanupConfirmed: Bool
    var errorDescription: String? {
        switch kind {
        case .timeout: return "Der lokale Starter hat zu lange gebraucht. Bitte versuche es erneut."
        case .outputLimit: return "Die Antwort des lokalen Starters ist zu groß."
        case .processFailed: return "Der lokale Starter konnte KiraBridge nicht öffnen."
        case .readFailed: return "Die Antwort des lokalen Starters konnte nicht gelesen werden."
        case .cleanupUnknown: return "Der lokale Starter konnte nicht zuverlässig beendet werden. Ein erneuter Start ist vorerst gesperrt."
        }
    }
}

enum DesktopBootstrap {
    typealias CaptureLaunch = (() throws -> Void) throws -> Void

    private static func captureInput(_ data: Data) throws -> FileHandle {
        var path = Array((NSTemporaryDirectory() + "kirabridge-input.XXXXXX").utf8CString)
        let descriptor = mkstemp(&path)
        guard descriptor >= 0 else {
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        guard unlink(path) == 0 else {
            try? handle.close()
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        try handle.write(contentsOf: data)
        try handle.seek(toOffset: 0)
        return handle
    }

    static func runCapture(executable: URL, arguments: [String], environment: [String: String],
                           timeout: TimeInterval = 60, maxStdoutBytes: Int = 65536,
                           maxStderrBytes: Int = 65536,
                           input: Data? = nil,
                           launch: CaptureLaunch = { try $0() }) throws -> (status: Int32, data: Data) {
        guard timeout.isFinite, timeout > 0, timeout <= 60,
              maxStdoutBytes > 0, maxStdoutBytes <= 1024 * 1024,
              maxStderrBytes > 0, maxStderrBytes <= 1024 * 1024 else {
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        let task = Process()
        task.executableURL = executable
        task.arguments = arguments
        task.environment = environment
        let standardInput = try input.map { try captureInput($0) }
        defer { try? standardInput?.close() }
        task.standardInput = standardInput ?? FileHandle.nullDevice
        let streams = [Pipe(), Pipe()]
        task.standardOutput = streams[0]
        task.standardError = streams[1]
        defer {
            for stream in streams {
                try? stream.fileHandleForReading.close()
                try? stream.fileHandleForWriting.close()
            }
        }
        let now = { Double(DispatchTime.now().uptimeNanoseconds) / 1_000_000_000 }
        let deadline = now() + timeout
        try launch {
            do { try task.run() }
            catch { throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true) }
        }
        for stream in streams { try? stream.fileHandleForWriting.close() }
        let descriptors = streams.map { $0.fileHandleForReading.fileDescriptor }
        var ended = [false, false], counts = [0, 0]
        let limits = [maxStdoutBytes, maxStderrBytes]
        var data = Data(), buffer = [UInt8](repeating: 0, count: 4096)
        var failure: DesktopBootstrapFailure.Kind?
        var terminationPhase = 0, phaseDeadline = deadline
        while true {
            let instant = now()
            if failure == nil && instant >= deadline { failure = .timeout }
            if let failure {
                if !task.isRunning {
                    task.waitUntilExit()
                    throw DesktopBootstrapFailure(kind: failure, cleanupConfirmed: true)
                }
                if terminationPhase == 0 {
                    task.terminate()  // This exact child only; never a process group.
                    terminationPhase = 1
                    phaseDeadline = instant + 0.25
                } else if instant >= phaseDeadline {
                    if terminationPhase == 1 {
                        if task.isRunning && task.processIdentifier > 1 {
                            _ = Darwin.kill(task.processIdentifier, SIGKILL)
                        }
                        terminationPhase = 2
                        phaseDeadline = instant + 0.25
                    } else {
                        throw DesktopBootstrapFailure(kind: .cleanupUnknown, cleanupConfirmed: false)
                    }
                }
            }
            if !task.isRunning && ended.allSatisfy({ $0 }) {
                task.waitUntilExit()
                return (task.terminationStatus, data)
            }
            var ready = descriptors.enumerated().map { index, fd in
                pollfd(fd: ended[index] ? -1 : fd,
                       events: Int16(POLLIN | POLLHUP | POLLERR), revents: 0)
            }
            let status = ready.withUnsafeMutableBufferPointer { pointer in
                Darwin.poll(pointer.baseAddress, nfds_t(pointer.count), 25)
            }
            if status < 0 {
                if errno != EINTR { failure = failure ?? .readFailed }
                continue
            }
            for index in ready.indices where ready[index].revents != 0 {
                let count = buffer.withUnsafeMutableBytes { pointer in
                    Darwin.read(descriptors[index], pointer.baseAddress, pointer.count)
                }
                if count < 0 {
                    if errno != EINTR { failure = failure ?? .readFailed }
                } else if count == 0 {
                    ended[index] = true
                } else {
                    let remaining = max(0, limits[index] - counts[index])
                    if index == 0 && failure == nil {
                        data.append(contentsOf: buffer.prefix(min(count, remaining)))
                    }
                    counts[index] += min(count, remaining + 1)
                    if counts[index] > limits[index] { failure = failure ?? .outputLimit }
                }
            }
        }
    }

    static func run(executable: URL, arguments: [String], environment: [String: String],
                    timeout: TimeInterval = 60, maxStdoutBytes: Int = 65536,
                    maxStderrBytes: Int = 65536) throws -> Data {
        let (status, data) = try runCapture(executable: executable, arguments: arguments,
            environment: environment, timeout: timeout, maxStdoutBytes: maxStdoutBytes,
            maxStderrBytes: maxStderrBytes)
        guard status == 0 else {
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        return data
    }
}

enum DesktopFolder: String, CaseIterable {
    case work, data, backups
}

struct DesktopDataFolder: Decodable {
    let contract: String
    let data: String
    let work: String?
    let backups: String?

    static func resolve(_ receipt: Data, kind: DesktopFolder = .data,
                        home: URL = FileManager.default.homeDirectoryForCurrentUser) -> URL? {
        guard let report = try? JSONDecoder().decode(Self.self, from: receipt),
              report.contract == "directory-architecture-v1" else { return nil }
        let path: String?
        switch kind {
        case .work: path = report.work
        case .data: path = report.data
        case .backups: path = report.backups
        }
        guard let path, path.hasPrefix("/"), path.utf8.count <= 4096,
              !path.utf8.contains(0), !path.split(separator: "/").contains("..") else { return nil }
        let url = URL(fileURLWithPath: path, isDirectory: true).standardizedFileURL
        let actual = url.resolvingSymlinksInPath()
        guard actual.path != "/",
              let values = try? actual.resourceValues(forKeys: [.isDirectoryKey]),
              values.isDirectory == true else { return nil }
        if actual.path == url.path { return actual }
        // Only accept the documented LocalData migration, never arbitrary symlinks.
        guard kind != .work else { return nil }
        let suffix = kind == .backups ? "/backups" : ""
        let alias = home.appendingPathComponent(".local/share/kirabridge" + suffix)
        let canonical = home.appendingPathComponent("KiraBridge/LocalData/runtime" + suffix)
        guard url.path == alias.path, actual.path == canonical.path,
              let info = try? FileManager.default.attributesOfItem(atPath: actual.path),
              info[.ownerAccountID] as? UInt32 == getuid() else { return nil }
        return actual
    }
}

enum DesktopNavigationDecision: String { case allow, external, deny }

struct DesktopLoginReceipt {
    let loginFile: URL
    static func isValidPath(_ path: String) -> Bool {
        path.hasPrefix("/") && !path.utf8.contains(0) && path.utf8.count <= 4096
            && path.hasSuffix("/approval-login.html")
    }
    init(data: Data) throws {
        guard let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let path = value["login_file"] as? String,
              Self.isValidPath(path) else {
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        loginFile = URL(fileURLWithPath: path)
    }
}

struct DesktopNavigationPolicy {
    private(set) var loginFile: URL?
    mutating func authorizeLogin(_ receipt: DesktopLoginReceipt) { loginFile = receipt.loginFile }
    func allowsLoginPath(_ path: String) -> Bool { loginFile != nil && path == loginFile?.path }
    private func isConsoleOrigin(_ url: URL) -> Bool {
        // Must match kirabridge.LOCAL_APPROVAL_URL; loopback aliases are other origins.
        url.scheme?.lowercased() == "http" && url.host == "127.0.0.1" && url.port == 8766
            && url.user == nil && url.password == nil
    }
    func decision(for url: URL?, activated: Bool) -> DesktopNavigationDecision {
        guard let url, url.user == nil, url.password == nil else { return .deny }
        if url.isFileURL {
            let local = url.host == nil || url.host == "" || url.host == "localhost"
            return local && url.port == nil && url.query == nil && url.path == loginFile?.path
                ? .allow : .deny
        }
        if isConsoleOrigin(url) { return .allow }
        if activated, [
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"
        ].contains(url.absoluteString) { return .external }
        if activated, ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
           let host = url.host, !host.isEmpty { return .external }
        return .deny
    }
    func allowsPopup(_ url: URL?) -> Bool {
        guard let url else { return false }
        return isConsoleOrigin(url) && url.path == "/protocol"
    }
}

final class DesktopOpenRequests {
    private var pending: [(String, (Bool) -> Void)] = []
    func submit(_ files: [String], policy: DesktopNavigationPolicy, ready: Bool,
                load: (String) -> Void, reply: @escaping (Bool) -> Void) {
        guard files.count == 1, let path = files.first,
              DesktopLoginReceipt.isValidPath(path) else { reply(false); return }
        if !ready || policy.loginFile == nil {
            guard pending.count < 16 else { reply(false); return }
            pending.append((path, reply))
            return
        }
        guard policy.allowsLoginPath(path) else { reply(false); return }
        load(path)
        reply(true)
    }
    func resolve(_ policy: DesktopNavigationPolicy, ready: Bool) {
        guard ready, policy.loginFile != nil else { return }
        let waiting = pending
        pending.removeAll(keepingCapacity: true)
        // Bootstrap already requested its one verified login load; do not reload its one-use ticket.
        for (path, reply) in waiting { reply(policy.allowsLoginPath(path)) }
    }
    func failAll() {
        let waiting = pending
        pending.removeAll(keepingCapacity: true)
        for (_, reply) in waiting { reply(false) }
    }
}

/// Shared launcher for the real local approvals console. The CLI starts or
/// authenticates the existing service and returns only the private file path.
struct DesktopApprovalConsoleLaunch {
    let home: URL
    let environment: [String: String]

    static let origin = URL(string: "http://127.0.0.1:8766")!

    func run() throws -> DesktopLoginReceipt {
        let executable = home.appendingPathComponent(".local/bin/kirabridge")
        // Resolve the configured LocalData file explicitly so the strict
        // private_directory check sees the real owner-only config directory,
        // not ~/.config/kirabridge through its compatibility symlink.
        let configFile = home.appendingPathComponent("KiraBridge/LocalData/config/config.toml")
        var embedded = environment
        embedded["KIRABRIDGE_CONSOLE_EMBED"] = "1"
        let data = try DesktopBootstrap.run(executable: executable,
            arguments: ["--config", configFile.path, "approvals"], environment: embedded)
        return try Self.embeddedReceipt(data)
    }

    static func embeddedReceipt(_ data: Data) throws -> DesktopLoginReceipt {
        let receipt = try DesktopLoginReceipt(data: data)
        guard let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              value["opened"] as? Bool == false,
              value["url"] as? String == origin.absoluteString + "/",
              isPrivateLoginFile(receipt.loginFile)
        else { throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true) }
        return receipt
    }

    static func isPrivateLoginFile(_ file: URL) -> Bool {
        guard file.isFileURL, DesktopLoginReceipt.isValidPath(file.path) else { return false }
        let descriptor = open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { return false }
        defer { close(descriptor) }
        var attributes = stat()
        return fstat(descriptor, &attributes) == 0 &&
            attributes.st_mode & S_IFMT == S_IFREG && attributes.st_uid == getuid() &&
            attributes.st_mode & 0o077 == 0 && attributes.st_size > 0 && attributes.st_size <= 65536
    }
}
