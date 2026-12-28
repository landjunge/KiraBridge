import Foundation

enum FamilyProducts {
    static let names = ["KiraBridge", "ThreadDesk", "4AllPass", "TollGate", "Agent Authority", "KirOS"]
    static let ids = ["kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros"]
}

/// One source for icon colors, the host version hint and navigation availability.
@MainActor
final class FamilyProductStatus {
    private let ids = FamilyProducts.ids
    private var applications = URL(fileURLWithPath: "/Applications")
    private(set) var checkingRelease = false
    var onChange: (() -> Void)?
    private(set) var installedIDs = Set<String>()
    private var releases: [String: FamilyIconInstaller.Package] = [:]
    private var nextCheck: [String: Date] = [:]
    private var lookups: [String: Task<Void, Never>] = [:]
    var releaseLookup: (FamilyIconInstaller) async throws -> FamilyIconInstaller.Package = { try await $0.latest() }

    deinit { for task in lookups.values { task.cancel() } }

    func refresh(applications: URL) {
        self.applications = applications
        for index in ids.indices {
            let installed = (FamilyNativePort.bundles[ids[index]].map { expectedID in
                familyProductBundleInstalled(applications.appendingPathComponent(FamilyProducts.names[index] + ".app"),
                                             expectedID: expectedID)
            } ?? false)
            if installed { installedIDs.insert(ids[index]) } else { installedIDs.remove(ids[index]) }
        }
    }

    func update(at index: Int) -> String? {
        let id = ids[index]
        guard installedIDs.contains(id), let package = releases[id],
              let installer = installer(at: index),
              let local = try? installer.version(at: applications.appendingPathComponent(installer.name + ".app")),
              local < package.version else { return nil }
        return package.tag
    }

    func beginCheck(_ id: String) {
        lookups.removeValue(forKey: id)?.cancel()
        nextCheck[id] = Date().addingTimeInterval(3600)
        checkingRelease = true
    }

    func endCheck() { checkingRelease = false }

    func record(_ package: FamilyIconInstaller.Package?, for id: String) {
        releases[id] = package
        onChange?()
    }

    func installer(at index: Int) -> FamilyIconInstaller? {
        guard let repository = FamilyIconInstaller.repositories[ids[index]],
              let bundleID = FamilyNativePort.bundles[ids[index]] else { return nil }
        return FamilyIconInstaller(repository: repository, name: FamilyProducts.names[index], bundleID: bundleID)
    }

    // The local installation poll never downloads packages. Limit the public
    // GitHub metadata check to once per hour per installed app.
    func checkForUpdates() {
        guard !checkingRelease else { return }
        for (index, id) in ids.enumerated() where installedIDs.contains(id) {
            guard lookups[id] == nil, (nextCheck[id] ?? .distantPast) <= Date(),
                  let installer = installer(at: index) else { continue }
            nextCheck[id] = Date().addingTimeInterval(3600)
            let lookup = releaseLookup
            lookups[id] = Task { @MainActor [weak self] in
                let package = try? await lookup(installer)
                guard !Task.isCancelled, let self else { return }
                self.lookups[id] = nil
                self.record(package, for: id)
            }
        }
    }
}
