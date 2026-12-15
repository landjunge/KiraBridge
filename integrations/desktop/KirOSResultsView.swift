import AppKit
import Darwin
import Quartz

/// Uses the same active Family layout as the installed bridge.
enum KirOSWorkFolder {
    struct ResultFile: Equatable {
        let url: URL
        let modified: Date
        let device: dev_t
        let inode: ino_t

        func matches(_ other: ResultFile) -> Bool {
            url == other.url && device == other.device && inode == other.inode
        }
    }

    @MainActor static var configDirectory: URL {
        let home = FileManager.default.homeDirectoryForCurrentUser
#if FAMILY_WINDOW_BROKER
        let registration = FamilyConfiguration.registrationPath(home: home.path,
            familyHome: ProcessInfo.processInfo.environment["KIRABRIDGE_FAMILY_HOME"])
        return URL(fileURLWithPath: registration).deletingLastPathComponent()
#else
        return home.appendingPathComponent(".config/kirabridge", isDirectory: true)
#endif
    }

    @MainActor static func url(team: UUID) -> URL? {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let documents = home.appendingPathComponent("Documents/KiraBridge Family/KirOS", isDirectory: true)
            .appendingPathComponent(team.uuidString.lowercased(), isDirectory: true)
        if isDirectory(documents) { return documents }
        let legacy = home.appendingPathComponent(".config/kirabridge", isDirectory: true)
        let config = configDirectory
        let work = config.path == legacy.path
            ? home.appendingPathComponent(".local/share/kirabridge/work", isDirectory: true)
            : config.deletingLastPathComponent().appendingPathComponent("work", isDirectory: true)
        let folder = work.appendingPathComponent("kiros", isDirectory: true)
            .appendingPathComponent(team.uuidString.lowercased(), isDirectory: true)
        return isDirectory(folder) ? folder : nil
    }

    static func isDirectory(_ folder: URL) -> Bool {
        canonicalDirectory(folder) != nil
    }

    private static func canonicalDirectory(_ folder: URL) -> URL? {
        var info = stat()
        guard folder.isFileURL, lstat(folder.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
              let path = resolvedPath(folder.path) else { return nil }
        return URL(fileURLWithPath: path, isDirectory: true)
    }

    private static func resolvedPath(_ path: String) -> String? {
        guard let resolved = realpath(path, nil) else { return nil }
        defer { free(resolved) }
        return String(validatingUTF8: resolved)
    }

    static func stillAvailable(_ file: ResultFile, in folder: URL) -> Bool {
        guard let directory = canonicalDirectory(folder),
              let current = resultFile(file.url, in: directory, modified: file.modified) else { return false }
        return file.matches(current)
    }

    private static func resultFile(_ url: URL, in folder: URL, modified: Date) -> ResultFile? {
        guard url.isFileURL, url.path.hasPrefix(folder.path + "/"),
              resolvedPath(url.path) == url.path else { return nil }
        var info = stat()
        guard lstat(url.path, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return nil }
        return ResultFile(url: url, modified: modified, device: info.st_dev, inode: info.st_ino)
    }

    /// Newest regular files first. Hidden entries, packages and links are skipped,
    /// and the walk is bounded in depth and entries.
    static func recent(in folder: URL, limit: Int = 12, scanLimit: Int = 2000) -> [ResultFile] {
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .isSymbolicLinkKey, .contentModificationDateKey]
        guard let folder = canonicalDirectory(folder), let walker = FileManager.default.enumerator(
            at: folder, includingPropertiesForKeys: Array(keys),
            options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { return [] }
        var found: [ResultFile] = []
        var seen = 0
        for case let url as URL in walker {
            seen += 1
            if seen > scanLimit { break }
            if walker.level > 4 { walker.skipDescendants(); continue }
            guard let values = try? url.resourceValues(forKeys: keys), values.isRegularFile == true,
                  values.isSymbolicLink != true, let modified = values.contentModificationDate,
                  let file = resultFile(url, in: folder, modified: modified) else { continue }
            found.append(file)
        }
        return Array(found.sorted { $0.modified > $1.modified }.prefix(limit))
    }
}

/// Right column in the KirOS tab: the latest files in the work folder and a Quick Look preview
/// (web pages, images, video, audio, code and documents).
final class KirOSPreviewView: LayoutView {
    var canUseResults: () -> Bool = { true }
    private let heading = label("kiros.results", size: 18, weight: .semibold)
    private let help = wrapping("")
    private let folderText = wrapping("")
    private let empty = wrapping("")
    private var finder: NSButton!
    private var rows: [NSButton] = []
    private var files: [KirOSWorkFolder.ResultFile] = []
    private var selected: KirOSWorkFolder.ResultFile?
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
        let folder = canUseResults() ? folder : nil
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

    func reload(chooseFirst: Bool = true) {
        let found = canUseResults() ? (folder.map { KirOSWorkFolder.recent(in: $0) } ?? []) : []
        if found != files {
            files = found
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
        let previous = selected
        selected = previous.flatMap { old in files.first(where: { $0.matches(old) }) }
            ?? (chooseFirst ? files.first : nil)
        if let folder, let current = selected, !KirOSWorkFolder.stillAvailable(current, in: folder) { selected = nil }
        for (index, row) in rows.enumerated() {
            row.font = .systemFont(ofSize: 12, weight: files[index] == selected ? .semibold : .regular)
        }
        let changedIdentity = selected.map { previous?.matches($0) == false } ?? false
        if let preview, (preview.previewItem as? NSURL) as URL? != selected?.url || changedIdentity {
            preview.previewItem = nil
            preview.previewItem = selected.map { $0.url as NSURL }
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
        guard canUseResults(), files.indices.contains(sender.tag), rows[sender.tag] === sender, let folder,
              KirOSWorkFolder.stillAvailable(files[sender.tag], in: folder) else { return }
        selected = files[sender.tag]
        reload(chooseFirst: false)
    }

    @objc private func showInFinder() {
        guard canUseResults(), let folder else { return }
        if let selected {
            guard KirOSWorkFolder.stillAvailable(selected, in: folder) else { return }
            NSWorkspace.shared.activateFileViewerSelecting([selected.url])
        } else if KirOSWorkFolder.isDirectory(folder) {
            NSWorkspace.shared.open(folder)
        }
    }
}
