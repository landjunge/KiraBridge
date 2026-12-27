import Foundation
import Darwin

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

// MARK: Finder menu
final class DesktopFolderMenu: NSObject {
    private var opening = false

    func install(in menu: NSMenu) {
        let file = NSMenu(title: L("folder.file"))
        let root = NSMenuItem(title: file.title, action: nil, keyEquivalent: "")
        root.submenu = file
        menu.addItem(root)
        for kind in DesktopFolder.allCases {
            let item = file.addItem(withTitle: L("folder." + kind.rawValue),
                                    action: #selector(openFolder(_:)), keyEquivalent: "")
            item.representedObject = kind.rawValue
            item.target = self
        }
    }

    @objc private func openFolder(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String,
              let kind = DesktopFolder(rawValue: key) else { return }
        open(kind) { opened in
            guard !opened else { return }
            let alert = NSAlert()
            alert.messageText = sender.title
            alert.informativeText = L("folder.unavailable")
            alert.runModal()
        }
    }

    func open(_ kind: DesktopFolder, completion: @escaping (Bool) -> Void) {
        guard !opening else { completion(false); return }
        opening = true
        let home = FileManager.default.homeDirectoryForCurrentUser
        let launcher = home.appendingPathComponent(".local/bin/kirabridge")
        let environment = ProcessInfo.processInfo.environment
        DispatchQueue.global().async {
            let receipt = try? DesktopBootstrap.run(executable: launcher, arguments: ["paths"],
                                                    environment: environment, timeout: 25)
            DispatchQueue.main.async {
                self.opening = false
                guard let receipt, let folder = DesktopDataFolder.resolve(receipt, kind: kind) else {
                    completion(false)
                    return
                }
                completion(NSWorkspace.shared.open(folder))
            }
        }
    }
}

// MARK: Application delegate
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
    private var workspacePropertiesPending = false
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

    // Keep the handler out of the page's JS world. Only a genuine click (including
    // keyboard activation) on one of the visible overview links sends a fixed ID.
    private static let chatGPTWorld = WKContentWorld.world(name: "KiraBridgeChatGPT")
    private static let chatGPTScript = """
    (() => {
      if (location.origin !== "http://127.0.0.1:8766" || location.pathname !== "/" ||
          new URLSearchParams(location.search).get("shell") !== "native") return;
      document.addEventListener("click", event => {
        const link = event.target.closest?.("a[data-chatgpt-launch]");
        if (!link) return;
        event.preventDefault();
        if (!event.isTrusted || event.button !== 0 || document.hidden ||
            !link.closest("#overview:not([hidden]) > #overview-home:not([hidden])") ||
            !link.getClientRects().length || link.hasAttribute("target")) return;
        const id = link.dataset.chatgptLaunch;
        const href = link.getAttribute("href");
        if ((id === "browser" && href === "https://chatgpt.com/") ||
            (id === "desktop" && href === "chatgpt://")) {
          window.webkit.messageHandlers.chatGPTLaunch.postMessage({id});
        }
      }, true);
    })();
    """

    private func openChatGPT(_ id: String) {
        let workspace = NSWorkspace.shared
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        config.createsNewApplicationInstance = false
        let failure: () -> Void = { [weak self] in
            self?.familyContent?.header.showDetail(id == "desktop"
                ? workspaceText("ChatGPT-App nicht verfügbar.", "ChatGPT app unavailable.")
                : workspaceText("Browser nicht verfügbar.", "Browser unavailable."))
        }
        switch id {
        case "desktop":
            // The installed ChatGPT and Codex can share a bundle ID. Never
            // dispatch the synthetic chatgpt:// signal via Launch Services.
            let app = URL(fileURLWithPath: "/Applications/ChatGPT.app", isDirectory: true)
            guard app.resolvingSymlinksInPath().path == app.path,
                  let bundle = Bundle(url: app), bundle.bundleIdentifier == "com.openai.codex",
                  bundle.executableURL?.lastPathComponent == "ChatGPT" else { failure(); return }
            workspace.openApplication(at: app, configuration: config) { application, error in
                if error != nil || application == nil { DispatchQueue.main.async { failure() } }
            }
        case "browser":
            // Resolve the default HTTPS browser independently of universal links.
            guard let probe = URL(string: "https://example.invalid/"),
                  let browser = workspace.urlForApplication(toOpen: probe),
                  let site = URL(string: "https://chatgpt.com/") else { failure(); return }
            workspace.open([site], withApplicationAt: browser, configuration: config) { application, error in
                if error != nil || application == nil { DispatchQueue.main.async { failure() } }
            }
        default: break
        }
    }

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
        if message.name == "chatGPTLaunch" {
            guard message.world == Self.chatGPTWorld, snapshot == nil, !FamilyHostProduct.isKirOS,
                  view.url?.path == "/", !view.isHiddenOrHasHiddenAncestor,
                  let window = view.window, window.isVisible, !window.isMiniaturized,
                  mainSplit?.main.page == .workspace, workspaceDestination.viewID == "overview",
                  body.count == 1, let id = body["id"] as? String else { return }
            openChatGPT(id)
            return
        }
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
            if body["view"] as? String == "status" {
                mainSplit?.main.showStatus()
            } else if let id = body["view"] as? String, let destination = ConsoleDestination(viewID: id) {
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
        let invocation = FamilySwitchInvocation(appID: appId, home: FileManager.default.homeDirectoryForCurrentUser)
        DispatchQueue.global().async {
            let outcome = invocation.run()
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
        if snapshot == nil {
            DistributedNotificationCenter.default().addObserver(
                self, selector: #selector(reopenKirOS(_:)),
                name: FamilyHostProduct.isKirOS ? FamilyWindowMagnet.kirOSReopen : FamilyWindowMagnet.bridgeReopen,
                object: String(getpid())
            )
        }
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

    private let folderMenu = DesktopFolderMenu()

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
        if !FamilyHostProduct.isKirOS { folderMenu.install(in: menu) }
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
            let store = KirOSWorkspaceStore(url: KirOSWorkFolder.configDirectory.appendingPathComponent("kiros-workspace.json"))
            workspace = KirOSWorkspaceController(store: store) { [weak self] member, team, pane in
                guard let workspace = self?.familyContent?.kirosWorkspace else { return nil }
                let expected = workspace.workspace
                let terminal = Self.installedKirOS()?.makeTerminal(
                    member: member, team: team, localize: { L($0) },
                    stillSelected: { [weak workspace] in
                        guard let workspace, workspace.workspace == expected,
                              workspace.selectedTeam?.id == team.id,
                              workspace.selectedPane?.id == pane.id else { return false }
                        return (try? store.load()) == expected
                    }, allowsInput: { [weak workspace] in
                        workspace?.permitsInput(in: pane.id) == true
                    }, allowsTerminalControl: { [weak workspace] in
                        workspace?.permitsTerminalControl(in: pane.id) == true
                    }, allowsWorkerInbox: { [weak workspace] in
                        workspace?.permitsWorkerInbox(in: pane.id, teamID: team.id,
                                                      bridgeTeamID: team.bridgeTeamID) == true
                    }, trackUnknownPreparation: true
                )
                terminal?.onCleanupFailure = { [weak self] in
                    self?.familyContent?.header.showDetail(L("family.kirosCleanupUnknown"))
                }
                return terminal
            }
            if snapshot == nil {
                workspace?.readTeamModels = { query, done in
                    guard let installed = Self.installedKirOS() else { done(nil); return }
                    installed.readTeamModels(query, completion: done)
                }
                workspace?.readOriginal = { arguments, done in
                    guard let installed = Self.installedKirOS() else { done(nil); return }
                    installed.readOriginal(arguments, completion: done)
                }
            }
            workspace?.launchError = { L("family.kirosInstallUnavailable") }
        } else {
            workspace = nil
        }
        let content = FamilyContentController(split: split, kirosWorkspace: workspace)
        content.onOpenStandalone = { [weak self] target in self?.switchFamilyProduct(target) }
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
        split.main.onProtocol = { [weak self] in self?.openProtocol() }
        split.onPanelsChanged = { [weak self] in self?.syncPanels() }
        split.main.onConsoleRetry = { [weak self] in self?.retryConsole() }
        split.inspector.onTerminals = { [weak self] in self?.openConsoleView(.terminals) }
        split.inspector.onSettings = { [weak self] in
            self?.workspacePropertiesPending = true
            self?.openConsoleView(.overview)
        }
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
        window.titleVisibility = .hidden
        if snapshot == nil {
            let workArea = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? window.frame
            // Build 4 startup geometry: both side panels fit, bounded by the usable area.
            let available = window.contentRect(forFrameRect: workArea).size
            window.setContentSize(FamilyLayout.startupSize(requested: frame.size, available: available,
                                                           divider: split.splitView.dividerThickness))
            window.contentMinSize = NSSize(width: min(FamilyLayout.minWindowWidth, available.width),
                                           height: min(FamilyLayout.minWindowHeight, available.height))
            let initialFrame = FamilyWindowMagnet.centeredFrame(size: window.frame.size, in: workArea)
            // KiraBridge opens at its own startup frame and publishes it to the Magnet group
            // instead of adopting a smaller stored peer frame; KirOS still joins its peers.
            let magnet = FamilyWindowMagnet(window: window, initialFrame: initialFrame,
                                            hasPeers: FamilyHostProduct.isKirOS
                                                && FamilyWindowMagnet.hasRunningPeers())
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

    private var switchRequest: UUID?
    private var switchErrorText: String?

    private func openStandaloneFamilyProduct(_ appId: String) {
        guard snapshot == nil else { return }
        let request = UUID()
        switchRequest = request
        switchErrorText = nil
        familyContent?.header.showDetail(L("family.switching"))
        let preferredBundle = appId == "kiros"
            ? FamilyInstalledKirOS.forActiveRelease(
                home: FileManager.default.homeDirectoryForCurrentUser
            )?.standaloneAppBundle()
            : nil
        FamilyWindowMagnet.focus(appId, preferredBundle: preferredBundle) { [weak self] result in
            guard let self, self.switchRequest == request else { return }
            self.switchRequest = nil
            if case .failure(let reason) = result,
               !(reason == .unavailable && appId == "kiros" && FamilyWindowMagnet.runningKirOS().isEmpty
                 && preferredBundle == nil && self.familyContent?.selectModule(1) == true) {
                let name = FamilyWorkArea(rawValue: appId)?.title ?? (appId == "kiros" ? "KirOS" : "KiraBridge")
                let time = DateFormatter.localizedString(from: Date(), dateStyle: .none, timeStyle: .medium)
                let message = [name, time, L(reason.rawValue)].joined(separator: " · ")
                self.switchErrorText = message
                self.familyContent?.header.showDetail(message)
            } else {
                self.familyContent?.header.showDetail("")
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
                let session = try await TollGateFamilySession.startRegisteredPilot {
                    guard self.tollGateRequested, NSApp.isActive, self.windows.first?.isKeyWindow == true else {
                        throw FamilyFailure("family_source_changed")
                    }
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
        let common: [NSToolbarItem.Identifier] = [.flexibleSpace, .init("toolbar.magnet"), .flexibleSpace]
        let permissions: [NSToolbarItem.Identifier] = FamilyHostProduct.isKirOS ? [] : [.init("toolbar.permissions")]
        return common + permissions + [.init("toolbar.settings"), .init("toolbar.sidebar"), .init("toolbar.inspector")]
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
            self.folderMenu.open(.data, completion: completion)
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
        // A chosen agent shows its details, even while the Showbox covers them.
        if activate && id != nil { split.rightShowbox.select(showbox: false) }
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
        let open = workspacePropertiesPending
        workspacePropertiesPending = false
        web.callAsyncJavaScript("window.kbSetWorkspaceAgent?.(agentID, inspectorVisible, focus, open);",
            arguments: ["agentID": selectedWorkspaceAgent as Any? ?? NSNull(),
                        "inspectorVisible": split.inspectorVisible, "focus": focus || open, "open": open],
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
        if snapshot == nil {
            configuration.userContentController.add(self, contentWorld: Self.chatGPTWorld, name: "chatGPTLaunch")
            configuration.userContentController.addUserScript(
                WKUserScript(source: Self.chatGPTScript, injectionTime: .atDocumentStart,
                             forMainFrameOnly: true, in: Self.chatGPTWorld))
        }
        configuration.userContentController.addUserScript(
            WKUserScript(source: Self.familyBridgeScript, injectionTime: .atDocumentStart,
                         forMainFrameOnly: true))
        return configuration
    }

    func makeWindow(title: String, width: CGFloat, height: CGFloat, suppliedConfiguration: WKWebViewConfiguration? = nil) -> WKWebView {
        let configuration = suppliedConfiguration ?? mainConsoleConfiguration()
        configuration.applicationNameForUserAgent = "KiraBridgeDesktop"
        let view = WKWebView(frame: .zero, configuration: configuration)
        ProtocolExport.install(on: view)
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
        let launch = DesktopApprovalConsoleLaunch(
            home: FileManager.default.homeDirectoryForCurrentUser,
            environment: ProcessInfo.processInfo.environment)
        DispatchQueue.global().async {
            do {
                let receipt = try launch.run()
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

    @objc private func reopenKirOS(_ notification: Notification) {
        guard snapshot == nil else { return }
        _ = applicationShouldHandleReopen(NSApp, hasVisibleWindows: false)
        // The returning host may still show an earlier outgoing failure.
        // Leave unrelated service and permission notices untouched.
        guard windows.first?.isVisible == true else { return }
        let obsolete = switchRequest == nil ? switchErrorText : L("family.switching")
        switchRequest = nil
        switchErrorText = nil
        if let obsolete, familyContent?.header.detail.stringValue == obsolete {
            familyContent?.header.showDetail("")
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if let window = windows.first {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        }
        // A family Reopen must preserve the owned main view and its state.
        // Only an unfinished first login may need the existing bootstrap path.
        if !FamilyHostProduct.isKirOS, snapshot == nil,
           navigationPolicy.loginFile == nil && !bootstrapCleanupUnknown { bootstrap() }
        return true
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        guard webView === mainView else { return }
        mainNavigationGeneration &+= 1
        // Restore the destination and selection, never an old request for keyboard focus.
        workspaceFocusPending = false
        workspaceAgentFocusPending = false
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

    // Without these two, WebKit silently cancels the console's file choosers and
    // confirmations: card import and the keyboard editor would do nothing.
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, Self.isConsoleURL(frame.request.url), let window = webView.window else {
            completionHandler(nil); return
        }
        let dialog = NSOpenPanel()
        dialog.canChooseFiles = true
        dialog.canChooseDirectories = false
        dialog.allowsMultipleSelection = parameters.allowsMultipleSelection
        dialog.beginSheetModal(for: window) { completionHandler($0 == .OK ? dialog.urls : nil) }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard frame.isMainFrame, Self.isConsoleURL(frame.request.url), let window = webView.window else {
            completionHandler(false); return
        }
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: Locale.preferredLanguages.first?.hasPrefix("de") == true ? "Abbrechen" : "Cancel")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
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
        // These launch targets are handled solely by the isolated overview listener.
        if let url = navigationAction.request.url,
           url.scheme?.lowercased() == "chatgpt" ||
           ["https://chatgpt.com", "https://chatgpt.com/"].contains(url.absoluteString) {
            decisionHandler(.cancel)
            return
        }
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
func redirectKirOSLaunch() -> Never {
    let deadline = ProcessInfo.processInfo.systemUptime + 2
    var requested = false
    var reopened: Bool?
    repeat {
        let peers = FamilyWindowMagnet.runningOwners(FamilyHostProduct.isKirOS ? "kiros" : "kirabridge")
        if !requested, peers.count == 1, let owner = peers.first, owner.isFinishedLaunching {
            requested = true
            FamilyWindowMagnet.reopenKirOS(owner) { reopened = $0 }
        }
        if reopened == true { exit(0) }
        if reopened == false { break }
        RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
    } while ProcessInfo.processInfo.systemUptime < deadline
    FileHandle.standardError.write(Data("Family: existing instance activation unconfirmed.\n".utf8))
    exit(1)
}

if snapshotRequest == nil, Bundle.main.bundleIdentifier == FamilyWindowMagnet.bundleIDs[FamilyHostProduct.isKirOS ? "kiros" : "kirabridge"] {
    let directory = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/KiraBridge Family", isDirectory: true)
        .appendingPathComponent(FamilyHostProduct.isKirOS ? "KirOS" : "KiraBridge", isDirectory: true)
    do {
        guard let ownerFD = try FamilyWindowMagnet.claimKirOS(directory: directory) else {
            redirectKirOSLaunch()
        }
        // Older installed versions had no owner descriptor. Respect a running peer
        // without ending or taking over its sessions.
        if FamilyWindowMagnet.runningOwners(FamilyHostProduct.isKirOS ? "kiros" : "kirabridge").contains(where: \.isFinishedLaunching) {
            close(ownerFD)
            redirectKirOSLaunch()
        }
        // The kernel releases this descriptor on process exit.
    } catch {
        FileHandle.standardError.write(Data("Family: could not confirm instance ownership.\n".utf8))
        exit(1)
    }
}

let delegate = KiraBridgeApp()
delegate.snapshot = snapshotRequest
let application = NSApplication.shared
application.delegate = delegate
application.run()
