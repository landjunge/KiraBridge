# ChatGPT-Rückkanal einrichten und reparieren

Nach Installation oder Update in **KiraBridge → Übersicht → Sprachassistenten** die Karte **ChatGPT · Browser** oder **ChatGPT · Desktop-App** wählen. **Rückkanal prüfen** öffnet die gemeinsame Hilfe. **Einrichtung und Reparatur** ist auch direkt unter den Karten erreichbar. In der optionalen Showbox-Aktivhilfe lässt sich **ChatGPT-Rückkanal** auswählen. Ältere Versionen zeigen nur den gemeinsamen Bereich unter den Sprachassistenten.

## Vorhandenen Kanal prüfen

1. Anschluss abgleichen. Für den Mac nur das Mac-Plugin verwenden. Debian hat einen eigenen Sender und eigene Abos. Ein bestätigter Text- oder Sprachzugriff sagt nichts über Ereignisse aus.
2. **Verbindung erneut prüfen** liest den aktuellen Zustand. Bei aktivem Dauerabo die Endung im Zielchat vergleichen und die Bindung behalten. Nach einer Unterbrechung prüft der Sender denselben Callback automatisch erneut. Diese technische Prüfung sendet keine weitere Empfangsprobe.
3. Bei laufender Kopplung am angezeigten Schritt fortfahren. Ein abgelaufenes Abo im selben Chat erneuern lassen. Bei einer offenen Probe den Eingang abwarten. Bei falschem oder unklarem Ziel weder senden noch lösen. **Lokale Kopplung lösen** stoppt nach Bestätigung die zugehörigen Zielabos. Aufgaben-Abos bleiben getrennt.

## Einmalige Einrichtung

1. Nur im ungekoppelten Zustand **Weckruf einrichten** wählen. Den richtigen Cloud-Chat öffnen. In der Desktop-App muss die Aufgabe in der Cloud ausgeführt werden. Im normalen Webbrowser die Desktop-App bei Bedarf selbst öffnen. Die Karten öffnen keine beliebige letzte Unterhaltung als freigegebenes Ziel.
2. Im Zielchat das passende Plugin auswählen. Die vorbereitete Nachricht einmal kopieren und absenden. Sie enthält die lokale Kopplungs-ID. Der ChatGPT-Host abonniert `kirabridge.kira.completion` mit dieser ID als `task_id`. Eine ältere reine Probe über `kirabridge.channel.probe` berechtigt zu keinen Agentenantworten. Nie beide Ereignisse für dieselbe ID abonnieren.
3. Erst nach signierter Callback-Prüfung erscheint das Abo. Die letzten zehn Zeichen im Chat vergleichen, genau diesen Eintrag wählen, der angezeigten Verwendung zustimmen und **Empfangsprobe senden** einmal drücken.
4. Eine tatsächlich empfangene Nachricht enthält einen achtstelligen Code. Der Empfänger quittiert mit `completion_chat_receipt` und den gelieferten Werten für Ereignis, Kopplung, Abo und Token. Token und Herkunftsnachweis bleiben privat. Nur den sichtbaren Code aus genau diesem Chat in KiraBridge eingeben. Erst die gebundene Quittung und der richtige Code bestätigen den Empfang. Nur **Dauerabo aktiv** bestätigt zusätzlich den Weckkanal.

## Wenn der Weg stockt

* **Kein Anschluss** — vorhandene [Plugin-Einrichtung](CHATGPT.md) und [Events-Dienste](../integrations/chat-events/README.md) prüfen. Konsole, Fassade und Sender müssen zum selben privaten Journal und zur selben Bridge gehören. Die Konsole benötigt für ChatGPT `task.read`, für Agentenantworten auch `team.read`. Kein Zurücksetzen des Tunnels.
* **Sender fehlt** — unter macOS mit `launchctl print gui/$(id -u)/com.kirabridge.chat-events` lokal prüfen, ob der Sender geladen ist. Die HTTP-Fassade mit der Endung `-http` allein genügt nicht. Bei fehlendem Sender vor dem Laden den installierten Dienst, den Freigabestatus, den Journalpfad und offene Zustellungen prüfen. Einen laufenden Dienst nicht duplizieren. Nach der Wiederherstellung den Status in der Übersicht erneut lesen.
* **Kein Zielabo** — nach Plugin-Änderungen die Werkzeuge neu einlesen. Freigabe für Ereignisaufgaben und Cloud-Ausführung prüfen. Laut [OpenAI-Dokumentation zu MCP Events](https://developers.openai.com/plugins/build/mcp-events) erstellt der Host das Abo. `events/list` allein beweist diese Fähigkeit nicht. Meldet der Chat keine Abo-Funktion, in diesem Chat keine Probe auslösen. Ein anderer Chat oder Dot braucht eine eigene Zielentscheidung.
* **Quittung fehlt** — auch HTTP-Erfolg belegt nur den Webhook. Keine Wiederholung auf Verdacht. Die Eingabe des Codes erscheint erst nach der gebundenen Quittung. Den Code niemals aus dem lokalen Journal übernehmen.
