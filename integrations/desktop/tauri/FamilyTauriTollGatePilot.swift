import AppKit

@MainActor
protocol TollGatePilotDashboard: AnyObject {
    var dashboardView: NSView { get }
    var dashboardReady: Bool { get }
    var reusable: Bool { get }
    func begin(onReady: (@MainActor () -> Void)?,
               onEnd: @escaping @MainActor (TollGateFamilySession.EndReason) -> Void)
    func stop()
    func cleanupConfirmed() async -> Bool
}

extension TollGateFamilySession: TollGatePilotDashboard {
    var dashboardView: NSView { view }
    var reusable: Bool { live && (try? admission.revalidate()) != nil }
}

/// Owns the opt-in dashboard in one main window. The existing session owns
/// executable admission, the loopback origin, and the lifetime pipe.
@MainActor
final class FamilyTauriTollGatePilot {
    enum Notice {
        case starting, inUse, ownerUnresolved, unconfigured, unavailable, ended, uncertain
    }

    typealias Starter = (@escaping () throws -> Void) async throws -> any TollGatePilotDashboard

    private struct Opening {
        let id: UUID
        let current: () -> Bool
        let reply: (String) -> Void
    }

    private struct Owned {
        let id: UUID
        let dashboard: any TollGatePilotDashboard
    }

    private let present: (NSView?) -> Void
    private let report: (Notice?) -> Void
    private var opening: Opening?
    private var pendingProbe: UUID?
    private var session: Owned?
    private var startup: Task<Void, Never>?
    private var cleanup: Task<Void, Never>?
    private var visible = false
    private var closing = false
    private var cleanupUnknown = false

    init(present: @escaping (NSView?) -> Void, report: @escaping (Notice?) -> Void) {
        self.present = present
        self.report = report
    }

    var transitioning: Bool { opening != nil || startup != nil || cleanup != nil }

    func isSelected(configured: () -> Bool) -> Bool {
        session != nil || cleanupUnknown || configured()
    }

    func open(current: @escaping () -> Bool, probe: (@escaping (Bool) -> Void) -> Void,
              start: @escaping Starter = startBoundPilot, reply: @escaping (String) -> Void) {
        guard current(), !closing, !transitioning else { reply("failed"); return }
        guard !cleanupUnknown else { report(.uncertain); reply("uncertain"); return }
        let id = UUID()
        opening = Opening(id: id, current: current, reply: reply)
        pendingProbe = id
        probe { [weak self] verified in
            guard let self, self.pendingProbe == id else { return }
            self.pendingProbe = nil
            guard verified, self.wants(id) else { self.finish(id, "failed"); return }
            if let session = self.session {
                guard session.dashboard.reusable else { self.finish(id, "failed"); return }
                self.show(session)
                if session.dashboard.dashboardReady { self.finish(id, "focused") }
                return
            }
            self.report(.starting)
            self.startup = Task { await self.start(id, using: start) }
        }
    }

    func hide() {
        if visible { present(nil) }
        if visible || opening != nil { report(nil) }
        visible = false
        if let opening { finish(opening.id, "failed") }
    }

    func drain(_ complete: @escaping (Bool) -> Void) {
        closing = true
        hide()
        let preparing = startup
        Task {
            await preparing?.value
            if let session { clean(session) }
            await cleanup?.value
            complete(!cleanupUnknown)
        }
    }

    private func wants(_ id: UUID) -> Bool {
        guard !closing, let opening, opening.id == id else { return false }
        return opening.current()
    }

    private func finish(_ id: UUID, _ outcome: String) {
        guard let opening, opening.id == id else { return }
        self.opening = nil
        pendingProbe = nil
        opening.reply(opening.current() ? outcome : "failed")
    }

    private func start(_ id: UUID, using start: Starter) async {
        defer { startup = nil }
        do {
            let dashboard = try await start {
                guard self.wants(id) else { throw FamilyFailure("family_source_changed") }
            }
            let owned = Owned(id: id, dashboard: dashboard)
            session = owned
            guard wants(id) else { clean(owned); finish(id, "failed"); return }
            show(owned)
            dashboard.begin(onReady: { [weak self] in
                guard let self, self.session?.id == id, self.visible else { return }
                self.report(nil)
                if let opening = self.opening { self.finish(opening.id, "focused") }
            }, onEnd: { [weak self] reason in
                guard let self, let current = self.session, current.id == id else { return }
                let wasVisible = self.visible
                self.clean(current)
                if let opening = self.opening { self.finish(opening.id, "failed") }
                if wasVisible { self.report(reason == .dashboardUnavailable ? .unavailable : .ended) }
            })
        } catch {
            let failure = error as? FamilyFailure
            cleanupUnknown = cleanupUnknown || failure?.unknown == true
            if wants(id) { report(Self.notice(error)) }
            finish(id, cleanupUnknown ? "uncertain" : "failed")
        }
    }

    private func show(_ owned: Owned) {
        visible = true
        present(owned.dashboard.dashboardView)
        report(owned.dashboard.dashboardReady ? nil : .starting)
    }

    private func clean(_ owned: Owned) {
        guard cleanup == nil, session?.id == owned.id else { return }
        if visible { present(nil) }
        visible = false
        owned.dashboard.stop()
        cleanup = Task {
            let confirmed = await owned.dashboard.cleanupConfirmed()
            cleanupUnknown = cleanupUnknown || !confirmed
            session = nil
            cleanup = nil
        }
    }

    private static func notice(_ error: Error) -> Notice {
        let failure = error as? FamilyFailure
        if failure?.unknown == true { return .uncertain }
        switch failure?.code ?? (error as? SystemBridgeFailure)?.code {
        case "family_tollgate_in_use": return .inUse
        case "family_tollgate_owner_unresolved", "macos_process_unavailable", "macos_process_limit", "macos_process_changed":
            return .ownerUnresolved
        default: return .unconfigured
        }
    }

    private static func startBoundPilot(check: @escaping () throws -> Void) async throws -> any TollGatePilotDashboard {
        try check()
        return try await TollGateFamilySession.startRegisteredPilot(check: check)
    }
}
