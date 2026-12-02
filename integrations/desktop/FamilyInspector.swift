// Details for the selected process and entry points to the existing console.
// In the KirOS tab the same column previews KirOS's work results.
import AppKit
import Quartz

/// Uses the same active Family layout as the installed bridge.
enum KirOSWorkFolder {
    @MainActor static var configDirectory: URL {
        let home = FileManager.default.homeDirectoryForCurrentUser
#if FAMILY_WINDOW_BROKER
        let registration = FamilyNativePort.registrationPath(home: home.path,
            familyHome: ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"])
        return URL(fileURLWithPath: registration).deletingLastPathComponent()
#else
        return home.appendingPathComponent(".config/kirabridge", isDirectory: true)
#endif
    }

    @MainActor static func url(team: UUID) -> URL? {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let legacy = home.appendingPathComponent(".config/kirabridge", isDirectory: true)
        let config = configDirectory
        let work = config.path == legacy.path
            ? home.appendingPathComponent(".local/share/kirabridge/work", isDirectory: true)
            : config.deletingLastPathComponent().appendingPathComponent("work", isDirectory: true)
        let folder = work.appendingPathComponent("kiros", isDirectory: true)
            .appendingPathComponent(team.uuidString.lowercased(), isDirectory: true)
        guard let values = try? folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
              values.isDirectory == true, values.isSymbolicLink != true else { return nil }
        return folder
    }

    /// Newest regular files first. Hidden entries, packages and links are skipped,
    /// and the walk is bounded in depth and entries.
    static func recent(in folder: URL, limit: Int = 12, scanLimit: Int = 2000) -> [(url: URL, modified: Date)] {
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .isSymbolicLinkKey, .contentModificationDateKey]
        guard let walker = FileManager.default.enumerator(
            at: folder, includingPropertiesForKeys: Array(keys),
            options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { return [] }
        var found: [(url: URL, modified: Date)] = []
        var seen = 0
        for case let url as URL in walker {
            seen += 1
            if seen > scanLimit { break }
            if walker.level > 4 { walker.skipDescendants(); continue }
            guard let values = try? url.resourceValues(forKeys: keys), values.isRegularFile == true,
                  values.isSymbolicLink != true, let modified = values.contentModificationDate else { continue }
            found.append((url, modified))
        }
        return Array(found.sorted { $0.modified > $1.modified }.prefix(limit))
    }
}

/// Right column in the KirOS tab: the latest files in the work folder and a Quick Look preview
/// (web pages, images, video, audio, code and documents).
final class KirOSPreviewView: LayoutView {
    private let heading = label("kiros.results", size: 18, weight: .semibold)
    private let help = wrapping("")
    private let folderText = wrapping("")
    private let empty = wrapping("")
    private var finder: NSButton!
    private var rows: [NSButton] = []
    private var files: [URL] = []
    private var selected: URL?
    private let preview = QLPreviewView(frame: .zero, style: .compact)
    private var folder: URL?
    private var timer: Timer?
    private var hasTeam = false
    private var hasMembers = false
    private var member: KirOSMember?

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.surface
        finder = compactButton(L("kiros.finder"), target: self, action: #selector(showInFinder), symbol: "folder")
        for view in [help, heading, folderText, empty, finder!] as [NSView] { addSubview(view) }
        if let preview { preview.shouldCloseWithWindow = false; addSubview(preview) }
        arrange = { [weak self] r in self?.place(r) }
    }
    required init?(coder: NSCoder) { fatalError() }

    func show(folder: URL?, team: KirOSTeam?, member: KirOSMember?) {
        let hasTeam = team != nil
        let hasMembers = team?.members.isEmpty == false
        let contextChanged = self.hasTeam != hasTeam || self.hasMembers != hasMembers || self.member != member
        self.hasTeam = hasTeam
        self.hasMembers = hasMembers
        self.member = member
        if folder == self.folder && (folder == nil || timer != nil) {
            if contextChanged || help.stringValue.isEmpty { localize() }
            return
        }
        self.folder = folder
        timer?.invalidate()
        timer = nil
        if folder != nil {
            let timer = Timer(timeInterval: 3, repeats: true) { [weak self] _ in self?.reload() }
            self.timer = timer
            RunLoop.main.add(timer, forMode: .common)
        }
        reload()
    }

    func stop() { timer?.invalidate(); timer = nil }

    func reload() {
        let found = folder.map { KirOSWorkFolder.recent(in: $0) } ?? []
        let urls = found.map(\.url)
        if urls != files || rows.count != urls.count {
            files = urls
            rows.forEach { $0.removeFromSuperview() }
            rows = found.enumerated().map { index, item in
                let time = DateFormatter.localizedString(from: item.modified, dateStyle: .none, timeStyle: .short)
                let row = NSButton(title: item.url.lastPathComponent + "  ·  " + time, target: self, action: #selector(choose(_:)))
                row.isBordered = false; row.alignment = .left; row.tag = index
                row.font = .systemFont(ofSize: 12); row.contentTintColor = Palette.accent
                row.lineBreakMode = .byTruncatingMiddle
                row.toolTip = item.url.path
                addSubview(row)
                return row
            }
        }
        if selected.map({ !files.contains($0) }) ?? true { selected = files.first }
        for (index, row) in rows.enumerated() {
            row.font = .systemFont(ofSize: 12, weight: files[index] == selected ? .semibold : .regular)
        }
        if let preview, (preview.previewItem as? NSURL) as URL? != selected {
            preview.previewItem = selected.map { $0 as NSURL }
        }
        preview?.isHidden = selected == nil
        localize()
    }

    func localize() {
        if let member {
            help.stringValue = member.name.isEmpty ? member.profileDetail : member.name + " · " + member.profileDetail
        } else if hasMembers {
            help.stringValue = workspaceText("Wähle links ein Mitglied oder öffne „Neue Sitzung“.",
                                             "Choose a member on the left or open New session.")
        } else if hasTeam {
            help.stringValue = workspaceText("Füge im Teamdialog einen Worker hinzu.", "Add a worker in the team editor.")
        } else {
            help.stringValue = workspaceText("Wähle oder erstelle ein Team, um anzufangen.",
                                             "Choose or create a team to get started.")
        }
        heading.stringValue = L("kiros.results")
        finder.title = L("kiros.finder"); finder.toolTip = finder.title
        finder.isHidden = folder == nil
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let shown = folder.map { $0.path.hasPrefix(home) ? "~" + $0.path.dropFirst(home.count) : $0.path } ?? ""
        finder.toolTip = folder == nil ? finder.title : L("kiros.folder", ["path": String(shown)])
        folderText.stringValue = L("kiros.noFolder")
        folderText.isHidden = folder != nil || !hasTeam
        empty.stringValue = L("kiros.noResults")
        empty.isHidden = folder == nil || !files.isEmpty
        needsLayout = true
    }

    private func place(_ r: NSRect) {
        let pad = FamilyLayout.pad, w = max(0, r.width - 2 * pad)
        let helpHeight = max(16, help.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: w, height: 72)).height ?? 16)
        help.frame = NSRect(x: pad, y: 16, width: w, height: helpHeight)
        heading.frame = NSRect(x: pad, y: help.frame.maxY + 16, width: w, height: 24)
        folderText.frame = NSRect(x: pad, y: heading.frame.maxY + 6, width: w, height: 32)
        var y = folderText.isHidden ? heading.frame.maxY + 6 : folderText.frame.maxY + 4
        if !empty.isHidden { empty.frame = NSRect(x: pad, y: y, width: w, height: 34); y += 40 }
        for row in rows { row.frame = NSRect(x: pad, y: y, width: w, height: 22); y += 24 }
        let h = FamilyLayout.buttonHeight
        finder.frame = NSRect(x: pad, y: r.height - h - pad, width: w, height: h)
        let top = y + 8, bottom = finder.frame.minY - 8
        preview?.frame = NSRect(x: pad, y: top, width: w, height: max(0, bottom - top))
    }

    @objc private func choose(_ sender: NSButton) {
        guard files.indices.contains(sender.tag) else { return }
        selected = files[sender.tag]
        reload()
    }

    @objc private func showInFinder() {
        if let selected { NSWorkspace.shared.activateFileViewerSelecting([selected]) }
        else if let folder { NSWorkspace.shared.open(folder) }
    }
}

final class InspectorViewController: NSViewController {
    var onPermissions: (() -> Void)?
    var onTerminals: (() -> Void)?
    private var agent: AgentInfo?
    private var context: AgentContext?
    private var stale = false
    private let staleNotice = wrapping("")
    private var heading: NSTextField!, subtitle: NSTextField!
    private var keys: [NSTextField] = [], values: [NSTextField] = []
    private var permissions: NSButton!, advanced: NSButton!
    private let kiros = KirOSPreviewView(frame: .zero)
    private(set) var showsKirOS = false

    override func loadView() {
        let root = LayoutView(); root.color = Palette.surface; view = root
        heading = label("family.details", size: 18, weight: .semibold)
        subtitle = wrapping(L("inspector.none"))
        root.addSubview(heading); root.addSubview(subtitle); root.addSubview(staleNotice)
        for _ in 0..<8 {
            let k = NSTextField(labelWithString: ""), v = NSTextField(labelWithString: "")
            k.font = .systemFont(ofSize: 11); k.textColor = Palette.muted
            v.font = .systemFont(ofSize: 12); v.textColor = Palette.accent
            v.lineBreakMode = .byTruncatingTail
            root.addSubview(k); root.addSubview(v); keys.append(k); values.append(v)
        }
        permissions = compactButton(L("inspector.permissions"), target: self, action: #selector(permissionsPressed), symbol: "lock.shield")
        advanced = compactButton(L("inspector.terminals"), target: self, action: #selector(terminalsPressed), symbol: "terminal")
        root.addSubview(permissions); root.addSubview(advanced)
        kiros.isHidden = true
        root.addSubview(kiros)
        root.arrange = { [weak self] r in self?.arrange(r) }
        render()
    }

    /// The KirOS tab shows the work results of the KirOS session instead of agent details.
    func showKirOS(_ folder: URL?, team: KirOSTeam?, member: KirOSMember?, visible: Bool) {
        guard isViewLoaded else { return }
        showsKirOS = visible
        for view in view.subviews where view !== kiros { view.isHidden = visible }
        if !visible { staleNotice.isHidden = !stale || agent == nil }
        kiros.isHidden = !visible
        if visible { kiros.show(folder: folder, team: team, member: member) } else { kiros.stop() }
        view.needsLayout = true
    }

    private func arrange(_ r: NSRect) {
        kiros.frame = r
        let pad = FamilyLayout.pad, w = max(0, r.width - 2 * pad)
        heading.frame = NSRect(x: pad, y: 16, width: w, height: 24)
        subtitle.frame = NSRect(x: pad, y: 46, width: w, height: 18)
        staleNotice.frame = NSRect(x: pad, y: 69, width: w, height: 34)
        var y: CGFloat = staleNotice.isHidden ? 76 : 107
        let keyWidth = min(w * 0.56, max(80, keys.map(\.fittingSize.width).max() ?? 0))
        for i in keys.indices {
            keys[i].frame = NSRect(x: pad, y: y, width: keyWidth, height: 17)
            values[i].frame = NSRect(x: pad + keyWidth + 8, y: y, width: max(0, w - keyWidth - 8), height: 17)
            if !keys[i].stringValue.isEmpty { y += FamilyLayout.rowHeight }
        }
        let h = FamilyLayout.buttonHeight
        advanced.frame = NSRect(x: pad, y: max(y, r.height - h - pad), width: w, height: h)
        permissions.frame = NSRect(x: pad, y: max(y, r.height - 2 * h - pad - 8), width: w, height: h)
    }

    func show(_ agent: AgentInfo?, context: AgentContext? = nil, stale: Bool) {
        self.agent = agent
        self.context = context
        self.stale = stale
        render()
    }

    private func render() {
        guard isViewLoaded else { return }
        let a = agent
        subtitle.stringValue = a?.name ?? L("inspector.none")
        staleNotice.stringValue = L("center.stale")
        staleNotice.isHidden = !stale || a == nil || showsKirOS
        var rows: [(String, String)] = a.map {
            [("inspector.state", $0.stateText), ("inspector.model", $0.model.isEmpty ? "—" : $0.model),
             ("inspector.kind", $0.kindText), ("inspector.version", $0.version.isEmpty ? "—" : $0.version)]
        } ?? []
        if a != nil, let c = context {
            rows += [("inspector.effort", c.effort),
                     ("inspector.role", c.role.isEmpty ? "" : L("inspector.role." + c.role)),
                     ("inspector.session", c.session), ("inspector.host", c.host)].filter { !$0.1.isEmpty }
        }
        for i in keys.indices {
            keys[i].stringValue = i < rows.count ? L(rows[i].0) : ""
            values[i].stringValue = i < rows.count ? rows[i].1 : ""
            values[i].toolTip = i < rows.count ? rows[i].1 : nil
        }
        view.needsLayout = true
    }
    func focusActions() { view.window?.makeFirstResponder(permissions) }
    @objc private func permissionsPressed() { onPermissions?() }
    @objc private func terminalsPressed() { onTerminals?() }
    func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("family.details")
        kiros.localize()
        permissions.title = L("inspector.permissions"); advanced.title = L("inspector.terminals")
        for button in [permissions!, advanced!] {
            button.toolTip = button.title
            button.image?.accessibilityDescription = button.title
        }
        render()
    }
}
