// Foundation-only Family switch contract shared by both native hosts.
import Foundation

let familySwitchCatalogIDs: Set<String> = [
    "kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros",
]

/// Read-only installation evidence for the header. The window broker still checks its own registry.
func familyProductBundleInstalled(_ url: URL, expectedID: String) -> Bool {
    let info = url.appendingPathComponent("Contents/Info.plist")
    guard url.pathExtension == "app",
          let infoValues = try? info.resourceValues(forKeys: [.isRegularFileKey]),
          infoValues.isRegularFile == true,
          let data = try? Data(contentsOf: info, options: .mappedIfSafe),
          let plist = (try? PropertyListSerialization.propertyList(from: data, format: nil)) as? [String: Any],
          plist["CFBundleIdentifier"] as? String == expectedID,
          let name = plist["CFBundleExecutable"] as? String,
          !name.isEmpty, !name.contains("/"), name != ".", name != ".." else { return false }
    let executable = url.appendingPathComponent("Contents/MacOS").appendingPathComponent(name)
    guard let values = try? executable.resourceValues(forKeys: [.isRegularFileKey]),
          values.isRegularFile == true else { return false }
    return FileManager.default.isExecutableFile(atPath: executable.path)
}

func familySwitchAdmits(sameView: Bool, mainFrame: Bool, scheme: String, host: String,
                        port: Int, body: Any) -> Bool {
    guard sameView, mainFrame, scheme == "http", host == "127.0.0.1", port == 8766,
          let value = body as? [String: Any], Set(value.keys) == Set(["id", "appId"]),
          let id = value["id"] as? String, !id.isEmpty, id.utf8.count <= 128,
          let app = value["appId"] as? String else { return false }
    return familySwitchCatalogIDs.contains(app)
}

/// Strict ABI shape for the family-switch result. `JSONDecoder` rejects a
/// numeric "success" (only a real JSON `true`/`false` decodes) and an invalid
/// bounds/window type, so a malformed reply never masquerades as a clean switch.
struct FamilySwitchResult: Decodable {
    let success: Bool
    let activeProduct: String?
    let visibleFamilyWindows: Int?
    let executionOutcomeUnknown: Bool?
    let actualOuterBounds: OuterBounds?
    let error: FamilySwitchError?
    let hasError: Bool
    struct OuterBounds: Decodable {
        let x: Double
        let y: Double
        let width: Double
        let height: Double
    }
    struct FamilySwitchError: Decodable {
        let code: String
        let message: String
    }
    enum CodingKeys: String, CodingKey {
        case success
        case activeProduct = "active_product"
        case visibleFamilyWindows = "visible_family_windows"
        case executionOutcomeUnknown = "execution_outcome_unknown"
        case actualOuterBounds = "actual_outer_bounds"
        case error
    }
    init(from decoder: Decoder) throws {
        let value = try decoder.container(keyedBy: CodingKeys.self)
        success = try value.decode(Bool.self, forKey: .success)
        activeProduct = try value.decodeIfPresent(String.self, forKey: .activeProduct)
        visibleFamilyWindows = try value.decodeIfPresent(Int.self, forKey: .visibleFamilyWindows)
        executionOutcomeUnknown = value.contains(.executionOutcomeUnknown)
            ? try value.decode(Bool.self, forKey: .executionOutcomeUnknown) : nil
        actualOuterBounds = try value.decodeIfPresent(OuterBounds.self, forKey: .actualOuterBounds)
        hasError = value.contains(.error)
        error = try value.decodeIfPresent(FamilySwitchError.self, forKey: .error)
    }
}

/// Map a family-switch CLI result to one of focused/failed/uncertain/missing. A clean
/// success requires exit 0, a real JSON `true`, the exact target, no error or
/// unknown field, finite positive width/height and exactly one visible family
/// window; anything else is a confirmed failure or an unverifiable effect.
func familySwitchOutcome(status: Int32, data: Data, appId: String) -> String {
    guard familySwitchCatalogIDs.contains(appId),
          let result = try? JSONDecoder().decode(FamilySwitchResult.self, from: data) else {
        return "uncertain"
    }
    if status != 0 {
        guard result.success == false, let error = result.error,
              !error.code.isEmpty, !error.message.isEmpty,
              result.executionOutcomeUnknown == false else {
            return "uncertain"
        }
        // An unregistered/unknown target is "missing"; every other refusal stays "failed".
        return error.code == "family_target_invalid" ? "missing" : "failed"
    }
    guard result.success == true else {
        return "uncertain"
    }
    guard result.activeProduct == appId,
          !result.hasError,
          result.executionOutcomeUnknown != true,
          let bounds = result.actualOuterBounds,
          bounds.x.isFinite, bounds.y.isFinite, bounds.width.isFinite, bounds.height.isFinite,
          bounds.width > 0, bounds.height > 0,
          result.visibleFamilyWindows == 1 else {
        return "uncertain"
    }
    return "focused"
}

/// Both native hosts use the same installed CLI, fixed argument list and receipt.
struct FamilySwitchInvocation {
    typealias Capture = (URL, [String], [String: String], @escaping DesktopBootstrap.CaptureLaunch) throws -> (Int32, Data)

    let appID: String
    let home: URL

    struct DocumentChanged: Error {}

    func run(launch: @escaping DesktopBootstrap.CaptureLaunch = { try $0() }, capture: Capture = captureInstalled) -> String {
        guard familySwitchCatalogIDs.contains(appID) else { return "failed" }
        let process = ProcessInfo.processInfo
        let arguments = ["--principal", "local", "family", "switch", appID,
                         "--source-pid", String(process.processIdentifier)]
        var environment = process.environment
        environment["KIRABRIDGE_CONSOLE_EMBED"] = "1"
        do {
            let (status, data) = try capture(home.appendingPathComponent(".local/bin/kirabridge"),
                                             arguments, environment, launch)
            return familySwitchOutcome(status: status, data: data, appId: appID)
        } catch is DocumentChanged {
            return "failed"
        } catch {
            let failure = error as? DesktopBootstrapFailure
            return failure?.kind == .processFailed && failure?.cleanupConfirmed == true ? "missing" : "uncertain"
        }
    }

    private static func captureInstalled(_ executable: URL, _ arguments: [String], _ environment: [String: String],
                                         _ launch: @escaping DesktopBootstrap.CaptureLaunch) throws -> (Int32, Data) {
        try DesktopBootstrap.runCapture(executable: executable, arguments: arguments,
                                         environment: environment, timeout: 30, launch: launch)
    }
}

/// Encode a Swift string as a JSON string literal. Array-wrapping avoids a
/// top-level scalar, which would make `JSONSerialization` raise an ObjC
/// exception that Swift's `try?` cannot catch.
func familySwitchJsonString(_ value: String) -> String {
    guard let data = try? JSONSerialization.data(withJSONObject: [value]),
          let encoded = String(data: data, encoding: .utf8) else {
        return "\"\""
    }
    return String(encoded.dropFirst().dropLast())
}

/// The Tauri Dock transports only a catalog ID. KirOS is its own Family app and goes
/// through the broker; when the broker reports it missing the console only shows a
/// "not installed/registered" notice. The local KiraBridge work area remains
/// in the current document, and review bundles cannot admit broker requests.
enum FamilyDockAdmission: Equatable {
    case rejected
    case reviewUnavailable
    case target(String)
}

func familyDockAdmission(sameView: Bool, mainFrame: Bool, authenticated: Bool, ownsDocument: Bool,
                         scheme: String, host: String, port: Int, review: Bool, body: Any) -> FamilyDockAdmission {
    guard sameView, mainFrame, authenticated, ownsDocument, scheme == "http", host == "127.0.0.1", port == 8766,
          let app = body as? String, app != "kirabridge",
          familySwitchCatalogIDs.contains(app) else { return .rejected }
    return review ? .reviewUnavailable : .target(app)
}

enum FamilyDockInstallation {
    static func installedHome(eligibleBuild: () -> Bool, bundle: () -> URL, home: () -> URL,
                              canonical: (URL) -> Bool = { $0.resolvingSymlinksInPath().path == $0.path }) -> URL? {
        guard eligibleBuild() else { return nil }
        let bundle = bundle()
        guard bundle.isFileURL, bundle.path.hasSuffix("/Applications/KiraBridge.app") else { return nil }
        let home = home()
        let expected = home.appendingPathComponent("Applications/KiraBridge.app")
        guard (bundle.path == expected.path || bundle.path == "/Applications/KiraBridge.app"), canonical(bundle) else { return nil }
        return home
    }
}

/// A pending probe and the eventual CLI spawn belong to one console document.
/// The runner may wait in the background. Only the spawn check runs on main.
@MainActor
final class TauriFamilyDockSwitch {
    typealias Runner = (FamilySwitchInvocation, @escaping DesktopBootstrap.CaptureLaunch) -> String

    private enum State: Equatable { case idle, probing(UUID), ready(UUID), spawned(UUID), uncertain }
    private var state: State = .idle

    var competingSwitchOutcome: String? {
        switch state {
        case .idle: return nil
        case .uncertain: return "uncertain"
        default: return "failed"
        }
    }

    func perform(_ target: String, installedHome: () -> URL?, current: @escaping () -> Bool,
                 probe: (@escaping (Bool) -> Void) -> Void,
                 run: @escaping Runner = { $0.run(launch: $1) },
                 reply: @escaping (String) -> Void) {
        guard target != "kirabridge", familySwitchCatalogIDs.contains(target), current() else {
            reply("failed"); return
        }
        if let outcome = competingSwitchOutcome { reply(outcome); return }
        guard let home = installedHome() else { reply("missing"); return }
        let request = UUID()
        state = .probing(request)
        probe { [self] verified in
            guard state == .probing(request) else { return }
            guard verified, current() else { state = .idle; reply("failed"); return }
            state = .ready(request)
            let invocation = FamilySwitchInvocation(appID: target, home: home)
            DispatchQueue.global(qos: .userInitiated).async {
                let result = run(invocation) { start in
                    try DispatchQueue.main.sync {
                        guard self.state == .ready(request), current() else {
                            throw FamilySwitchInvocation.DocumentChanged()
                        }
                        try start()
                        self.state = .spawned(request)
                    }
                }
                DispatchQueue.main.async {
                    switch self.state {
                    case .spawned(request):
                        self.state = result == "uncertain" ? .uncertain : .idle
                        reply(current() ? result : "failed")
                    case .ready(request):
                        self.state = .idle
                        reply(result == "missing" ? "missing" : "failed")
                    default: break
                    }
                }
            }
        }
    }
}
