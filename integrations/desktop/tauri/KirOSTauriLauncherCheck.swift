import Foundation

/// Native, read-only gate for the current saved slot. This does not allocate
/// a bridge session or confer authority on a later launch.
enum KirOSTauriLauncherCheck {
    enum Outcome: Equatable {
        case verified, noSavedSlot, releaseUnavailable, workspaceChanged, workspaceUnavailable
    }

    struct Result {
        let workspace: KirOSWorkspace?
        let outcome: Outcome
    }

    static func hasSavedSlot(_ workspace: KirOSWorkspace) -> Bool {
        KirOSSelectedSlot(workspace) != nil
    }

    static func check(store: KirOSWorkspaceStore, expected: KirOSWorkspace,
                      verifyRelease: () -> Bool) -> Result {
        guard let before = try? store.load() else {
            return Result(workspace: nil, outcome: .workspaceUnavailable)
        }
        guard before == expected else { return Result(workspace: before, outcome: .workspaceChanged) }
        guard hasSavedSlot(before) else { return Result(workspace: before, outcome: .noSavedSlot) }
        let verified = verifyRelease()
        guard let after = try? store.load() else {
            return Result(workspace: nil, outcome: .workspaceUnavailable)
        }
        guard after == before else { return Result(workspace: after, outcome: .workspaceChanged) }
        return Result(workspace: after, outcome: verified ? .verified : .releaseUnavailable)
    }

    static func verifyProductRelease() -> Bool {
        productAuthority()?.resolve()?.interpreter != nil
    }

    static func appPermitsOwnedSession() -> Bool {
        let bundle = Bundle.main
        return bundle.bundleIdentifier == "de.netzwerkpunkt.kirabridge" &&
            bundle.object(forInfoDictionaryKey: "KiraBridgeTauriReviewBundle") == nil
    }

    static func productAuthority() -> FamilyKirOSLaunchAuthority? {
        guard appPermitsOwnedSession() else { return nil }
        let bundle = Bundle.main
        guard let version = bundle.object(forInfoDictionaryKey: "KiraBridgeVersion") as? String,
              let commit = bundle.object(forInfoDictionaryKey: "KiraBridgeSourceCommit") as? String
        else { return nil }
        return FamilyKirOSLaunchAuthority(home: FileManager.default.homeDirectoryForCurrentUser,
                                          bundle: bundle.bundleURL.resolvingSymlinksInPath(),
                                          version: version, commit: commit)
    }
}
