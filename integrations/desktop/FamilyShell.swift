// Shared native shell for KiraBridge and KirOS.
import AppKit
import CoreImage
import WebKit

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
    static let names = FamilyProducts.names
    private let ids = FamilyProducts.ids
    private let activeProductID: String
    static let targetSize: CGFloat = 44
    static let targetSpacing: CGFloat = 4
    var requiredWidth: CGFloat {
        CGFloat(ids.count) * Self.targetSize + CGFloat(ids.count - 1) * Self.targetSpacing
    }
    private var selfIndex: Int { ids.firstIndex(of: activeProductID) ?? 0 }
    var onInstallations: ((Set<String>) -> Void)?
    var onOpenThreadDesk: (() -> Void)?
    var onDetail: ((String) -> Void)?

    private var indicators: [FamilyInstallIcon] = []
    let status = FamilyProductStatus()
    var onHostUpdate: ((String?) -> Void)?
    var onSync: ((String, Date) -> Void)?
    private var lastSyncCheck = Date()
    private var syncCheck: Task<Void, Never>?
    private var statusTimer: Timer?
    private var observer: NSObjectProtocol?
    // Top-left source rectangles exclude baked-in borders and compensate for
    // different lettering margins in the pinned 256-unit product artwork.
    private static let artwork: [String: (NSRect, String)] = [
        "kirabridge": (NSRect(x: 40, y: 64, width: 166, height: 147), "fc63ad"),
        "threaddesk": (NSRect(x: 52, y: 60, width: 150, height: 144), "b99cff"),
        "4allpass": (NSRect(x: 42, y: 48, width: 170, height: 159), "6be4f2"),
        "tollgate": (NSRect(x: 51, y: 62, width: 148, height: 144), "e77745"),
        "agent-authority": (NSRect(x: 24, y: 55, width: 199, height: 157), "3b78fc"),
        "kiros": (NSRect(x: 29, y: 73, width: 197, height: 158), "50e18f")
    ]

    // Map the G's source orange (#eea258) to the brand frame (#e77745).
    // Weight the correction by red minus blue so the white T, neutral mesh
    // and antialiased edges keep their original luminance on neutral pixels.
    private static func tollGateArtwork(_ image: NSImage) -> NSImage {
        guard let source = image.cgImage(forProposedRect: nil, context: nil, hints: nil),
              let space = CGColorSpace(name: CGColorSpace.sRGB) else { return image }
        let corrected = CIImage(cgImage: source).applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: 143/150, y: 0, z: 7/150, w: 0),
            "inputGVector": CIVector(x: -43/150, y: 1, z: 43/150, w: 0),
            "inputBVector": CIVector(x: -19/150, y: 0, z: 169/150, w: 0)
        ])
        let context = CIContext(options: [.workingColorSpace: space, .outputColorSpace: space])
        guard let rendered = context.createCGImage(corrected, from: corrected.extent) else { return image }
        return NSImage(cgImage: rendered, size: image.size)
    }

    private static func framedArtwork(_ image: NSImage, id: String) -> NSImage? {
        guard let (crop, color) = artwork[id] else { return nil }
        image.size = NSSize(width: 256, height: 256)
        let source = NSRect(x: crop.minX, y: image.size.height - crop.maxY,
                            width: crop.width, height: crop.height)
        let edge = FamilyInstallIcon.frameWidth
        return NSImage(size: FamilyInstallIcon.artworkSize, flipped: false) { rect in
            Palette.hex(color).setFill()
            rect.fill()
            image.draw(in: rect.insetBy(dx: edge, dy: edge), from: source, operation: .sourceOver, fraction: 1)
            return true
        }
    }

    init(activeProductID: String = FamilyHostProduct.id) {
        self.activeProductID = activeProductID
        super.init(frame: .zero)
        orientation = .horizontal; alignment = .centerY; spacing = Self.targetSpacing
        wantsLayer = true; layer?.backgroundColor = NSColor.clear.cgColor
        edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        let assets = ProductHeaderAssetManifest.load()?.files ?? []
        for index in ids.indices {
            let id = ids[index]
            let file = id == "kiros" ? "KirOS.png" : assets.first { $0.appId == id }?.file
            let indicator = FamilyInstallIcon()
            indicator.checkRelease = { [weak self] in self?.checkRelease(at: index) }
            if id == "threaddesk" {
                indicator.openProduct = { [weak self] in self?.onOpenThreadDesk?() }
            }
            indicator.setAccessibilityRole(.button)
            indicator.imageScaling = .scaleNone
            indicator.setAccessibilityLabel(Self.names[index])
            if let file, let url = productHeaderResourceURL(file, extension: nil),
               let image = NSImage(contentsOf: url) {
                let artwork = id == "tollgate" ? Self.tollGateArtwork(image) : image
                indicator.image = Self.framedArtwork(artwork, id: id)
            }
            indicators.append(indicator)
            indicator.identifier = NSUserInterfaceItemIdentifier(ids[index])
            indicator.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([indicator.widthAnchor.constraint(equalToConstant: Self.targetSize),
                                         indicator.heightAnchor.constraint(equalToConstant: Self.targetSize)])
            addArrangedSubview(indicator)
        }
        status.onChange = { [weak self] in self?.renderIndicators() }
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
        let installed = status.installedIDs
        syncCheck = Task { @MainActor [weak self] in
            let completed = await Task.detached(priority: .utility) {
                FamilySyncActivity.completed(home: FileManager.default.homeDirectoryForCurrentUser,
                                             since: start, until: now, installed: installed)
            }.value
            guard !Task.isCancelled, let self else { return }
            self.syncCheck = nil
            guard self.window?.isVisible == true else { return }
            for (id, date) in completed.sorted(by: { $0.key < $1.key }) { self.showSync(for: id, at: date) }
        }
    }

    func showSync(for id: String, at date: Date = Date()) {
        guard status.installedIDs.contains(id), let index = ids.firstIndex(of: id),
              indicators.indices.contains(index) else { return }
        onSync?(Self.names[index], date)
        indicators[index].pulseSync(reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
    }

    private func checkRelease(at index: Int) {
        guard !status.checkingRelease, let installer = status.installer(at: index) else { return }
        let name = Self.names[index]
        let id = ids[index]
        status.beginCheck(id)
        onDetail?(name + " · " + L("family.checkRelease"))
        Task { @MainActor in
            defer {
                status.endCheck()
                refreshInstallations()
                onDetail?("")
            }
            do {
                let package = try await status.releaseLookup(installer)
                status.record(package, for: id)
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
                status.record(nil, for: id)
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
            let installed = status.installedIDs.contains(ids[index])
            let update = status.update(at: index)
            if index == selfIndex {
                onHostUpdate?(update.map { L("family.updateAvailable") + " " + $0 })
            }
            indicator.show(update != nil ? .update : (installed ? .installed : .missing),
                           reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
            let description = update.map { L("family.updateAvailable") + " " + $0 + " · " + L("family.doubleClickUpdate") }
                ?? (L(installed ? "family.installed" : "family.notInstalled") + " · " + L("family.doubleClickInstall"))
            let action = indicator.openProduct == nil ? "" : L("family.openThreadDesk") + " · "
            let text = Self.names[index] + " · " + action + description
            if indicator.toolTip != text {
                indicator.toolTip = text
                indicator.setAccessibilityHelp(text)
            }
        }
    }

    deinit {
        statusTimer?.invalidate()
        syncCheck?.cancel()
        if let observer { NotificationCenter.default.removeObserver(observer) }
    }

    func refreshInstallations(applications: URL = URL(fileURLWithPath: "/Applications")) {
        status.refresh(applications: applications)
        localize()
        if window != nil { status.checkForUpdates() }
    }

    func localize() {
        renderIndicators()
        onInstallations?(status.installedIDs)
        setAccessibilityLabel(L("family.products"))
    }
}

// Consume the pinned shared manifest, rather than maintaining a second set of crop rectangles.
struct ProductHeaderAssetManifest: Decodable {
    struct Asset: Decodable {
        let appId: String
        let file: String
        let sha256: String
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

struct FamilyLinkSnapshot: Decodable {
    struct Endpoint: Decodable {
        let state: String
        let version: String?
        var status: FamilyServiceStatus {
            switch state {
            case "online": return .ready
            case "agent_working": return .agentWorking
            case "offline": return .failed
            default: return .unknown
            }
        }
    }
    let local: Endpoint
    let server: Endpoint
}

/// The shared product header stays above the live split controllers.
final class FamilyHeaderView: LayoutView {
    let products = ProductHeaderView()
    let navigation = FamilyProductNavigation()
    let identity: FamilyHeaderIdentity
    let detail = FamilyHeaderNotice(headerMessage: "")
    private var link: FamilyLinkSnapshot?
    private var linkTimer: Timer?
    private var readingLink = false
    private var bridgeStatus: FamilyServiceStatus = .checking
    override init(frame: NSRect) {
        let font = NSFont.systemFont(ofSize: FamilyLayout.wordmarkSize, weight: .bold)
        let text = NSMutableAttributedString(string: FamilyHostProduct.isKirOS ? "Kir" : "Kira", attributes: [
            .foregroundColor: Palette.wordmark, .font: font])
        let suffixStart = text.length
        text.append(NSAttributedString(string: FamilyHostProduct.isKirOS ? "OS" : "Bridge", attributes: [
            .foregroundColor: FamilyHostProduct.isKirOS ? Palette.kirosBrand : Palette.brand, .font: font]))
        var underlay: NSAttributedString?
        if !FamilyHostProduct.isKirOS {
            // Paint the stroke behind the fill to hide overlapping font contours.
            let outline = NSMutableAttributedString(attributedString: text)
            outline.addAttribute(.foregroundColor, value: NSColor.clear, range: NSRange(location: 0, length: suffixStart))
            outline.addAttributes([.strokeColor: NSColor.white, .strokeWidth: 5.0],
                                  range: NSRange(location: suffixStart, length: text.length - suffixStart))
            underlay = outline
        }
        identity = FamilyHeaderIdentity(title: text, outline: underlay, version: FamilyHostProduct.version,
                                        secondaryColor: Palette.muted, showsStatus: true)
        super.init(frame: frame)
        color = Palette.surface
        if !FamilyHostProduct.isKirOS {
            identity.service.onRestart = { [weak self] in self?.restartService() }
        }
        products.onOpenThreadDesk = { [weak self] in self?.navigation.onOpen?("threaddesk") }
        products.onInstallations = { [weak self] in self?.navigation.updateInstallations($0) }
        navigation.onDetail = { [weak self] in self?.showDetail($0) }
        products.onHostUpdate = { [weak self] hint in self?.identity.versionLabel.setUpdateHint(hint) }
        products.onDetail = { [weak self] text in self?.showDetail(text) }
        [identity, products, navigation, detail].forEach { addSubview($0) }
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
                                       self.navigation.requiredWidth))
            self.navigation.frame = NSRect(x: (rect.width - namesWidth) / 2,
                                                  y: self.products.frame.maxY + FamilyLayout.headerGap,
                                                  width: namesWidth, height: FamilyLayout.fieldHeight)
            let detailStart = self.products.frame.maxX + FamilyLayout.headerGap
            self.detail.frame = NSRect(x: detailStart, y: midY - 8, width: max(0, rect.width - detailStart - pad), height: 16)
        }
    }

    required init?(coder: NSCoder) { fatalError() }

    func localize() {
        products.localize()
        navigation.localize()
        identity.service.macLabel.stringValue = workspaceText("Lokal", "Local")
        identity.service.setRestartTitle(L("restart.title"))
        setBridgeStatus(bridgeStatus)
    }

    func showDetail(_ text: String) {
        detail.present(text)
    }

    deinit { linkTimer?.invalidate() }

    func startLinkPolling(read: @escaping (@escaping (FamilyLinkSnapshot?) -> Void) -> Void) {
        guard linkTimer == nil else { return }
        let timer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            guard let self, !self.readingLink else { return }
            self.readingLink = true
            read { [weak self] result in
                self?.readingLink = false
                self?.setLink(result)
            }
        }
        timer.tolerance = 1
        linkTimer = timer
        timer.fire()
    }

    func setLink(_ result: FamilyLinkSnapshot?) {
        link = result
        setBridgeStatus(bridgeStatus == .checking ? .unknown : bridgeStatus)
    }

    func setBridgeStatus(_ status: FamilyServiceStatus) {
        bridgeStatus = status
        // The live local console has richer activity, pause and maintenance states.
        let local = (status == .checking || status == .unknown) ? link?.local.status ?? status : status
        func description(_ key: String, _ state: FamilyServiceStatus, _ version: String?) -> String {
            var text = L(key) + " · " + L(state.presentation.0)
            if let version, !version.isEmpty { text += " · " + version }
            return text
        }
        identity.service.setStatus(label: description("status.local", local, link?.local.version),
                                   color: local.presentation.1,
                                   pulsePeriod: local == .ready ? 3.2 : (local == .working ? 1.7 : nil),
                                   agentWorking: local == .agentWorking)
        let server = link?.server.status ?? .unknown
        identity.service.setServerStatus(label: description("status.server", server, link?.server.version),
                                         color: server.presentation.1, pulsePeriod: server == .ready ? 3.2 : nil,
                                         agentWorking: server == .agentWorking)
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
    let actionBar = FamilyActionBar()
    let statusBar = FamilyStatusBar(frame: .zero)
    private var embeddedProduct: FamilyWorkArea?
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
        split.main.onStatusChanged = { [weak self] in self?.updateStatusBar() }
        header.products.onSync = { [weak self] product, date in
            self?.statusBar.recordSync(product: product, at: date)
        }
        if let kirosWorkspace {
            kirosWorkspace.usesWindowActionBar = true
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
            header.navigation.onOpenKirOS = { [weak self] in self?.selectModule(1) ?? false }
        }
        header.navigation.onOpen = { [weak self] product in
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
        header.navigation.selectProduct(visible ? "kiros" : "kirabridge")
        header.showDetail("")
        updateKirOSContext()
        return true
    }

    func updateKirOSContext() {
        let visible = split.main.terminalVisible && productView == nil
        let team = kirosWorkspace?.selectedTeam
        let profile = kirosWorkspace?.selectedProfile
        updateStatusBar()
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
        guard isViewLoaded else { return }
        actionBar.isHidden = productView != nil
        if visible, let kirosWorkspace {
            actionBar.show(kirosWorkspace.launchTools)
        } else if productView == nil {
            actionBar.show(split.main.windowActions)
        }
    }

    private func updateStatusBar() {
        if let embeddedProduct {
            statusBar.display(context: embeddedProduct.title, activity: "")
        } else if split.main.terminalVisible, let workspace = kirosWorkspace {
            let team = workspace.isSolo ? workspaceText("Einzelmodus", "Single-user mode") : workspace.selectedTeam?.name
            let profile = workspace.selectedProfile
            let processes = profile.flatMap { workspace.profileProcesses[$0.id] } ?? []
            let summary = KirOSProfileProcess.summary(processes)
            statusBar.display(context: "KirOS · " + (team ?? ""),
                              activity: profile.map { $0.displayName + " · " + summary } ?? summary)
        } else {
            let local = workspaceText("Lokal", "Local") + " · 127.0.0.1:8766"
            switch split.main.consoleState {
            case .loading:
                statusBar.display(context: local, activity: L("center.consoleLoading"))
            case .unavailable, .destinationUnavailable:
                let key = split.main.consoleState == .unavailable ? "center.consoleUnavailable" : "center.destinationUnavailable"
                statusBar.display(context: local, activity: L(key), color: Palette.risk)
            case .ready:
                let (key, color) = split.main.serviceState.presentation
                statusBar.display(context: local, activity: L(key), color: color)
            }
        }
    }

    func localizeWorkArea() {
        productTabs?.localize()
        statusBar.localize()
        updateStatusBar()
    }

    func closeTerminal(completion: @escaping () -> Void) {
        split.main.discardTerminal()
        guard let kirosWorkspace else { completion(); return }
        kirosWorkspace.closeTerminals(completion: completion)
    }

    required init?(coder: NSCoder) { fatalError() }
    override func loadView() {
        let root = LayoutView(); root.color = Palette.surface; view = root
        addChild(split)
        root.addSubview(header)
        root.addSubview(actionBar)
        root.addSubview(statusBar)
        root.addSubview(split.view)
        updateKirOSContext()
        root.arrange = { [weak self] rect in
            guard let self else { return }
            self.header.frame = NSRect(x: 0, y: 0, width: rect.width, height: FamilyLayout.headerHeight)
            let row = NSRect(x: 0, y: FamilyLayout.headerHeight, width: rect.width,
                             height: FamilyLayout.tabBarHeight)
            self.actionBar.frame = row
            self.productTabs?.frame = row
            let top = self.actionBar.isHidden && self.productTabs == nil ? row.minY : row.maxY
            let bottom = max(top, rect.height - FamilyStatusBar.height)
            self.statusBar.frame = NSRect(x: 0, y: bottom, width: rect.width, height: FamilyStatusBar.height)
            let area = NSRect(x: 0, y: top, width: rect.width, height: bottom - top)
            self.split.view.frame = area
            self.productView?.frame = area
            self.split.view.layoutSubtreeIfNeeded()
            self.split.fitColumns(to: rect.width)
        }
    }

    func showTollGate(_ dashboard: NSView?) {
        presentProductView(dashboard, product: dashboard == nil ? nil : .tollgate, tabs: nil)
    }

    func showWorkspace(_ workspace: FamilyWorkArea, content: NSView, preferences: UserDefaults?,
                       select: @escaping (FamilyCollection) -> Void, openOriginal: @escaping () -> Void) {
        // Old collection preferences stay untouched. A legacy presentation request
        // must never rebuild the retired ThreadDesk view or select its saved tab.
        if workspace == .threaddesk {
            onOpenStandalone?(workspace.rawValue)
            return
        }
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
        embeddedProduct = product
        productTabs?.removeFromSuperview()
        productTabs = tabs
        if let tabs { view.addSubview(tabs) }
        view.needsLayout = true
        split.view.isHidden = dashboard != nil
        let target = split.main.terminalVisible ? "kiros" : "kirabridge"
        header.navigation.selectProduct(product?.rawValue ?? target)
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
                                            preferences: preferences, app: FamilyHostProduct.id)
        rightShowbox = ShowboxTabsController(side: .rechts, content: inspector, regularTitleKey: "family.details",
                                             preferences: preferences, app: FamilyHostProduct.id)
        self.preferences = preferences
        leftCollapsed = preferences?.bool(forKey: "family_left_collapsed") ?? false
        rightCollapsed = preferences?.bool(forKey: "family_right_collapsed") ?? false
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidLoad() {
        super.viewDidLoad()
        // The sidebar initializer applies macOS vibrancy to just one tab bar.
        let s = NSSplitViewItem(viewController: leftShowbox)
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
