import Foundation

enum FamilyShowboxWorkspace: String, CaseIterable {
    case kirabridge, kiros
}

enum FamilyShowboxSide: String, CaseIterable {
    case links, rechts
}

protocol FamilyShowboxPreferences {
    func object(forKey key: String) -> Any?
    func bool(forKey key: String) -> Bool
    func set(_ value: Bool, forKey key: String)
}

extension UserDefaults: FamilyShowboxPreferences {}

struct FamilyShowboxChannel: Hashable {
    enum Preference: String { case visible, open }

    static let productionOrigin = URL(string: "http://127.0.0.1:8766")!
    /// The players use the separate `localhost` panel origin of the AppKit tabs,
    /// never the authenticated `127.0.0.1` console origin.
    static let panelOrigin = URL(string: "http://localhost:8766")!
    static let productionBundleID = "de.netzwerkpunkt.kirabridge"

    let workspace: FamilyShowboxWorkspace
    let side: FamilyShowboxSide

    func address(origin: URL, language: String, theme: String) -> URL? {
        guard var parts = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { return nil }
        parts.path = "/showbox-panel"
        parts.queryItems = [
            URLQueryItem(name: "app", value: workspace.rawValue),
            URLQueryItem(name: "seite", value: side.rawValue),
            URLQueryItem(name: "lang", value: language),
            URLQueryItem(name: "theme", value: theme),
        ]
        return parts.url
    }

    static func ownsProductionConsole(_ url: URL?) -> Bool {
        guard let url else { return false }
        let origin = productionOrigin
        return url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port &&
            url.user == nil && url.password == nil && url.path == "/"
    }

    func key(_ preference: Preference) -> String {
        "family.showbox.\(workspace.rawValue).\(side.rawValue).\(preference.rawValue)"
    }

    func enabled(in defaults: FamilyShowboxPreferences) -> Bool {
        defaults.object(forKey: key(.visible)) as? Bool ?? true
    }

    func isOpen(in defaults: FamilyShowboxPreferences) -> Bool {
        enabled(in: defaults) && (defaults.object(forKey: key(.open)) as? Bool ?? true)
    }

    func setEnabled(_ value: Bool, in defaults: FamilyShowboxPreferences) {
        defaults.set(value, forKey: key(.visible))
        if !value { defaults.set(false, forKey: key(.open)) }
    }

    func setOpen(_ value: Bool, in defaults: FamilyShowboxPreferences) {
        defaults.set(value, forKey: key(.open))
    }

    static func permitsNavigation(to target: URL?, ownedAddress: URL, mainFrame: Bool) -> Bool {
        mainFrame && target == ownedAddress
    }

    /// The only links a player hands to the default browser: Family sources on GitHub.
    static func isFamilySource(_ url: URL?) -> Bool {
        guard let url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return false }
        return parts.scheme == "https" && parts.host == "github.com" && parts.port == nil &&
            parts.user == nil && parts.password == nil && parts.path.hasPrefix("/landjunge/")
    }
}
