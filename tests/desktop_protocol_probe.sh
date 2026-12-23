#!/bin/bash
# Nonpersistent WebKit, inline fixture only, no connection to the running console.
set -eu
cd "$(dirname "$0")/../integrations/desktop"
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
cat > "$build/main.swift" <<'SWIFT'
import AppKit
import WebKit
func workspaceText(_ de: String, _ en: String) -> String { de }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.finishLaunching()
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let view = WKWebView(frame: .zero, configuration: config)
let directory = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
MainActor.assumeIsolated { ProtocolExport.install(on: view, initialDirectory: directory) }
let window = NSWindow(contentRect: NSRect(x: 0,y: 0,width: 780,height: 470),styleMask: [.titled,.closable],backing:.buffered,defer:false)
window.title = "KiraBridge • Protokolltest"
window.contentView = view
window.center()
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
func waitFor(_ line: Int = #line, _ condition: () -> Bool) {
    let end = Date(timeIntervalSinceNow: 6)
    while !condition() && Date() < end {
        if let event = app.nextEvent(matching: .any, until: Date(timeIntervalSinceNow: 0.05), inMode: .default, dequeue: true) { app.sendEvent(event) }
        app.updateWindows()
    }
    if !condition() { print("FAIL",line,view.url?.absoluteString ?? "nil",view.title ?? "nil",window.isKeyWindow); exit(1) }
}
let html = """
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'">
<title>ready</title><p>KiraBridge · Speichertest</p>
<script>async function save(){
  try{document.title=await webkit.messageHandlers.saveProtocol.postMessage("Auswahl Ä");}
  catch(error){document.title="denied "+error;}
}</script>
"""
for path in ["/","/protocol"] {
    view.loadHTMLString(html,baseURL:URL(string:"http://127.0.0.1:8766"+path))
    waitFor { !view.isLoading && view.title == "ready" && window.isKeyWindow }
    view.evaluateJavaScript("void save()")
    if path == "/" {
        waitFor { view.title?.hasPrefix("denied") == true && window.attachedSheet == nil }
        print("PASS wrong page refused")
        continue
    }
    waitFor { window.attachedSheet is NSSavePanel && window.attachedSheet?.isKeyWindow == true }
    (window.attachedSheet as? NSSavePanel)?.cancel(nil)
    waitFor { view.title == "cancelled" && window.attachedSheet == nil }
    window.makeKeyAndOrderFront(nil)
    waitFor { window.isKeyWindow }
    print("PASS cancel")
    view.evaluateJavaScript("void save()")
    waitFor { window.attachedSheet is NSSavePanel && window.attachedSheet?.isKeyWindow == true }
    let panel = window.attachedSheet as! NSSavePanel
    let file = directory.appendingPathComponent(panel.nameFieldStringValue)
    waitFor { panel.directoryURL?.resolvingSymlinksInPath().path == directory.path && panel.nameFieldStringValue == file.lastPathComponent }
    let settled = Date(timeIntervalSinceNow: 0.6)
    waitFor { Date() >= settled && panel.isKeyWindow && app.keyWindow === panel }
    guard panel.directoryURL?.resolvingSymlinksInPath().path == directory.path,
          panel.nameFieldStringValue == file.lastPathComponent else { exit(1) }
    let pid = getpid()
    DispatchQueue.global().async {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        process.arguments = ["-l", "JavaScript", "-e", """
        const apps=Application("System Events").processes.whose({unixId:\(pid)})();
        if(apps.length!==1)throw Error("probe identity");
        const sheet=apps[0].windows.byName("KiraBridge • Protokolltest").sheets[0];
        if (!sheet.textFields.value().some(v=>v==="\(file.lastPathComponent)"||v==="\(file.deletingPathExtension().lastPathComponent)"))throw Error("wrong filename");
        if (!sheet.popUpButtons.value().includes("\(directory.lastPathComponent)"))throw Error(JSON.stringify(sheet.popUpButtons.value()));
        const buttons=sheet.buttons().filter(b=>["Speichern","Save"].includes(b.name()));
        if(buttons.length!==1)throw Error(JSON.stringify(sheet.buttons.name()));
        buttons[0].click();
        """]
        try? process.run()
        process.waitUntilExit()
    }
    waitFor { view.title == "saved" && window.attachedSheet == nil }
    guard try String(contentsOf: file, encoding: .utf8) == "Auswahl Ä" else { exit(1) }
    print("PASS save and read back")
}
window.orderOut(nil)
SWIFT
xcrun swiftc ProtocolExport.swift "$build/main.swift" -o "$build/check"
"$build/check" "$build"
