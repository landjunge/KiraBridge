import Foundation
import ApplicationServices
import CoreGraphics

/// Synthetic production traversal/summary calls only. Never creates a real AX
/// element, inspects another application, asks for grants or posts UI effects.
@main
struct AccessibilityTreeHarness {
    @MainActor static func main() {
        let scenario = CommandLine.arguments[1]
        if scenario == "fourallpass_bounded_controls" {
            let region = "fourallpass-active-section"
            let button = "fourallpass-section-settings"
            let indicator = "fourallpass-vault-lock-status"
            let largeVault = (0..<2000).map { "fixture-entry-\($0)" }
            let children = ["root": [indicator, "navigation", region], "navigation": [button], region: largeVault]
            var visited: [String] = []
            let snapshot = try! SystemControl.observedTree(
                root: "root", maxDepth: 8, maxNodes: 16, maxBytes: 16384, budgetMS: 1500
            ) { node, _ in
                visited.append(node)
                let marker = try SystemControl.fourAllPassControlIdentifier(native: nil, dom: node)
                return SystemControl.TreeObservation(
                    node: node, token: node,
                    metadata: marker.map { ["identifier": $0] } ?? [:],
                    children: SystemControl.fourAllPassDescends(into: marker) ? children[node] ?? [] : []
                )
            }
            let nodes = snapshot.tree["nodes"] as! [[String: Any]]
            let projection = nodes.compactMap { $0["identifier"] as? String }
            let receipt: [String: Any] = [
                "complete": snapshot.tree["complete"] as! Bool, "visited": visited.count,
                "controls": projection.sorted(), "native_ui_calls": 0, "permission_requests": 0, "input_posts": 0,
            ]
            let bytes = try! JSONSerialization.data(withJSONObject: receipt, options: [.sortedKeys])
            print(String(data: bytes, encoding: .utf8)!)
            return
        }
        if scenario == "fourallpass_section_guard" {
            let path = "/Applications/4AllPass.app"
            let bundle = "de.netzwerkpunkt.fourallpass"
            let metadata: [String: Any] = [
                "value_omitted": true, "secure_value_redacted": false,
                "role": kAXButtonRole, "identifier": "", "title": "4AllPass · Einstellungen",
                "enabled": true,
            ]
            func matches(_ section: String, _ id: String) -> Bool {
                SystemControl.matchesFourAllPassSection(
                    section, bundle: bundle, appPath: path, expectedPath: path,
                    domIdentifier: id, metadata: metadata
                )
            }
            let receipt: [String: Any] = [
                "settings": matches("settings", "fourallpass-section-settings"),
                "other": matches("access", "fourallpass-section-settings"),
                "wrong_identifier": matches("settings", "fourallpass-section-browser"),
                "unlisted": matches("import", "fourallpass-section-import"),
                "native_ui_calls": 0, "permission_requests": 0, "input_posts": 0,
            ]
            let bytes = try! JSONSerialization.data(withJSONObject: receipt, options: [.sortedKeys])
            print(String(data: bytes, encoding: .utf8)!)
            return
        }
        if scenario.hasPrefix("fourallpass_lock_") {
            let path = "/Applications/4AllPass.app"
            let bundle = scenario == "fourallpass_lock_foreign_app"
                ? "org.example.other" : "de.netzwerkpunkt.fourallpass"
            let identifier = scenario == "fourallpass_lock_wrong_id"
                ? "logout" : "fourallpass-vault-lock-action"
            let title = scenario == "fourallpass_lock_wrong_name" ? "4AllPass · Sign out" : "4AllPass · Sperren"
            var attempts = 0
            let metadata: [String: Any] = [
                "revision": "observed", "value_omitted": true, "secure_value_redacted": false,
                "role": kAXButtonRole, "identifier": "", "title": title,
                "enabled": scenario != "fourallpass_lock_disabled", "actions": [kAXPressAction],
            ]
            let result = try? SystemControl.performMetadataPress(expectedRevision: "observed",
                revalidate: {}, freshSummary: {
                    guard SystemControl.matchesFourAllPassLock(
                        bundle: bundle, appPath: path,
                        expectedPath: scenario == "fourallpass_lock_wrong_path" ? "/Elsewhere/4AllPass.app" : path,
                        domIdentifier: identifier, metadata: metadata
                    ) else {
                        throw SystemControl.failure("macos_element_changed", "Wrong synthetic Lock button")
                    }
                    return metadata
                }, perform: {
                    attempts += 1
                    return .success
                })
            let receipt: [String: Any] = [
                "confirmed": result == .success, "attempts": attempts,
                "native_ui_calls": 0, "permission_requests": 0, "input_posts": 0,
            ]
            let bytes = try! JSONSerialization.data(withJSONObject: receipt, options: [.sortedKeys])
            print(String(data: bytes, encoding: .utf8)!)
            return
        }
        if scenario.hasPrefix("press_metadata_") {
            var result: [String: Any] = ["native_ui_calls": 0, "permission_requests": 0, "input_posts": 0]
            var attempts = 0, reads = 0
            do {
                let status = try SystemControl.performMetadataPress(expectedRevision: "observed",
                    revalidate: {
                        if scenario == "press_metadata_foreign" {
                            throw SystemControl.failure("macos_target_changed", "Synthetic owner changed")
                        }
                    }, freshSummary: {
                        reads += 1
                        return [
                            "revision": scenario == "press_metadata_stale" ? "changed" : "observed",
                            "value_omitted": scenario != "press_metadata_legacy",
                            "secure_value_redacted": scenario == "press_metadata_secure",
                            "actions": scenario == "press_metadata_unsupported" ? [] : [kAXPressAction],
                        ]
                    }, perform: {
                        attempts += 1
                        return scenario == "press_metadata_unknown" ? .cannotComplete : .success
                    })
                result["status"] = status.rawValue
            } catch let failure as SystemBridgeFailure { result["error"] = failure.code }
            catch { result["error"] = "unexpected" }
            result["attempts"] = attempts
            result["reads"] = reads
            let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
            return
        }
        if scenario == "guarded_mouse_hit" {
            func row(_ id: Int, _ pid: Int, x: Double = 0, alpha: Double = 1) -> [String: Any] {
                [kCGWindowNumber as String: id, kCGWindowOwnerPID as String: pid,
                 kCGWindowAlpha as String: alpha,
                 kCGWindowBounds as String: ["X": x, "Y": 0, "Width": 100, "Height": 100]]
            }
            let target = row(10, 100)
            func matches(_ rows: [[String: Any]]) -> Bool {
                SystemMouse.frontWindowMatches(rows, at: CGPoint(x: 10, y: 10), windowID: 10, pid: 100)
            }
            let result: [String: Any] = ["native_ui_calls": 0, "permission_requests": 0, "input_posts": 0,
                "visible": matches([target]), "occluded": matches([row(11, 200), target]),
                "same_app_overlay": matches([row(11, 100), target]),
                "wrong_owner": matches([row(10, 200)]), "outside": matches([row(10, 100, x: 200)]),
                "unobservable_overlay": matches([[:], target]),
                "transparent": matches([row(11, 200, alpha: 0), target])]
            let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
            return
        }
        if scenario.hasPrefix("retry_") {
            var result: [String: Any] = ["native_ui_calls": 0, "permission_requests": 0, "input_posts": 0]
            var calls = 0, clock = 0.0
            do {
                let read = try SystemControl.treeRead(deadline: 1, now: { clock }) { () -> (AXError, Int) in
                    calls += 1
                    if scenario == "retry_deadline" { clock = 1 }
                    if scenario == "retry_invalid" { return (.invalidUIElement, calls) }
                    if calls == 1 || scenario == "retry_persistent" { return (.cannotComplete, calls) }
                    return (.success, calls)
                }
                result["status"] = read.0.rawValue
                result["value"] = read.1
            } catch SystemControl.TreeReadLimit.deadline { result["error"] = "deadline" }
            catch { result["error"] = "unexpected" }
            result["calls"] = calls
            let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
            return
        }
        if scenario.hasPrefix("webkit_") {
            var result: [String: Any] = ["native_ui_calls": 0, "permission_requests": 0, "input_posts": 0]
            var reads: [String] = []
            do {
                result["scroll_area"] = try SystemControl.observedWebKitScrollArea(2, parent: 1, owner: 100,
                    pid: { node in node == 4 && scenario == "webkit_foreign_scroll" ? 200 : 100 },
                    role: { node in
                        reads.append("role:\(node)")
                        return [2: kAXGroupRole, 3: kAXWindowRole, 4: kAXScrollAreaRole][node]
                    }, relation: { node, relationship in
                        reads.append("relation:\(node)")
                        if relationship == kAXParentAttribute {
                            if node == 2 { return scenario == "webkit_foreign_parent" ? 5 : 1 }
                            return node == 4 ? 2 : nil
                        }
                        if relationship == kAXWindowAttribute {
                            if node == 2 && scenario == "webkit_other_connector_window" { return 5 }
                            if node == 4 && scenario == "webkit_other_scroll_window" { return 5 }
                            return 3
                        }
                        return nil
                    }, children: { _ in
                        reads.append("children:2")
                        return scenario == "webkit_injected_sibling" ? [4, 5] : [4]
                    }, attested: { scenario != "webkit_unsigned" },
                       stillAttested: { scenario != "webkit_replaced" })
            } catch let failure as SystemBridgeFailure { result["error"] = failure.code }
            catch { result["error"] = "unexpected" }
            result["structural_reads"] = reads
            let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
            return
        }
        if scenario.hasPrefix("decode_") {
            var result: [String: Any] = ["native_ui_calls": 0, "permission_requests": 0, "input_posts": 0]
            do {
                switch scenario {
                case "decode_children_empty":
                    result["count"] = try SystemControl.treeChildren([] as CFArray).count
                case "decode_children_nil":
                    result["count"] = try SystemControl.treeChildren(nil).count
                case "decode_children_scalar":
                    result["count"] = try SystemControl.treeChildren("not children" as CFString).count
                case "decode_children_mixed":
                    result["count"] = try SystemControl.treeChildren(["not an AX element", 7] as CFArray).count
                case "decode_children_large":
                    result["count"] = try SystemControl.treeChildren(Array(repeating: 7, count: 5001) as CFArray).count
                case "decode_actions_empty":
                    result["count"] = try SystemControl.treeActionNames([] as CFArray).count
                case "decode_actions_valid":
                    result["count"] = try SystemControl.treeActionNames([kAXPressAction] as CFArray).count
                case "decode_actions_nil":
                    result["count"] = try SystemControl.treeActionNames(nil).count
                case "decode_actions_mixed":
                    result["count"] = try SystemControl.treeActionNames([kAXPressAction, 7] as CFArray).count
                case "decode_actions_large":
                    result["count"] = try SystemControl.treeActionNames(Array(repeating: kAXPressAction, count: 129) as CFArray).count
                case "decode_actions_long":
                    result["count"] = try SystemControl.treeActionNames([String(repeating: "x", count: 257)] as CFArray).count
                default: result["error"] = "fixture_scenario"
                }
            } catch let failure as SystemBridgeFailure { result["error"] = failure.code }
            catch { result["error"] = "unexpected" }
            let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
            return
        }
        var graph: [Int: [Int]] = [:]
        for node in 0..<40 { graph[node] = [node * 3 + 1, node * 3 + 2, node * 3 + 3] }
        if scenario == "cycle" { graph = [0: [1, 1], 1: [0, 2], 2: [1]] }
        if scenario == "childlimit" { graph[0] = Array(repeating: 1, count: 5001) }
        if scenario == "heldlimit" {
            graph = [0: [1, 2, 3, 4]]
            for node in 1...4 { graph[node] = Array(repeating: 5, count: 5000) }
        }
        var clock = 0.0, reads = 0, valueReads = 0, revisionsMatch = true
        var depth = scenario == "depth" ? 1 : 32
        if scenario == "invaliddepth" { depth = 33 }
        let nodes = scenario == "nodes" ? 2 : 256
        let byteLimit = ["bytes", "rootbytes"].contains(scenario) ? 16384 : 262144
        let budget = ["time", "root_time"].contains(scenario) ? 50 : 1500
        func summary(_ node: Int) throws -> [String: Any] {
            try SystemControl.observedSummary(prepare: {}, read: { name in
                if name == kAXRoleAttribute { return "AXTextField" as CFString }
                if name == kAXSubroleAttribute {
                    return (scenario == "secure" && node == 1 ? "AXSecureTextField" : "") as CFString
                }
                if name == kAXTitleAttribute {
                    if scenario == "bytes" { return String(repeating: "🙂", count: 2048) as CFString }
                    return (node == 120 ? "Add people" : "fixture-\(node)") as CFString
                }
                if name == kAXValueAttribute { valueReads += 1; return "synthetic value" as CFString }
                return nil
            }, actionNames: { [kAXPressAction] })
        }
        var result: [String: Any]
        do {
            let snapshot = try SystemControl.observedTree(root: 0, maxDepth: depth, maxNodes: nodes,
                maxBytes: byteLimit, budgetMS: budget, now: { clock }) { node, _ in
                reads += 1
                if scenario == "owner" && node == 1 {
                    throw SystemControl.failure("macos_target_changed", "synthetic foreign owner")
                }
                if scenario == "changed" && node == 1 {
                    throw SystemControl.failure("macos_tree_changed", "synthetic changed node")
                }
                if scenario == "unavailable" && node == 1 {
                    throw SystemControl.failure("macos_accessibility_unavailable", "synthetic unavailable node")
                }
                if scenario == "time" { clock += 0.020 }
                if scenario == "root_time" { throw SystemControl.TreeReadLimit.deadline }
                var metadata = try summary(node)
                let individual = try summary(node)
                revisionsMatch = revisionsMatch && metadata["revision"] as? String == individual["revision"] as? String
                if scenario == "rootbytes" { metadata["title"] = String(repeating: "x", count: 50000) }
                return SystemControl.TreeObservation(node: node,
                    token: String(format: "%032x", node), metadata: metadata, children: graph[node] ?? [])
            }
            let data = try JSONSerialization.data(withJSONObject: snapshot.tree, options: [.sortedKeys])
            result = ["tree": snapshot.tree, "encoded_tree_bytes": data.count,
                      "legacy_internal_node_calls": graph.count]
        } catch let failure as SystemBridgeFailure { result = ["error": failure.code] }
        catch { result = ["error": String(describing: error)] }
        result["reads"] = reads
        result["value_reads"] = valueReads
        result["individual_revisions_match"] = revisionsMatch
        result["native_ui_calls"] = 0
        result["permission_requests"] = 0
        result["input_posts"] = 0
        let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
        print(String(data: data, encoding: .utf8)!)
    }
}
