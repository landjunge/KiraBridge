# RC101 · Prüfung der Korrekturen

27.12.2026 auf einem Intel-Mac. Die installierte RC101 blieb während der Prüfung unverändert. Kein neues Installationspaket.

## Datei und Finder

In der installierten App enthielt die Menüleiste nur Apple und KiraBridge. Die Einstellungen verwarfen den Datenpfad, weil er über den Kompatibilitätslink zum lokalen Laufzeitverzeichnis führt. Der neue gemeinsame Öffner liest den Vertrag `directory-architecture-v1` aus `kirabridge paths`. Bei einem Link für Daten oder Sicherungen akzeptiert er ausschließlich die dokumentierte, dem Benutzer gehörende Zuordnung.

![Datei im isolierten Menütest](menu.png)

Im isolierten AppKit-Fenster jeden Menüeintrag per Maus gewählt. Für jedes neue Finder-Fenster wurde die Ziel-URL unabhängig vom Rückgabewert von NSWorkspace gelesen und mit dem aufgelösten CLI-Pfad verglichen. Anschließend wurden nur die drei Testfenster und der Prüfprozess geschlossen.

| Eintrag | Beobachtetes Ziel auf diesem Mac | Finder |
| --- | --- | --- |
| Arbeitsordner | `~/Documents/KiraBridge Family/KiraBridge` | [Titel](work.png) |
| Datenordner | `~/KiraBridge/LocalData/runtime` | [Titel](data.png) |
| Sicherungsordner | `~/KiraBridge/LocalData/runtime/backups` | [Titel](backups.png) |

[Prüffenster](FolderProbe.swift) zur Reproduktion auf einem autorisierten Mac. Für die isolierte main.swift zuerst AppKit importieren, dann aus FamilyViewSupport.swift den Abschnitt ab `enum FamilyLocalization` bis vor `func label(`, aus main.swift den Abschnitt zwischen den Markern Finder menu und Application delegate sowie zuletzt das Prüffenster übernehmen. Gemeinsam mit DesktopConsoleBootstrap.swift im Swift-5-Modus ausführen. Die Einbindung in ein ausgeliefertes App-Menü bleibt separat zu prüfen.

## Agenten und Terminals

* Beim Vergleich mit allen Terminal-PIDs zählte die Prozesserkennung den Hintergrunddienst `codex -c … exec-server` der ChatGPT-App als achte Codex-Sitzung. Nach Auswertung des Unterbefehls stimmten sieben Codex-PIDs und eine Claude-PID exakt mit den echten Terminals überein. Das Wort „app-server“ im Prompt allein schließt die Sitzung nicht aus.
* Der Inventarabruf hatte eine Frist von acht Sekunden, obwohl die macOS-Terminalabfrage bis zu 29 Sekunden dauern kann. Eine Abfrage mit dem korrigierten Client am installierten Dienst dauerte 16,32 Sekunden. Eine zweite Abfrage meldete belegte Terminal-Leseplätze bei weiterhin verfügbarem CLI-Inventar. Für diesen Leseweg gelten jetzt 31 Sekunden im Client und 35 Sekunden in der Oberfläche. Ungültige Antworten erhalten die letzte Karte mit unbestätigtem Status. Der nächste erfolgreiche Statusabruf stößt eine Leseprüfung an. Kein erneuter Startversuch.
* tmux 3.6a ersetzte echte Tabulatoren im Format durch Unterstriche. Zwei isolierte Panes erschienen vorher als unvollständiger leerer Katalog. Mit druckbarem Trenner stimmten beide IDs, PIDs und TTYs mit tmux überein. Das nachweisliche Fehlen des Standardsockets ergibt einen vollständigen leeren Katalog. Zugriffsfehler bleiben sichtbar.
* Alle sieben beobachteten Codex-Prozesse und Claude erbten `NO_COLOR=1` und ein leeres `COLORTERM`. Die ursprüngliche Quelle dieser Umgebung blieb offen. Neue interaktive Starts korrigieren diese Kombination im Kindprozess. Im PTY-Vergleich stiegen die SGR-Sequenzen bei Codex-Hilfe von 0 auf 138, die Farbsequenzen beim isolierten interaktiven Claude-Start ohne Netz von 0 auf 24. Die Claude-Hilfe blieb einfarbig. Laufende Sitzungen wurden nicht neu gestartet.

## Rückkanal

[Einrichtungsweg](../../CHATGPT-RETURN.md) · [Karten mit synthetischen Daten](cards.png)

Der installierte HTTP-Dienst erwartete einen externen Sender. Der LaunchAgent des Senders war nicht geladen und das Update hatte diesen Zustand erhalten. Nach Prüfung des installierten Dienstes und einmaligem Laden erschienen wieder aktuelle Lebenszeichen. Im selben Zielchat fehlte die Hostfunktion in Desktop und Web. Der Mac sah kein passendes neues Abo. Die vier vorhandenen Aufgaben-Abos blieben erhalten. Dieser Befund belegt keinen Empfang.

Gezielte Prüfungen aus dem Repository mit installierten Testabhängigkeiten und Chrome

```sh
node --test tests/agent_card_observation.test.cjs
python tests/return_channel_browser_probe.py
KB_CONSOLE_PROBE_OUTPUT="$(mktemp -d)" python tests/family_console_browser_probe.py
node tests/showbox_active_help_browser_probe.cjs
python -m pytest -q tests/test_inventory_timeout.py tests/test_operator_snapshot_cache.py tests/test_tmux_catalog.py tests/test_owner_launch_environment.py tests/test_return_channel.py tests/test_event_push.py tests/test_kira_wake.py
```

Die Browserproben simulieren die Gegenstelle. Native App-Integration, echte Agentenstarts aus der nächsten Auslieferung und ein quittierter Empfang im vorgesehenen Chat sind eigene Prüfschritte.
