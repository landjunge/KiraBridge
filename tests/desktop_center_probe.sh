#!/bin/bash
# Compile the production controllers with an isolated AppKit entry point.
set -eu
cd "$(dirname "$0")/../integrations/desktop"
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
sed '/^if CommandLine.arguments == /,$d' main.swift > "$build/main.swift"
cat >> "$build/main.swift" <<'SWIFT'
func descendants(_ v: NSView) -> [NSView] { [v] + v.subviews.flatMap(descendants) }
func check(_ ok: Bool, _ why: String) {
    if !ok { print("FAIL", why); exit(1) }
}
let app = NSApplication.shared
let center = CenterViewController(webView: WKWebView(frame: .zero))
let window = NSWindow(contentViewController: center)
window.title = "KiraBridge • UI-Test"
window.setContentSize(NSSize(width: 780, height: 530))
window.makeKeyAndOrderFront(nil)
center.setConsoleState(.ready, newPage: true)
func settle() {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.08))
    window.contentView?.layoutSubtreeIfNeeded()
}
settle()
let controls = descendants(center.view)
let tabs = controls.compactMap { $0 as? NSSegmentedControl }.first!
// Switch from the web surface without resizing or initially showing the sample status.
if CommandLine.arguments.contains("--status-first") {
    center.show(.status)
    settle()
    let visible = controls.compactMap { $0 as? ListPage }.first { !$0.isHiddenOrHasHiddenAncestor }!
    check(visible.visibleRect.height > 100, "status first switch")
    print("PASS status first switch")
    window.orderOut(nil)
    exit(0)
}
center.show(.inbox)
settle()
let inbox = controls.compactMap { $0 as? ListPage }.first { !$0.isHiddenOrHasHiddenAncestor }!
func checkInbox(_ messages: ConsoleRead<[InboxItem]>, _ label: String) {
    center.apply(OverviewState(inbox: messages))
    settle()
    let row = inbox.document.subviews.compactMap { $0 as? NSTextField }.first
    check((row?.visibleRect.height ?? 0) > 10, label)
    print("PASS", label, row?.stringValue.prefix(35) ?? "")
}
checkInbox(.loading, "loading")
checkInbox(.available([]), "empty")
checkInbox(.unavailable(nil), "unavailable")
let long = InboxItem(sender: "A", recipient: "B", kind: "message",
                     body: String(repeating: "Mehrzeilige Nachricht ", count: 60), acknowledged: false)
checkInbox(.available([long]), "message after refresh")
check(inbox.document.subviews[0].frame.height > 100, "truncated message")
center.apply(OverviewState(bridge: .working, pending: .available(1), coordinator: .available("claude"),
                           agents: .available(AgentInfo.sample), inbox: .available(InboxItem.sample)))
for width in [780, 460, 620, 670, 920] {
    window.setContentSize(NSSize(width: width, height: 530))
    settle()
    for index in [1,2,1,0] {
        let x = tabs.bounds.width * (CGFloat(index) + 0.5) / 3
        let point = tabs.convert(NSPoint(x: x, y: tabs.bounds.midY), to: nil)
        func mouse(_ type: NSEvent.EventType) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                               timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                               context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!
        }
        app.postEvent(mouse(.leftMouseUp), atStart: true)
        window.sendEvent(mouse(.leftMouseDown))
        settle()
        check(center.page.rawValue == index, "selection")
        if index == 0 { continue }
        let lists = controls.compactMap { $0 as? ListPage }.filter { !$0.isHiddenOrHasHiddenAncestor }
        check(lists.count == 1 && lists[0].visibleRect.height > 100, "list invisible at \(width) page \(index)")
        let rows = lists[0].document.subviews.compactMap { $0 as? NSTextField }
        check(!rows.isEmpty && rows[0].visibleRect.width > 100, "missing text")
        for button in tabs.superview!.subviews where button is NSButton && !button.isHidden {
            check(!tabs.frame.intersects(button.frame), "overlap at \(width)")
        }
        print("PASS",width,index,rows.count,rows[0].stringValue.prefix(40))
    }
}
window.orderOut(nil)
SWIFT
xcrun clang -c pty/FamilyOwnedPTY.c -o "$build/pty.o"
sources=()
for file in *.swift; do
    if [[ "$file" != main.swift ]]; then sources+=("$file"); fi
done
xcrun swiftc -j 3 -swift-version 5 -D FAMILY_WINDOW_BROKER -import-objc-header pty/FamilyOwnedPTY.h \
    "$build/main.swift" "${sources[@]}" "$build/pty.o" -o "$build/check"
"$build/check"
"$build/check" --status-first
