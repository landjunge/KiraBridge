import AppKit
import UniformTypeIdentifiers
@preconcurrency import WebKit

/// A dedicated Showbox document used by both native hosts. Its configuration
/// deliberately uses a fresh user-content controller with only the fixed chapter marker.
@MainActor
final class FamilyShowboxSurface: NSObject, WKNavigationDelegate, WKUIDelegate {
    let view: WKWebView
    private let address: URL
    private var language: String
    private var theme: String
    private var chooser: NSOpenPanel?

    init?(channel: FamilyShowboxChannel, origin: URL, store: WKWebsiteDataStore,
          language: String, theme: String) {
        guard let address = channel.address(origin: origin, language: language, theme: theme) else { return nil }
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = store
        configuration.userContentController = WKUserContentController()
        configuration.userContentController.addScriptMessageHandler(StoryChapter(channel.workspace.rawValue) { message in
            message.webView?.url == address && message.frameInfo.request.url == address
        }, contentWorld: .page, name: "storyChapter")
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        configuration.mediaTypesRequiringUserActionForPlayback = []
        self.address = address
        self.language = language
        self.theme = theme
        view = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        view.isHidden = true
        view.navigationDelegate = self
        view.uiDelegate = self
        view.load(URLRequest(url: address))
    }

    func setShown(_ shown: Bool) {
        view.isHidden = !shown
        if !shown { chooser?.cancel(nil) }
    }

    func setAppearance(language: String, theme: String) {
        self.language = language
        self.theme = theme
        sendAppearance()
    }

    func remove() {
        setShown(false)
        view.stopLoading()
        view.navigationDelegate = nil
        view.uiDelegate = nil
        view.removeFromSuperview()
    }

    private func sendAppearance() {
        guard view.url == address, !view.isLoading else { return }
        view.callAsyncJavaScript("window.updateFamilyShowbox?.(language, mode);",
            arguments: ["language": language, "mode": theme],
            in: nil, in: .page, completionHandler: nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === view else { return }
        sendAppearance()
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if webView === view, action.targetFrame == nil, action.navigationType == .linkActivated,
           let url = action.request.url, FamilyShowboxChannel.isFamilySource(url) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        let allowed = webView === view && FamilyShowboxChannel.permitsNavigation(
            to: action.request.url, ownedAddress: address, mainFrame: action.targetFrame?.isMainFrame == true)
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard webView === view, frame.isMainFrame, frame.request.url == address, view.url == address,
              !view.isHiddenOrHasHiddenAncestor, let window = view.window,
              window.isVisible, !window.isMiniaturized, chooser == nil
        else { completionHandler(nil); return }
        let dialog = NSOpenPanel()
        chooser = dialog
        dialog.canChooseFiles = true
        dialog.canChooseDirectories = false
        dialog.allowsMultipleSelection = false
        dialog.allowedContentTypes = [.zip, .mp3]
        dialog.beginSheetModal(for: window) { [weak self, weak window] answer in
            defer { self?.chooser = nil }
            guard let self, let window, self.view.window === window, window.isVisible, !window.isMiniaturized,
                  self.view.url == self.address, !self.view.isHiddenOrHasHiddenAncestor,
                  answer == .OK
            else { completionHandler(nil); return }
            completionHandler(dialog.urls)
        }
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
