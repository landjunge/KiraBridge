import AppKit
import UniformTypeIdentifiers
import WebKit

// Each sidebar switches between its workspace content and a read-only
// Showbox player. Collapsing the panel unloads the player without changing
// selection. The two sides and each app have independent preferences.

enum ShowboxSide: String {
    case links, rechts

    var tabKey: String { self == .links ? "showbox.links" : "showbox.rechts" }
}

enum FamilyShowbox {
    static let consolePort = 8766

    /// Same page the web console frames; `localhost` is the separate panel origin.
    static func panelURL(app: String, side: ShowboxSide, language: String, theme: String) -> URL? {
        var parts = URLComponents()
        parts.scheme = "http"
        parts.host = "localhost"
        parts.port = consolePort
        parts.path = "/showbox-panel"
        parts.queryItems = [
            URLQueryItem(name: "app", value: app), URLQueryItem(name: "seite", value: side.rawValue),
            URLQueryItem(name: "lang", value: language == "en" ? "en" : "de"),
            URLQueryItem(name: "theme", value: theme == "light" ? "light" : "dark"),
        ]
        return parts.url
    }

    /// The only page the player may navigate to: the panel page on the panel origin.
    static func isPanelURL(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == "http" && url.host == "localhost" && url.port == consolePort
            && url.path == "/showbox-panel"
    }

    /// The only links a player hands to the default browser: Family sources on GitHub.
    static func isFamilySource(_ url: URL?) -> Bool {
        guard let url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return false }
        return parts.scheme == "https" && parts.host == "github.com" && parts.port == nil &&
            parts.user == nil && parts.password == nil && parts.path.hasPrefix("/landjunge/")
    }

    // Existing side-only keys remain read-only defaults for both workspaces.
    static func enabledKey(_ side: ShowboxSide, app: String? = nil) -> String {
        "family.showbox." + (app.map { $0 + "." } ?? "") + side.rawValue + ".enabled"
    }
    static func selectedKey(_ side: ShowboxSide, app: String? = nil) -> String {
        "family.showbox." + (app.map { $0 + "." } ?? "") + side.rawValue + ".selected"
    }
}

/// One pair of equal buttons per sidebar. A product supplies its own title
/// and accent. Selection, preferences and player lifetime stay in the host.
final class FamilySidebarBar: SurfaceView {
    let regular = CompactActionButton()
    let showbox = CompactActionButton()
    var onSelect: ((Bool) -> Void)?

    override init(frame: NSRect) {
        super.init(frame: frame)
        for button in [regular, showbox] {
            button.isBordered = false
            button.font = .systemFont(ofSize: 12, weight: .medium)
            button.focusRingType = .none
            button.target = self
            button.action = #selector(choose(_:))
            addSubview(button)
        }
    }

    required init?(coder: NSCoder) { nil }

    @objc private func choose(_ sender: NSButton) { onSelect?(sender === showbox) }

    func display(title: String, side: ShowboxSide, accent: NSColor, selected: Bool) {
        regular.title = title
        showbox.title = "Showbox"
        showbox.toolTip = L(side.tabKey)
        showbox.setAccessibilityLabel(L(side.tabKey))
        for button in [regular, showbox] {
            let active = (button === showbox) == selected
            button.selectedBorder = active ? accent : nil
            button.setAccessibilityValue(active ? L("family.selected") : nil)
        }
    }

    override func layout() {
        super.layout()
        let gap: CGFloat = 4
        let width = max(0, (bounds.width - 2 * FamilyLayout.pad - gap) / 2)
        let y = floor((bounds.height - FamilyLayout.fieldHeight) / 2)
        regular.frame = NSRect(x: FamilyLayout.pad, y: y, width: width, height: FamilyLayout.fieldHeight)
        showbox.frame = regular.frame.offsetBy(dx: width + gap, dy: 0)
    }
}

private final class ShowboxContainerView: NSView {
    var onLayout: (() -> Void)?
    var onVisibility: ((Bool) -> Void)?
    override var isFlipped: Bool { true }
    override func layout() {
        super.layout()
        onLayout?()
    }
    override func viewDidHide() {
        super.viewDidHide()
        onVisibility?(false)
    }
    override func viewDidUnhide() {
        super.viewDidUnhide()
        onVisibility?(true)
    }
}

/// Wraps one Family sidebar controller. With the Showbox tab row hidden the wrapped
/// content fills the whole column, so no empty row remains.
final class ShowboxTabsController: NSViewController, WKNavigationDelegate, WKUIDelegate {
    let side: ShowboxSide
    let content: NSViewController
    private let preferences: UserDefaults?
    private let regularTitleKey: String
    let tabs = FamilySidebarBar(frame: .zero)
    private var remembered: [String: (visible: Bool, selected: Bool)] = [:]
    private var web: WKWebView?
    private var waitingForLayout = false
    private var retriedEmptyPage = false
    private lazy var retry = compactButton("", target: self, action: #selector(retryPanel))
    private(set) var appName: String
    private(set) var showboxSelected: Bool
    private(set) var tabsVisible: Bool
    private var panelVisible = true
    private var container: ShowboxContainerView { view as! ShowboxContainerView }

    /// True while the player page is loaded (for tests and diagnostics).
    var playerLoaded: Bool { web != nil }
    var playerURL: URL? { web?.url ?? pendingURL }
    private var pendingURL: URL?

    init(side: ShowboxSide, content: NSViewController, regularTitleKey: String,
         preferences: UserDefaults?, app: String = "kirabridge") {
        self.side = side
        self.content = content
        self.regularTitleKey = regularTitleKey
        self.preferences = preferences
        appName = app
        (tabsVisible, showboxSelected) = Self.savedState(preferences, side: side, app: app)
        super.init(nibName: nil, bundle: nil)
        addChild(content)
    }

    private static func savedState(_ prefs: UserDefaults?, side: ShowboxSide, app: String) -> (Bool, Bool) {
        let visible = prefs?.object(forKey: FamilyShowbox.enabledKey(side, app: app)) as? Bool
            ?? prefs?.object(forKey: FamilyShowbox.enabledKey(side)) as? Bool ?? true
        let selected = prefs?.object(forKey: FamilyShowbox.selectedKey(side, app: app)) as? Bool
            ?? prefs?.object(forKey: FamilyShowbox.selectedKey(side)) as? Bool ?? true
        return (visible, visible && selected)
    }

    required init?(coder: NSCoder) { nil }

    override func loadView() {
        let root = ShowboxContainerView()
        view = root
        root.addSubview(content.view)
        tabs.onSelect = { [weak self] in self?.select(showbox: $0) }
        tabs.identifier = NSUserInterfaceItemIdentifier("FamilyShowboxTabs.\(side.rawValue)")
        root.addSubview(tabs)
        root.onLayout = { [weak self] in self?.arrange() }
        root.onVisibility = { [weak self] visible in self?.setPanelVisible(visible) }
        refresh()
    }

    private func arrange() {
        let bounds = container.bounds
        let row = tabsVisible ? FamilyLayout.tabBarHeight : 0
        tabs.isHidden = !tabsVisible
        tabs.frame = NSRect(x: 0, y: 0, width: bounds.width, height: row)
        let area = NSRect(x: 0, y: row, width: bounds.width, height: max(0, bounds.height - row))
        content.view.frame = area
        web?.frame = area
        if retry.superview != nil {
            retry.frame = NSRect(x: 16, y: area.midY - 13, width: max(0, area.width - 32), height: 26)
        }
        // The player measures its host during module initialization.
        if waitingForLayout, !area.isEmpty, let url = pendingURL, let web {
            waitingForLayout = false
            web.load(URLRequest(url: url))
        }
    }

    private func updateButtons() {
        let kiros = appName == "kiros"
        let key = kiros ? (side == .links ? "kiros.teams" : "kiros.teamDetails") : regularTitleKey
        tabs.display(title: L(key), side: side, accent: kiros ? Palette.kirosBrand : Palette.brand,
                     selected: showboxSelected)
    }

    func localize() {
        guard isViewLoaded else { return }
        updateButtons()
        web?.setAccessibilityLabel(L(side.tabKey))
        localizeRetry()
        updateAppearance()
    }

    func setApp(_ name: String) {
        guard name != appName else { return }
        remembered[appName] = (tabsVisible, showboxSelected)
        unloadPlayer()
        appName = name
        (tabsVisible, showboxSelected) = remembered[name] ?? Self.savedState(preferences, side: side, app: name)
        refresh()
    }

    func setTabsVisible(_ visible: Bool) {
        guard visible != tabsVisible else { return }
        tabsVisible = visible
        preferences?.set(visible, forKey: FamilyShowbox.enabledKey(side, app: appName))
        if !visible {
            showboxSelected = false
            preferences?.set(false, forKey: FamilyShowbox.selectedKey(side, app: appName))
        }
        refresh()
    }

    func select(showbox: Bool) {
        let wanted = showbox && tabsVisible
        guard wanted != showboxSelected else { return }
        showboxSelected = wanted
        preferences?.set(wanted, forKey: FamilyShowbox.selectedKey(side, app: appName))
        refresh()
    }

    private func setPanelVisible(_ visible: Bool) {
        guard visible != panelVisible else { return }
        panelVisible = visible
        refresh()
    }

    /// Keeps tab state, content and player in step; the player exists only while shown.
    private func refresh() {
        guard isViewLoaded else { return }
        updateButtons()
        content.view.isHidden = showboxSelected
        if showboxSelected, panelVisible {
            loadPlayer()
        } else {
            unloadPlayer()
        }
        container.needsLayout = true
    }

    private func currentTheme() -> String {
        view.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .aqua ? "light" : "dark"
    }

    private func loadPlayer() {
        guard web == nil else { return }
        let url = FamilyShowbox.panelURL(app: appName, side: side, language: FamilyLocalization.language,
                                         theme: currentTheme())
        pendingURL = url
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.addScriptMessageHandler(StoryChapter(appName) { message in
            message.webView?.url == url && message.frameInfo.request.url == url
        }, contentWorld: .page, name: "storyChapter")
        let page = WKWebView(frame: .zero, configuration: configuration)
        page.navigationDelegate = self
        page.uiDelegate = self
        page.underPageBackgroundColor = Palette.surface
        page.setAccessibilityLabel(L(side.tabKey))
        web = page
        container.addSubview(page)
        waitingForLayout = !Self.suppressLoading
        retriedEmptyPage = false
    }

    private func localizeRetry() {
        retry.title = "Showbox · " + L("app.retry")
        retry.toolTip = retry.title
    }

    @objc private func retryPanel() {
        unloadPlayer()
        refresh()
    }

    private func showRetry(_ page: WKWebView) {
        guard page === web, retry.superview == nil else { return }
        localizeRetry()
        container.addSubview(retry)
        container.needsLayout = true
    }

    func webView(_ page: WKWebView, didFinish navigation: WKNavigation!) {
        guard page === web, FamilyShowbox.isPanelURL(page.url) else { return }
        // A module may still be mounting the panel when navigation finishes.
        // Only a confirmed empty document should trigger a second request.
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self, weak page] in
            guard let self, let page, page === self.web, !page.isLoading else { return }
            page.evaluateJavaScript("document.body.innerText.trim().length") { [weak self, weak page] result, _ in
                guard let self, let page, page === self.web, !page.isLoading,
                      let length = result as? Int else { return }
                if length > 0 {
                    self.retry.removeFromSuperview()
                } else if !self.retriedEmptyPage, let url = self.pendingURL {
                    self.retriedEmptyPage = true
                    page.load(URLRequest(url: url))
                } else {
                    self.showRetry(page)
                }
            }
        }
    }

    func webView(_ page: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { showRetry(page) }
    }

    func webView(_ page: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { showRetry(page) }
    }

    func webViewWebContentProcessDidTerminate(_ page: WKWebView) {
        showRetry(page)
    }

    private func unloadPlayer() {
        guard let page = web else { return }
        waitingForLayout = false
        retry.removeFromSuperview()
        page.stopLoading()
        page.navigationDelegate = nil
        page.uiDelegate = nil
        page.removeFromSuperview()
        web = nil
        pendingURL = nil
    }

    /// Tells a loaded player the language and appearance without reloading it.
    func updateAppearance() {
        guard let page = web, !Self.suppressLoading else { return }
        let language = FamilyLocalization.language == "en" ? "en" : "de"
        page.evaluateJavaScript("window.updateFamilyShowbox && window.updateFamilyShowbox('\(language)','\(currentTheme())')")
    }

    /// Fixtures set this to build the player without any network or console access.
    static var suppressLoading = false

    // The page's file fields: a campaign ZIP or the user's own MP3.
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard webView === web, frame.isMainFrame, FamilyShowbox.isPanelURL(frame.request.url),
              let window = view.window else { completionHandler(nil); return }
        let dialog = NSOpenPanel()
        dialog.allowedContentTypes = [.zip, .mp3]
        dialog.beginSheetModal(for: window) { answer in completionHandler(answer == .OK ? dialog.urls : nil) }
    }

    // Only the panel page itself may load; news sources open in the browser, other links are refused.
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.targetFrame == nil, navigationAction.navigationType == .linkActivated,
           let url = navigationAction.request.url, FamilyShowbox.isFamilySource(url) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(FamilyShowbox.isPanelURL(navigationAction.request.url) ? .allow : .cancel)
    }
}

// A panel can only read its own continuation and mark the next chapter.
// No URLs, file names, user content or app launches are accepted from JavaScript.
@MainActor
private final class StoryChapter: NSObject, WKScriptMessageHandlerWithReply {
    let product: String
    let owns: (WKScriptMessage) -> Bool
    init(_ product: String, owns: @escaping (WKScriptMessage) -> Bool) {
        self.product = product
        self.owns = owns
    }

    func userContentController(_ controller: WKUserContentController,
                               didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        let routes = ["kirabridge":"threaddesk", "threaddesk":"kiros", "kiros":"tollgate",
                      "tollgate":"4allpass", "4allpass":"agent-authority", "agent-authority":"blockdesign"]
        guard message.frameInfo.isMainFrame, owns(message),
              let target = routes[product], let op = message.body as? String else {
            replyHandler(false, nil)
            return
        }
        let base = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/KirasShowbox")
        do {
            if op == "complete" {
                try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
                try Data(UUID().uuidString.utf8).write(to: base.appendingPathComponent(target), options: .atomic)
                replyHandler(true, nil)
                return
            }
            if op == "read" {
                let file = try FileHandle(forReadingFrom: base.appendingPathComponent(product))
                defer { try? file.close() }
                let data = try file.read(upToCount: 37) ?? Data()
                if let token = String(data: data, encoding: .utf8), token.count <= 36,
                   !token.isEmpty, token.allSatisfy({ $0.isHexDigit || $0 == "-" }) {
                    replyHandler(token, nil)
                    return
                }
            }
        } catch { /* No pending chapter or local storage unavailable. */ }
        replyHandler(false, nil)
    }
}
