import AppKit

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
        "folder.file": ("Datei", "File"),
        "folder.work": ("Arbeitsordner öffnen", "Open work folder"),
        "folder.data": ("Datenordner öffnen", "Open data folder"),
        "folder.backups": ("Sicherungsordner öffnen", "Open backups folder"),
        "folder.unavailable": ("Der Ordner konnte nicht im Finder geöffnet werden.", "Could not open the folder in Finder."),
        "app.about": ("Über KiraBridge", "About KiraBridge"),
        "app.quit": ("KiraBridge beenden", "Quit KiraBridge"),
        "kiros.about": ("Über KirOS", "About KirOS"),
        "kiros.quit": ("KirOS beenden", "Quit KirOS"),
        "app.openError": ("KiraBridge konnte nicht geöffnet werden", "KiraBridge could not be opened"),
        "app.loginNotAssigned": ("Die lokale Anmeldung konnte nicht zugeordnet werden.", "The local login could not be verified."),
        "app.retry": ("Erneut versuchen", "Try again"), "app.close": ("Schließen", "Close"),
        "toolbar.sidebar": ("Agenten", "Agents"),
        "toolbar.magnet": ("Magnetmodus", "Magnet mode"),
        "toolbar.magnetOn": ("Magnet an · ausschalten", "Magnet on · turn off"),
        "toolbar.magnetOff": ("Magnet aus · einschalten", "Magnet off · turn on"),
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
        "kiros.teams": ("Teams", "Teams"),
        "kiros.teamDetails": ("Teamdetails", "Team details"),
        "family.placeholder": ("Weitere Inhalte folgen.", "More content will follow."),
        "family.unknown": ("App-Status ungeprüft", "App status not checked"),
        "family.version": ("Version [version]", "Version [version]"),
        "family.versionUnknown": ("Version unbekannt", "Version unknown"),
        "family.switching": ("Wechsel wird ausgeführt …", "Switching …"),
        "family.tollgateNotConfigured": ("TollGate ist für diese Ansicht nicht freigegeben.", "TollGate is not configured for this view."),
        "family.tollgateInUse": ("TollGate läuft bereits. Nutze diese Instanz.", "TollGate is already running. Use that instance."),
        "family.tollgateOwnerUnresolved": ("TollGate-Instanz ungeklärt. Erneut versuchen.", "Could not check for a running TollGate instance. Try again."),
        "family.tollgateUnavailable": ("TollGate konnte nicht angezeigt werden. Wähle TollGate erneut.", "TollGate could not be displayed. Select TollGate again."),
        "family.tollgateEnded": ("Die eingebettete TollGate-Sitzung ist beendet.", "The embedded TollGate session ended."),
        "family.focused": ("Fenster fokussiert.", "Window focused."),
        "family.multipleOwners": ("Mehrere App-Instanzen gefunden.", "Multiple app instances found."),
        "family.targetUnavailable": ("Installation fehlt oder stimmt nicht überein.", "Installation missing or mismatched."),
        "family.focusUnconfirmed": ("Fokus nicht bestätigt.", "Focus not confirmed."),
        "family.uncertain": ("Ausgang des Wechsels unklar.", "Switch outcome unknown."),
        "family.missing": ("Der Familienvermittler fehlt.", "The family broker is missing."),
        "family.kirosVisibleStartRequired": ("Terminalstart nicht bestätigt. Das KirOS-Terminal muss sichtbar sein.", "Terminal start unconfirmed. The KirOS terminal must be visible."),
        "family.kirosInstallUnavailable": ("KirOS · Passende aktive Desktop-Installation mit geprüftem Launcher erforderlich", "KirOS · A matching active desktop installation with a verified launcher is required"),
        "family.kirosWorkerInbox": ("Nachrichten", "Messages"),
        "family.kirosWorkerInboxConfirmed": ("Quittiert", "Acknowledged"),
        "family.kirosWorkerInboxPending": ("Quittung offen", "Awaiting acknowledgement"),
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
        "family.updateAvailable": ("Update verfügbar", "Update available"),
        "family.doubleClickUpdate": ("Doppelklick zum Aktualisieren", "Double-click to update"),
        "family.updateQuestion": ("App aktualisieren?", "Update app?"),
        "family.update": ("Aktualisieren", "Update"),
        "family.openThreadDesk": ("Einmal klicken, um ThreadDesk zu öffnen", "Click once to open ThreadDesk"),
        "family.installed": ("installiert", "installed"),
        "family.doubleClickInstall": ("Doppelklick prüft die neueste Version", "Double-click to check for the latest version"),
        "family.checkRelease": ("Prüfe GitHub …", "Checking GitHub …"),
        "family.installQuestion": ("App installieren?", "Install app?"),
        "family.installScope": ("Installiert nur die Desktop-App. Laufende Apps bleiben geöffnet. Änderungen gelten beim nächsten Start.", "Installs only the desktop app. Running apps stay open. Changes take effect on next launch."),
        "family.install": ("Installieren", "Install"),
        "family.installing": ("Installiere …", "Installing …"),
        "family.installedOK": ("App installiert. Die Version wird beim nächsten Start verwendet.", "App installed. The new version will be used at next launch."),
        "family.previous": ("Vorherige Version unter", "Previous version saved at"),
        "family.currentRelease": ("Die installierte Version ist gleich oder neuer als das GitHub-Release", "The installed version matches or exceeds the GitHub release"),
        "family.githubUnavailable": ("GitHub ist derzeit nicht erreichbar oder das Abfragelimit wurde erreicht.", "GitHub is unavailable or the request limit has been reached."),
        "family.noRelease": ("Auf GitHub ist kein passendes macOS-Paket mit Prüfsumme veröffentlicht.", "No compatible macOS package with a checksum is published on GitHub."),
        "family.installConflict": ("Die vorhandene App konnte nicht sicher ersetzt werden. Bitte Installation und Schreibrechte prüfen.", "Could not safely replace the existing app. Check the installation and write permissions."),
        "family.invalidPackage": ("Das Paket konnte nicht geprüft oder entpackt werden.", "Could not verify or unpack the package."),
        "family.installFailed": ("Versionsprüfung oder Installation fehlgeschlagen.", "Release check or installation failed."),
        "family.notInstalled": ("nicht installiert", "not installed"),
        "status.local": ("KiraBridge · Lokal", "KiraBridge · Local"),
        "status.server": ("KiraBridge · Server", "KiraBridge · Server"),
        "status.running": ("KiraBridge läuft", "KiraBridge running"),
        "status.inactive": ("KiraBridge nimmt keine Aufträge an", "KiraBridge is not accepting requests"),
        "status.loading": ("Dienststatus wird geladen …", "Checking service status …"),
        "status.unknown": ("Dienststatus nicht verfügbar", "Service status unavailable"),
        "status.agentWorking": ("Agent arbeitet", "Agent working"),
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
        "workspace.doctor": ("Diagnose", "Diagnostics"), "workspace.appCards": ("App-Karten", "App cards"), "workspace.appleApps": ("Apple-Apps", "Apple apps"), "workspace.permissions": ("Rechte", "Permissions"),
        "workspace.settings": ("Einstellungen", "Settings"),
        "center.workspace": ("Arbeitsfläche", "Workspace"), "center.inbox": ("Postfach", "Inbox"),
        "center.status": ("Status", "Status"), "center.refresh": ("Aktualisieren", "Refresh"),
        "center.agents": ("Agentensitzungen im Terminal", "Agent sessions in Terminal"),
        "center.pending": ("Wartende Freigaben", "Pending approvals"), "center.coordinator": ("Koordinator", "Coordinator"),
        "center.openTeam": ("Agentensitzungen", "Agent sessions"), "center.openCards": ("Agentenkarten öffnen", "Open agent cards"), "center.openSessions": ("Terminals öffnen", "Open terminals"),
        "center.openApprovals": ("Freigaben öffnen", "Open approvals"),
        "center.noCoordinator": ("Nicht zugewiesen", "Unassigned"),
        "center.loading": ("Daten werden geladen …", "Loading data …"),
        "center.stale": ("Letzter Stand. Abruf derzeit nicht möglich.", "Last known data. Refresh unavailable."),
        "center.chooseInbox": ("Team-Postfach auswählen", "Choose team inbox"),
        "center.unlinked": ("Kein Team verknüpft", "No team linked"),
        "center.inboxCatalogUnavailable": ("Die Teamliste konnte nicht geladen werden. Mit „Aktualisieren“ erneut versuchen.", "Could not load the team list. Choose Refresh to retry."),
        "center.noInboxes": ("Für dieses Konto ist kein Team-Postfach verfügbar.", "No team inbox is available for this account."),
        "center.unlinkedHint": ("Wähle oben ein Team-Postfach. Die Auswahl ändert keine Verknüpfung.", "Choose a team inbox above. This does not change any team link."),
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
        "inspector.terminals": ("Terminals öffnen", "Open terminals"), "inspector.settings": ("Einstellungen und Rechte", "Settings and rights"),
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


func workspaceText(_ german: String, _ english: String) -> String {
    FamilyLocalization.language == "de" ? german : english
}

// Family identity v1. The key is stable across launches, languages and renderers.
enum FamilyIdentityColor {
    private static let tones = [
        ("79cbd5","217a85"), ("e8a77c","9c502b"), ("b3a5f4","6651a4"), ("e99abe","9c4472"),
        ("9fc6ff","255ba8"), ("86cea0","286843"), ("e3c571","795910"), ("94b2ed","3d5689")
    ].map { Palette.adaptive($0.0, $0.1) }

    static func color(_ kind: String, _ id: String) -> NSColor {
        let hash = (kind + ":" + id).utf8.reduce(UInt32(2166136261)) { ($0 ^ UInt32($1)) &* 16777619 }
        return tones[Int(hash) % tones.count]
    }

    static func cli(_ id: String) -> NSColor? {
        switch id.lowercased() {
        case "codex": return tones[0]
        case "claude", "claude_code": return tones[1]
        case "qwen", "qwen_acp", "qwen_cli": return tones[2]
        case "kiros": return tones[3]
        case "grok", "grok_acp": return Palette.adaptive("bac4d0","657386")
        default: return nil
        }
    }
}
