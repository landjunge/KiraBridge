# ETCnomad-Steuerweg in KiraBridge

## Erster Baustein

KiraBridge spricht lokal mit ETCnomad über OSC 1.1/SLIP auf TCP `127.0.0.1:3037`. ETC dokumentiert Port 3037 als Third-Party-OSC-Port in Eos 3.3 und TCP als bevorzugten Transport. Der Client verwendet ausschließlich Loopback, begrenzt Pakete und Zeitüberschreitungen und verwendet die Python-Standardbibliothek. MCP-Lesen verlangt die KiraBridge-Berechtigung `bridge.health`; Auswahl und Show-Änderungen verlangen `admin.execute`.

Die MCP-Funktion `etc_status` fragt `/eos/ping` und `/eos/get/version` ab und zeigt Version, Showtitel, Nutzer und Antwortzahl. `etc_select_channel` sendet nur `Chan <Nummer> Enter`, nachdem der verbundene Showtitel mit `expected_show` übereinstimmt. Anschließend fragt es `/eos/get/chans` ab und meldet, ob genau der gewünschte Kanal ausgewählt wurde. Der Auswahlbefehl ändert weder Intensität noch Cue, Palette oder Ausgang.

`etc_read_cue` liest Cue-Metadaten (Label, Fadezeiten und weitere dokumentierte Felder) samt Cue-Parts. ETCs OSC-Get-Paket enthält keine gespeicherten Kanalpegel; die Funktion kennzeichnet diese ausdrücklich als nicht zurücklesbar. `etc_play_cue` feuert einen einzelnen Cue über den dokumentierten OSC-Weg, prüft vorab den exakten Showtitel und die Patch-Anzahl und verlangt bei einem gepatchten Show eine ausdrückliche `allow_physical_output=true`-Freigabe. Erfolg bedeutet, dass Eos ein Fire-Ereignis und den Cue als aktiv meldet; das bestätigt weder fertig ausgeblendete Kanalwerte noch physische Fixture-Ausgabe.

## Eigener Eos-Nutzer und Zuverlässigkeitsrahmen

Seit dem 17. Dezember 2026 senden `etc_select_channel`, `etc_select_group` und `etc_record_group` ihre Befehle über `EosSession` (`src/kirabridge/etc_session.py`). Die Sitzung hält eine Verbindung, setzt per `/eos/user` einen eigenen Eos-Nutzer (Standard 90, einstellbar über `KIRABRIDGE_ETC_USER`) und liest auf derselben Verbindung zurück. Die Kommandozeile des Bedieners bleibt dadurch unberührt. Eine Kommandorückmeldung mit `error = 1` gilt als harter Fehler und wird nicht wiederholt. Bleibt die Rückmeldung aus, heißt das Ergebnis `command_not_confirmed` statt Erfolg.

Live geprüft gegen ETCnomad 3.3.11.29 auf der offenen Show `(untitled)`, nur mit Auswahlbefehlen, ohne Änderung von Showdaten:

| Probe | Ergebnis |
|---|---|
| `/eos/user` 90 auf einer Verbindung | `/eos/out/user [90]`; eine neue Verbindung meldet wieder Nutzer 1 |
| `etc_select_channel(4)` | `LIVE: Chan 4 #`, Rücklesen `4` auf Nutzer 90; Nutzer 1 bleibt bei `Chan 225` |
| absichtlicher Syntaxfehler | `/eos/out/user/90/cmd = "LIVE: Chan  Error: Syntax Error", 1` → `command_rejected` |
| Reihenfolge | Get-Antworten in Sendereihenfolge; Kommandorückmeldung kommt erst nach dem nächsten Ping-Echo |
| `etc_select_group(1)` ohne Gruppe | `group_readback_missing`, kein Befehl gesendet |
| falsche Show | abgewiesen vor jedem Befehl |
| `etc_list_records("fx")` | Anzahl 18, alle 18 Effekte (901–918) vollständig gelesen; Patch, Gruppen, Cues, Makros korrekt leer |

Mit einer Fake-Eos getestet, live noch offen: Gruppe über die Sitzung speichern sowie notify-Meldungen bei Fremdänderungen (beides braucht die Testshow `kirabridgeetctest`). Die vollständige Matrix steht in [ETC-EOS-CAPABILITY-MATRIX.md](ETC-EOS-CAPABILITY-MATRIX.md).

## Stand auf diesem Mac

Am 16. Dezember 2026 antwortete der lokale ETCnomad-Prozess auf TCP 3037. OSC meldete Version `3.3.11.29`, Nutzer `1` und das separate Testshow `kirabridgeetctest`. Es läuft in `Offline w/viz`; es sind keine Fixtures gepatcht. Im Testshow liegen inzwischen vier Testgruppen und neun Cues. Das ist kein leeres Show mehr.

## Praktische Testfolge

| Stufe | Aktion | Ergebnis | Prüfung |
|---|---|---|---|
| Einfach | `etc_status` liest den ETCnomad-Status | Bestätigt: verbunden, 3.3.11.29, `kirabridgeetctest`, Nutzer 1 | `/eos/out/ping`, `/eos/out/get/version`, `/eos/out/show/name` |
| Einfach | `etc_show_inventory` liest den Show-Inhalt | Bestätigt vor Gruppentests: 0 gepatchte Kanäle, 0 Gruppen, 0 Cues und 18 eingebaute Effekte; danach 2 Testgruppen | zehn dokumentierte OSC-Count-Abfragen; alles als Read-only |
| Einfach | Kanal 1 auswählen | Bestätigt | Oberfläche zeigt Kanal 1; separate Anfrage `/eos/get/chans` antwortet `/eos/out/get/chans = "1"` |
| Einfach | Kanal 2 auswählen | Bestätigt | separate OSC-Rückmeldung `"2"` |
| Mittel | Gruppe 1 mit Kanälen 1–2 speichern | Bestätigt | `Record Group 1`; unabhängiges `/eos/get/group/1` liefert Kanalexpression `1-2` |
| Mittel | Gruppe 2 auswählen | Bestätigt | Oberfläche/OSC melden Auswahl `1-2`; `/eos/get/chans` unabhängig ausgelesen |
| Schutz | mit falscher Show-ID auswählen | Abgewiesen, kein OSC-Steuerbefehl gesendet | Guard vor Verbindung/Befehl |
| Schutz | Kanalnummer 0 auswählen | Abgewiesen, kein OSC-Steuerbefehl gesendet | lokale Eingabeprüfung |
| Schutz | Gruppe 2 mit anderen Mitgliedern erneut speichern | Abgewiesen; Inhalt `1-2` erhalten | keine Schreiboperation, danach unabhängiger Gruppen-Readback |
| Wiederholung | Gruppe 2 nochmals mit denselben Kanälen speichern | Idempotent bestätigt (`created: false`); Mitglieder bleiben `1-2` | separater Gruppen-Readback nach Aufruf |
| Transport | OSC-Antwort an jeder möglichen TCP-Bytegrenze aufteilen | Alle Teilungen werden korrekt gepuffert und dekodiert | automatisierter Split-Test über den vollständigen SLIP-Frame |
| Cue-Metadaten | Cue 20 in Cue-Liste 1 lesen | Praktisch bestätigt: Label `Glow 25%`, Fadezeit und Metadaten gelesen | unabhängiges `/eos/get/cue/1/20`; Kanalpegel sind laut ETC-Datenformat nicht Teil dieses Pakets |
| Cue-Wiedergabe | Cue 20 über `etc_play_cue` auslösen | Praktisch bestätigt: Eos-Event und aktiver Cue 20 zurückgemeldet; Patch-Anzahl 0 | OSC `/eos/cue/1/20/fire`, danach Event `/eos/out/event/cue/1/20/fire` und aktives Cue-Feedback |

## Cue-Probe auf dem Bildschirm

Diese Cue-Probe wurde am 16. Dezember 2026 zunächst direkt per ETC-OSC-Kommandos im genannten Testshow ausgeführt. Inzwischen liest `etc_read_cue` Cue-Metadaten, und `etc_play_cue` löst Cues über KiraBridge aus. Vor jeder Wiedergabe werden Showtitel, Cue-Metadaten und Inventar geprüft. Die Probe stoppt, falls der Titel abweicht, die Abfragen unvollständig sind oder ein gepatchter Kanal ohne ausdrückliche Ausgabe-Freigabe vorliegt.

| Cue | Label | Kanäle 1–3 | Status | unabhängige Prüfung |
|---|---|---:|---|---|
| 20 | `Glow 25%` | 25 % | Praktisch bestätigt | Blind-Display zeigt bei Cue 20 auf allen drei Kanälen `25`; OSC `/eos/get/cue/1/20` bestätigt das Label |
| 21 | `Build 60%` | 60 % | Praktisch bestätigt | Blind-Display zeigt bei Cue 21 auf allen drei Kanälen `60`; OSC `/eos/get/cue/1/21` bestätigt das Label |
| 22 | `Full 100%` | Full (100 %) | Praktisch bestätigt | Blind-Display zeigt bei Cue 22 auf allen drei Kanälen `FL`; OSC `/eos/get/cue/1/22` bestätigt das Label |

Die Cue-Wechsel und gespeicherten Werte sind in Eos' Blind-Tabelle sichtbar. Die Testabfolge machte außerdem eine Rückmeldegrenze deutlich: `/eos/out/active/chan` zeigte nach Cue 21 weiterhin die manuell gesetzten 60-%-Livewerte, selbst nachdem in Blind Cue 20 ausgewählt war. Für diese Probe war daher das sichtbare Blind-Display die maßgebliche Prüfung der gespeicherten Cue-Werte; die Live-Kanalrückmeldung allein reicht dafür nicht.

Ein Versuch, Cue-Only über die OSC-Kommandozeile als `Q Only` beziehungsweise als `/eos/key/CueOnly` auszulösen, endete in Eos mit `Syntax Error`. Das Schreiben und Zurücklesen der Labels funktioniert dagegen über dokumentierte OSC-Set/Get-Adressen. Cue-Only bleibt ungeklärt und wird nicht als unterstützt behauptet.

Es gab keine gepatchten Fixtures und keine physische DMX-Ausgabe. Das Testshow wurde verändert; produktive Shows wurden nicht benutzt. Ein ETC-Dongle ist für den Offline-OSC-Test nicht nötig; reale Fixture-Ausgabe erfordert passende ETC-Hardware.

## Status und nächste Prüfung

| Funktion | Ziel | Zustand |
|---|---|---|
| `etc_status` / `etc_show_inventory` | ETC-Status und Show-Inhalt lesen | Praktisch bestätigt; KiraBridge `bridge.health` |
| `etc_select_channel` | Kanal selektieren, ohne Pegel/Cue zu schreiben; danach `/eos/get/chans` lesen | Praktisch bestätigt für Kanal 1 und 2; Schutzfälle bestätigt; KiraBridge `admin.execute` |
| `etc_record_group` / `etc_read_group` / `etc_select_group` | Neue Gruppe speichern, Mitglieder lesen und Gruppe auswählen | Praktisch bestätigt; Schreibschutz bei abweichendem Zielinhalt; Auswahl unabhängig `1-2`; Schreiben/Auswahl `admin.execute` |
| `etc_read_cue` | Cue-Label, Zeiten und dokumentierte Cue-Metadaten lesen | Praktisch im KiraBridge-Modul live bestätigt; Gateway-Registrierung und Berechtigungen gezielt getestet; keine gespeicherten Kanalpegel im OSC-Datenpaket; `bridge.health` |
| `etc_play_cue` | Einen Cue auf der exakten Show auslösen | Praktisch im KiraBridge-Modul live bestätigt: Eos-Fire-Event plus aktives Cue-Feedback. Gepatchte Shows verlangen `allow_physical_output=true`; `admin.execute` |
| Cue-Werte im Testshow programmieren | Drei Testlooks für Kanäle 1–3 anlegen | Praktisch per direktem ETC-OSC bestätigt; Kanalpegel unabhängig im Blind-Display geprüft. KiraBridge kann die gespeicherten Kanalpegel noch nicht lesen oder schreiben. |
| `etc_list_records` | Alle Objekte einer Art über Anzahl und Index lesen, rohe Argumente plus Unterlisten | Praktisch bestätigt an den 18 eingebauten Effekten; Lücken, unvollständige Datensätze und Kürzung machen `verified` falsch; `bridge.health` |
| Cue-Only über OSC | Tracking-Änderungen an nachfolgenden Cues verhindern | Offen; der Text- und Key-Versuch ergab `Syntax Error` |
| Live-Lichtausgabe | Scheinwerfer ansteuern | Offen; Hardware/Dongle und Netzwerk nötig |

Acht Werkzeuge sind im KiraBridge-MCP-Gateway registriert; Gateway-Test und Berechtigungsprüfung sind bestanden. `etc_play_cue` wurde auf dem lokalen Testshow direkt per Modulprobe und OSC-Feedback bestätigt; die installierte KiraBridge-Version lädt noch ihren eigenen Release-Checkout und wurde nicht neu gestartet. Vor Nutzung der neuen Werkzeuge aus KiraBridge muss der Release-Kandidat gebaut und aktualisiert werden. Patch- und physische Output-Steuerung bleiben ungeprüft. OSC-Count-Felder werden gegen das laufende Eos-Handbuch abgefragt.

## Prüflauf und Release-Blocker

Gezielte Prüfung des bisherigen PR-Stands: 35 ETCnomad- und Release-Paketvertragstests bestanden. Für diese Erweiterung bestanden `pytest -q tests/test_etc_control.py tests/test_release_package_contract.py` mit **42 Tests** sowie gezieltes Ruff, Format- und Diff-Check. Live bestätigt: Cue-Metadaten lesen sowie Cue 21 und 22 mit Eos-Fire-Event und aktivem Cue-Readback auslösen; die Oberfläche zeigte Blind Cue 22. Die vollständige Suite und alle Release-Akzeptanzprüfungen wurden für diesen Delta-Stand noch nicht neu ausgeführt. Der Kanaltest deckt zudem einen Showwechsel zwischen Steuerbefehl und Rücklesen ab; in diesem Fall wird keine Antwort aus der neuen Show als Bestätigung ausgegeben.

Der vollständige lokale KiraBridge-Lauf wurde versehentlich parallel zu einem zweiten vollständigen Lauf gestartet und anschließend abgebrochen; er ist daher kein gültiger Gesamtnachweis. Der dabei sichtbare Fehler in `tests/test_acp_client.py::test_opencode_acp_adapter_wrong_session_is_unknown` ließ sich nach Beenden des konkurrierenden Laufs nicht reproduzieren; der Test bestand allein. Der vollständige Suite-Lauf und die Release-Akzeptanz bleiben offen.

Der erste GitHub-Verify-Lauf endete vor den Tests bei repositoryweitem Ruff (`208` vorhandene Findings, überwiegend in unberührten Dateien des Release-Zweigs). Die neuen ETC-Dateien bestehen ihre gezielten Ruff-Prüfungen; auch der geänderte ETC-Abschnitt in `mcp_gateway/server.py` meldet keine Findings. Der Draft-PR zielt auf `release/family-20261216` und enthält nur die acht ETC-/Release-Dateien. Bis repositoryweite Pflichtprüfungen und Paketabnahme grün sind, wird RC90 nicht gebaut oder installiert.

## Quellen

- [ETC Eos OSC Setup](https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/Eos_OSC_Setup.htm)
- [ETC OSC Eos Control](https://www.etcconnect.com/webdocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Eos_Control.htm)
- [ETC OSC-Integration: Ping und Rückmeldung](https://raw.githubusercontent.com/ETCLabs/EosSyncLib/master/Eos%20Integration%20via%20OSC.pdf)
- [ETC OSC Get: Cue-Metadaten und Cue-Parts](https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Third-Party_Integration/OSC_Get.htm)
- [ETC OSC Eos Control: Cue-Auswahl und -Wiedergabe](https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/22_Show_Control/08_OSC/Using_OSC_with_Eos/OSC_Eos_Control.htm)
