let app = NSApplication.shared
app.setActivationPolicy(.regular)
let rootMenu = NSMenu()
let application = NSMenuItem()
rootMenu.addItem(application)
application.submenu = NSMenu(title: "Menüprüfung")
application.submenu?.addItem(withTitle: "Beenden", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
let folders = DesktopFolderMenu()
folders.install(in: rootMenu)
app.mainMenu = rootMenu
let window = NSWindow(contentRect: NSRect(x: 260,y: 570,width: 580,height: 135),
                      styleMask: [.titled,.closable], backing: .buffered, defer: false)
window.title = "KiraBridge · isolierte Datei-Menüprüfung"
let label = NSTextField(labelWithString: "Datei → Arbeitsordner, Datenordner oder Sicherungsordner öffnen")
label.frame = NSRect(x:20,y:58,width:542,height:28)
window.contentView?.addSubview(label)
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
app.run()
