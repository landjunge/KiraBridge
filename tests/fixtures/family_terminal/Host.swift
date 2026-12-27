let inheritedColors = ["NO_COLOR": "1", "COLORTERM": "", "TERM": "dumb"]
for cli in KirOSCLI.allCases {
    var expected = inheritedColors
    if cli == .claude || cli == .codex { expected.removeValue(forKey: "NO_COLOR") }
    precondition(FamilyInstalledKirOS.interactiveEnvironment(inheritedColors, cli: cli) == expected)
    for preference in [["NO_COLOR": "1"], ["NO_COLOR": "true", "COLORTERM": ""],
                       ["NO_COLOR": "1", "COLORTERM": "truecolor"]] {
        precondition(FamilyInstalledKirOS.interactiveEnvironment(preference, cli: cli) == preference)
    }
}
NSApplication.shared.setActivationPolicy(.regular)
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
precondition(activeResolver?.resolve() != nil && activeResolver?.resolve() == resolver.resolve())
let release = URL(fileURLWithPath: args[6]).deletingLastPathComponent()
let kirosBundle = release.appendingPathComponent("native/KirOS.app")
let systemRoot = home.appendingPathComponent("SyntheticSystemApplications")
precondition(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot) == nil,
             "A missing installed app must not launch the private release payload")
try FileManager.default.createDirectory(at: systemRoot, withIntermediateDirectories: true)
let installedKirOS = systemRoot.appendingPathComponent("KirOS.app")
try FileManager.default.copyItem(at: kirosBundle, to: installedKirOS)
let standaloneBundle = activeResolver?.standaloneAppBundle(applicationRoot: systemRoot)
precondition(standaloneBundle?.standardizedFileURL.path == installedKirOS.standardizedFileURL.path,
             "standalone=\(standaloneBundle?.path ?? "nil") expected=\(installedKirOS.path)")
let kirosInfo = installedKirOS.appendingPathComponent("Contents/Info.plist")
let originalKirosInfo = try Data(contentsOf: kirosInfo)
try Data("tampered KirOS plist".utf8).write(to: kirosInfo)
precondition(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot) == nil)
try originalKirosInfo.write(to: kirosInfo)
precondition(activeResolver?.standaloneAppBundle(applicationRoot: systemRoot)?.standardizedFileURL.path == installedKirOS.standardizedFileURL.path)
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
let statusStates: [(FamilyServiceStatus, String)] = [
    (.ready, "status.running"), (.working, "status.working"), (.paused, "status.inactive"),
    (.maintenance, "status.maintenance"), (.failed, "status.failed"),
    (.unknown, "status.unknown"), (.checking, "status.loading"),
]
let icons = header.products.arrangedSubviews.compactMap { $0 as? NSImageView }
precondition(icons.count == 6 && icons.allSatisfy { $0.action == nil && $0.target == nil && !$0.acceptsFirstResponder })
for (index, icon) in icons.enumerated() {
    let path = URL(fileURLWithPath: "/Applications/" + ProductHeaderView.names[index] + ".app")
    let installed = familyProductBundleInstalled(path, expectedID: FamilyNativePort.bundles[icon.identifier!.rawValue]!)
    precondition(icon.toolTip?.contains(L(installed ? "family.installed" : "family.notInstalled")) == true)
}
let names = header.navigation.arrangedSubviews.compactMap { $0 as? CompactActionButton }
precondition(names.map(\.title) == ProductHeaderView.names)
precondition(names.first?.selectedBorder != nil)
let activeKirOSHeader = FamilyProductNavigation(activeProductID: "kiros")
var routedProducts: [String] = []
var pendingDetails: [String] = []
activeKirOSHeader.onOpen = { routedProducts.append($0) }
activeKirOSHeader.onOpenKirOS = nil
activeKirOSHeader.onDetail = { pendingDetails.append($0) }
activeKirOSHeader.arrangedSubviews.compactMap { $0 as? NSButton }.last!.performClick(nil)
precondition(routedProducts == ["kiros"] && pendingDetails.isEmpty)
for width: CGFloat in [820, 980, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    owner.layoutIfNeeded()
    content.view.layoutSubtreeIfNeeded()
    let row = header.navigation
    precondition(abs(header.products.frame.midX - header.bounds.midX) < 0.5)
    precondition(abs(row.frame.midX - header.bounds.midX) < 0.5)
    precondition(header.products.frame.minY == row.frame.minY - header.products.frame.maxY)
    precondition(names.allSatisfy { abs($0.frame.width - names[0].frame.width) <= 1
        && $0.frame.height == FamilyLayout.fieldHeight })
    precondition(abs(header.identity.frame.minY + header.identity.wordmark.frame.midY - header.products.frame.midY) <= 1)
    precondition(header.identity.frame.maxY <= row.frame.minY)
    let dot = header.identity.service.statusDot.frame
    precondition(dot.size == NSSize(width: 14.5, height: 15))
    precondition(header.identity.service.frame.minY + dot.minY == header.identity.wordmark.frame.minY + 12)
    precondition(header.identity.service.frame.minX + dot.maxX == header.identity.wordmark.frame.maxX + 21)
    precondition(header.identity.service.restartButton.frame.minX > dot.maxX)
    precondition(header.identity.service.restartButton.frame.midY == dot.midY)
    precondition(header.identity.service.restartButton.frame.size == NSSize(width: 26, height: 28))
    precondition(!header.identity.frame.intersects(header.products.frame))
    for language in ["de", "en"] {
        FamilyLocalization.choose(language)
        header.localize()
        for (status, key) in statusStates {
            header.setBridgeStatus(status)
            precondition(header.identity.service.statusDot.accessibilityLabel() == L(key))
            precondition(header.identity.service.statusDot.frame == dot)
        }
    }
    precondition(FamilyServiceStatus(snapshot: ["bridge": ["dispatcher_active": true], "busy": ["tasks": 1]]) == .working)
}
let headerJSON = #"{"bridge":{"dispatcher_active":true},"pending_count":25,"busy":{"tasks":1}}"#
let headerPayload = try JSONSerialization.jsonObject(with: Data(headerJSON.utf8)) as? [String: Any]
precondition(FamilyServiceStatus(snapshot: headerPayload) == .working)
precondition(FamilyServiceStatus.pendingCount(headerPayload) == 25)
precondition(FamilyServiceStatus.pendingCount(["pending": [["id": "legacy"]]]) == 1)
precondition(FamilyServiceStatus.pendingCount(nil) == nil)
precondition(FamilyServiceStatus(snapshot: ["bridge": ["error": true]]) == .failed)
precondition(FamilyServiceStatus(snapshot: ["bridge": ["dispatcher_active": false], "maintenance": true]) == .maintenance)
FamilyLocalization.choose("en")
func descendants(_ view: NSView) -> [NSView] {
    [view] + view.subviews.flatMap(descendants)
}
func checkActionRow(_ controls: NSStackView) {
    owner.layoutIfNeeded()
    content.view.layoutSubtreeIfNeeded()
    let row = content.actionBar
    precondition(!row.isHidden && row.controls === controls && !controls.isHiddenOrHasHiddenAncestor)
    precondition(row.frame.minY == header.frame.maxY && row.frame.height == 34)
    precondition(split.view.frame.minY == row.frame.maxY)
    precondition(controls.frame.width > 0 && controls.frame.width <= row.bounds.width)
    precondition(abs(controls.convert(controls.bounds, to: content.view).midX - content.view.bounds.midX) <= 0.5)
}
func captureActionRow(_ name: String) throws {
    let bar = content.actionBar
    let bitmap = bar.bitmapImageRepForCachingDisplay(in: bar.bounds)!
    bar.cacheDisplay(in: bar.bounds, to: bitmap)
    try bitmap.representation(using: .png, properties: [:])!.write(to: home.appendingPathComponent(name + ".png"))
}
let bridgeActions = split.main.windowActions
let pageTabs = bridgeActions.arrangedSubviews.compactMap { $0 as? NSSegmentedControl }.first!
for width in [820, 1025, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    checkActionRow(bridgeActions)
}
let mainFrame = descendants(split.main.view).compactMap { $0 as? FamilyMainFrame }.first!
let notice = descendants(mainFrame).compactMap { $0 as? FamilyMainNotice }.first!
let retry = notice.subviews.compactMap { $0 as? NSButton }.first!
var retryCount = 0
split.main.onConsoleRetry = { retryCount += 1 }
for language in ["de", "en"] {
    FamilyLocalization.choose(language)
    split.main.localize()
    for state in [ConsolePageState.loading, .unavailable, .destinationUnavailable, .ready] {
        split.main.setConsoleState(state)
        checkActionRow(bridgeActions)
        precondition(mainFrame.bounds.size == split.main.view.bounds.size)
        precondition(notice.isHidden == (state == .ready))
        if state == .ready { continue }
        precondition(notice.frame == mainFrame.bounds)
        precondition(abs(notice.label.frame.midX - notice.bounds.midX) <= 1)
        precondition(!notice.label.stringValue.isEmpty && notice.label.frame.height > 0)
        precondition(retry.isHidden == (state == .loading))
        if !retry.isHidden {
            precondition(notice.label.frame.maxY < retry.frame.minY && notice.bounds.contains(retry.frame))
            retry.performClick(nil)
        }
    }
}
precondition(retryCount == 4)
split.main.onConsoleRetry = nil
for page in [CenterViewController.Page.status, .inbox, .workspace] {
    pageTabs.selectedSegment = page.rawValue
    NSApp.sendAction(pageTabs.action!, to: pageTabs.target, from: pageTabs)
    precondition(split.main.page == page)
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
let preferences = UserDefaults(suiteName: suite)!
defer { preferences.removePersistentDomain(forName: suite) }
let productView = NSView()
var picked: [FamilyCollection] = []
var originalsOpened = 0
let startSize = owner.frame.size
func showCollections(_ product: FamilyWorkArea) -> FamilyCollectionBar {
    content.showWorkspace(product, content: productView, preferences: preferences,
                          select: { picked.append($0) }, openOriginal: { originalsOpened += 1 })
    content.view.layoutSubtreeIfNeeded()
    return descendants(content.view).compactMap { $0 as? FamilyCollectionBar }.first!
}
let tdTabs = showCollections(.threaddesk)
precondition(content.actionBar.isHidden && tdTabs.frame.minY == header.frame.maxY)
let tdSegments = descendants(tdTabs).compactMap { $0 as? NSSegmentedControl }.first!
precondition(tdTabs.collections == FamilyCollection.allCases && picked == [.k1])
precondition(tdSegments.selectedSegmentBezelColor != nil && names[1].selectedBorder != nil)
tdSegments.selectedSegment = 2
NSApp.sendAction(tdSegments.action!, to: tdSegments.target, from: tdSegments)
precondition(tdTabs.selected == .k3 && picked == [.k1, .k3])
let tabChooser = descendants(tdTabs).compactMap { $0 as? NSPopUpButton }.first!
let hideSecond = tabChooser.item(withTitle: "K2")!
NSApp.sendAction(hideSecond.action!, to: hideSecond.target, from: hideSecond)
precondition(tdTabs.collections == [.k1, .k3] && picked == [.k1, .k3])
let original = descendants(tdTabs).compactMap { $0 as? NSButton }.first { $0.title == "Open ThreadDesk" }!
precondition(original.accessibilityLabel() == "Open ThreadDesk")
let wideFrame = owner.frame
owner.setContentSize(NSSize(width: 820, height: 610))
owner.layoutIfNeeded()
content.view.layoutSubtreeIfNeeded()
precondition(original.frame.maxX <= tdTabs.bounds.maxX)
precondition(original.intrinsicContentSize.width <= original.frame.width)
FamilyLocalization.choose("de")
tdTabs.localize()
precondition(original.title == "ThreadDesk öffnen" && original.accessibilityLabel() == original.title)
precondition(original.intrinsicContentSize.width <= original.frame.width)
FamilyLocalization.choose("en")
tdTabs.localize()
owner.setFrame(wideFrame, display: false)
owner.layoutIfNeeded()
content.view.layoutSubtreeIfNeeded()
original.performClick(nil)
precondition(originalsOpened == 1)
for product in [FamilyWorkArea.vault, .tollgate, .authority] {
    precondition(showCollections(product).collections == FamilyCollection.allCases)
    precondition(picked.last == .k1)
}
let restoredTD = showCollections(.threaddesk)
precondition(restoredTD.collections == [.k1, .k3] && restoredTD.selected == .k3)
names.first!.performClick(nil)
precondition(productView.superview == nil && owner.frame.size == startSize)
precondition(!header.navigation.isHiddenOrHasHiddenAncestor && names[0].selectedBorder != nil)

let sizing = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration),
                                 preferences: preferences)
sizing.view.frame = NSRect(x: 0, y: 0, width: 1440, height: 600)
sizing.fitColumns(to: 1440)
sizing.toggleSidebar()
precondition(!sizing.sidebarVisible && sizing.inspectorVisible)
sizing.useKirOSPanels(true)
precondition(sizing.sidebarVisible && sizing.inspectorVisible)
sizing.toggleInspector()
precondition(sizing.sidebarVisible && !sizing.inspectorVisible)
sizing.useKirOSPanels(false)
precondition(!sizing.sidebarVisible && sizing.inspectorVisible)
let relaunched = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration),
                                     preferences: preferences)
relaunched.view.frame = sizing.view.frame
relaunched.fitColumns(to: 1440)
precondition(!relaunched.sidebarVisible && relaunched.inspectorVisible)
relaunched.useKirOSPanels(true)
precondition(relaunched.sidebarVisible && !relaunched.inspectorVisible)

relaunched.resetPanelLayout()
precondition(relaunched.sidebarVisible && relaunched.inspectorVisible)
precondition(preferences.object(forKey: "kiros_right_collapsed") == nil)
precondition(preferences.bool(forKey: "family_left_collapsed"))

let fixtureDirectory = home.resolvingSymlinksInPath()
func folderReceipt(_ path: String, contract: String = "directory-architecture-v1") -> Data {
    try! JSONSerialization.data(withJSONObject: ["contract": contract, "data": path])
}
precondition(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.path)) == fixtureDirectory)
precondition(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.path, contract: "unknown")) == nil)
precondition(DesktopDataFolder.resolve(folderReceipt(fixtureDirectory.appendingPathComponent("missing").path)) == nil)
precondition(DesktopDataFolder.resolve(folderReceipt("/")) == nil)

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
precondition(DesktopDataFolder.resolve(migratedFolders, kind: .work, home: foldersHome)?.path == fixtureDirectory.path)
precondition(DesktopDataFolder.resolve(migratedFolders, kind: .data, home: foldersHome)?.path == runtimeDirectory.path)
precondition(DesktopDataFolder.resolve(migratedFolders, kind: .backups, home: foldersHome)?.path == backupDirectory.path)
precondition(DesktopDataFolder.resolve(migratedFolders, home: fixtureDirectory) == nil)
precondition(DesktopDataFolder.resolve(folderReceipt(legacyDataRoot.path + "/../kirabridge"), home: foldersHome) == nil)
try FileManager.default.removeItem(at: foldersHome)

split.onPanelsChanged = { [weak content] in content?.updateKirOSTeamMenu() }
split.localize()
// The Showbox introduction is selected by default. Choose the agent tab
// before exercising the visible sidebar and its team controls.
split.leftShowbox.select(showbox: false)
split.sidebar.setAgents(.available(AgentInfo.sample))
content.updateKirOSContext()
precondition(split.leftShowbox.tabs.regular.title == "Agents")
precondition(split.rightShowbox.tabs.regular.title == "Details")
precondition(!split.leftShowbox.showboxSelected && split.rightShowbox.showboxSelected)
let teamSelector = descendants(split.sidebar.view).compactMap { $0 as? NSPopUpButton }.first!
precondition(teamSelector.titleOfSelectedItem == "All agents")
precondition(descendants(split.sidebar.view).contains { ($0 as? NSTextField)?.stringValue == "Codex" && !$0.isHiddenOrHasHiddenAncestor })
precondition(!descendants(content.header).contains { $0 is NSSegmentedControl })
let sidebarButtons = (descendants(split.sidebar.view) + descendants(split.inspector.view)).compactMap { $0 as? NSButton }
precondition(!sidebarButtons.contains { ["Settings", "Permissions", "Permissions and approvals"].contains($0.title) })
let settings = FamilySettingsController(theme: "dark")
settings.onLanguage = { FamilyLocalization.choose($0) }
var folderOpen: ((Bool) -> Void)?
settings.onOpenDataFolder = { folderOpen = $0 }
var panelResets = 0
settings.onResetPanels = { panelResets += 1 }
var themeChoice: String?
settings.onTheme = { themeChoice = $0 }
let controls = descendants(settings.view).compactMap { $0 as? NSPopUpButton }
let language = controls.first { $0.accessibilityLabel() == "Language" }!
let appearance = controls.first { $0.accessibilityLabel() == "Color scheme" }!
precondition(language.titleOfSelectedItem == "English" && appearance.titleOfSelectedItem == "Dark")
language.selectItem(withTitle: "Deutsch")
NSApp.sendAction(language.action!, to: language.target, from: language)
precondition(language.accessibilityLabel() == "Sprache" && appearance.titleOfSelectedItem == "Dunkel")
appearance.selectItem(withTitle: "Hell")
NSApp.sendAction(appearance.action!, to: appearance.target, from: appearance)
precondition(themeChoice == "light")
let settingsButtons = descendants(settings.view).compactMap { $0 as? NSButton }
let folderButton = settingsButtons.first { $0.title == "KiraBridge-Datenordner öffnen" }!
let resetButton = settingsButtons.first { $0.title == "Seitenleisten zurücksetzen" }!
NSApp.sendAction(folderButton.action!, to: folderButton.target, from: folderButton)
precondition(folderOpen != nil && !folderButton.isEnabled)
folderOpen?(false)
precondition(folderButton.isEnabled)
precondition(descendants(settings.view).compactMap { $0 as? NSTextField }.contains {
    $0.stringValue == "Datenordner konnte nicht geöffnet werden." && !$0.isHiddenOrHasHiddenAncestor
})
NSApp.sendAction(resetButton.action!, to: resetButton.target, from: resetButton)
precondition(panelResets == 1)
FamilyLocalization.choose("en")
let member = KirOSMember(cli: .kiros, model: "fixture-model")
let team = KirOSTeam(name: "Fixture", members: [member])
names.last!.performClick(nil)
precondition(created == 0 && split.main.terminalVisible)
precondition(names.last?.selectedBorder != nil)
checkActionRow(workspace.launchTools)
precondition(workspace.saveTeam(team, expectedOriginal: nil))
for width in [820, 1025, 1440] {
    owner.setContentSize(NSSize(width: width, height: 780))
    checkActionRow(workspace.launchTools)
}
precondition(split.leftShowbox.tabs.regular.title == "Teams")
precondition(split.rightShowbox.tabs.regular.title == "Team details")
split.rightShowbox.tabs.regular.performClick(nil)
precondition(split.leftShowbox.showboxSelected && !split.rightShowbox.showboxSelected)
checkActionRow(workspace.launchTools)
let terminalFrame = workspace.view as! FamilyMainFrame
let terminalStack = terminalFrame.subviews.compactMap { $0 as? NSStackView }.first!
precondition(terminalStack.frame == terminalFrame.bounds.insetBy(dx: 16, dy: 12))
let emptyNotice = descendants(terminalFrame).compactMap { $0 as? FamilyMainNotice }.first!
precondition(!emptyNotice.isHiddenOrHasHiddenAncestor && emptyNotice.bounds.width > 0)
precondition(abs(emptyNotice.label.frame.midX - emptyNotice.bounds.midX) <= 1)
precondition(emptyNotice.subviews.contains { ($0 as? NSButton)?.title == "Edit team" })
try captureActionRow("KirOS")
precondition(descendants(content.actionBar).contains { $0.accessibilityLabel() == "Choose team" })
precondition(descendants(content.actionBar).contains { $0.accessibilityLabel() == "New session" })
try FileManager.default.removeItem(at: launcher)
let pane = workspace.addPane(for: member.id)!
precondition(created == 0)
try Data("#!/bin/sh\nprintf 'foreign launcher\\n'\n".utf8).write(to: launcher)
precondition(chmod(launcher.path, 0o700) == 0)
workspace.startPane(pane)
precondition(created == 0)
try valid.write(to: launcher)
let receiptURL = URL(fileURLWithPath: args[6])
let receiptData = try Data(contentsOf: receiptURL)
var legacy = try JSONSerialization.jsonObject(with: receiptData) as! [String: Any]
legacy.removeValue(forKey: "kiros_launcher_sha256")
try JSONSerialization.data(withJSONObject: legacy).write(to: receiptURL)
workspace.startPane(pane)
precondition(created == 0)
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
precondition(created == 1)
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
let originalPID = originalText.components(separatedBy: .newlines)
    .first { $0.hasPrefix("own-pty Grüße:") }!.split(separator: " ").last!
terminal.view.evaluateJavaScript("terminal.paste('hello-');")
_ = awaitText("hello-")
let handle = terminal!
let sessionID = handle.sessionID
precondition(handle.bridgeSessionID == "kiros#42")
precondition(String(handle.processID!) == originalPID)
names.first!.performClick(nil)
precondition(!split.main.terminalVisible)
checkActionRow(bridgeActions)
precondition(!split.leftShowbox.showboxSelected && split.rightShowbox.showboxSelected)
precondition(teamSelector.titleOfSelectedItem == "Fixture")
precondition(!descendants(content.header).contains { ($0 as? NSTextField)?.stringValue == "Team · Fixture" && !$0.isHidden })
teamSelector.selectItem(withTitle: "All agents")
NSApp.sendAction(teamSelector.action!, to: teamSelector.target, from: teamSelector)
precondition(workspace.selectedTeam == nil && !split.main.terminalVisible && created == 1)
teamSelector.selectItem(withTitle: "Fixture")
NSApp.sendAction(teamSelector.action!, to: teamSelector.target, from: teamSelector)
precondition(workspace.selectedTeam?.id == team.id && !split.main.terminalVisible && created == 1)
let profile = descendants(split.sidebar.view).compactMap { $0 as? AgentRowView }.first {
    !$0.isHiddenOrHasHiddenAncestor && $0.accessibilityLabel() == "KirOS, KirOS · fixture-model · Worker"
}!
precondition(profile.accessibilityPerformPress())
checkActionRow(workspace.launchTools)
let pickers = descendants(content.view).compactMap { $0 as? NSButton }.filter {
    $0.accessibilityLabel() == "Choose team" && !$0.isHiddenOrHasHiddenAncestor
}
precondition(pickers.count == 1 && pickers[0].isDescendant(of: content.actionBar))
let back = descendants(workspace.view).compactMap { $0 as? NSButton }.first {
    $0.title == "Back to terminals" && !$0.isHiddenOrHasHiddenAncestor
}!
back.performClick(nil)
precondition(terminal === handle && created == 1 && split.main.terminalVisible)
precondition(!descendants(content.header).contains { ($0 as? NSTextField)?.stringValue == "Team · Fixture" && !$0.isHidden })
precondition(handle.sessionID == sessionID && handle.bridgeSessionID == "kiros#42")
precondition(awaitText("own-pty Grüße:").contains("own-pty Grüße: " + originalPID))
terminal.view.evaluateJavaScript("terminal.paste('fixture\\n');")
_ = awaitText("echoed: hello-fixture")
terminal.view.evaluateJavaScript("terminal.paste('fail\\n');")
_ = awaitText(L("family.kirosExecFailed"))
precondition(terminal.exitMessage == "family.kirosExecFailed")
names.first!.performClick(nil)
names.last!.performClick(nil)
precondition(terminal === handle && created == 1 && split.main.terminalVisible)
_ = awaitText("echoed: hello-fixture")
var closure: Int32?
handle.close { closure = $0 }
let cleanupDeadline = Date().addingTimeInterval(10)
while closure == nil && Date() < cleanupDeadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.02))
}
precondition(closure == 0 && handle.processID == nil)
names.last!.performClick(nil)
precondition(created == 1)
workspace.startPane(pane)
precondition(created == 2 && terminal !== handle && terminal.sessionID != sessionID)
_ = awaitText("own-pty Grüße:")
terminal.view.evaluateJavaScript("terminal.paste('quit\\n');")
_ = awaitText(L("family.kirosEnded"))
var finalClosure: Int32?
terminal.close { finalClosure = $0 }
let finalDeadline = Date().addingTimeInterval(10)
while finalClosure == nil && Date() < finalDeadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.02))
}
precondition(finalClosure == 0 && terminal.exitMessage == "family.kirosEnded" && created == 2)
owner.orderOut(nil)
precondition(NSApplication.shared.windows.allSatisfy { !$0.isVisible })
print("Family header fixture retained genuine terminal renderer and PTY, test window closed")
