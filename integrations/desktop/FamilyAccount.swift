import AppKit
import CryptoKit
import Darwin
import Security

// The portal is fixed by the distribution, never taken from a pasted code or a peer.
private final class NoFamilyRedirect: NSObject, URLSessionTaskDelegate {
  func urlSession(
    _ session: URLSession, task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest,
    completionHandler: @escaping (URLRequest?) -> Void
  ) { completionHandler(nil) }
}

enum FamilyAccount {
  typealias Object = [String: Any]
  struct Binding: Codable {
    let origin, account, device: String
    let key: Data
  }
  enum Failure: Error { case unavailable }
  private static let store: Object = [
    kSecClass as String: kSecClassGenericPassword,
    kSecAttrService as String: "de.netzwerkpunkt.kirabridge.family.device.v1",
    kSecAttrAccount as String: "active",
  ]
  private static func endpoint() throws -> String {
    guard Bundle.main.bundleIdentifier == "de.netzwerkpunkt.kirabridge",
      let origin = Bundle.main.object(forInfoDictionaryKey: "FamilyPortalOrigin") as? String,
      let url = URLComponents(string: origin), url.scheme == "https", url.host != nil,
      url.user == nil, url.password == nil, url.path.isEmpty, url.fragment == nil, url.query == nil
    else { throw Failure.unavailable }
    return origin
  }
  private static func binding() throws -> Binding? {
    var query = store
    query[kSecReturnData as String] = true
    var item: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &item)
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let data = item as? Data else { throw Failure.unavailable }
    return try JSONDecoder().decode(Binding.self, from: data)
  }
  static func packet(
    _ command: Object, origin: String, device: String, key: P256.Signing.PrivateKey
  ) throws -> Data {
    let body = try JSONSerialization.data(
      withJSONObject: [
        "origin": origin, "device": device, "command": command,
        "nonce": UUID().uuidString.lowercased(), "time": Int(Date().timeIntervalSince1970),
      ] as Object)
    let signature = try key.signature(for: Data("Family-v1\n".utf8) + body)
    return try JSONSerialization.data(withJSONObject: [
      "body": body.base64EncodedString(),
      "signature": signature.derRepresentation.base64EncodedString(),
    ])
  }
  private static func invoke(
    _ command: Object, origin: String, device: String, key: P256.Signing.PrivateKey
  ) async throws -> Object {
    guard let url = URL(string: origin + "/device/v1") else { throw Failure.unavailable }
    let config = URLSessionConfiguration.ephemeral
    config.httpShouldSetCookies = false
    config.httpCookieStorage = nil
    config.urlCredentialStorage = nil
    config.urlCache = nil
    config.timeoutIntervalForResource = 15
    let session = URLSession(
      configuration: config, delegate: NoFamilyRedirect(), delegateQueue: nil)
    defer { session.invalidateAndCancel() }
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try packet(command, origin: origin, device: device, key: key)
    let (data, response) = try await session.data(for: request)
    guard (response as? HTTPURLResponse)?.statusCode == 200, response.url == url,
      data.count <= 100000, let result = try JSONSerialization.jsonObject(with: data) as? Object
    else { throw Failure.unavailable }
    return result
  }
  static func relay(_ command: Object, app: String) async throws -> Object {
    let origin = try endpoint()
    guard let b = try binding(), b.origin == origin, command["app"] == nil,
      let action = command["action"] as? String,
      action == "identity" || (app == "4allpass" && action == "keeper_local")
        || (app == "kiros" && ["keeper_read", "keeper_save", "submit", "status"].contains(action))
        || (app == "kirabridge"
          && ["policy", "submit", "claim_local", "progress_local", "status"].contains(action))
    else { throw Failure.unavailable }
    var request = command
    request["app"] = app
    if let expected = request.removeValue(forKey: "expectedAccount") as? String,
      expected != b.account
    {
      throw Failure.unavailable
    }
    let result = try await invoke(
      request, origin: origin, device: b.device,
      key: P256.Signing.PrivateKey(rawRepresentation: b.key))
    if action == "identity" {
      guard result["account"] as? String == b.account, result["device"] as? String == b.device
      else { throw Failure.unavailable }
    }
    return result
  }
  @MainActor static func notice(_ message: String) {
    let alert = NSAlert()
    alert.messageText = "KiraBridge Family"
    alert.informativeText = message
    alert.runModal()
  }
  @MainActor private static var pending = false
  @MainActor static func connect() {
    guard !pending else { return }
    guard let origin = try? endpoint() else {
      notice("Der bestätigte Family-Server ist in dieser Ausgabe noch nicht eingerichtet.")
      return
    }
    pending = true
    defer { pending = false }
    do {
      if let b = try binding() {
        let info = NSAlert()
        info.messageText = "Gespeichertes Family-Konto"
        info.informativeText =
          "Konto-ID \(b.account)\nGeräte-ID \(b.device)\nZum Widerrufen im Dashboard unter „Meine Geräte“ trennen."
        info.addButton(withTitle: "Schließen")
        info.addButton(withTitle: "Lokalen Schlüssel entfernen")
        if info.runModal() == .alertSecondButtonReturn {
          guard SecItemDelete(store as CFDictionary) == errSecSuccess else {
            throw Failure.unavailable
          }
        }
        return
      }
      let alert = NSAlert()
      alert.messageText = "Family-Konto verbinden"
      alert.informativeText = "Einmalcode aus deinem persönlichen Dashboard für \(origin)"
      alert.addButton(withTitle: "Verbinden")
      alert.addButton(withTitle: "Abbrechen")
      let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 350, height: 28))
      field.placeholderString = "Kopplungscode"
      alert.accessoryView = field
      alert.window.initialFirstResponder = field
      guard alert.runModal() == .alertFirstButtonReturn else { return }
      let code = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        .replacingOccurrences(of: "-", with: "")
      field.stringValue = ""
      guard code.range(of: "^[A-Z2-7]{16}$", options: .regularExpression) != nil else {
        throw Failure.unavailable
      }
      pending = false
      pair(origin, code)
    } catch { notice("Kopplung nicht möglich. Prüfe den Code und den Schlüsselbund.") }
  }
  @MainActor private static func pair(_ origin: String, _ code: String) {
    Task { @MainActor in
      guard !pending else { return }
      pending = true
      defer { pending = false }
      do {
        let key = P256.Signing.PrivateKey()
        let result = try await invoke(
          [
            "action": "pair", "code": code,
            "key": key.publicKey.x963Representation.base64EncodedString(),
          ], origin: origin, device: "", key: key)
        guard let account = result["account"] as? String, UUID(uuidString: account) != nil,
          let device = result["device"] as? String, UUID(uuidString: device) != nil
        else { throw Failure.unavailable }
        let data = try JSONEncoder().encode(
          Binding(origin: origin, account: account, device: device, key: key.rawRepresentation))
        var query = store
        query[kSecValueData as String] = data
        query[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(query as CFDictionary, nil) == errSecSuccess else {
          throw Failure.unavailable
        }
        notice("Verbunden mit Konto \(account)\nGeräte-ID \(device)")
      } catch {
        notice(
          "Kopplung nicht bestätigt. Prüfe im Dashboard die Geräteliste, bevor du einen neuen Code erstellst."
        )
      }
    }
  }
}

@MainActor
final class KeeperAreas {
  static let choices = [
    ("threaddesk", "ThreadDesk", "Aufgaben und Wissen organisieren"),
    ("4allpass", "4AllPass", "Nur im offenen eigenen Tresor aufräumen. Kein Passwortaustausch."),
    ("tollgate", "TollGate", "Kosten beobachten und günstigere KI-Modelle vorschlagen"),
    ("kiros", "KirOS", "Hängende Agenten und liegengebliebene Aufträge erkennen"),
    ("agent-authority", "Agent Authority", "Fehlerprotokolle auswerten und Auffälligkeiten melden"),
  ]
  private(set) var buttons: [NSButton] = []
  init(_ view: NSView, available: [String], selected: [String]) {
    let heading = NSTextField(labelWithString: "Einsatzbereiche")
    heading.font = .boldSystemFont(ofSize: 13)
    heading.frame = NSRect(x: 0, y: 253, width: 460, height: 22)
    view.addSubview(heading)
    for (index, area) in Self.choices.enumerated() {
      let (id, title, detail) = area
      let button = NSButton(checkboxWithTitle: title, target: nil, action: nil)
      button.setAccessibilityIdentifier("family.keeper." + id)
      button.setAccessibilityHelp(detail)
      button.isEnabled = available.contains(id)
      button.state = button.isEnabled && selected.contains(id) ? .on : .off
      let y = CGFloat(226 - 49 * index)
      button.frame = NSRect(x: 0, y: y, width: 456, height: 22)
      let label = NSTextField(
        labelWithString: button.isEnabled ? detail : "Für dieses Konto nicht freigegeben")
      label.textColor = .secondaryLabelColor
      label.font = .systemFont(ofSize: 12)
      label.frame = NSRect(x: 20, y: y - 18, width: 444, height: 18)
      view.addSubview(button)
      view.addSubview(label)
      buttons.append(button)
    }
  }
  var selected: [String] {
    zip(Self.choices, buttons).compactMap { area, button in
      button.isEnabled && button.state == .on ? area.0 : nil
    }
  }
}

#if FAMILY_WINDOW_BROKER
  @MainActor
  enum FamilyAccountPort {
    private static var listener: KirOSTerminalSocket?
    private static var directory: String { "/private/tmp/kbfamily-\(geteuid())" }
    private static var path: String { directory + "/account.sock" }

    static func activate() {
      guard listener == nil, !FamilyHostProduct.isKirOS,
        Bundle.main.object(forInfoDictionaryKey: "FamilyPortalOrigin") != nil
      else { return }
      var info = stat()
      if mkdir(directory, 0o700) != 0 && errno != EEXIST { return }
      guard lstat(directory, &info) == 0, info.st_uid == geteuid(),
        info.st_mode & S_IFMT == S_IFDIR,
        info.st_mode & 0o077 == 0
      else { return }
      if lstat(path, &info) == 0, info.st_uid == geteuid(), info.st_mode & S_IFMT == S_IFSOCK {
        unlink(path)
      }
      listener = try? KirOSTerminalSocket(path: path, bindPeer: true) { request, _, reply in
        var command = request
        guard let pid = command.removeValue(forKey: "_verifiedPeer") as? Int32,
          let peer = try? FamilyNativePort().source(pid, nil)
        else {
          reply(["error": "not_available"])
          return
        }
        Task {
          let response = try? await FamilyAccount.relay(command, app: peer.product)
          reply(response ?? ["error": "not_available"])
        }
      }
    }

    static func call(_ command: FamilyAccount.Object) async throws -> FamilyAccount.Object {
      if !FamilyHostProduct.isKirOS { return try await FamilyAccount.relay(command, app: "kiros") }
      let name = path
      let result = try await Task.detached { () throws -> FamilyAccount.Object in
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw FamilyAccount.Failure.unavailable }
        defer { Darwin.close(fd) }
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        withUnsafeMutableBytes(of: &address.sun_path) {
          $0.copyBytes(from: name.utf8CString.map(UInt8.init(bitPattern:)))
        }
        let status = withUnsafePointer(to: &address) { a in
          a.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
          }
        }
        var pid: Int32 = 0
        var n = socklen_t(MemoryLayout<Int32>.size)
        guard status == 0, getsockopt(fd, SOL_LOCAL, LOCAL_PEERPID, &pid, &n) == 0 else {
          throw FamilyAccount.Failure.unavailable
        }
        let serverPID = pid
        guard
          try await MainActor.run(body: {
            try FamilyNativePort().source(serverPID, nil).product == "kirabridge"
          }),
          KirOSTerminalSocket.configure(fd)
        else { throw FamilyAccount.Failure.unavailable }
        let deadline = ProcessInfo.processInfo.systemUptime + 10
        KirOSTerminalSocket.writeResponse(command, to: fd, deadline: deadline)
        guard let value = KirOSTerminalSocket.readRequest(fd, deadline: deadline),
          value["error"] == nil
        else { throw FamilyAccount.Failure.unavailable }
        return value
      }.value
      return result
    }

    static func keeper() {
      Task { @MainActor in
        do {
          let identity = try await call(["action": "identity"])
          guard let id = identity["account"] as? String else {
            throw FamilyAccount.Failure.unavailable
          }
          let saved = try await call(["action": "keeper_read", "expectedAccount": id])
          guard let rev = saved["revision"] as? Int, let cents = saved["budget_cents"] as? Int
          else { throw FamilyAccount.Failure.unavailable }
          let alert = NSAlert()
          alert.messageText = "Mein Family-Hausmeister"
          alert.informativeText =
            "Konto \(id)\nNur dein eigener Zugang über 4AllPass und TollGate. 0 $ deaktiviert die Ausführung. Speichern startet keinen Auftrag."
          let form = NSView(frame: NSRect(x: 0, y: 0, width: 468, height: 400))
          let fields = [
            saved["cli"] as? String ?? "", saved["model"] as? String ?? "",
            String(format: "%.2f", Double(cents) / 100).replacingOccurrences(of: ".", with: ","),
          ].map { NSTextField(string: $0) }
          for (i, title) in ["CLI", "KI-Modell", "Monatslimit (USD)"].enumerated() {
            let label = NSTextField(labelWithString: title)
            let y = CGFloat(364 - 36 * i)
            label.frame = NSRect(x: 0, y: y + 2, width: 145, height: 22)
            fields[i].frame = NSRect(x: 148, y: y, width: 320, height: 26)
            fields[i].setAccessibilityLabel(title)
            form.addSubview(label)
            form.addSubview(fields[i])
          }
          let areas = KeeperAreas(
            form, available: saved["available"] as? [String] ?? [],
            selected: saved["areas"] as? [String] ?? [])
          alert.accessoryView = form
          alert.addButton(withTitle: "Speichern")
          alert.addButton(withTitle: "Abbrechen")
          guard alert.runModal() == .alertFirstButtonReturn else { return }
          let value = fields[2].stringValue.replacingOccurrences(of: ",", with: ".")
          guard value.range(of: "^[0-9]{1,7}([.][0-9]{1,2})?$", options: .regularExpression) != nil,
            let amount = Decimal(string: value, locale: Locale(identifier: "en_US_POSIX")),
            amount <= 1_000_000
          else {
            FamilyAccount.notice(
              "Bitte ein Monatslimit mit maximal zwei Nachkommastellen eintragen.")
            return
          }
          _ = try await call([
            "action": "keeper_save", "expectedAccount": id, "revision": rev,
            "areas": areas.selected,
            "cli": fields[0].stringValue, "model": fields[1].stringValue,
            "budget_cents": NSDecimalNumber(decimal: amount * 100).intValue,
          ])
          FamilyAccount.notice(
            "Profil gespeichert. Ausführung erst mit bestätigtem persönlichem Zugang und Kostenlimit."
          )
        } catch {
          FamilyAccount.notice(
            "Family-Hausmeister nicht verfügbar. Prüfe KiraBridge, die Gerätebindung und deine Angaben."
          )
        }
      }
    }
  }
#endif
