import AppKit
@preconcurrency import WebKit

/// The embedded view reads only the three existing ThreadDesk resources.
func isThreadDeskFamilyRead(_ path: String) -> Bool {
    guard let parts = URLComponents(string: path), parts.scheme == nil, parts.host == nil,
          parts.user == nil, parts.password == nil, parts.port == nil, parts.fragment == nil else { return false }
    return ["collection", "document", "links"].contains {
        parts.percentEncodedPath == "/api/family/threaddesk/" + $0
    }
}

@MainActor
final class FamilyTauriThreadDeskWorkspace: NSViewController {
    private static let readWorld = WKContentWorld.world(name: "KiraBridgeThreadDeskRead")
    private static let readScript = """
      if (location.origin !== 'http://127.0.0.1:8766' || location.pathname !== '/') return null;
      try {
        const token = localStorage.getItem('kirabridge.session');
        if (!token || token.length > 512) return {status: 401};
        const stop = new AbortController();
        const timeout = setTimeout(() => stop.abort(), 8000);
        try {
          const response = await fetch(path, {headers: {Authorization: 'Bearer ' + token},
            credentials: 'omit', cache: 'no-store', redirect: 'error', signal: stop.signal});
          const body = response.ok ? await response.text() : null;
          if (localStorage.getItem('kirabridge.session') !== token) return {status: 401};
          return {status: response.status, body};
        } finally { clearTimeout(timeout); }
      } catch { return null; }
      """

    private weak var console: WKWebView?
    private let frame: WKFrameInfo
    private let current: () -> Bool
    private let openOriginal: () -> Void
    private let onUnauthorized: () -> Void
    private let preferences: UserDefaults
    private lazy var surface = ThreadDeskFamilyView(read: { [weak self] path, completion in
        guard let self else { completion(nil); return }
        self.read(path, completion: completion)
    }, preferences: preferences)
    private lazy var bar = FamilyCollectionBar(workspace: .threaddesk, preferences: preferences,
        onSelect: { [weak self] collection in self?.surface.select(collection) },
        onOpenOriginal: { [weak self] in self?.openOriginal() })

    init(console: WKWebView, frame: WKFrameInfo, current: @escaping () -> Bool,
         preferences: UserDefaults = .standard, openOriginal: @escaping () -> Void,
         onUnauthorized: @escaping () -> Void) {
        self.console = console
        self.frame = frame
        self.current = current
        self.preferences = preferences
        self.openOriginal = openOriginal
        self.onUnauthorized = onUnauthorized
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    var ownsCurrentDocument: Bool {
        guard let console else { return false }
        return current() && !console.isLoading && FamilyShowboxChannel.ownsProductionConsole(console.url)
    }

    override func loadView() {
        let host = NSView()
        view = host
        addChild(surface)
        for area in [bar, surface.view] {
            area.translatesAutoresizingMaskIntoConstraints = false
            host.addSubview(area)
            NSLayoutConstraint.activate([
                area.leadingAnchor.constraint(equalTo: host.leadingAnchor),
                area.trailingAnchor.constraint(equalTo: host.trailingAnchor),
            ])
        }
        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo: host.topAnchor),
            bar.heightAnchor.constraint(equalToConstant: FamilyLayout.tabBarHeight),
            surface.view.topAnchor.constraint(equalTo: bar.bottomAnchor),
            surface.view.bottomAnchor.constraint(equalTo: host.bottomAnchor),
        ])
    }

    func activate() { bar.activate() }
    func localize() { bar.localize(); surface.localize() }
    var sidebarVisible: Bool { surface.sidebarVisible }
    var inspectorVisible: Bool { surface.inspectorVisible }
    func toggleSidebar() { surface.toggleSidebar() }
    func toggleInspector() { surface.toggleInspector() }

    /// The explicit Original command uses the same isolated frame proof as the Dock.
    func probe(_ completion: @escaping (Bool) -> Void) {
        guard let console, ownsCurrentDocument else { completion(false); return }
        probeAuthenticatedProductConsole(console, frame: frame) { [weak self] ready in
            completion(ready && self?.ownsCurrentDocument == true)
        }
    }

    private func read(_ path: String, completion: @escaping (Any?) -> Void) {
        guard isThreadDeskFamilyRead(path), let console, ownsCurrentDocument else { completion(nil); return }
        console.callAsyncJavaScript(Self.readScript, arguments: ["path": path], in: frame,
                                   in: Self.readWorld) { [weak self] result in
            guard let self, self.ownsCurrentDocument,
                  let reply = (try? result.get()) as? [String: Any], let status = reply["status"] as? Int
            else { completion(nil); return }
            if status == 401 { self.onUnauthorized(); completion(nil); return }
            guard (200..<300).contains(status), let body = reply["body"] as? String else { completion(nil); return }
            completion(try? JSONSerialization.jsonObject(with: Data(body.utf8)))
        }
    }
}
