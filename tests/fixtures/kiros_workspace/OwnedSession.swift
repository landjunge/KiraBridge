import Darwin
import Foundation

/// Uses real synthetic children in the existing Darwin transport. Only the
/// delivery of start and close-complete callbacks is controlled by the test.
@MainActor
final class FixtureTerminal: KirOSOwnedTerminal {
    private var handle: OpaquePointer?
    private(set) var closedReceipts: [(pid: Int32?, lease: String?)] = []
    private(set) var closeRequests = 0
    private(set) var starts = 0
    private let launcher: String
    private let work: String
    private let lease: String?
    private var complete: ((Int32) -> Void)?
    var onStart: (() -> Void)?
    var onExit: ((String) -> Void)?
    var onFailure: (() -> Void)?
    var processID: Int32? { handle.map(family_pty_pid) }
    var bridgeSessionID: String? { lease }

    init(launcher: String, work: String, lease: String?) {
        self.launcher = launcher
        self.work = work
        self.lease = lease
    }

    func show(focus: Bool) { starts += 1 }

    func deliverStart(_ path: String = "/bin/cat") {
        let command = strdup(path)!
        let term = strdup("TERM=dumb")!
        defer { free(command); free(term) }
        let code = [command, nil].withUnsafeBufferPointer { args in
            [term, nil].withUnsafeBufferPointer { env in
                family_pty_start_in_directory(&handle, launcher, path, args.baseAddress,
                                               env.baseAddress, work, 80, 24)
            }
        }
        precondition(code == 0 && processID != nil)
        onStart?()
    }

    func observeNaturalExit() {
        let deadline = Date().addingTimeInterval(3)
        var result: Int32 = EAGAIN
        var status: Int32 = 0
        while result == EAGAIN && Date() < deadline {
            result = family_pty_poll_exit(handle, &status)
            if result == EAGAIN { usleep(1_000) }
        }
        precondition(result == 0 && status == 0)
        onExit?("family.kirosEnded")
    }

    func close(onClosed: ((Int32) -> Void)?) {
        closeRequests += 1
        precondition(complete == nil)
        complete = onClosed
    }

    func deliverClose() {
        closedReceipts.append((processID, lease))
        let status = handle == nil ? 0 : family_pty_close(&handle, nil)
        precondition(handle == nil)
        complete?(status)
    }

    func duplicateClose() { complete?(0) }
    func failClose() { complete?(EIO) }
}

@main
struct Check {
    @MainActor static func main() {
        let launcher = CommandLine.arguments[1]
        let work = CommandLine.arguments[2]
        func terminal(_ tag: String?) -> FixtureTerminal { FixtureTerminal(launcher: launcher, work: work, lease: tag) }
        func key() -> KirOSSelectedSlot.Key { .init(team: UUID(), pane: UUID(), member: UUID()) }
        func verifyReaped(_ pid: Int32) {
            precondition(waitpid(pid, nil, WNOHANG) == -1 && errno == ECHILD)
        }

        let chosen = key(), foreign = key()
        let main = KirOSOwnedSession(), other = KirOSOwnedSession()
        let first = terminal("synthetic#1"), independent = terminal("synthetic#foreign")
        precondition(main.start(for: chosen) { first })
        precondition(other.start(for: foreign) { independent })
        first.deliverStart()
        independent.deliverStart()
        let firstPID = first.processID!, foreignPID = independent.processID!
        precondition(firstPID != foreignPID)
        precondition(main.phase == .running(.init(pid: firstPID, session: "synthetic#1")))
        precondition(other.phase == .running(.init(pid: foreignPID, session: "synthetic#foreign")))
        precondition(!main.start(for: foreign) { fatalError("overlapping start") })
        precondition(main.key == chosen && main.terminal === first)
        var replies: [Bool] = []
        main.close { replies.append($0) }
        main.close { replies.append($0) }
        first.onExit?("duplicate while closing")
        first.onStart?()
        precondition(first.closeRequests == 1 && main.phase == .closing && replies.isEmpty)
        first.deliverClose()
        precondition(first.closedReceipts.count == 1 && first.closedReceipts[0].pid == firstPID)
        precondition(first.closedReceipts[0].lease == "synthetic#1" && replies == [true, true])
        verifyReaped(firstPID)
        precondition(independent.processID == foreignPID && independent.closeRequests == 0)

        let second = terminal("synthetic#2")
        precondition(main.start(for: chosen) { second })
        main.close { replies.append($0) }
        second.deliverStart()
        let latePID = second.processID!
        first.duplicateClose()
        first.onStart?()
        first.onExit?("late old callback")
        precondition(main.phase == .closing && main.terminal === second && main.key == chosen)
        second.deliverClose()
        // The driver delivered a late start; the native owner never marked it running.
        precondition(second.closedReceipts.count == 1 && second.closedReceipts[0].pid == latePID)
        precondition(second.closedReceipts[0].lease == "synthetic#2" && replies == [true, true, true])
        verifyReaped(latePID)
        second.duplicateClose()
        precondition(main.phase == .idle && replies == [true, true, true])

        let preparing = terminal("synthetic#preparing-only")
        precondition(main.start(for: chosen) { preparing })
        precondition(main.phase == .preparing && preparing.processID == nil)
        main.close { replies.append($0) }
        preparing.deliverClose()
        precondition(preparing.closedReceipts.count == 1 && preparing.closedReceipts[0].pid == nil)
        precondition(preparing.closedReceipts[0].lease == "synthetic#preparing-only")
        preparing.duplicateClose()
        precondition(main.phase == .idle && replies == [true, true, true, true])

        let standalone = terminal(nil)
        precondition(main.start(for: chosen) { standalone })
        standalone.deliverStart()
        let standalonePID = standalone.processID!
        precondition(main.phase == .running(.init(pid: standalonePID, session: nil)))
        main.close()
        standalone.deliverClose()
        precondition(standalone.closedReceipts[0].pid == standalonePID && standalone.closedReceipts[0].lease == nil)
        verifyReaped(standalonePID)

        let natural = terminal("synthetic#natural")
        precondition(main.start(for: chosen) { natural })
        natural.deliverStart("/usr/bin/true")
        let naturalPID = natural.processID!
        natural.observeNaturalExit()
        precondition(main.phase == .closing && natural.closeRequests == 1)
        natural.deliverClose()
        precondition(main.phase == .idle && main.exitMessage == "family.kirosEnded")
        precondition(natural.closedReceipts.map(\.lease) == ["synthetic#natural"])
        verifyReaped(naturalPID)

        let rendererFailure = terminal("synthetic#renderer-failure")
        precondition(main.start(for: chosen) { rendererFailure })
        rendererFailure.deliverStart()
        let failedPID = rendererFailure.processID!
        rendererFailure.onFailure?()
        rendererFailure.onFailure?()
        precondition(main.phase == .closing && rendererFailure.closeRequests == 1)
        rendererFailure.deliverClose()
        precondition(main.phase == .idle && main.exitMessage == "family.kirosUnavailable")
        precondition(rendererFailure.closedReceipts[0].pid == failedPID)
        precondition(rendererFailure.closedReceipts.map(\.lease) == ["synthetic#renderer-failure"])
        verifyReaped(failedPID)

        let unconfirmed = terminal("synthetic#unknown")
        precondition(main.start(for: chosen) { unconfirmed })
        main.close { replies.append($0) }
        unconfirmed.failClose()
        precondition(main.phase == .cleanupUnconfirmed && replies.last == false)
        precondition(!main.start(for: foreign) { fatalError("start after unknown cleanup") })
        main.close { replies.append($0) }
        precondition(unconfirmed.closeRequests == 1 && replies.suffix(2) == [false, false])
        other.close()
        independent.deliverClose()
        verifyReaped(foreignPID)
        print("Exact owned PID and lease cleaned once across prepare cancellation, natural exit, renderer error, duplicate events, and a separate child")
    }
}
