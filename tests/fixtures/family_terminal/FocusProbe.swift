// Visible macOS probe. Compile as main.swift with the familyTerminalHasFocus
// function from FamilyTerminal.swift and swiftc -swift-version 6.
import AppKit

final class InputField: NSView {
    override var acceptsFirstResponder: Bool { true }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let windows = (0..<2).map { index in
    let window = NSWindow(contentRect: NSRect(x: 70 + index * 340, y: 170, width: 320, height: 110),
                          styleMask: [.titled], backing: .buffered, defer: false)
    window.title = "KirOS · Fokustest \(index + 1)"
    window.isReleasedWhenClosed = false
    for i in 0..<2 {
        let field = InputField(frame: NSRect(x: 12, y: 10 + i * 46, width: 290, height: 40))
        field.addSubview(NSTextField(labelWithString: "Testfeld \(i + 1) · Nur Fokus"))
        window.contentView!.addSubview(field)
    }
    window.orderFront(nil)
    return window
}


var positive = 0, rejected = 0
@MainActor func nextStep(_ step: Int) {
    if step == 20 { finish() }

    let win = windows[step % 2], other = windows[1 - step % 2]
    let fields = win.contentView!.subviews
    let active = fields[(step / 2) % 2], inactive = fields[1 - (step / 2) % 2]
    win.makeKeyAndOrderFront(nil)
    win.makeFirstResponder(active)
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.09) {
        if familyTerminalHasFocus(active, in: win) { positive += 1 }
        if !familyTerminalHasFocus(inactive, in: win) { rejected += 1 }
        if !familyTerminalHasFocus(active, in: other) { rejected += 1 }
        if !familyTerminalHasFocus(other.contentView!.subviews[0], in: other) { rejected += 1 }
        win.makeFirstResponder(inactive)
        if !familyTerminalHasFocus(active, in: win) { rejected += 1 }
        nextStep(step + 1)
    }
}
@MainActor func finish() -> Never {
    for win in windows { win.close() }
    print("focus matches=\(positive)/20 rejected=\(rejected)/80")
    exit(positive == 20 && rejected == 80 ? 0 : 1)
}
DispatchQueue.main.async {
    app.activate(ignoringOtherApps: true)
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { nextStep(0) }
}
app.run()
