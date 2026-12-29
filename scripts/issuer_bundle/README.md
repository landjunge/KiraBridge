# Lokaler macOS-Einmaloperator

Der feste Einstieg ist `/Library/PrivilegedHelperTools/com.kirabridge.issuer/issue issue kiros TASK_ID`.
Er verlangt eine echte Pipe für stdout, effektive UID 0 und die vorhandene lokale
Issuer-Bindung. Er installiert keinen Dienst, erzeugt kein neues Pairing und
bietet keine allgemeine Signierfunktion. Der native Start setzt das Arbeitsverzeichnis
auf `/` und ersetzt die Umgebung vor dem Aufruf des eingefrorenen Operators.

## Privater Offline-Build

Aus der KiraBridge-Quellwurzel mit lokal bereitgestelltem CPython 3.11,
PyInstaller 6.22.2 und den KiraBridge-Abhängigkeiten arbeiten. BUILD ist ein
neuer absoluter Pfad außerhalb von Git in einem privaten Verzeichnis.
ALLPASS ist der bereits geprüfte lokale 4AllPass-Quellbaum. Keine Downloads.

```sh
umask 077
"$PYTHON" -I -B scripts/issuer_bundle/build.py "$BUILD" "$ALLPASS"
"$PYTHON" -I -B scripts/issuer_bundle/audit.py "$BUILD/bundle"
```

Der zweite Schritt prüft Signaturen, Mach-O-Ladepfade, interne Links,
Importgrenzen und die Ablehnung unzulässiger Aufrufe. Er erzeugt
`issuer.tar` und `audit.json`. Nur den separat geprüften SHA-256-Wert des
freigegebenen Builds als DIGEST übernehmen. Die Signaturen sind lokal und
ad hoc, ohne Developer-ID oder Notarisierung.

## Installation und Rückweg

Die folgenden Befehle zeigen standardmäßig nur den jeweiligen Plan an.

```sh
"$PYTHON" -I -B scripts/issuer_bundle/install.py --install "$BUILD/issuer.tar" --sha256 "$DIGEST"
"$PYTHON" -I -B scripts/issuer_bundle/install.py --retire --sha256 "$DIGEST"
```

Zur ausdrücklich autorisierten Ausführung genau des gewünschten Plans
`--approve` für den macOS-Dialog oder `--approve-terminal` im persönlichen
sichtbaren Terminal ergänzen. Das Python-Skript selbst immer als regulärer
Benutzer ausführen. Die privilegierte Aktion verwendet ausschließlich
Systemwerkzeuge. Die Installation prüft die private root-eigene Kopie vor
dem Entpacken, entfernt geerbte ACLs und veröffentlicht das Paket erst am
Ende. Eine vorhandene Installation bleibt unangetastet. Der Rückweg verschiebt
ausschließlich ein Paket mit dem passenden Installationsbeleg in ein privates
root-eigenes Verzeichnis. Identität, Policy und Datenbank bleiben erhalten.

Die vorhandene Policy muss unter dem absoluten kanonischen Pfad gebunden
sein. Ein Symlink in diesem Pfad wird abgelehnt. Die tatsächliche Bindung,
der Zugriff des gesonderten Worker-Kontos und die laufende Task-Zulassung
werden erst beim autorisierten Einsatz durch den bestehenden Operator geprüft.
