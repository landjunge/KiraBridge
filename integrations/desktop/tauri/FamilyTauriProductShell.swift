import AppKit
import ObjectiveC
@preconcurrency import WebKit

public typealias FamilyTauriEvent = @convention(c) (UnsafeMutableRawPointer, Int32) -> Void
public typealias FamilyTauriRelease = @convention(c) (UnsafeMutableRawPointer) -> Void
public typealias FamilyTauriDrain = @convention(c) (UnsafeMutableRawPointer, Bool) -> Void
public typealias FamilyTauriMainTurn = @convention(c) (UnsafeMutableRawPointer) -> Void

@MainActor
private final class FamilyTauriNavigationDelegate: NSObject, WKNavigationDelegate {
    private let wry: WKNavigationDelegate
    weak var shell: FamilyTauriProductShell?

    init(wry: WKNavigationDelegate) { self.wry = wry }

    override func responds(to selector: Selector!) -> Bool {
        super.responds(to: selector) || wry.responds(to: selector)
    }

    override func forwardingTarget(for selector: Selector!) -> Any? {
        wry.responds(to: selector) ? wry : super.forwardingTarget(for: selector)
    }

    func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        shell?.invalidateDockDocument()
        wry.webView?(view, didStartProvisionalNavigation: navigation)
    }

    func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: any Error) {
        wry.webView?(view, didFail: navigation, withError: error)
        failed(error)
    }

    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: any Error) {
        wry.webView?(view, didFailProvisionalNavigation: navigation, withError: error)
        failed(error)
    }

    func webViewWebContentProcessDidTerminate(_ view: WKWebView) {
        wry.webViewWebContentProcessDidTerminate?(view)
        shell?.navigationFailed()
    }

    private func failed(_ error: any Error) {
        let failure = error as NSError
        if failure.domain != NSURLErrorDomain || failure.code != NSURLErrorCancelled {
            shell?.navigationFailed()
        }
    }
}

@MainActor
private final class FamilyTauriLayout: NSView {
    let left = NSView()
    let right = NSView()
    let toolbar = NSView()
    let terminalSlot = NSView()
    let embeddedProductSlot = NSView()
    let consoleContent: NSView
    var onConsoleBreakpointChanged: (() -> Void)?
    var compactConsole: Bool { bounds.width <= 1180 }
    private var lastCompactConsole: Bool?

    init(frame: NSRect, consoleContent: NSView) {
        self.consoleContent = consoleContent
        super.init(frame: frame)
        left.isHidden = true
        right.isHidden = true
        terminalSlot.isHidden = true
        embeddedProductSlot.isHidden = true
        for view in [left, right, toolbar, terminalSlot, embeddedProductSlot] { addSubview(view) }
    }

    required init?(coder: NSCoder) { nil }

    func presentEmbeddedProduct(_ content: NSView?) {
        if let content, content.superview === embeddedProductSlot { return }
        embeddedProductSlot.subviews.forEach { $0.removeFromSuperview() }
        embeddedProductSlot.isHidden = content == nil
        consoleContent.isHidden = content != nil
        if let content {
            content.frame = embeddedProductSlot.bounds
            content.autoresizingMask = [.width, .height]
            embeddedProductSlot.addSubview(content)
        }
        needsLayout = true
    }

    func presentTerminal(_ terminal: NSView?) {
        if let terminal, terminal.superview === terminalSlot { return }
        if terminal == nil, terminalSlot.isHidden { return }
        terminalSlot.subviews.forEach { $0.removeFromSuperview() }
        terminalSlot.isHidden = terminal == nil
        if let terminal {
            terminal.frame = terminalSlot.bounds
            terminal.autoresizingMask = [.width, .height]
            terminalSlot.addSubview(terminal)
        }
        needsLayout = true
        layoutSubtreeIfNeeded()
    }

    override func layout() {
        super.layout()
        let toolbarHeight: CGFloat = 38
        let contentHeight = max(0, bounds.height - toolbarHeight)
        let count = CGFloat((left.isHidden ? 0 : 1) + (right.isHidden ? 0 : 1))
        let sideWidth = count > 0 ? min(256, max(0, bounds.width - 480) / count) : 0
        let leading = left.isHidden ? 0 : sideWidth
        let trailing = right.isHidden ? 0 : sideWidth
        toolbar.frame = NSRect(x: 0, y: contentHeight, width: bounds.width, height: toolbarHeight)
        left.frame = NSRect(x: 0, y: 0, width: leading, height: contentHeight)
        right.frame = NSRect(x: bounds.width - trailing, y: 0, width: trailing, height: contentHeight)
        let terminalHeight = terminalSlot.isHidden ? 0 : contentHeight * 0.53
        let centerWidth = bounds.width - leading - trailing
        terminalSlot.frame = NSRect(x: leading, y: 0, width: centerWidth, height: terminalHeight)
        consoleContent.frame = NSRect(x: leading, y: terminalHeight, width: centerWidth,
                                      height: contentHeight - terminalHeight)
        embeddedProductSlot.frame = NSRect(x: 0, y: 0, width: bounds.width, height: contentHeight)
        if lastCompactConsole != compactConsole {
            lastCompactConsole = compactConsole
            onConsoleBreakpointChanged?()
        }
    }
}

@MainActor
private final class FamilyTauriConsoleMessage: NSObject, WKScriptMessageHandler, WKScriptMessageHandlerWithReply {
    weak var shell: FamilyTauriProductShell?

    func userContentController(_ content: WKUserContentController, didReceive message: WKScriptMessage) {
        shell?.consoleSelection(message)
    }

    func userContentController(_ content: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard let shell else { replyHandler("failed", nil); return }
        shell.switchDock(message, from: content) { replyHandler($0, nil) }
    }
}

@MainActor
private final class FamilyTauriProductShell: NSObject {
    private static var associationKey: UInt8 = 0
    private static let messageName = "kbTauriFamilyPresentation"
    private static let dockMessageName = "kbTauriFamilyDock"
    private static let presentationScript = """
      if (window.top === window && location.origin === 'http://127.0.0.1:8766' && location.pathname === '/') {
        window.__kbNativeFamilyShowboxes = true;
        window.__kbNativeFamilyDock = true;
        window.__kbFamilySwitch = appId => window.webkit.messageHandlers.kbTauriFamilyDock.postMessage(appId);
        const report = () => window.webkit.messageHandlers.kbTauriFamilyPresentation.postMessage({
          workspace: document.getElementById('family-workspace')?.dataset.familyWorkspaceApp ?? 'kirabridge',
          language: document.documentElement.lang,
          theme: document.documentElement.dataset.theme
        });
        window.addEventListener('np-kirabridge-workspace', report);
        window.addEventListener('np-kirabridge-language', report);
        window.addEventListener('DOMContentLoaded', () => {
          new MutationObserver(report).observe(document.documentElement, {attributeFilter: ['data-theme']});
        }, {once: true});
      }
      """
    private static let consoleLayoutScript = """
      if (window.top !== window || location.origin !== 'http://127.0.0.1:8766' || location.pathname !== '/') return;
      const root = document.documentElement;
      root.toggleAttribute('data-native-showbox-left', left);
      root.toggleAttribute('data-native-showbox-right', right);
      root.dataset.nativeFamilyLayout = compact ? 'compact' : 'wide';
      """

    private weak var window: NSWindow?
    private weak var console: WKWebView?
    private let layout: FamilyTauriLayout
    private let delegate: FamilyTauriNavigationDelegate
    private let message = FamilyTauriConsoleMessage()
    private let dockSwitch = TauriFamilyDockSwitch()
    private lazy var kirOSWorkspace = KirOSTauriWorkspaceAdapter { [weak self] generation in
        guard let self, self.context != nil, self.statusEpoch == generation, self.dockReady,
              self.phase == 1, self.workspace == .kiros, self.embeddedProduct == nil,
              let console = self.console, !console.isLoading else { return false }
        return FamilyShowboxChannel.ownsProductionConsole(console.url)
    }
    private lazy var tollGatePilot = FamilyTauriTollGatePilot(present: { [weak self] in self?.presentTollGate($0) },
                                                              report: { [weak self] in self?.reportTollGate($0) })
    private let leftControl = NSPopUpButton(frame: .zero, pullsDown: false)
    private let rightControl = NSPopUpButton(frame: .zero, pullsDown: false)
    private let statusLabel = NSTextField(labelWithString: "")
    private let tollGateStatusLabel = NSTextField(labelWithString: "")
    private lazy var retryControl = NSButton(title: "", target: self, action: #selector(retry))
    private lazy var returnControl = NSButton(title: "", target: self, action: #selector(returnFromEmbeddedProduct))
    private lazy var kirOSResultsControl = NSButton(title: "", target: self, action: #selector(toggleKirOSResults))
    private lazy var threadDeskSidebarControl = NSButton(title: "", target: self, action: #selector(toggleThreadDeskSidebar))
    private lazy var threadDeskInspectorControl = NSButton(title: "", target: self, action: #selector(toggleThreadDeskInspector))
    private var workspace: FamilyShowboxWorkspace = .kirabridge
    private var language = UserDefaults.standard.string(forKey: "family_language") == "en" ? "en" : "de"
    private var theme = UserDefaults.standard.string(forKey: "family_theme") == "light" ? "light" : "dark"
    private var phase: Int32 = 0
    private var statusEpoch = 0
    private var dockReady = false
    private var showboxOptions: Int32 = -1
    private enum EmbeddedProduct { case tollGate, threadDesk }
    private var embeddedProduct: EmbeddedProduct?
    private var threadDesk: FamilyTauriThreadDeskWorkspace?
    private var threadDeskOpening: UUID?
    private var context: UnsafeMutableRawPointer?
    private let event: FamilyTauriEvent
    private let release: FamilyTauriRelease

    static func attach(window: NSWindow, console: WKWebView, context: UnsafeMutableRawPointer,
                       event: @escaping FamilyTauriEvent, release: @escaping FamilyTauriRelease) -> Bool {
        let store = console.configuration.websiteDataStore
        guard Bundle.main.bundleIdentifier == FamilyShowboxChannel.productionBundleID else {
            return attachmentRefused("bundle identity")
        }
        guard store.isPersistent, store === WKWebsiteDataStore.default() else {
            return attachmentRefused("default persistent WebKit store")
        }
        guard let content = window.contentView, console.isDescendant(of: content) else {
            return attachmentRefused("console window membership")
        }
        guard let wry = console.navigationDelegate, attached(to: window) == nil else {
            return attachmentRefused("navigation delegate or existing attachment")
        }
        let shell = FamilyTauriProductShell(window: window, console: console, content: content, wry: wry,
                                            event: event, release: release)
        window.contentView = shell.layout
        shell.layout.addSubview(content)
        shell.layout.layoutSubtreeIfNeeded()
        let result = attachKiraBridgeFamilyShowbox(Unmanaged.passUnretained(window).toOpaque(),
            Unmanaged.passUnretained(console).toOpaque(), Unmanaged.passUnretained(shell.layout.left).toOpaque(),
            Unmanaged.passUnretained(shell.layout.right).toOpaque())
        guard result >= 0 else {
            content.removeFromSuperview()
            window.contentView = content
            return attachmentRefused("Showbox host or slot membership (\(result))")
        }
        shell.context = context
        objc_setAssociatedObject(window, &associationKey, shell, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        console.navigationDelegate = shell.delegate
        let controller = console.configuration.userContentController
        controller.add(shell.message, name: messageName)
        controller.addScriptMessageHandler(shell.message, contentWorld: .page, name: dockMessageName)
        controller.addUserScript(WKUserScript(source: presentationScript, injectionTime: .atDocumentStart,
                                               forMainFrameOnly: true))
        shell.configureToolbar()
        shell.presentOptions(result)
        shell.setStatus(0)
        NotificationCenter.default.addObserver(shell, selector: #selector(windowClosed),
                                               name: NSWindow.willCloseNotification, object: window)
        return true
    }

    private static func attachmentRefused(_ condition: String) -> Bool {
        NSLog("KiraBridge product attachment refused: %@", condition)
        return false
    }

    static func attached(to window: NSWindow) -> FamilyTauriProductShell? {
        objc_getAssociatedObject(window, &associationKey) as? FamilyTauriProductShell
    }

    private init(window: NSWindow, console: WKWebView, content: NSView, wry: WKNavigationDelegate,
                 event: @escaping FamilyTauriEvent, release: @escaping FamilyTauriRelease) {
        self.window = window
        self.console = console
        layout = FamilyTauriLayout(frame: content.frame, consoleContent: content)
        delegate = FamilyTauriNavigationDelegate(wry: wry)
        self.event = event
        self.release = release
        super.init()
        delegate.shell = self
        message.shell = self
        layout.onConsoleBreakpointChanged = { [weak self] in self?.publishConsoleLayout() }
    }

    private func configureToolbar() {
        let bar = NSStackView(views: [leftControl, rightControl, kirOSResultsControl, returnControl, threadDeskSidebarControl,
                                     threadDeskInspectorControl, statusLabel, retryControl, tollGateStatusLabel])
        bar.spacing = 12
        bar.alignment = .centerY
        bar.translatesAutoresizingMaskIntoConstraints = false
        layout.toolbar.addSubview(bar)
        NSLayoutConstraint.activate([
            bar.leadingAnchor.constraint(equalTo: layout.toolbar.leadingAnchor, constant: 12),
            bar.trailingAnchor.constraint(lessThanOrEqualTo: layout.toolbar.trailingAnchor, constant: -12),
            bar.centerYAnchor.constraint(equalTo: layout.toolbar.centerYAnchor),
        ])
        statusLabel.lineBreakMode = .byTruncatingTail
        statusLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        returnControl.isHidden = true
        kirOSResultsControl.isHidden = true
        threadDeskSidebarControl.isHidden = true
        threadDeskInspectorControl.isHidden = true
        tollGateStatusLabel.isHidden = true
        tollGateStatusLabel.lineBreakMode = .byTruncatingTail
        tollGateStatusLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        for control in [leftControl, rightControl] {
            control.target = self
            control.action = #selector(changeSide(_:))
        }
    }

    private var workspaceID: Int32 { workspace == .kirabridge ? 0 : 1 }

    private func apply(_ action: Int32, _ first: Int32 = 0, _ second: Int32 = 0, _ third: Int32 = 0) -> Int32 {
        guard let window else { return -1 }
        return applyKiraBridgeFamilyShowbox(Unmanaged.passUnretained(window).toOpaque(), action, first, second, third)
    }

    private func presentOptions(_ options: Int32) {
        guard options >= 0 else { return }
        showboxOptions = options
        for (index, control) in [leftControl, rightControl].enumerated() {
            let enabled = options & (1 << (index * 2)) != 0
            let opened = enabled && options & (2 << (index * 2)) != 0
            let name = language == "en" ? ["Left Showbox", "Right Showbox"][index]
                                         : ["Showbox links", "Showbox rechts"][index]
            let settings = language == "en" ? ["off", "closed", "open"] : ["aus", "geschlossen", "offen"]
            control.setAccessibilityLabel(name)
            control.removeAllItems()
            control.addItems(withTitles: settings.map { "\(name) · \($0)" })
            control.selectItem(at: opened ? 2 : enabled ? 1 : 0)
            if index == 0 { layout.left.isHidden = embeddedProduct != nil || !opened }
            else { layout.right.isHidden = embeddedProduct != nil || !opened }
        }
        layout.needsLayout = true
        publishConsoleLayout()
    }

    private func publishConsoleLayout() {
        guard phase == 1, dockReady, let console, !console.isLoading,
              FamilyShowboxChannel.ownsProductionConsole(console.url) else { return }
        console.callAsyncJavaScript(Self.consoleLayoutScript, arguments: [
            "left": !layout.left.isHidden, "right": !layout.right.isHidden, "compact": layout.compactConsole,
        ], in: nil, in: .page, completionHandler: nil)
    }

    @objc private func changeSide(_ sender: NSPopUpButton) {
        let side: Int32 = sender === leftControl ? 0 : 1
        let selected = sender.indexOfSelectedItem
        guard (0...2).contains(selected) else { return }
        let enabled = apply(3, workspaceID, side, selected > 0 ? 1 : 0)
        presentOptions(selected == 0 || enabled < 0 ? enabled : apply(4, workspaceID, side, selected == 2 ? 1 : 0))
    }

    func consoleSelection(_ message: WKScriptMessage) {
        let origin = message.frameInfo.securityOrigin
        guard phase == 1, message.webView === console, message.frameInfo.isMainFrame,
              origin.protocol == "http", origin.host == "127.0.0.1", origin.port == 8766,
              FamilyShowboxChannel.ownsProductionConsole(message.frameInfo.request.url),
              let body = message.body as? [String: String], body.count == 3,
              let name = body["workspace"], let selected = FamilyShowboxWorkspace(rawValue: name),
              let selectedLanguage = body["language"], ["de", "en"].contains(selectedLanguage),
              let selectedTheme = body["theme"], ["light", "dark"].contains(selectedTheme)
        else { return }
        if language != selectedLanguage {
            language = selectedLanguage
            UserDefaults.standard.set(language, forKey: "family_language")
        }
        if theme != selectedTheme {
            theme = selectedTheme
            UserDefaults.standard.set(theme, forKey: "family_theme")
        }
        applyAppearance()
        select(selected)
    }

    func switchDock(_ message: WKScriptMessage, from content: WKUserContentController,
                    reply: @escaping (String) -> Void) {
        guard message.name == Self.dockMessageName, let console, threadDeskOpening == nil,
              embeddedProduct != .threadDesk,
              content === console.configuration.userContentController else { reply("failed"); return }
        let origin = message.frameInfo.securityOrigin
        let admission = familyDockAdmission(sameView: message.webView === console,
            mainFrame: message.frameInfo.isMainFrame, authenticated: dockReady,
            ownsDocument: !console.isLoading && FamilyShowboxChannel.ownsProductionConsole(console.url) &&
                FamilyShowboxChannel.ownsProductionConsole(message.frameInfo.request.url),
            scheme: origin.protocol, host: origin.host, port: origin.port,
            review: isKiraBridgeTauriReviewBundle(),
            body: message.body)
        switch admission {
        case .rejected: reply("failed")
        case .reviewUnavailable: reply("missing")
        case .target(let target):
            let epoch = statusEpoch
            let url = console.url
            let documentCurrent = { [weak self, weak console] in
                guard let self, let console, self.console === console, self.context != nil,
                      self.dockReady, self.statusEpoch == epoch else { return false }
                return !console.isLoading && FamilyShowboxChannel.ownsProductionConsole(console.url)
            }
            let current = { [weak console] in documentCurrent() && console?.url == url }
            let probe = { (completion: @escaping (Bool) -> Void) in
                probeAuthenticatedProductConsole(console, frame: message.frameInfo, reply: completion)
            }
            if target == "tollgate", installedKiraBridgeFamilyHome() != nil,
               tollGatePilot.isSelected(configured: { TollGateFamilyAdmission.requested(home: TollGateFamilyAdmission.pilotHome) }) {
                if let outcome = dockSwitch.competingSwitchOutcome { reply(outcome); return }
                tollGatePilot.open(current: { [weak self] in
                    current() && NSApp.isActive && self?.window?.isKeyWindow == true
                }, probe: probe, reply: reply)
            } else if tollGatePilot.transitioning {
                reply("failed")
            } else if target == "threaddesk" {
                if let outcome = dockSwitch.competingSwitchOutcome { reply(outcome); return }
                openThreadDesk(console, frame: message.frameInfo, current: current,
                               documentCurrent: documentCurrent, probe: probe, reply: reply)
            } else {
                dockSwitch.perform(target, installedHome: installedKiraBridgeFamilyHome, current: current, probe: probe, reply: reply)
            }
        }
    }

    private func presentTollGate(_ dashboard: NSView?) {
        presentEmbeddedProduct(dashboard, owner: .tollGate)
    }

    private func presentEmbeddedProduct(_ content: NSView?, owner: EmbeddedProduct) {
        guard embeddedProduct == owner || (embeddedProduct == nil && content != nil) else { return }
        embeddedProduct = content == nil ? nil : owner
        layout.presentEmbeddedProduct(content)
        leftControl.isHidden = content != nil
        rightControl.isHidden = content != nil
        returnControl.title = language == "en" ? "Return to console" : "Zurück zur Konsole"
        returnControl.isHidden = content == nil
        threadDeskSidebarControl.isHidden = embeddedProduct != .threadDesk
        threadDeskInspectorControl.isHidden = embeddedProduct != .threadDesk
        presentOptions(showboxOptions)
        presentKirOSWorkspace()
        if content != nil { window?.makeFirstResponder(returnControl) }
        else if let console { window?.makeFirstResponder(console) }
    }

    private func openThreadDesk(_ console: WKWebView, frame: WKFrameInfo, current: @escaping () -> Bool,
                                documentCurrent: @escaping () -> Bool,
                                probe: (@escaping (Bool) -> Void) -> Void, reply: @escaping (String) -> Void) {
        guard embeddedProduct == nil, current() else { reply("failed"); return }
        let request = UUID()
        threadDeskOpening = request
        probe { [weak self, weak console] ready in
            guard let self, self.threadDeskOpening == request else { reply("failed"); return }
            self.threadDeskOpening = nil
            guard ready, current(), self.embeddedProduct == nil, let console else { reply("failed"); return }
            if self.threadDesk == nil {
                self.threadDesk = FamilyTauriThreadDeskWorkspace(console: console, frame: frame, current: documentCurrent,
                    openOriginal: { [weak self] in self?.openOriginalThreadDesk() },
                    onUnauthorized: { [weak self] in self?.navigationFailed() })
            }
            guard let desk = self.threadDesk else { reply("failed"); return }
            FamilyLocalization.choose(self.language)
            self.presentEmbeddedProduct(desk.view, owner: .threadDesk)
            desk.activate()
            self.updateThreadDeskControls()
            reply("focused")
        }
    }

    private func openOriginalThreadDesk() {
        guard embeddedProduct == .threadDesk, let desk = threadDesk, let console, desk.ownsCurrentDocument
        else { return }
        let url = console.url
        let current = { [weak self, weak desk, weak console] in
            guard let self, let desk, let console else { return false }
            return self.embeddedProduct == .threadDesk && self.threadDesk === desk
                && desk.ownsCurrentDocument && console.url == url
        }
        dockSwitch.perform("threaddesk", installedHome: installedKiraBridgeFamilyHome, current: current,
                           probe: desk.probe) { [weak self] outcome in
            guard let self, current() else { return }
            self.statusLabel.stringValue = L("family." + outcome)
            self.statusLabel.isHidden = false
        }
    }

    private func updateThreadDeskControls() {
        guard embeddedProduct == .threadDesk, let desk = threadDesk else { return }
        threadDeskSidebarControl.title = desk.sidebarVisible
            ? workspaceText("Threads ausblenden", "Hide threads") : workspaceText("Threads einblenden", "Show threads")
        threadDeskInspectorControl.title = desk.inspectorVisible
            ? workspaceText("Verknüpfungen ausblenden", "Hide links") : workspaceText("Verknüpfungen einblenden", "Show links")
    }

    @objc private func toggleThreadDeskSidebar() {
        threadDesk?.toggleSidebar()
        updateThreadDeskControls()
    }

    @objc private func toggleThreadDeskInspector() {
        threadDesk?.toggleInspector()
        updateThreadDeskControls()
    }

    private func reportTollGate(_ notice: FamilyTauriTollGatePilot.Notice?) {
        guard let notice else { tollGateStatusLabel.isHidden = true; return }
        let words: (String, String)
        switch notice {
        case .starting: words = ("TollGate wird geöffnet …", "Opening TollGate…")
        case .inUse: words = ("TollGate läuft bereits. Nutze diese Instanz.", "TollGate is already running. Use that instance.")
        case .ownerUnresolved: words = ("TollGate-Instanz ungeklärt. Erneut versuchen.", "Could not check for a running TollGate instance. Try again.")
        case .unconfigured: words = ("TollGate ist für diese Ansicht nicht freigegeben.", "TollGate is not configured for this view.")
        case .unavailable: words = ("TollGate konnte nicht angezeigt werden. Wähle TollGate erneut.", "TollGate could not be displayed. Select TollGate again.")
        case .ended: words = ("Die eingebettete TollGate-Sitzung ist beendet.", "The embedded TollGate session ended.")
        case .uncertain: words = ("Ausgang unklar. TollGate prüfen.", "Outcome unknown. Check TollGate.")
        }
        tollGateStatusLabel.stringValue = language == "en" ? words.1 : words.0
        tollGateStatusLabel.isHidden = false
    }

    @objc private func returnFromEmbeddedProduct() {
        switch embeddedProduct {
        case .tollGate: tollGatePilot.hide()
        case .threadDesk:
            statusLabel.isHidden = phase == 1
            presentEmbeddedProduct(nil, owner: .threadDesk)
        case nil: break
        }
    }

    func reopenMainWindow() {
        guard let window else { return }
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
    }

    private func select(_ selected: FamilyShowboxWorkspace) {
        workspace = selected
        presentOptions(apply(2, workspaceID))
        presentKirOSWorkspace()
    }

    private func presentKirOSWorkspace() {
        let requested = embeddedProduct == nil && dockReady && phase == 1 && workspace == .kiros ? statusEpoch : nil
        let content = kirOSWorkspace.present(generation: requested, language: language)
        layout.presentTerminal(content)
        kirOSResultsControl.title = L("kiros.results")
        kirOSResultsControl.isHidden = content == nil
    }

    @objc private func toggleKirOSResults() { kirOSWorkspace.toggleResults(relativeTo: kirOSResultsControl) }

    private func applyAppearance() {
        FamilyLocalization.choose(language)
        if embeddedProduct == .threadDesk {
            threadDesk?.localize()
            updateThreadDeskControls()
        }
        window?.appearance = NSAppearance(named: theme == "light" ? .aqua : .darkAqua)
        _ = apply(5, language == "en" ? 1 : 0, theme == "light" ? 0 : 1)
    }

    func setStatus(_ status: Int32) {
        invalidateDockDocument(dismissPilot: status != 1)
        dockReady = status == 1
        phase = status
        presentKirOSWorkspace()
        publishConsoleLayout()
        retryControl.title = language == "en" ? "Reconnect" : "Erneut verbinden"
        statusLabel.isHidden = status == 1
        retryControl.isHidden = status != 2
        if status != 1 {
            statusLabel.stringValue = status == 2
                ? (language == "en" ? "Console connection unavailable" : "Konsolenverbindung nicht verfügbar")
                : (language == "en" ? "Connecting to KiraBridge…" : "KiraBridge wird verbunden …")
        }
        applyAppearance()
    }

    func authenticated() {
        guard let console else { return }
        let requestedEpoch = statusEpoch
        console.callAsyncJavaScript("""
            window.kbSetLanguage?.(language);
            window.kbSetTheme?.(theme);
            return document.getElementById('family-workspace')?.dataset.familyWorkspaceApp;
            """, arguments: ["language": language, "theme": theme], in: nil, in: .page) { [weak self] result in
            guard let self, self.statusEpoch == requestedEpoch,
                  FamilyShowboxChannel.ownsProductionConsole(self.console?.url) else { return }
            let workspace = ((try? result.get()) as? String).flatMap(FamilyShowboxWorkspace.init(rawValue:))
            self.select(workspace ?? .kirabridge)
            self.setStatus(1)
        }
    }

    func invalidateDockDocument(dismissPilot: Bool = true) {
        statusEpoch &+= 1
        dockReady = false
        presentKirOSWorkspace()
        threadDeskOpening = nil
        if embeddedProduct == .threadDesk { returnFromEmbeddedProduct() }
        threadDesk = nil
        if dismissPilot { tollGatePilot.hide() }
    }

    func navigationFailed() {
        invalidateDockDocument()
        if let context { event(context, 0) }
    }
    @objc private func retry() { if let context { event(context, 1) } }

    func drainSessions(_ complete: @escaping (Bool) -> Void) {
        var tollGateClosed: Bool?
        var terminalClosed: Bool?
        func completeIfReady() {
            if let tollGateClosed, let terminalClosed { complete(tollGateClosed && terminalClosed) }
        }
        tollGatePilot.drain { tollGateClosed = $0; completeIfReady() }
        kirOSWorkspace.drain { terminalClosed = $0; completeIfReady() }
        layout.presentTerminal(nil)
        kirOSResultsControl.isHidden = true
    }

    @objc private func windowClosed() {
        guard let window else { return }
        invalidateDockDocument()
        tollGatePilot.drain { _ in }
        kirOSWorkspace.drain { _ in }
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: window)
        let scripts = console?.configuration.userContentController
        scripts?.removeScriptMessageHandler(forName: Self.messageName)
        scripts?.removeScriptMessageHandler(forName: Self.dockMessageName, contentWorld: .page)
        console?.navigationDelegate = nil
        if let context { self.context = nil; release(context) }
        objc_setAssociatedObject(window, &Self.associationKey, nil, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

@_cdecl("kirabridge_tauri_next_main_turn")
public func queueKiraBridgeTauriMainTurn(_ context: UnsafeMutableRawPointer,
                                       _ callback: @escaping FamilyTauriMainTurn) {
    let address = UInt(bitPattern: context)
    DispatchQueue.main.async { callback(UnsafeMutableRawPointer(bitPattern: address)!) }
}

@MainActor
@_cdecl("kirabridge_tauri_product_attach")
public func attachKiraBridgeTauriProduct(_ window: UnsafeMutableRawPointer, _ console: UnsafeMutableRawPointer,
                                        _ context: UnsafeMutableRawPointer, _ event: @escaping FamilyTauriEvent,
                                        _ release: @escaping FamilyTauriRelease) -> Bool {
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(window).takeUnretainedValue() as? NSWindow,
          let console = Unmanaged<AnyObject>.fromOpaque(console).takeUnretainedValue() as? WKWebView
    else { return false }
    return FamilyTauriProductShell.attach(window: window, console: console, context: context,
                                           event: event, release: release)
}

@MainActor
@_cdecl("kirabridge_tauri_product_status")
public func statusKiraBridgeTauriProduct(_ window: UnsafeMutableRawPointer, _ value: Int32) {
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(window).takeUnretainedValue() as? NSWindow,
          let host = FamilyTauriProductShell.attached(to: window) else { return }
    if value == 1 { host.authenticated() }
    else { host.setStatus(value) }
}


@MainActor
@_cdecl("kirabridge_tauri_product_drain_kiros")
public func drainKiraBridgeTauriKirOS(_ window: UnsafeMutableRawPointer, _ context: UnsafeMutableRawPointer,
                                    _ complete: @escaping FamilyTauriDrain) {
    let pointer = UInt(bitPattern: context)
    func reply(_ proven: Bool) {
        // Tauri may deliver the close event while borrowing the native window.
        // Finish on the next AppKit turn even when there is no session to reap.
        DispatchQueue.main.async { complete(UnsafeMutableRawPointer(bitPattern: pointer)!, proven) }
    }
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(window).takeUnretainedValue() as? NSWindow else {
        reply(false)
        return
    }
    guard let host = FamilyTauriProductShell.attached(to: window) else {
        reply(true)
        return
    }
    host.drainSessions(reply)
}

@MainActor
@_cdecl("kirabridge_tauri_product_reopen_main")
public func reopenKiraBridgeTauriMain(_ pointer: UnsafeMutableRawPointer) {
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(pointer).takeUnretainedValue() as? NSWindow
    else { return }
    FamilyTauriProductShell.attached(to: window)?.reopenMainWindow()
}
