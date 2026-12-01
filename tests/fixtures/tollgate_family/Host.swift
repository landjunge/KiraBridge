import AppKit
import WebKit

@main
struct TollGateFamilyFixture {
    @MainActor
    static func waitForDocument(_ view: WKWebView, marker: String) async throws {
        let deadline = ProcessInfo.processInfo.systemUptime + 15
        while ProcessInfo.processInfo.systemUptime < deadline {
            if !view.isLoading, (try? await evaluate(view, marker)) as? Bool == true { return }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        throw FamilyFailure("fixture_document_unavailable")
    }

    @MainActor
    static func evaluate(_ view: WKWebView, _ script: String) async throws -> Any? {
        try await withCheckedThrowingContinuation { completion in
            view.evaluateJavaScript(script) { value, error in
                if let error { completion.resume(throwing: error) }
                else { completion.resume(returning: value) }
            }
        }
    }

    @MainActor
    static func main() async {
        do { try await run() }
        catch let error as FamilyFailure {
            FileHandle.standardError.write(Data("\(error.code)\n".utf8))
            exit(1)
        } catch {
            FileHandle.standardError.write(Data("\(error)\n".utf8))
            exit(1)
        }
    }

    @MainActor
    static func run() async throws {
        let mode = CommandLine.arguments[1]
        let home = CommandLine.arguments[2]
        if mode == "receipt" {
            let frame = FileHandle.standardInput.readDataToEndOfFile()
            let route = try TollGateReady.parse(frame, challenge: "fixture", helper: 222)
            if let route {
                precondition(route.permits(route.dashboard))
                precondition(route.permits(URL(string: route.dashboard.absoluteString + "&lang=en#usage")))
                for url in ["http://localhost:32123/dashboard?embed=1", "http://127.0.0.1:32124/dashboard?embed=1",
                            "http://user@127.0.0.1:32123/dashboard?embed=1", "file:///etc/hosts",
                            "http://127.0.0.1:32123/dashboard", "http://127.0.0.1:32123/dashboard?embed=0&embed=1",
                            "http://127.0.0.1:32123/v1/control?embed=1",
                            "http://127.0.0.1:32123/dashboard?embed=1&lang=en&lang=de"] {
                    precondition(!route.permits(URL(string: url)))
                }
            }
            print(route == nil ? "in_use" : "ready")
            return
        }

        if mode == "startup-messages" {
            let errors: [Error] = [
                FamilyFailure("family_tollgate_in_use"),
                FamilyFailure("family_tollgate_owner_unresolved"),
                SystemBridgeFailure(code: "macos_process_unavailable", message: ""),
                FamilyFailure("family_tollgate_pin_invalid"),
                FamilyFailure("family_tollgate_cleanup_unknown", unknown: true),
            ]
            for language in ["en", "de"] {
                FamilyLocalization.choose(language)
                for error in errors { print(KiraBridgeApp.tollGateStartupMessage(error)) }
            }
            return
        }
        if mode == "requested" {
            print(TollGateFamilyAdmission.requested(home: home))
            return
        }
        if mode == "owner-check" {
            try TollGateFamilyAdmission.refuseForeignOwner()
            print("owner_clear")
            return
        }

        if mode == "retained" {
            try await checkViews(session: nil)
            print("two_retained_synthetic_views")
            return
        }

        let port = try FamilyNativePort(home: home)
        if mode == "registry-only" { print("registry_accepted"); return }
        let admission = try TollGateFamilyAdmission(port: port, home: home)
        if mode == "verify" { try await admission.verifyCode(); print("sealed"); return }
        if mode == "dashboard-failure" {
            try checkDashboardFailure(admission)
            print("dashboard_failure_closed_lifetime")
            return
        }
        // Exercise the actual AppKit content controller and the two real WKWebViews
        // without registering an app or making any window visible.
        NSApplication.shared.setActivationPolicy(.prohibited)
        let session = try await TollGateFamilySession.start(admission, check: {})
        defer { session.stop() }
        try await checkViews(session: session)

        do {
            _ = try await TollGateFamilySession.start(admission, check: {})
            throw FamilyFailure("fixture_duplicate_writer")
        } catch let error as FamilyFailure where error.code == "family_tollgate_in_use" {
            precondition(session.live)
        }
        session.stop()
        let clean = await session.cleanupConfirmed()
        precondition(clean)
        print("two_retained_views same_helper separate_store in_use eof_cleanup")
    }

    @MainActor
    static func checkDashboardFailure(_ admission: TollGateFamilyAdmission) throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let record = try SystemServices.kernelRecord(getpid())
        for provisional in [true, false] {
            let lifetime = Pipe()
            let handle = lifetime.fileHandleForWriting
            let fd = handle.fileDescriptor
            let ready = TollGateReady(origin: URL(string: "http://127.0.0.1:1")!, backend: record.pid, nonce: "")
            let session = TollGateFamilySession(process: Process(), lifetime: handle, helper: record,
                                                backend: record, ready: ready, admission: admission)
            var failures = 0
            session.begin { reason in
                precondition(reason == .dashboardUnavailable)
                failures += 1
            }
            if provisional {
                session.webView(session.view, didFailProvisionalNavigation: nil,
                                withError: URLError(.cannotConnectToHost))
            } else {
                session.webViewWebContentProcessDidTerminate(session.view)
            }
            precondition(fcntl(fd, F_GETFD) == -1 && errno == EBADF)
            session.begin { _ in failures += 1 }
            session.webViewWebContentProcessDidTerminate(session.view)
            precondition(failures == 1)
        }
    }

    @MainActor
    static func checkViews(session: TollGateFamilySession?) async throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let dashboard = session?.view ?? WKWebView(frame: .zero, configuration: configuration)
        let console = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
        let split = MainSplitController(webView: console, preferences: nil)
        let shell = FamilyContentController(split: split)
        split.sidebar.setSelection("fixture-agent")
        shell.view.frame = NSRect(x: 0, y: 0, width: 820, height: 680)
        shell.view.layoutSubtreeIfNeeded()
        console.loadHTMLString("<input id='draft' aria-label='Draft'>", baseURL: nil)
        try await waitForDocument(console, marker: "!!document.querySelector('#draft')")
        _ = try await evaluate(console, "document.querySelector('#draft').value = 'retained A'")
        // The dashboard hides the split but keeps the already mounted terminal surface.
        let terminalSurface = NSView()
        split.main.showTerminal(terminalSurface)
        shell.showTollGate(dashboard)
        if let session {
            session.begin(onEnd: { _ in })
        } else {
            dashboard.loadHTMLString("<nav class='embedded-toolbar'></nav>", baseURL: nil)
        }
        try await waitForDocument(dashboard, marker: "!!document.querySelector('.embedded-toolbar')")
        if let session { precondition(dashboard.url == session.ready.dashboard) }
        precondition(!dashboard.configuration.websiteDataStore.isPersistent)
        precondition(dashboard.configuration.websiteDataStore !== console.configuration.websiteDataStore)
        precondition(dashboard.configuration.userContentController.userScripts.isEmpty)
        precondition(split.view.isHidden && dashboard.superview === shell.view && shell.header.superview === shell.view)
        _ = try await evaluate(dashboard, """
            const draft = document.createElement('input'); draft.id = 'family-fixture-draft';
            document.body.append(draft); draft.value = 'retained B';
            """)
        let helperPID = session?.helper.pid
        shell.showTollGate(nil)
        precondition(!split.view.isHidden && dashboard.superview == nil)
        precondition(terminalSurface.superview === split.main.view && !terminalSurface.isHidden)
        precondition(split.main.returnFromTerminal() && terminalSurface.isHidden)
        precondition(split.sidebar.selectedID == "fixture-agent")
        let valueA = try await evaluate(console, "document.querySelector('#draft').value")
        precondition(valueA as? String == "retained A")
        shell.view.frame.size.width = 1728
        shell.view.layoutSubtreeIfNeeded()
        shell.showTollGate(dashboard)
        let valueB = try await evaluate(dashboard, "document.querySelector('#family-fixture-draft').value")
        precondition(valueB as? String == "retained B" && shell.header.superview === shell.view)
        if let session { precondition(session.live && session.helper.pid == helperPID) }
    }
}
