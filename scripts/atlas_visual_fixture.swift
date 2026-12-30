// Local, line-delimited JSON fixture for the Atlas visual/window comparison.
// Compile with KiraBridge's desktop SystemBridge and its System* dependencies.
// No global event posting, screen inventory of other windows, or image files.
import AppKit
import QuartzCore
import Vision

private typealias Row = [String: Any]
private struct FixtureError: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

private final class FixturePanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

private func ownWindow(_ id: CGWindowID) throws -> Row? {
    guard id != kCGNullWindowID,
          let rows = CGWindowListCopyWindowInfo(.optionIncludingWindow, id) as? [Row] else {
        throw FixtureError("Window Server unavailable")
    }
    guard let row = rows.first else { return nil }
    guard rows.count == 1, (row[kCGWindowNumber as String] as? NSNumber)?.uint32Value == id,
          (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == getpid() else {
        throw FixtureError("Window identity changed")
    }
    return row
}

private func visibleWindow(_ id: CGWindowID) throws -> Row {
    guard let row = try ownWindow(id), row[kCGWindowIsOnscreen as String] as? Bool == true else {
        throw FixtureError("Fixture not on screen")
    }
    return row
}

// The visual path has only the fixture window number. It doesn't know the controls,
// the expected text or the layout. The frame converts Vision's normalized bottom-left
// coordinates to global top-left points regardless of the image's backing scale.
private func visual(_ id: CGWindowID) throws -> Row {
    let start = CACurrentMediaTime()
    let info = try visibleWindow(id)
    guard let bounds = info[kCGWindowBounds as String] as? Row,
          let frame = CGRect(dictionaryRepresentation: bounds as CFDictionary),
          let image = CGWindowListCreateImage(.null, .optionIncludingWindow, id,
                                              [.boundsIgnoreFraming, .bestResolution]) else {
        throw FixtureError("Cannot capture fixture window")
    }
    let captured = CACurrentMediaTime()
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    let words: [Row] = (request.results ?? []).compactMap { observation in
        guard let candidate = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        let center = [frame.minX + box.midX * frame.width, frame.minY + (1 - box.midY) * frame.height]
        return ["text": candidate.string, "center": center]
    }
    return ["words": words, "capture_ms": (captured - start) * 1000,
            "ocr_ms": (CACurrentMediaTime() - captured) * 1000]
}

@MainActor private final class Fixture: NSObject {
    private var panel: FixturePanel?
    private var id = kCGNullWindowID
    private var selected = ""
    private var clicks = 0
#if ATLAS_DESKTOP_FLOW
    private let desktop = DesktopFlow()
    private var layout = 0
#endif

    @objc private func pressed(_ sender: NSButton) {
        guard sender.window === panel, let identifier = sender.identifier else { return }
        selected = identifier.rawValue
        clicks += 1
    }

    private func ready() throws -> FixturePanel {
        guard let panel, panel.isVisible, !NSApp.isActive, !panel.isKeyWindow,
              !panel.isMainWindow, panel.windowNumber == Int(id) else {
            throw FixtureError("Need a visible, inactive fixture")
        }
        return panel
    }

    private func reset(_ layout: Int) throws -> Row {
#if ATLAS_DESKTOP_FLOW
        let tools = desktop.controls
        let header: CGFloat = 88
#else
        let tools = [("flip-horizontal", "Flip horizontal"), ("flip-vertical", "Flip vertical"),
                     ("rotate-90", "Rotate 90"), ("rotate-180", "Rotate 180")]
        let header: CGFloat = 0
#endif
        let designs: [(CGFloat, CGFloat, CGFloat, CGFloat, [Int])] = [
            (0.10, 0.13, 480, 208, [0, 1, 2, 3]),
            (0.76, 0.70, 586, 246, [1, 3, 0, 2]),
            (0.46, 0.27, 540, 282, [2, 0, 3, 1]),
            (0.19, 0.84, 624, 226, [3, 2, 1, 0]),
        ]
        guard designs.indices.contains(layout), let screen = NSScreen.screens.first else {
            throw FixtureError("Invalid layout or no display")
        }
        let (x, y, width, gridHeight, order) = designs[layout]
        let height = gridHeight + header
        let area = screen.visibleFrame.insetBy(dx: 10, dy: 10)
        guard area.width >= width, area.height >= height else { throw FixtureError("Display too small") }
        let frame = CGRect(x: (area.minX + x * (area.width - width)).rounded(),
                           y: (area.minY + y * (area.height - height)).rounded(),
                           width: width, height: height)
        if panel == nil {
            let window = FixturePanel(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel],
                                      backing: .buffered, defer: false)
            window.ignoresMouseEvents = true
            window.isRestorable = false
            window.isReleasedWhenClosed = false
            window.hidesOnDeactivate = false
            window.hasShadow = false
            window.animationBehavior = .none
            window.tabbingMode = .disallowed
            window.appearance = NSAppearance(named: .aqua)
            window.backgroundColor = .white
            panel = window
        }
        guard let panel, let content = panel.contentView else { throw FixtureError("No panel") }
        selected = ""
#if !ATLAS_DESKTOP_FLOW
        clicks = 0
#endif
        for child in content.subviews { child.removeFromSuperview() }
        panel.setFrame(frame, display: false, animate: false)
        let gap: CGFloat = 16
        let w = (width - 3 * gap) / 2, h = (gridHeight - 3 * gap) / 2
#if ATLAS_DESKTOP_FLOW
        desktop.header(in: content, y: gridHeight)
#endif
        for (slot, index) in order.enumerated() {
            let left = gap + CGFloat(slot % 2) * (w + gap)
            let bottom = gap + CGFloat(1 - slot / 2) * (h + gap)
            let button = NSButton(frame: CGRect(x: left, y: bottom, width: w, height: h))
            button.identifier = NSUserInterfaceItemIdentifier(tools[index].0)
            button.title = tools[index].1
            button.bezelStyle = .regularSquare
            button.font = .systemFont(ofSize: 23, weight: .medium)
            button.target = self
            button.action = #selector(pressed(_:))
            content.addSubview(button)
        }
        if !panel.isVisible { panel.orderFrontRegardless() }
        guard let number = CGWindowID(exactly: panel.windowNumber), number != kCGNullWindowID,
              id == kCGNullWindowID || number == id else { throw FixtureError("New window identity") }
        id = number
        content.layoutSubtreeIfNeeded()
        panel.display()
        CATransaction.flush()
        RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
        _ = try ready()
        _ = try visibleWindow(id)
        guard panel.frame == frame else { throw FixtureError("Frame changed") }
        return ["ok": true]
    }

    private func controls(_ window: FixturePanel) throws -> Row {
        guard let view = window.contentView else { throw FixtureError("Missing controls") }
        let frame = window.frame
        let top = CGDisplayBounds(CGMainDisplayID()).height - frame.maxY
        let elements: [Row] = try view.subviews.filter { $0 is NSButton }.map { child in
            guard let button = child as? NSButton, let name = button.identifier else {
                throw FixtureError("Unexpected control")
            }
            let r = button.convert(button.bounds, to: nil)
            let relative = [r.minX / frame.width, 1 - r.maxY / frame.height,
                            r.width / frame.width, r.height / frame.height]
            return ["id": name.rawValue, "art": "knopf", "frei": !button.isHidden,
                    "enabled": button.isEnabled, "relativ": relative]
        }
#if ATLAS_DESKTOP_FLOW
        let state = desktop.state
#else
        let state = "tools"
#endif
        return ["elements": elements, "bounds": [frame.minX, top, frame.width, frame.height],
                "pid": Int(getpid()), "window_id": Int(id), "started": try SystemBridge.start(.current),
                "dialog": false, "state": state, "app_id": "org.example.AtlasFixture", "focused": false]
    }

    private func click(_ window: FixturePanel, center: Any?) throws -> Row {
        guard let coords = center as? [NSNumber], coords.count == 2,
              coords.allSatisfy({ CFGetTypeID($0) != CFBooleanGetTypeID() && $0.doubleValue.isFinite }),
              let content = window.contentView else { throw FixtureError("Invalid center") }
        let screen = CGPoint(x: coords[0].doubleValue,
                             y: CGDisplayBounds(CGMainDisplayID()).height - coords[1].doubleValue)
        let point = window.convertPoint(fromScreen: screen)
        selected = ""
        if content.bounds.contains(point), let button = content.hitTest(point) as? NSButton {
            func event(_ type: NSEvent.EventType) throws -> NSEvent {
                guard let e = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                                                timestamp: ProcessInfo.processInfo.systemUptime,
                                                windowNumber: window.windowNumber, context: nil,
                                                eventNumber: 1, clickCount: 1, pressure: 1) else {
                    throw FixtureError("Cannot create mouse event")
                }
                return e
            }
            // NSButton tracks the release from this process's private AppKit event queue.
            // Neither event goes to the Window Server or moves the system pointer.
            let down = try event(.leftMouseDown), up = try event(.leftMouseUp)
            NSApp.postEvent(up, atStart: true)
            button.mouseDown(with: down)
        }
        _ = try ready()
#if ATLAS_DESKTOP_FLOW
        if !selected.isEmpty {
            let label = try desktop.apply(selected)
            if desktop.state != "done" { _ = try reset(layout) }
            return ["selected": label, "clicks": clicks]
        }
#endif
        return ["selected": selected, "clicks": clicks]
    }

    func close() throws -> Row {
#if ATLAS_DESKTOP_FLOW
        try desktop.clean()
#endif
        autoreleasepool {
            panel?.orderOut(nil)
            panel?.close()
            panel = nil
        }
        for _ in 0..<20 {
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.025))
            if try id == kCGNullWindowID || ownWindow(id) == nil {
                return ["closed": true]
            }
        }
        throw FixtureError("Panel still registered")
    }

    func handle(_ input: Row) throws -> Row {
        guard let op = input["op"] as? String else { throw FixtureError("Missing op") }
#if ATLAS_DESKTOP_FLOW
        if op == "desktop" {
            layout = try SystemBridge.integer(input, "layout")
            let folder = try desktop.start(input)
            clicks = 0
            _ = try reset(layout)
            return ["directory": folder.path]
        }
#else
        if op == "reset" { return try reset(SystemBridge.integer(input, "layout")) }
#endif
        if op == "close" { return try close() }
        let window = try ready()
        switch op {
        case "windows":
            let row = try SystemBridge.windowRows([visibleWindow(id)], titles: false)
            guard row.count == 1 else { throw FixtureError("Window Service missing fixture") }
            return ["windows": row, "displays": try SystemBridge.displays(), "truncated": false]
        case "controls": return try controls(window)
        case "visual": return try visual(id)
        case "click": return try click(window, center: input["center"])
        default: throw FixtureError("Unknown operation")
        }
    }
}

@main private struct VisualFixture {
    @MainActor static func main() {
        guard NSApplication.shared.setActivationPolicy(.accessory), !NSApp.isActive else {
            print("{\"error\":\"Need inactive accessory process\"}")
            return
        }
        let fixture = Fixture()
        while let line = readLine() {
            let finished = autoreleasepool { () -> Bool in
                let response: Row
                do {
                    guard let input = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? Row else {
                        throw FixtureError("Expected object")
                    }
                    response = try fixture.handle(input)
                } catch {
                    response = ["error": (error as? FixtureError)?.message ?? String(describing: error)]
                }
                let data = (try? JSONSerialization.data(withJSONObject: response, options: [.sortedKeys]))
                    ?? Data("{\"error\":\"Invalid response\"}".utf8)
                FileHandle.standardOutput.write(data + Data([10]))
                return response["closed"] as? Bool == true
            }
            if finished { return }
        }
        _ = try? fixture.close()
    }
}
