import AppKit
import CryptoKit
import Darwin
@preconcurrency import WebKit

private final class FamilyTerminalWebView: WKWebView {
    var pasteText: ((String) -> Void)?
    var readClipboard: () -> String? = { NSPasteboard.general.string(forType: .string) }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        let modifiers = event.modifierFlags.intersection([.command, .control, .option, .shift])
        if modifiers == .command, event.charactersIgnoringModifiers?.lowercased() == "v",
           let pasteText {
            if let text = readClipboard() { pasteText(text) }
            return true
        }
        return super.performKeyEquivalent(with: event)
    }
}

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

    struct InboxMessage: Codable, Equatable {
        let id: String
        let sender: String
        let body: String
        let acknowledged: Bool
        let fresh: Bool
    }

    struct InboxFrame: Decodable {
        let session: String
        let messages: [InboxMessage]
    }

    struct Prepared {
        let command: Command
        var bridgeSessionID: String? = nil
        var reportStart: ((pid_t, UInt64, @escaping (Bool) -> Void) -> Void)? = nil
        var inspectWorkerInput: (([String: String], @escaping (Bool) -> Void) -> Void)? = nil
        var controlSocket: String? = nil
        var allowsModelPickerKeys = true
        var allowsClaudeSessionModelKey = false
        var claimWorkerTurn: ((String, @escaping (Bool) -> Void) -> Void)? = nil
        var readInbox: ((@escaping (InboxFrame?) -> Void) -> Void)? = nil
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
    private let allowsTerminalControl: () -> Bool
    private let allowsWorkerInbox: () -> Bool
    private let localize: (String) -> String
    private var session: OpaquePointer?
    private var originalBirth: UInt64 = 0

    private func acceptsInput(_ child: OpaquePointer) -> Bool {
        guard allowsInput(), session == child, originalBirth != 0 else { return false }
        return family_pty_birth(child) == originalBirth
    }

    private var release: ((@escaping (Int32) -> Void) -> Void)?
    private var timer: Timer?
    private var ready = false
    private var closed = false
    private var preparing = false
    private var disposing = false
    private var onClosed: [(Int32) -> Void] = []
    private var closureStatus: Int32 = 0
    private var outputInFlight = false
    private var readInbox: ((@escaping (InboxFrame?) -> Void) -> Void)?
    private var allowsModelPickerKeys = true
    private var allowsClaudeSessionModelKey = false
    private var inspectWorkerInput: (([String: String], @escaping (Bool) -> Void) -> Void)?
    private var claimWorkerTurn: ((String, @escaping (Bool) -> Void) -> Void)?
    private var controlSocket: KirOSTerminalSocket?
    private var handoffInFlight = false
    private var notifiedMessages: Set<String> = []
    private var lastVerifiedDraft: String?
    private var userInputRevision: UInt64 = 0
    private var lastModelKeyOutputRevision: UInt64?
    private var outputRevision: UInt64 = 0
    private var inboxReadInFlight = false
    private var nextInboxRead: TimeInterval = 0
    private var renderedInbox: [InboxMessage] = []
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
         allowsWorkerInbox: @escaping () -> Bool = { false },
         allowsTerminalControl: @escaping () -> Bool = { false },
         readClipboard: (() -> String?)? = nil,
         prepare: @escaping (@escaping (Result<Prepared, LaunchFailure>) -> Void) -> Void) {
        self.document = document.resolvingSymlinksInPath()
        self.prepare = prepare
        self.verifyStart = verifyStart
        self.startSurface = startSurface
        self.allowsInput = allowsInput
        self.allowsWorkerInbox = allowsWorkerInbox
        self.allowsTerminalControl = allowsTerminalControl
        self.localize = localize
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let terminalView = FamilyTerminalWebView(frame: .zero, configuration: configuration)
        view = terminalView
        super.init()
        if let readClipboard { terminalView.readClipboard = readClipboard }
        terminalView.pasteText = { [weak self] text in self?.pasteFromClipboard(text) }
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
        if focus {
            guard let window = view.window, window.makeFirstResponder(view),
                  familyTerminalHasFocus(view, in: window) else { return }
            if ready { view.evaluateJavaScript("terminal.focus()", completionHandler: nil) }
        }
    }

    private func pasteFromClipboard(_ text: String) {
        guard !closed, session != nil, allowsInput(), text.utf8.count <= 65536 else { return }
        view.callAsyncJavaScript("window.pasteTerminal(text);", arguments: ["text": text],
                                 in: nil, in: .page, completionHandler: nil)
    }

    // Transferring the retained view is independent of closing the owned child.
    func close(onClosed callback: ((Int32) -> Void)? = nil) {
        if let callback { onClosed.append(callback) }
        closed = true
        controlSocket?.close()
        controlSocket = nil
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
            if familyTerminalHasFocus(view, in: view.window) {
                view.evaluateJavaScript("terminal.focus()", completionHandler: nil)
            }
            start()
        } else if body.count == 1, let text = body["input"] as? String,
                  let session, acceptsInput(session), let data = text.data(using: .utf8), data.count <= 65536 {
            guard input.count <= 65536 - data.count else { return }
            lastVerifiedDraft = nil
            userInputRevision &+= 1
            input.append(data)
        } else if body.count == 2, let cols = body["cols"] as? Int, let rows = body["rows"] as? Int,
                  (2...1000).contains(cols), (2...1000).contains(rows) {
            outputRevision &+= 1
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
        readInbox = prepared.readInbox
        inspectWorkerInput = prepared.inspectWorkerInput
        allowsModelPickerKeys = prepared.allowsModelPickerKeys
        allowsClaudeSessionModelKey = prepared.allowsClaudeSessionModelKey
        claimWorkerTurn = prepared.claimWorkerTurn
        bridgeSessionID = prepared.bridgeSessionID
        originalBirth = family_pty_birth(owned)
        session = owned
        // Only this successful spawn may publish. Reattachment and redraw never retry.
        if let report = prepared.reportStart, let pid = processID, let bridge = bridgeSessionID {
            let birth = family_pty_birth(owned)
            report(pid, birth) { [weak self] confirmed in
                guard confirmed, birth > 0, let self, !self.closed, let current = self.session,
                      self.bridgeSessionID == bridge, self.processID == pid,
                      family_pty_birth(current) == birth else { return }
                self.confirmedBirth = birth
                if let path = prepared.controlSocket {
                    self.controlSocket = try? KirOSTerminalSocket(path: path) { [weak self] request, deadline, reply in
                        guard let self else { reply(["error": "session_unavailable"]); return }
                        self.handleTerminalRequest(request, deadline, reply)
                    }
                }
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

    private var canShowInbox: Bool {
        guard !closed, allowsWorkerInbox(), allowsInput(), processConfirmed, bridgeSessionID != nil,
              let window = view.window, window.isVisible, !window.isMiniaturized else { return false }
        return !view.isHiddenOrHasHiddenAncestor && view.visibleRect.width > 0 && view.visibleRect.height > 0
    }

    private func refreshInbox() {
        let now = ProcessInfo.processInfo.systemUptime
        guard canShowInbox, !inboxReadInFlight, now >= nextInboxRead,
              let readInbox, let expectedSession = bridgeSessionID else { return }
        inboxReadInFlight = true
        readInbox { [weak self] frame in
            guard let self else { return }
            self.inboxReadInFlight = false
            self.nextInboxRead = ProcessInfo.processInfo.systemUptime + 3
            guard self.canShowInbox, self.bridgeSessionID == expectedSession, let frame,
                  frame.session == expectedSession else { return }
            self.notifyWorker(frame.messages)
            guard frame.messages != self.renderedInbox,
                  let bytes = try? JSONEncoder().encode(frame.messages),
                  let messages = try? JSONSerialization.jsonObject(with: bytes) else { return }
            self.view.callAsyncJavaScript(
                "window.showWorkerInbox(session, messages, title, confirmed, pending);",
                arguments: ["session": expectedSession, "messages": messages,
                            "title": self.localize("family.kirosWorkerInbox"),
                            "confirmed": self.localize("family.kirosWorkerInboxConfirmed"),
                            "pending": self.localize("family.kirosWorkerInboxPending")],
                in: nil, in: .page) { [weak self] result in
                if case .success = result { self?.renderedInbox = frame.messages }
            }
        }
    }

    private struct WorkerScreen {
        let text: String
        let bracketedPaste: Bool
        let applicationCursorKeys: Bool
        let openCodeModelHighlight: String?
        let revision: UInt64
    }

    private func workerScreen(allowed: () -> Bool, _ completed: @escaping (WorkerScreen?) -> Void) {
        guard allowed(), !outputInFlight else { completed(nil); return }
        let revision = outputRevision
        view.callAsyncJavaScript("return window.workerScreen();", arguments: [:], in: nil, in: .page) {
            [weak self] result in
            guard let self, self.outputRevision == revision, !self.outputInFlight,
                  case .success(let value) = result, let frame = value as? [String: Any],
                  let text = frame["text"] as? String, let bracketed = frame["bracketedPaste"] as? Bool
            else { completed(nil); return }
            completed(WorkerScreen(text: text, bracketedPaste: bracketed,
                                   applicationCursorKeys: frame["applicationCursorKeys"] as? Bool ?? false,
                                   openCodeModelHighlight: frame["openCodeModelHighlight"] as? String,
                                   revision: revision))
        }
    }

    private func notifyWorker(_ messages: [InboxMessage]) {
        guard let claimWorkerTurn,
              let message = messages.first(where: { $0.fresh && !notifiedMessages.contains($0.id) }),
              message.id.range(of: "^tm-[a-f0-9]{32}$", options: .regularExpression) != nil
        else { return }
        let prompt = "Read and ACK KiraBridge " + message.id + "."
        deliverInput(prompt, submit: true, timeout: 24, allowed: { self.canShowInbox },
                     authorize: { claimWorkerTurn(message.id, $0) },
                     attempted: { self.notifiedMessages.insert(message.id) }) { _ in }
    }

    private func deliverInput(
        _ text: String, submit: Bool, timeout: TimeInterval = 8, allowed: @escaping () -> Bool,
        authorize: @escaping (@escaping (Bool) -> Void) -> Void,
        attempted: @escaping () -> Void = {},
        completed: @escaping ([String: Any]) -> Void
    ) {
        guard !handoffInFlight, input.isEmpty, let inspectWorkerInput else {
            completed(["error": "session_busy"]); return
        }
        let userRevision = userInputRevision
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        handoffInFlight = true
        let finish: ([String: Any]) -> Void = { result in
            self.handoffInFlight = false
            completed(result)
        }
        workerScreen(allowed: allowed) { before in
            guard let before else { finish(["error": "session_busy"]); return }
            inspectWorkerInput(["before": before.text, "prompt": text]) { confirmed in
                guard confirmed else { finish(["error": "session_busy"]); return }
                self.workerScreen(allowed: allowed) { current in
                    guard let current, current.text == before.text,
                          self.mayWrite(current, userRevision, deadline, allowed: allowed),
                          current.bracketedPaste || !text.contains("\n") else {
                        finish(["error": "visible_input_changed"]); return
                    }
                    let paste = current.bracketedPaste ? "\u{1b}[200~" + text + "\u{1b}[201~" : text
                    guard let written = self.writeWorkerInput(paste) else {
                        finish(["error": "session_busy"]); return
                    }
                    self.lastVerifiedDraft = nil
                    attempted()
                    guard written else { finish(["error": "kiros_input_unknown"]); return }
                    self.confirmDraft(before, text, submit, userRevision, deadline, allowed, authorize, finish)
                }
            }
        }
    }

    private func confirmDraft(
        _ before: WorkerScreen, _ text: String, _ submit: Bool, _ userRevision: UInt64,
        _ deadline: TimeInterval, _ allowed: @escaping () -> Bool,
        _ authorize: @escaping (@escaping (Bool) -> Void) -> Void,
        _ complete: @escaping ([String: Any]) -> Void
    ) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in
            guard let self, allowed(), self.userInputRevision == userRevision,
                  ProcessInfo.processInfo.systemUptime < deadline,
                  let inspect = self.inspectWorkerInput else {
                complete(["error": "kiros_input_unknown"]); return
            }
            let checkAgain = {
                self.confirmDraft(before, text, submit, userRevision, deadline, allowed, authorize, complete)
            }
            self.workerScreen(allowed: allowed) { after in
                guard let after, after.text != before.text else { checkAgain(); return }
                inspect(["before": before.text, "after": after.text, "prompt": text,
                         "columns": String(self.columns)]) { confirmed in
                    guard confirmed else { checkAgain(); return }
                    self.workerScreen(allowed: allowed) { current in
                        guard let current, current.text == after.text,
                              self.mayWrite(current, userRevision, deadline, allowed: allowed) else {
                            checkAgain(); return
                        }
                        if !submit {
                            self.lastVerifiedDraft = self.terminalCursor(current)
                            complete(["paste_event_sent": true, "return_sent": false]); return
                        }
                        authorize { granted in
                            guard granted else { complete(["error": "kiros_input_unknown"]); return }
                            self.workerScreen(allowed: allowed) { latest in
                                guard let latest, latest.text == after.text,
                                      self.mayWrite(latest, userRevision, deadline, allowed: allowed),
                                      self.writeWorkerInput("\r") == true else {
                                    complete(["error": "kiros_input_unknown"]); return
                                }
                                complete(["paste_event_sent": true, "return_sent": true])
                            }
                        }
                    }
                }
            }
        }
    }

    private func mayWrite(_ screen: WorkerScreen, _ userRevision: UInt64, _ deadline: TimeInterval,
                          allowed: () -> Bool) -> Bool {
        allowed() && input.isEmpty && userInputRevision == userRevision &&
            outputRevision == screen.revision && !outputInFlight &&
            ProcessInfo.processInfo.systemUptime < deadline
    }

    private var canControlTerminal: Bool {
        !closed && processConfirmed && allowsTerminalControl()
    }

    private func terminalCursor(_ screen: WorkerScreen) -> String {
        let binding = [bridgeSessionID ?? "", String(processID ?? 0), String(userInputRevision),
                       String(screen.revision), String(screen.applicationCursorKeys),
                       screen.openCodeModelHighlight ?? "", screen.text]
        return SHA256.hash(data: Data(binding.joined(separator: "\0").utf8))
            .map { String(format: "%02x", $0) }.joined()
    }

    private func handleTerminalRequest(_ request: [String: Any], _ transportDeadline: TimeInterval,
                                       _ respond: @escaping ([String: Any]) -> Void) {
        guard let bridge = request["session"] as? String, let pid = request["expected_pid"] as? pid_t,
              let generation = request["generation"] as? String else {
            respond(["error": "invalid_arguments"]); return
        }
        let identity: [String: Any] = ["session": bridge, "expected_pid": Int(pid), "generation": generation]
        let reply: ([String: Any]) -> Void = { respond(identity.merging($0) { old, _ in old }) }
        guard canControlTerminal, bridge == bridgeSessionID, pid == processID, let birth = confirmedBirth,
              generation.hasSuffix(":\(pid):\(birth / 1_000_000)."
                                   + String(format: "%06llu", birth % 1_000_000)) else {
            reply(["error": "session_selection_changed"]); return
        }
        let allowed = {
            self.canControlTerminal && ProcessInfo.processInfo.systemUptime < transportDeadline - 0.05
        }
        switch request["action"] as? String {
        case "bridge.model_capabilities":
            reply([
                "model_picker_keys_available": allowed() && allowsModelPickerKeys,
                "claude_session_model_key_available": allowed() && allowsModelPickerKeys && allowsClaudeSessionModelKey,
            ])
        case "bridge.read":
            guard let limit = request["tail"] as? Int, (1...65536).contains(limit) else {
                reply(["error": "invalid_arguments"]); return
            }
            workerScreen(allowed: allowed) { frame in
                guard let frame else { reply(["error": "session_busy"]); return }
                let text = String(decoding: Data(frame.text.utf8.suffix(limit)), as: UTF8.self)
                var result: [String: Any] = ["text": text, "next_cursor": self.terminalCursor(frame)]
                if let highlighted = frame.openCodeModelHighlight {
                    result["opencode_model_highlight"] = highlighted
                }
                result["model_picker_keys_available"] = self.allowsModelPickerKeys
                reply(result)
            }
        case "bridge.input":
            // Read-only observation can run off focus. Writes must recheck the selected surface.
            let allowed = {
                self.canControlTerminal && self.allowsInput() &&
                    ProcessInfo.processInfo.systemUptime < transportDeadline - 0.05
            }
            guard allowed() else { reply(["error": "session_selection_changed"]); return }
            if let key = request["key"] as? String, let cursor = request["cursor"] as? String {
                let modelLabel = request["model_label"] as? String
                if modelLabel != nil && !allowsModelPickerKeys {
                    reply(["error": "session_unavailable"]); return
                }
                let modelEffort = request["model_effort"] as? String
                let sessionModelKey = key == "session" && modelLabel != nil
                    && (allowsClaudeSessionModelKey ? modelEffort == nil : modelEffort != nil)
                guard key == "enter" || (modelLabel != nil && (key == "up" || key == "down"))
                        || sessionModelKey else {
                    reply(["error": "invalid_arguments"]); return
                }
                sendObservedKey(cursor, key: key, modelLabel: modelLabel, modelEffort: modelEffort, allowed, reply)
                return
            }
            guard let text = request["text"] as? String, !text.isEmpty, text.utf8.count <= 65536,
                  text.unicodeScalars.allSatisfy({ $0.value >= 32 && $0.value != 127 || $0.value == 10 }),
                  let submit = request["submit"] as? Bool else {
                reply(["error": "invalid_arguments"]); return
            }
            deliverInput(text, submit: submit, allowed: allowed, authorize: { $0(true) }, completed: reply)
        default:
            reply(["error": "invalid_arguments"])
        }
    }

    private func sendObservedKey(_ cursor: String, key: String, modelLabel: String?, modelEffort: String?,
                                 _ allowed: @escaping () -> Bool,
                                 _ reply: @escaping ([String: Any]) -> Void) {
        guard !handoffInFlight, input.isEmpty, let inspectWorkerInput else {
            reply(["error": "session_busy"]); return
        }
        if modelLabel != nil && lastModelKeyOutputRevision == outputRevision {
            reply(["error": "visible_input_changed"]); return
        }
        handoffInFlight = true
        let userRevision = userInputRevision
        let deadline = ProcessInfo.processInfo.systemUptime + 4
        let finish: ([String: Any]) -> Void = { result in
            self.handoffInFlight = false
            reply(result)
        }
        workerScreen(allowed: allowed) { observed in
            guard let observed, self.terminalCursor(observed) == cursor else {
                finish(["error": "visible_input_changed"]); return
            }
            let prefix = observed.applicationCursorKeys ? "\u{1B}O" : "\u{1B}["
            let bytes = ["enter": "\r", "session": "s"][key] ?? prefix + (key == "up" ? "A" : "B")
            let submit: (Bool) -> Void = { confirmed in
                guard confirmed else { finish(["error": "session_busy"]); return }
                self.workerScreen(allowed: allowed) { latest in
                    guard let latest, self.terminalCursor(latest) == cursor,
                          self.mayWrite(latest, userRevision, deadline, allowed: allowed),
                          let written = self.writeWorkerInput(bytes) else {
                        finish(["error": "visible_input_changed"]); return
                    }
                    self.lastVerifiedDraft = nil
                    if modelLabel != nil { self.lastModelKeyOutputRevision = latest.revision }
                    guard written else { finish(["error": "kiros_input_unknown"]); return }
                    var result: [String: Any] = ["paste_event_sent": false, "return_sent": key == "enter"]
                    if key == "session" { result["session_key_sent"] = true }
                    if key == "up" || key == "down" { result["navigation_key_sent"] = key }
                    finish(result)
                }
            }
            if let modelLabel {
                var frame = ["before": observed.text, "confirm_model_label": modelLabel, "model_key": key]
                frame["confirm_model_effort"] = modelEffort
                frame["opencode_model_highlight"] = observed.openCodeModelHighlight
                inspectWorkerInput(frame, submit)
            } else if self.lastVerifiedDraft == cursor {
                submit(true)
            } else {
                inspectWorkerInput(["before": observed.text, "return": "true"], submit)
            }
        }
    }

    private func writeWorkerInput(_ text: String) -> Bool? {
        guard let session, let pid = processID else { return nil }
        let fd = family_pty_master(session)
        guard tcgetpgrp(fd) == pid else { return nil }
        var pending = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        guard poll(&pending, 1, 0) == 0 else { return nil }
        let bytes = Data(text.utf8)
        return bytes.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) } == bytes.count
    }

    private func pump() {
        guard let session else { return }
        refreshInbox()
        let fd = family_pty_master(session)
        if !input.isEmpty && !acceptsInput(session) { input.removeAll() }
        if !input.isEmpty {
            let count = input.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) }
            if count > 0 { input.removeFirst(count) }
            else if count < 0 && errno != EAGAIN && errno != EINTR { input.removeAll() }
        }
        guard !outputInFlight else { return }
        var buffer = [UInt8](repeating: 0, count: 16384)
        let count = read(fd, &buffer, buffer.count)
        if count > 0 {
            outputRevision &+= 1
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

@MainActor
func familyTerminalHasFocus(_ terminal: NSView, in expected: NSWindow?) -> Bool {
    guard let window = terminal.window, window === expected,
          NSApp.isActive, window.isKeyWindow, window.isOnActiveSpace,
          window.isVisible, !window.isMiniaturized,
          !terminal.isHiddenOrHasHiddenAncestor, !terminal.visibleRect.isEmpty,
          let responder = window.firstResponder as? NSView else { return false }
    return responder === terminal || responder.isDescendant(of: terminal)
}
