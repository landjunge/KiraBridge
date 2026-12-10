import Foundation

@main
struct WorkspaceDrainFixture {
    @MainActor static func main() async {
        let starting = KirOSPaneLifetime()
        let running = KirOSPaneLifetime()
        let alreadyEnded = KirOSPaneLifetime()
        let startID = UUID(), runningID = UUID(), endedID = UUID(), foreignID = UUID()
        running.recordStart(pid: 401, bridgeSessionID: "codex#fixture")
        alreadyEnded.recordStart(pid: 402, bridgeSessionID: nil)
        precondition(alreadyEnded.requestClose(nil))
        precondition(alreadyEnded.finishClose(confirmed: true).isEmpty)
        let identity = running.identity

        var paneResults: [Bool] = []
        precondition(running.requestClose { paneResults.append($0) })
        precondition(!running.requestClose { paneResults.append($0) })

        let drain = KirOSWorkspaceDrain()
        var results: [Bool] = []
        precondition(drain.acceptsWork)
        precondition(drain.begin([startID, runningID, endedID]) { results.append($0) })
        precondition(!drain.acceptsWork)
        precondition(!drain.begin([foreignID]) { results.append($0) })
        precondition(!running.requestClose { drain.completed(runningID, confirmed: $0) })
        precondition(!alreadyEnded.requestClose { drain.completed(endedID, confirmed: $0) })
        precondition(starting.requestClose { drain.completed(startID, confirmed: $0) })
        starting.recordStart(pid: 403, bridgeSessionID: "codex#late")
        precondition(starting.identity == nil)

        running.recordStart(pid: 999, bridgeSessionID: "codex#different")
        precondition(running.identity == identity && running.isClosing)
        running.finishClose(confirmed: true).forEach { $0(true) }
        precondition(paneResults == [true, true] && running.identity == identity && running.closed == true)
        drain.completed(runningID, confirmed: false)
        drain.completed(foreignID, confirmed: true)
        await nextTurn()
        precondition(results.isEmpty)

        starting.finishClose(confirmed: false).forEach { $0(false) }
        precondition(!starting.isClosing && starting.closed == false)
        precondition(starting.finishClose(confirmed: true).isEmpty)
        precondition(!starting.requestClose { paneResults.append($0) })
        precondition(paneResults == [true, true, false])
        await nextTurn()
        precondition(results == [false, false] && !drain.acceptsWork)
        precondition(!drain.begin([]) { results.append($0) })
        await nextTurn()
        precondition(results == [false, false, false])

        let idle = KirOSWorkspaceDrain()
        let completed = await withCheckedContinuation { pending in
            precondition(idle.begin([]) { pending.resume(returning: $0) })
            precondition(!idle.acceptsWork)
        }
        precondition(completed == true)
        print("exact owned pane identity, duplicate drain, late start, unconfirmed cleanup, empty drain")
    }

    private static func nextTurn() async {
        await withCheckedContinuation { pending in DispatchQueue.main.async { pending.resume() } }
    }
}
