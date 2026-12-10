import CoreFoundation
import Foundation

/// The release metadata already used by the installed CLI. Review is checked
/// before the identifier or any of the ordinary worker metadata.
enum TauriSystemWorkerAdmission {
    static func isReview(_ info: (String) -> Any?) -> Bool {
        info("KiraBridgeTauriReviewBundle") != nil
    }

    static func permitsWorker(bundleID: () -> String?, info: (String) -> Any?) -> Bool {
        guard !isReview(info), bundleID() == "de.netzwerkpunkt.kirabridge",
              info("CFBundleExecutable") as? String == "KiraBridge",
              let commit = info("KiraBridgeSourceCommit") as? String,
              commit.range(of: #"\A[0-9a-f]{40}\z"#, options: .regularExpression) != nil else { return false }
        return ["KiraBridgeSystemProtocol", "KiraBridgeFamilyWindowProtocol"].allSatisfy { field in
            guard let value = info(field) as? NSNumber, CFGetTypeID(value) != CFBooleanGetTypeID() else {
                return false
            }
            let encoding = String(cString: value.objCType)
            return encoding != "f" && encoding != "d" && value.int64Value == 1
        }
    }
}

@_cdecl("kirabridge_tauri_is_review_bundle")
public func isKiraBridgeTauriReviewBundle() -> Bool {
    TauriSystemWorkerAdmission.isReview { Bundle.main.object(forInfoDictionaryKey: $0) }
}

func installedKiraBridgeFamilyHome() -> URL? {
    let bundle = Bundle.main
    return FamilyDockInstallation.installedHome(eligibleBuild: {
        TauriSystemWorkerAdmission.permitsWorker(bundleID: { bundle.bundleIdentifier },
                                                info: { bundle.object(forInfoDictionaryKey: $0) })
    }, bundle: { bundle.bundleURL }, home: { FileManager.default.homeDirectoryForCurrentUser })
}

@_cdecl("kirabridge_tauri_permits_installed_app")
public func permitsKiraBridgeTauriInstalledApp() -> Bool {
    installedKiraBridgeFamilyHome() != nil
}

/// The sole caller is the exact internal argv route, before Rust starts Wry.
/// Accepted launches use the existing AppKit worker and its stdout/exit ABI.
@_cdecl("kirabridge_tauri_run_system_worker")
public func runKiraBridgeTauriSystemWorker() -> Int32 {
    let bundle = Bundle.main
    guard TauriSystemWorkerAdmission.permitsWorker(bundleID: { bundle.bundleIdentifier },
                                                    info: { bundle.object(forInfoDictionaryKey: $0) }) else { return 78 }
    runSystemOperationMode()
}
