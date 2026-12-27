import AppKit

@main struct AreaProbe {
  @MainActor static func main() {
    _ = NSApplication.shared
    NSApp.setActivationPolicy(.prohibited)
    let choices = KeeperAreas.choices.map { $0.0 }
    let view = NSView(frame: NSRect(x: 0, y: 0, width: 468, height: 400))
    let picker = KeeperAreas(view, available: choices, selected: [])
    precondition(picker.selected.isEmpty)
    for (i, b) in picker.buttons.enumerated() {
      b.performClick(nil)
      precondition(picker.selected == Array(choices.prefix(i + 1)))
    }
    picker.buttons[1].performClick(nil)
    precondition(picker.selected == choices.filter { $0 != "4allpass" })
    let restored = KeeperAreas(NSView(), available: ["kiros"], selected: choices)
    precondition(restored.selected == ["kiros"])
    for case let label as NSTextField in view.subviews {
      precondition(label.fittingSize.width <= label.frame.width + 1)
    }
    print("5 independent checkboxes, deselection, grant filter and label widths OK")
  }
}
