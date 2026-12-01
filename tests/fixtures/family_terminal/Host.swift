NSApplication.shared.setActivationPolicy(.prohibited)
let args = CommandLine.arguments
let configuration = WKWebViewConfiguration()
configuration.websiteDataStore = .nonPersistent()
let split = MainSplitController(webView: WKWebView(frame: .zero, configuration: configuration), preferences: nil)
let home = URL(fileURLWithPath: args[1], isDirectory: true)
let resolver = FamilyInstalledKirOS(home: home, bundle: URL(fileURLWithPath: args[2], isDirectory: true),
                                    version: args[3], commit: args[4])
let launcher = URL(fileURLWithPath: args[5])
let valid = try Data(contentsOf: launcher)
var created = 0
var terminal: FamilyTerminal!
let content = FamilyContentController(split: split) {
    guard let candidate = resolver.makeTerminal() else { return nil }
    created += 1
    terminal = candidate
    return candidate
}
content.view.frame = NSRect(x: 0, y: 0, width: 1440, height: 780)
content.view.layoutSubtreeIfNeeded()
let buttons = content.header.products.arrangedSubviews.compactMap { $0 as? NSButton }
FamilyLocalization.choose("en")
try FileManager.default.removeItem(at: launcher)
buttons.last!.performClick(nil)
precondition(created == 0 && content.header.detail.stringValue == L("family.kirosInstallUnavailable"))
try Data("#!/bin/sh\nprintf 'foreign launcher\\n'\n".utf8).write(to: launcher)
precondition(chmod(launcher.path, 0o700) == 0)
buttons.last!.performClick(nil)
precondition(created == 0 && content.header.detail.stringValue == L("family.kirosInstallUnavailable"))
try valid.write(to: launcher)
let receiptURL = URL(fileURLWithPath: args[6])
let receiptData = try Data(contentsOf: receiptURL)
var legacy = try JSONSerialization.jsonObject(with: receiptData) as! [String: Any]
legacy.removeValue(forKey: "kiros_launcher_sha256")
try JSONSerialization.data(withJSONObject: legacy).write(to: receiptURL)
buttons.last!.performClick(nil)
precondition(created == 0 && content.header.detail.stringValue == L("family.kirosInstallUnavailable"))
try receiptData.write(to: receiptURL)
buttons.last!.performClick(nil)
precondition(created == 1)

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
terminal.view.evaluateJavaScript("terminal.paste('fail\\n');")
_ = awaitText(L("family.kirosExecFailed"))
precondition(terminal.exitMessage == "family.kirosExecFailed")
buttons.first!.performClick(nil)
buttons.last!.performClick(nil)
precondition(terminal === handle && created == 1 && !handle.view.isHidden)
_ = awaitText("echoed: hello-fixture")
buttons.last!.performClick(nil)
precondition(created == 2 && terminal !== handle)
_ = awaitText("own-pty Grüße:")
terminal.view.evaluateJavaScript("terminal.paste('quit\\n');")
_ = awaitText(L("family.kirosEnded"))
precondition(terminal.exitMessage == "family.kirosEnded" && created == 2)
precondition(NSApplication.shared.windows.allSatisfy { !$0.isVisible })
print("Family header fixture retained genuine terminal renderer and PTY, no windows opened")
RunLoop.main.run(until: Date().addingTimeInterval(0.35))
