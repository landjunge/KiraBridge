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
        var directory: URL? = nil
    }

    struct Prepared {
        let command: Command
        var bridgeSessionID: String? = nil
        var reportStart: ((pid_t, UInt64, @escaping (Bool) -> Void) -> Void)? = nil
        var release: ((@escaping (Int32) -> Void) -> Void)? = nil
    }

    struct LaunchFailure: Error {
        let message: String
        var cleanupUnconfirmed = false
    }

    let view: WKWebView
    let sessionID = UUID()
    private(set) var bridgeSessionID: String?
    var onProcessConfirmed: (() -> Void)?
    private var confirmedBirth: UInt64?
    var processConfirmed: Bool {
        guard bridgeSessionID != nil else { return true }
        guard let session, let confirmedBirth else { return false }
        return family_pty_birth(session) == confirmedBirth
    }
    var processID: pid_t? {
        guard let session else { return nil }
        let pid = family_pty_pid(session)
        return pid > 0 ? pid : nil
    }

    private let document: URL
    private let prepare: (@escaping (Result<Prepared, LaunchFailure>) -> Void) -> Void
    private let verifyStart: () -> Bool
    private let startSurface: ((WKWebView) -> Bool)?
    private let allowsInput: () -> Bool
    private let localize: (String) -> String
    private var session: OpaquePointer?
    private var release: ((@escaping (Int32) -> Void) -> Void)?
    private var timer: Timer?
    private var ready = false
    private var closed = false
    private var preparing = false
    private var disposing = false
    private var onClosed: [(Int32) -> Void] = []
    private var closureStatus: Int32 = 0
    private var outputInFlight = false
    private var input = Data()
    private var columns: UInt16 = 80
    private var rows: UInt16 = 24
    var onFailure: (() -> Void)?
    var onExit: ((String) -> Void)?
    var onStart: (() -> Void)?
    var onCleanupFailure: (() -> Void)?
    private(set) var exitMessage: String?

    convenience init(document: URL, command: Command, verifyStart: @escaping () -> Bool = { true }) {
        self.init(document: document, verifyStart: verifyStart) { done in
            done(.success(.init(command: command)))
        }
    }

    init(document: URL, verifyStart: @escaping () -> Bool,
         allowsInput: @escaping () -> Bool = { true }, localize: @escaping (String) -> String = { $0 },
         startSurface: ((WKWebView) -> Bool)? = nil,
         prepare: @escaping (@escaping (Result<Prepared, LaunchFailure>) -> Void) -> Void) {
        self.document = document.resolvingSymlinksInPath()
        self.prepare = prepare
        self.verifyStart = verifyStart
        self.startSurface = startSurface
        self.allowsInput = allowsInput
        self.localize = localize
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        view = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        view.configuration.userContentController.add(Handler(owner: self), name: "familyTerminal")
        view.navigationDelegate = self
        view.setAccessibilityLabel("KirOS")
    }

    deinit {
        timer?.invalidate()
        if let session {
            FamilyTerminal.reap(session, release: release) { _ in }
        }
    }

    func show(focus: Bool = true) {
        if view.url == nil && !view.isLoading && !closed {
            view.loadFileURL(document, allowingReadAccessTo: document.deletingLastPathComponent())
        }
        if focus { view.window?.makeFirstResponder(view) }
    }

    // Transferring the retained view is independent of closing the owned child.
    func close(onClosed callback: ((Int32) -> Void)? = nil) {
        if let callback { onClosed.append(callback) }
        closed = true
        timer?.invalidate()
        timer = nil
        if let session {
            self.session = nil
            let release = self.release
            self.release = nil
            disposing = true
            FamilyTerminal.reap(session, release: release) { [self] status in didClose(status) }
        } else if !preparing && !disposing {
            didClose(closureStatus)
        }
    }

    private static func reap(_ session: OpaquePointer, release: ((@escaping (Int32) -> Void) -> Void)?,
                             completion: @escaping (Int32) -> Void) {
        let address = UInt(bitPattern: session)
        DispatchQueue.global(qos: .utility).async {
            var handle = OpaquePointer(bitPattern: address)
            let error = family_pty_close(&handle, nil)
            DispatchQueue.main.async {
                if error == 0, let release { release(completion) }
                else { completion(error) }
            }
        }
    }

    private func cleanPrepared(_ prepared: Prepared) {
        guard let release = prepared.release else { didClose(0); return }
        disposing = true
        release { [self] status in didClose(status) }
    }

    private func didClose(_ status: Int32) {
        disposing = false
        if status != 0 && closureStatus == 0 { onCleanupFailure?() }
        closureStatus = status
        let callbacks = onClosed
        onClosed.removeAll()
        callbacks.forEach { $0(status) }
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
                  session != nil, allowsInput(), let data = text.data(using: .utf8), data.count <= 65536 {
            guard input.count <= 65536 - data.count else { return }
            input.append(data)
        } else if body.count == 2, let cols = body["cols"] as? Int, let rows = body["rows"] as? Int,
                  (2...1000).contains(cols), (2...1000).contains(rows) {
            columns = UInt16(cols)
            self.rows = UInt16(rows)
            if let session { _ = family_pty_resize(session, columns, self.rows) }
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

    private var hasVisibleStartSurface: Bool {
        if let startSurface { return startSurface(view) }
        guard let window = view.window else { return false }
        return NSApp.isActive && window.isKeyWindow && window.isOnActiveSpace
            && window.isVisible && !window.isMiniaturized
            && !view.isHiddenOrHasHiddenAncestor && !view.visibleRect.isEmpty
    }

    private func start() {
        guard hasVisibleStartSurface else { finish("family.kirosVisibleStartRequired"); return }
        guard verifyStart() else { finish("family.kirosInstallUnavailable"); return }
        preparing = true
        prepare { [self] result in
            preparing = false
            switch result {
            case .success(let prepared):
                guard !closed else { cleanPrepared(prepared); return }
                guard hasVisibleStartSurface else {
                    cleanPrepared(prepared)
                    finish("family.kirosVisibleStartRequired")
                    return
                }
                guard verifyStart() else {
                    cleanPrepared(prepared)
                    finish("family.kirosInstallUnavailable")
                    return
                }
                start(prepared)
            case .failure(let failure):
                if closed { didClose(failure.cleanupUnconfirmed ? EIO : 0) }
                else {
                    if failure.cleanupUnconfirmed { didClose(EIO) }
                    finish(failure.message)
                }
            }
        }
    }

    private func start(_ prepared: Prepared) {
        let command = prepared.command
        let arguments = [command.executable.path] + command.arguments
        var owned: OpaquePointer?
        let error = withCStringArray(arguments) { argv in
            func launch(_ env: UnsafePointer<UnsafeMutablePointer<CChar>?>?) -> Int32 {
                if let directory = command.directory {
                    return family_pty_start_in_directory(&owned, command.launcher.path,
                        command.executable.path, argv, env, directory.path, columns, rows)
                }
                return family_pty_start(&owned, command.launcher.path,
                    command.executable.path, argv, env, columns, rows)
            }
            guard let environment = command.environment else { return launch(nil) }
            let entries = environment.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }
            return withCStringArray(entries, launch)
        }
        guard error == 0, let owned else {
            cleanPrepared(prepared)
            finish("family.kirosExecFailed")
            return
        }
        release = prepared.release
        bridgeSessionID = prepared.bridgeSessionID
        session = owned
        // Only this successful spawn may publish. Reattachment and redraw never retry.
        if let report = prepared.reportStart, let pid = processID, let bridge = bridgeSessionID {
            let birth = family_pty_birth(owned)
            report(pid, birth) { [weak self] confirmed in
                guard confirmed, birth > 0, let self, !self.closed, let current = self.session,
                      self.bridgeSessionID == bridge, self.processID == pid,
                      family_pty_birth(current) == birth else { return }
                self.confirmedBirth = birth
                self.onProcessConfirmed?()
            }
        }
        let timer = Timer(timeInterval: 0.02, repeats: true) { [weak self] _ in self?.pump() }
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
        onStart?()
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
        if !allowsInput() { input.removeAll() }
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
                                 arguments: ["message": localize(key)], in: nil, in: .page,
                                 completionHandler: nil)
        onExit?(key)
    }

    private func fail() {
        close()
        onFailure?()
    }
}
