#if FAMILY_WINDOW_BROKER
import AppKit
import CryptoKit
import Darwin
import WebKit

/// A separate, owner-written opt-in pins the exact registered executable. The
/// bundle supplies no authority to select its own hash or its data directory.
@MainActor
struct TollGateFamilyAdmission {
    let port: FamilyNativePort
    let home: String
    let pinPath: String
    let pin: Data
    let directory: String
    let executable: String
    let installation: String
    let dataHome: String
    let dataID: String
    let userID: String
    let digest: String

    static func configurationPath(for registryPath: String) -> String {
        URL(fileURLWithPath: registryPath).deletingLastPathComponent()
            .appendingPathComponent("family-tollgate.json").path
    }

    static var pilotHome: String {
        ProcessInfo.processInfo.environment["KIRABRIDGE_TOLLGATE_PILOT_HOME"] ?? NSHomeDirectory()
    }

    static func registryHome(for home: String) -> String? {
        home == NSHomeDirectory() ? ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"] : nil
    }

    static func requested(home: String) -> Bool {
        let registry = FamilyNativePort.registrationPath(home: home, familyHome: registryHome(for: home))
        var info = stat()
        return lstat(configurationPath(for: registry), &info) == 0 || errno != ENOENT
    }

    init(port: FamilyNativePort, home: String) throws {
        self.port = port
        self.home = home
        pinPath = Self.configurationPath(for: port.registryPath)
        _ = try FamilyFiles.canonical(pinPath)
        pin = try FamilyFiles.read(pinPath, limit: 8192, privateMode: true)
        guard let fields = try JSONSerialization.jsonObject(with: pin) as? [String: String],
              Set(fields.keys) == ["schema", "binary_sha256"],
              fields["schema"] == "kirabridge.tollgate-embedding.pilot.v1",
              let digest = fields["binary_sha256"],
              digest.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil else {
            throw FamilyFailure("family_tollgate_pin_invalid")
        }
        self.digest = digest
        // The pilot only starts inside a separately owned test HOME. The
        // path within it is the same one TollGate normally uses.
        guard let entry = getpwuid(getuid()),
              let accountHome = SystemControl.canonicalExecutablePath(String(cString: entry.pointee.pw_dir)),
              home != accountHome, !home.hasPrefix(accountHome + "/") else {
            throw FamilyFailure("family_tollgate_test_home_required")
        }
        _ = try Self.privateDirectoryID(home)
        dataHome = home + "/.tollgate"
        dataID = try Self.privateDirectoryID(dataHome)
        userID = try Self.privateDirectoryID(dataHome + "/User")
        (directory, executable, installation) = try port.registeredBundle("tollgate")
        guard executable == directory + "/Contents/MacOS/TollGateHost" else {
            throw FamilyFailure("family_tollgate_pin_invalid")
        }
    }

    static func privateDirectoryID(_ path: String) throws -> String {
        _ = try FamilyFiles.canonical(path)
        var info = stat()
        guard lstat(path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid(), info.st_mode & 0o077 == 0 else {
            throw FamilyFailure("family_tollgate_data_untrusted")
        }
        return "\(info.st_dev):\(info.st_ino)"
    }

    func verifyCode() async throws {
        let directory = self.directory
        let executable = self.executable
        let digest = self.digest
        try await Task.detached(priority: .userInitiated) {
            let binary = try Data(contentsOf: URL(fileURLWithPath: executable), options: .mappedIfSafe)
            guard SHA256.hash(data: binary).map({ String(format: "%02x", $0) }).joined() == digest else {
                throw FamilyFailure("family_tollgate_pin_changed")
            }
            _ = try DesktopBootstrap.run(executable: URL(fileURLWithPath: "/usr/bin/codesign"),
                arguments: ["--verify", "--strict", "--deep", directory], environment: [:], timeout: 5)
        }.value
    }

    func revalidate() throws {
        try port.policy()
        let (directory, executable, installation) = try port.registeredBundle("tollgate")
        guard directory == self.directory, executable == self.executable, installation == self.installation,
              try FamilyFiles.read(pinPath, limit: 8192, privateMode: true) == pin,
              try Self.privateDirectoryID(dataHome) == dataID,
              try Self.privateDirectoryID(dataHome + "/User") == userID else {
            throw FamilyFailure("family_tollgate_pin_changed")
        }
    }

    static func refuseForeignOwner(except owned: Set<Int32> = []) throws {
        // Inspect both LaunchServices and the kernel. Older installations and
        // direct executable starts need not match today's registry path or ID.
        if NSWorkspace.shared.runningApplications.contains(where: { app in
            !app.isTerminated && !owned.contains(app.processIdentifier) && (
                app.bundleIdentifier == FamilyNativePort.bundles["tollgate"]
                || app.bundleURL?.lastPathComponent.lowercased().hasPrefix("tollgate") == true
                || app.executableURL?.lastPathComponent.lowercased().hasPrefix("tollgate") == true
            )
        }) {
            throw FamilyFailure("family_tollgate_in_use")
        }
        let snapshot = try SystemServices.kernelSnapshot()
        guard snapshot.unavailable.isEmpty else {
            throw FamilyFailure("family_tollgate_owner_unresolved")
        }
        if snapshot.records.contains(where: {
            !owned.contains($0.pid) && $0.name.lowercased().hasPrefix("tollgate")
        }) {
            throw FamilyFailure("family_tollgate_in_use")
        }
    }
}

@MainActor
struct TollGateReady {
    let origin: URL
    let backend: Int32
    let nonce: String

    static func parse(_ frame: Data, challenge: String, helper: Int32) throws -> TollGateReady? {
        let invalid = FamilyFailure("family_tollgate_receipt_invalid")
        guard frame.count <= 1024, frame.last == 10, frame.filter({ $0 == 10 }).count == 1,
              let fields = try JSONSerialization.jsonObject(with: frame) as? [String: Any],
              fields["schema"] as? String == "tollgate.family-backend.v1",
              fields["challenge"] as? String == challenge,
              try SystemBridge.integer(fields, "helper_pid") == Int(helper) else { throw invalid }
        if fields["status"] as? String == "in_use",
           Set(fields.keys) == ["schema", "status", "challenge", "helper_pid"] { return nil }
        guard fields["status"] as? String == "ready",
              Set(fields.keys) == ["schema", "status", "challenge", "helper_pid", "backend_pid", "backend_nonce", "origin"],
              let text = fields["origin"] as? String, let origin = URL(string: text),
              let port = origin.port, (1...65535).contains(port), text == "http://127.0.0.1:\(port)",
              let nonce = fields["backend_nonce"] as? String, UUID(uuidString: nonce) != nil else { throw invalid }
        let backend = try SystemBridge.integer(fields, "backend_pid")
        guard (2...Int(Int32.max)).contains(backend), backend != Int(helper) else { throw invalid }
        return TollGateReady(origin: origin, backend: Int32(backend), nonce: nonce)
    }

    var dashboard: URL { URL(string: origin.absoluteString + "/dashboard?embed=1")! }

    func permits(_ url: URL?) -> Bool {
        guard let url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme == "http", parts.percentEncodedHost == "127.0.0.1", parts.port == origin.port,
              parts.user == nil, parts.password == nil, parts.percentEncodedPath == "/dashboard" else { return false }
        guard let query = parts.queryItems,
              query.filter({ $0.name == "embed" }).map(\.value) == ["1"],
              Set(query.map(\.name)).count == query.count else { return false }
        return query.allSatisfy { item in
            switch item.name {
            case "embed": return true
            case "lang": return item.value == "de" || item.value == "en"
            case "mode": return item.value == "plain" || item.value == "expert"
            default: return false
            }
        }
    }

    func confirm() async throws {
        let url = URL(string: origin.absoluteString + "/_native/ready")!
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [:]
        configuration.httpShouldSetCookies = false
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = 2
        configuration.timeoutIntervalForResource = 2
        let session = URLSession(configuration: configuration, delegate: TollGateNoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let (bytes, response) = try await session.bytes(from: url)
        guard response.url == url, (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw FamilyFailure("family_tollgate_readiness_invalid")
        }
        var data = Data()
        for try await byte in bytes {
            guard data.count < 1024 else { throw FamilyFailure("family_tollgate_readiness_invalid") }
            data.append(byte)
        }
        guard let value = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              Set(value.keys) == ["pid", "nonce"], value["nonce"] as? String == nonce,
              try SystemBridge.integer(value, "pid") == Int(backend) else {
            throw FamilyFailure("family_tollgate_readiness_invalid")
        }
        let control = URL(string: origin.absoluteString + "/v1/control")!
        let (_, challenge) = try await session.bytes(from: control)
        guard challenge.url == control, (challenge as? HTTPURLResponse)?.statusCode == 401 else {
            throw FamilyFailure("family_tollgate_auth_invalid")
        }
    }
}

private final class TollGateNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class TollGateFamilySession: NSObject, WKNavigationDelegate {
    enum EndReason { case ended, dashboardUnavailable }

    let process: Process
    let lifetime: FileHandle
    let helper: SystemServices.Record
    let backend: SystemServices.Record
    let ready: TollGateReady
    let admission: TollGateFamilyAdmission
    let view: WKWebView
    private var monitor: Task<Void, Never>?
    private var onEnd: (@MainActor (EndReason) -> Void)?
    private var onFirstReady: (@MainActor () -> Void)?
    private var firstLoadDeadline: TimeInterval?
    private(set) var dashboardReady = false
    private var stopped = false

    init(process: Process, lifetime: FileHandle, helper: SystemServices.Record, backend: SystemServices.Record,
                 ready: TollGateReady, admission: TollGateFamilyAdmission) {
        self.process = process
        self.lifetime = lifetime
        self.helper = helper
        self.backend = backend
        self.ready = ready
        self.admission = admission
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        view = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        view.navigationDelegate = self
    }

    static func startRegisteredPilot(check: () throws -> Void) async throws -> TollGateFamilySession {
        let home = TollGateFamilyAdmission.pilotHome
        let port = try FamilyNativePort(home: home, familyHome: TollGateFamilyAdmission.registryHome(for: home))
        let admission = try TollGateFamilyAdmission(port: port, home: home)
        let source = try port.registeredBundle("kirabridge")
        return try await start(admission) {
            let current = try port.registeredBundle("kirabridge")
            try check()
            guard Bundle.main.bundleURL.path == source.0, Bundle.main.executableURL?.path == source.1,
                  source == current else { throw FamilyFailure("family_source_changed") }
        }
    }

    static func start(_ admission: TollGateFamilyAdmission, check: () throws -> Void) async throws -> TollGateFamilySession {
        try TollGateFamilyAdmission.refuseForeignOwner()
        let scope = try await FamilyPathScope.authorize(executable: admission.port.pathCheckExecutable,
            target: "tollgate", path: admission.directory,
            policyPath: admission.port.policyPath, policySHA: admission.port.policySHA,
            registrySHA: FamilyFiles.hash(admission.port.registryData), home: admission.home)
        try await admission.verifyCode()
        try check()
        try admission.revalidate()
        try FamilyPathScope.revalidate(scope, path: admission.directory)
        try TollGateFamilyAdmission.refuseForeignOwner()

        let process = Process(), control = Pipe(), receipt = Pipe()
        let lifetime = control.fileHandleForWriting, reader = receipt.fileHandleForReading
        let challenge = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        process.executableURL = URL(fileURLWithPath: admission.executable)
        process.arguments = ["--family-backend", challenge]
        process.standardInput = control
        process.standardOutput = receipt
        process.standardError = FileHandle.nullDevice
        process.environment = ["HOME": admission.home, "CFFIXED_USER_HOME": admission.home, "PATH": "/usr/bin:/bin",
                               "TOLLGATE_HOME": admission.dataHome, "TOLLGATE_REQUIRE_AUTH": "1"]
        try process.run()
        try? control.fileHandleForReading.close()
        try? receipt.fileHandleForWriting.close()
        defer { try? reader.close() }
        var observedBackend: SystemServices.Record?
        var leaseRefused = false
        do {
            let frame = try await Task.detached(priority: .userInitiated) {
                try Self.readFrame(reader.fileDescriptor)
            }.value
            guard let ready = try TollGateReady.parse(frame, challenge: challenge, helper: process.processIdentifier) else {
                guard await Self.waitForExit(process, seconds: 2), process.terminationReason == .exit,
                      process.terminationStatus == 75 else {
                    throw FamilyFailure("family_tollgate_receipt_invalid")
                }
                leaseRefused = true
                throw FamilyFailure("family_tollgate_in_use")
            }
            guard process.isRunning else { throw FamilyFailure("family_tollgate_readiness_invalid") }
            let helper = try Self.identity(process.processIdentifier, parent: getpid())
            let backend = try Self.identity(ready.backend, parent: helper.pid)
            guard SystemServices.codeExecutablePath(helper.pid) == admission.executable else {
                throw FamilyFailure("family_tollgate_identity_changed")
            }
            observedBackend = backend
            try await ready.confirm()
            try check()
            try admission.revalidate()
            try TollGateFamilyAdmission.refuseForeignOwner(except: [helper.pid, backend.pid])
            guard process.isRunning, try Self.identity(helper.pid, parent: getpid()) == helper,
                  try Self.identity(backend.pid, parent: helper.pid) == backend else {
                throw FamilyFailure("family_tollgate_identity_changed")
            }
            return TollGateFamilySession(process: process, lifetime: lifetime, helper: helper, backend: backend,
                                         ready: ready, admission: admission)
        } catch {
            try? lifetime.close()
            let exited = await Self.waitForExit(process, seconds: 7)
            // The product's EOF watchdog owns cleanup; an unproved child
            // disappearance after a bad receipt must not trigger another start.
            if !exited || !(leaseRefused || observedBackend.map(Self.generationAbsent) == true) {
                throw FamilyFailure("family_tollgate_cleanup_unknown", unknown: true)
            }
            throw error
        }
    }

    private static func identity(_ pid: Int32, parent: Int32) throws -> SystemServices.Record {
        let record = try SystemServices.kernelRecord(pid)
        guard record.parent == parent, record.uid == getuid(), record.realUID == getuid(),
              record.savedUID == getuid(), !record.tty else { throw FamilyFailure("family_tollgate_identity_changed") }
        return record
    }

    var live: Bool {
        !stopped && process.isRunning && (try? Self.identity(helper.pid, parent: getpid())) == helper
            && (try? Self.identity(backend.pid, parent: helper.pid)) == backend
    }

    func begin(onReady: (@MainActor () -> Void)? = nil, onEnd: @escaping @MainActor (EndReason) -> Void) {
        guard !stopped, self.onEnd == nil else { return }
        onFirstReady = onReady
        self.onEnd = onEnd
        firstLoadDeadline = ProcessInfo.processInfo.systemUptime + 15
        view.load(URLRequest(url: ready.dashboard))
        monitor = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 400_000_000)
                guard let self, !Task.isCancelled else { return }
                guard self.live, (try? self.admission.revalidate()) != nil else {
                    self.end(.ended)
                    return
                }
                if let deadline = self.firstLoadDeadline, ProcessInfo.processInfo.systemUptime >= deadline {
                    self.end(.dashboardUnavailable)
                    return
                }
            }
        }
    }

    private func end(_ reason: EndReason) {
        let notify = onEnd
        stop()
        notify?(reason)
    }

    func stop() {
        guard !stopped else { return }
        stopped = true
        onEnd = nil
        onFirstReady = nil
        firstLoadDeadline = nil
        dashboardReady = false
        monitor?.cancel()
        monitor = nil
        view.stopLoading()
        try? lifetime.close()
    }

    func cleanupConfirmed() async -> Bool {
        guard await Self.waitForExit(process, seconds: 7) else { return false }
        return Self.generationAbsent(backend)
    }

    private static func generationAbsent(_ expected: SystemServices.Record) -> Bool {
        if let current = try? SystemServices.kernelRecord(expected.pid) {
            return current.start != expected.start
        }
        return Darwin.kill(expected.pid, 0) == -1 && errno == ESRCH
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(webView === view && live && action.targetFrame?.isMainFrame == true
                        && ready.permits(action.request.url) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(webView === view && live && response.isForMainFrame && response.canShowMIMEType
                        && (response.response as? HTTPURLResponse)?.statusCode == 200
                        && ready.permits(response.response.url) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === view, ready.permits(webView.url), firstLoadDeadline != nil else { return }
        firstLoadDeadline = nil
        dashboardReady = true
        let notify = onFirstReady
        onFirstReady = nil
        notify?()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if webView === view && firstLoadDeadline != nil { end(.dashboardUnavailable) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        self.webView(webView, didFail: navigation, withError: error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if webView === view && onEnd != nil { end(.dashboardUnavailable) }
    }

    private static func waitForExit(_ process: Process, seconds: Double) async -> Bool {
        let deadline = ProcessInfo.processInfo.systemUptime + seconds
        while process.isRunning && ProcessInfo.processInfo.systemUptime < deadline {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return !process.isRunning
    }

    private nonisolated static func readFrame(_ fd: Int32) throws -> Data {
        var result = Data(), buffer = [UInt8](repeating: 0, count: 1025)
        let deadline = ProcessInfo.processInfo.systemUptime + 20
        while ProcessInfo.processInfo.systemUptime < deadline {
            var descriptor = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let status = Darwin.poll(&descriptor, 1, 100)
            if status == 0 || (status < 0 && errno == EINTR) { continue }
            guard status > 0 else { break }
            let count = Darwin.read(fd, &buffer, 1025 - result.count)
            if count < 0 && errno == EINTR { continue }
            guard count > 0, result.count + count <= 1024 else { break }
            result.append(contentsOf: buffer.prefix(count))
            if result.contains(10) { return result }
        }
        throw FamilyFailure("family_tollgate_receipt_invalid")
    }
}
#endif
