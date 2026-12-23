import AppKit
@preconcurrency import WebKit

@MainActor private var protocolWindow: TauriProtocolWindow?
private let consoleOrigin = "http://127.0.0.1:8766"
private let protocolURL = URL(string: consoleOrigin + "/protocol")!
private let revocationMessage = "protocolSessionEnded"

@MainActor
private final class TauriProtocolWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    weak var owner: WKWebView?
    private let window: NSWindow
    private let view: WKWebView

    init(owner: WKWebView) {
        self.owner = owner
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = owner.configuration.websiteDataStore
        configuration.applicationNameForUserAgent = "KiraBridgeDesktop"
        view = WKWebView(frame: .zero, configuration: configuration)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 750),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = "KiraBridge · Protokoll"
        window.minSize = NSSize(width: 820, height: 620)
        window.contentView = view
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        view.navigationDelegate = self
        view.uiDelegate = self
        if let ownerWindow = owner.window {
            NotificationCenter.default.addObserver(self, selector: #selector(ownerWillClose(_:)),
                                                   name: NSWindow.willCloseNotification, object: ownerWindow)
        }
        // The fresh controller has no Wry or Tauri handlers. Its revocation
        // message can dismiss this exact log when the shared session ends.
        let scripts = view.configuration.userContentController
        ProtocolExport.install(on: view)
        scripts.add(self, name: revocationMessage)
        scripts.addUserScript(WKUserScript(source: """
            if (location.href === '\(protocolURL.absoluteString)') {
                const end = () => window.webkit.messageHandlers.\(revocationMessage).postMessage(null);
                window.addEventListener('storage', event => {
                    if (event.storageArea === localStorage && (event.key === null || event.key === 'kirabridge.session')) end();
                });
                window.addEventListener('kirabridge-protocol-session-ended', end);
            }
            """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func show() {
        view.load(URLRequest(url: protocolURL))
        window.deminiaturize(nil)
        window.makeKeyAndOrderFront(nil)
    }

    func close() { window.close() }

    @objc private func ownerWillClose(_ notification: Notification) { close() }

    func windowWillClose(_ notification: Notification) {
        NotificationCenter.default.removeObserver(self)
        view.stopLoading()
        view.configuration.userContentController.removeScriptMessageHandler(forName: revocationMessage)
        if protocolWindow === self { protocolWindow = nil }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == revocationMessage, message.body is NSNull,
              message.webView === view, message.frameInfo.isMainFrame,
              message.frameInfo.request.url == protocolURL, view.url == protocolURL else { return }
        close()
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        if action.targetFrame?.isMainFrame == true, url == protocolURL, action.request.httpMethod == "GET" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if action.sourceFrame.isMainFrame, action.targetFrame?.isMainFrame == true,
               action.navigationType == .linkActivated, url?.absoluteString == consoleOrigin + "/" {
                owner?.window?.makeKeyAndOrderFront(nil)
            }
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.isForMainFrame && response.response.url == protocolURL ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }
}

@MainActor
@_cdecl("kirabridge_tauri_protocol_open")
public func openKiraBridgeTauriProtocol(_ console: UnsafeMutableRawPointer) {
    guard let owner = productConsole(console), let url = owner.url, !owner.isLoading,
          FamilyShowboxChannel.ownsProductionConsole(url) else { return }
    if let current = protocolWindow, current.owner === owner {
        current.show()
        return
    }
    protocolWindow?.close()
    let log = TauriProtocolWindow(owner: owner)
    protocolWindow = log
    log.show()
}

@MainActor
@_cdecl("kirabridge_tauri_protocol_close")
public func closeKiraBridgeTauriProtocol(_ console: UnsafeMutableRawPointer) {
    guard let owner = productConsole(console), let log = protocolWindow, log.owner === owner else { return }
    log.close()
}
