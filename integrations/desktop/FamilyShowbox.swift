import AppKit
import UniformTypeIdentifiers
@preconcurrency import WebKit

/// The regular AppKit sidebar and the Showbox share one column and retain
/// their own data. This WebView has no privileged console message handlers.
final class FamilyShowboxSideController: NSViewController, WKNavigationDelegate, WKUIDelegate {
    let regular: NSViewController
    private let side: String
    private let preferences: UserDefaults
    private let store: WKWebsiteDataStore
    private let origin: URL
    private let tabs = NSSegmentedControl()
    private let connecting = wrapping("")
    private var consoleReady = false
    private var webViews: [String: WKWebView] = [:]
    private var endpoints: [String: URL] = [:]
    private var app = "kirabridge"
    private var theme: String

    init(regular: NSViewController, side: String, preferences: UserDefaults,
         store: WKWebsiteDataStore, theme: String,
         origin: URL = URL(string: "http://127.0.0.1:8766")!) {
        self.regular = regular
        self.side = side
        self.preferences = preferences
        self.store = store
        self.theme = theme
        self.origin = origin
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    private func key(_ suffix: String) -> String { "family.showbox.\(app).\(side).\(suffix)" }

    var enabled: Bool { preferences.object(forKey: key("visible")) as? Bool ?? true }
    private var showing: Bool { enabled && preferences.bool(forKey: key("open")) }

    func setEnabled(_ value: Bool) {
        preferences.set(value, forKey: key("visible"))
        if !value {
            preferences.set(false, forKey: key("open"))
            webViews.removeValue(forKey: app)?.removeFromSuperview()
            endpoints.removeValue(forKey: app)
        }
        update()
    }

    func switchWorkspace(_ id: String) {
        app = id
        update()
    }

    override func loadView() {
        let root = LayoutView()
        root.color = Palette.surface
        addChild(regular)
        root.addSubview(regular.view)
        tabs.segmentCount = 2
        tabs.trackingMode = .selectOne
        tabs.segmentStyle = .rounded
        tabs.controlSize = .small
        tabs.target = self
        tabs.action = #selector(selectTab)
        root.addSubview(tabs)
        root.addSubview(connecting)
        root.arrange = { [weak self] rect in self?.arrange(rect) }
        view = root
        update()
    }

    private func arrange(_ rect: NSRect) {
        let height: CGFloat = enabled ? 32 : 0
        tabs.frame = NSRect(x: 8, y: 3, width: max(0, rect.width - 16), height: 24)
        let content = NSRect(x: 0, y: height, width: rect.width, height: max(0, rect.height - height))
        regular.view.frame = content
        connecting.frame = NSRect(x: 12, y: content.minY + 10, width: max(0, content.width - 24), height: 50)
        for web in webViews.values { web.frame = content }
    }

    func localize() { update() }

    func localConsoleReady() {
        consoleReady = true
        update()
    }

    func setTheme(_ value: String) {
        theme = value
        sendAppearance()
    }

    @objc private func selectTab() {
        preferences.set(tabs.selectedSegment == 1, forKey: key("open"))
        update()
    }

    private func update() {
        guard isViewLoaded else { return }
        let kirOS = app == "kiros", left = side == "links"
        let regularTitle = left ? (kirOS ? "showbox.kirosTeams" : "family.processes") : "family.details"
        tabs.setLabel(L(regularTitle), forSegment: 0)
        tabs.setLabel(L(left ? "showbox.left" : "showbox.right"), forSegment: 1)
        tabs.setAccessibilityLabel(L(left ? "toolbar.sidebar" : "toolbar.inspector"))
        tabs.isHidden = !enabled
        tabs.selectedSegment = showing ? 1 : 0
        regular.view.isHidden = showing
        connecting.stringValue = L("showbox.connecting")
        connecting.isHidden = !showing || consoleReady
        if enabled && consoleReady && webViews[app] == nil { createSurface() }
        for (product, web) in webViews { web.isHidden = !showing || product != app }
        sendAppearance()
        view.needsLayout = true
    }

    private func createSurface() {
        guard var url = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { return }
        url.path = "/showbox-panel"
        url.queryItems = [URLQueryItem(name: "app", value: app), URLQueryItem(name: "seite", value: side),
                          URLQueryItem(name: "lang", value: FamilyLocalization.language),
                          URLQueryItem(name: "theme", value: theme)]
        guard let address = url.url else { return }
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = store
        configuration.mediaTypesRequiringUserActionForPlayback = []
        let web = WKWebView(frame: .zero, configuration: configuration)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.isHidden = !showing
        view.addSubview(web)
        webViews[app] = web
        endpoints[app] = address
        web.load(URLRequest(url: address))
    }

    private func ownedAddress(_ webView: WKWebView) -> URL? {
        webViews.first(where: { $0.value === webView }).flatMap { endpoints[$0.key] }
    }

    private func sendAppearance() {
        for web in webViews.values where web.url == ownedAddress(web) && !web.isLoading {
            web.callAsyncJavaScript("window.updateFamilyShowbox?.(language, mode);",
                arguments: ["language": FamilyLocalization.language, "mode": theme],
                in: nil, in: .page, completionHandler: nil)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        sendAppearance()
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.targetFrame?.isMainFrame == true &&
                        action.request.url == ownedAddress(webView) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, frame.request.url == ownedAddress(webView), !webView.isHidden,
              let window = view.window else { completionHandler(nil); return }
        let dialog = NSOpenPanel()
        dialog.canChooseFiles = true
        dialog.canChooseDirectories = false
        dialog.allowsMultipleSelection = false
        dialog.allowedContentTypes = [.zip]
        dialog.beginSheetModal(for: window) { answer in
            completionHandler(answer == .OK ? dialog.urls : nil)
        }
    }
}
