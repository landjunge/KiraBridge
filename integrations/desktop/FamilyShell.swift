// The KiraBridge desktop shell, reused from the Agent Authority native app
// (native/macos/Sources/AgentAuthorityMac): Theme.swift (Palette, SurfaceView),
// Controllers.swift (LayoutView, MainSplitController), FamilyHeader.swift
// (FamilyHeaderView, FamilyContentController) and ProductHeader.swift
// (ProductHeaderView, ProductIconButton, ProductHeaderAssetManifest).
// Names, measurements and colours are kept; only AuthorityCore dependencies are
// replaced: AppState/Proof/Warning are absent, Localization becomes the small DE/EN
// table below and FamilySwitchClient.productIDs becomes the fixed catalog list.
// The KiraBridge host adds installed-product artwork, workspace selection,
// and service status with a confirmed restart.
import AppKit
import CoreImage
import WebKit

// MARK: ProductHeader.swift

enum FamilyHostProduct {
    static let isKirOS = Bundle.main.bundleIdentifier == "de.netzwerkpunkt.kiros"
    // The full release retains RC identifiers hidden by the numeric bundle version.
    static func release(in info: [String: Any]) -> String? {
        for key in ["KiraBridgeVersion", "CFBundleShortVersionString", "CFBundleVersion"] {
            guard let raw = info[key] as? String else { continue }
            let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if !value.isEmpty { return value.hasPrefix("v") ? value : "v" + value }
        }
        return nil
    }
    static let version = release(in: Bundle.main.infoDictionary ?? [:])
    static let id = isKirOS ? "kiros" : "kirabridge"
    static let title = isKirOS ? "KirOS" : "KiraBridge"
}

final class ProductHeaderView: NSStackView {
    static let names = ["KiraBridge", "ThreadDesk", "4AllPass", "TollGate", "Agent Authority", "KirOS"]
    private let ids = ["kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros"]
    private let activeProductID: String
    static let targetSize: CGFloat = 44
    static let targetSpacing: CGFloat = 4
    var requiredWidth: CGFloat {
        CGFloat(ids.count) * Self.targetSize + CGFloat(ids.count - 1) * Self.targetSpacing
    }
    private var selfIndex: Int { ids.firstIndex(of: activeProductID) ?? 0 }
    var onOpen: ((String) -> Void)?
    var onOpenKirOS: (() -> Bool)? { didSet { localize() } }
    var nameRowWidth: CGFloat {
        CGFloat(ids.count) * FamilyLayout.productNameWidth + CGFloat(ids.count - 1) * Self.targetSpacing
    }
    var onDetail: ((String) -> Void)?


    private var indicators: [FamilyInstallIcon] = []
    private var installedIDs = Set<String>()
    private var releases: [String: FamilyIconInstaller.Package] = [:]
    private var nextCheck: [String: Date] = [:]
    private var lookups: [String: Task<Void, Never>] = [:]
    var releaseLookup: (FamilyIconInstaller) async throws -> FamilyIconInstaller.Package = { try await $0.latest() }
    var onHostUpdate: ((String?) -> Void)?
    private var lastSyncCheck = Date()
    private var syncCheck: Task<Void, Never>?
    private var statusTimer: Timer?
    private var checkingRelease = false
    private static let context = CIContext()

    static func grayscale(_ image: NSImage) -> NSImage? {
        guard let tiff = image.tiffRepresentation, let input = CIImage(data: tiff),
              let filter = CIFilter(name: "CIColorControls", parameters: [
                  kCIInputImageKey: input, kCIInputSaturationKey: 0.0,
              ]), let output = filter.outputImage else { return nil }
        guard let bitmap = context.createCGImage(output, from: output.extent) else { return nil }
        return NSImage(cgImage: bitmap, size: image.size)
    }

    private var buttons: [ProductIconButton] = []
    let nameRow = NSStackView()
    private var nameButtons: [CompactActionButton] = []

    private func accent(for id: String) -> NSColor {
        if id == "kiros" { return Palette.kirosBrand }
        return FamilyWorkArea(rawValue: id)?.accent ?? Palette.brand
    }
    private var observer: NSObjectProtocol?
    init(activeProductID: String = FamilyHostProduct.id) {
        self.activeProductID = activeProductID
        super.init(frame: .zero)
        orientation = .horizontal; alignment = .centerY; spacing = Self.targetSpacing
        wantsLayer = true; layer?.backgroundColor = NSColor.clear.cgColor
        edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        nameRow.orientation = .horizontal
        nameRow.distribution = .fillEqually
        nameRow.spacing = Self.targetSpacing
        let assets = ProductHeaderAssetManifest.load()?.files ?? []
        for index in ids.indices {
            var crop = NSRect.zero
            var original: NSImage?
            if ids[index] == "kiros" {
                // Outer frame of the packaged 256 px KirOS artwork.
                crop = activeProductID == "kiros" ? NSRect(x: 0, y: 0, width: 256, height: 256)
                    : NSRect(x: 8, y: 14, width: 240, height: 228)
                original = productHeaderResourceURL("KirOS", extension: "png").flatMap { NSImage(contentsOf: $0) }
                original?.size = NSSize(width: 256, height: 256)
            } else if let asset = assets.first(where: { $0.appId == ids[index] }), asset.viewport.count == 4,
               asset.viewport.allSatisfy({ $0.isFinite && $0 >= 0 }), asset.viewport[2] > 0, asset.viewport[3] > 0,
               let url = productHeaderResourceURL(asset.file, extension: nil) {
                crop = NSRect(x: asset.viewport[0], y: asset.viewport[1],
                                     width: asset.viewport[2], height: asset.viewport[3])
                original = NSImage(contentsOf: url)
                original?.size = NSSize(width: 256, height: 256)
            }
            let item: NSView
            if activeProductID == "kiros" {
                let button = ProductIconButton(title: "", target: self, action: #selector(openProduct(_:)))
                button.tag = index; button.isBordered = false; button.focusRingType = .exterior
                button.original = original
                button.crop = crop
                buttons.append(button)
                item = button
            } else {
                let indicator = FamilyInstallIcon()
                indicator.checkRelease = { [weak self] in self?.checkRelease(at: index) }
                indicator.setAccessibilityRole(.button)
                indicator.imageScaling = .scaleNone
                indicator.setAccessibilityLabel(Self.names[index])
                let isKirOS = ids[index] == "kiros"
                func framed(_ image: NSImage?) -> NSImage? {
                    guard let image, !crop.isEmpty else { return nil }
                    // Manifest coordinates start at the top. Keep both variants at source resolution.
                    let source = NSRect(x: crop.minX, y: 256 - crop.maxY, width: crop.width, height: crop.height)
                    return NSImage(size: NSSize(width: 32, height: 30), flipped: false) { rect in
                        image.draw(in: rect, from: source, operation: .sourceOver, fraction: 1)
                        if isKirOS {
                            NSColor(srgbRed: 80/255, green: 225/255, blue: 143/255, alpha: 1).setStroke()
                            let border = NSBezierPath(rect: rect.insetBy(dx: 0.75, dy: 0.75))
                            border.lineWidth = 1.5
                            border.stroke()
                        }
                        return true
                    }
                }
                indicator.image = framed(original)
                indicators.append(indicator)
                item = indicator
            }
            item.identifier = NSUserInterfaceItemIdentifier(ids[index])
            item.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([item.widthAnchor.constraint(equalToConstant: Self.targetSize),
                                         item.heightAnchor.constraint(equalToConstant: Self.targetSize)])
            addArrangedSubview(item)
            let name = CompactActionButton(title: Self.names[index], target: self, action: #selector(openProduct(_:)))
            name.tag = index
            name.isBordered = false
            name.font = .systemFont(ofSize: 12, weight: .medium)
            name.focusRingType = .none
            name.cell?.lineBreakMode = .byTruncatingTail
            nameRow.addArrangedSubview(name)
            name.heightAnchor.constraint(equalToConstant: FamilyLayout.fieldHeight).isActive = true
            nameButtons.append(name)
        }
        selectProduct(ids[selfIndex])
        refreshInstallations()
        observer = NotificationCenter.default.addObserver(forName: FamilyLocalization.changed, object: nil, queue: .main) { [weak self] _ in
            self?.localize()
        }
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        statusTimer?.invalidate()
        syncCheck?.cancel()
        syncCheck = nil
        lastSyncCheck = Date()
        guard window != nil, !indicators.isEmpty else { return }
        refreshInstallations()
        statusTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            self?.refreshInstallations()
            self?.checkSyncActivity()
        }
    }

    private func checkSyncActivity() {
        guard syncCheck == nil, window?.isVisible == true else { return }
        let start = lastSyncCheck
        let now = Date()
        lastSyncCheck = now
        let installed = installedIDs
        syncCheck = Task { @MainActor [weak self] in
            let completed = await Task.detached(priority: .utility) {
                FamilySyncActivity.completed(home: FileManager.default.homeDirectoryForCurrentUser,
                                             since: start, until: now, installed: installed)
            }.value
            guard !Task.isCancelled, let self else { return }
            self.syncCheck = nil
            guard self.window?.isVisible == true else { return }
            for id in completed { self.showSync(for: id) }
        }
    }

    func showSync(for id: String) {
        guard installedIDs.contains(id), let index = ids.firstIndex(of: id),
              indicators.indices.contains(index) else { return }
        indicators[index].pulseSync(reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
    }

    private func installer(at index: Int) -> FamilyIconInstaller? {
        guard let repository = FamilyIconInstaller.repositories[ids[index]],
              let bundleID = FamilyNativePort.bundles[ids[index]] else { return nil }
        return FamilyIconInstaller(repository: repository, name: Self.names[index], bundleID: bundleID)
    }

    // The local installation poll never downloads packages. Limit the public
    // GitHub metadata check to once per hour per installed app.
    private func checkForUpdates() {
        guard window != nil, !indicators.isEmpty, !checkingRelease else { return }
        for (index, id) in ids.enumerated() where installedIDs.contains(id) {
            guard lookups[id] == nil, (nextCheck[id] ?? .distantPast) <= Date(),
                  let installer = installer(at: index) else { continue }
            nextCheck[id] = Date().addingTimeInterval(3600)
            let lookup = releaseLookup
            lookups[id] = Task { @MainActor [weak self] in
                let package = try? await lookup(installer)
                guard !Task.isCancelled, let self else { return }
                self.lookups[id] = nil
                self.releases[id] = package
                self.renderIndicators()
            }
        }
    }

    private func checkRelease(at index: Int) {
        guard !checkingRelease, let installer = installer(at: index) else { return }
        let name = Self.names[index]
        let id = ids[index]
        lookups.removeValue(forKey: id)?.cancel()
        nextCheck[id] = Date().addingTimeInterval(3600)
        checkingRelease = true
        onDetail?(name + " · " + L("family.checkRelease"))
        Task { @MainActor in
            defer {
                checkingRelease = false
                refreshInstallations()
                onDetail?("")
            }
            do {
                let package = try await releaseLookup(installer)
                releases[id] = package
                renderIndicators()
                guard window != nil else { return }
                let installed = try installer.version(at: installer.destination)
                if let installed, installed >= package.version {
                    notice(name, L("family.currentRelease") + " (" + package.tag + ")")
                    return
                }
                guard confirmInstall(installer, package: package, updating: installed != nil) else { return }
                onDetail?(name + " · " + L("family.installing"))
                let backup = try await installer.install(package)
                refreshInstallations()
                let suffix = backup.map { "\n" + L("family.previous") + " " + $0.path } ?? ""
                notice(name + " " + package.tag, L("family.installedOK") + suffix)
            } catch FamilyIconInstaller.Failure.network {
                notice(name, L("family.githubUnavailable"))
            } catch FamilyIconInstaller.Failure.unavailable {
                releases[id] = nil
                notice(name, L("family.noRelease"))
            } catch FamilyIconInstaller.Failure.conflict {
                notice(name, L("family.installConflict"))
            } catch FamilyIconInstaller.Failure.invalid {
                notice(name, L("family.invalidPackage"))
            } catch {
                notice(name, L("family.installFailed") + "\n" + error.localizedDescription)
            }
        }
    }

    func confirmInstall(_ installer: FamilyIconInstaller, package: FamilyIconInstaller.Package, updating: Bool) -> Bool {
        let alert = NSAlert()
        alert.messageText = installer.name + " " + package.tag + " · " + L(updating ? "family.updateQuestion" : "family.installQuestion")
        alert.informativeText = "GitHub · landjunge/" + installer.repository + "\n" + installer.destination.path
            + "\n\n" + L("family.installScope")
        alert.addButton(withTitle: L("restart.cancel"))
        alert.addButton(withTitle: L(updating ? "family.update" : "family.install"))
        return alert.runModal() == .alertSecondButtonReturn
    }

    private func notice(_ name: String, _ message: String) {
        let alert = NSAlert()
        alert.messageText = name
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    private func renderIndicators() {
        for (index, indicator) in indicators.enumerated() {
            let installed = installedIDs.contains(ids[index])
            let update = releases[ids[index]].flatMap { package -> String? in
                guard installed, let installer = installer(at: index),
                      let local = try? installer.version(at: installer.destination),
                      local < package.version else { return nil }
                return package.tag
            }
            if index == selfIndex {
                onHostUpdate?(update.map { L("family.updateAvailable") + " " + $0 })
            }
            indicator.show(update != nil ? .update : (installed ? .installed : .missing),
                           reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
            let description = update.map { L("family.updateAvailable") + " " + $0 + " · " + L("family.doubleClickUpdate") }
                ?? (L(installed ? "family.installed" : "family.notInstalled") + " · " + L("family.doubleClickInstall"))
            let text = Self.names[index] + " · " + description
            if indicator.toolTip != text {
                indicator.toolTip = text
                indicator.setAccessibilityHelp(text)
            }
        }
    }

    deinit {
        statusTimer?.invalidate()
        syncCheck?.cancel()
        for task in lookups.values { task.cancel() }
        if let observer { NotificationCenter.default.removeObserver(observer) }
    }

    func refreshInstallations(applications: URL = URL(fileURLWithPath: "/Applications")) {
        for index in ids.indices {
            if !buttons.isEmpty && ids[index] == "kiros" { continue }
            let installed = (!buttons.isEmpty && index == selfIndex) || (FamilyNativePort.bundles[ids[index]].map { expectedID in
                familyProductBundleInstalled(applications.appendingPathComponent(Self.names[index] + ".app"),
                                             expectedID: expectedID)
            } ?? false)
            if installed { installedIDs.insert(ids[index]) } else { installedIDs.remove(ids[index]) }
            if !buttons.isEmpty, buttons[index].isInstalled != installed { buttons[index].isInstalled = installed }
        }
        localize()
        checkForUpdates()
    }

    func localize() {
        for index in ids.indices {
            let installed = installedIDs.contains(ids[index])

            let version = index == selfIndex ? FamilyHostProduct.version : nil
            let text = ids[index] == "kiros" ? L(onOpenKirOS == nil ? "family.kirosPending" : "family.kirosOpen") : installed
                ? Self.names[index] + " · " + L("family.unknown") + " · "
                    + (version.map { L("family.version", ["version": $0]) } ?? L("family.versionUnknown"))
                : Self.names[index] + " · " + L("family.notInstalled")
            if !buttons.isEmpty {
                buttons[index].toolTip = text
                buttons[index].setAccessibilityLabel(Self.names[index])
                buttons[index].setAccessibilityHelp(text)
            }
            nameButtons[index].toolTip = text
            nameButtons[index].setAccessibilityHelp(text)
        }
        renderIndicators()
        setAccessibilityLabel(L("family.products"))
        nameRow.setAccessibilityLabel(L("family.products"))
    }

    func selectProduct(_ id: String) {
        for index in ids.indices {
            let active = ids[index] == id
            if !buttons.isEmpty { buttons[index].setAccessibilityValue(active ? L("family.selected") : nil) }
            nameButtons[index].selectedBorder = active ? accent(for: id) : nil
            nameButtons[index].setAccessibilityValue(active ? L("family.selected") : nil)
        }
    }

    @objc private func openProduct(_ button: NSButton) {
        guard ids.indices.contains(button.tag) else { return }
        let id = ids[button.tag]
        if id == "kiros" {
            if onOpenKirOS?() == true { return }
            if id == activeProductID, let onOpen {
                onOpen(id)
                return
            }
            onDetail?(L("family.kirosPending"))
        } else {
            onOpen?(id)
        }
    }
}

private final class ProductIconButton: NSButton {
    var original: NSImage?
    var crop = NSRect.zero
    var isInstalled = true { didSet { gray = nil; needsDisplay = true } }
    private var gray: NSImage?
    override var acceptsFirstResponder: Bool { true }
    override func becomeFirstResponder() -> Bool {
        let accepted = super.becomeFirstResponder()
        if accepted { needsDisplay = true }
        return accepted
    }
    override func resignFirstResponder() -> Bool {
        let accepted = super.resignFirstResponder(); needsDisplay = true; return accepted
    }
    override func keyDown(with event: NSEvent) {
        if event.keyCode == 36 || event.keyCode == 49 { performClick(nil) } else { super.keyDown(with: event) }
    }
    override func draw(_ dirtyRect: NSRect) {
        let frame = NSRect(x: 3, y: 3, width: 38, height: 38)
        var icon = original
        if !isInstalled, let original {
            if gray == nil { gray = ProductHeaderView.grayscale(original) }
            icon = gray ?? original
        }
        if let icon, crop.width > 0, crop.height > 0 {
            let scale = 32 / max(crop.width, crop.height)
            let target = NSRect(x: frame.midX - crop.width * scale / 2, y: frame.midY - crop.height * scale / 2,
                                width: crop.width * scale, height: crop.height * scale)
            let source = NSRect(x: crop.minX, y: 256 - crop.maxY, width: crop.width, height: crop.height)
            icon.draw(in: target, from: source, operation: .sourceOver, fraction: 1, respectFlipped: true, hints: nil)
        }
        if window?.firstResponder === self {
            NSColor.labelColor.setStroke()
            let focus = NSBezierPath(rect: bounds.insetBy(dx: 1, dy: 1)); focus.lineWidth = 2; focus.stroke()
        }
        if isHighlighted { NSColor(calibratedWhite: 1, alpha: 0.12).setFill(); bounds.fill() }
    }
}

// Consume the pinned shared manifest, rather than maintaining a second set of crop rectangles.
struct ProductHeaderAssetManifest: Decodable {
    struct Asset: Decodable {
        let appId: String
        let file: String
        let sha256: String
        let viewport: [Double]
    }
    let version: String
    let files: [Asset]
    static func load() -> ProductHeaderAssetManifest? {
        guard let url = productHeaderResourceURL("networkpunkt-appbar-assets", extension: "json"),
              let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }
}

func productHeaderResourceURL(_ name: String, extension ext: String?) -> URL? {
    // Packaged apps must resolve their own resources; there is no SwiftPM resource bundle here.
    Bundle.main.url(forResource: name, withExtension: ext, subdirectory: "ProductHeader")
}

// MARK: FamilyHeader.swift

/// The shared product header stays above the live split controllers.
final class FamilyHeaderView: LayoutView {
    let products = ProductHeaderView()
    let identity: FamilyHeaderIdentity
    let detail = NSTextField(labelWithString: "")
    private var bridgeStatus: FamilyServiceStatus = .checking
    override init(frame: NSRect) {
        let font = NSFont.systemFont(ofSize: FamilyLayout.wordmarkSize, weight: .bold)
        let text = NSMutableAttributedString(string: FamilyHostProduct.isKirOS ? "Kir" : "Kira", attributes: [
            .foregroundColor: Palette.wordmark, .font: font])
        text.append(NSAttributedString(string: FamilyHostProduct.isKirOS ? "OS" : "Bridge", attributes: [
            .foregroundColor: FamilyHostProduct.isKirOS ? Palette.kirosBrand : Palette.brand, .font: font]))
        identity = FamilyHeaderIdentity(title: text, version: FamilyHostProduct.version,
                                        secondaryColor: Palette.muted, showsStatus: !FamilyHostProduct.isKirOS)
        super.init(frame: frame)
        color = Palette.background
        if !FamilyHostProduct.isKirOS {
            identity.onRestart = { [weak self] in self?.restartService() }
        }
        detail.font = .systemFont(ofSize: 11)
        detail.textColor = Palette.muted
        detail.lineBreakMode = .byTruncatingTail
        detail.alignment = .right
        products.onHostUpdate = { [weak self] hint in self?.identity.versionLabel.setUpdateHint(hint) }
        products.onDetail = { [weak self] text in self?.showDetail(text) }
        [identity, products, products.nameRow, detail].forEach { addSubview($0) }
        localize()
        arrange = { [weak self] rect in
            guard let self else { return }
            let pad = FamilyLayout.pad
            let midY = rect.midY
            let productWidth = self.products.requiredWidth
            let markHeight = self.identity.wordmark.intrinsicContentSize.height
            let markY = FamilyLayout.headerGap + floor((ProductHeaderView.targetSize - markHeight) / 2)
            self.identity.frame = NSRect(origin: NSPoint(x: pad, y: markY), size: self.identity.intrinsicContentSize)
            self.products.frame = NSRect(x: max(self.identity.frame.maxX + FamilyLayout.headerGap,
                                                (rect.width - productWidth) / 2),
                                         y: FamilyLayout.headerGap, width: productWidth, height: ProductHeaderView.targetSize)
            let namesWidth = max(0, min(rect.width - 2 * pad,
                                       self.products.nameRowWidth))
            self.products.nameRow.frame = NSRect(x: (rect.width - namesWidth) / 2,
                                                  y: self.products.frame.maxY + FamilyLayout.headerGap,
                                                  width: namesWidth, height: FamilyLayout.fieldHeight)
            let detailStart = self.products.frame.maxX + FamilyLayout.headerGap
            self.detail.frame = NSRect(x: detailStart, y: midY - 8, width: max(0, rect.width - detailStart - pad), height: 16)
        }
    }

    required init?(coder: NSCoder) { fatalError() }

    func localize() {
        products.localize()
        identity.setRestartTitle(L("restart.title"))
        setBridgeStatus(bridgeStatus)
    }

    func showDetail(_ text: String) {
        detail.stringValue = text
        detail.toolTip = text.isEmpty ? nil : text
        if !text.isEmpty, let window {
            NSAccessibility.post(element: window, notification: .announcementRequested,
                                 userInfo: [.announcement: text, .priority: NSAccessibilityPriorityLevel.medium.rawValue])
        }
    }

    func setBridgeStatus(_ status: FamilyServiceStatus) {
        bridgeStatus = status
        let (key, color) = status.presentation
        identity.setStatus(label: L(key), color: color, pulsing: status == .working)
    }

    private func restartService() {
        let alert = NSAlert()
        alert.messageText = L("restart.title")
        alert.informativeText = L("restart.question")
        // Cancel is the default button; the restart only runs on explicit confirmation.
        alert.addButton(withTitle: L("restart.cancel"))
        alert.addButton(withTitle: L("restart.confirm"))
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        let uid = getuid()
        DispatchQueue.global().async {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            task.arguments = ["kickstart", "-k", "gui/\(uid)/com.kirabridge.bridge"]
            task.standardOutput = FileHandle.nullDevice
            task.standardError = FileHandle.nullDevice
            do { try task.run() } catch {
                DispatchQueue.main.async { self.showDetail(L("restart.title") + " · " + error.localizedDescription) }
            }
        }
    }
}

final class FamilySettingsController: NSViewController {
    private let heading = label("toolbar.settings", size: 16, weight: .semibold)
    private let languageLabel = label("family.language", size: 13)
    private let appearanceLabel = label("family.appearance", size: 13)
    private let language = NSPopUpButton()
    private let appearance = NSPopUpButton()
    private let dataFolder = NSButton()
    private let dataFolderStatus = label("", size: 12)
    private let resetPanels = NSButton()
    private var folderStatusKey: String?
    private var theme: String
    var onLanguage: ((String) -> Void)?
    var onTheme: ((String) -> Void)?
    var onOpenDataFolder: ((@escaping (Bool) -> Void) -> Void)?
    var onResetPanels: (() -> Void)?
    /// Per-side Showbox tab visibility (#811); absent when the host has no sidebars.
    var showboxTabs: (links: Bool, rechts: Bool)?
    var onShowboxTabs: ((ShowboxSide, Bool) -> Void)?
    private let showboxLinks = NSButton(checkboxWithTitle: "", target: nil, action: nil)
    private let showboxRechts = NSButton(checkboxWithTitle: "", target: nil, action: nil)

    init(theme: String) {
        self.theme = theme
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 340,
                                       height: (onResetPanels == nil ? 156 : 192) + (showboxTabs == nil ? 0 : 52)))
        let fields = NSGridView(views: [[languageLabel, language], [appearanceLabel, appearance]])
        fields.columnSpacing = 18
        fields.rowSpacing = 9
        fields.column(at: 0).xPlacement = .leading
        fields.column(at: 1).xPlacement = .fill
        dataFolder.bezelStyle = .rounded
        dataFolder.target = self; dataFolder.action = #selector(openDataFolder)
        dataFolder.isEnabled = onOpenDataFolder != nil
        resetPanels.bezelStyle = .rounded
        resetPanels.target = self; resetPanels.action = #selector(resetSidebarLayout)
        let folderAction = NSStackView(views: [dataFolder, dataFolderStatus])
        folderAction.orientation = .vertical
        folderAction.alignment = .leading
        folderAction.spacing = 2
        dataFolderStatus.textColor = .secondaryLabelColor
        let actions = [heading, fields, folderAction] as [NSView]
        let boxes = NSStackView(views: [showboxLinks, showboxRechts])
        boxes.orientation = .vertical
        boxes.alignment = .leading
        boxes.spacing = 4
        for (box, side) in [(showboxLinks, ShowboxSide.links), (showboxRechts, .rechts)] {
            box.target = self; box.action = #selector(showboxToggled(_:))
            box.tag = side == .links ? 0 : 1
            box.state = (side == .links ? showboxTabs?.links : showboxTabs?.rechts) == false ? .off : .on
        }
        let stack = NSStackView(views: actions + (showboxTabs == nil ? [] : [boxes])
                                + (onResetPanels == nil ? [] : [resetPanels]))
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -16),
            stack.topAnchor.constraint(equalTo: root.topAnchor, constant: 14),
            fields.widthAnchor.constraint(equalTo: stack.widthAnchor),
        ])
        language.target = self; language.action = #selector(selectLanguage)
        appearance.target = self; appearance.action = #selector(selectTheme)
        view = root
        localize()
    }

    private func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("toolbar.settings")
        languageLabel.stringValue = L("family.language")
        appearanceLabel.stringValue = L("family.appearance")
        language.setAccessibilityLabel(languageLabel.stringValue)
        appearance.setAccessibilityLabel(appearanceLabel.stringValue)
        language.removeAllItems()
        language.addItems(withTitles: ["Deutsch", "English"])
        language.selectItem(at: FamilyLocalization.language == "en" ? 1 : 0)
        appearance.removeAllItems()
        appearance.addItems(withTitles: [L("family.light"), L("family.dark")])
        appearance.selectItem(at: theme == "light" ? 0 : 1)
        dataFolder.title = L("settings.openDataFolder")
        dataFolderStatus.stringValue = folderStatusKey.map { L($0) } ?? ""
        dataFolderStatus.isHidden = folderStatusKey == nil
        resetPanels.title = L("settings.resetPanels")
        showboxLinks.title = L("settings.showbox") + ": " + L("showbox.links")
        showboxRechts.title = L("settings.showbox") + ": " + L("showbox.rechts")
    }

    @objc private func showboxToggled(_ sender: NSButton) {
        onShowboxTabs?(sender.tag == 0 ? .links : .rechts, sender.state == .on)
    }

    @objc private func selectLanguage() {
        onLanguage?(language.indexOfSelectedItem == 1 ? "en" : "de")
        localize()
    }

    @objc private func openDataFolder() {
        guard let onOpenDataFolder, dataFolder.isEnabled else { return }
        dataFolder.isEnabled = false
        folderStatusKey = "settings.resolvingDataFolder"
        localize()
        onOpenDataFolder { [weak self] opened in
            guard let self else { return }
            self.dataFolder.isEnabled = true
            self.folderStatusKey = opened ? nil : "settings.dataFolderUnavailable"
            self.localize()
            if !opened {
                NSAccessibility.post(element: self.dataFolderStatus, notification: .announcementRequested,
                    userInfo: [.announcement: self.dataFolderStatus.stringValue,
                               .priority: NSAccessibilityPriorityLevel.medium.rawValue])
            }
        }
    }

    @objc private func resetSidebarLayout() { onResetPanels?() }

    @objc private func selectTheme() {
        theme = appearance.indexOfSelectedItem == 0 ? "light" : "dark"
        onTheme?(theme)
    }
}

final class FamilyContentController: NSViewController {
    let header = FamilyHeaderView()
    let split: MainSplitController
    var onOpenStandalone: ((String) -> Void)?
    var onWorkspaceTeamChanged: (() -> Void)?
    var onWorkAreaChanged: (() -> Void)?
    let kirosWorkspace: KirOSWorkspaceController?
    private weak var productView: NSView?
    private var productTabs: FamilyCollectionBar?
    var dismissTollGate: (() -> Bool)?

    init(split: MainSplitController, kirosWorkspace: KirOSWorkspaceController? = nil) {
        self.split = split
        self.kirosWorkspace = kirosWorkspace
        super.init(nibName: nil, bundle: nil)
        if let kirosWorkspace {
            addChild(kirosWorkspace)
            kirosWorkspace.onContextChanged = { [weak self] _, _ in self?.updateKirOSContext() }
            kirosWorkspace.editorParentWindow = { [weak self] in self?.view.window }
            split.sidebar.onEditKirOSTeam = { [weak kirosWorkspace] in kirosWorkspace?.editSelectedTeam() }
            split.sidebar.onEditKirOSMember = { [weak kirosWorkspace] id in kirosWorkspace?.editTeamMember(id) }
            split.sidebar.onAddSoloWorker = { [weak kirosWorkspace] in kirosWorkspace?.addSoloWorker() }
            split.sidebar.onCreateKirOSTeam = { [weak kirosWorkspace] in kirosWorkspace?.createTeam() }
            split.sidebar.onSelectKirOSTeam = { [weak kirosWorkspace] in kirosWorkspace?.selectTeam($0) }
            split.sidebar.onSelectKirOSMember = { [weak self, weak kirosWorkspace] id in
                guard let self, self.split.main.terminalVisible || self.selectModule(1) else { return }
                kirosWorkspace?.selectProfile(id)
            }
            header.products.onOpenKirOS = { [weak self] in self?.selectModule(1) ?? false }
        }
        header.products.onOpen = { [weak self] product in
            guard let self else { return }
            if product == "kirabridge" {
                let leftDashboard = self.dismissTollGate?() == true
                let leftWorkspace = self.productView != nil
                let leftTerminal = self.split.main.terminalVisible
                if leftWorkspace || leftTerminal { self.selectModule(0) }
                if leftDashboard || leftWorkspace || leftTerminal {
                    self.header.showDetail("")
                    return
                }
            }
            self.onOpenStandalone?(product)
        }
    }

    @discardableResult
    func selectModule(_ index: Int) -> Bool {
        if index == 1 && kirosWorkspace == nil { return false }
        _ = dismissTollGate?()
        if productView != nil { presentProductView(nil, product: nil, tabs: nil) }
        if index == 1 {
            guard let kirosWorkspace else { return false }
            split.main.showTerminal(kirosWorkspace.view)
            kirosWorkspace.show()
        } else {
            split.main.returnFromTerminal()
        }
        let visible = split.main.terminalVisible
        split.useKirOSPanels(visible)
        header.products.selectProduct(visible ? "kiros" : "kirabridge")
        header.showDetail("")
        updateKirOSContext()
        return true
    }

    func updateKirOSContext() {
        let visible = split.main.terminalVisible && productView == nil
        let team = kirosWorkspace?.selectedTeam
        let profile = kirosWorkspace?.selectedProfile
        updateKirOSTeamMenu()
        split.sidebar.showKirOS(team: team, choices: kirosWorkspace?.workspace.teamChoices ?? [],
                                 member: profile?.id, visible: visible, workspaceAvailable: kirosWorkspace != nil,
                                 processes: kirosWorkspace?.profileProcesses ?? [:])
        split.inspector.showKirOS(visible ? team.flatMap { KirOSWorkFolder.url(team: $0.id) } : nil,
                                  team: team, member: profile,
                                  visible: visible)
        if split.main.setWorkspaceTeam(team?.isSolo == true ? nil : team) { onWorkspaceTeamChanged?() }
    }

    func updateKirOSTeamMenu() {
        let visible = split.main.terminalVisible && productView == nil
        kirosWorkspace?.showsTeamMenuInCenter = visible
    }

    func localizeWorkArea() { productTabs?.localize() }

    func closeTerminal(completion: @escaping () -> Void) {
        split.main.discardTerminal()
        guard let kirosWorkspace else { completion(); return }
        kirosWorkspace.closeTerminals(completion: completion)
    }

    required init?(coder: NSCoder) { fatalError() }
    override func loadView() {
        let root = LayoutView(); root.color = Palette.background; view = root
        addChild(split)
        root.addSubview(header)
        root.addSubview(split.view)
        updateKirOSContext()
        root.arrange = { [weak self] rect in
            guard let self else { return }
            self.header.frame = NSRect(x: 0, y: 0, width: rect.width, height: FamilyLayout.headerHeight)
            let top = FamilyLayout.headerHeight
            self.split.view.frame = NSRect(x: 0, y: top, width: rect.width, height: max(0, rect.height - top))
            let collectionHeight = self.productTabs == nil ? 0 : FamilyLayout.tabBarHeight
            self.productTabs?.frame = NSRect(x: 0, y: FamilyLayout.headerHeight,
                                             width: rect.width, height: collectionHeight)
            let productTop = FamilyLayout.headerHeight + collectionHeight
            self.productView?.frame = NSRect(x: 0, y: productTop, width: rect.width,
                                             height: max(0, rect.height - productTop))
            self.split.view.layoutSubtreeIfNeeded()
            self.split.fitColumns(to: rect.width)
        }
    }

    func showTollGate(_ dashboard: NSView?) {
        presentProductView(dashboard, product: dashboard == nil ? nil : .tollgate, tabs: nil)
    }

    func showWorkspace(_ workspace: FamilyWorkArea, content: NSView, preferences: UserDefaults?,
                       select: @escaping (FamilyCollection) -> Void, openOriginal: @escaping () -> Void) {
        _ = dismissTollGate?()
        let tabs = FamilyCollectionBar(workspace: workspace, preferences: preferences,
                                       onSelect: select, onOpenOriginal: openOriginal)
        presentProductView(content, product: workspace, tabs: tabs)
        tabs.activate()
    }

    private func presentProductView(_ dashboard: NSView?, product: FamilyWorkArea?, tabs: FamilyCollectionBar?) {
        if productView !== dashboard {
            productView?.removeFromSuperview()
            productView = dashboard
            if let dashboard {
                view.addSubview(dashboard)
            }
        }
        productTabs?.removeFromSuperview()
        productTabs = tabs
        if let tabs { view.addSubview(tabs) }
        view.needsLayout = true
        split.view.isHidden = dashboard != nil
        let target = split.main.terminalVisible ? "kiros" : "kirabridge"
        header.products.selectProduct(product?.rawValue ?? target)
        updateKirOSContext()
        onWorkAreaChanged?()
    }
}

// MARK: MainSplitController.swift (three columns, KiraBridge content)

final class MainSplitController: NSSplitViewController {
    let sidebar: AgentSidebarViewController
    let main: CenterViewController
    let inspector: InspectorViewController
    let leftShowbox: ShowboxTabsController
    let rightShowbox: ShowboxTabsController
    private let preferences: UserDefaults?
    private var leftCollapsed = false, rightCollapsed = false
    private var lastFit: CGFloat = 0
    private var usingKirOSPanels = false
    private var bridgePanels: (Bool, Bool)?
    var onPanelsChanged: (() -> Void)?

    init(webView: WKWebView, preferences: UserDefaults?) {
        sidebar = AgentSidebarViewController(); main = CenterViewController(webView: webView)
        inspector = InspectorViewController()
        leftShowbox = ShowboxTabsController(side: .links, content: sidebar, regularTitleKey: "family.agents",
                                            preferences: preferences)
        rightShowbox = ShowboxTabsController(side: .rechts, content: inspector, regularTitleKey: "family.details",
                                             preferences: preferences)
        self.preferences = preferences
        leftCollapsed = preferences?.bool(forKey: "family_left_collapsed") ?? false
        rightCollapsed = preferences?.bool(forKey: "family_right_collapsed") ?? false
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidLoad() {
        super.viewDidLoad()
        let s = NSSplitViewItem(sidebarWithViewController: leftShowbox)
        s.minimumThickness = FamilyLayout.sidePanelWidth; s.maximumThickness = FamilyLayout.sidePanelWidth; s.canCollapse = true
        let m = NSSplitViewItem(viewController: main); m.minimumThickness = FamilyLayout.mainMin
        let i = NSSplitViewItem(viewController: rightShowbox)
        i.minimumThickness = FamilyLayout.sidePanelWidth; i.maximumThickness = FamilyLayout.sidePanelWidth; i.canCollapse = true
        addSplitViewItem(s); addSplitViewItem(m); addSplitViewItem(i)
    }
    func localize() {
        sidebar.localize(); main.localize(); inspector.localize()
        leftShowbox.localize(); rightShowbox.localize()
    }

    func useKirOSPanels(_ active: Bool) {
        guard active != usingKirOSPanels else { return }
        if active {
            bridgePanels = (leftCollapsed, rightCollapsed)
            leftCollapsed = preferences?.bool(forKey: "kiros_left_collapsed") ?? false
            rightCollapsed = preferences?.bool(forKey: "kiros_right_collapsed") ?? false
        } else if let bridgePanels {
            (leftCollapsed, rightCollapsed) = bridgePanels
        }
        usingKirOSPanels = active
        for box in [leftShowbox, rightShowbox] { box.setApp(active ? "kiros" : "kirabridge") }
        lastFit = 0
        fitColumns(to: view.bounds.width)
    }

    private func panelAvailability(at width: CGFloat) -> (left: Bool, right: Bool) {
        let room = width - FamilyLayout.mainMin, divider = splitView.dividerThickness
        let left = room >= FamilyLayout.sidePanelWidth + divider
        let occupied = left && !leftCollapsed ? FamilyLayout.sidePanelWidth + divider : 0
        return (left, room - occupied >= FamilyLayout.sidePanelWidth + divider)
    }
    var canToggleSidebar: Bool { panelAvailability(at: view.bounds.width).left }
    var canToggleInspector: Bool { panelAvailability(at: view.bounds.width).right }
    var sidebarVisible: Bool { splitViewItems.count == 3 && !splitViewItems[0].isCollapsed }
    var inspectorVisible: Bool { splitViewItems.count == 3 && !splitViewItems[2].isCollapsed }

    func fitColumns(to width: CGFloat) {
        guard width > 0, width != lastFit, splitViewItems.count == 3 else { return }
        lastFit = width
        let available = panelAvailability(at: width)
        splitViewItems[0].isCollapsed = leftCollapsed || !available.left
        splitViewItems[2].isCollapsed = rightCollapsed || !available.right
        onPanelsChanged?()
    }

    override func splitView(_ splitView: NSSplitView, effectiveRect proposedEffectiveRect: NSRect,
                            forDrawnRect drawnRect: NSRect, ofDividerAt dividerIndex: Int) -> NSRect {
        .zero
    }

    func resetPanelLayout() {
        let prefix = usingKirOSPanels ? "kiros" : "family"
        for key in ["left_collapsed", "right_collapsed", "left_width", "right_width"] {
            preferences?.removeObject(forKey: "\(prefix)_\(key)")
        }
        leftCollapsed = false
        rightCollapsed = false
        lastFit = 0
        fitColumns(to: view.bounds.width)
    }

    func toggleSidebar() {
        guard canToggleSidebar else { return }
        leftCollapsed.toggle()
        preferences?.set(leftCollapsed, forKey: usingKirOSPanels ? "kiros_left_collapsed" : "family_left_collapsed")
        lastFit = 0
        fitColumns(to: view.bounds.width)
    }

    func toggleInspector() {
        guard canToggleInspector else { return }
        rightCollapsed.toggle()
        preferences?.set(rightCollapsed, forKey: usingKirOSPanels ? "kiros_right_collapsed" : "family_right_collapsed")
        lastFit = 0
        fitColumns(to: view.bounds.width)
    }
}
