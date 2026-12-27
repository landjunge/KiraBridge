// Data access for the native views. The console session token lives in the web view's
// localStorage ("kirabridge.session"), so requests are made by the already
// authenticated web view; no second login, no token handling in Swift.
import AppKit
import WebKit

enum ConsoleRead<Value: Equatable>: Equatable {
    case loading, available(Value), unavailable(Value?)

    var value: Value? {
        switch self {
        case .loading: return nil
        case .available(let value), .unavailable(.some(let value)): return value
        case .unavailable(.none): return nil
        }
    }

    var notice: String? {
        switch self {
        case .loading: return L("center.loading")
        case .available: return nil
        case .unavailable(.some): return L("center.stale")
        case .unavailable(.none): return L("center.unavailable")
        }
    }

    var isStale: Bool {
        if case .unavailable(.some) = self { return true }
        return false
    }

    func read(_ result: Value?) -> Self {
        if let result { return .available(result) }
        return .unavailable(value)
    }
}

enum ConsoleDestination: Equatable {
    case overview, cards, appCards, appleApps, team, terminals, keyboard, doctor, permissions, settings

    /// The tools menu names every place directly, in the order users know it. The activity
    /// log opens its own window and follows as the last menu entry.
    static let tools: [Self] = [.overview, .appCards, .appleApps, .terminals, .team, .keyboard, .doctor]

    var viewID: String {
        switch self {
        case .overview, .cards: return "overview"
        case .appCards: return "appcards"
        case .appleApps: return "appleapps"
        case .team: return "agents"
        case .terminals: return "terminals"
        case .keyboard: return "keyboard"
        case .doctor: return "doctor"
        case .permissions: return "permissions"
        case .settings: return "settings"
        }
    }

    var sectionID: String {
        switch self {
        case .cards: return "cli-cards"
        default: return ""
        }
    }
    var label: String {
        switch self {
        case .appCards: return L("workspace.appCards")
        case .appleApps: return L("workspace.appleApps")
        default: return L("workspace." + viewID)
        }
    }

    init?(viewID: String) {
        guard let destination = ([Self.overview, .team, .doctor, .settings, .permissions] + Self.tools)
            .first(where: { $0.viewID == viewID }) else { return nil }
        self = destination
    }
}

struct AgentContext: Equatable {
    let role: String, session: String, host: String, effort: String

    init?(message: [String: Any]) {
        guard let role = message["role"] as? String,
              ["", "coordinator", "worker", "reviewer", "observer"].contains(role),
              let session = message["session"] as? String, session.utf8.count <= 512,
              let host = message["host"] as? String, host.utf8.count <= 512,
              let effort = message["effort"] as? String, effort.utf8.count <= 128 else { return nil }
        self.role = role; self.session = session; self.host = host; self.effort = effort
    }
}

func displayPrincipal(_ id: String) -> String {
    switch id {
    case "grok_app": return "Grok Chat"
    case "grok": return "Grok Build (CLI)"
    default: return id
    }
}

struct AgentInfo: Equatable {
    let id: String, name: String, state: String
    let active: Bool, retired: Bool, configured: Bool
    var model = "", kind = "", version = ""
    var observationCurrent = true
    var stateText: String {
        guard observationCurrent else { return L("state.unknown") }
        let key = "state." + state
        let text = L(key)
        return text == key ? L("state.unknown") : text
    }
    var kindText: String {
        switch kind {
        case "codex": return "OpenAI Codex"
        case "claude_code": return "Claude Code"
        case "qwen_acp", "qwen_cli": return "Qwen Code"
        case "opencode_acp", "opencode_cli": return "OpenCode"
        case "grok", "grok_acp": return displayPrincipal("grok")
        case "": return "—"
        default: return kind
        }
    }
    var dotColor: NSColor {
        if !observationCurrent || retired || !configured { return Palette.muted }
        return active ? Palette.green : Palette.amber
    }
    init(id: String, name: String, state: String, active: Bool, retired: Bool, configured: Bool) {
        self.id = id; self.name = name; self.state = state
        self.active = active; self.retired = retired; self.configured = configured
    }
    init?(json: [String: Any]) {
        guard let id = json["id"] as? String, !id.isEmpty else { return nil }
        let name: String
        if id == "grok" || id == "grok_app" {
            name = displayPrincipal(id)
        } else {
            name = (json["cli"] as? String) == "opencode" ? "OpenCode" : (json["name"] as? String) ?? id
        }
        self.init(id: id, name: name, state: (json["state"] as? String) ?? "",
                  active: (json["active"] as? Bool) ?? false, retired: (json["retired"] as? Bool) ?? false,
                  configured: (json["configured"] as? Bool) ?? false)
        if configured && !retired {
            observationCurrent = json["active"] is Bool && state == (active ? "active" : "inactive")
        }
        model = (json["model"] as? String) ?? ""
        kind = (json["kind"] as? String) ?? ""
        version = (json["version"] as? String) ?? ""
    }
    static func parse(_ payload: Any?) -> [AgentInfo]? {
        guard let data = payload as? [String: Any], data["cli_inventory_available"] as? Bool == true,
              let rows = data["agents"] as? [[String: Any]] else { return nil }
        let agents = rows.compactMap(AgentInfo.init(json:))
        return agents.count == rows.count && Set(agents.map(\.id)).count == agents.count ? agents : nil
    }
    /// Offline sample used by --snapshot (no bridge running) so the layout can be checked.
    static let sample: [AgentInfo] = [
        AgentInfo(id: "codex", name: "Codex", state: "active", active: true, retired: false, configured: true),
        AgentInfo(id: "claude", name: "Claude", state: "active", active: true, retired: false, configured: true),
        AgentInfo(id: "qwen", name: "Qwen", state: "inactive", active: false, retired: false, configured: true),
        AgentInfo(id: "gemini", name: "Gemini", state: "inactive", active: false, retired: false, configured: true),
        AgentInfo(id: "grok", name: displayPrincipal("grok"), state: "retired", active: false, retired: true, configured: true),
    ]
}

extension ConsoleRead where Value == [AgentInfo] {
    /// Keep identities, selection and profile data during an outage, never a live indicator.
    func readAgents(_ result: [AgentInfo]?) -> Self {
        if let result { return .available(result) }
        return .unavailable(value?.map {
            var previous = $0
            previous.observationCurrent = false
            return previous
        })
    }
}

final class ConsoleAPI {
    weak var webView: WKWebView?
    init(webView: WKWebView?) { self.webView = webView }
    /// GET a console JSON endpoint through the authenticated web view; nil on any failure.
    func get(_ path: String, completion: @escaping (Any?) -> Void) {
        guard let webView, KiraBridgeApp.isConsoleURL(webView.url), !webView.isLoading,
              path.hasPrefix("/api/") else { return completion(nil) }
        let body = """
        if (location.origin !== "http://127.0.0.1:8766") return null;
        const token = localStorage.getItem("kirabridge.session");
        if (!token) return null;
        const stop = new AbortController();
        const timeout = setTimeout(() => stop.abort(), path.split("?")[0] === "/api/cli" ? 35000 : 8000);
        try {
            const r = await fetch(path, {headers: {"Authorization": "Bearer " + token}, signal: stop.signal});
            return r.ok ? await r.text() : null;
        } finally { clearTimeout(timeout); }
        """
        webView.callAsyncJavaScript(body, arguments: ["path": path], in: nil, in: .page) { result in
            guard case .success(let value) = result, let text = value as? String,
                  let data = text.data(using: .utf8) else { return completion(nil) }
            completion(try? JSONSerialization.jsonObject(with: data))
        }
    }
}
