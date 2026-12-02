import AppKit
import Darwin
import WebKit

@main
struct SessionFixture {
    static func main() throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        FamilyLocalization.choose("en")
        let arguments = CommandLine.arguments
        let store = KirOSWorkspaceStore(url: URL(fileURLWithPath: arguments[1]))
        let launcher = URL(fileURLWithPath: arguments[2])
        let document = URL(fileURLWithPath: arguments[3])
        let executable = URL(fileURLWithPath: arguments[4])
        var created: [FamilyTerminal] = []
        var released: Set<String> = []
        let workspace = KirOSWorkspaceController(store: store) { _, _, _ in
            let route = "codex#\(created.count + 1)"
            let command = FamilyTerminal.Command(launcher: launcher, executable: executable,
                                                 arguments: [], environment: nil)
            let result = FamilyTerminal(document: document, verifyStart: { true }) { complete in
                complete(.success(.init(command: command, bridgeSessionID: route) { done in
                    DispatchQueue.main.async {
                        released.insert(route)
                        done(0)
                    }
                }))
            }
            created.append(result)
            return result
        }
        let owner = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: 610),
                             styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        owner.isReleasedWhenClosed = false
        owner.contentViewController = workspace
        owner.setContentSize(NSSize(width: 900, height: 610))
        workspace.show()
        let worker = KirOSMember(name: "Review", cli: .codex, model: "fixture-model")
        let coordinator = KirOSMember(cli: .claude, role: .coordinator)
        let team = KirOSTeam(name: "Source", threadID: "fixture-thread", bridgeTeamID: "test-team",
                             members: [worker, coordinator])
        workspace.createTeam()
        let createSheet = owner.attachedSheet!
        field("Team name", in: createSheet).stringValue = "Other"
        button("Add CLI", in: createSheet).performClick(nil)
        button("Save", in: createSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let second = workspace.selectedTeam!
        precondition(second.name == "Other" && second.members.count == 1)
        precondition(workspace.saveTeam(team))
        let first = workspace.addPane(for: worker.id)!
        let a = created[0]
        let pidA = awaitPID(a)
        let uuidA = a.sessionID
        precondition(awaitText("owned-fixture: \(pidA)", in: a))
        let secondPane = workspace.addPane(for: worker.id)!
        let b = created[1]
        let pidB = awaitPID(b)
        precondition(pidB != pidA && b.sessionID != uuidA && b.view !== a.view)
        precondition(awaitText("owned-fixture: \(pidB)", in: b))
        precondition(a.view.window == nil && b.view.window === owner)

        workspace.setLayout(.grid)
        layout(workspace)
        let aHost = a.view.superview!.superview!
        let bHost = b.view.superview!.superview!
        let canvas = aHost.superview!
        precondition(a.view.window === owner && b.view.window === owner && aHost.frame.width > 150)
        precondition(aHost.frame.maxX < bHost.frame.minX)
        precondition(a.bridgeSessionID == "codex#1" && b.bridgeSessionID == "codex#2")
        if let location = ProcessInfo.processInfo.environment["KIROS_WORKSPACE_CAPTURE"] {
            let directory = URL(fileURLWithPath: location, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try capture(workspace.view, terminals: [a, b], to: directory.appendingPathComponent("workspace-wide.png"))
            owner.setContentSize(NSSize(width: 670, height: 565))
            layout(workspace)
            try capture(workspace.view, terminals: [a, b], to: directory.appendingPathComponent("workspace-narrow.png"))
            owner.setContentSize(NSSize(width: 900, height: 610))
        }

        workspace.setLayout(.horizontal)
        layout(workspace)
        let beforeSplit = aHost.frame.width
        let oldColumns = expectPTYSize(a).columns
        let divider = canvas.subviews.first { $0.frame.width == 6 && $0.frame.height == canvas.bounds.height }!
        drag(divider, by: NSPoint(x: 45, y: 0), in: owner)
        layout(workspace)
        precondition(aHost.frame.width > beforeSplit + 40)
        precondition(expectPTYSize(a).columns > oldColumns)
        let horizontalWeight = workspace.selectedTeam!.layout.panes[0].horizontalWeight

        workspace.setLayout(.vertical)
        layout(workspace)
        precondition(aHost.frame.maxY < bHost.frame.minY)
        let beforeVertical = aHost.frame.height
        let horizontalDivider = canvas.subviews.first { $0.frame.height == 6 && $0.frame.width == canvas.bounds.width }!
        drag(horizontalDivider, by: NSPoint(x: 0, y: 35), in: owner)
        layout(workspace)
        precondition(aHost.frame.height > beforeVertical + 30,
                     "Vertical split before=\(beforeVertical) after=\(aHost.frame.height) canvas=\(canvas.bounds)")

        workspace.setLayout(.free)
        layout(workspace)
        precondition(aHost.frame.intersects(bHost.frame))
        let start = aHost.frame
        let move = aHost.subviews.first { $0.toolTip == "Drag to move" }!
        drag(move, by: NSPoint(x: 40, y: 28), in: owner)
        layout(workspace)
        precondition(aHost.frame.minX > start.minX + 30 && aHost.frame.minY > start.minY + 18)
        let handle = aHost.subviews.first { $0.toolTip == "Drag to resize" }!
        drag(handle, by: NSPoint(x: 35, y: 26), in: owner)
        layout(workspace)
        precondition(aHost.frame.width > start.width + 25 && aHost.frame.height > start.height + 16)
        let freeFrame = workspace.selectedTeam!.layout.panes[0].frame

        workspace.selectPane(first, focus: false)
        workspace.toggleMaximize()
        layout(workspace)
        precondition(aHost.frame == canvas.bounds && b.view.window == nil)
        workspace.toggleMaximize()
        layout(workspace)
        precondition(aHost.frame != canvas.bounds && b.view.window === owner)

        workspace.detachSelected()
        let floating = a.view.window!
        precondition(floating !== owner && a.processID == pidA && a.sessionID == uuidA)
        precondition(floating.contentView === a.view && floating.title.contains("codex#1"))
        a.view.evaluateJavaScript("terminal.paste('detached-state\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: detached-state", in: a))
        workspace.selectTeam(second.id)
        precondition(a.view.window === floating && b.view.window == nil && b.processID == pidB)
        b.view.evaluateJavaScript("terminal.paste('hidden-team\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: hidden-team", in: b))
        workspace.selectTeam(team.id)
        precondition(a.view.window === floating && b.view.window === owner)
        precondition(workspace.windowShouldClose(floating) == false && a.view.window === owner)
        a.view.evaluateJavaScript("terminal.paste('attached-state\\n');", completionHandler: nil)
        precondition(awaitText("owned-echo: attached-state", in: a))
        precondition(awaitText("owned-echo: detached-state", in: a))

        workspace.editSelectedTeam()
        let editSheet = owner.attachedSheet!
        let roles = controls(in: editSheet.contentView!, as: NSPopUpButton.self).filter {
            $0.accessibilityLabel() == "Team role"
        }
        precondition(roles.count == 2 && roles[1].indexOfSelectedItem == 1)
        roles[0].selectItem(at: 1)
        NSApp.sendAction(roles[0].action!, to: roles[0].target, from: roles[0])
        precondition(roles[1].indexOfSelectedItem == 0)
        field("Model", in: editSheet).stringValue = "fixture-other-model"
        field("Team name", in: editSheet).stringValue = "Source renamed"
        button("Save", in: editSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        precondition(a.processID == pidA && b.processID == pidB && a.sessionID == uuidA && created.count == 2)
        precondition(workspace.selectedPane?.id == first && workspace.selectedTerminal === a)

        let reloaded = KirOSWorkspaceController(store: store) { _, _, _ in
            preconditionFailure("Restoring a layout must not launch a child")
        }
        reloaded.show()
        let restored = reloaded.selectedTeam!
        precondition(restored.name == "Source renamed" && restored.members[0].role == .coordinator)
        precondition(restored.members[0].model == "fixture-other-model" && restored.members[1].role == .worker)
        precondition(restored.bridgeTeamID == "test-team" && restored.threadID == "fixture-thread")
        precondition(restored.layout.mode == .free && restored.layout.selectedPaneID == first)
        precondition(restored.layout.panes.map(\.id) == [first, secondPane])
        precondition(restored.layout.panes[0].frame == freeFrame)
        precondition(restored.layout.panes[0].horizontalWeight == horizontalWeight)
        precondition(reloaded.selectedTerminal == nil)

        let prior = try store.load()
        var concurrent = prior
        let updatedTeamIndex = concurrent.teams.firstIndex { $0.id == team.id }!
        concurrent.teams[updatedTeamIndex].name = "Edited elsewhere"
        try store.save(concurrent, expected: prior)
        workspace.editSelectedTeam()
        let staleSheet = owner.attachedSheet!
        field("Team name", in: staleSheet).stringValue = "Stale edit"
        button("Save", in: staleSheet).performClick(nil)
        precondition(owner.attachedSheet === staleSheet)
        precondition(controls(in: staleSheet.contentView!, as: NSTextField.self).contains {
            !$0.isHiddenOrHasHiddenAncestor && $0.stringValue.contains("Another app instance changed the workspace")
        })
        button("Cancel", in: staleSheet).performClick(nil)
        precondition(wait { owner.attachedSheet == nil })
        let persisted = try store.load()
        precondition(persisted == concurrent && workspace.selectedTeam?.name == "Source renamed")
        precondition(a.processID == pidA && b.processID == pidB)
        precondition(controls(in: workspace.view, as: NSTextField.self).contains {
            !$0.isHiddenOrHasHiddenAncestor && $0.stringValue.contains("Another app instance changed the workspace")
        })

        var closed = false
        workspace.closeTerminals { closed = true }
        precondition(wait { closed && absent(pidA) && absent(pidB) })
        precondition(released == ["codex#1", "codex#2"])
        owner.close()
        print("Two real PTYs retained across layouts, detach, reattach and team changes")
    }

    static func controls<T: NSView>(in view: NSView, as type: T.Type) -> [T] {
        (view as? T).map { [$0] } ?? view.subviews.flatMap { controls(in: $0, as: type) }
    }

    static func field(_ label: String, in window: NSWindow) -> NSTextField {
        controls(in: window.contentView!, as: NSTextField.self).first { $0.accessibilityLabel() == label }!
    }

    static func button(_ title: String, in window: NSWindow) -> NSButton {
        controls(in: window.contentView!, as: NSButton.self).first { $0.title == title }!
    }

    static func capture(_ view: NSView, terminals: [FamilyTerminal], to url: URL) throws {
        view.layoutSubtreeIfNeeded()
        guard let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { throw CocoaError(.fileWriteUnknown) }
        view.cacheDisplay(in: view.bounds, to: bitmap)
        for terminal in terminals {
            var snapshot: NSImage?
            var finished = false
            terminal.view.takeSnapshot(with: nil) { image, _ in snapshot = image; finished = true }
            let end = Date().addingTimeInterval(2)
            while !finished && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
            guard let snapshot, let context = NSGraphicsContext(bitmapImageRep: bitmap) else { continue }
            let frame = terminal.view.convert(terminal.view.bounds, to: view)
            let unflipped = NSRect(x: frame.minX, y: view.bounds.height - frame.maxY,
                                  width: frame.width, height: frame.height)
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = context
            snapshot.draw(in: unflipped, from: .zero, operation: .sourceOver, fraction: 1)
            NSGraphicsContext.restoreGraphicsState()
        }
        guard let png = bitmap.representation(using: .png, properties: [:]) else { throw CocoaError(.fileWriteUnknown) }
        try png.write(to: url)
    }

    static func expectPTYSize(_ terminal: FamilyTerminal) -> (rows: Int, columns: Int) {
        var value: String?
        terminal.view.evaluateJavaScript("terminal.rows + ' ' + terminal.cols") { result, _ in
            value = result as? String
        }
        precondition(wait { value != nil })
        terminal.view.evaluateJavaScript("terminal.paste('size\\n');", completionHandler: nil)
        precondition(awaitText("owned-size: \(value!)", in: terminal))
        let parts = value!.split(separator: " ").compactMap { Int($0) }
        return (parts[0], parts[1])
    }

    static func layout(_ controller: KirOSWorkspaceController) {
        controller.view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.06))
        controller.view.layoutSubtreeIfNeeded()
    }

    static func wait(_ condition: () -> Bool) -> Bool {
        let end = Date().addingTimeInterval(8)
        repeat {
            if condition() { return true }
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        } while Date() < end
        return condition()
    }

    static func absent(_ pid: pid_t) -> Bool { kill(pid, 0) != 0 && errno == ESRCH }

    static func awaitPID(_ terminal: FamilyTerminal) -> pid_t {
        precondition(wait { terminal.processID != nil })
        return terminal.processID!
    }

    static func awaitText(_ text: String, in terminal: FamilyTerminal) -> Bool {
        wait {
            var result: String?
            terminal.view.evaluateJavaScript("typeof terminal === 'undefined' ? '' : Array.from({length: terminal.buffer.active.length}, (_, i) => terminal.buffer.active.getLine(i)?.translateToString(true) ?? '').join('\\n')") { value, _ in
                result = value as? String ?? ""
            }
            let end = Date().addingTimeInterval(0.5)
            while result == nil && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
            return result?.contains(text) == true
        }
    }

    static func drag(_ view: NSView, by delta: NSPoint, in window: NSWindow) {
        let start = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
        let end = NSPoint(x: start.x + delta.x, y: start.y - delta.y)
        func event(_ type: NSEvent.EventType, _ location: NSPoint) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: location, modifierFlags: [], timestamp: 0,
                               windowNumber: window.windowNumber, context: nil, eventNumber: 1,
                               clickCount: 1, pressure: 1)!
        }
        view.mouseDown(with: event(.leftMouseDown, start))
        view.mouseDragged(with: event(.leftMouseDragged, end))
        view.mouseUp(with: event(.leftMouseUp, end))
    }
}
