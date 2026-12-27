import Foundation

@main
struct FamilySwitchHarness {
    @MainActor static func main() async throws {
        let args = CommandLine.arguments
        switch args[1] {
        case "quote": print(familySwitchJsonString(args[2]))
        case "outcome":
            print(familySwitchOutcome(status: Int32(args[2])!, data: Data(args[4].utf8), appId: args[3]))
        case "installed":
            print(familyProductBundleInstalled(URL(fileURLWithPath: args[2]), expectedID: args[3]))
        case "admit":
            let value = try JSONSerialization.jsonObject(with: Data(args[2].utf8)) as! [String: Any]
            print(familySwitchAdmits(sameView: value["sameView"] as! Bool,
                mainFrame: value["mainFrame"] as! Bool, scheme: value["scheme"] as! String,
                host: value["host"] as! String, port: value["port"] as! Int, body: value["body"]!))
        case "dock":
            let value = try JSONSerialization.jsonObject(with: Data(args[2].utf8)) as! [String: Any]
            let route = familyDockAdmission(sameView: value["sameView"] as! Bool,
                mainFrame: value["mainFrame"] as! Bool, authenticated: value["authenticated"] as! Bool,
                ownsDocument: value["ownsDocument"] as! Bool, scheme: value["scheme"] as! String,
                host: value["host"] as! String, port: value["port"] as! Int,
                review: value["review"] as! Bool, body: value["body"]!)
            switch route {
            case .rejected: print("rejected")
            case .reviewUnavailable: print("review")
            case .target(let id): print(id)
            }
        case "dock-broker":
            try await exerciseBroker()
            print("verified scoped broker lifecycle")
        default: fatalError("unknown fixture mode")
        }
    }

    @MainActor private static func exerciseBroker() async throws {
        let home = URL(fileURLWithPath: "/synthetic/account")
        let app = URL(fileURLWithPath: "/Applications/KiraBridge.app")
        precondition(FamilyDockInstallation.installedHome(eligibleBuild: { false },
            bundle: { fatalError("Review inspected a bundle path") }, home: { fatalError("Review inspected home") }) == nil)
        precondition(FamilyDockInstallation.installedHome(eligibleBuild: { true },
            bundle: { URL(fileURLWithPath: "/tmp/review/KiraBridge.app") }, home: { fatalError("Stage inspected home") }) == nil)
        precondition(FamilyDockInstallation.installedHome(eligibleBuild: { true },
            bundle: { home.appendingPathComponent("Applications/KiraBridge.app") },
            home: { fatalError("Legacy user app inspected home") }, canonical: { _ in true }) == nil)
        precondition(FamilyDockInstallation.installedHome(eligibleBuild: { true },
            bundle: { app }, home: { home }, canonical: { _ in false }) == nil)
        precondition(FamilyDockInstallation.installedHome(eligibleBuild: { true },
            bundle: { app }, home: { home }, canonical: { $0 == app }) == home)

        let host = TauriFamilyDockSwitch()
        var epoch = 0
        var simulatedSpawns: [String] = []
        let badReceipt = Data(#"{"success":true,"active_product":"unexpected","visible_family_windows":1}"#.utf8)
        func focusedReceipt(_ target: String) throws -> Data {
            try JSONSerialization.data(withJSONObject: ["success": true, "active_product": target,
                "actual_outer_bounds": ["x": 1, "y": 2, "width": 900, "height": 600], "visible_family_windows": 1])
        }
        func request(_ target: String, allowed: Bool = true, authenticated: Bool = true, reload: String? = nil,
                     receipt: Data = Data(), status: Int32 = 0) async -> String {
            let captured = epoch
            return await withCheckedContinuation { result in
                host.perform(target, installedHome: { allowed ? home : nil }, current: { epoch == captured }, probe: { ready in
                    precondition(allowed, "Stage requested authentication")
                    if reload == "probe" { epoch += 1 }
                    ready(authenticated)
                }, run: { invocation, launch in
                    precondition(authenticated && allowed && reload != "probe")
                    return invocation.run(launch: launch) { cli, argv, environment, launch in
                        precondition(cli.path == "/synthetic/account/.local/bin/kirabridge")
                        precondition(argv == ["--principal", "local", "family", "switch", target, "--source-pid",
                                               String(ProcessInfo.processInfo.processIdentifier)])
                        precondition(environment["KIRABRIDGE_CONSOLE_EMBED"] == "1")
                        if reload == "before-spawn" { DispatchQueue.main.sync { epoch += 1 } }
                        try launch { simulatedSpawns.append(target) }
                        if reload == "after-spawn" { DispatchQueue.main.sync { epoch += 1 } }
                        return (status, receipt)
                    }
                }, reply: { result.resume(returning: $0) })
            }
        }

        let stage = await request("tollgate", allowed: false)
        let rejectedID = await request("/tmp/app")
        let guest = await request("threaddesk", authenticated: false)
        let oldProbe = await request("4allpass", reload: "probe")
        let lateLaunch = await request("agent-authority", reload: "before-spawn")
        precondition([stage, rejectedID, guest, oldProbe, lateLaunch] == ["missing", "failed", "failed", "failed", "failed"])
        precondition(simulatedSpawns.isEmpty)

        // A second click while waiting for the probe does not allocate another request.
        let blocked = await withCheckedContinuation { pending in
            host.perform("tollgate", installedHome: { home }, current: { true }, probe: { ready in
                host.perform("4allpass", installedHome: { fatalError("Duplicate opened installation") }, current: { true },
                             probe: { _ in fatalError("Duplicate ran an auth probe") }, reply: { pending.resume(returning: $0) })
                ready(false)
                ready(true)  // Ignore a substituted/duplicate completion.
            }, run: { _, _ in fatalError("Unauthenticated probe dispatched") }, reply: { precondition($0 == "failed") })
        }
        precondition(blocked == "failed")

        for target in ["threaddesk", "4allpass", "tollgate", "agent-authority"] {
            let focused = await request(target, receipt: try focusedReceipt(target))
            precondition(focused == "focused")
        }
        let refused = Data(#"{"success":false,"error":{"code":"denied","message":"refused"},"execution_outcome_unknown":false}"#.utf8)
        let failed = await request("threaddesk", receipt: refused, status: 2)
        let staleResult = await request("agent-authority", reload: "after-spawn", receipt: badReceipt)
        let noReplay = await request("threaddesk", receipt: try focusedReceipt("threaddesk"))
        precondition([failed, staleResult, noReplay] == ["failed", "failed", "uncertain"])
        precondition(simulatedSpawns == ["threaddesk", "4allpass", "tollgate", "agent-authority", "threaddesk", "agent-authority"])
    }
}
