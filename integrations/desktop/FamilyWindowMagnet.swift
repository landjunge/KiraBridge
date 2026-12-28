import AppKit
import Darwin

/// Shared outer window geometry in AppKit desktop points, with the origin at the lower left.
struct FamilyMagnetFrame: Codable, Equatable {
    let x: Double
    let y: Double
    let width: Double
    let height: Double

    init(_ frame: NSRect) {
        x = frame.minX
        y = frame.minY
        width = frame.width
        height = frame.height
    }

    var rect: NSRect { NSRect(x: x, y: y, width: width, height: height) }
    var isValid: Bool { [x, y, width, height].allSatisfy(\.isFinite) && width > 0 && height > 0 }
}

struct FamilyMagnetState: Codable, Equatable {
    let version = 1
    var revision: UInt64 = 0
    var enabled = true
    var frame: FamilyMagnetFrame?

    enum CodingKeys: String, CodingKey { case version, revision, enabled, frame }

    init() {}

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        guard try values.decode(Int.self, forKey: .version) == version else {
            throw CocoaError(.fileReadUnsupportedScheme)
        }
        revision = try values.decode(UInt64.self, forKey: .revision)
        enabled = try values.decode(Bool.self, forKey: .enabled)
        frame = try values.decodeIfPresent(FamilyMagnetFrame.self, forKey: .frame)
        if let frame, !frame.isValid { throw CocoaError(.fileReadCorruptFile) }
    }
}

/// Each native host updates only its own primary window. A flock serializes writers,
/// and an atomic replacement gives every reader a complete snapshot.
struct FamilyMagnetStore {
    let directory: URL
    private var stateURL: URL { directory.appendingPathComponent("state.json") }
    private var lockURL: URL { directory.appendingPathComponent("state.lock") }

    static func standard() -> Self {
        let home = ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"]
            .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath) }
            ?? FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/KiraBridge Family", isDirectory: true)
        return Self(directory: home.appendingPathComponent("Window Magnet", isDirectory: true))
    }

    func read() throws -> FamilyMagnetState {
        do {
            return try JSONDecoder().decode(FamilyMagnetState.self, from: Data(contentsOf: stateURL))
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
            return FamilyMagnetState()
        }
    }

    func join(at frame: NSRect, hasPeers: Bool) throws -> FamilyMagnetState {
        try update { state in
            if state.enabled && (!hasPeers || state.frame == nil) { state.frame = FamilyMagnetFrame(frame) }
        }
    }

    func publish(_ frame: NSRect) throws -> FamilyMagnetState {
        try update { state in
            if state.enabled { state.frame = FamilyMagnetFrame(frame) }
        }
    }

    func toggle(using frame: NSRect) throws -> FamilyMagnetState {
        try update { state in
            state.enabled.toggle()
            state.frame = state.enabled ? FamilyMagnetFrame(frame) : nil
        }
    }

    private func update(_ transform: (inout FamilyMagnetState) -> Void) throws -> FamilyMagnetState {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let descriptor = open(lockURL.path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        defer { close(descriptor) }
        while flock(descriptor, LOCK_EX) != 0 {
            if errno != EINTR { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        }
        let previous = try read()
        var state = previous
        transform(&state)
        if let frame = state.frame, !frame.isValid { throw CocoaError(.fileWriteUnknown) }
        guard state != previous else { return state }
        state.revision &+= 1
        try JSONEncoder().encode(state).write(to: stateURL, options: .atomic)
        return state
    }
}

final class FamilyWindowMagnet {
    static let minimumFrameSize = NSSize(width: 820, height: 640)
    static let bundleIDs: [String: String] = [
        "kirabridge": "de.netzwerkpunkt.kirabridge",
        "threaddesk": "de.netzwerkpunkt.threaddesk.tauri",
        "4allpass": "de.netzwerkpunkt.fourallpass",
        "tollgate": "de.netzwerkpunkt.tollgate",
        "agent-authority": "de.agentauthority.observer",
        "kiros": "de.netzwerkpunkt.kiros",
    ]

    // Launch Services can point to an archive or a retired build with the same ID.
    static func installedURL(_ product: String) -> URL? {
        let names = ["kirabridge":"KiraBridge", "kiros":"KirOS", "agent-authority":"Agent Authority",
                     "threaddesk":"ThreadDesk", "tollgate":"TollGate", "4allpass":"4AllPass"]
        guard let name = names[product] else { return nil }
        return URL(fileURLWithPath: "/Applications", isDirectory: true)
            .appendingPathComponent(name + ".app", isDirectory: true)
    }

    static func centeredFrame(size: NSSize, in workArea: NSRect) -> NSRect {
        let width = min(size.width, workArea.width).rounded()
        let height = min(size.height, workArea.height).rounded()
        return NSRect(x: (workArea.midX - width / 2).rounded(),
                      y: (workArea.midY - height / 2).rounded(),
                      width: width, height: height)
    }

    static let icon: NSImage = {
        let image = NSImage(size: NSSize(width: 17, height: 17), flipped: false) { _ in
            let path = NSBezierPath()
            path.move(to: NSPoint(x: 4, y: 10.5))
            path.line(to: NSPoint(x: 4, y: 6.5))
            path.curve(to: NSPoint(x: 13, y: 6.5),
                       controlPoint1: NSPoint(x: 4, y: 0.5), controlPoint2: NSPoint(x: 13, y: 0.5))
            path.line(to: NSPoint(x: 13, y: 10.5))
            for x in [4.0, 13.0] {
                path.move(to: NSPoint(x: x, y: 13.1))
                path.line(to: NSPoint(x: x, y: 15))
            }
            path.lineWidth = 2
            path.lineCapStyle = .round
            NSColor.black.setStroke()
            path.stroke()
            return true
        }
        image.isTemplate = true
        return image
    }()

    private weak var window: NSWindow?
    private let store: FamilyMagnetStore
    private let isForeground: () -> Bool
    private let workAreas: () -> [NSRect]
    private var watcher: DispatchSourceFileSystemObject?
    private var observers: [NSObjectProtocol] = []
    private var pendingPublish: Timer?
    private var applying = false
    private(set) var state: FamilyMagnetState?
    var onStateChange: ((FamilyMagnetState?) -> Void)?

    static func hasRunningPeers() -> Bool {
        let ownPID = ProcessInfo.processInfo.processIdentifier
        return NSWorkspace.shared.runningApplications.contains { application in
            application.processIdentifier != ownPID && application.activationPolicy == .regular
                && application.bundleIdentifier.map { bundleIDs.values.contains($0) } == true
        }
    }

    static func launchTarget(
        preferredBundle: URL?,
        runningBundles: [URL],
        installedBundle: URL?
    ) -> (bundle: URL?, createsNewInstance: Bool) {
        guard runningBundles.count <= 1 else { return (nil, false) }
        return (runningBundles.first ?? preferredBundle ?? installedBundle, false)
    }

    // --system-operation shares KiraBridge's bundle ID but runs as an
    // accessory. Neither it nor a prohibited snapshot owns the Family UI.
    static func ownsDesktop(_ policy: NSApplication.ActivationPolicy) -> Bool {
        policy == .regular
    }

    static func runningOwners(_ product: String) -> [NSRunningApplication] {
        guard let id = bundleIDs[product] else { return [] }
        return NSRunningApplication.runningApplications(withBundleIdentifier: id)
            .filter { $0.processIdentifier != getpid() && !$0.isTerminated && ownsDesktop($0.activationPolicy) }
    }

    static func runningKirOS() -> [NSRunningApplication] { runningOwners("kiros") }

    /// The release-independent descriptor is held until the AppKit process exits.
    /// A snapshot has no live workspace and does not participate.
    static func claimKirOS(directory: URL) throws -> Int32? {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let path = directory.appendingPathComponent("owner.lock").path
        let fd = open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0o600)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        var keep = false
        defer { if !keep { close(fd) } }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == getuid(), info.st_mode & 0o077 == 0 else {
            throw POSIXError(.EACCES)
        }
        while flock(fd, LOCK_EX | LOCK_NB) != 0 {
            if errno == EWOULDBLOCK { return nil }
            if errno != EINTR { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        }
        keep = true
        return fd
    }

    static let kirOSReopen = Notification.Name("de.netzwerkpunkt.kiros.reopen")

    static let bridgeReopen = Notification.Name("de.netzwerkpunkt.kirabridge.reopen")

    static func reopenKirOS(_ application: NSRunningApplication, completion: @escaping (Bool) -> Void) {
        guard !application.isTerminated else { completion(false); return }
        if application.isHidden { _ = application.unhide() }
        let pid = application.processIdentifier
        DistributedNotificationCenter.default().postNotificationName(
            application.bundleIdentifier == bundleIDs["kirabridge"] ? bridgeReopen : kirOSReopen, object: String(pid), userInfo: nil, deliverImmediately: true
        )
        guard application.isActive || application.activate(options: [.activateIgnoringOtherApps]) else {
            completion(false)
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
            completion(!application.isTerminated && NSWorkspace.shared.frontmostApplication?.processIdentifier == pid)
        }
    }

    // An explicit release binding takes priority. Never choose an arbitrary
    // Launch Services match or request a second instance on a path conflict.
    static func uniqueTarget(_ product: String, preferred: URL?, running: [URL]) -> URL? {
        guard let installed = installedURL(product), running.count <= 1 else { return nil }
        let expected = preferred ?? installed
        if product == "threaddesk", expected.path != installed.path { return nil }
        let target = launchTarget(preferredBundle: preferred, runningBundles: running,
                                  installedBundle: installed)
        guard expected.isFileURL, expected.standardizedFileURL.path == expected.path,
              !target.createsNewInstance, target.bundle?.path == expected.path,
              running.allSatisfy({ $0.path == expected.path }) else { return nil }
        return expected
    }

    enum FocusFailure: String, Error {
        case ambiguous = "family.multipleOwners"
        case unavailable = "family.targetUnavailable"
        case unconfirmed = "family.focusUnconfirmed"
    }

    /// The user's native icon click uses Launch Services only for fixed Family bundle identities.
    /// The authenticated WebKit and MCP switch path retains its existing contract.
    static func focus(_ product: String, preferredBundle: URL? = nil,
                      completion: @escaping (Result<Void, FocusFailure>) -> Void) {
        guard let id = bundleIDs[product] else { completion(.failure(.unavailable)); return }
        let workspace = NSWorkspace.shared
        let instances: [NSRunningApplication]
        if product == "kiros" || product == "kirabridge" {
            let peers = runningOwners(product)
            if NSRunningApplication.current.bundleIdentifier == id {
                guard peers.isEmpty else { completion(.failure(.ambiguous)); return }
                completion(NSRunningApplication.current.isActive ? .success(()) : .failure(.unconfirmed))
                return
            }
            guard peers.count <= 1 else { completion(.failure(.ambiguous)); return }
            if let peer = peers.first {
                reopenKirOS(peer) { completion($0 ? .success(()) : .failure(.unconfirmed)) }
                return
            }
            instances = []
        } else if product == "threaddesk" {
            instances = NSRunningApplication.runningApplications(withBundleIdentifier: id)
                .filter { !$0.isTerminated }
            guard instances.count <= 1 else { completion(.failure(.ambiguous)); return }
            guard instances.allSatisfy({ $0.bundleURL != nil }) else {
                completion(.failure(.unconfirmed))
                return
            }
        } else {
            instances = NSRunningApplication.runningApplications(withBundleIdentifier: id)
                .filter { !$0.isTerminated && $0.bundleURL != nil }
        }
        guard let url = uniqueTarget(product, preferred: preferredBundle,
                                     running: instances.compactMap(\.bundleURL)),
              instances.count <= 1, Bundle(url: url)?.bundleIdentifier == id,
              product != "threaddesk" || url.resolvingSymlinksInPath().path == url.path else {
            completion(.failure(.unavailable))
            return
        }
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        configuration.createsNewApplicationInstance = false
        workspace.openApplication(at: url, configuration: configuration) { application, error in
            DispatchQueue.main.async {
                let opened = error == nil
                        && application?.bundleIdentifier == id
                        && application?.bundleURL?.standardizedFileURL == url.standardizedFileURL
                let sameOwner = product != "threaddesk" || instances.isEmpty ||
                    instances.first?.processIdentifier == application?.processIdentifier
                completion(opened && sameOwner ? .success(()) : .failure(.unconfirmed))
            }
        }
    }

    init(window: NSWindow, store: FamilyMagnetStore = .standard(),
         initialFrame: NSRect, hasPeers: Bool,
         isForeground: @escaping () -> Bool = { NSApp.isActive },
         workAreas: @escaping () -> [NSRect] = { NSScreen.screens.map(\.visibleFrame) }) {
        self.window = window
        self.store = store
        self.isForeground = isForeground
        self.workAreas = workAreas
        window.minSize = NSSize(width: min(Self.minimumFrameSize.width, initialFrame.width),
                                height: min(Self.minimumFrameSize.height, initialFrame.height))
        window.setFrame(initialFrame, display: false)
        state = try? store.join(at: initialFrame, hasPeers: hasPeers)
        applyState()
        watch()
        let center = NotificationCenter.default
        for event in [NSWindow.didMoveNotification, NSWindow.didResizeNotification] {
            observers.append(center.addObserver(forName: event, object: window, queue: .main) {
                [weak self] _ in self?.schedulePublish()
            })
        }
        for event in [NSWindow.didBecomeKeyNotification, NSWindow.didDeminiaturizeNotification] {
            observers.append(center.addObserver(forName: event, object: window, queue: .main) {
                [weak self] _ in self?.refresh(force: true)
            })
        }
    }

    deinit {
        watcher?.cancel()
        pendingPublish?.invalidate()
        for observer in observers { NotificationCenter.default.removeObserver(observer) }
    }

    func toggle() {
        guard let window else { return }
        pendingPublish?.invalidate()
        pendingPublish = nil
        state = try? store.toggle(using: window.frame)
        watch()
        applyState()
    }

    func refresh(force: Bool = false) {
        let next = try? store.read()
        guard force || next != state else { return }
        let movedElsewhere = next?.frame != state?.frame || next?.enabled != state?.enabled
        if movedElsewhere {
            pendingPublish?.invalidate()
            pendingPublish = nil
        }
        state = next
        applyState()
    }

    private func applyState() {
        onStateChange?(state)
        guard let state, state.enabled, let frame = state.frame?.rect, let window,
              !window.isMiniaturized, !window.styleMask.contains(.fullScreen),
              window.frame != frame else { return }
        let areas = workAreas()
        // A stored frame may refer to a monitor that was disconnected.
        guard areas.isEmpty || areas.contains(where: { $0.intersects(frame) }) else { return }
        applying = true
        window.setFrame(frame, display: true)
        applying = false
    }

    private func schedulePublish() {
        guard !applying, state?.enabled == true, canPublish, pendingPublish == nil else { return }
        let timer = Timer(timeInterval: 1.0 / 30.0, repeats: false) { [weak self] _ in
            self?.publishWindowFrame()
        }
        pendingPublish = timer
        RunLoop.main.add(timer, forMode: .common)
        RunLoop.main.add(timer, forMode: .eventTracking)
    }

    private var canPublish: Bool {
        guard let window else { return false }
        return isForeground() && window.isKeyWindow && window.isVisible && !window.isMiniaturized
            && !window.styleMask.contains(.fullScreen)
    }

    private func publishWindowFrame() {
        pendingPublish = nil
        guard canPublish, let window, state?.frame?.rect != window.frame else { return }
        state = try? store.publish(window.frame)
        onStateChange?(state)
    }

    private func watch() {
        guard watcher == nil else { return }
        let descriptor = open(store.directory.path, O_EVTONLY | O_CLOEXEC)
        guard descriptor >= 0 else { return }
        let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: descriptor,
                                                               eventMask: [.write, .rename, .delete],
                                                               queue: .main)
        source.setEventHandler { [weak self] in self?.refresh() }
        source.setCancelHandler { close(descriptor) }
        watcher = source
        source.resume()
    }
}
