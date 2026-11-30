NSApplication.shared.setActivationPolicy(.prohibited)
let args = CommandLine.arguments
let configuration = WKWebViewConfiguration()
configuration.websiteDataStore = .nonPersistent()
let split = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration), preferences: nil)
var created = 0
var terminal: FamilyTerminal!
let content = FamilyContentController(split: split) {
    created += 1
    terminal = FamilyTerminal(document: URL(fileURLWithPath: args[2]), command: .init(
        launcher: URL(fileURLWithPath: args[1]), executable: URL(fileURLWithPath: "/bin/sh"),
        arguments: ["-c", #"test -t 0 && printf 'own-pty Grüße: %s\n' "$$"; IFS= read -r line; printf 'echoed: %s\n' "$line"; IFS= read -r line"#],
        environment: ["TERM": "xterm-256color"]))
    return terminal
}
content.view.frame = NSRect(x: 0, y: 0, width: 1440, height: 780)
content.view.layoutSubtreeIfNeeded()
let buttons = content.header.products.arrangedSubviews.compactMap { $0 as? NSButton }
buttons.last!.performClick(nil)

func awaitText(_ pattern: String) -> String {
    let end = Date().addingTimeInterval(10)
    var last = ""
    repeat {
        var result: String?
        terminal.view.evaluateJavaScript("typeof terminal === 'undefined' ? '' : Array.from({length: terminal.buffer.active.length}, (_, i) => terminal.buffer.active.getLine(i)?.translateToString(true) ?? '').join('\\n')") { value, _ in
            result = value as? String ?? ""
        }
        while result == nil && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        last = result ?? ""
        if last.contains(pattern) { return last }
        RunLoop.main.run(until: Date().addingTimeInterval(0.02))
    } while Date() < end
    terminal.close()
    RunLoop.main.run(until: Date().addingTimeInterval(0.35))
    FileHandle.standardError.write(Data(("Missing " + pattern + " from xterm buffer: " + last).utf8))
    exit(1)
}
let originalText = awaitText("own-pty Grüße:")
let originalPID = originalText.components(separatedBy: .newlines)
    .first { $0.hasPrefix("own-pty Grüße:") }!.split(separator: " ").last!
terminal.view.evaluateJavaScript("terminal.paste('hello-');")
_ = awaitText("hello-")
let handle = terminal!
buttons.first!.performClick(nil)
precondition(handle.view.isHidden)
buttons.last!.performClick(nil)
precondition(terminal === handle && created == 1 && !handle.view.isHidden)
precondition(awaitText("own-pty Grüße:").contains("own-pty Grüße: " + originalPID))
terminal.view.evaluateJavaScript("terminal.paste('fixture\\n');")
_ = awaitText("echoed: hello-fixture")
var closureResult: Int32?
terminal.close { closureResult = $0 }
let deadline = Date().addingTimeInterval(2)
while closureResult == nil && Date() < deadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.02))
}
precondition(closureResult == 0)
precondition(NSApplication.shared.windows.allSatisfy { !$0.isVisible })
print("Family header fixture retained genuine terminal renderer and PTY, no windows opened")
RunLoop.main.run(until: Date().addingTimeInterval(0.35))
