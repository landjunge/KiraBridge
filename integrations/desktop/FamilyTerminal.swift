import AppKit
import Darwin
@preconcurrency import WebKit

/// Owned by one retained Family center. WebKit never chooses the executable,
/// environment, working directory, or process identity.
final class FamilyTerminal: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    struct Command {
        let launcher: URL
        let executable: URL
        let arguments: [String]
        let environment: [String: String]?
    }

    let view: WKWebView
    private let document: URL
    private let command: Command
    private let verifyStart: () -> Bool
    private var session: OpaquePointer?
    private var timer: Timer?
    private var ready = false
    private var closed = false
    private var outputInFlight = false
    private var input = Data()
    var onFailure: (() -> Void)?
    var onExit: ((String) -> Void)?
    private(set) var exitMessage: String?

    init(document: URL, command: Command, verifyStart: @escaping () -> Bool = { true }) {
        self.document = document.resolvingSymlinksInPath()
        self.command = command
        self.verifyStart = verifyStart
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        view = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        view.configuration.userContentController.add(Handler(owner: self), name: "familyTerminal")
        view.navigationDelegate = self
        view.setAccessibilityLabel("KirOS")
    }

    deinit { close() }

    func show() {
        if view.url == nil && !view.isLoading {
            view.loadFileURL(document, allowingReadAccessTo: document.deletingLastPathComponent())
        }
        view.window?.makeFirstResponder(view)
    }

    // The content controller keeps this view and child alive on switches.
    func close(onClosed: ((Int32) -> Void)? = nil) {
        closed = true
        timer?.invalidate()
        timer = nil
        guard let session else { onClosed?(0); return }
        self.session = nil
        let address = UInt(bitPattern: session)
        DispatchQueue.global(qos: .utility).async {
            var handle = OpaquePointer(bitPattern: address)
            let error = family_pty_close(&handle, nil)
            if let onClosed { DispatchQueue.main.async { onClosed(error) } }
        }
    }

    private final class Handler: NSObject, WKScriptMessageHandler {
        weak var owner: FamilyTerminal?
        init(owner: FamilyTerminal) { self.owner = owner }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            owner?.userContentController(controller, didReceive: message)
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard !closed, message.frameInfo.isMainFrame,
              message.frameInfo.request.url == document,
              let body = message.body as? [String: Any] else { return }
        if body.count == 1, body["ready"] as? Bool == true, !ready {
            ready = true
            start()
        } else if body.count == 1, let text = body["input"] as? String,
                  session != nil, let data = text.data(using: .utf8), data.count <= 65536 {
            guard input.count <= 65536 - data.count else { return }
            input.append(data)
        } else if body.count == 2, let cols = body["cols"] as? Int, let rows = body["rows"] as? Int,
                  (2...1000).contains(cols), (2...1000).contains(rows), let session {
            _ = family_pty_resize(session, UInt16(cols), UInt16(rows))
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigation: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(!closed && !ready && navigation.targetFrame?.isMainFrame == true &&
                        navigation.request.url == document ? .allow : .cancel)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { fail() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) { fail() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { fail() }

    private func start() {
        let arguments = [command.executable.path] + command.arguments
        guard verifyStart() else { finish("family.kirosInstallUnavailable"); return }
        var owned: OpaquePointer?
        let error = withCStringArray(arguments) { argv in
            if let environment = command.environment {
                let entries = environment.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }
                return withCStringArray(entries) { env in
                    family_pty_start(&owned, command.launcher.path, command.executable.path, argv, env, 80, 24)
                }
            }
            return family_pty_start(&owned, command.launcher.path, command.executable.path, argv, nil, 80, 24)
        }
        guard error == 0, let owned else { finish("family.kirosExecFailed"); return }
        session = owned
        let timer = Timer(timeInterval: 0.02, repeats: true) { [weak self] _ in self?.pump() }
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    private func withCStringArray(_ strings: [String], _ use: (UnsafePointer<UnsafeMutablePointer<CChar>?>) -> Int32) -> Int32 {
        let values = strings.map { strdup($0) }
        defer { values.forEach { free($0) } }
        guard values.allSatisfy({ $0 != nil }) else { return ENOMEM }
        return (values + [nil]).withUnsafeBufferPointer { use($0.baseAddress!) }
    }

    private func pump() {
        guard let session else { return }
        let fd = family_pty_master(session)
        if !input.isEmpty {
            let count = input.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) }
            if count > 0 { input.removeFirst(count) }
            else if count < 0 && errno != EAGAIN && errno != EINTR { input.removeAll() }
        }
        guard !outputInFlight else { return }
        var buffer = [UInt8](repeating: 0, count: 16384)
        let count = read(fd, &buffer, buffer.count)
        if count > 0 {
            outputInFlight = true
            view.callAsyncJavaScript("return await window.writeTerminal(bytes);",
                arguments: ["bytes": Data(buffer.prefix(count)).base64EncodedString()],
                in: nil, in: .page) { [weak self] result in
                self?.outputInFlight = false
                if case .failure = result { self?.fail() }
            }
        } else if count == 0 || (errno != EAGAIN && errno != EINTR) {
            var status: Int32 = 0
            let result = family_pty_poll_exit(session, &status)
            if result != EAGAIN {
                // Darwin wait status: low seven bits are the terminating
                // signal, upper byte is the normal exit code.
                let code = status & 0x7f == 0 ? (status >> 8) & 0xff : -1
                if result != 0 || code == 126 || code == 127 {
                    finish("family.kirosExecFailed")
                } else {
                    finish(code == 0 ? "family.kirosEnded" : "family.kirosChildFailed")
                }
            }
        }
    }

    private func finish(_ key: String) {
        close()
        exitMessage = key
        view.callAsyncJavaScript("window.finishTerminal(message);",
                                 arguments: ["message": L(key)], in: nil, in: .page,
                                 completionHandler: nil)
        onExit?(key)
    }

    private func fail() {
        close()
        onFailure?()
    }
}
