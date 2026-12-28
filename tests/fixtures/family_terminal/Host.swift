// A failed test should report its source line to pytest, not trap in AppKit.
func fixtureFailure(_ message: String, line: Int) -> Never {
    FileHandle.standardError.write(Data("Family fixture line \(line): \(message)\n".utf8))
    exit(1)
}

func fixtureCheck(_ ok: Bool, _ message: String = "check failed", line: Int = #line) {
    if !ok { fixtureFailure(message, line: line) }
}

func fixtureValue<T>(_ value: T?, line: Int = #line) -> T {
    guard let value else { fixtureFailure("missing \(T.self)", line: line) }
    return value
}

// Exercise the real capture guard. An oversized timeout rejects even a valid launch.
let auditProbe = try DesktopBootstrap.runCapture(
    executable: URL(fileURLWithPath: "/usr/bin/true"), arguments: [], environment: [:],
    timeout: FamilyInstalledKirOS.linkTimeout("housekeeper"))
fixtureCheck(auditProbe.status == 0)
let layoutOnly = CommandLine.arguments.last == "--layout-only"
let inheritedColors = ["NO_COLOR": "1", "COLORTERM": "", "TERM": "dumb"]
for cli in KirOSCLI.allCases {
    var expected = inheritedColors
    if cli == .claude || cli == .codex { expected.removeValue(forKey: "NO_COLOR") }
    fixtureCheck(FamilyInstalledKirOS.interactiveEnvironment(inheritedColors, cli: cli) == expected)
    for preference in [["NO_COLOR": "1"], ["NO_COLOR": "true", "COLORTERM": ""],
                       ["NO_COLOR": "1", "COLORTERM": "truecolor"]] {
        fixtureCheck(FamilyInstalledKirOS.interactiveEnvironment(preference, cli: cli) == preference)
    }
}
NSApplication.shared.setActivationPolicy(layoutOnly ? .prohibited : .regular)
NSApp.finishLaunching()
let args = CommandLine.arguments
let configuration = WKWebViewConfiguration()
configuration.websiteDataStore = .nonPersistent()
ShowboxTabsController.suppressLoading = true
let split = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration), preferences: nil)
let home = URL(fileURLWithPath: args[1], isDirectory: true)
let resolver = FamilyInstalledKirOS(home: home, bundle: URL(fileURLWithPath: args[2], isDirectory: true),
                                    version: args[3], commit: args[4])
let launcher = URL(fileURLWithPath: args[5])
let activeResolver = FamilyInstalledKirOS.forActiveRelease(home: home)
fixtureCheck(activeResolver?.resolve() != nil && activeResolver?.resolve() == resolver.resolve())
let release = URL(fileURLWithPath: args[6]).deletingLastPathComponent()
let kirosBundle = release.appendingPathComponent("native/KirOS.app")
let systemRoot = home.appendingPathComponent("SyntheticSystemApplications")
fixtureCheck(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot) == nil,
             "A missing installed app must not launch the private release payload")
try FileManager.default.createDirectory(at: systemRoot, withIntermediateDirectories: true)
let installedKirOS = systemRoot.appendingPathComponent("KirOS.app")
try FileManager.default.copyItem(at: kirosBundle, to: installedKirOS)
let standaloneBundle = activeResolver?.standaloneAppBundle(applicationRoot: systemRoot)
fixtureCheck(standaloneBundle?.standardizedFileURL.path == installedKirOS.standardizedFileURL.path,
             "standalone=\(standaloneBundle?.path ?? "nil") expected=\(installedKirOS.path)")
let kirosInfo = installedKirOS.appendingPathComponent("Contents/Info.plist")
let originalKirosInfo = try Data(contentsOf: kirosInfo)
try Data("tampered KirOS plist".utf8).write(to: kirosInfo)
fixtureCheck(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot) == nil)
try originalKirosInfo.write(to: kirosInfo)
fixtureCheck(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot)?.standardizedFileURL.path == installedKirOS.standardizedFileURL.path)
let valid = try Data(contentsOf: launcher)
var created = 0
var terminal: FamilyTerminal!
let store = KirOSWorkspaceStore(url: home.appendingPathComponent("workspace.json"))
let workspace = KirOSWorkspaceController(store: store) { member, team, _ in
    guard let candidate = resolver.makeTerminal(member: member, team: team, localize: { L($0) }) else { return nil }
    created += 1
    terminal = candidate
    return candidate
}
let content = FamilyContentController(split: split, kirosWorkspace: workspace)
MainActor.assumeIsolated {
    content.header.products.status.releaseLookup = { _ in throw FamilyIconInstaller.Failure.network }
}
let owner = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 780),
                     styleMask: [.titled, .resizable], backing: .buffered, defer: false)
owner.contentViewController = content
owner.setContentSize(NSSize(width: 1440, height: 780))
owner.layoutIfNeeded()
content.view.layoutSubtreeIfNeeded()
let header = content.header
var resultLink: FamilyLinkSnapshot?
header.startLinkPolling { done in
    readFamilyLink(home: home) { result in
        resultLink = result
        done(result)
    }
}
header.startLinkPolling { _ in fixtureFailure("duplicate header polling", line: #line) }
let linkDeadline = Date().addingTimeInterval(5)
while resultLink == nil && Date() < linkDeadline { RunLoop.main.run(until: Date().addingTimeInterval(0.01)) }
let sampleLink = fixtureValue(resultLink)
let service = header.identity.service
fixtureCheck(service.statusDot.color == Palette.risk && service.serverDot.color == Palette.green)
fixtureCheck(service.statusDot.toolTip?.hasSuffix(" · 1") == true && service.serverDot.toolTip?.hasSuffix(" · 2") == true)
fixtureCheck(service.serverDot.toolTip == service.serverDot.accessibilityLabel())
fixtureCheck(service.serverDot.layer?.animation(forKey: "serviceActivity")?.duration ==
             (NSWorkspace.shared.accessibilityDisplayShouldReduceMotion ? nil : 1.6))
let busyEndpoint = FamilyLinkSnapshot.Endpoint(state: "agent_working", version: "2")
func hasColourBeat(_ dot: FamilyServiceControls.StatusIndicator) -> Bool {
    dot.layer?.sublayers?.contains { $0.animation(forKey: "agentColour")?.duration == 3.4 } == true
}
let animated = !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion && !service.serverDot.isHidden
header.setLink(.init(local: sampleLink.server, server: busyEndpoint))
fixtureCheck(!hasColourBeat(service.statusDot) && hasColourBeat(service.serverDot) == animated)
fixtureCheck(service.serverDot.toolTip?.contains(L("status.agentWorking")) == true)
header.setBridgeStatus(.agentWorking)
fixtureCheck(hasColourBeat(service.statusDot) == animated)
header.setBridgeStatus(.maintenance)
fixtureCheck(!hasColourBeat(service.statusDot))
header.setLink(.init(local: sampleLink.server, server: sampleLink.local))
fixtureCheck(service.statusDot.color == Palette.amber && service.serverDot.color == Palette.risk)
fixtureCheck(service.serverDot.layer?.animation(forKey: "serviceActivity") == nil && !hasColourBeat(service.serverDot))
header.setLink(nil)
fixtureCheck(service.statusDot.color == Palette.amber && service.serverDot.color == Palette.muted)
for bar in [header as SurfaceView, content.actionBar, content.statusBar,
            split.leftShowbox.tabs, split.rightShowbox.tabs] {
    fixtureCheck(bar.color == Palette.surface)
}
fixtureCheck(split.splitViewItems[0].behavior == split.splitViewItems[2].behavior)
split.main.showWorkspaceDestination(.overview)
fixtureCheck(split.main.toolsMenu.item(at: 0)?.title == L("workspace.tools"))
split.main.showWorkspaceDestination(.appleApps)
fixtureCheck(split.main.toolsMenu.item(at: 0)?.title == ConsoleDestination.appleApps.label)
split.main.showWorkspaceDestination(nil)
let statusStates: [(FamilyServiceStatus, String)] = [
    (.ready, "status.running"), (.working, "status.working"), (.paused, "status.inactive"),
    (.maintenance, "status.maintenance"), (.failed, "status.failed"),
    (.unknown, "status.unknown"), (.checking, "status.loading"),
]
let icons = header.products.arrangedSubviews.compactMap { $0 as? NSImageView }
fixtureCheck(icons.count == 6 && icons.allSatisfy { $0.action == nil && $0.target == nil && !$0.acceptsFirstResponder })
for (index, icon) in icons.enumerated() {
    let path = URL(fileURLWithPath: "/Applications/" + ProductHeaderView.names[index] + ".app")
    let installed = familyProductBundleInstalled(path, expectedID: fixtureValue(FamilyNativePort.bundles[fixtureValue(icon.identifier).rawValue]))
    fixtureCheck(icon.toolTip?.contains(L(installed ? "family.installed" : "family.notInstalled")) == true)
}
let names = header.navigation.arrangedSubviews.compactMap { $0 as? CompactActionButton }
fixtureCheck(names.map(\.title) == ProductHeaderView.names)
fixtureCheck(names.first?.selectedBorder != nil)
let activeKirOSHeader = FamilyProductNavigation(activeProductID: "kiros")
var routedProducts: [String] = []
var pendingDetails: [String] = []
activeKirOSHeader.onOpen = { routedProducts.append($0) }
activeKirOSHeader.onOpenKirOS = nil
activeKirOSHeader.onDetail = { pendingDetails.append($0) }
fixtureValue(activeKirOSHeader.arrangedSubviews.compactMap { $0 as? NSButton }.last).performClick(nil)
fixtureCheck(routedProducts == ["kiros"] && pendingDetails.isEmpty)
for width: CGFloat in [820, 980, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    owner.layoutIfNeeded()
    content.view.layoutSubtreeIfNeeded()
    let row = header.navigation
    fixtureCheck(abs(header.products.frame.midX - header.bounds.midX) < 0.5)
    fixtureCheck(abs(row.frame.midX - header.bounds.midX) < 0.5)
    fixtureCheck(header.products.frame.minY == row.frame.minY - header.products.frame.maxY)
    fixtureCheck(names.allSatisfy { abs($0.frame.width - names[0].frame.width) <= 1
        && $0.frame.height == FamilyLayout.fieldHeight })
    fixtureCheck(abs(header.identity.frame.minY + header.identity.wordmark.frame.midY - header.products.frame.midY) <= 1)
    fixtureCheck(header.identity.frame.maxY <= row.frame.minY)
    let dot = header.identity.service.statusDot.frame
    fixtureCheck(dot.size == NSSize(width: 14.5, height: 15))
    fixtureCheck(header.identity.service.frame.minY + dot.minY == header.identity.wordmark.frame.minY + 12)
    fixtureCheck(header.identity.service.frame.minX + dot.maxX == header.identity.wordmark.frame.maxX + 21)
    fixtureCheck(service.serverDot.frame.size == dot.size && service.serverDot.frame.midY == dot.midY)
    fixtureCheck(service.serverDot.frame.minX > dot.maxX && !service.macLabel.frame.intersects(service.serverLabel.frame))
    fixtureCheck(service.macLabel.stringValue == workspaceText("Lokal", "Local") && service.serverLabel.stringValue == "Server")
    fixtureCheck(service.macLabel.intrinsicContentSize.width <= service.macLabel.frame.width)
    fixtureCheck(service.serverLabel.intrinsicContentSize.width <= service.serverLabel.frame.width)
    fixtureCheck(header.identity.service.restartButton.frame.minX > service.serverDot.frame.maxX)
    fixtureCheck(header.identity.service.restartButton.frame.midY == dot.midY)
    fixtureCheck(header.identity.service.restartButton.frame.size == NSSize(width: 26, height: 28))
    fixtureCheck(!header.identity.frame.intersects(header.products.frame))
    for language in ["de", "en"] {
        FamilyLocalization.choose(language)
        header.localize()
        for (status, key) in statusStates {
            header.setBridgeStatus(status)
            fixtureCheck(header.identity.service.statusDot.accessibilityLabel() == L("status.local") + " · " + L(key))
            let lamp = header.identity.service.statusDot
            fixtureCheck(lamp.frame == dot)
            let duration = lamp.layer?.animation(forKey: "serviceActivity")?.duration
            let reduced = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
            let expected: TimeInterval? = status == .ready ? 1.6 : (status == .working ? 0.85 : nil)
            fixtureCheck(duration == (reduced || lamp.isHidden ? nil : expected))
        }
    }
    fixtureCheck(FamilyServiceStatus(snapshot: ["bridge": ["dispatcher_active": true], "busy": ["tasks": 1]]) == .working)
    fixtureCheck(FamilyServiceStatus(snapshot: ["bridge": ["dispatcher_active": true], "busy": ["agent_running": 1]]) == .agentWorking)
}
let headerJSON = #"{"bridge":{"dispatcher_active":true},"pending_count":25,"busy":{"tasks":1}}"#
let headerPayload = try JSONSerialization.jsonObject(with: Data(headerJSON.utf8)) as? [String: Any]
fixtureCheck(FamilyServiceStatus(snapshot: headerPayload) == .working)
fixtureCheck(FamilyServiceStatus.pendingCount(headerPayload) == 25)
fixtureCheck(FamilyServiceStatus.pendingCount(["pending": [["id": "legacy"]]]) == 1)
fixtureCheck(FamilyServiceStatus.pendingCount(nil) == nil)
fixtureCheck(FamilyServiceStatus(snapshot: ["bridge": ["error": true]]) == .failed)
fixtureCheck(FamilyServiceStatus(snapshot: ["bridge": ["dispatcher_active": false], "maintenance": true]) == .maintenance)
FamilyLocalization.choose("en")
func descendants(_ view: NSView) -> [NSView] {
    [view] + view.subviews.flatMap(descendants)
}
func checkActionRow(_ controls: NSStackView) {
    owner.layoutIfNeeded()
    content.view.layoutSubtreeIfNeeded()
    let row = content.actionBar
    fixtureCheck(!row.isHidden && row.controls === controls && !controls.isHiddenOrHasHiddenAncestor)
    fixtureCheck(row.frame.minY == header.frame.maxY && row.frame.height == 34)
    fixtureCheck(split.view.frame.minY == row.frame.maxY)
    let footer = content.statusBar
    fixtureCheck(footer.frame.minY == split.view.frame.maxY && footer.frame.maxY == content.view.bounds.maxY)
    fixtureCheck(footer.frame.width == row.frame.width && footer.frame.height == 26)
    fixtureCheck(footer.activity.frame.midX == footer.bounds.midX)
    fixtureCheck(!footer.activity.frame.intersects(footer.context.frame) && !footer.activity.frame.intersects(footer.sync.frame))
    fixtureCheck(controls.frame.width > 0 && controls.frame.width <= row.bounds.width)
    fixtureCheck(abs(controls.convert(controls.bounds, to: content.view).midX - content.view.bounds.midX) <= 0.5)
}
func captureActionRow(_ name: String) throws {
    let bar = content.actionBar
    let bitmap = fixtureValue(bar.bitmapImageRepForCachingDisplay(in: bar.bounds))
    bar.cacheDisplay(in: bar.bounds, to: bitmap)
    try fixtureValue(bitmap.representation(using: .png, properties: [:])).write(to: home.appendingPathComponent(name + ".png"))
}
let bridgeActions = split.main.windowActions
let pageTabs = fixtureValue(bridgeActions.arrangedSubviews.compactMap { $0 as? NSSegmentedControl }.first)
for width in [820, 1025, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    checkActionRow(bridgeActions)
}
let footer = content.statusBar
fixtureCheck(footer.sync.stringValue.isEmpty)
let syncStamp = Date(timeIntervalSince1970: 1800000000)
header.products.onSync?("ThreadDesk", syncStamp)
header.products.onSync?("TollGate", syncStamp.addingTimeInterval(-2))
fixtureCheck(footer.sync.stringValue.contains("ThreadDesk"))
header.products.onSync?("TollGate", syncStamp.addingTimeInterval(2))
fixtureCheck(footer.sync.stringValue.contains("TollGate"))
let mainFrame = fixtureValue(descendants(split.main.view).compactMap { $0 as? FamilyMainFrame }.first)
let notice = fixtureValue(descendants(mainFrame).compactMap { $0 as? FamilyMainNotice }.first)
let retry = fixtureValue(notice.subviews.compactMap { $0 as? NSButton }.first)
var retryCount = 0
split.main.onConsoleRetry = { retryCount += 1 }
for language in ["de", "en"] {
    FamilyLocalization.choose(language)
    split.main.localize()
    for state in [ConsolePageState.loading, .unavailable, .destinationUnavailable, .ready] {
        split.main.setConsoleState(state)
        checkActionRow(bridgeActions)
        fixtureCheck(mainFrame.bounds.size == split.main.view.bounds.size)
        fixtureCheck(notice.isHidden == (state == .ready))
        fixtureCheck(footer.context.stringValue.contains("127.0.0.1:8766"))
        if state == .ready {
            split.main.apply(OverviewState(bridge: .working))
            fixtureCheck(footer.activity.stringValue == L("status.working"))
            continue
        }
        fixtureCheck(footer.activity.stringValue == notice.label.stringValue)
        fixtureCheck(notice.frame == mainFrame.bounds)
        fixtureCheck(abs(notice.label.frame.midX - notice.bounds.midX) <= 1)
        fixtureCheck(!notice.label.stringValue.isEmpty && notice.label.frame.height > 0)
        fixtureCheck(retry.isHidden == (state == .loading))
        if !retry.isHidden {
            fixtureCheck(notice.label.frame.maxY < retry.frame.minY && notice.bounds.contains(retry.frame))
            retry.performClick(nil)
        }
    }
}
fixtureCheck(retryCount == 4)
split.main.onConsoleRetry = nil
for page in [CenterViewController.Page.status, .inbox, .workspace] {
    pageTabs.selectedSegment = page.rawValue
    NSApp.sendAction(pageTabs.action!, to: pageTabs.target, from: pageTabs)
    fixtureCheck(split.main.page == page)
    checkActionRow(bridgeActions)
    try captureActionRow("Bridge-\(page.rawValue)")
}
split.toggleSidebar()
checkActionRow(bridgeActions)
split.toggleSidebar()
split.toggleInspector()
checkActionRow(bridgeActions)
split.toggleInspector()
let suite = "de.netzwerkpunkt.family-collections-test." + UUID().uuidString
let preferences = fixtureValue(UserDefaults(suiteName: suite))
defer { preferences.removePersistentDomain(forName: suite) }
let productView = NSView()
var picked: [FamilyCollection] = []
var originalsOpened = 0
let startSize = owner.frame.size
func showCollections(_ product: FamilyWorkArea) -> FamilyCollectionBar {
    content.showWorkspace(product, content: productView, preferences: preferences,
                          select: { picked.append($0) }, openOriginal: { originalsOpened += 1 })
    content.view.layoutSubtreeIfNeeded()
    fixtureCheck(productView.frame.maxY == footer.frame.minY && footer.context.stringValue == product.title)
    fixtureCheck(footer.activity.stringValue.isEmpty)
    return fixtureValue(descendants(content.view).compactMap { $0 as? FamilyCollectionBar }.first)
}
// A saved K3 selection must not restore the retired panel or touch its data.
let oldSelection = ["active": "K3"]
preferences.set(oldSelection, forKey: "family.collections.threaddesk")
var externalRequests: [String] = []
content.onOpenStandalone = { externalRequests.append($0) }
content.showWorkspace(.threaddesk, content: productView, preferences: preferences,
                      select: { picked.append($0) }, openOriginal: { originalsOpened += 1 })
names[1].performClick(nil)
fixtureCheck(icons[1].accessibilityPerformPress())
fixtureCheck(externalRequests == ["threaddesk", "threaddesk", "threaddesk"])
fixtureCheck(productView.superview == nil && picked.isEmpty && originalsOpened == 0)
fixtureCheck(preferences.dictionary(forKey: "family.collections.threaddesk") as? [String:String] == oldSelection)
fixtureCheck(names[0].selectedBorder != nil && names[1].selectedBorder == nil)
content.onOpenStandalone = nil
let collectionTabs = showCollections(.vault)
fixtureCheck(content.actionBar.isHidden && collectionTabs.frame.minY == header.frame.maxY)
let collectionSegments = fixtureValue(descendants(collectionTabs).compactMap { $0 as? NSSegmentedControl }.first)
fixtureCheck(collectionTabs.collections == FamilyCollection.allCases && picked == [.k1])
fixtureCheck(collectionSegments.selectedSegmentBezelColor != nil && names[2].selectedBorder != nil)
collectionSegments.selectedSegment = 2
NSApp.sendAction(collectionSegments.action!, to: collectionSegments.target, from: collectionSegments)
fixtureCheck(collectionTabs.selected == .k3 && picked == [.k1, .k3])
let tabChooser = fixtureValue(descendants(collectionTabs).compactMap { $0 as? NSPopUpButton }.first)
let hideSecond = fixtureValue(tabChooser.item(withTitle: "K2"))
NSApp.sendAction(hideSecond.action!, to: hideSecond.target, from: hideSecond)
fixtureCheck(collectionTabs.collections == [.k1, .k3] && picked == [.k1, .k3])
let original = fixtureValue(descendants(collectionTabs).compactMap { $0 as? NSButton }.first { $0.title == "Open original" })
fixtureCheck(original.accessibilityLabel() == "Open original · 4AllPass")
let wideFrame = owner.frame
owner.setContentSize(NSSize(width: 820, height: 610))
owner.layoutIfNeeded()
content.view.layoutSubtreeIfNeeded()
fixtureCheck(original.frame.maxX <= collectionTabs.bounds.maxX)
fixtureCheck(original.intrinsicContentSize.width <= original.frame.width)
FamilyLocalization.choose("de")
collectionTabs.localize()
fixtureCheck(original.title == "Original öffnen" && original.accessibilityLabel() == original.title + " · 4AllPass")
fixtureCheck(original.intrinsicContentSize.width <= original.frame.width)
FamilyLocalization.choose("en")
collectionTabs.localize()
owner.setFrame(wideFrame, display: false)
owner.layoutIfNeeded()
content.view.layoutSubtreeIfNeeded()
original.performClick(nil)
fixtureCheck(originalsOpened == 1)
for product in [FamilyWorkArea.tollgate, .authority] {
    fixtureCheck(showCollections(product).collections == FamilyCollection.allCases)
    fixtureCheck(picked.last == .k1)
}
let restoredCollection = showCollections(.vault)
fixtureCheck(restoredCollection.collections == [.k1, .k3] && restoredCollection.selected == .k3)
fixtureValue(names.first).performClick(nil)
fixtureCheck(productView.superview == nil && owner.frame.size == startSize)
fixtureCheck(!header.navigation.isHiddenOrHasHiddenAncestor && names[0].selectedBorder != nil)

let sizing = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration),
                                 preferences: preferences)
sizing.view.frame = NSRect(x: 0, y: 0, width: 1440, height: 600)
sizing.fitColumns(to: 1440)
sizing.toggleSidebar()
fixtureCheck(!sizing.sidebarVisible && sizing.inspectorVisible)
sizing.useKirOSPanels(true)
fixtureCheck(sizing.sidebarVisible && sizing.inspectorVisible)
sizing.toggleInspector()
fixtureCheck(sizing.sidebarVisible && !sizing.inspectorVisible)
sizing.useKirOSPanels(false)
fixtureCheck(!sizing.sidebarVisible && sizing.inspectorVisible)
let relaunched = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration),
                                     preferences: preferences)
relaunched.view.frame = sizing.view.frame
relaunched.fitColumns(to: 1440)
fixtureCheck(!relaunched.sidebarVisible && relaunched.inspectorVisible)
relaunched.useKirOSPanels(true)
fixtureCheck(relaunched.sidebarVisible && !relaunched.inspectorVisible)

relaunched.resetPanelLayout()
fixtureCheck(relaunched.sidebarVisible && relaunched.inspectorVisible)
fixtureCheck(preferences.object(forKey: "kiros_right_collapsed") == nil)
fixtureCheck(preferences.bool(forKey: "family_left_collapsed"))

let fixtureDirectory = home.resolvingSymlinksInPath()
func folderReceipt(_ path: String, contract: String = "directory-architecture-v1") -> Data {
    try! JSONSerialization.data(withJSONObject: ["contract": contract, "data": path])
}
fixtureCheck(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.path)) == fixtureDirectory)
fixtureCheck(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.path, contract: "unknown")) == nil)
fixtureCheck(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.appendingPathComponent("missing").path)) == nil)
fixtureCheck(DesktopDataFolder.resolve(folderReceipt("/")) == nil)

let foldersHome = fixtureDirectory.appendingPathComponent("folder-lookup", isDirectory: true)
let legacyDataRoot = foldersHome.appendingPathComponent(".local/share/kirabridge", isDirectory: true)
let runtimeDirectory = foldersHome.appendingPathComponent("KiraBridge/LocalData/runtime", isDirectory: true)
let backupDirectory = runtimeDirectory.appendingPathComponent("backups", isDirectory: true)
try FileManager.default.createDirectory(at: legacyDataRoot.deletingLastPathComponent(), withIntermediateDirectories: true)
try FileManager.default.createDirectory(at: backupDirectory, withIntermediateDirectories: true)
try FileManager.default.createSymbolicLink(at: legacyDataRoot, withDestinationURL: runtimeDirectory)
let migratedFolders = try JSONSerialization.data(withJSONObject: [
    "contract": "directory-architecture-v1", "data": legacyDataRoot.path,
    "work": fixtureDirectory.path, "backups": legacyDataRoot.appendingPathComponent("backups").path
])
fixtureCheck(DesktopDataFolder.resolve(migratedFolders, kind: .work, home: foldersHome)?.path == fixtureDirectory.path)
fixtureCheck(DesktopDataFolder.resolve(migratedFolders, kind: .data, home: foldersHome)?.path == runtimeDirectory.path)
fixtureCheck(DesktopDataFolder.resolve(migratedFolders, kind: .backups, home: foldersHome)?.path == backupDirectory.path)
fixtureCheck(DesktopDataFolder.resolve(migratedFolders, home: fixtureDirectory) == nil)
fixtureCheck(DesktopDataFolder.resolve(folderReceipt(legacyDataRoot.path + "/../kirabridge"), home: foldersHome) == nil)
try FileManager.default.removeItem(at: foldersHome)

split.onPanelsChanged = { [weak content] in content?.updateKirOSTeamMenu() }
split.localize()
// The Showbox introduction is selected by default. Choose the agent tab
// before exercising the visible sidebar and its team controls.
split.leftShowbox.select(showbox: false)
split.sidebar.setAgents(.available(AgentInfo.sample))
content.updateKirOSContext()
fixtureCheck(split.leftShowbox.tabs.regular.title == "Agents")
fixtureCheck(split.rightShowbox.tabs.regular.title == "Details")
fixtureCheck(!split.leftShowbox.showboxSelected && split.rightShowbox.showboxSelected)
let teamSelector = fixtureValue(descendants(split.sidebar.view).compactMap { $0 as? NSPopUpButton }.first)
fixtureCheck(teamSelector.titleOfSelectedItem == "All agents")
fixtureCheck(descendants(split.sidebar.view).contains { ($0 as? NSTextField)?.stringValue == "Codex" && !$0.isHiddenOrHasHiddenAncestor })
fixtureCheck(!descendants(content.header).contains { $0 is NSSegmentedControl })
let sidebarButtons = (descendants(split.sidebar.view) + descendants(split.inspector.view)).compactMap { $0 as? NSButton }
fixtureCheck(!sidebarButtons.contains { ["Settings", "Permissions", "Permissions and approvals"].contains($0.title) })
let settings = FamilySettingsController(theme: "dark")
settings.onLanguage = { FamilyLocalization.choose($0) }
var folderOpen: ((Bool) -> Void)?
settings.onOpenDataFolder = { folderOpen = $0 }
var panelResets = 0
settings.onResetPanels = { panelResets += 1 }
var themeChoice: String?
settings.onTheme = { themeChoice = $0 }
let controls = descendants(settings.view).compactMap { $0 as? NSPopUpButton }
let language = fixtureValue(controls.first { $0.accessibilityLabel() == "Language" })
let appearance = fixtureValue(controls.first { $0.accessibilityLabel() == "Color scheme" })
fixtureCheck(language.titleOfSelectedItem == "English" && appearance.titleOfSelectedItem == "Dark")
language.selectItem(withTitle: "Deutsch")
NSApp.sendAction(language.action!, to: language.target, from: language)
fixtureCheck(language.accessibilityLabel() == "Sprache" && appearance.titleOfSelectedItem == "Dunkel")
appearance.selectItem(withTitle: "Hell")
NSApp.sendAction(appearance.action!, to: appearance.target, from: appearance)
fixtureCheck(themeChoice == "light")
let settingsButtons = descendants(settings.view).compactMap { $0 as? NSButton }
let folderButton = fixtureValue(settingsButtons.first { $0.title == "KiraBridge-Datenordner öffnen" })
let resetButton = fixtureValue(settingsButtons.first { $0.title == "Seitenleisten zurücksetzen" })
NSApp.sendAction(folderButton.action!, to: folderButton.target, from: folderButton)
fixtureCheck(folderOpen != nil && !folderButton.isEnabled)
folderOpen?(false)
fixtureCheck(folderButton.isEnabled)
fixtureCheck(descendants(settings.view).compactMap { $0 as? NSTextField }.contains {
    $0.stringValue == "Datenordner konnte nicht geöffnet werden." && !$0.isHiddenOrHasHiddenAncestor
})
NSApp.sendAction(resetButton.action!, to: resetButton.target, from: resetButton)
fixtureCheck(panelResets == 1)
FamilyLocalization.choose("en")
let member = KirOSMember(cli: .kiros, model: "fixture-model")
let team = KirOSTeam(name: "Fixture", members: [member])
fixtureValue(names.last).performClick(nil)
fixtureCheck(created == 0 && split.main.terminalVisible)
fixtureCheck(names.last?.selectedBorder != nil)
checkActionRow(workspace.launchTools)
fixtureCheck(workspace.saveTeam(team, expectedOriginal: nil))
for width in [820, 1025, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    checkActionRow(workspace.launchTools)
}
fixtureCheck(split.leftShowbox.tabs.regular.title == "Teams")
fixtureCheck(split.rightShowbox.tabs.regular.title == "Team details")
split.rightShowbox.tabs.regular.performClick(nil)
fixtureCheck(split.leftShowbox.showboxSelected && !split.rightShowbox.showboxSelected)
checkActionRow(workspace.launchTools)
let terminalFrame = fixtureValue(workspace.view as? FamilyMainFrame)
let terminalStack = fixtureValue(terminalFrame.subviews.compactMap { $0 as? NSStackView }.first)
fixtureCheck(terminalStack.frame == terminalFrame.bounds.insetBy(dx: 16, dy: 12))
let emptyNotice = fixtureValue(descendants(terminalFrame).compactMap { $0 as? FamilyMainNotice }.first)
fixtureCheck(!emptyNotice.isHiddenOrHasHiddenAncestor && emptyNotice.bounds.width > 0)
fixtureCheck(abs(emptyNotice.label.frame.midX - emptyNotice.bounds.midX) <= 1)
fixtureCheck(emptyNotice.subviews.contains { ($0 as? NSButton)?.title == "Edit team" })
fixtureCheck(footer.context.stringValue == "KirOS · Fixture")
fixtureCheck(footer.sync.stringValue.contains("TollGate"))
try captureActionRow("KirOS")
fixtureCheck(descendants(content.actionBar).contains { $0.accessibilityLabel() == "Choose team" })
fixtureCheck(descendants(content.actionBar).contains { $0.accessibilityLabel() == "New session" })
if layoutOnly {
    fixtureCheck(!owner.isVisible && created == 0)
    fixtureCheck(footer.activity.stringValue == KirOSProfileProcess.summary([]))
    let bitmap = fixtureValue(footer.bitmapImageRepForCachingDisplay(in: footer.bounds))
    footer.cacheDisplay(in: footer.bounds, to: bitmap)
    try fixtureValue(bitmap.representation(using: .png, properties: [:])).write(to: home.appendingPathComponent("footer.png"))
    fixtureValue(names.first).performClick(nil)
    checkActionRow(bridgeActions)
    fixtureCheck(!split.main.terminalVisible && footer.context.stringValue.contains("127.0.0.1:8766"))
    fixtureCheck(!NSApp.windows.contains(where: { $0.isVisible }) && created == 0)
    preferences.removePersistentDomain(forName: suite)
    print("Family layout passed without window activation or terminal launch")
    exit(0)
}
try FileManager.default.removeItem(at: launcher)
let pane = fixtureValue(workspace.addPane(for: member.id))
fixtureCheck(created == 0)
try Data("#!/bin/sh\nprintf 'foreign launcher\\n'\n".utf8).write(to: launcher)
fixtureCheck(chmod(launcher.path, 0o700) == 0)
workspace.startPane(pane)
fixtureCheck(created == 0)
try valid.write(to: launcher)
let receiptURL = URL(fileURLWithPath: args[6])
let receiptData = try Data(contentsOf: receiptURL)
var legacy = fixtureValue(try JSONSerialization.jsonObject(with: receiptData) as? [String: Any])
legacy.removeValue(forKey: "kiros_launcher_sha256")
try JSONSerialization.data(withJSONObject: legacy).write(to: receiptURL)
workspace.startPane(pane)
fixtureCheck(created == 0)
try receiptData.write(to: receiptURL)
// A real launch now requires a visible, key terminal in the active app.
owner.title = "KirOS · lokaler Terminaltest"
owner.center()
owner.makeKeyAndOrderFront(nil)
NSApp.activate(ignoringOtherApps: true)
let deadline = Date().addingTimeInterval(5)
while !(NSApp.isActive && owner.isKeyWindow && owner.isVisible) && Date() < deadline {
    // Activation and key-window changes arrive as AppKit events.
    if let event = NSApp.nextEvent(matching: .any, until: Date().addingTimeInterval(0.02),
                                    inMode: .default, dequeue: true) {
        NSApp.sendEvent(event)
    }
}
guard NSApp.isActive, owner.isKeyWindow, owner.isVisible, owner.isOnActiveSpace else {
    FileHandle.standardError.write(Data("Fixture window active=\(NSApp.isActive) key=\(owner.isKeyWindow) visible=\(owner.isVisible) space=\(owner.isOnActiveSpace)".utf8))
    exit(1)
}
workspace.startPane(pane)
fixtureCheck(created == 1)
content.view.layoutSubtreeIfNeeded()

func awaitText(_ pattern: String) -> String {
    let end = Date().addingTimeInterval(10)
    var last = ""
    repeat {
        var result: String?
        terminal.view.evaluateJavaScript("typeof terminal === 'undefined' ? '' : Array.from({length: terminal.buffer.active.length}, (_, i) => terminal.buffer.active.getLine(i)?.translateToString(true) ?? '').join('\\n')") { value, _ in
            result = value as? String ?? ""
        }
        while result == nil && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        last = result ?? ""
        if last.contains(pattern) { return last }
        RunLoop.main.run(until: Date().addingTimeInterval(0.02))
    } while Date() < end
    terminal.close()
    RunLoop.main.run(until: Date().addingTimeInterval(0.35))
    FileHandle.standardError.write(Data(("Missing " + pattern + " from xterm buffer: " + last).utf8))
    exit(1)
}
let originalText = awaitText("own-pty Grüße:")
let originalPID = fixtureValue(originalText.components(separatedBy: .newlines)
    .first { $0.hasPrefix("own-pty Grüße:") }?.split(separator: " ").last)
terminal.view.evaluateJavaScript("terminal.paste('hello-');")
_ = awaitText("hello-")
let handle = fixtureValue(terminal)
let sessionID = handle.sessionID
fixtureCheck(handle.bridgeSessionID == "kiros#42")
fixtureCheck(String(fixtureValue(handle.processID)) == originalPID)
// The synthetic launcher does not confirm process birth with a bridge.
fixtureCheck(!handle.processConfirmed)
fixtureCheck(footer.activity.stringValue == "KirOS · Process unverified")
fixtureValue(names.first).performClick(nil)
fixtureCheck(!split.main.terminalVisible)
checkActionRow(bridgeActions)
fixtureCheck(!split.leftShowbox.showboxSelected && split.rightShowbox.showboxSelected)
fixtureCheck(teamSelector.titleOfSelectedItem == "Fixture")
fixtureCheck(!descendants(content.header).contains { ($0 as? NSTextField)?.stringValue == "Team · Fixture" && !$0.isHidden })
teamSelector.selectItem(withTitle: "All agents")
NSApp.sendAction(teamSelector.action!, to: teamSelector.target, from: teamSelector)
fixtureCheck(workspace.selectedTeam == nil && !split.main.terminalVisible && created == 1)
teamSelector.selectItem(withTitle: "Fixture")
NSApp.sendAction(teamSelector.action!, to: teamSelector.target, from: teamSelector)
fixtureCheck(workspace.selectedTeam?.id == team.id && !split.main.terminalVisible && created == 1)
let profile = fixtureValue(descendants(split.sidebar.view).compactMap { $0 as? AgentRowView }.first {
    !$0.isHiddenOrHasHiddenAncestor && $0.accessibilityLabel() == "KirOS, KirOS · fixture-model · Worker"
})
fixtureCheck(profile.accessibilityPerformPress())
checkActionRow(workspace.launchTools)
let pickers = descendants(content.view).compactMap { $0 as? NSButton }.filter {
    $0.accessibilityLabel() == "Choose team" && !$0.isHiddenOrHasHiddenAncestor
}
fixtureCheck(pickers.count == 1 && pickers[0].isDescendant(of: content.actionBar))
let back = fixtureValue(descendants(workspace.view).compactMap { $0 as? NSButton }.first {
    $0.title == "Back to terminals" && !$0.isHiddenOrHasHiddenAncestor
})
back.performClick(nil)
fixtureCheck(terminal === handle && created == 1 && split.main.terminalVisible)
fixtureCheck(!descendants(content.header).contains { ($0 as? NSTextField)?.stringValue == "Team · Fixture" && !$0.isHidden })
fixtureCheck(handle.sessionID == sessionID && handle.bridgeSessionID == "kiros#42")
fixtureCheck(awaitText("own-pty Grüße:").contains("own-pty Grüße: " + originalPID))
terminal.view.evaluateJavaScript("terminal.paste('fixture\\n');")
_ = awaitText("echoed: hello-fixture")
terminal.view.evaluateJavaScript("terminal.paste('fail\\n');")
_ = awaitText(L("family.kirosExecFailed"))
fixtureCheck(terminal.exitMessage == "family.kirosExecFailed")
fixtureValue(names.first).performClick(nil)
fixtureValue(names.last).performClick(nil)
fixtureCheck(terminal === handle && created == 1 && split.main.terminalVisible)
_ = awaitText("echoed: hello-fixture")
var closure: Int32?
handle.close { closure = $0 }
let cleanupDeadline = Date().addingTimeInterval(10)
while closure == nil && Date() < cleanupDeadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.02))
}
fixtureCheck(closure == 0 && handle.processID == nil)
fixtureValue(names.last).performClick(nil)
fixtureCheck(created == 1)
workspace.startPane(pane)
fixtureCheck(created == 2 && terminal !== handle && terminal.sessionID != sessionID)
_ = awaitText("own-pty Grüße:")
terminal.view.evaluateJavaScript("terminal.paste('quit\\n');")
_ = awaitText(L("family.kirosEnded"))
var finalClosure: Int32?
terminal.close { finalClosure = $0 }
let finalDeadline = Date().addingTimeInterval(10)
while finalClosure == nil && Date() < finalDeadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.02))
}
fixtureCheck(finalClosure == 0 && terminal.exitMessage == "family.kirosEnded" && created == 2)
owner.orderOut(nil)
fixtureCheck(NSApplication.shared.windows.allSatisfy { !$0.isVisible })
print("Family header fixture retained genuine terminal renderer and PTY, test window closed")
