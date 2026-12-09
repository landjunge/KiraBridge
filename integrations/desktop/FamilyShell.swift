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

// MARK: Theme.swift

enum Palette {
    static func adaptive(_ dark: String, _ light: String) -> NSColor {
        NSColor(name: nil) { appearance in
            hex(appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light)
        }
    }

    static func hex(_ s: String) -> NSColor {
        let v = UInt64(s, radix: 16) ?? 0
        return NSColor(srgbRed: Double((v >> 16) & 255) / 255, green: Double((v >> 8) & 255) / 255,
                       blue: Double(v & 255) / 255, alpha: 1)
    }

    // NetzwerkPunkt Bedienbasis 0.1 roles; native adaptive Light surfaces retained.
    static let background = adaptive("121316", "f5f6f8"), surface = adaptive("1a1c20", "ffffff")
    static let raised = adaptive("25282e", "eceef2")
    static let border = adaptive("353940", "d8dce4"), accent = adaptive("edf0f4", "172539")
    static let muted = adaptive("afb6c1", "5b6370")
    static let decoration = border.withAlphaComponent(0.35)
    static let wordmark = adaptive("ffffff", "17191f")

    // KiraBridge brand frame, the pinned manifest colour of the own icon.
    static let brand = adaptive("fc63ad", "a72669")
    static let kirosBrand = adaptive("4fe08e", "246943")
    static let green = adaptive("7bdaa7", "246943"), amber = adaptive("e4be70", "805f15")
    static let risk = adaptive("f49b9b", "963737")
}

/// The small local DE/EN table that replaces AuthorityCore's Localization.
enum FamilyLocalization {
    static let changed = Notification.Name("KiraBridgeFamilyLocalizationChanged")
    static private(set) var language = "de"
    private static let table: [String: (String, String)] = [
        "app.about": ("Über KiraBridge", "About KiraBridge"),
        "app.quit": ("KiraBridge beenden", "Quit KiraBridge"),
        "kiros.about": ("Über KirOS", "About KirOS"),
        "kiros.quit": ("KirOS beenden", "Quit KirOS"),
        "app.openError": ("KiraBridge konnte nicht geöffnet werden", "KiraBridge could not be opened"),
        "app.loginNotAssigned": ("Die lokale Anmeldung konnte nicht zugeordnet werden.", "The local login could not be verified."),
        "app.retry": ("Erneut versuchen", "Try again"), "app.close": ("Schließen", "Close"),
        "toolbar.sidebar": ("Agenten", "Agents"),
        "toolbar.magnet": ("Magnetmodus", "Magnet mode"),
        "toolbar.magnetOn": ("Magnetmodus aus", "Turn magnet mode off"),
        "toolbar.magnetOff": ("Magnetmodus an", "Turn magnet mode on"),
        "toolbar.magnetUnavailable": ("Magnetmodus nicht verfügbar", "Magnet mode unavailable"),
        "toolbar.magnetEnabled": ("Aktiv", "On"),
        "toolbar.magnetDisabled": ("Aus", "Off"),
        "toolbar.inspector": ("Details", "Details"),
        "family.products": ("Produkte der Familie", "Family products"),
        "family.selected": ("Ausgewählt", "Selected"),
        "family.language": ("Sprache", "Language"),
        "family.appearance": ("Farbschema", "Color scheme"),
        "family.light": ("Hell", "Light"),
        "family.dark": ("Dunkel", "Dark"),
        "family.agents": ("Agenten", "Agents"),
        "family.details": ("Details", "Details"),
        "family.placeholder": ("Weitere Inhalte folgen.", "More content will follow."),
        "family.unknown": ("Status ungeprüft", "Status not checked"),
        "family.version": ("Version [version]", "Version [version]"),
        "family.versionUnknown": ("Version unbekannt", "Version unknown"),
        "family.switching": ("Wechsel wird ausgeführt …", "Switching …"),
        "family.tollgateNotConfigured": ("TollGate ist für diese Ansicht nicht freigegeben.", "TollGate is not configured for this view."),
        "family.tollgateInUse": ("TollGate läuft bereits. Nutze diese Instanz.", "TollGate is already running. Use that instance."),
        "family.tollgateOwnerUnresolved": ("TollGate-Instanz ungeklärt. Erneut versuchen.", "Could not check for a running TollGate instance. Try again."),
        "family.tollgateUnavailable": ("TollGate konnte nicht angezeigt werden. Wähle TollGate erneut.", "TollGate could not be displayed. Select TollGate again."),
        "family.tollgateEnded": ("Die eingebettete TollGate-Sitzung ist beendet.", "The embedded TollGate session ended."),
        "family.focused": ("Fenster fokussiert.", "Window focused."),
        "family.failed": ("Wechsel fehlgeschlagen.", "Switch failed."),
        "family.uncertain": ("Ausgang des Wechsels unklar.", "Switch outcome unknown."),
        "family.missing": ("Der Familienvermittler fehlt.", "The family broker is missing."),
        "family.kirosInstallUnavailable": ("KirOS · Passende aktive Desktop-Installation mit geprüftem Launcher erforderlich", "KirOS · A matching active desktop installation with a verified launcher is required"),
        "family.kirosExecFailed": ("CLI konnte nicht gestartet werden.", "The CLI could not start."),
        "family.kirosChildFailed": ("CLI mit Fehler beendet. Die Ausgabe steht oben.", "The CLI exited with an error. See the output above."),
        "family.kirosEnded": ("CLI-Sitzung beendet.", "CLI session ended."),
        "family.kirosUnavailable": ("KirOS · Terminalansicht nicht verfügbar", "KirOS · Terminal view unavailable"),
        "family.kirosOpen": ("KirOS · Teams und Terminals öffnen", "KirOS · Open teams and terminals"),
        "family.kirosPending": ("KirOS · Sitzungsarbeitsfläche nicht verfügbar", "KirOS · Session workspace unavailable"),
        "family.kirosProfileUnavailable": ("Für diese CLI fehlt ein ausführbares KiraBridge-Profil.", "This CLI has no runnable KiraBridge profile."),
        "family.kirosModelInvalid": ("Die CLI-Modellauswahl ist ungültig.", "The CLI model selection is invalid."),
        "family.kirosWorkUnavailable": ("Der Team-Arbeitsordner ist nicht verfügbar.", "The team work folder is unavailable."),
        "family.kirosTeamUnavailable": ("Das verknüpfte KiraBridge-Team ist nicht verfügbar.", "The linked KiraBridge team is unavailable."),
        "family.kirosMemberSessionExists": ("Für dieses Startprofil gibt es bereits eine KirOS-Sitzung.", "This profile already has a KirOS session."),
        "family.kirosIdentityUnavailable": ("KiraBridge konnte die Sitzungskennung nicht bestätigen.", "KiraBridge could not confirm the session identity."),
        "family.kirosCleanupUnknown": ("Der Abschluss der KiraBridge-Sitzungskennung ist unbestätigt.", "The KiraBridge session identity closure is unconfirmed."),
        "kiros.teamContext": ("Team", "Team"),
        "kiros.teamEdit": ("Team bearbeiten", "Edit team"),
        "kiros.teamLinked": ("KiraBridge-Team", "KiraBridge team"),
        "kiros.teamThread": ("ThreadDesk", "ThreadDesk"),
        "family.notInstalled": ("nicht installiert", "not installed"),
        "status.running": ("KiraBridge läuft", "KiraBridge running"),
        "status.inactive": ("KiraBridge nimmt keine Aufträge an", "KiraBridge is not accepting requests"),
        "status.loading": ("Dienststatus wird geladen …", "Checking service status …"),
        "status.unknown": ("Dienststatus nicht verfügbar", "Service status unavailable"),
        "status.working": ("KiraBridge verarbeitet Aufträge", "KiraBridge is processing work"),
        "status.maintenance": ("Wartung läuft", "Maintenance in progress"),
        "status.failed": ("KiraBridge antwortet nicht", "KiraBridge is not responding"),
        "restart.title": ("KiraBridge-Dienst neu starten", "Restart the KiraBridge service"),
        "restart.question": ("Der Hintergrunddienst wird sofort neu gestartet. Laufende Aufträge können unterbrochen werden.",
                             "The background service restarts immediately. Running tasks may be interrupted."),
        "restart.cancel": ("Abbrechen", "Cancel"),
        "restart.confirm": ("Neustart", "Restart"),
        "toolbar.permissions": ("Rechte", "Permissions"),
        "toolbar.settings": ("Einstellungen", "Settings"),
        "settings.openDataFolder": ("KiraBridge-Datenordner öffnen", "Open KiraBridge data folder"),
        "settings.resolvingDataFolder": ("Datenordner wird ermittelt …", "Finding data folder…"),
        "settings.dataFolderUnavailable": ("Datenordner konnte nicht geöffnet werden.", "Could not open the data folder."),
        "settings.resetPanels": ("Seitenleisten zurücksetzen", "Reset sidebars"),
        "showbox.links": ("Showbox links", "Left showbox"),
        "showbox.rechts": ("Showbox rechts", "Right showbox"),
        "settings.showbox": ("Showbox-Registerkarten", "Showbox tabs"),
        "toolbar.kirosSidebarNarrow": ("Teamleiste braucht ein breiteres Fenster", "Team sidebar needs a wider window"),
        "toolbar.kirosSidebarShow": ("Teamleiste einblenden", "Show team sidebar"),
        "toolbar.kirosSidebarHide": ("Teamleiste ausblenden", "Hide team sidebar"),
        "toolbar.kirosInspectorNarrow": ("Vorschau braucht ein breiteres Fenster", "Preview needs a wider window"),
        "toolbar.kirosInspectorShow": ("Ergebnisvorschau einblenden", "Show result preview"),
        "toolbar.kirosInspectorHide": ("Ergebnisvorschau ausblenden", "Hide result preview"),
        "toolbar.sidebarNarrow": ("Agentenleiste braucht ein breiteres Fenster", "Agents need a wider window"),
        "toolbar.inspectorNarrow": ("Detailleiste braucht ein breiteres Fenster", "Details need a wider window"),
        "toolbar.sidebarShow": ("Agentenleiste einblenden", "Show agents"),
        "toolbar.sidebarHide": ("Agentenleiste ausblenden", "Hide agents"),
        "toolbar.inspectorShow": ("Detailleiste einblenden", "Show details"),
        "toolbar.inspectorHide": ("Detailleiste ausblenden", "Hide details"),
        "workspace.tools": ("Werkzeuge", "Tools"), "workspace.protocol": ("Protokoll", "Activity log"),
        "workspace.overview": ("Arbeitsfläche", "Workspace"), "workspace.terminals": ("Terminals", "Terminals"),
        "workspace.agents": ("Agentensitzungen", "Agent sessions"), "workspace.keyboard": ("Tastatur", "Keyboard"),
        "workspace.doctor": ("Diagnose", "Diagnostics"), "workspace.permissions": ("Rechte", "Permissions"),
        "workspace.settings": ("Einstellungen", "Settings"),
        "center.workspace": ("Arbeitsfläche", "Workspace"), "center.inbox": ("Postfach", "Inbox"),
        "center.status": ("Status", "Status"), "center.refresh": ("Aktualisieren", "Refresh"),
        "center.agents": ("Laufende Agentenprozesse", "Agent processes running"),
        "center.pending": ("Wartende Freigaben", "Pending approvals"), "center.coordinator": ("Koordinator", "Coordinator"),
        "center.openTeam": ("Team öffnen", "Open team"), "center.openCards": ("Agentenkarten öffnen", "Open agent cards"),
        "center.openApprovals": ("Freigaben öffnen", "Open approvals"),
        "center.noCoordinator": ("Nicht zugewiesen", "Unassigned"),
        "center.loading": ("Daten werden geladen …", "Loading data …"),
        "center.stale": ("Letzter Stand. Abruf derzeit nicht möglich.", "Last known data. Refresh unavailable."),
        "center.unavailable": ("Daten nicht verfügbar. Bitte erneut aktualisieren.", "Data unavailable. Try Refresh again."),
        "center.metricUnavailable": ("Nicht verfügbar", "Unavailable"),
        "center.consoleLoading": ("Konsole wird geladen …", "Loading console …"),
        "center.consoleUnavailable": ("Die Konsole konnte nicht geladen werden.", "The console could not be loaded."),
        "center.destinationUnavailable": ("Dieser Bereich konnte nicht geöffnet werden.", "This section could not be opened."),
        "center.retryConsole": ("Konsole neu laden", "Reload console"),
        "inspector.state": ("Prozessstatus", "Process status"), "inspector.model": ("Konfiguriertes Modell", "Configured model"),
        "inspector.kind": ("Typ", "Type"), "inspector.version": ("Version", "Version"),
        "inspector.effort": ("Denkstufe", "Reasoning effort"), "inspector.role": ("Teamrolle", "Team role"),
        "inspector.session": ("Sitzung", "Session"), "inspector.host": ("Rechner", "Host"),
        "inspector.role.coordinator": ("Koordinator", "Coordinator"), "inspector.role.worker": ("Bearbeitung", "Worker"),
        "inspector.role.reviewer": ("Prüfung", "Reviewer"), "inspector.role.observer": ("Beobachtung", "Observer"),
        "inspector.none": ("Keinen Agenten gewählt.", "No agent selected."),
        "kiros.results": ("Arbeitsergebnisse", "Work results"),
        "kiros.folder": ("KirOS-Arbeitsordner: [path]", "KirOS work folder: [path]"),
        "kiros.noFolder": ("Der KirOS-Arbeitsordner ist nicht eingerichtet.", "The KirOS work folder is not set up."),
        "kiros.noResults": ("Noch keine Dateien im KirOS-Arbeitsordner.", "No files in the KirOS work folder yet."),
        "kiros.finder": ("Im Finder zeigen", "Show in Finder"),
        "inspector.terminals": ("Terminals öffnen", "Open terminals"),
        "center.noMessages": ("Keine Nachrichten.", "No messages."),
        "center.noAgents": ("Keine Agenten konfiguriert.", "No agents configured."),
        "state.active": ("Prozess läuft", "Process running"), "state.inactive": ("Kein Prozess erkannt", "No process detected"),
        "state.unconfigured": ("Nicht konfiguriert", "Not configured"), "state.unavailable": ("Nicht verfügbar", "Unavailable"),
        "state.unknown": ("Status nicht verfügbar", "Status unavailable"),
        "state.retired": ("außer Betrieb", "retired"),
    ]

    static func choose(_ code: String) {
        language = code == "en" ? "en" : "de"
        NotificationCenter.default.post(name: changed, object: nil)
    }

    static func text(_ key: String, _ arguments: [String: String] = [:]) -> String {
        guard let pair = table[key] else { return key }
        var value = language == "en" ? pair.1 : pair.0
        for (name, replacement) in arguments { value = value.replacingOccurrences(of: "[" + name + "]", with: replacement) }
        return value
    }
}

func L(_ key: String, _ arguments: [String: String] = [:]) -> String {
    FamilyLocalization.text(key, arguments)
}

func label(_ key: String, size: CGFloat = 12, weight: NSFont.Weight = .regular,
           color: NSColor = .labelColor) -> NSTextField {
    let view = NSTextField(labelWithString: L(key))
    view.font = .systemFont(ofSize: size, weight: weight)
    view.textColor = color
    view.lineBreakMode = .byTruncatingTail
    view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    return view
}

func wrapping(_ text: String, size: CGFloat = 12, color: NSColor = Palette.muted) -> NSTextField {
    let v = NSTextField(wrappingLabelWithString: text)
    v.font = .systemFont(ofSize: size)
    v.textColor = color
    v.lineBreakMode = .byWordWrapping
    return v
}

class SurfaceView: NSView {
    override init(frame: NSRect) { super.init(frame: frame); clipsToBounds = true }
    required init?(coder: NSCoder) { super.init(coder: coder); clipsToBounds = true }
    var color: NSColor = Palette.surface { didSet { needsDisplay = true } }
    var rounded: CGFloat = 0
    override var isFlipped: Bool { true }
    override var wantsDefaultClipping: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        color.setFill()
        NSBezierPath(roundedRect: bounds, xRadius: rounded, yRadius: rounded).fill()
        if rounded > 0 {
            Palette.decoration.setStroke()
            let p = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: rounded, yRadius: rounded)
            p.lineWidth = 1
            p.stroke()
        }
    }
}

// MARK: Controllers.swift (LayoutView)

class LayoutView: SurfaceView {
    var arrange: ((NSRect) -> Void)?
    override func layout() { super.layout(); arrange?(bounds) }
}

// MARK: ProductHeader.swift

enum FamilyHostProduct {
    static let isKirOS = Bundle.main.bundleIdentifier == "de.netzwerkpunkt.kiros"
    static let id = isKirOS ? "kiros" : "kirabridge"
    static let title = isKirOS ? "KirOS" : "KiraBridge"
}

/// UI metadata only. No collector, process or transport state is inferred.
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
    var onFocusProduct: ((String) -> Void)?
    var onOpenKirOS: (() -> Bool)? { didSet { localize() } }
    var nameRowWidth: CGFloat {
        CGFloat(ids.count) * FamilyLayout.productNameWidth + CGFloat(ids.count - 1) * Self.targetSpacing
    }
    var onDetail: ((String) -> Void)?


    /// CIColorControls at zero saturation; not-installed products render gray.
    static func grayscale(_ image: NSImage) -> NSImage? {
        guard let tiff = image.tiffRepresentation, let input = CIImage(data: tiff),
              let filter = CIFilter(name: "CIColorControls", parameters: [
                  kCIInputImageKey: input, kCIInputSaturationKey: 0.0,
              ]), let output = filter.outputImage else { return nil }
        guard let bitmap = CIContext().createCGImage(output, from: output.extent) else { return nil }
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
            let button = ProductIconButton(title: "", target: self, action: #selector(openProduct(_:)))
            button.identifier = NSUserInterfaceItemIdentifier(ids[index])
            button.tag = index; button.isBordered = false; button.focusRingType = .exterior

            if ids[index] == "kiros" {
                button.crop = NSRect(x: 0, y: 0, width: 256, height: 256)
                button.original = productHeaderResourceURL("KirOS", extension: "png").flatMap { NSImage(contentsOf: $0) }
                button.original?.size = NSSize(width: 256, height: 256)
            } else if let asset = assets.first(where: { $0.appId == ids[index] }), asset.viewport.count == 4,
               asset.viewport.allSatisfy({ $0.isFinite && $0 >= 0 }), asset.viewport[2] > 0, asset.viewport[3] > 0,
               let url = productHeaderResourceURL(asset.file, extension: nil) {
                button.crop = NSRect(x: asset.viewport[0], y: asset.viewport[1],
                                     width: asset.viewport[2], height: asset.viewport[3])
                button.original = NSImage(contentsOf: url)
                button.original?.size = NSSize(width: 256, height: 256)
            }
            button.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([button.widthAnchor.constraint(equalToConstant: Self.targetSize),
                                         button.heightAnchor.constraint(equalToConstant: Self.targetSize)])
            addArrangedSubview(button); buttons.append(button)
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
    deinit { if let observer { NotificationCenter.default.removeObserver(observer) } }

    func refreshInstallations() {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let directories = [URL(fileURLWithPath: "/Applications"), home.appendingPathComponent("Applications")]
        for index in buttons.indices {
            guard ids[index] != "kiros" else { continue }
            let installed = index == selfIndex || (FamilyNativePort.bundles[ids[index]].map { expectedID in
                directories.contains {
                    familyProductBundleInstalled($0.appendingPathComponent(Self.names[index] + ".app"),
                                                 expectedID: expectedID)
                }
            } ?? false)
            if buttons[index].isInstalled != installed { buttons[index].isInstalled = installed }
        }
        localize()
    }

    func localize() {
        for index in buttons.indices {
            let installed = buttons[index].isInstalled
            // No collector runs in this app, so an installed product honestly reports "unknown".
            let version = index == selfIndex
                ? Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String : nil
            let text = ids[index] == "kiros" ? L(onOpenKirOS == nil ? "family.kirosPending" : "family.kirosOpen") : installed
                ? Self.names[index] + " · " + L("family.unknown") + " · "
                    + (version.map { L("family.version", ["version": $0]) } ?? L("family.versionUnknown"))
                : Self.names[index] + " · " + L("family.notInstalled")
            buttons[index].toolTip = text
            buttons[index].setAccessibilityLabel(Self.names[index])
            buttons[index].setAccessibilityHelp(text)
            nameButtons[index].toolTip = text
            nameButtons[index].setAccessibilityHelp(text)
        }
        setAccessibilityLabel(L("family.products"))
        nameRow.setAccessibilityLabel(L("family.products"))
    }

    func selectProduct(_ id: String) {
        for (index, button) in buttons.enumerated() {
            let active = ids[index] == id
            button.setAccessibilityValue(active ? L("family.selected") : nil)
            nameButtons[index].selectedBorder = active ? accent(for: id) : nil
            nameButtons[index].setAccessibilityValue(active ? L("family.selected") : nil)
        }
    }

    @objc private func openProduct(_ button: NSButton) {
        guard ids.indices.contains(button.tag) else { return }
        let id = ids[button.tag]
        if button is ProductIconButton, id != activeProductID, let onFocusProduct {
            onFocusProduct(id)
            return
        }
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

final class FamilyWordmark: NSView {
    private let title: NSAttributedString

    override init(frame: NSRect) {
        let font = NSFont.systemFont(ofSize: FamilyLayout.wordmarkSize, weight: .bold)
        let text = NSMutableAttributedString(string: FamilyHostProduct.isKirOS ? "Kir" : "Kira", attributes: [
            .foregroundColor: Palette.wordmark, .font: font])
        text.append(NSAttributedString(string: FamilyHostProduct.isKirOS ? "OS" : "Bridge", attributes: [
            .foregroundColor: FamilyHostProduct.isKirOS ? Palette.kirosBrand : Palette.brand, .font: font]))
        title = text
        super.init(frame: frame)
        setAccessibilityElement(true)
        setAccessibilityRole(.staticText)
        setAccessibilityLabel(title.string)
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }
    override var intrinsicContentSize: NSSize {
        let size = title.size()
        return NSSize(width: ceil(size.width), height: ceil(size.height))
    }

    override func draw(_ dirtyRect: NSRect) { title.draw(at: .zero) }
}

/// The shared product header stays above the live split controllers.
final class FamilyHeaderView: LayoutView {
    let products = ProductHeaderView()
    let wordmark = FamilyWordmark(frame: .zero)
    let detail = NSTextField(labelWithString: "")
    let statusDot = SurfaceView(frame: .zero)
    let restartButton = NSButton()
    private var bridgeStatus: FamilyServiceStatus = .checking
    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.background
        detail.font = .systemFont(ofSize: 11)
        detail.textColor = Palette.muted
        detail.lineBreakMode = .byTruncatingTail
        detail.alignment = .right
        products.onDetail = { [weak self] text in self?.showDetail(text) }
        statusDot.setAccessibilityElement(true)
        statusDot.setAccessibilityRole(.staticText)
        statusDot.wantsLayer = true
        restartButton.image = NSImage(systemSymbolName: "arrow.clockwise", accessibilityDescription: nil)
        restartButton.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 13, weight: .regular)
        restartButton.imagePosition = .imageOnly
        restartButton.contentTintColor = Palette.muted
        restartButton.isBordered = false
        restartButton.target = self
        restartButton.action = #selector(restartService)
        statusDot.isHidden = FamilyHostProduct.isKirOS
        restartButton.isHidden = FamilyHostProduct.isKirOS
        [wordmark, products, products.nameRow, statusDot, restartButton, detail].forEach { addSubview($0) }
        localize()
        arrange = { [weak self] rect in
            guard let self else { return }
            let pad = FamilyLayout.pad
            let midY = rect.midY
            let height = self.wordmark.intrinsicContentSize.height
            let nameWidth = self.wordmark.intrinsicContentSize.width
            let productWidth = self.products.requiredWidth
            self.wordmark.frame = NSRect(x: pad, y: (midY - height / 2).rounded(), width: nameWidth, height: height)
            self.statusDot.frame = NSRect(x: self.wordmark.frame.maxX + pad, y: floor(midY - 2.5), width: 5, height: 5)
            self.restartButton.frame = NSRect(x: self.statusDot.frame.maxX + 3, y: midY - 14, width: 26, height: 28)
            self.products.frame = NSRect(x: max(self.restartButton.frame.maxX + FamilyLayout.headerGap,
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
        restartButton.toolTip = L("restart.title")
        restartButton.setAccessibilityLabel(L("restart.title"))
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
        let key: String, color: NSColor
        switch status {
        case .checking: key = "status.loading"; color = Palette.muted
        case .unknown: key = "status.unknown"; color = Palette.muted
        case .ready: key = "status.running"; color = Palette.green
        case .working: key = "status.working"; color = Palette.green
        case .paused: key = "status.inactive"; color = Palette.amber
        case .maintenance: key = "status.maintenance"; color = Palette.amber
        case .failed: key = "status.failed"; color = Palette.risk
        }
        statusDot.color = color
        statusDot.toolTip = L(key)
        statusDot.setAccessibilityLabel(L(key))
        let pulseKey = "serviceActivity"
        if status != .working || NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            statusDot.layer?.removeAnimation(forKey: pulseKey)
        } else if statusDot.layer?.animation(forKey: pulseKey) == nil {
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1
            pulse.toValue = 0.45
            pulse.duration = 0.85
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            statusDot.layer?.add(pulse, forKey: pulseKey)
        }
    }

    @objc private func restartService() {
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

enum FamilyWorkArea: String, CaseIterable {
    case threaddesk, vault = "4allpass", tollgate, authority = "agent-authority"

    var title: String {
        switch self {
        case .threaddesk: return "ThreadDesk"
        case .vault: return "4AllPass"
        case .tollgate: return "TollGate"
        case .authority: return "Agent Authority"
        }
    }

    var accent: NSColor {
        switch self {
        case .threaddesk: return Palette.adaptive("b49af4", "6948a5")
        case .vault: return Palette.adaptive("62d6d3", "176c69")
        case .tollgate: return Palette.hex("e77745")
        case .authority: return Palette.hex("3b78fc")
        }
    }
}

enum FamilyCollection: String, CaseIterable {
    case k1 = "K1", k2 = "K2", k3 = "K3"
}

final class FamilyCollectionBar: LayoutView {
    private let workspace: FamilyWorkArea
    private let preferences: UserDefaults?
    private let onSelect: (FamilyCollection) -> Void
    private let onOpenOriginal: () -> Void
    private let segments = NSSegmentedControl()
    private let choose = NSPopUpButton(frame: .zero, pullsDown: true)
    private let original = NSButton()
    private let rule = SurfaceView(frame: .zero)
    private(set) var collections: [FamilyCollection]
    private(set) var selected: FamilyCollection
    private var key: String { "family.collections." + workspace.rawValue }

    init(workspace: FamilyWorkArea, preferences: UserDefaults?,
         onSelect: @escaping (FamilyCollection) -> Void, onOpenOriginal: @escaping () -> Void) {
        self.workspace = workspace
        self.preferences = preferences
        self.onSelect = onSelect
        self.onOpenOriginal = onOpenOriginal
        let saved = preferences?.dictionary(forKey: "family.collections." + workspace.rawValue)
        let codes = (saved?["visible"] as? [String]) ?? []
        let visible = FamilyCollection.allCases.filter { codes.contains($0.rawValue) }
        let available = visible.isEmpty ? FamilyCollection.allCases : visible
        collections = available
        let previous = (saved?["active"] as? String).flatMap(FamilyCollection.init(rawValue:))
        selected = previous.flatMap { available.contains($0) ? $0 : nil } ?? available[0]
        super.init(frame: .zero)
        color = Palette.background
        rule.color = Palette.border
        segments.controlSize = .small
        segments.segmentStyle = .rounded
        segments.trackingMode = .selectOne
        segments.selectedSegmentBezelColor = workspace.accent
        segments.target = self
        segments.action = #selector(selectSegment)
        choose.controlSize = .small
        original.controlSize = .small
        original.bezelStyle = .rounded
        original.target = self
        original.action = #selector(openOriginal)
        for view in [segments, choose, original, rule] as [NSView] { addSubview(view) }
        arrange = { [weak self] frame in self?.place(frame) }
        localize()
    }

    required init?(coder: NSCoder) { nil }

    func activate() { onSelect(selected) }

    func localize() {
        segments.setAccessibilityLabel(workspace.title + " · " + workspaceText("Sammlungen", "Collections"))
        if workspace == .threaddesk {
            original.title = workspaceText("ThreadDesk öffnen", "Open ThreadDesk")
            original.setAccessibilityLabel(original.title)
        } else {
            original.title = workspaceText("Original öffnen", "Open original")
            original.setAccessibilityLabel(original.title + " · " + workspace.title)
        }
        render()
    }

    private func place(_ frame: NSRect) {
        let width = CGFloat(collections.count) * 52
        let y = (frame.height - FamilyLayout.fieldHeight) / 2
        segments.frame = NSRect(x: frame.midX - width / 2, y: y, width: width,
                                height: FamilyLayout.fieldHeight)
        choose.frame = NSRect(x: 12, y: y, width: 140, height: FamilyLayout.fieldHeight)
        original.frame = NSRect(x: frame.maxX - 142, y: y, width: 130, height: FamilyLayout.fieldHeight)
        rule.frame = NSRect(x: 0, y: frame.height - 1, width: frame.width, height: 1)
    }

    private func render() {
        segments.segmentCount = collections.count
        for (index, collection) in collections.enumerated() {
            segments.setLabel(collection.rawValue, forSegment: index)
            segments.setWidth(52, forSegment: index)
        }
        segments.selectedSegment = collections.firstIndex(of: selected) ?? 0
        choose.removeAllItems()
        choose.addItem(withTitle: workspaceText("Tabs wählen", "Choose tabs"))
        choose.setAccessibilityLabel(choose.item(at: 0)?.title)
        choose.menu?.autoenablesItems = false
        for (index, collection) in FamilyCollection.allCases.enumerated() {
            let item = NSMenuItem(title: collection.rawValue, action: #selector(toggle(_:)), keyEquivalent: "")
            item.target = self
            item.tag = index
            item.state = collections.contains(collection) ? .on : .off
            item.isEnabled = item.state == .off || collections.count > 1
            choose.menu?.addItem(item)
        }
        needsLayout = true
    }

    @objc private func selectSegment() {
        guard collections.indices.contains(segments.selectedSegment) else { return }
        let next = collections[segments.selectedSegment]
        guard next != selected else { return }
        selected = next
        persist()
        activate()
    }

    @objc private func toggle(_ item: NSMenuItem) {
        guard FamilyCollection.allCases.indices.contains(item.tag) else { return }
        let collection = FamilyCollection.allCases[item.tag]
        if collections.contains(collection) {
            guard collections.count > 1 else { return }
            collections.removeAll { $0 == collection }
        } else {
            collections = FamilyCollection.allCases.filter { $0 == collection || collections.contains($0) }
        }
        let previous = selected
        if !collections.contains(selected) { selected = collections[0] }
        persist()
        render()
        if previous != selected { activate() }
    }

    private func persist() {
        preferences?.set(["visible": collections.map(\.rawValue), "active": selected.rawValue], forKey: key)
    }

    @objc private func openOriginal() { onOpenOriginal() }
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
                                 member: profile?.id, visible: visible, workspaceAvailable: kirosWorkspace != nil)
        split.inspector.showKirOS(visible ? team.flatMap { KirOSWorkFolder.url(team: $0.id) } : nil,
                                  team: team, member: profile,
                                  visible: visible)
        if split.main.setWorkspaceTeam(team) { onWorkspaceTeamChanged?() }
    }

    func updateKirOSTeamMenu() {
        let visible = split.main.terminalVisible && productView == nil
        kirosWorkspace?.showsTeamMenuInCenter = visible && !split.sidebarVisible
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
