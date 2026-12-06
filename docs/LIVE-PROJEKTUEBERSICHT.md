# Live-Projektübersicht

Ein zentraler ThreadDesk-Thread, den ChatGPT mit **einem** Abruf liest. Er wird
ereignisgesteuert ** überschrieben**, nicht fortgeschrieben.

## Bausteine

- `project_inventory.py` – sammelt pro Projekt Git-Stand, Arbeitsbaum und welche
  Agent-CLI dort arbeitet. Kein ThreadDesk-Zugriff.
- `live_overview.py` – findet bzw. legt den Übersichts-Thread an, rendert das
  Dokument, publiziert es in `context.notes` und meldet sie dem Hausmeister.
- `resume_points.py` – Wiederaufsetzpunkt je Projekt, geschrieben in das
  bestehende „… Arbeiten"-Board.

## Ein Dokument, ein Abruf

Die Übersicht liegt in `context.notes` des Threads (Standardtitel
`Live-Projektübersicht`, Wiedererkennung über die Beschreibung
`kirabridge-live-overview:v1`). Geschrieben wird mit
`thread_manage{action:"set_note", data:{text, append:false}}` über den
bestehenden durable-Task-Weg aus `threaddesk_dynamic`. Gelesen mit
`get_thread{id}` — das liefert Notizen fensterweise bis 100 000 Zeichen.

Das Board des Übersichts-Threads bleibt leer. Die Whiteboards der einzelnen
Projekte behalten ihre Detail- und Fortschreibungseinträge.

## Wann geschrieben wird

`render()` bildet zusätzlich zur Anzeige eine **Zustandssignatur**, in der keine
Beobachtungs-Zeitstempel enthalten sind. `publish()` schreibt nur, wenn diese
Signatur sich ändert oder `force` gesetzt ist. Ein Ereignis ohne Zustandswechsel
verändert also nichts am Bestand. `LiveOverview.observe` hängt an den
Terminal-Übergang der Task-Zustandsmaschine (`Store.transition`, nach dem
Commit) und fasst Auslöser über `min_publish_seconds` zusammen; ein Takt
(`maintain`) stellt sicher, dass auch ein Projekt ohne neue Ereignisse sichtbar
altern kann.

## Manuell gestartete CLIs

Erkannt werden Prozesse derselben UID anhand des Ausführpfads, mit derselben
Regel wie die Session-Katalogisierung (`_process_name` in
`platform_adapters/terminal_app.py`), inklusive der Interpret-Umschläge von
qwen/grok/opencode. Desktop-Bundles unter `*.app/Contents/` zählen nicht als
CLI-Lauf. Das Arbeitsverzeichnis kommt aus einem gebündelten `lsof`-Aufruf.

Reicht das Präfix der Projektliste nicht (ein Workflow-Ordner wie
`~/KiraBridge-<thema>` liegt neben dem deklarierten Pfad), ordnet
`resolve_by_repository` über `git rev-parse --git-common-dir` der Haupt-Repo zu.

Für beendete oder abgestürzte Läufe dienen die Sitzungsdateien der CLIs selbst
(`~/.claude/projects`, `~/.qwen/projects`). Der verschlüsselte Ordnername ist
dabei nicht verlustfrei umkehrbar — Pfade mit Bindestrichen oder Unterstrichen
werden deshalb aus dem im Transkript gespeicherten `cwd` gelesen.

## Prüfung durch den Hausmeister

`render()` liefert je Projekt `updated_at`, `stale` und `conflicts[]`
deterministisch aus gemessenen Werten: lokale Commits ohne Push, Branch ohne
Upstream, nur durch Fetch bewegte Referenzen, Board meldiert fertig bei
ungecerteten Dateien, Agent ohne Prozess, laufen aber veraltet. Nach jedem
geschriebenen Stand wird der Hausmeister über `td_hausmeister__enqueue` mit
einer festen, maximal 500 Zeichen langen Order gebeten, Genauigkeit und
Widersprüche zu bewerten. Der Hausmeister entscheidet, KiraBridge misst nur.

## Konfiguration

```toml
[projects.KiraBridge]
path = "/Users/landjunge/KiraBridge"
board_title = "KiraBridge Arbeiten"

[live_overview]
enabled = true
title = "Live-Projektübersicht"
min_publish_seconds = 45
stale_seconds = 3600
max_projects = 24
ask_hausmeister = true
```

Ohne `[projects]`-Eintrag und ohne `enabled` passiert nichts; beide Abschnitte
fehlen im Effective-Config-Digest alter Konfigurationen weiterhin.

## Betrieb

- `kirabridge overview show` – sammeln und rendern, ohne zu schreiben.
- `kirabridge overview refresh [--force]` – publizieren; läuft als Operation
  `overview.refresh` über die bestehende Zuständigkeit `threaddesk.manage`.
