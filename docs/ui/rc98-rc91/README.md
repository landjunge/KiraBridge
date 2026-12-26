# UI-Karte · KiraBridge RC98 und KirOS RC91

**26.12.2026 · Teilabnahme, keine Freigabe.** Beide installierten Mac-Fenster wurden im laufenden Betrieb geprüft. Der Wechsel KirOS → KiraBridge scheitert. Das Testteam wurde gespeichert und erneut geöffnet. [Mausprotokoll](maus.md) und [Gestaltungsvorschläge](vergleich.html) ergänzen die nach Quellstand und Ansicht getrennten Tabellen. Die HTML-Datei lokal öffnen. Sie ist eine Gegenüberstellung ohne App-Zugriff.

| Oberfläche | Quelle im KiraBridge-Repository | Nachschlagen |
|---|---|---|
| KiraBridge 0.8.0rc98 | `7eda9f72b3b7303b14c0857ac14dd08f82bc1593` | [166 native Einträge](kb98-map.tsv) · [328 Web-Einträge](web98-map.tsv) |
| KirOS 0.8.0rc91 | `735825b7e8027c03b23717196c7a042fd7a5cc50` | [118 native Einträge](kos91-map.tsv) |
| Arbeitsfläche und Einzelmodus | 1440 × 818 pt, jeweils bei (560, 299) | [142 gemessene Rahmen](positionen.tsv) |

Die Zahlen zählen Vorlagen, Varianten und Optionen. Einige Webelemente stehen nur im Browser zur Verfügung. Bedingte Menüeinträge, ausgeblendete Elemente und wiederholte Karten sind keine zusätzlichen bestätigten Klicks. Die Showbox ist ein eingebetteter Webinhalt. Der RC98-Webindex belegt die Definition, die konkrete Auslieferung in KirOS bleibt separat zu prüfen.

## Weg zum Steuerelement

1. Im Positionsblatt nach App, Container und Text suchen. Koordinaten beginnen links oben im jeweiligen Fenster. Negative Werte und abgeschnittene Rahmen stammen aus dem Scrollbereich. Die Werte sind keine universellen Klickziele.
2. Im passenden Quellindex die semantische ID und die Aktion nachschlagen. Beispiel für Codex in KiraBridge ist `kb.Mitte.Codex.w` → `web.cli-cards.worker` → `center.js`. Die zweite Spalte trennt gleichnamige Einträge. Quellen immer am angegebenen Commit öffnen.
3. Das Mausprotokoll hat für den Lauf Vorrang. „offen“ in den reproduzierbaren Quellindizes ist der Ausgangszustand. Nur sichtbares Ergebnis nach dem Klick bestätigt eine Funktion. Ein deaktiviertes Element braucht einen erklärbaren Zustand.

| Anwenderziel | Pfad | Beobachtung oder erwartete Wirkung aus dem Code |
|---|---|---|
| Neues Team | KirOS → Einzelmodus → Neues Team → Mitglied hinzufügen | `kiros.picker.new`, `kiros.editor.add`. Der Teamwähler kann bei aktiver Teamleiste nach links wandern. |
| Programm und Rolle | Mitglied → CLI → Modell → Rolle → Speichern | `kiros.editor.cli.*`, `kiros.editor.role.*`, `kiros.editor.save`. Bei aktivem Modellabruf braucht jedes neue Profil eine bestätigte Modellauswahl. |
| Worker untersuchen | KiraBridge → Arbeitsfläche → Agenten-CLIs → W | Eigenschaften. Fügt kein Mitglied hinzu. K kann die Koordination übergeben. H steht für die globale Hausmeisterrolle und ist deaktiviert. |
| Rollen bearbeiten | KirOS → Agenten → W oder K | Beide führen zum Editor. Erst dort die Rolle prüfen. H ist deaktiviert. |
| Diagnose | KiraBridge → Status oder Werkzeugmenü | `status.team` und `status.sessions` führen auch beim Klick beide zur Teamansicht. Getrennte Ziele oder eine gemeinsame Bezeichnung wären verständlicher. |

## Gestaltung und Bedienbarkeit

- **Hohe Priorität** · „Wähle oder erstelle ein Team“ steht allein im leeren Zentrum. Der Einstieg „Einzelmodus“ (99 × 28 pt) verrät die Funktion nicht. „Team wählen“ und ein direkter Button „Neues Team“ im Leerzustand machen den nächsten Schritt sichtbar.
- **Hohe Priorität** · W/K/H sind nur 25–26 pt breit. „Eigenschaften“ und „Rolle ändern“ trennen die Folgen. Eine Koordinationsübergabe explizit benennen. „Aktiv“ plus gesperrtes „Starten“ durch „Terminal zeigen“ ergänzen. Startwerte unter „Nächster Start“ gruppieren. [Schematischer Vergleich](vergleich.html).
- **Family** · Wortmarken pink und grün, sechs Icons à 46 × 46 und sechs Textziele à 112 × 27 an gleichen Stellen. Der Schalter der linken Leiste sitzt entgegen der Vorgabe bei x=76 links. Beide Schalter rechts gruppieren. Die Magnetgruppe ist mittig, das Symbol selbst liegt rund 70 pt links der Mitte. Versionsangabe unabhängig platzieren. Die Leistenbreite von 292 pt beibehalten.
- **Status** · Magnet aktuell aus, Tooltip „Magnetmodus an“ benennt die Aktion. „Magnet aus · einschalten“ würde beides erklären. „Status ungeprüft“ im Header und „Aktiv“ auf einer Karte beziehen sich auf App und Sitzung. Den Bezug im Text nennen.
- **Showboxen** · Um 23:10 und 23:14 MEZ links/rechts „Agent auswählen“ und „Antwort zuordnen“ bzw. „Sitzung starten“ und „Modell auswählen“. Kein Nachweis der Zufallsrotation. Die Pfeile stehen in der Reihenfolge weiter, zurück. Zurück links und weiter rechts würde der Leserichtung entsprechen.

## Pflege

Bei Änderungen an Menü, Position, Zustand, Ziel oder Rolle im selben PR die betroffenen IDs abgleichen, Einträge ergänzen und entfernte IDs im Versionsvergleich nachvollziehbar lassen. Alte Aufnahmen unverändert lassen. Für neue Builds die Pins und die manuell kuratierten Definitionen in den Generatoren aktualisieren. Vom Repo-Stamm aus reproduzieren, z. B. mit `python3 docs/ui/rc98-rc91/kos91-map.py` auf stdout. Gleiches gilt für kb98 und web98. Das Positionsblatt erneut am realen Fenster messen. Dynamische Nutzerdaten auslassen. Danach je Aktion Ausgangslage, tatsächliches Ergebnis und Rückkehr dokumentieren und den korrigierten Build erneut sichtbar prüfen.

Die ältere [RC84-Karte](../../UI-CONTROL-MAP-20261206.md) bleibt historischer Vergleich. Keine Sitzung wurde für einen Kaltstart beendet. Die gemessenen Binärdateien auf der Platte hatten SHA-256 `761a5a5cb5edcac14b4f08c4fcbc8c5c117b520a08409da64449a312f25f761c` und `64ab7478d2751a9766032baa7e9c962eb2dd470ab1cdee5cfebf13e383c2e48c` (KiraBridge, KirOS). Die Prozesspfade entsprachen den Bundles. Die Hashes belegen keine unabhängige Messung des geladenen Speichers.
