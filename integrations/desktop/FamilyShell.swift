// The KiraBridge desktop shell, reused from the Agent Authority native app
// (native/macos/Sources/AgentAuthorityMac): Theme.swift (Palette, SurfaceView),
// Controllers.swift (LayoutView, MainSplitController), FamilyHeader.swift
// (FamilyHeaderView, FamilyContentController) and ProductHeader.swift
// (ProductHeaderView, ProductIconButton, ProductHeaderAssetManifest).
// Names, measurements and colours are kept; only AuthorityCore dependencies are
// replaced: AppState/Proof/Warning are absent, Localization becomes the small DE/EN
// table below and FamilySwitchClient.productIDs becomes the fixed catalog list.
// Block 2 adds KiraBridge-specific header state on top of the reused renderer:
// installed products are coloured, missing ones grayed out, the active product keeps
// a brand glow, and a polled bridge-status dot with a confirmed restart.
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
    static let brand = hex("fc63ad")
    static let kirosBrand = adaptive("4fe08e", "246943")
    static let green = adaptive("7bdaa7", "246943"), amber = adaptive("e4be70", "805f15")
    static let risk = adaptive("f49b9b", "963737")
}

/// The small local DE/EN table that replaces AuthorityCore's Localization.
enum FamilyLocalization {
    static let changed = Notification.Name("KiraBridgeFamilyLocalizationChanged")
    static private(set) var language = "de"
    private static let table: [String: (String, String)] = [
        "app.tagline": ("Deine Agenten. Ein Überblick.", "Your agents. One overview."),
        "app.about": ("Über KiraBridge", "About KiraBridge"),
        "app.quit": ("KiraBridge beenden", "Quit KiraBridge"),
        "app.openError": ("KiraBridge konnte nicht geöffnet werden", "KiraBridge could not be opened"),
        "app.loginNotAssigned": ("Die lokale Anmeldung konnte nicht zugeordnet werden.", "The local login could not be verified."),
        "app.retry": ("Erneut versuchen", "Try again"), "app.close": ("Schließen", "Close"),
        "toolbar.sidebar": ("Prozesse", "Processes"),
        "toolbar.inspector": ("Details", "Details"),
        "showbox.left": ("Showbox links", "Left showbox"),
        "showbox.right": ("Showbox rechts", "Right showbox"),
        "showbox.connecting": ("Showbox wartet auf die lokale Konsole.", "Showbox is waiting for the local console."),
        "showbox.kirosTeams": ("KirOS-Teams", "KirOS teams"),
        "family.products": ("Produkte der Familie", "Family products"),
        "family.language": ("Sprache", "Language"),
        "family.appearance": ("Farbschema", "Color scheme"),
        "family.light": ("Hell", "Light"),
        "family.dark": ("Dunkel", "Dark"),
        "family.processes": ("Prozesse", "Processes"),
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
        "header.restart": ("Neustart", "Restart"),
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
        "toolbar.kirosSidebarNarrow": ("Teamleiste braucht ein breiteres Fenster", "Team sidebar needs a wider window"),
        "toolbar.kirosSidebarShow": ("Teamleiste einblenden", "Show team sidebar"),
        "toolbar.kirosSidebarHide": ("Teamleiste ausblenden", "Hide team sidebar"),
        "toolbar.kirosInspectorNarrow": ("Vorschau braucht ein breiteres Fenster", "Preview needs a wider window"),
        "toolbar.kirosInspectorShow": ("Ergebnisvorschau einblenden", "Show result preview"),
        "toolbar.kirosInspectorHide": ("Ergebnisvorschau ausblenden", "Hide result preview"),
        "toolbar.sidebarNarrow": ("Prozessleiste braucht ein breiteres Fenster", "Processes need a wider window"),
        "toolbar.inspectorNarrow": ("Detailleiste braucht ein breiteres Fenster", "Details need a wider window"),
        "toolbar.sidebarShow": ("Prozessleiste einblenden", "Show processes"),
        "toolbar.sidebarHide": ("Prozessleiste ausblenden", "Hide processes"),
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
        "tabs.label": ("Bereich", "Area"),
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

/// UI metadata only. No collector, process or transport state is inferred.
final class ProductHeaderView: NSStackView {
    private let names = ["KiraBridge", "ThreadDesk", "4AllPass", "TollGate", "Agent Authority", "KirOS"]
    private let ids = ["kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros"]
    static let targetSize: CGFloat = 44
    static let targetSpacing: CGFloat = 4
    var requiredWidth: CGFloat {
        CGFloat(ids.count) * Self.targetSize + CGFloat(ids.count - 1) * Self.targetSpacing
    }
    /// The KiraBridge desktop app is the first catalog entry.
    private let selfIndex = 0
    var onOpen: ((String) -> Void)?
    var onOpenKirOS: (() -> Bool)? { didSet { localize() } }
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
    private var observer: NSObjectProtocol?
    init() {
        super.init(frame: .zero)
        orientation = .horizontal; alignment = .centerY; spacing = Self.targetSpacing
        wantsLayer = true; layer?.backgroundColor = NSColor.clear.cgColor
        edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        let assets = ProductHeaderAssetManifest.load()?.files ?? []
        for index in ids.indices {
            let button = ProductIconButton(title: "", target: self, action: #selector(openProduct(_:)))
            button.identifier = NSUserInterfaceItemIdentifier(ids[index])
            button.onFocus = { [weak self] text in self?.onDetail?(text) }
            button.tag = index; button.isBordered = false; button.focusRingType = .exterior
            button.isActive = index == selfIndex
            if let workspace = FamilyWorkArea(rawValue: ids[index]) { button.activeAccent = workspace.accent }
            if ids[index] == "kiros" {
                button.pendingAccent = Palette.kirosBrand
                button.activeAccent = Palette.kirosBrand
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
        }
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
                    familyProductBundleInstalled($0.appendingPathComponent(names[index] + ".app"),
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
                ? names[index] + " · " + L("family.unknown") + " · "
                    + (version.map { L("family.version", ["version": $0]) } ?? L("family.versionUnknown"))
                : names[index] + " · " + L("family.notInstalled")
            buttons[index].toolTip = text
            buttons[index].setAccessibilityLabel(text)
            buttons[index].needsDisplay = true
        }
        setAccessibilityLabel(L("family.products"))
    }

    func selectProduct(_ id: String) {
        for (index, button) in buttons.enumerated() {
            button.isActive = ids[index] == id
        }
    }

    @objc private func openProduct(_ button: NSButton) {
        guard ids.indices.contains(button.tag) else { return }
        let id = ids[button.tag]
        if id == "kiros" {
            if onOpenKirOS?() != true { onDetail?(L("family.kirosPending")) }
        } else {
            onOpen?(id)
        }
    }
}

private final class ProductIconButton: NSButton {
    var onFocus: ((String) -> Void)?
    var pendingAccent: NSColor?
    var activeAccent = Palette.brand
    var original: NSImage?
    var crop = NSRect.zero
    var isInstalled = true { didSet { gray = nil; needsDisplay = true } }
    var isActive = false { didSet { needsDisplay = true } }
    private var gray: NSImage?
    override var acceptsFirstResponder: Bool { true }
    override func becomeFirstResponder() -> Bool {
        let accepted = super.becomeFirstResponder()
        if accepted { onFocus?(toolTip ?? ""); needsDisplay = true }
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
        NSColor.clear.setStroke()
        let border = NSBezierPath(rect: frame.insetBy(dx: 0.5, dy: 0.5))
        if isActive {
            // Active product: subtle brand-coloured outline, glow kept at a quarter intensity.
            NSGraphicsContext.saveGraphicsState()
            let shadow = NSShadow()
            shadow.shadowColor = activeAccent.withAlphaComponent(0.25)
            shadow.shadowBlurRadius = 6
            shadow.set()
            activeAccent.withAlphaComponent(0.9).setStroke()
            border.lineWidth = 1.5
            border.stroke()
            NSGraphicsContext.restoreGraphicsState()
        } else if let pendingAccent {
            pendingAccent.setStroke()
            border.setLineDash([1, 2], count: 2, phase: 0)
            border.stroke()
        } else if isInstalled {
            Palette.border.setStroke()
            border.stroke()
        } else {
            Palette.muted.setStroke()
            border.setLineDash([1, 2], count: 2, phase: 0)
            border.stroke()
        }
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
    let wordmark = NSTextField(labelWithString: "")
    let detail = NSTextField(labelWithString: "")
    private let teamContext = NSTextField(labelWithString: "")
    /// Service state sits beside the product icons.
    let statusDot = SurfaceView(frame: .zero)
    let statusText = NSTextField(labelWithString: "")
    let restartButton = compactButton(L("header.restart"), target: nil, action: #selector(restartService))
    private var bridgeStatus: ConsoleRead<Bool> = .loading
    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.background
        let name = NSMutableAttributedString(string: "Kira", attributes: [
            .foregroundColor: Palette.wordmark, .font: NSFont.systemFont(ofSize: 21, weight: .bold)])
        name.append(NSAttributedString(string: "Bridge", attributes: [
            .foregroundColor: Palette.brand, .font: NSFont.systemFont(ofSize: 21, weight: .bold)]))
        wordmark.attributedStringValue = name; wordmark.setAccessibilityLabel("KiraBridge")
        detail.font = .systemFont(ofSize: 11); detail.textColor = Palette.muted
        detail.lineBreakMode = .byTruncatingTail; detail.alignment = .center
        teamContext.font = .systemFont(ofSize: 11, weight: .medium)
        teamContext.textColor = Palette.accent
        teamContext.lineBreakMode = .byTruncatingTail
        teamContext.isHidden = true
        products.onDetail = { [weak self] text in self?.showDetail(text) }
        statusDot.rounded = 4.5
        statusText.font = .systemFont(ofSize: 11); statusText.textColor = Palette.muted
        statusText.cell?.usesSingleLineMode = true
        statusText.alignment = .left
        statusText.lineBreakMode = .byTruncatingTail
        statusText.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        restartButton.target = self; restartButton.action = #selector(restartService)
        restartButton.toolTip = L("restart.title")
        [wordmark, products, statusDot, statusText, restartButton, teamContext, detail].forEach { addSubview($0) }
        localize()
        arrange = { [weak self] rect in
            guard let self else { return }
            let limit = rect.width - 16
            let restartWidth: CGFloat = 74
            let productWidth = self.products.requiredWidth
            let centeredX = (rect.width - productWidth) / 2
            let productX = max(16, min(centeredX, limit - restartWidth - 8 - productWidth))
            self.wordmark.frame = NSRect(x: 16, y: 8, width: max(0, productX - 24), height: 30)
            self.products.frame = NSRect(x: productX, y: 0, width: productWidth,
                                         height: ProductHeaderView.targetSize)
            self.restartButton.frame = NSRect(x: limit - restartWidth, y: 8, width: restartWidth, height: FamilyLayout.buttonHeight)
            let textX = self.products.frame.maxX + 29
            if limit - restartWidth - 10 - textX < 200 {
                let font = self.statusText.font ?? .systemFont(ofSize: 11)
                let measure = NSAttributedString(string: self.statusText.stringValue, attributes: [.font: font])
                let slot = NSRect(x: 0, y: 0, width: 258, height: 16)
                let titleWidth = self.statusText.cell?.titleRect(forBounds: slot).width ?? slot.width
                let cellPadding = max(0, slot.width - titleWidth)
                // NSTextField can truncate at its reported intrinsic width during drawing.
                let messageWidth = min(slot.width, ceil(measure.size().width + cellPadding + font.pointSize / 2))
                let messageX = limit - messageWidth
                self.statusDot.frame = NSRect(x: messageX - 15, y: 48, width: 9, height: 9)
                self.statusText.frame = NSRect(x: messageX, y: 45, width: messageWidth, height: 16)
            } else {
                self.statusDot.frame = NSRect(x: self.products.frame.maxX + 14, y: 17, width: 9, height: 9)
                self.statusText.frame = NSRect(x: textX, y: 13,
                                               width: max(0, limit - restartWidth - 10 - textX), height: 16)
            }
            let detailEnd = self.statusDot.frame.minY > 40 ? self.statusDot.frame.minX - 10 : rect.width - 16
            let teamWidth = self.teamContext.isHidden ? 0 : min(200, max(0, (detailEnd - 16) / 3))
            self.teamContext.frame = NSRect(x: 16, y: 45, width: teamWidth, height: 16)
            let detailX = teamWidth == 0 ? 16 : self.teamContext.frame.maxX + 8
            self.detail.frame = NSRect(x: detailX, y: 45, width: max(0, detailEnd - detailX), height: 16)
        }
    }

    required init?(coder: NSCoder) { fatalError() }
    func localize() {
        products.localize()
        restartButton.title = L("header.restart")
        restartButton.toolTip = L("restart.title")
        setBridgeStatus(bridgeStatus)
        showDetail(L("app.tagline"))
    }
    func showDetail(_ text: String) { detail.stringValue = text; detail.toolTip = text }
    func showTeamContext(_ name: String?) {
        let text = name.map { L("kiros.teamContext") + " · " + $0 } ?? ""
        guard text != teamContext.stringValue else { return }
        teamContext.stringValue = text
        teamContext.toolTip = text
        teamContext.isHidden = name == nil
        needsLayout = true
    }
    func setBridgeStatus(_ status: ConsoleRead<Bool>) {
        bridgeStatus = status
        let key: String, color: NSColor
        switch status {
        case .loading: key = "status.loading"; color = Palette.muted
        case .unavailable: key = "status.unknown"; color = Palette.muted
        case .available(true): key = "status.running"; color = Palette.green
        case .available(false): key = "status.inactive"; color = Palette.amber
        }
        statusDot.color = color
        let message = L(key)
        if statusText.stringValue != message {
            statusText.stringValue = message
            statusText.toolTip = message
            needsLayout = true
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
    private let leftShowbox = NSButton()
    private let rightShowbox = NSButton()
    private var folderStatusKey: String?
    private var theme: String
    var onLanguage: ((String) -> Void)?
    var onTheme: ((String) -> Void)?
    var onOpenDataFolder: ((@escaping (Bool) -> Void) -> Void)?
    var onResetPanels: (() -> Void)?
    var showboxes: (left: Bool, right: Bool)?
    var onShowboxes: ((Bool, Bool) -> Void)?

    init(theme: String) {
        self.theme = theme
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    override func loadView() {
        let height: CGFloat = (onResetPanels == nil ? 156 : 192) + (showboxes == nil ? 0 : 42)
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 340, height: height))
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
        var actions = [heading, fields, folderAction] as [NSView]
        if onResetPanels != nil { actions.append(resetPanels) }
        if let showboxes {
            for (control, enabled) in [(leftShowbox, showboxes.left), (rightShowbox, showboxes.right)] {
                control.setButtonType(.switch)
                control.state = enabled ? .on : .off
                control.target = self
                control.action = #selector(selectShowboxes)
            }
            let showboxOptions = NSStackView(views: [leftShowbox, rightShowbox])
            showboxOptions.spacing = 12
            actions.append(showboxOptions)
        }
        let stack = NSStackView(views: actions)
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
        leftShowbox.title = L("showbox.left")
        rightShowbox.title = L("showbox.right")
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

    @objc private func selectShowboxes() {
        onShowboxes?(leftShowbox.state == .on, rightShowbox.state == .on)
    }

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
    /// The two workspaces share one Family header and split.
    let moduleTabs = NSSegmentedControl(labels: ["KiraBridge", "KirOS"], trackingMode: .selectOne,
                                        target: nil, action: nil)
    private let tabBar = LayoutView()
    private let tabRule = SurfaceView(frame: .zero)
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
                    self.header.showDetail(L("app.tagline"))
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
        moduleTabs.selectedSegment = visible ? 1 : 0
        moduleTabs.selectedSegmentBezelColor = visible ? Palette.kirosBrand : nil
        split.useKirOSPanels(visible)
        header.products.selectProduct(visible ? "kiros" : "kirabridge")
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
        let usesHeader = !visible && (productView != nil || !split.sidebarVisible)
        header.showTeamContext(usesHeader ? kirosWorkspace?.selectedTeam?.name : nil)
    }

    func localizeWorkArea() { productTabs?.localize() }

    @objc private func moduleChanged() { selectModule(moduleTabs.selectedSegment) }

    func closeTerminal(completion: @escaping () -> Void) {
        split.main.discardTerminal()
        guard let kirosWorkspace else { completion(); return }
        kirosWorkspace.closeTerminals(completion: completion)
    }

    required init?(coder: NSCoder) { fatalError() }
    override func loadView() {
        let root = LayoutView(); root.color = Palette.background; view = root
        tabBar.color = Palette.background
        tabRule.color = Palette.border
        moduleTabs.controlSize = .small
        moduleTabs.segmentStyle = .rounded
        moduleTabs.selectedSegment = 0
        moduleTabs.target = self
        moduleTabs.action = #selector(moduleChanged)
        moduleTabs.setAccessibilityLabel(L("tabs.label"))
        if kirosWorkspace == nil {
            moduleTabs.setEnabled(false, forSegment: 1)
            moduleTabs.setToolTip(L("family.kirosInstallUnavailable"), forSegment: 1)
        }
        tabBar.addSubview(moduleTabs); tabBar.addSubview(tabRule)
        tabBar.arrange = { [weak self] r in
            guard let self else { return }
            let width = min(220, r.width)
            self.moduleTabs.frame = NSRect(x: r.midX - width / 2, y: (r.height - FamilyLayout.fieldHeight) / 2,
                                           width: width, height: FamilyLayout.fieldHeight)
            self.tabRule.frame = NSRect(x: 0, y: r.height - 1, width: r.width, height: 1)
        }
        addChild(split); root.addSubview(header); root.addSubview(tabBar); root.addSubview(split.view)
        updateKirOSContext()
        root.arrange = { [weak self] rect in
            guard let self else { return }
            self.header.frame = NSRect(x: 0, y: 0, width: rect.width, height: FamilyLayout.headerHeight)
            let tabs = self.tabBar.isHidden ? 0 : FamilyLayout.tabBarHeight
            self.tabBar.frame = NSRect(x: 0, y: FamilyLayout.headerHeight, width: rect.width, height: tabs)
            let top = FamilyLayout.headerHeight + tabs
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
        // The module switcher belongs to the two built-in workspaces.
        tabBar.isHidden = dashboard != nil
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
    private let leftShowbox: FamilyShowboxSideController?
    private let rightShowbox: FamilyShowboxSideController?
    private let preferences: UserDefaults?
    private var leftCollapsed = false, rightCollapsed = false
    private var leftWidth: CGFloat, rightWidth: CGFloat
    private var lastFit: CGFloat = 0
    private var usingKirOSPanels = false
    private var bridgePanels: (Bool, Bool, CGFloat, CGFloat)?
    private var applyingLayout = false
    var onPanelsChanged: (() -> Void)?

    init(webView: WKWebView, preferences: UserDefaults?, showboxTheme: String? = nil,
         showboxOrigin: URL = URL(string: "http://127.0.0.1:8766")!) {
        sidebar = AgentSidebarViewController(); main = CenterViewController(webView: webView)
        inspector = InspectorViewController()
        self.preferences = preferences
        if let preferences, let showboxTheme {
            let store = webView.configuration.websiteDataStore
            leftShowbox = FamilyShowboxSideController(regular: sidebar, side: "links", preferences: preferences,
                store: store, theme: showboxTheme, origin: showboxOrigin)
            rightShowbox = FamilyShowboxSideController(regular: inspector, side: "rechts", preferences: preferences,
                store: store, theme: showboxTheme, origin: showboxOrigin)
        } else {
            leftShowbox = nil
            rightShowbox = nil
        }
        leftCollapsed = preferences?.bool(forKey: "family_left_collapsed") ?? false
        rightCollapsed = preferences?.bool(forKey: "family_right_collapsed") ?? false
        leftWidth = Self.readWidth(preferences, "family_left_width",
                                  range: FamilyLayout.sidebarMin...FamilyLayout.sidebarMax, fallback: 180)
        rightWidth = Self.readWidth(preferences, "family_right_width",
                                   range: FamilyLayout.inspectorMin...FamilyLayout.inspectorMax, fallback: 300)
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidLoad() {
        super.viewDidLoad()
        let s = NSSplitViewItem(sidebarWithViewController: leftShowbox as NSViewController? ?? sidebar)
        let m = NSSplitViewItem(viewController: main); m.minimumThickness = FamilyLayout.mainMin
        let i = NSSplitViewItem(viewController: rightShowbox as NSViewController? ?? inspector)
        s.canCollapse = true; s.preferredThicknessFraction = 0.11
        i.canCollapse = true; i.preferredThicknessFraction = 0.18
        applyColumnWidths(left: s, right: i)
        addSplitViewItem(s); addSplitViewItem(m); addSplitViewItem(i)
    }

    private var fixedWidth: CGFloat? {
        leftShowbox?.enabled == true || rightShowbox?.enabled == true ? FamilyLayout.showboxWidth : nil
    }

    private func applyColumnWidths(left: NSSplitViewItem, right: NSSplitViewItem) {
        let width = fixedWidth
        // Set the lower of the old/new minima first so AppKit sees a valid range
        // during both the fixed-width transition and the return to resizing.
        left.minimumThickness = FamilyLayout.sidebarMin
        right.minimumThickness = min(FamilyLayout.showboxWidth, FamilyLayout.inspectorMin)
        left.maximumThickness = width ?? FamilyLayout.sidebarMax
        right.maximumThickness = width ?? FamilyLayout.inspectorMax
        left.minimumThickness = width ?? FamilyLayout.sidebarMin
        right.minimumThickness = width ?? FamilyLayout.inspectorMin
    }

    private func reloadColumnWidths() {
        guard splitViewItems.count == 3 else { return }
        applyColumnWidths(left: splitViewItems[0], right: splitViewItems[2])
        lastFit = 0
        fitColumns(to: view.bounds.width)
    }

    func localize() {
        sidebar.localize(); main.localize(); inspector.localize()
        leftShowbox?.localize(); rightShowbox?.localize()
    }

    func showboxConsoleReady() {
        leftShowbox?.localConsoleReady(); rightShowbox?.localConsoleReady()
    }

    func showboxTheme(_ value: String) {
        leftShowbox?.setTheme(value); rightShowbox?.setTheme(value)
    }

    var showboxOptions: (Bool, Bool)? {
        guard let leftShowbox, let rightShowbox else { return nil }
        return (leftShowbox.enabled, rightShowbox.enabled)
    }

    func setShowboxes(left: Bool, right: Bool) {
        leftShowbox?.setEnabled(left); rightShowbox?.setEnabled(right)
        reloadColumnWidths()
    }

    private static func readWidth(_ preferences: UserDefaults?, _ key: String,
                                  range: ClosedRange<CGFloat>, fallback: CGFloat) -> CGFloat {
        guard let stored = preferences?.object(forKey: key) as? NSNumber else { return fallback }
        let width = CGFloat(stored.doubleValue)
        return width.isFinite && range.contains(width) ? width : fallback
    }

    func useKirOSPanels(_ active: Bool) {
        guard active != usingKirOSPanels else { return }
        if active {
            bridgePanels = (leftCollapsed, rightCollapsed, leftWidth, rightWidth)
            leftCollapsed = preferences?.bool(forKey: "kiros_left_collapsed") ?? false
            rightCollapsed = preferences?.bool(forKey: "kiros_right_collapsed") ?? false
            leftWidth = Self.readWidth(preferences, "kiros_left_width",
                                      range: FamilyLayout.sidebarMin...FamilyLayout.sidebarMax, fallback: 180)
            rightWidth = Self.readWidth(preferences, "kiros_right_width",
                                       range: FamilyLayout.inspectorMin...FamilyLayout.inspectorMax, fallback: 300)
        } else if let bridgePanels {
            (leftCollapsed, rightCollapsed, leftWidth, rightWidth) = bridgePanels
        }
        usingKirOSPanels = active
        let app = active ? "kiros" : "kirabridge"
        leftShowbox?.switchWorkspace(app); rightShowbox?.switchWorkspace(app)
        reloadColumnWidths()
    }

    private func panelAvailability(at width: CGFloat) -> (left: Bool, right: Bool) {
        let room = width - FamilyLayout.mainMin, divider = splitView.dividerThickness
        let leftMinimum = fixedWidth ?? FamilyLayout.sidebarMin
        let rightMinimum = fixedWidth ?? FamilyLayout.inspectorMin
        let left = room >= leftMinimum + divider
        let occupied = left && !leftCollapsed ? leftMinimum + divider : 0
        return (left, room - occupied >= rightMinimum + divider)
    }
    var canToggleSidebar: Bool { panelAvailability(at: view.bounds.width).left }
    var canToggleInspector: Bool { panelAvailability(at: view.bounds.width).right }
    var sidebarVisible: Bool { splitViewItems.count == 3 && !splitViewItems[0].isCollapsed }
    var inspectorVisible: Bool { splitViewItems.count == 3 && !splitViewItems[2].isCollapsed }

    func fitColumns(to width: CGFloat) {
        guard width > 0, width != lastFit, splitViewItems.count == 3 else { return }
        let firstFit = lastFit == 0
        lastFit = width
        applyingLayout = true
        defer { applyingLayout = false; onPanelsChanged?() }
        let left = splitViewItems[0], right = splitViewItems[2]
        let divider = splitView.dividerThickness
        let room = width - FamilyLayout.mainMin
        let available = panelAvailability(at: width)
        let leftHidden = leftCollapsed || !available.left
        let rightHidden = rightCollapsed || !available.right
        let changed = left.isCollapsed != leftHidden || right.isCollapsed != rightHidden
        if left.isCollapsed != leftHidden { left.isCollapsed = leftHidden }
        if right.isCollapsed != rightHidden { right.isCollapsed = rightHidden }
        guard firstFit || changed else { return }
        splitView.layoutSubtreeIfNeeded()
        let rightMinimum = rightHidden ? 0 : (fixedWidth ?? FamilyLayout.inspectorMin) + divider
        let fittedLeft = leftHidden ? 0 : min(fixedWidth ?? leftWidth, room - rightMinimum - divider)
        let fittedRight = rightHidden ? 0 : min(fixedWidth ?? rightWidth, room - fittedLeft - divider * (leftHidden ? 1 : 2))
        if !leftHidden { splitView.setPosition(fittedLeft, ofDividerAt: 0) }
        if !rightHidden { splitView.setPosition(width - fittedRight - divider, ofDividerAt: 1) }
    }

    override func splitViewDidResizeSubviews(_ notification: Notification) {
        super.splitViewDidResizeSubviews(notification)
        guard !applyingLayout, fixedWidth == nil, splitViewItems.count == 3,
              let event = NSApp.currentEvent, let window = splitView.window, event.window === window,
              !window.inLiveResize, [.leftMouseDown, .leftMouseDragged, .leftMouseUp].contains(event.type) else { return }
        let point = splitView.convert(event.locationInWindow, from: nil)
        let dividers = [(splitViewItems[0], sidebar.view.frame.maxX), (splitViewItems[2], inspector.view.frame.minX)]
        if dividers.contains(where: { !$0.0.isCollapsed && abs(point.x - $0.1) <= 8 && point.y >= 0 && point.y < splitView.bounds.height }) {
            saveWidths()
        }
    }

    func saveWidths() {
        if !splitViewItems[0].isCollapsed, (FamilyLayout.sidebarMin...FamilyLayout.sidebarMax).contains(sidebar.view.frame.width) {
            leftWidth = sidebar.view.frame.width
            preferences?.set(Double(leftWidth), forKey: usingKirOSPanels ? "kiros_left_width" : "family_left_width")
        }
        if !splitViewItems[2].isCollapsed, (FamilyLayout.inspectorMin...FamilyLayout.inspectorMax).contains(inspector.view.frame.width) {
            rightWidth = inspector.view.frame.width
            preferences?.set(Double(rightWidth), forKey: usingKirOSPanels ? "kiros_right_width" : "family_right_width")
        }
    }

    func resetPanelLayout() {
        let prefix = usingKirOSPanels ? "kiros" : "family"
        for key in ["left_collapsed", "right_collapsed", "left_width", "right_width"] {
            preferences?.removeObject(forKey: "\(prefix)_\(key)")
        }
        leftCollapsed = false
        rightCollapsed = false
        leftWidth = 180
        rightWidth = 300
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
