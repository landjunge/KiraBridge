import Foundation

@main
struct TauriWorkerHarness {
    @MainActor static func main() async throws {
        let bundleID = "de.netzwerkpunkt.kirabridge"
        let commit = String(repeating: "a", count: 40)
        let info: [String: Any] = ["CFBundleExecutable": "KiraBridge", "KiraBridgeSourceCommit": commit,
                                    "KiraBridgeSystemProtocol": 1, "KiraBridgeFamilyWindowProtocol": 1]
        for marker in [true, false] {
            var reads: [String] = []
            func reviewInfo(_ key: String) -> Any? {
                reads.append(key)
                precondition(key == "KiraBridgeTauriReviewBundle")
                return marker
            }
            precondition(TauriSystemWorkerAdmission.isReview(reviewInfo))
            precondition(!TauriSystemWorkerAdmission.permitsWorker(bundleID: {
                fatalError("Review attempted to resolve the production identity")
            }, info: reviewInfo))
            precondition(reads == ["KiraBridgeTauriReviewBundle", "KiraBridgeTauriReviewBundle"])
        }
        precondition(TauriSystemWorkerAdmission.permitsWorker(bundleID: { bundleID }, info: { info[$0] }))
        precondition(!TauriSystemWorkerAdmission.permitsWorker(bundleID: { nil }, info: { info[$0] }))
        for (key, value) in [("CFBundleExecutable", "Other"), ("KiraBridgeSourceCommit", "unbound"),
                             ("KiraBridgeSystemProtocol", "1"), ("KiraBridgeFamilyWindowProtocol", "0")] {
            var mismatch = info
            mismatch[key] = value
            precondition(!TauriSystemWorkerAdmission.permitsWorker(bundleID: { bundleID }, info: { mismatch[$0] }))
        }
        var boolean = info
        boolean["KiraBridgeSystemProtocol"] = true
        precondition(!TauriSystemWorkerAdmission.permitsWorker(bundleID: { bundleID }, info: { boolean[$0] }))

        let identity = SystemBridge.WorkerIdentity(commit: commit, pid: 320, executable: "/synthetic/KiraBridge",
                                                    bundleID: bundleID, generation: "synthetic-generation",
                                                    protocolEnabled: true)
        let requestID = String(repeating: "b", count: 32)
        let valid: [String: Any] = ["protocol": 1,"revision": "system-v1:" + commit, "request_id": requestID,
              "principal": "local", "operation": "family.window.switch", "arguments": ["target": "threaddesk", "source_pid": 410]]
        var brokerCalls = 0
        func send(_ item: [String: Any], throwsUnknown: Bool = false,
                  as worker: SystemBridge.WorkerIdentity? = nil) async throws -> [String: Any] {
            let data = try JSONSerialization.data(withJSONObject: item)
            let reply = await SystemBridge.respond(data, identity: worker ?? identity) { operation, args in
                try await FamilyWindowNative.perform(operation, args) { request in
                    brokerCalls += 1
                    precondition(SystemBridgeRuntime.principal == "local")
                    precondition(request.target == "threaddesk" && request.sourcePID == 410)
                    if throwsUnknown { throw FamilyFailure("family_focus_unknown", unknown: true) }
                    if request.operation == "family.window.inspect" {
                        precondition(request.sourceStart == "100.000000")
                        return ["success": true, "effect": "none"]
                    }
                    precondition(request.operation == "family.window.switch" && request.sourceStart == nil)
                    return ["success": true, "active_product": request.target, "visible_family_windows": 1,
                            "actual_outer_bounds": ["x": 1, "y": 2, "width": 900, "height": 600]]
                }
            }
            precondition(SystemBridgeRuntime.principal.isEmpty)
            return reply
        }
        let success = try await send(valid)
        precondition(success["request_id"] as? String == requestID && success["protocol"] as? Int == 1)
        precondition(success["revision"] as? String == "system-v1:" + commit)
        precondition((success["helper"] as? [String:Any])?["pid"] as? Int == 320)
        precondition((success["result"] as? [String:Any])?["active_product"] as? String == "threaddesk")
        precondition(success["error"] == nil)
        var inspect = valid
        inspect["operation"] = "family.window.inspect"
        inspect["arguments"] = ["target": "threaddesk", "source_pid": 410, "source_start": "100.000000"]
        let effectless = try await send(inspect)
        precondition((effectless["result"] as? [String:Any])?["effect"] as? String == "none")
        precondition(brokerCalls == 2)

        for (field, bad, code) in [("protocol", false as Any, "invalid_arguments"),
                                   ("protocol", 2 as Any, "system_protocol_mismatch"),
                                   ("revision", "system-v1:wrong", "system_protocol_mismatch"),
                                   ("request_id", "wrong", "system_protocol_mismatch"),
                                   ("extra", "/not-an-argument", "system_protocol_mismatch")] {
            var invalid = valid
            invalid[field] = bad
            let reply = try await send(invalid)
            precondition((reply["error"] as? [String:Any])?["code"] as? String == code)
            precondition(reply["request_id"] as? String == "" && reply["result"] == nil)
        }
        let disabledIdentity = SystemBridge.WorkerIdentity(commit: commit, pid: 320, executable: "/synthetic/KiraBridge",
                                                           bundleID: bundleID, generation: "synthetic-generation",
                                                           protocolEnabled: false)
        let disabled = try await send(valid, as: disabledIdentity)
        precondition((disabled["error"] as? [String:Any])?["code"] as? String == "system_protocol_mismatch")
        for (field, bad) in [("principal", "remote" as Any), ("operation", "family.window.shell"),
                            ("arguments", ["target": "threaddesk", "source_pid": 1]),
                            ("arguments", ["target": "https://example.test/", "source_pid": 410]),
                            ("arguments", ["target": "threaddesk", "source_pid": 410, "path": "/outside"])] {
            var invalid = valid
            invalid[field] = bad
            let reply = try await send(invalid)
            precondition(reply["result"] == nil && reply["request_id"] as? String == requestID)
            precondition((reply["error"] as? [String:Any])?["effect_unknown"] as? Bool == false)
        }
        precondition(brokerCalls == 2)
        let uncertain = try await send(valid, throwsUnknown: true)
        precondition((uncertain["error"] as? [String:Any])?["effect_unknown"] as? Bool == true)
        precondition((uncertain["error"] as? [String:Any])?["code"] as? String == "family_focus_unknown")
        precondition(brokerCalls == 3 && uncertain["result"] == nil)

        let syntheticInput = Data("first\npartial".utf8)
        var pending = true
        var frames: [String] = []
        try SystemRequestFrames.read({ _ in
            defer { pending = false }
            return pending ? syntheticInput : Data()
        }, consume: { frames.append(String(decoding: $0, as: UTF8.self)) })
        precondition(frames == ["first"])
        print("Shared worker: Review blocked before metadata; exact Family frames dispatched only to the fixture broker")
    }
}
