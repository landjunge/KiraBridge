# Explizite Steuerung beobachteter Claude-App-Dialoge

Der RC97-Entwicklungsstand erkennt über `session.read` den Claude-Code-Dialog
für App-Zugriff und den vollständigen Ordnerdialog „Trust this folder?“.
Bei der Ordnerauswahl müssen der absolute Pfad, der Sicherheitshinweis,
der Hilfelink, die beiden Optionen und die aktuelle Markierung sichtbar sein.
Bei einem Wechsel des Pfads bleibt das Ergebnis einer Navigation unbestätigt.
Die Auswahl eines Ordners erlaubt noch keine Ausführung.

`session.input` mit `intent=claude_dialog` erfordert die genaue sichtbare
Terminal-ID, Shell-/Agent-PID, den frischen `expected_cursor`,
`expected_dialog_title`, `expected_dialog_option` und genau eine Taste. `up`
und `down` setzen `submit=false`; eine Bestätigung mit `enter` erfordert
`submit=true` und einen neuen, tatsächlich beobachteten Cursor sowie die
passende ausgewählte Option. Beispiel (nur Auswahl bewegen, keine Bestätigung):

```json
{"pane_id":"terminal:123:ttys003","expected_pid":123,"expected_agent_pid":456,
 "expected_cursor":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
 "intent":"claude_dialog","expected_dialog_title":"Claude wants to use Mail",
 "expected_dialog_option":"Deny, and tell Claude what to do differently",
 "key":"down","submit":false}
```

Keine automatische Zustimmung: Die Bridge entscheidet nicht, ob die App-Freigabe
angemessen ist. Der aufrufende Benutzer/Agent muss die konkrete, sichtbare Auswahl
autorisiert haben. Bestehende KiraBridge- und Betriebssystem-Rechte gelten weiter.
Bei Navigation wird anschließend geprüft, ob ausschließlich die erwartete Auswahl
geändert wurde. Eine gesendete Bestätigung belegt weder eine Freigabe noch eine
Ausführung. Unklare Ausgänge werden nicht erneut gesendet. Keine generische
Pfeiltastensteuerung für ungebundene Terminals.

Die gezielten Tests verwenden einen aufgenommenen Dialogaufbau mit simuliertem
Transport, keinen echten Zugriff und keine Produktivinstallation.
