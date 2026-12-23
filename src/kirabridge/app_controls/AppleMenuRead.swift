// Read only the fixed public menu path. Never inspect documents, app windows or recents.
import AppKit

struct Query: Decodable {
  let bundle, path: String
  let labels: [String: [String]]
}
struct Failure: Error {}

func attr(_ item: AXUIElement, _ key: String) throws -> CFTypeRef {
  var raw: CFTypeRef?
  guard AXUIElementCopyAttributeValue(item, key as CFString, &raw) == .success, let value = raw
  else { throw Failure() }
  return value
}
func norm(_ text: String) -> String {
  text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
    .trimmingCharacters(in: CharacterSet(charactersIn: " …."))
}
func observe(_ query: Query, _ app: NSRunningApplication) throws -> (AXUIElement, String, Bool) {
  let pid = app.processIdentifier
  let root = AXUIElementCreateApplication(pid)
  guard AXUIElementSetMessagingTimeout(root, 2) == .success else { throw Failure() }
  let bar = try attr(root, "AXMenuBar")
  guard CFGetTypeID(bar) == AXUIElementGetTypeID() else { throw Failure() }
  var current = bar as! AXUIElement
  var variants = query.labels
  for (i, role) in ["AXMenuBarItem", "AXMenu", "AXMenuItem"].enumerated() {
    guard let children = try attr(current, "AXChildren") as? [AXUIElement], children.count <= 180
    else { throw Failure() }
    var hits = [AXUIElement]()
    var found = variants
    for child in children {
      var owner: pid_t = 0
      guard AXUIElementGetPid(child, &owner) == .success && owner == pid else { throw Failure() }
      guard try attr(child, "AXRole") as? String == role else { continue }
      if i != 1 {
        var value: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(child, "AXTitle" as CFString, &value)
        if status == .noValue || status == .attributeUnsupported { continue }
        guard status == .success, let title = value as? String else { throw Failure() }
        let remaining = variants.filter { $0.value.count == 2 && $0.value[i / 2] == norm(title) }
        if remaining.isEmpty { continue }
        found = remaining
      }
      hits.append(child)
    }
    guard hits.count == 1 else { throw Failure() }
    current = hits[0]
    variants = found
  }
  var names: CFArray?
  guard variants.count == 1, let lang = variants.keys.first,
    AXUIElementCopyActionNames(current, &names) == .success,
    (names as? [String])?.contains("AXPress") == true,
    let enabled = try attr(current, "AXEnabled") as? Bool
  else { throw Failure() }
  return (current, lang, enabled)
}

func processStart(_ pid: pid_t) -> String? {
  var info = proc_bsdinfo()
  let size = Int32(MemoryLayout<proc_bsdinfo>.size)
  guard proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size, info.pbi_start_tvsec > 0 else {
    return nil
  }
  return String(info.pbi_start_tvsec) + "-" + String(info.pbi_start_tvusec)
}
let requests = try JSONDecoder().decode(
  [Query].self, from: FileHandle.standardInput.readDataToEndOfFile())
var result = [String: [String: String]]()
for item in requests {
  let apps = NSRunningApplication.runningApplications(withBundleIdentifier: item.bundle)
  guard AXIsProcessTrusted(), apps.count == 1, let app = apps.first,
    app.bundleURL?.resolvingSymlinksInPath().path == item.path,
    let start = processStart(app.processIdentifier),
    let before = try? observe(item, app), let after = try? observe(item, app),
    !app.isTerminated, processStart(app.processIdentifier) == start, CFEqual(before.0, after.0),
    before.1 == after.1, before.2 == after.2
  else { continue }
  result[item.bundle] = ["language": before.1, "enabled": String(before.2)]
}
FileHandle.standardOutput.write(try JSONEncoder().encode(result))
