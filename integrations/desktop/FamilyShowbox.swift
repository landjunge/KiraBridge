import AppKit
import UniformTypeIdentifiers
import WebKit

// Family design (work plan 7bb627e45ec3, overall design ID d08b73529010, #811):
// each Family sidebar can show two tabs directly under the header, its regular
// content and the Showbox player. The player is the console's /showbox-panel page
// (anonymous, read-only feed access), loaded only while its tab is selected and
// visible.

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

    static func enabledKey(_ side: ShowboxSide) -> String { "family.showbox.\(side.rawValue).enabled" }
    static func selectedKey(_ side: ShowboxSide) -> String { "family.showbox.\(side.rawValue).selected" }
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
    private let tabs = NSSegmentedControl()
    private var web: WKWebView?
    private(set) var appName = "kirabridge"
    private(set) var showboxSelected: Bool
    private(set) var tabsVisible: Bool
    private var panelVisible = true
    private var container: ShowboxContainerView { view as! ShowboxContainerView }

    /// True while the player page is loaded (for tests and diagnostics).
    var playerLoaded: Bool { web != nil }
    var playerURL: URL? { web?.url ?? pendingURL }
    private var pendingURL: URL?

    init(side: ShowboxSide, content: NSViewController, regularTitleKey: String, preferences: UserDefaults?) {
        self.side = side
        self.content = content
        self.regularTitleKey = regularTitleKey
        self.preferences = preferences
        tabsVisible = preferences?.object(forKey: FamilyShowbox.enabledKey(side)) as? Bool ?? true
        showboxSelected = tabsVisible && (preferences?.object(forKey: FamilyShowbox.selectedKey(side)) as? Bool ?? true)
        super.init(nibName: nil, bundle: nil)
        addChild(content)
    }

    required init?(coder: NSCoder) { nil }

    override func loadView() {
        let root = ShowboxContainerView()
        view = root
        root.addSubview(content.view)
        tabs.segmentCount = 2
        tabs.trackingMode = .selectOne
        tabs.segmentStyle = .texturedSquare
        tabs.segmentDistribution = .fillEqually
        tabs.selectedSegmentBezelColor = Bundle.main.bundleIdentifier == "de.netzwerkpunkt.kiros" ? Palette.kirosBrand : Palette.brand
        tabs.target = self
        tabs.action = #selector(tabChanged)
        tabs.identifier = NSUserInterfaceItemIdentifier("FamilyShowboxTabs.\(side.rawValue)")
        root.addSubview(tabs)
        root.onLayout = { [weak self] in self?.arrange() }
        root.onVisibility = { [weak self] visible in self?.setPanelVisible(visible) }
        localize()
        refresh()
    }

    private func arrange() {
        let bounds = container.bounds
        let row = tabsVisible ? FamilyLayout.tabBarHeight : 0
        tabs.isHidden = !tabsVisible
        tabs.frame = NSRect(x: FamilyLayout.pad, y: 4, width: max(0, bounds.width - 2 * FamilyLayout.pad),
                            height: max(0, row - 8))
        let area = NSRect(x: 0, y: row, width: bounds.width, height: max(0, bounds.height - row))
        content.view.frame = area
        web?.frame = area
    }

    func localize() {
        guard isViewLoaded else { return }
        tabs.setLabel(L(regularTitleKey), forSegment: 0)
        tabs.setLabel(L(side.tabKey), forSegment: 1)
        tabs.setAccessibilityLabel(L(side.tabKey))
        updateAppearance()
    }

    /// Hosts switch between the Bridge and KirOS panels; each has its own campaigns.
    func setApp(_ name: String) {
        guard name != appName else { return }
        appName = name
        if web != nil { unloadPlayer(); refresh() }
    }

    func setTabsVisible(_ visible: Bool) {
        guard visible != tabsVisible else { return }
        tabsVisible = visible
        preferences?.set(visible, forKey: FamilyShowbox.enabledKey(side))
        if !visible { select(showbox: false) }
        refresh()
    }

    func select(showbox: Bool) {
        let wanted = showbox && tabsVisible
        guard wanted != showboxSelected else { return }
        showboxSelected = wanted
        preferences?.set(wanted, forKey: FamilyShowbox.selectedKey(side))
        refresh()
    }

    @objc private func tabChanged() { select(showbox: tabs.selectedSegment == 1) }

    private func setPanelVisible(_ visible: Bool) {
        guard visible != panelVisible else { return }
        panelVisible = visible
        refresh()
    }

    /// Keeps tab state, content and player in step; the player exists only while shown.
    private func refresh() {
        guard isViewLoaded else { return }
        tabs.selectedSegment = showboxSelected ? 1 : 0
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
        if let url, !Self.suppressLoading { page.load(URLRequest(url: url)) }
    }

    private func unloadPlayer() {
        guard let page = web else { return }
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
