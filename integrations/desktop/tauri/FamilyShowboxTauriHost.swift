import AppKit
import ObjectiveC
@preconcurrency import WebKit

/// The Tauri window and its native layout own the two sidebar content slots.
/// Keep each product's document retained in its own WKWebView, as in AppKit.
@MainActor
private final class FamilyShowboxTauriHost: NSObject {
    private weak var window: NSWindow?
    private weak var console: WKWebView?
    private let slots: [FamilyShowboxSide: NSView]
    private let store: WKWebsiteDataStore
    private let preferences: UserDefaults
    private var workspace = FamilyShowboxWorkspace.kirabridge
    private var surfaces: [FamilyShowboxChannel: FamilyShowboxSurface] = [:]
    private var consoleReady = false
    private var language = "de"
    private var theme = "dark"

    private static let unavailable: Int32 = -1
    private static let invalid: Int32 = -2
    private static let duplicate: Int32 = -3
    private static var associationKey: UInt8 = 0

    private init(window: NSWindow, console: WKWebView, left: NSView, right: NSView,
                 store: WKWebsiteDataStore, preferences: UserDefaults) {
        self.window = window
        self.console = console
        slots = [.links: left, .rechts: right]
        self.store = store
        self.preferences = preferences
        super.init()
        NotificationCenter.default.addObserver(self, selector: #selector(windowClosed),
                                               name: NSWindow.willCloseNotification, object: window)
    }

    static func attach(window: NSWindow, console: WKWebView, left: NSView, right: NSView) -> Int32 {
        guard Bundle.main.bundleIdentifier == FamilyShowboxChannel.productionBundleID else { return unavailable }
        let store = console.configuration.websiteDataStore
        guard store.isPersistent, store === WKWebsiteDataStore.default() else { return unavailable }
        guard console.window === window, left.window === window, right.window === window,
              left !== right, left !== console, right !== console,
              !left.isDescendant(of: right), !right.isDescendant(of: left),
              !left.isDescendant(of: console), !right.isDescendant(of: console),
              !console.isDescendant(of: left), !console.isDescendant(of: right)
        else { return invalid }
        guard attached(to: window) == nil else { return duplicate }
        let host = FamilyShowboxTauriHost(window: window, console: console, left: left, right: right,
                                         store: store, preferences: .standard)
        objc_setAssociatedObject(window, &associationKey, host, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        return host.options
    }

    static func attached(to window: NSWindow) -> FamilyShowboxTauriHost? {
        objc_getAssociatedObject(window, &associationKey) as? FamilyShowboxTauriHost
    }

    private func channel(_ side: FamilyShowboxSide) -> FamilyShowboxChannel {
        FamilyShowboxChannel(workspace: workspace, side: side)
    }

    // Bits 0 and 1 are left enabled/open; bits 2 and 3 are right enabled/open.
    private var options: Int32 {
        let left = channel(.links), right = channel(.rechts)
        return (left.enabled(in: preferences) ? 1 : 0) | (left.isOpen(in: preferences) ? 2 : 0) |
            (right.enabled(in: preferences) ? 4 : 0) | (right.isOpen(in: preferences) ? 8 : 0)
    }

    private func reconcile() {
        guard let window else { return }
        let canLoad = consoleReady && FamilyShowboxChannel.ownsProductionConsole(console?.url)
        if canLoad {
            for side in FamilyShowboxSide.allCases {
                let key = channel(side)
                guard let slot = slots[side], slot.window === window, key.enabled(in: preferences),
                      surfaces[key] == nil,
                      let surface = FamilyShowboxSurface(channel: key, origin: FamilyShowboxChannel.panelOrigin,
                                                         store: store, language: language, theme: theme)
                else { continue }
                surface.view.frame = slot.bounds
                surface.view.autoresizingMask = [.width, .height]
                slot.addSubview(surface.view)
                surfaces[key] = surface
            }
        }
        for (key, surface) in surfaces {
            let attached = surface.view.window === window
            // Once admitted, the player remains independent of console reconnects.
            surface.setShown(attached && key.workspace == workspace && key.isOpen(in: preferences))
        }
    }

    func apply(_ action: Int32, _ first: Int32, _ second: Int32, _ third: Int32) -> Int32 {
        switch action {
        case 0:
            return options
        case 1:
            guard first == 0 || first == 1 else { return Self.invalid }
            let ready = first == 1
            guard !ready || FamilyShowboxChannel.ownsProductionConsole(console?.url) else { return Self.unavailable }
            consoleReady = ready
        case 2:
            guard first == 0 || first == 1 else { return Self.invalid }
            workspace = first == 0 ? .kirabridge : .kiros
        case 3, 4:
            guard (first == 0 || first == 1), (second == 0 || second == 1), (third == 0 || third == 1)
            else { return Self.invalid }
            let key = FamilyShowboxChannel(workspace: first == 0 ? .kirabridge : .kiros,
                                           side: second == 0 ? .links : .rechts)
            if action == 3 {
                key.setEnabled(third == 1, in: preferences)
                if third == 0 { surfaces.removeValue(forKey: key)?.remove() }
            } else if key.enabled(in: preferences) {
                key.setOpen(third == 1, in: preferences)
            }
        case 5:
            guard (first == 0 || first == 1), (second == 0 || second == 1) else { return Self.invalid }
            language = first == 0 ? "de" : "en"
            theme = second == 0 ? "light" : "dark"
            for surface in surfaces.values { surface.setAppearance(language: language, theme: theme) }
        case 6:
            detach()
            return 0
        default:
            return Self.invalid
        }
        reconcile()
        return options
    }

    @objc private func windowClosed(_ event: Notification) { detach() }

    private func detach() {
        guard let window else { return }
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: window)
        for surface in surfaces.values { surface.remove() }
        surfaces.removeAll()
        objc_setAssociatedObject(window, &Self.associationKey, nil, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
    }
}

/// Called only by the native Tauri host's main-thread platform callback.
/// The arguments are borrowed AppKit objects owned by that window/layout.
@MainActor
@_cdecl("kirabridge_family_showbox_attach")
public func attachKiraBridgeFamilyShowbox(
    _ window: UnsafeMutableRawPointer, _ console: UnsafeMutableRawPointer,
    _ left: UnsafeMutableRawPointer, _ right: UnsafeMutableRawPointer
) -> Int32 {
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(window).takeUnretainedValue() as? NSWindow,
          let console = Unmanaged<AnyObject>.fromOpaque(console).takeUnretainedValue() as? WKWebView,
          let left = Unmanaged<AnyObject>.fromOpaque(left).takeUnretainedValue() as? NSView,
          let right = Unmanaged<AnyObject>.fromOpaque(right).takeUnretainedValue() as? NSView
    else { return -2 }
    return FamilyShowboxTauriHost.attach(window: window, console: console, left: left, right: right)
}

@MainActor
@_cdecl("kirabridge_family_showbox_apply")
public func applyKiraBridgeFamilyShowbox(
    _ window: UnsafeMutableRawPointer, _ action: Int32, _ first: Int32, _ second: Int32, _ third: Int32
) -> Int32 {
    guard Thread.isMainThread,
          let window = Unmanaged<AnyObject>.fromOpaque(window).takeUnretainedValue() as? NSWindow,
          let host = FamilyShowboxTauriHost.attached(to: window)
    else { return -1 }
    return host.apply(action, first, second, third)
}
