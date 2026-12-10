import AppKit

@MainActor
private final class FixtureDashboard: TollGatePilotDashboard {
    let dashboardView = NSView()
    var dashboardReady = false
    var reusable = true
    var confirmCleanup = true
    var stopCount = 0
    var cleanupCount = 0
    private(set) var beginCount = 0
    private var ready: (() -> Void)?
    private var end: ((TollGateFamilySession.EndReason) -> Void)?

    func begin(onReady: (@MainActor () -> Void)?,
               onEnd: @escaping @MainActor (TollGateFamilySession.EndReason) -> Void) {
        beginCount += 1
        ready = onReady
        end = onEnd
    }

    func finishLoading() { dashboardReady = true; ready?(); ready = nil }
    func endNaturally() { end?(.ended) }
    func stop() { stopCount += 1; ready = nil; end = nil }
    func cleanupConfirmed() async -> Bool { cleanupCount += 1; return confirmCleanup }
}

@main
struct TauriPilotHarness {
    @MainActor static func main() async {
        var visible: NSView?
        var replies: [String] = []
        let host = FamilyTauriTollGatePilot(present: { visible = $0 }, report: { _ in })
        let child = FixtureDashboard()
        var starts = 0
        precondition(!host.isSelected(configured: { false }))

        var authenticate: ((Bool) -> Void)?
        host.open(current: { true }, probe: { authenticate = $0 }, start: { _ in
            fatalError("A dismissed request cannot start a helper")
        }, reply: { replies.append($0) })
        host.open(current: { true }, probe: { _ in fatalError("Duplicate probe") },
                  start: { _ in fatalError("Duplicate start") }, reply: { replies.append($0) })
        host.hide()
        authenticate?(true)
        precondition(replies == ["failed", "failed"] && starts == 0)
        replies.removeAll()

        host.open(current: { true }, probe: { $0(false) }, start: { _ in fatalError("Unauthenticated launch") },
                  reply: { replies.append($0) })
        precondition(replies == ["failed"])
        replies.removeAll()
        host.open(current: { true }, probe: { $0(true); $0(true) }, start: { check in
            try check()
            starts += 1
            return child
        }, reply: { replies.append($0) })
        await until { child.beginCount == 1 }
        precondition(replies.isEmpty && visible === child.dashboardView && starts == 1)
        child.finishLoading()
        precondition(replies == ["focused"])
        host.hide()
        precondition(visible == nil && child.stopCount == 0 && host.isSelected(configured: { false }))
        host.open(current: { true }, probe: { $0(true) }, start: { _ in fatalError("Existing session must be reused") },
                  reply: { replies.append($0) })
        precondition(replies == ["focused", "focused"] && visible === child.dashboardView)
        child.endNaturally()
        await until { !host.transitioning }
        precondition(visible == nil && child.stopCount == 1 && child.cleanupCount == 1)

        let closing = FamilyTauriTollGatePilot(present: { _ in fatalError("Late process became visible") }, report: { _ in })
        let late = FixtureDashboard()
        late.confirmCleanup = false
        var release: CheckedContinuation<Void, Never>?
        closing.open(current: { true }, probe: { $0(true) }, start: { check in
            try check()
            await withCheckedContinuation { release = $0 }
            return late
        }, reply: { replies.append($0) })
        await until { release != nil }
        var drains: [Bool] = []
        closing.drain { drains.append($0) }
        closing.drain { drains.append($0) }
        precondition(drains.isEmpty)
        release?.resume()
        await until { drains.count == 2 }
        precondition(drains == [false, false] && late.stopCount == 1 && late.cleanupCount == 1 && late.beginCount == 0)
        precondition(closing.isSelected(configured: { false }))
        print("opt-in fixture auth, retained view, natural end, late startup and single cleanup")
    }

    @MainActor private static func until(_ ready: () -> Bool) async {
        let end = ProcessInfo.processInfo.systemUptime + 3
        while !ready() && ProcessInfo.processInfo.systemUptime < end {
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        precondition(ready(), "Fixture transition did not complete")
    }
}
