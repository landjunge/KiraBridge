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
    static func runCapture(executable: URL, arguments: [String], environment: [String: String],
                           timeout: TimeInterval = 60, maxStdoutBytes: Int = 65536,
                           maxStderrBytes: Int = 65536) throws -> (status: Int32, data: Data) {
        guard timeout.isFinite, timeout > 0, timeout <= 60,
              maxStdoutBytes > 0, maxStdoutBytes <= 1024 * 1024,
              maxStderrBytes > 0, maxStderrBytes <= 1024 * 1024 else {
            throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
        }
        let task = Process()
        task.executableURL = executable
        task.arguments = arguments
        task.environment = environment
        task.standardInput = FileHandle.nullDevice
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
        do { try task.run() }
        catch { throw DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true) }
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

struct DesktopDataFolder: Decodable {
    let contract: String
    let data: String

    static func resolve(_ receipt: Data) -> URL? {
        guard let report = try? JSONDecoder().decode(Self.self, from: receipt),
              report.contract == "directory-architecture-v1",
              report.data.hasPrefix("/"), report.data.utf8.count <= 4096,
              !report.data.utf8.contains(0) else { return nil }
        let url = URL(fileURLWithPath: report.data, isDirectory: true).standardizedFileURL
        guard url.path != "/", url.resolvingSymlinksInPath().path == url.path,
              let values = try? url.resourceValues(forKeys: [.isDirectoryKey]),
              values.isDirectory == true else { return nil }
        return url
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

// MARK: Desktop UI
import Cocoa
import WebKit

struct DesktopSnapshotFailure: Error {
    let message: String
}

enum DesktopSnapshotScenario: String { case overview, loading, unavailable, empty, workspace }

/// Self-screenshot mode: build the main window at the requested size, let it lay out
/// for two seconds, cache the content view into a PNG and exit. cacheDisplay works
/// without a Screen Recording grant; the web view centre may legitimately come out blank.
struct DesktopSnapshotRequest {
    let path: String
    let width: CGFloat
    let height: CGFloat
    let scenario: DesktopSnapshotScenario
    let language: String?

    static func parse(_ arguments: [String]) throws -> DesktopSnapshotRequest? {
        guard let index = arguments.firstIndex(of: "--snapshot") else { return nil }
        guard index + 1 < arguments.count else {
            throw DesktopSnapshotFailure(message: "--snapshot needs a .png path")
        }
        let path = arguments[index + 1]
        guard !path.isEmpty, path.lowercased().hasSuffix(".png") else {
            throw DesktopSnapshotFailure(message: "--snapshot path must end in .png")
        }
        var width: CGFloat = 1440
        var height: CGFloat = 900
        if let sizeIndex = arguments.firstIndex(of: "--size") {
            guard sizeIndex + 1 < arguments.count else {
                throw DesktopSnapshotFailure(message: "--size needs WIDTHxHEIGHT")
            }
            let parts = arguments[sizeIndex + 1].lowercased().split(separator: "x")
            guard parts.count == 2, let w = Double(parts[0]), let h = Double(parts[1]),
                  w.isFinite, h.isFinite, (820...4096).contains(w), (620...4096).contains(h) else {
                throw DesktopSnapshotFailure(message: "--size must be WIDTHxHEIGHT within the window minimum 820x620 and 4096x4096")
            }
            width = CGFloat(w)
            height = CGFloat(h)
        }
        var scenario = DesktopSnapshotScenario.overview
        if let scenarioIndex = arguments.firstIndex(of: "--scenario") {
            guard scenarioIndex + 1 < arguments.count,
                  let value = DesktopSnapshotScenario(rawValue: arguments[scenarioIndex + 1]) else {
                throw DesktopSnapshotFailure(message: "--scenario needs overview, loading, unavailable, empty or workspace")
            }
            scenario = value
        }
        var language: String?
        if let languageIndex = arguments.firstIndex(of: "--language") {
            guard languageIndex + 1 < arguments.count, ["de", "en"].contains(arguments[languageIndex + 1]) else {
                throw DesktopSnapshotFailure(message: "--language needs de or en")
            }
            language = arguments[languageIndex + 1]
        }
        return DesktopSnapshotRequest(path: path, width: width, height: height, scenario: scenario, language: language)
    }
}

/// Snapshot windows keep their requested frame even when it exceeds the screen;
/// cacheDisplay draws off-screen, so the usual screen constraint is counterproductive here.
final class DesktopSnapshotWindow: NSWindow {
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}

final class KiraBridgeApp: NSObject, NSApplicationDelegate, NSToolbarDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    /// The full release version (for example 0.8.0rc41); the bundle short version is numeric only.
    private static func aboutPanelOptions(
        release: String?, sourceCommit: String?
    ) -> [NSApplication.AboutPanelOptionKey: Any] {
        var options: [NSApplication.AboutPanelOptionKey: Any] = [.version: ""]

        if let release {
            options[.applicationVersion] = release
        }

        if let commit = sourceCommit, commit.utf8.count == 40,
           commit.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) {
            options[.version] = "App-Build \(commit.prefix(7))"
        }

        return options
    }

    @objc func showAbout(_ sender: Any?) {
        let release = Bundle.main.object(forInfoDictionaryKey: "KiraBridgeVersion") as? String
        let commit = Bundle.main.object(forInfoDictionaryKey: "KiraBridgeSourceCommit") as? String

        NSApp.activate(ignoringOtherApps: true)
        var options = Self.aboutPanelOptions(release: release, sourceCommit: commit)
        options[.applicationName] = FamilyHostProduct.title
        NSApp.orderFrontStandardAboutPanel(options: options)
    }

    var windows: [NSWindow] = []
    var mainView: WKWebView!
    var mainSplit: MainSplitController?
    var familyContent: FamilyContentController?
    private var threadDeskFamilyView: ThreadDeskFamilyView?
    private let settingsPopover = NSPopover()
    private var windowMagnet: FamilyWindowMagnet?
    private weak var magnetButton: NSButton?
    var bootstrapInProgress = false
    var bootstrapCleanupUnknown = false
    var familySwitchInProgress = false
    var familySwitchUnknown = false
#if FAMILY_WINDOW_BROKER
    private var tollGateSession: TollGateFamilySession?
    private var tollGateRequested = false
    private var tollGateCleanupUnknown = false
#endif
    var mainNavigationGeneration: UInt64 = 0
    private var workspaceDestination: ConsoleDestination = .overview
    private var workspaceFocusPending = false
    private var workspaceAgentFocusPending = false
    private var consoleNavigationID: UUID?
    private var workspaceAgents: ConsoleRead<[AgentInfo]> = .loading
    private var selectedWorkspaceAgent: String?
    private var selectedAgentContext: AgentContext?
    private var detailOpenedFromSidebar = false
    private var inspectorWasVisible: Bool?
    var navigationPolicy = DesktopNavigationPolicy()
    let openRequests = DesktopOpenRequests()
    /// Set before application.run() by the --snapshot entry; suppresses the login bootstrap.
    var snapshot: DesktopSnapshotRequest?

    /// Catalog-ID-only bridge. The renderer passes exactly one catalog ID and
    /// receives one of focused/failed/uncertain/missing; it never passes
    /// a URL, argv, PID or shell text. `__kbNativeShell` only marks this window as
    /// native-shelled so the login redirect keeps the console's shell=native query.
    private static let familyBridgeScript = """
    (() => {
      window.__kbNativeShell = true;
      window.__kbFamilyCallbacks = Object.create(null);
      window.__kbFamilySwitch = (appId) => new Promise((resolve) => {
        const id = (typeof crypto !== "undefined" && crypto.randomUUID)
          ? crypto.randomUUID() : String(Date.now()) + "-" + String(Math.random());
        window.__kbFamilyCallbacks[id] = outcome => {
          delete window.__kbFamilyCallbacks[id]; resolve(outcome);
        };
        window.webkit.messageHandlers.familySwitch.postMessage({ id: id, appId: String(appId) });
      });
    })();
    """

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        // Only the exact main console view, its main frame and the fixed console
        // origin may drive a family switch; subframes, popups and foreign origins
        // are ignored (the reply is bound to this same main view).
        guard let view = mainView,
              userContentController === view.configuration.userContentController,
              message.webView === mainView,
              !view.isLoading, Self.isConsoleURL(view.url),
              message.frameInfo.isMainFrame,
              message.frameInfo.securityOrigin.protocol == "http",
              message.frameInfo.securityOrigin.host == "127.0.0.1",
              message.frameInfo.securityOrigin.port == 8766,
              let body = message.body as? [String: Any] else { return }
        if message.name == "workspace", view.url?.path == "/" {
            receiveWorkspace(body)
            return
        }
        guard message.name == "familySwitch",
              familySwitchAdmits(sameView: message.webView === view,
                  mainFrame: message.frameInfo.isMainFrame,
                  scheme: message.frameInfo.securityOrigin.protocol,
                  host: message.frameInfo.securityOrigin.host,
                  port: message.frameInfo.securityOrigin.port, body: message.body),
              let id = body["id"] as? String,
              let appId = body["appId"] as? String else {
            return
        }
        let generation = mainNavigationGeneration
        performFamilySwitch(appId: appId) { [weak self, weak view] outcome in
            guard let self, let view else { return }
            self.replyFamilySwitch(id: id, outcome: outcome, view: view, generation: generation)
        }
    }

    private func receiveWorkspace(_ body: [String: Any]) {
        switch body["type"] as? String {
        case "view":
            if let id = body["view"] as? String, let destination = ConsoleDestination(viewID: id) {
                openConsoleView(destination)
            }
        case "selection":
            if body["id"] is NSNull {
                selectWorkspaceAgent(nil, fromCard: true)
            } else if let id = body["id"] as? String, !id.isEmpty, id.utf8.count <= 256 {
                selectWorkspaceAgent(id, fromCard: true)
            }
        case "context":
            if let id = body["id"] as? String, id == selectedWorkspaceAgent,
               let context = AgentContext(message: body), context != selectedAgentContext {
                selectedAgentContext = context
                refreshInspector()
            }
        case "theme":
            if let theme = body["theme"] as? String { applyWorkspaceTheme(theme) }
        default: break
        }
    }

    static func isConsoleURL(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == 8766
            && url.user == nil && url.password == nil
    }

    private func performFamilySwitch(appId: String, completion: @escaping (String) -> Void) {
        guard familySwitchCatalogIDs.contains(appId) else { completion("failed"); return }
#if FAMILY_WINDOW_BROKER
        // The opted-in view is reachable only through the native Family header.
        if appId == "tollgate", tollGateEmbeddingSelected { completion("failed"); return }
#endif
        guard !familySwitchUnknown else {
            completion("uncertain"); return
        }
        guard !familySwitchInProgress else {
            completion("failed"); return
        }
        familySwitchInProgress = true
        let home = FileManager.default.homeDirectoryForCurrentUser
        let cli = home.appendingPathComponent(".local/bin/kirabridge")
        let pid = ProcessInfo.processInfo.processIdentifier
        let arguments = ["--principal", "local", "family", "switch", appId,
                         "--source-pid", String(pid)]
        var environment = ProcessInfo.processInfo.environment
        environment["KIRABRIDGE_CONSOLE_EMBED"] = "1"
        DispatchQueue.global().async {
            let outcome: String
            do {
                let result = try DesktopBootstrap.runCapture(executable: cli,
                    arguments: arguments, environment: environment, timeout: 30)
                outcome = familySwitchOutcome(status: result.status, data: result.data, appId: appId)
            } catch {
                let failure = error as? DesktopBootstrapFailure
                outcome = failure?.kind == .processFailed && failure?.cleanupConfirmed == true
                    ? "missing" : "uncertain"
            }
            DispatchQueue.main.async {
                self.familySwitchInProgress = false
                if outcome == "uncertain" { self.familySwitchUnknown = true }
                completion(outcome)
            }
        }
    }

    func replyFamilySwitch(id: String, outcome: String, view: WKWebView, generation: UInt64) {
        guard view === mainView, generation == mainNavigationGeneration,
              !view.isLoading, Self.isConsoleURL(view.url) else { return }
        let idJson = familySwitchJsonString(id)
        let outcomeJson = familySwitchJsonString(outcome)
        let script = "window.__kbFamilyCallbacks && window.__kbFamilyCallbacks[\(idJson)] && window.__kbFamilyCallbacks[\(idJson)](\(outcomeJson));"
        view.evaluateJavaScript(script, completionHandler: nil)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Snapshot runs are fully headless: no Dock icon, no ordered-in window.
        NSApp.setActivationPolicy(snapshot == nil ? .regular : .prohibited)
        FamilyLocalization.choose(snapshot?.language ?? (snapshot == nil ? UserDefaults.standard.string(forKey: "family_language") : nil) ?? "de")
        updateApplicationMenu()
        let domain = "de.netzwerkpunkt.kirabridge" as CFString
        func preference(_ key: String) -> CFPropertyList? {
            CFPreferencesCopyValue(key as CFString, domain, kCFPreferencesCurrentUser, kCFPreferencesAnyHost)
        }
        if let appearance = (snapshot == nil ? UserDefaults.standard.string(forKey: "family_theme") : nil)
            ?? preference("appearance") as? String {
            applyWorkspaceTheme(appearance)
        }
        let storedWidth = (preference("window_width") as? NSNumber)?.doubleValue ?? 1440
        let storedHeight = (preference("window_height") as? NSNumber)?.doubleValue ?? 780
        let width = snapshot?.width ?? (storedWidth.isFinite && (FamilyLayout.minWindowWidth...4096).contains(storedWidth) ? storedWidth : 1440)
        let height = snapshot?.height ?? (storedHeight.isFinite && (620...4096).contains(storedHeight) ? storedHeight : 780)
        mainView = makeMainWindow(title: FamilyHostProduct.title, width: width, height: height)
        if FamilyHostProduct.isKirOS { familyContent?.selectModule(1) }
        if let snapshot {
            // The screenshot pass never bootstraps: no launcher run, no login load.
            // The view-controller fitting size shrinks the window on ordering; restore it.
            windows.first?.setContentSize(NSSize(width: snapshot.width, height: snapshot.height))
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) {
                self.finishSnapshot(snapshot)
            }
            return
        }
        if !FamilyHostProduct.isKirOS { bootstrap() }
        NSApp.activate(ignoringOtherApps: true)
    }

    private func updateApplicationMenu() {
        let menu = NSMenu()
        let item = NSMenuItem()
        menu.addItem(item)
        let applicationMenu = NSMenu()
        let about = NSMenuItem(title: L(FamilyHostProduct.isKirOS ? "kiros.about" : "app.about"),
                               action: #selector(showAbout(_:)), keyEquivalent: "")
        about.target = self
        applicationMenu.addItem(about)
        applicationMenu.addItem(NSMenuItem.separator())
        applicationMenu.addItem(withTitle: L(FamilyHostProduct.isKirOS ? "kiros.quit" : "app.quit"),
                                action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.submenu = applicationMenu
        NSApp.mainMenu = menu
    }

    private func finishSnapshot(_ request: DesktopSnapshotRequest) {
        func fail(_ message: String) -> Never {
            FileHandle.standardError.write(Data("snapshot failed: \(message)\n".utf8))
            exit(1)
        }
        guard let window = windows.first, let content = window.contentView else {
            fail("the main window is missing")
        }
        guard let rep = content.bitmapImageRepForCachingDisplay(in: content.bounds) else {
            fail("the window cannot allocate a cache rep")
        }
        window.layoutIfNeeded()
        content.layoutSubtreeIfNeeded()
        content.cacheDisplay(in: content.bounds, to: rep)
        guard let data = rep.representation(using: .png, properties: [:]) else {
            fail("PNG encoding failed")
        }
        do {
            try data.write(to: URL(fileURLWithPath: request.path))
        } catch {
            fail("writing \(request.path): \(error.localizedDescription)")
        }
        exit(0)
    }

    private static func installedKirOS() -> FamilyInstalledKirOS? {
        let bundle = Bundle.main
        let home = FileManager.default.homeDirectoryForCurrentUser
        if FamilyHostProduct.isKirOS { return FamilyInstalledKirOS.forActiveRelease(home: home) }
        guard bundle.bundleIdentifier == "de.netzwerkpunkt.kirabridge",
              let version = bundle.object(forInfoDictionaryKey: "KiraBridgeVersion") as? String,
              let commit = bundle.object(forInfoDictionaryKey: "KiraBridgeSourceCommit") as? String else { return nil }
        let resolver = FamilyInstalledKirOS(home: home,
                                            bundle: bundle.bundleURL.resolvingSymlinksInPath(),
                                            version: version, commit: commit)
        return resolver
    }

    /// The Agent Authority shell: native family header, native process sidebar, the
    /// console web view in the middle column and a native details placeholder on the right.
    func makeMainWindow(title: String, width: CGFloat, height: CGFloat) -> WKWebView {
        let configuration = mainConsoleConfiguration()
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.uiDelegate = self
        view.navigationDelegate = self
        let split = MainSplitController(webView: view, preferences: snapshot == nil ? .standard : nil)
        let workspace: KirOSWorkspaceController?
        if snapshot == nil || FamilyHostProduct.isKirOS {
            workspace = KirOSWorkspaceController(
                store: KirOSWorkspaceStore(url: KirOSWorkFolder.configDirectory.appendingPathComponent("kiros-workspace.json"))
            ) { member, team, _ in
                let terminal = Self.installedKirOS()?.makeTerminal(member: member, team: team)
                terminal?.onCleanupFailure = { [weak self] in
                    self?.familyContent?.header.showDetail(L("family.kirosCleanupUnknown"))
                }
                return terminal
            }
            workspace?.launchError = { L("family.kirosInstallUnavailable") }
        } else {
            workspace = nil
        }
        let content = FamilyContentController(split: split, kirosWorkspace: workspace)
        content.onOpenStandalone = { [weak self] target in self?.switchFamilyProduct(target) }
        content.header.products.onFocusProduct = { [weak self] target in self?.openStandaloneFamilyProduct(target) }
        if FamilyHostProduct.isKirOS {
            content.header.products.onOpen = { [weak self] target in self?.openStandaloneFamilyProduct(target) }
        } else if workspace != nil {
            content.header.products.onOpenKirOS = { [weak self] in
                self?.openStandaloneFamilyProduct("kiros")
                return self != nil
            }
        }
        content.onWorkspaceTeamChanged = { [weak self] in self?.syncWorkspaceTeam() }
        content.onWorkAreaChanged = { [weak self] in self?.syncPanels() }
#if FAMILY_WINDOW_BROKER
        content.dismissTollGate = { [weak self] in self?.restoreKiraBridge() ?? false }
#endif
        split.sidebar.onSelect = { [weak self] agent, activate in
            self?.selectWorkspaceAgent(agent.id, fromCard: false, activate: activate)
        }
        split.main.api = ConsoleAPI(webView: view)
        split.main.onAgents = { [weak self, weak split] agents in
            split?.sidebar.setAgents(agents)
            self?.workspaceAgents = agents
            self?.refreshInspector()
        }
        split.main.onBridge = { [weak content] in content?.header.setBridgeStatus($0) }
        split.main.onDestination = { [weak self] in self?.openConsoleView($0) }
        split.main.onWorkspaceResume = { [weak self] in self?.navigateConsoleDestination() }
        split.main.onProtocol = { [weak self] in self?.openProtocol() }
        split.onPanelsChanged = { [weak self] in self?.syncPanels() }
        split.main.onConsoleRetry = { [weak self] in self?.retryConsole() }
        split.inspector.onTerminals = { [weak self] in self?.openConsoleView(.terminals) }
        if !FamilyHostProduct.isKirOS { split.main.startPolling(sample: snapshot?.scenario) }
        let frame = NSRect(x: 0, y: 0, width: width, height: height)
        let style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable, .resizable]
        let window: NSWindow = snapshot == nil
            ? NSWindow(contentRect: frame, styleMask: style, backing: .buffered, defer: false)
            : DesktopSnapshotWindow(contentRect: frame, styleMask: style, backing: .buffered, defer: false)
        window.title = title
        window.contentMinSize = NSSize(width: FamilyLayout.minWindowWidth, height: FamilyLayout.minWindowHeight)
        window.contentViewController = content
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        let toolbar = NSToolbar(identifier: "KiraBridgeFamilyToolbar")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.centeredItemIdentifier = .init("toolbar.magnet")
        window.toolbar = toolbar
        window.toolbarStyle = .unifiedCompact
        if snapshot == nil {
            let workArea = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? window.frame
            let initialFrame = FamilyWindowMagnet.centeredFrame(size: window.frame.size, in: workArea)
            let magnet = FamilyWindowMagnet(window: window, initialFrame: initialFrame,
                                            hasPeers: FamilyWindowMagnet.hasRunningPeers())
            windowMagnet = magnet
            magnet.onStateChange = { [weak self] _ in self?.syncMagnetButton() }
            syncMagnetButton()
            window.makeKeyAndOrderFront(nil)
        }
        mainSplit = split
        familyContent = content
        windows.append(window)
        syncPanels()
        return view
    }

    func applyFamilyLanguage(_ code: String) {
        FamilyLocalization.choose(code)
        if snapshot == nil { UserDefaults.standard.set(code, forKey: "family_language") }
        updateApplicationMenu()
        familyContent?.header.localize()
        familyContent?.localizeWorkArea()
        threadDeskFamilyView?.localize()
        mainSplit?.localize()
        familyContent?.kirosWorkspace?.localize()
        for item in windows.first?.toolbar?.items ?? [] {
            let title = L(item.itemIdentifier.rawValue)
            item.label = title; item.paletteLabel = title; item.toolTip = title
            item.image?.accessibilityDescription = title
            if let button = item.view as? NSButton {
                button.toolTip = title
                button.setAccessibilityLabel(title)
            }
        }
        syncMagnetButton()
        syncConsoleLanguage(code)
        if mainSplit?.main.page == .workspace { mainSplit?.main.showWorkspaceDestination(workspaceDestination) }
        syncPanels()
    }

    private func syncConsoleLanguage(_ code: String) {
        guard let view = mainView, !view.isLoading, Self.isConsoleURL(view.url) else { return }
        view.evaluateJavaScript("window.kbSetLanguage && window.kbSetLanguage('\(code == "en" ? "en" : "de")');", completionHandler: nil)
    }

    /// The native header passes one catalog ID. TollGate embedding is local to
    /// this host and shares no message handler with the console WebView.
    func switchFamilyProduct(_ appId: String) {
        guard snapshot == nil else { return }
        if appId == "threaddesk", showThreadDeskFamily() { return }
#if FAMILY_WINDOW_BROKER
        if appId == "kirabridge", restoreKiraBridge() { return }
        if appId == "tollgate",
           tollGateEmbeddingSelected {
            showTollGate()
            return
        }
#endif
        openStandaloneFamilyProduct(appId)
    }

    private func openStandaloneFamilyProduct(_ appId: String) {
        guard snapshot == nil else { return }
        familyContent?.header.showDetail(L("family.switching"))
        let preferredBundle = appId == "kiros"
            ? FamilyInstalledKirOS.forActiveRelease(
                home: FileManager.default.homeDirectoryForCurrentUser
            )?.standaloneAppBundle()
            : nil
        FamilyWindowMagnet.focus(appId, preferredBundle: preferredBundle) { [weak self] opened in
            guard let self else { return }
            if opened || (appId == "kiros" && self.familyContent?.selectModule(1) == true) {
                self.familyContent?.header.showDetail("")
            } else {
                self.familyContent?.header.showDetail(L("family.failed"))
            }
        }
    }

    private func showThreadDeskFamily() -> Bool {
        guard let content = familyContent, let web = mainView, Self.isConsoleURL(web.url), !web.isLoading else {
            return false
        }
        let surface: ThreadDeskFamilyView
        if let threadDeskFamilyView {
            surface = threadDeskFamilyView
        } else {
            let api = ConsoleAPI(webView: web)
            surface = ThreadDeskFamilyView(read: api.get, preferences: .standard)
            threadDeskFamilyView = surface
            content.addChild(surface)
        }
        content.showWorkspace(.threaddesk, content: surface.view, preferences: .standard,
                              select: { [weak surface] slot in surface?.select(slot) },
                              openOriginal: { [weak self] in self?.openStandaloneFamilyProduct("threaddesk") })
        content.header.showDetail("")
        return true
    }

#if FAMILY_WINDOW_BROKER
    private var tollGateEmbeddingSelected: Bool {
        tollGateSession != nil || tollGateCleanupUnknown || TollGateFamilyAdmission.requested(home: TollGateFamilyAdmission.pilotHome)
    }

    private func showTollGate() {
        guard !tollGateCleanupUnknown, !familySwitchUnknown else {
            familyContent?.header.showDetail(L("family.uncertain"))
            return
        }
        if let session = tollGateSession, session.live,
           (try? session.admission.revalidate()) != nil {
            tollGateRequested = true
            familyContent?.showTollGate(session.view)
            familyContent?.header.showDetail("")
            return
        }
        guard !familySwitchInProgress, tollGateSession == nil else { return }
        tollGateRequested = true
        familySwitchInProgress = true
        familyContent?.header.showDetail(L("family.switching"))
        Task {
            defer { familySwitchInProgress = false }
            do {
                let home = TollGateFamilyAdmission.pilotHome
                let port = try FamilyNativePort(home: home, familyHome: TollGateFamilyAdmission.registryHome(for: home))
                let admission = try TollGateFamilyAdmission(port: port, home: home)
                let source = try admission.port.registeredBundle("kirabridge")
                let session = try await TollGateFamilySession.start(admission) {
                    let current = try admission.port.registeredBundle("kirabridge")
                    guard self.tollGateRequested, NSApp.isActive, self.windows.first?.isKeyWindow == true,
                          Bundle.main.bundleURL.path == source.0,
                          Bundle.main.executableURL?.path == source.1,
                          source == current else { throw FamilyFailure("family_source_changed") }
                }
                tollGateSession = session
                if tollGateRequested {
                    familyContent?.showTollGate(session.view)
                    familyContent?.header.showDetail("")
                }
                session.begin { [weak self, weak session] reason in
                    guard let self, self.tollGateSession === session else { return }
                    let visible = self.tollGateRequested
                    self.restoreKiraBridge()
                    if visible {
                        let message = reason == .dashboardUnavailable ? "family.tollgateUnavailable" : "family.tollgateEnded"
                        self.familyContent?.header.showDetail(L(message))
                    }
                    guard let session else { return }
                    Task {
                        self.tollGateCleanupUnknown = !(await session.cleanupConfirmed())
                        self.tollGateSession = nil
                    }
                }
            } catch {
                let failure = error as? FamilyFailure
                tollGateCleanupUnknown = failure?.unknown == true
                if tollGateRequested {
                    familyContent?.header.showDetail(Self.tollGateStartupMessage(error))
                }
                tollGateRequested = false
            }
        }
    }

    static func tollGateStartupMessage(_ error: Error) -> String {
        let familyFailure = error as? FamilyFailure
        if familyFailure?.unknown == true { return L("family.uncertain") }
        let code = familyFailure?.code ?? (error as? SystemBridgeFailure)?.code
        switch code {
        case "family_tollgate_in_use":
            return L("family.tollgateInUse")
        case "family_tollgate_owner_unresolved", "macos_process_unavailable",
             "macos_process_limit", "macos_process_changed":
            return L("family.tollgateOwnerUnresolved")
        default:
            return L("family.tollgateNotConfigured")
        }
    }

    @discardableResult
    private func restoreKiraBridge() -> Bool {
        guard tollGateRequested else { return false }
        tollGateRequested = false
        familyContent?.showTollGate(nil)
        familyContent?.header.showDetail("")
        return true
    }
#endif

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        let common: [NSToolbarItem.Identifier] = [.init("toolbar.sidebar"), .flexibleSpace, .init("toolbar.magnet"), .flexibleSpace]
        let permissions: [NSToolbarItem.Identifier] = FamilyHostProduct.isKirOS ? [] : [.init("toolbar.permissions")]
        return common + permissions + [.init("toolbar.settings"), .init("toolbar.inspector")]
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let item = NSToolbarItem(itemIdentifier: id)
        item.label = L(id.rawValue); item.toolTip = L(id.rawValue); item.target = self
        switch id.rawValue {
        case "toolbar.sidebar":
            item.image = NSImage(systemSymbolName: "sidebar.left", accessibilityDescription: item.label)
            item.action = #selector(toggleSidebar)
        case "toolbar.magnet":
            let button = NSButton(image: FamilyWindowMagnet.icon, target: self,
                                  action: #selector(toggleMagnet))
            button.bezelStyle = .toolbar
            button.setButtonType(.pushOnPushOff)
            magnetButton = button
            item.view = button
            syncMagnetButton()
        case "toolbar.permissions":
            item.image = NSImage(systemSymbolName: "desktopcomputer", accessibilityDescription: item.label)
            item.action = #selector(openConsolePermissions)
        case "toolbar.settings":
            let button = NSButton(image: NSImage(systemSymbolName: "gearshape", accessibilityDescription: item.label)
                                  ?? NSImage(), target: self, action: #selector(openConsoleSettings(_:)))
            button.bezelStyle = .toolbar
            button.toolTip = item.label
            button.setAccessibilityLabel(item.label)
            item.view = button
        case "toolbar.inspector":
            item.image = NSImage(systemSymbolName: "sidebar.right", accessibilityDescription: item.label)
            item.action = #selector(toggleInspector)
        default: return nil
        }
        return item
    }

    private func syncMagnetButton() {
        guard let button = magnetButton else { return }
        let enabled = windowMagnet?.state?.enabled ?? (snapshot != nil)
        button.isEnabled = windowMagnet?.state != nil
        button.state = enabled ? .on : .off
        button.contentTintColor = enabled ? Palette.green : .secondaryLabelColor
        button.toolTip = L(button.isEnabled ? (enabled ? "toolbar.magnetOn" : "toolbar.magnetOff")
                                           : "toolbar.magnetUnavailable")
        button.setAccessibilityLabel(L("toolbar.magnet"))
        button.setAccessibilityHelp(button.toolTip)
        button.setAccessibilityValue(L(enabled ? "toolbar.magnetEnabled" : "toolbar.magnetDisabled"))
    }

    @objc private func toggleMagnet() { windowMagnet?.toggle() }

    @objc func toggleSidebar() {
        if let desk = activeThreadDeskFamily {
            desk.toggleSidebar()
            syncPanels()
            return
        }
#if FAMILY_WINDOW_BROKER
        restoreKiraBridge()
#endif
        mainSplit?.toggleSidebar()
    }
    @objc func toggleInspector() {
        if let desk = activeThreadDeskFamily {
            desk.toggleInspector()
            syncPanels()
            return
        }
#if FAMILY_WINDOW_BROKER
        restoreKiraBridge()
#endif
        mainSplit?.toggleInspector()
    }
    @objc func openConsolePermissions() {
#if FAMILY_WINDOW_BROKER
        restoreKiraBridge()
#endif
        openConsoleView(.permissions)
    }
    @objc private func openConsoleSettings(_ button: NSButton) {
        if settingsPopover.isShown {
            settingsPopover.performClose(nil)
            return
        }
        let current = NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua])
        let controller = FamilySettingsController(theme: current == .aqua ? "light" : "dark")
        controller.onLanguage = { [weak self] code in self?.applyFamilyLanguage(code) }
        controller.onTheme = { [weak self] theme in self?.setFamilyTheme(theme) }
        controller.onOpenDataFolder = { [weak self] completion in
            guard let self else { completion(false); return }
            self.openResolvedDataFolder(completion: completion)
        }
        if let mainSplit, !mainSplit.view.isHidden {
            controller.onResetPanels = { [weak mainSplit] in
                guard let mainSplit, !mainSplit.view.isHidden else { return }
                mainSplit.resetPanelLayout()
            }
            controller.showboxTabs = (mainSplit.leftShowbox.tabsVisible, mainSplit.rightShowbox.tabsVisible)
            controller.onShowboxTabs = { [weak mainSplit] side, visible in
                (side == .links ? mainSplit?.leftShowbox : mainSplit?.rightShowbox)?.setTabsVisible(visible)
            }
        }
        settingsPopover.behavior = .transient
        settingsPopover.contentViewController = controller
        settingsPopover.show(relativeTo: button.bounds, of: button, preferredEdge: .maxY)
    }

    private func openResolvedDataFolder(completion: @escaping (Bool) -> Void) {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let launcher = home.appendingPathComponent(".local/bin/kirabridge")
        let environment = ProcessInfo.processInfo.environment
        DispatchQueue.global().async {
            let receipt = try? DesktopBootstrap.run(executable: launcher, arguments: ["paths"],
                                                    environment: environment, timeout: 10)
            DispatchQueue.main.async {
                guard let receipt, let folder = DesktopDataFolder.resolve(receipt) else {
                    completion(false)
                    return
                }
                completion(NSWorkspace.shared.open(folder))
            }
        }
    }

    private var activeThreadDeskFamily: ThreadDeskFamilyView? {
        guard let content = familyContent, let surface = threadDeskFamilyView, surface.isViewLoaded,
              surface.view.superview === content.view else { return nil }
        return surface
    }

    private func syncPanels() {
        guard let split = mainSplit else { return }
        familyContent?.updateKirOSTeamMenu()
        let desk = activeThreadDeskFamily
        for item in windows.first?.toolbar?.items ?? [] {
            let id = item.itemIdentifier.rawValue
            guard id == "toolbar.sidebar" || id == "toolbar.inspector" else { continue }
            let isSidebar = id == "toolbar.sidebar"
            let isVisible = isSidebar ? (desk?.sidebarVisible ?? split.sidebarVisible)
                                      : (desk?.inspectorVisible ?? split.inspectorVisible)
            item.autovalidates = false
            item.isEnabled = desk != nil || (isSidebar ? split.canToggleSidebar : split.canToggleInspector)
            let key = desk == nil && split.main.terminalVisible
                ? (isSidebar ? "toolbar.kirosSidebar" : "toolbar.kirosInspector")
                : id
            let title = L(key + (item.isEnabled ? (isVisible ? "Hide" : "Show") : "Narrow"))
            item.label = title; item.toolTip = title
            item.image?.accessibilityDescription = title
        }
        if inspectorWasVisible != split.inspectorVisible {
            inspectorWasVisible = split.inspectorVisible
            syncWorkspaceAgent(focus: false)
        }
    }

    func openConsoleView(_ destination: ConsoleDestination) {
        familyContent?.selectModule(0)
        workspaceDestination = destination
        workspaceFocusPending = true
        workspaceAgentFocusPending = false
        mainSplit?.main.show(.workspace)
        navigateConsoleDestination()
    }

    private func navigateConsoleDestination() {
        guard let web = mainView, !web.isLoading, Self.isConsoleURL(web.url) else { return }
        let destination = workspaceDestination
        let generation = mainNavigationGeneration, id = UUID()
        consoleNavigationID = id
        web.callAsyncJavaScript("return window.kbShowWorkspace?.(viewID, sectionID, focus) === true;",
            arguments: ["viewID": destination.viewID, "sectionID": destination.sectionID, "focus": workspaceFocusPending],
            in: nil, in: .page) { [weak self, weak web] result in
            guard let self, let web, self.mainView === web, self.mainNavigationGeneration == generation,
                  self.consoleNavigationID == id, Self.isConsoleURL(web.url) else { return }
            if case .success(let value) = result, value as? Bool == true {
                self.workspaceFocusPending = false
                self.mainSplit?.main.setConsoleState(.ready)
                if self.mainSplit?.main.page == .workspace {
                    self.mainSplit?.main.showWorkspaceDestination(destination)
                    let focusAgent = self.workspaceAgentFocusPending
                    self.workspaceAgentFocusPending = false
                    self.syncWorkspaceAgent(focus: focusAgent)
                }
            } else {
                self.mainSplit?.main.setConsoleState(.destinationUnavailable)
            }
        }
    }

    private func selectWorkspaceAgent(_ id: String?, fromCard: Bool, activate: Bool = true) {
        guard let split = mainSplit else { return }
        let sidebarOrigin = fromCard && id == nil && detailOpenedFromSidebar ? selectedWorkspaceAgent : nil
        if activate || selectedWorkspaceAgent != id {
            detailOpenedFromSidebar = activate && id != nil && !fromCard
        }
        if selectedWorkspaceAgent != id { selectedAgentContext = nil }
        selectedWorkspaceAgent = id
        split.sidebar.setSelection(id)
        refreshInspector()
        if activate && id != nil && !split.inspectorVisible
            && (split.main.page != .workspace || workspaceDestination.viewID != "overview") {
            openConsoleView(.overview)
            workspaceAgentFocusPending = true
            return
        }
        let returnedToSidebar = sidebarOrigin.map { split.sidebarVisible && split.sidebar.focusAgent($0) } ?? false
        syncWorkspaceAgent(focus: !returnedToSidebar && activate && (fromCard || !split.inspectorVisible))
    }

    private func refreshInspector() {
        let agent = workspaceAgents.value?.first { $0.id == selectedWorkspaceAgent }
        mainSplit?.inspector.show(agent, context: selectedAgentContext, stale: workspaceAgents.isStale)
    }

    private func syncWorkspaceAgent(focus: Bool) {
        guard let web = mainView, let split = mainSplit, !web.isLoading, Self.isConsoleURL(web.url) else { return }
        if focus && split.main.page == .workspace {
            web.window?.makeFirstResponder(web)
        }
        web.callAsyncJavaScript("window.kbSetWorkspaceAgent?.(agentID, inspectorVisible, focus);",
            arguments: ["agentID": selectedWorkspaceAgent as Any? ?? NSNull(),
                        "inspectorVisible": split.inspectorVisible, "focus": focus],
            in: nil, in: .page, completionHandler: nil)
    }

    private func syncWorkspaceTeam() {
        guard let web = mainView, !web.isLoading, Self.isConsoleURL(web.url) else { return }
        let team = familyContent?.kirosWorkspace?.selectedTeam
        web.callAsyncJavaScript("window.kbSetWorkspaceTeam?.(teamID, selected);",
            arguments: ["teamID": team?.bridgeTeamID as Any? ?? NSNull(), "selected": team != nil],
            in: nil, in: .page, completionHandler: nil)
    }

    private func applyWorkspaceTheme(_ theme: String) {
        guard ["light", "dark"].contains(theme) else { return }
        NSApp.appearance = NSAppearance(named: theme == "light" ? .aqua : .darkAqua)
    }

    private func setFamilyTheme(_ theme: String) {
        applyWorkspaceTheme(theme)
        if snapshot == nil { UserDefaults.standard.set(theme, forKey: "family_theme") }
        syncConsoleTheme(theme)
    }

    private func syncConsoleTheme(_ theme: String) {
        guard let web = mainView, !web.isLoading, Self.isConsoleURL(web.url) else { return }
        web.callAsyncJavaScript("window.kbSetTheme?.(theme);", arguments: ["theme": theme],
                                in: nil, in: .page, completionHandler: nil)
    }

    private func openProtocol() {
        guard let origin = mainView?.url,
              Self.isConsoleURL(origin), let url = URL(string: "/protocol", relativeTo: origin)?.absoluteURL,
              navigationPolicy.allowsPopup(url) else { return }
        if let existing = windows.dropFirst().first, let web = existing.contentView as? WKWebView {
            web.load(URLRequest(url: url))
            existing.makeKeyAndOrderFront(nil)
            return
        }
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = mainView.configuration.websiteDataStore
        makeWindow(title: "KiraBridge · " + L("workspace.protocol"), width: 1000, height: 750,
                   suppliedConfiguration: configuration).load(URLRequest(url: url))
    }

    private func retryConsole() {
        guard snapshot == nil, !bootstrapCleanupUnknown, !bootstrapInProgress,
              let web = mainView, !web.isLoading else { return }
        mainSplit?.main.setConsoleState(.loading, newPage: true)
        if Self.isConsoleURL(web.url) { web.reload() } else { bootstrap() }
    }

    private func mainConsoleConfiguration() -> WKWebViewConfiguration {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = snapshot == nil && !FamilyHostProduct.isKirOS ? .default() : .nonPersistent()
        if FamilyHostProduct.isKirOS { return configuration }
        // Only the main console window bridges the catalog-ID family switch.
        configuration.userContentController.add(self, name: "familySwitch")
        configuration.userContentController.add(self, name: "workspace")
        configuration.userContentController.addUserScript(
            WKUserScript(source: Self.familyBridgeScript, injectionTime: .atDocumentStart,
                         forMainFrameOnly: true))
        return configuration
    }

    func makeWindow(title: String, width: CGFloat, height: CGFloat, suppliedConfiguration: WKWebViewConfiguration? = nil) -> WKWebView {
        let configuration = suppliedConfiguration ?? mainConsoleConfiguration()
        configuration.applicationNameForUserAgent = "KiraBridgeDesktop"
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.uiDelegate = self
        view.navigationDelegate = self
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = title
        window.minSize = NSSize(width: 820, height: 620)
        window.contentView = view
        window.isReleasedWhenClosed = false
        window.center()
        window.makeKeyAndOrderFront(nil)
        windows.append(window)
        return view
    }

    func bootstrap() {
        guard !FamilyHostProduct.isKirOS, !bootstrapInProgress else { return }
        bootstrapInProgress = true
        let home = FileManager.default.homeDirectoryForCurrentUser
        let launcher = home.appendingPathComponent(".local/bin/kirabridge")
        var environment = ProcessInfo.processInfo.environment
        environment["KIRABRIDGE_CONSOLE_EMBED"] = "1"
        DispatchQueue.global().async {
            do {
                let data = try DesktopBootstrap.run(executable: launcher,
                    arguments: ["approvals"], environment: environment)
                let receipt = try DesktopLoginReceipt(data: data)
                DispatchQueue.main.async {
                    self.bootstrapInProgress = false
                    self.bootstrapCleanupUnknown = false
                    self.navigationPolicy.authorizeLogin(receipt)
                    self.loadLogin(receipt.loginFile.path)
                    self.openRequests.resolve(self.navigationPolicy, ready: self.mainView != nil)
                }
            } catch {
                let failure = (error as? DesktopBootstrapFailure)
                    ?? DesktopBootstrapFailure(kind: .processFailed, cleanupConfirmed: true)
                DispatchQueue.main.async {
                    self.bootstrapInProgress = !failure.cleanupConfirmed
                    self.bootstrapCleanupUnknown = !failure.cleanupConfirmed
                    self.mainSplit?.main.setConsoleState(.unavailable, newPage: true)
                    self.openRequests.failAll()
                    self.showError(failure.localizedDescription, retryAllowed: failure.cleanupConfirmed)
                }
            }
        }
    }

    func loadLogin(_ path: String) {
        guard navigationPolicy.allowsLoginPath(path), let file = navigationPolicy.loginFile else {
            showError(L("app.loginNotAssigned")); return
        }
        mainView.loadFileURL(file, allowingReadAccessTo: file)
    }

    func showError(_ text: String, retryAllowed: Bool = true) {
        let alert = NSAlert()
        alert.messageText = L("app.openError")
        alert.informativeText = text
        if retryAllowed { alert.addButton(withTitle: L("app.retry")) }
        alert.addButton(withTitle: L("app.close"))
        let response = alert.runModal()
        if retryAllowed && response == .alertFirstButtonReturn { bootstrap() }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if let window = windows.first {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        }
        // A family Reopen must preserve the owned main view and its state.
        // Only an unfinished first login may need the existing bootstrap path.
        if snapshot == nil, navigationPolicy.loginFile == nil && !bootstrapCleanupUnknown { bootstrap() }
        return true
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        guard webView === mainView else { return }
        mainNavigationGeneration &+= 1
        mainSplit?.main.setConsoleState(.loading, newPage: true)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === mainView, Self.isConsoleURL(webView.url) else { return }
        let generation = mainNavigationGeneration
        let script = "location.origin === 'http://127.0.0.1:8766' && !!document.querySelector('.family-console-shell')"
        webView.evaluateJavaScript(script) { [weak self, weak webView] value, _ in
            guard let self, let webView, self.mainView === webView,
                  self.mainNavigationGeneration == generation, Self.isConsoleURL(webView.url) else { return }
            guard value as? Bool == true else {
                self.mainSplit?.main.setConsoleState(.unavailable, newPage: true)
                return
            }
            self.mainSplit?.main.setConsoleState(.ready, newPage: true)
            self.syncConsoleLanguage(FamilyLocalization.language)
            self.syncWorkspaceTeam()
            self.syncWorkspaceAgent(focus: false)
            if let theme = UserDefaults.standard.string(forKey: "family_theme"), ["light", "dark"].contains(theme) {
                self.syncConsoleTheme(theme)
            } else {
                webView.evaluateJavaScript("document.documentElement.dataset.theme") { [weak self, weak webView] result, _ in
                    guard let self, let webView, self.mainView === webView, self.mainNavigationGeneration == generation,
                          Self.isConsoleURL(webView.url), let theme = result as? String else { return }
                    self.applyWorkspaceTheme(theme)
                }
            }
            self.mainSplit?.main.refresh()
            if self.mainSplit?.main.page == .workspace { self.navigateConsoleDestination() }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if webView === mainView, (error as NSError).code != NSURLErrorCancelled {
            mainSplit?.main.setConsoleState(.unavailable, newPage: true)
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        self.webView(webView, didFail: navigation, withError: error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if webView === mainView { mainSplit?.main.setConsoleState(.unavailable, newPage: true) }
    }

    func application(_ sender: NSApplication, openFiles filenames: [String]) {
        guard !FamilyHostProduct.isKirOS else { sender.reply(toOpenOrPrint: .failure); return }
        guard !bootstrapCleanupUnknown else { sender.reply(toOpenOrPrint: .failure); return }
        if mainView != nil && navigationPolicy.loginFile == nil && !bootstrapInProgress { bootstrap() }
        openRequests.submit(filenames, policy: navigationPolicy,
            ready: mainView != nil && !bootstrapInProgress,
            load: { self.loadLogin($0) },
            reply: { sender.reply(toOpenOrPrint: $0 ? .success : .failure) })
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        familyContent?.kirosWorkspace?.reloadWorkspaceFromStore()
        familyContent?.header.products.refreshInstallations()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let familyContent, familyContent.kirosWorkspace != nil else { return .terminateNow }
        // Reply on a later loop turn even when there are no owned sessions to close.
        familyContent.closeTerminal {
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) {
#if FAMILY_WINDOW_BROKER
        tollGateSession?.stop()
#endif
        openRequests.failAll()
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard navigationPolicy.allowsPopup(navigationAction.request.url) else { return nil }
        if let existing = windows.dropFirst().first {
            existing.makeKeyAndOrderFront(nil)
            (existing.contentView as? WKWebView)?.load(navigationAction.request)
            return nil
        }
        let view = makeWindow(title: "KiraBridge · Protokoll", width: 1000, height: 750, suppliedConfiguration: configuration)
        return view
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        switch navigationPolicy.decision(for: navigationAction.request.url,
                                         activated: navigationAction.navigationType == .linkActivated) {
        case .external:
            if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        case .deny:
            decisionHandler(.cancel)
        case .allow:
            decisionHandler(.allow)
        }
    }
}

if CommandLine.arguments == [CommandLine.arguments[0], "--system-operation"] {
    guard !FamilyHostProduct.isKirOS else { exit(2) }
    runSystemOperationMode()
}

let snapshotRequest: DesktopSnapshotRequest?
do {
    snapshotRequest = try DesktopSnapshotRequest.parse(CommandLine.arguments)
} catch let failure as DesktopSnapshotFailure {
    FileHandle.standardError.write(Data("snapshot: \(failure.message)\n".utf8))
    exit(1)
} catch {
    FileHandle.standardError.write(Data("snapshot: \(error.localizedDescription)\n".utf8))
    exit(1)
}
let delegate = KiraBridgeApp()
delegate.snapshot = snapshotRequest
let application = NSApplication.shared
application.delegate = delegate
application.run()
