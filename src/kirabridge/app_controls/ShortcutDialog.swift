import AppKit
import ScreenCaptureKit

// One dialog phase per invocation. Never synthesize keystrokes or activate another app.
let service = "com.apple.WorkflowKit.ShortcutsViewService"
let input = try JSONDecoder().decode(
  [String: String].self, from: FileHandle.standardInput.readDataToEndOfFile())
let mode = input["mode"]!
_ = NSApplication.shared
func require(_ flag: Bool) { if !flag { exit(2) } }

require(AXIsProcessTrusted() && CGPreflightScreenCaptureAccess())
let running = NSRunningApplication.runningApplications(withBundleIdentifier: service)
let visible =
  CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
  as? [[String: Any]] ?? []
let ownedWindows = visible.filter { entry in
  running.contains { $0.processIdentifier == entry["kCGWindowOwnerPID"] as? Int32 }
}
if mode == "preflight" {
  require(ownedWindows.isEmpty)
  exit(0)
}
if ownedWindows.isEmpty { exit(3) }
require(ownedWindows.count == 1)
guard let pid = ownedWindows[0]["kCGWindowOwnerPID"] as? Int32,
  let wid = ownedWindows[0]["kCGWindowNumber"] as? UInt32,
  let process = NSRunningApplication(processIdentifier: pid)
else { exit(2) }
// XPC services can lack NSRunningApplication.launchDate. Use the kernel start time.
var info = proc_bsdinfo()
let size = Int32(MemoryLayout<proc_bsdinfo>.size)
require(proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size && info.pbi_start_tvsec > 0)
let owner = "\(pid)-\(info.pbi_start_tvsec)-\(info.pbi_start_tvusec)"
require(process.bundleIdentifier == service)
require(mode == "choose" || owner == input["owner"])
let app = AXUIElementCreateApplication(pid)
AXUIElementSetMessagingTimeout(app, 1)
func attr(_ e: AXUIElement, _ k: String) -> CFTypeRef? {
  var raw: CFTypeRef?
  guard AXUIElementCopyAttributeValue(e, k as CFString, &raw) == .success else { return nil }
  return raw
}
func val(_ e: AXUIElement, _ k: String) -> String { attr(e, k) as? String ?? "" }
func nodes(_ w: AXUIElement) -> [AXUIElement] {
  var q = [w]
  var i = 0
  while i < q.count && q.count < 150 {
    q += attr(q[i], "AXChildren") as? [AXUIElement] ?? []
    i += 1
  }
  require(i == q.count)
  return q
}

func unique(_ list: [AXUIElement]) -> AXUIElement {
  require(list.count == 1)
  return list[0]
}
func press(_ button: AXUIElement) {
  require(attr(button, "AXEnabled") as? Bool == true)
  require(AXUIElementPerformAction(button, "AXPress" as CFString) == .success)
}
func done(_ list: [AXUIElement]) {
  press(
    unique(
      list.filter {
        val($0, "AXRole") == "AXButton" && ["Fertig", "Done"].contains(val($0, "AXDescription"))
      }))
}

let window = unique(attr(app, "AXWindows") as? [AXUIElement] ?? [])
let all = nodes(window)
for element in all {
  var actual: pid_t = 0
  require(AXUIElementGetPid(element, &actual) == .success && actual == pid)
}
if mode == "choose" || mode == "fill" {
  let name = input["name"]!
  let title = val(window, "AXTitle")
  require(title == name || title.hasPrefix(name + "  —  "))
  require(all.contains { val($0, "AXRole") == "AXStaticText" && val($0, "AXValue") == name })
}
if mode == "choose" {
  let row = unique(
    all.filter {
      val($0, "AXRole") == "AXRow"
        && nodes($0).contains(where: {
          val($0, "AXRole") == "AXStaticText"
            && ["Website öffnen", "Open Website", "Open a Website"].contains(val($0, "AXValue"))
        })
    })
  require(AXUIElementSetAttributeValue(row, "AXSelected" as CFString, kCFBooleanTrue) == .success)
  require(attr(row, "AXSelected") as? Bool == true)
  require(
    all.filter { val($0, "AXRole") == "AXRow" && attr($0, "AXSelected") as? Bool == true }.count
      == 1)
  done(all)

  print(owner)
} else if mode == "fill" {
  let challenge = input["challenge"]!
  let field = unique(all.filter { val($0, "AXRole") == "AXTextField" })
  require(
    all.contains {
      val($0, "AXRole") == "AXStaticText" && val($0, "AXValue").lowercased().contains("website")
    })
  require(
    AXUIElementSetAttributeValue(field, "AXValue" as CFString, challenge as CFString) == .success)
  require(val(field, "AXValue") == challenge)
  done(all)

} else if mode == "capture" {
  require(val(window, "AXSubrole") == "Quick Look")
  let content = try await SCShareableContent.excludingDesktopWindows(
    true, onScreenWindowsOnly: true)
  let owned = content.windows.filter { $0.owningApplication?.processID == pid }
  require(
    owned.count == 1
      && owned[0].owningApplication?.bundleIdentifier
        == "com.apple.WorkflowKit.ShortcutsViewService"
  )
  require(owned[0].windowID == wid)
  let filter = SCContentFilter(desktopIndependentWindow: owned[0])
  let config = SCStreamConfiguration()
  config.width = Int(owned[0].frame.width)
  config.height = Int(owned[0].frame.height)
  require((64...4096).contains(config.width) && (64...4096).contains(config.height))
  config.showsCursor = false
  let image: CGImage = await withCheckedContinuation { continuation in
    SCScreenshotManager.captureImage(contentFilter: filter, configuration: config) { image, error in
      guard let image = image, error == nil else { exit(4) }
      continuation.resume(returning: image)
    }
  }
  guard let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
  else { exit(4) }
  FileHandle.standardOutput.write(Data("\(wid)\n".utf8))
  FileHandle.standardOutput.write(data)

} else if mode == "close" {
  require(input["window"] == String(wid))
  _ = unique(all.filter { val($0, "AXSubrole") == "Quick Look" })
  press(unique(all.filter { val($0, "AXSubrole") == "AXCloseButton" }))

} else if mode == "once" {
  require(
    all.contains {
      val($0, "AXRole") == "AXStaticText"
        && [
          "Darf „QR-Code erstellen“ 1 strichcode ausgeben?",
          "Allow “Make QR Code” to output 1 barcode?",
        ].contains(val($0, "AXValue"))
    })
  press(
    unique(
      all.filter {
        val($0, "AXRole") == "AXButton"
          && ["Einmal erlauben", "Allow Once"].contains(val($0, "AXDescription"))
      }))

} else {
  exit(2)
}
