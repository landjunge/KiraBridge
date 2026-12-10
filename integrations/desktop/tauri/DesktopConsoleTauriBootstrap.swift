import Foundation
@preconcurrency import WebKit

public typealias DesktopConsoleReceipt = @convention(c) (
    UnsafeMutableRawPointer?, Int32, UnsafePointer<UInt8>?, Int
) -> Void
public typealias DesktopConsoleProbe = @convention(c) (UnsafeMutableRawPointer?, Bool) -> Void

private struct ConsoleLaunchReply: @unchecked Sendable {
    let context: UnsafeMutableRawPointer?
    let callback: DesktopConsoleReceipt

    @MainActor
    func send(_ status: Int32, path: String? = nil) {
        guard let path else { callback(context, status, nil, 0); return }
        let bytes = Array(path.utf8)
        bytes.withUnsafeBufferPointer { callback(context, status, $0.baseAddress, bytes.count) }
    }
}

@MainActor private var launching = false
@MainActor private var previousCleanupUnknown = false

@MainActor
func productConsole(_ pointer: UnsafeMutableRawPointer) -> WKWebView? {
    guard Thread.isMainThread, Bundle.main.bundleIdentifier == FamilyShowboxChannel.productionBundleID,
          let view = Unmanaged<AnyObject>.fromOpaque(pointer).takeUnretainedValue() as? WKWebView
    else { return nil }
    let store = view.configuration.websiteDataStore
    return store.isPersistent && store === WKWebsiteDataStore.default() ? view : nil
}

/// Only called by the native product host. The helper owns its exact child and
/// hands back a private login file URL path, never a ticket or session token.
@MainActor
@_cdecl("kirabridge_desktop_console_bootstrap")
public func bootstrapKiraBridgeConsole(
    _ console: UnsafeMutableRawPointer, _ context: UnsafeMutableRawPointer?,
    _ callback: @escaping DesktopConsoleReceipt
) {
    let reply = ConsoleLaunchReply(context: context, callback: callback)
    guard productConsole(console) != nil else { reply.send(3); return }
    guard !previousCleanupUnknown else { reply.send(2); return }
    guard !launching else { reply.send(4); return }
    launching = true
    let invocation = DesktopApprovalConsoleLaunch(home: FileManager.default.homeDirectoryForCurrentUser,
                                                   environment: ProcessInfo.processInfo.environment)
    DispatchQueue.global(qos: .userInitiated).async {
        let result = Result { try invocation.run() }
        DispatchQueue.main.async {
            launching = false
            switch result {
            case .success(let receipt):
                reply.send(0, path: receipt.loginFile.path)
            case .failure(let error):
                previousCleanupUnknown = (error as? DesktopBootstrapFailure)?.cleanupConfirmed == false
                reply.send(previousCleanupUnknown ? 2 : 1)
            }
        }
    }
}

/// Read admission is restricted to the exact file receipt checked by the
/// Rust host. WebKit receives read access to that one file.
@MainActor
@_cdecl("kirabridge_desktop_console_load_login")
public func loadKiraBridgeConsoleLogin(
    _ console: UnsafeMutableRawPointer, _ bytes: UnsafePointer<UInt8>, _ count: Int
) -> Bool {
    guard let view = productConsole(console), (1...4096).contains(count),
          let path = String(bytes: UnsafeBufferPointer(start: bytes, count: count), encoding: .utf8),
          DesktopLoginReceipt.isValidPath(path)
    else { return false }
    let file = URL(fileURLWithPath: path)
    guard DesktopApprovalConsoleLaunch.isPrivateLoginFile(file) else { return false }
    return view.loadFileURL(file, allowingReadAccessTo: file) != nil
}

private let authenticatedConsoleProbe = """
function ownsDocument() {
    return location.origin === "http://127.0.0.1:8766" && location.pathname === "/" &&
        Boolean(document.querySelector(".family-console-shell"));
}
if (!ownsDocument()) return false;
const session = localStorage.getItem("kirabridge.session");
if (!session || session.length > 512) return false;
function sameSession() {
    return ownsDocument() && localStorage.getItem("kirabridge.session") === session;
}
async function checkStatus() {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4000);
    try {
        const response = await fetch("/api/control/status", {
            headers: { Authorization: "Bearer " + session },
            credentials: "omit", cache: "no-store", redirect: "error", signal: controller.signal,
        });
        if (response.status >= 500 && response.status <= 599) return "temporary";
        if (response.status !== 200) return "rejected";
        const status = await response.json().catch(() => null);
        return sameSession() && Array.isArray(status?.services) &&
            typeof status.bridge === "object" && status.bridge !== null ? "ready" : "rejected";
    } catch {
        return "temporary";
    } finally {
        clearTimeout(timeout);
    }
}
const first = await checkStatus();
if (first !== "temporary" || !retryStartup || !sameSession()) return first === "ready";
await new Promise(resolve => setTimeout(resolve, 300));
return sameSession() && await checkStatus() === "ready";
"""

/// The native caller also binds this read to its current navigation epoch.
@MainActor
@_cdecl("kirabridge_desktop_console_probe")
public func probeKiraBridgeConsole(
    _ console: UnsafeMutableRawPointer, _ context: UnsafeMutableRawPointer?,
    _ retryStartup: Bool,
    _ callback: @escaping DesktopConsoleProbe
) {
    guard let view = productConsole(console) else { callback(context, false); return }
    probeAuthenticatedProductConsole(view, retryStartup: retryStartup) { callback(context, $0) }
}

@MainActor
func probeAuthenticatedProductConsole(_ view: WKWebView, frame: WKFrameInfo? = nil,
                                      retryStartup: Bool = false, reply: @escaping (Bool) -> Void) {
    guard let url = view.url, FamilyShowboxChannel.ownsProductionConsole(url), !view.isLoading
    else { reply(false); return }
    // A dock action carries its original frame and runs the check with the
    // native world's Fetch and Storage APIs, beyond page JavaScript overrides.
    let world: WKContentWorld = frame == nil ? .page : .world(name: "KiraBridgeFamilyBrokerAuth")
    view.callAsyncJavaScript(authenticatedConsoleProbe, arguments: ["retryStartup": retryStartup && frame == nil],
                             in: frame, in: world) { [weak view] result in
        let live = view?.url == url && view?.isLoading == false
        let authenticated = (try? result.get()) as? Bool == true
        reply(live && authenticated)
    }
}
