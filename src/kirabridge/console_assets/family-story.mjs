// One chapter per product. The final question leads into the next app without launching it.
const chapters = {
  kirabridge: [
    ["Warum gibt es KiraBridge?", "Du beschreibst ein Ziel. Über KiraBridge kann ChatGPT freigegebene Schritte auf deinem Rechner ausführen."],
    ["Was bringt mir Sprache?", "Du kannst beim Arbeiten frei formulieren. Ob gesprochen oder getippt, für dieselbe Aktion gelten dieselben Rechte."],
    ["Was kann ich ausprobieren?", "Verbinde KiraBridge mit ChatGPT und frage: Welche Apps sind verfügbar? Prüfe die angebotenen Aktionen."],
    ["App oder Webseite?", "Eine App braucht passende Aktionen und Systemrechte. Die Webkonsole zeigt dir Dienste und Anfragen. Ein Browser-Tab braucht eigene Steuerungsmöglichkeiten."],
    ["Was macht die Server-Version?", "Sie führt freigegebene Aufgaben auf dem Server aus. Dort findest du andere Dateien und Dienste als auf deinem Mac."],
    ["Warum zweimal MCP?", "Jede ChatGPT-Verbindung führt zu einem eigenen Endpunkt mit eigenen Freigaben. Wähle lokal für den Mac und den Server für dessen Dienste."],
    ["Wo bleibt mein Auftrag?", "Öffne ThreadDesk und halte Ziel und Ergebnis in einem Thread fest. So findest du morgen den Anschluss."]
  ],
  threaddesk: [
    ["Warum ThreadDesk?", "Damit dein Auftrag aus KiraBridge und das Ergebnis zusammenbleiben. Ein Thread sammelt Ziel, Notizen und offene Fragen."],
    ["Wie fange ich an?", "Lege einen Thread an. Schreib hinein, woran du erkennst, dass dein Auftrag erledigt ist."],
    ["Ist eine Aufgabe schon ein Start?", "Ein Eintrag beschreibt die Arbeit. Erst die Rückmeldung der ausführenden Sitzung zeigt, ob sie begonnen hat."],
    ["Was passiert mit dem Ergebnis?", "Füge Ergebnis und Beleg demselben Thread hinzu. Vergleiche beides mit deinem Ziel, bevor du abschließt."],
    ["Wer macht weiter?", "Öffne KirOS und wähle für den nächsten Schritt ein Team. Der Thread bleibt dein Bezugspunkt."]
  ],
  kiros: [
    ["Warum ein Team?", "In KirOS siehst du mehrere Terminalsitzungen zusammen. Teile etwa den Bau und die Prüfung eines Entwurfs auf."],
    ["Wer übernimmt den Auftrag?", "Wähle ein Team und prüfe die aktive Sitzung. Gib ihr das Ziel aus ThreadDesk und einen klaren Arbeitsbereich."],
    ["Woran erkenne ich Fortschritt?", "Lies die Ausgabe der Sitzung. Vergleiche den tatsächlichen Arbeitsschritt mit dem Auftrag."],
    ["Was darf das Team kosten?", "Öffne TollGate und prüfe vor dem nächsten Modellaufruf, welche Grenzen gelten."]
  ],
  tollgate: [
    ["Warum TollGate?", "Modellaufrufe eines Teams können sich summieren. TollGate begrenzt Anfragen, die über dieses Gateway laufen."],
    ["Was prüfe ich zuerst?", "Sieh nach, welcher Anbieter eingerichtet ist. Prüfe Budget und Schleifengrenze für die geplante Arbeit."],
    ["Warum stoppt eine Anfrage?", "Vergleiche den Anbieterstatus und die bisherige Nutzung mit den Grenzen. Ein Stopp kann dein Budget schützen."],
    ["Wohin mit dem Schlüssel?", "Öffne 4AllPass. Ein Zugang gehört in den Tresor und nicht in den Auftragstext."]
  ],
  "4allpass": [
    ["Warum ein Tresor?", "In 4AllPass bewahrst du Logins und API-Schlüssel verschlüsselt auf. Im Team kannst du den Zweck ohne den Schlüssel beschreiben."],
    ["Wie finde ich den Zugang?", "Entsperre deinen Tresor und suche unter Einträge nach dem Namen des Dienstes."],
    ["Darf ein Agent ihn lesen?", "Ein Eintrag allein gibt keinem Agenten Zugriff. Prüfe die Freigabe für den konkreten Zweck."],
    ["Wer hat wem Rechte gegeben?", "Öffne Agent Authority, um vorhandene Nachweise einer Weitergabe zu prüfen."]
  ],
  "agent-authority": [
    ["Warum Agent Authority?", "Du kannst anhand vorhandener Belege verfolgen, wer einem Agenten welche Rechte weitergegeben hat."],
    ["Was suche ich im Beleg?", "Vergleiche Absender, Empfänger und Umfang mit dem Auftrag. Passt das Recht zur vorgesehenen Aufgabe?"],
    ["Kann ich hier Rechte erteilen?", "Agent Authority beobachtet die Weitergabe. Ändere eine Freigabe im jeweils zuständigen Werkzeug."],
    ["Was gehört noch zur Family?", "Mit BlockDesign skizzierst du Oberflächen. Kira Audio MIDI Studio organisiert deine Bühnenshow. KirasShowbox zeigt animierte Szenen."],
    ["Wo geht es weiter?", "Für einen Entwurf öffne BlockDesign. Für einen neuen Auftrag kehre zu KiraBridge zurück."]
  ],
  blockdesign: [
    ["Wie wird aus einer Idee ein Entwurf?", "Öffne in BlockDesign MySpace für deine Projekte. In der Mitte bearbeitest du die Anordnung der Boxen."],
    ["Was gehört auf welche Ebene?", "Wähle oben 1, 2 oder 3. Beginne mit großen Flächen auf der ersten Ebene und ergänze Details auf der nächsten."],
    ["Wie prüfe ich die Gestaltung?", "Wechsle von Struktur zu Design. Mit dem Zoom prüfst du, wie die Abstände wirken."],
    ["Wo finde ich ältere Entwürfe?", "Öffne die Historie in MySpace. Sie liegt lokal auf demselben Datenträger und ersetzt keine Sicherung."],
    ["Was kommt nach dem Entwurf?", "In Kira Audio MIDI Studio geht es um ein anderes Zusammenspiel. Dort planst du den Ablauf deiner Show."]
  ],
  kams: [
    ["Was bereite ich im Studio vor?", "Kira Audio MIDI Studio verbindet Showplanung, Mixer und Patchbay. Beginne mit der Ansicht Show."],
    ["Wie strukturiere ich ein Set?", "Ordne deine Songs für den Auftritt. Vergleiche die Reihenfolge mit deinem Ablaufplan."],
    ["Was prüfe ich vor der Probe?", "Wähle den richtigen Mixer. Prüfe in der Patchbay, welche Quelle zu welchem Ziel gehört, bevor du Geräte steuerst."],
    ["Wie sichere ich die Planung?", "Wähle in Show den Befehl „Show als JSON exportieren“. Bewahre die Datei zusammen mit deinen Produktionsunterlagen auf."],
    ["Wie erzähle ich das visuell?", "Öffne KirasShowbox. Dort kannst du animierte Szenen in der Vorschau prüfen."]
  ],
  kirasshowbox: [
    ["Wie funktioniert KirasShowbox?", "Zwei Bühnen teilen eine Uhr. Die Frage startet auf einer Seite, der Lichtpuls übergibt die Antwort an die andere."],
    ["Wo suche ich eine Szene?", "Wähle im Showbox Market eine Kampagne. Prüfe die Ziel-App und öffne die Vorschau."],
    ["Wie sehe ich ein anderes Thema?", "Wähle unter der Bühne eine Show. Die Pfeiltasten der Leiste wechseln Fragen, Next Show wechselt die ganze Folge."],
    ["Wie beginnt die Reise neu?", "Wähle KiraBridge in der Family-Vorschau. Dort beginnt die Geschichte mit einer gesprochenen Aufgabe."]
  ]
};
const guides = {
  kirabridge: [
    ["Protokoll sichern",
      ["Was ist das Protokoll?", "Öffne „Protokoll ↗“. Hier kannst du nachlesen, welche Kommunikation, Antworten und Fehler KiraBridge erfasst hat."],
      ["Wie finde ich einen Fehler?", "Drücke Anhalten. Wähle den Filter Fehler und lade bei Bedarf ältere Einträge nach. Vergleiche Uhrzeit und Auftrag."],
      ["Wie speichere ich die Auswahl?", "Klicke „Auswahl speichern …“. Wähle auf dem Mac den Speicherort für die Textdatei. Sie enthält die geladenen Einträge des Filters."],
      ["Darf ich die Datei weitergeben?", "Prüfe sie vorher auf private Nachrichten und vertrauliche Eingaben. Mit Fortsetzen kehrst du zur Live-Ansicht zurück."]],
    ["App-Karten & Webseiten",
      ["Was zeigt eine App-Karte?", "Eine Karte beschreibt eine konkrete Aktion. Sie hilft der KI, passende Eingaben und die erwartete Wirkung zu kennen."],
      ["Wie finde ich die richtige Karte?", "Öffne App-Karten. Suche etwa „Notiz Text lesen“. Grenze die Treffer über App und Wirkung ein."],
      ["Wie nutze ich den Treffer?", "Prüfe Ziel, Eingaben und Wirkung. Führe die Aktion erst aus, wenn die Berechtigung vorliegt und die Vorschau passt."],
      ["Was wäre eine Webseiten-Schablone?", "Sie beschreibt, wo etwa Suche und Ergebnis auf einer bestimmten Seite liegen. Nach einem Umbau können diese Ziele veraltet sein."],
      ["Kann ich jede Webseite steuern?", "Nein. Prüfe den verfügbaren Browserzugang und die passende Aktion. Eine Beschreibung allein gibt der KI keinen Zugriff."]]
  ],
  threaddesk: [
    ["Von der Idee zum Wissen",
      ["Womit beginne ich?", "Wähle Neu, benenne den Thread und klicke Anlegen. Beschreibe die Idee und das gewünschte Ergebnis."],
      ["Wie wird daraus ein Auftrag?", "Halte im Whiteboard fest, wer was prüfen soll. Beispiel: Lina prüft die mobile Ansicht und liefert ein Bildschirmfoto."],
      ["Wohin mit der Antwort?", "Hänge die Rückmeldung an. Notiere daneben, ob das Ergebnis die vereinbarten Kriterien erfüllt."],
      ["Wie sichere ich die Entscheidung?", "Schreibe die Entscheidung mit Begründung auf und speichere einen Zwischenstand. So bleibt der frühere Stand auffindbar."],
      ["Was davon brauche ich später?", "Übernimm wiederverwendbare Erkenntnisse in den Wissenspool. Verweise auf den Thread mit dem ursprünglichen Beleg."]]
  ],
  kiros: [
    ["Team oder Einzelmodus",
      ["Wie lege ich ein Team an?", "Öffne das Teammenü und wähle Neues Team. Vergib einen Namen und ergänze bei Bedarf die ThreadDesk-Verknüpfung."],
      ["Wie verteile ich die Rollen?", "Wähle Worker hinzufügen. Lege CLI, Modell und Rolle fest. Speichere das Team und prüfe seine Mitglieder."],
      ["Geht das auch allein?", "Wähle Einzelmodus und Worker hinzufügen. Richte eine CLI ein und starte eine Sitzung. Dafür brauchst du keinen Koordinator."],
      ["Wofür steht H?", "Ein Hausmeister soll Pflegeaufgaben übernehmen, etwa offene Punkte sichten. In dieser Seitenleiste ist H noch keiner aktiven Rolle zugeordnet."]],
    ["Social Media mit Freigabe",
      ["Wie spezialisiere ich einen Worker?", "Gib ihm einen klaren Auftrag, etwa „Entwirf einen Beitrag für unser Konzert“. Lege Zielgruppe, Kanal und Ton fest."],
      ["Was bekommt der Worker?", "Verlinke die freigegebenen Fakten im Thread. Fordere zuerst nur einen Entwurf an. Halte die genaue Fassung dort fest."],
      ["Wann darf der Beitrag raus?", "Bestätige Text, Zielkonto und Zeitpunkt ausdrücklich. Sende selbst oder nutze einen eingerichteten, berechtigten Kanal."],
      ["Wie belege ich die Veröffentlichung?", "Prüfe den Beitrag am Ziel. Hänge Link, Zeitpunkt und Freigabe an den Thread an. Bei unklarem Ausgang prüfe vor erneutem Senden."]]
  ],
  tollgate: [["Kosten verstehen",
    ["Wo sehe ich die Kosten?", "Öffne Kosten und wähle Tag oder Monat. Vergleiche die Anbieter im gleichen Zeitraum."],
    ["Ist unbekannt gleich kostenlos?", "Nein. Unterscheide feste, geschätzte und unbekannte Beträge. Prüfe bei Lücken die Anbieterdaten."],
    ["Was vergleiche ich als Nächstes?", "Öffne Verbrauch und Budget. Prüfe, wie viel Spielraum für die nächste Aufgabe bleibt."]]],
  "agent-authority": [["Eine Kette prüfen",
    ["Kann ich gefahrlos üben?", "Wähle die Beispieldaten mit 50 Agenten. Sie zeigen eine synthetische Kette."],
    ["Wie finde ich eine Person?", "Öffne die Suche mit ⌘F. Wähle einen Treffer und markiere den zugehörigen Knoten."],
    ["Wo sehe ich die Details?", "Öffne den Inspector mit ⌘I. Prüfe den Nachweis und vergleiche ihn mit der erwarteten Weitergabe."]]],
  "4allpass": [["Zugang wiederfinden",
    ["Welchen Eintrag brauche ich?", "Öffne Einträge. Grenze die Suche nach Art ein, etwa Login oder Token."],
    ["Wie prüfe ich den Treffer?", "Wähle die Zeile. Vergleiche Dienst und Benutzername in Details, bevor du etwas kopierst."],
    ["Was mache ich danach?", "Markiere häufig benötigte Einträge als Favoriten. Sperre den Tresor, sobald du fertig bist."]]],
  blockdesign: [["Feinschliff",["Wie ändere ich das Raster?", "Schalte das Raster ein. Verfeinere es für kleine Abstände oder vergröbere es für das Grundgerüst."],["Wie korrigiere ich einen Schritt?", "Nutze Rückgängig oder Wiederholen. H zeigt die Tastaturhilfe."]]],
  kams: [["Show prüfen",["Wo überprüfe ich die Szenen?", "Öffne Show und wähle Szenen. Vergleiche die Namen mit deinem Ablaufplan."],["Wie kontrolliere ich die Zuordnung?", "Wechsle zu Makros und prüfe die Schritte vor dem Auftritt. Die Einführung sendet keine Gerätebefehle."]]],
  kirasshowbox: [["Regie",["Was verändert Shuffle?", "Es wählt die nächste Show zufällig aus. Die Fragen innerhalb einer Show bleiben geordnet."],["Wann hält die Show an?", "Schalte Autoplay aus, damit die letzte Antwort stehen bleibt. Pause hält die aktuelle Frage sofort an."]]]
};

const labs = {
  kirabridge: ["Welche Verbindung ist richtig?", "Frage zuerst nach dem Zielrechner. Vergleiche dessen Namen mit dem Gerät, auf dem du arbeiten willst."],
  threaddesk: ["Was fehlt zur Abnahme?", "Schreibe in den Thread, was du erwartet hast und was du tatsächlich beobachten konntest."],
  kiros: ["Wie vermeide ich Doppelarbeit?", "Gib einer Sitzung die Änderung und einer zweiten nur die Prüfung desselben Stands."],
  tollgate: ["Wie behalte ich den Überblick?", "Vergleiche die Nutzung vor und nach einem ohnehin geplanten Aufruf."],
  "4allpass": ["Wie teile ich eine Aufgabe sicher?", "Beschreibe den Dienst und das Ziel. Lass den geheimen Wert im Tresor."],
  "agent-authority": ["Was, wenn ein Beleg fehlt?", "Markiere die Weitergabe als ungeklärt und prüfe die Quelle, bevor du sie bestätigst."]
};
const products = Object.keys(chapters);
const feedRoot = "https://raw.githubusercontent.com/landjunge/KirasShowbox/main/stories/";
const validText = (s, max) => typeof s === "string" && s.trim() && s.length <= max &&
  !/[<>\x00-\x1f\u202a-\u202e\u2066-\u2069]/u.test(s);
const exact = (obj, keys) => obj && Object.keys(obj).sort().join() === keys;

// Text pairs are the only assets. Never resolve a URL, script, markup or style from a pack.
export function validPack(pack, app, locale) {
  const ids = new Set(["intro", "lab","guide-0","guide-1"]);
  return products.includes(app) && exact(pack, "locale,product,schema,shows,version") &&
    pack.schema === 1 && pack.product === app && pack.locale === locale &&
    Number.isSafeInteger(pack.version) && pack.version > 0 &&
    Array.isArray(pack.shows) && pack.shows.length <= 12 && pack.shows.every(show => {
      if (!exact(show, "id,pairs,title,version") || typeof show.id !== "string" ||
          !/^[a-z][a-z0-9-]{1,39}$/.test(show.id) || ids.has(show.id) ||
          !Number.isSafeInteger(show.version) || show.version < 1 || !validText(show.title, 36)) return false;
      ids.add(show.id);
      return Array.isArray(show.pairs) && show.pairs.length > 0 && show.pairs.length <= 16 &&
        show.pairs.every(p => Array.isArray(p) && p.length === 2 && validText(p[0], 85) && validText(p[1], 210));
    });
}

async function download(win, url, signal) {
  const response = await win.fetch(url, { signal, redirect: "error", credentials: "omit",
    referrerPolicy: "no-referrer", cache: "no-cache" });
  if (!response.ok || +response.headers.get("content-length") > 65536) throw Error("pack");
  const reader = response.body.getReader();
  const bytes = new Uint8Array(65536);
  let length = 0;
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    if (length + value.length > bytes.length) { await reader.cancel(); throw Error("size"); }
    bytes.set(value, length);
    length += value.length;
  }
  return JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes.subarray(0,length)));
}

const keyFor = app => "family.story.v1." + app;
export function firstStory(app) {
  try { return !localStorage.getItem(keyFor(app) + ".seen"); } catch { return true; }
}

export function mountStory({app, side, locale, product, panel, node, button, listen, relay, onChapter, select}) {
  const win = panel.ownerDocument.defaultView;
  const key = keyFor(app);
  const lang = locale.startsWith("en") ? "en" : "de";
  const cacheKey = key + ".pack." + lang;
  const reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
  const other = side === "links" ? "rechts" : "links";
  const chapter = products.indexOf(app);
  const nextApp = products[(chapter + 1) % products.length];
  const read = k => { try { return JSON.parse(win.localStorage.getItem(k)); } catch { return null; } };
  const write = (k,v) => { try { win.localStorage.setItem(k, JSON.stringify(v)); } catch {} };
  const builtIn = [{id:"intro", title:"Family", pairs:chapters[app]},
    ...guides[app].map(([title,...pairs], i)=>({id:"guide-"+i,title,pairs})),
    ...(labs[app] ? [{id:"lab", title:"Zum Ausprobieren", pairs:[labs[app]]}] : [])];
  let pack = read(cacheKey);
  let shows = builtIn.concat(validPack(pack, app, lang) ? pack.shows : []);
  const source = Math.random().toString(36);
  const now = Date.now;
  const initial = {id:"intro", index:0, elapsed:0, at:now(), running:!reduced.matches, auto:!reduced.matches,
    tour:!!panel.closest(".showbox-family"), shuffle:false, revision:0, source:"", ended:false};
  const valid = s => s && Number.isSafeInteger(s.revision) && Number.isInteger(s.index) && s.index >= 0 &&
    Number.isFinite(s.at) && Number.isFinite(s.elapsed) && s.elapsed >= 0 &&
    shows.some(show => show.id === s.id && s.index < show.pairs.length);
  const stored = read(key);
  let state = valid(stored) ? stored : initial;
  if (reduced.matches && state.running) state = {...state,running:false,auto:false};
  const show = () => shows.find(item => item.id === state.id);
  const time = () => state.elapsed + (state.running ? Math.max(0, now() - state.at) : 0);
  let painted;
  let active = false, peer = 0, lastBeat = 0, timer, destroyed = false, lastRender = "";
  let channel;
  try { channel = new win.BroadcastChannel(key); } catch {}
  const send = data => {
    const message = {side, source, ...data};
    channel?.postMessage(message);
    win.dispatchEvent(new win.CustomEvent(key, {detail:message}));
  };
  function accept(s) {
    if (!valid(s) || s.revision < state.revision ||
        (s.revision === state.revision && s.source <= state.source)) return;
    state = s;
    render();
  }
  function receive(m) {
    if (!m || m.source === source) return;
    if (m.side === other && m.visible !== undefined) peer = m.visible ? now() : 0;
    if (m.pack) install(m.pack);
    if (m.state) accept(m.state);
    if (m.hello && active) send({visible:true, state, pack});
    if (m.films && active) select("films",false);
    if (m.open) { if (m.chapter) onChapter?.(); select("story", false); }

  }
  if (channel) channel.onmessage = event => receive(event.data);
  listen(win, key, event => receive(event.detail));
  listen(win, "storage", e => {
    if (e.key === key) accept(read(key));
    if (e.key === cacheKey) install(read(cacheKey));
  });
  function commit(change) {
    state = {...state, elapsed:time(), at:now(), ...change, revision:state.revision+1, source};
    write(key, state);
    send({state});
    render();
  }
  function go(index, id=state.id, running=state.running) {
    commit({id,index,elapsed:0,running,ended:false});
  }
  function advance() {
    const choices = shows.filter(s => s.id !== state.id);
    const target = state.shuffle ? choices[Math.floor(Math.random()*choices.length)] :
      shows[(shows.indexOf(show())+1)%shows.length];
    go(0,target.id,true);
  }

  const shell = node("div","fs-story");
  shell.dataset.product = app;
  shell.dataset.side = side;
  const sky = node("canvas","fs-sky");
  sky.setAttribute("aria-hidden","true");
  const ctx = sky.getContext("2d");
  const brand = node("div","fs-brand",String(chapter+1).padStart(2,"0")+" / 09   ·   "+product);
  const title = node("div","fs-title");
  const copy = node("div","fs-copy");
  copy.setAttribute("aria-live","polite");
  const answer = node("div","fs-answer");
  const stage = node("div","fs-scene");
  const status = node("div","fs-status");
  const meter = node("progress","fs-meter");
  meter.setAttribute("aria-label","Fortschritt");
  const controls = node("div","fs-buttons");
  const modes = node("div","fs-buttons");
  const action = (label, tip, fn, parent=controls) => {
    const el = button(label,tip);
    listen(el,"click",fn);
    parent.append(el);
    return el;
  };
  const back = action("‹","Vorige Frage",()=>go(Math.max(0,state.index-1)));
  action("■","Stopp",()=>go(0,state.id,false));
  const play = action("▶","Start",()=>state.ended ? go(0,state.id,true) : commit({running:!state.running}));
  action("›","Nächste Frage",()=>state.index+1 < show().pairs.length ? go(state.index+1) : finish(false));
  action("Next Show","Next Show",advance);
  const shuffle = action("Shuffle","Shuffle",()=>commit({shuffle:!state.shuffle}),modes);
  const auto = action("Autoplay","Autoplay",()=>commit({auto:!state.auto}),modes);
  stage.append(sky,brand,title,copy,answer);
  const topics = node("select","fs-topics");
  topics.setAttribute("aria-label","Thema wählen");
  listen(topics,"change",()=>go(0,topics.value,true));
  const route = node("div","fs-route");
  const names = ["KiraBridge","ThreadDesk","KirOS","TollGate","4AllPass","Agent Authority","BlockDesign","Kira Audio MIDI Studio","KirasShowbox"];
  route.textContent = "Danach   →   "+names[(chapter+1)%names.length];
  const steps = node("div","fs-steps");
  steps.setAttribute("aria-label","Family-Kapitel "+(chapter+1)+" von 9");
  names.forEach((name,i)=>{
    const step=node("span",i===chapter?"fs-current":"");
    step.title=name;
    steps.append(step);
  });
  shell.append(stage,meter,status,controls,modes,topics,steps,route);
  panel.append(shell);

  // The host can exchange only the incoming/outgoing chapter marker.
  const pass = async op => {
    try {
      const bridge = win.webkit?.messageHandlers?.storyChapter;
      if (bridge) return await bridge.postMessage(op);
      if (panel.closest(".fs-intro") && ["127.0.0.1","localhost"].includes(win.location.hostname)) {
        const response = await win.fetch("/api/story-chapter",{method:"POST",headers:{"X-Story":op},
          credentials:"omit",referrerPolicy:"no-referrer",redirect:"error"});
        if(response.ok) return await response.text();
      }
      if (win.__TAURI_INTERNALS__) return await win.__TAURI_INTERNALS__.invoke("story_chapter",{op});
    } catch { return false; }
    if (op === "complete") write(keyFor(nextApp)+".token",String(now()));
    return read(key+".token");
  };

  async function checkChapter() {
    const token = await pass("read");
    if (destroyed || !token || typeof token !== "string" || token === state.token) return;
    onChapter?.();
    select("story",false);
    send({open:true,chapter:true});
    commit({id:"intro", index:0, elapsed:0, running:!reduced.matches, suspended:false, ended:false, completed:false, token});
  }
  listen(win,"focus",checkChapter);
  void checkChapter();
  function finish(automatic) {
    if (state.id === "intro" && !state.ended && !state.completed) {
      void pass("complete");
      commit({completed:true});
    }
    if (automatic && state.auto && state.tour && !state.shuffle && show()===shows.at(-1)) {
      commit({running:false,ended:true,tour:false});
      select("films",false);
      send({films:true});
    } else if (automatic && state.auto) advance();
    else commit({running:false,ended:true,elapsed:duration()});
  }
  const duration = () => 4800 + show().pairs[state.index][1].length*61;
  const paired = () => now()-peer < 1600;
  function paint(t, reverse, q, reveal) {
    const w=sky.clientWidth, h=sky.clientHeight;
    if (!w || !h) return;
    const scale=Math.min(2,win.devicePixelRatio || 1);
    if (sky.width!==Math.round(w*scale) || sky.height!==Math.round(h*scale)) {
      sky.width=Math.round(w*scale); sky.height=Math.round(h*scale);
    }
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.clearRect(0,0,w,h);
    const ink=win.getComputedStyle(shell).getPropertyValue("--beam");
    ctx.fillStyle=ink;
    ctx.font="11px monospace";
    for (let i=0;i<w/13;i++) {
      const y=(i*i*73+t*(.023+.009*(i%5)))%(h+140);
      for (let j=0;j<10;j++) {
        ctx.globalAlpha=(1-j/10)*(y-j*13<h*.36 ? .49:.10);
        ctx.fillText("01+×∴⋮"[Math.floor(i*7+j+y/28)%6],i*13,y-j*13);
      }
    }
    ctx.save();
    ctx.globalAlpha=1;
    ctx.translate(w/2,Math.min(96,h*.29));
    if(reverse) ctx.scale(-1,1);
    ctx.strokeStyle=ink;
    ctx.shadowColor=ink;
    // Phase-locked light ribbon converges on each receiver.
    ctx.save();
    for(let i=0;i<74;i++){
      const u=((i/74+t/4900)%1);
      const x=(u-.5)*w;
      const wave=Math.sin(u*11+t/650);
      const y=Math.sin(u*Math.PI*2)*wave*19;
      ctx.globalAlpha=.12+.48*(1-Math.abs(2*u-1));
      ctx.fillRect(x,y,1.5,1.5);
      ctx.fillRect(x,-y*.64,1,1);
    }
    ctx.restore();
    ctx.shadowBlur=9;
    for(let i=0;i<3;i++){
      const a=t*.001*(i===1?-1:1)+i*2;
      ctx.globalAlpha=.6-i*.12;
      ctx.beginPath(); ctx.arc(0,0,16+i*7,a,a+4.4); ctx.stroke();
    }
    const p=Math.max(0,Math.min(1,(t-(q?1450:2150))/700));
    const x=(q? p : p-1)*(w*.5-12);
    ctx.globalAlpha=1;
    ctx.lineWidth=2;
    ctx.beginPath(); ctx.moveTo(x-31,0);ctx.lineTo(x+7,0);
    ctx.moveTo(x-1,-8);ctx.lineTo(x+7,0);ctx.lineTo(x-1,8);ctx.stroke();
    if(reveal && !q) {ctx.beginPath();ctx.arc(0,0,4,0,Math.PI*2);ctx.fill();}
    ctx.restore();
  }
  function render() {
    if(!active || destroyed) return;
    const t=Math.min(time(),duration());
    const reverse=state.index%2===1, question=(side==="links")!==reverse;
    const solo=!paired(), reveal=reduced.matches || t>=2850;
    const [a,b]=show().pairs[state.index];
    const signature=[state.revision,state.source,solo,reveal,state.token,shows.length].join("/");
    if(signature!==lastRender){
      lastRender=signature;
      title.textContent=show().title+"   ·   "+(state.index+1)+" / "+show().pairs.length;
      const line = solo || question ? a : reveal ? b : "···";
      if (line !== copy.textContent) {
        copy.textContent=line;
        if(!reduced.matches && state.running && line !== "···") {
          copy.animate?.([{opacity:0,transform:"translateY(7px)",filter:"blur(3px)"},{opacity:1,transform:"none",filter:"none"}],{duration:380,easing:"ease-out"});
        }
      }
      copy.classList.toggle("fs-question",solo || question);
      answer.textContent=solo && reveal ? b : "";
      status.textContent=(state.ended?"Ende":state.running?"Läuft":"Pause")+" · "+
        (state.token && state.id==="intro" ? "Fortsetzung" : solo?"Solo":question?"Frage":"Antwort")+" · "+shows.length+" Shows";
      if (topics.length !== shows.length || shows.some((s,i)=>topics.options[i]?.text !== s.title)) {
        topics.replaceChildren(...shows.map(s=>new win.Option(s.title,s.id)));
      }
      topics.value=state.id;
      back.disabled=state.index===0;
      play.textContent=state.running?"Ⅱ":"▶";
      play.title=state.running?"Pause":"Start";
      play.setAttribute("aria-label",play.title);
      for(const [el,label,on] of [[shuffle,"Shuffle",state.shuffle],[auto,"Autoplay",state.auto]]){
        el.setAttribute("aria-pressed",String(on));
        el.textContent=label+(on?" · An":" · Aus");
      }
    }
    meter.max=duration();meter.value=t;
    const frame = [reduced.matches?3000:t, reverse, question || solo, reveal,sky.clientWidth,sky.clientHeight].join();
    if (frame !== painted) {
      painted=frame;
      paint(reduced.matches?3000:t, reverse, question || solo, reveal);
    }
  }
  function tick() {
    const visible=panel.getClientRects().length>0 && !panel.ownerDocument.hidden && !panel.hidden;
    if(visible!==active){
      active=visible;
      if(active){
        accept(read(key));
        send({hello:true,visible:true,state});
        if(!state.source) commit({elapsed:0});
        write(key+".seen",true);
        refresh();
      } else {
        send({visible:false});
        if(state.running) commit({running:false,suspended:true});
      }
    }
    if(!active) return;
    if(state.suspended) commit({running:!reduced.matches,suspended:false});
    if(now()-lastBeat>500){ send({visible:true,state});lastBeat=now(); }
    if(state.running && time()>=duration() && (side==="links" || !paired())){
      if(state.index+1 < show().pairs.length) go(state.index+1);
      else finish(true);
    }
    render();
  }
  let refreshed=0;
  const abort = new AbortController();
  function install(data) {
    if (destroyed || !validPack(data,app,lang) || (validPack(pack,app,lang) && data.version<=pack.version)) return;
    if (shows.slice(builtIn.length).some(old=>data.shows.some(s=>s.id===old.id && (s.version<old.version || (s.version===old.version && JSON.stringify(s)!==JSON.stringify(old)))))) return;
    pack=data;
    write(cacheKey,pack);
    const list=builtIn.concat(pack.shows);
    if (!list.some(s=>s.id===state.id && state.index<s.pairs.length)) go(0,"intro",false);
    shows=list;
    send({pack});
    lastRender="";
    accept(read(key));
  }
  function refresh(){
    if(now()-refreshed<3600000 || (app==="4allpass" && !relay)) return;
    refreshed=now();
    const url=app==="4allpass" ? relay+"4allpass/story/"+lang+".json" : feedRoot+app+"/"+lang+".json";
    download(win,url,abort.signal).then(install).catch(()=>{ /* keep verified local pack */ });
  }
  listen(win,"online",()=>{refreshed=0;if(active)refresh();});
  listen(reduced,"change",()=>{if(reduced.matches)commit({running:false,auto:false});});
  listen(panel.ownerDocument,"visibilitychange",tick);
  listen(win,"pagehide",()=>{
    if(active && state.running) commit({running:false,suspended:true});
    active=false;
    send({visible:false});
  });
  timer=win.setInterval(()=>{tick();if(active)refresh();},50);
  return {
    start: !read(key+".tab."+side) || (valid(stored) && !stored.ended && read(key+".tab."+side)==="story"),
    previous: read(key+".tab."+side),
    select(name,broadcast){
      if(name==="story" || name==="films" || name==="program") write(key+".tab."+side,name);
      if(broadcast && name==="story") send({open:true});
      tick();
    },
    destroy(){
      destroyed=true;
      if(active)send({visible:false});
      if(active && state.running)commit({running:false,suspended:true});
      win.clearInterval(timer);channel?.close();abort.abort();
    }
  };
}

// Small hosts without a campaign player reuse the exact same timeline and controls.
export function mountPair(root,app,right) {
  const product = {blockdesign:"BlockDesign",kams:"Kira Audio MIDI Studio",kirasshowbox:"KirasShowbox"}[app];
  if (!product) throw Error("Unknown chapter");
  const scope = new AbortController();
  const listen = (target,event,fn)=>target.addEventListener(event,fn,{signal:scope.signal});
  const node = (tag,cls,text="")=>{
    const el=root.ownerDocument.createElement(tag);
    el.className=cls;
    el.textContent=text;
    return el;
  };
  const button = (text,label)=>{
    const el=node("button","sf-button",text);
    el.type="button";
    el.setAttribute("aria-label",label);
    el.title=label;
    return el;
  };
  root.classList.add("fs-pair");
  const hosts=["links","rechts"].map(()=>node("section","fs-slot"));
  if (right) {
    root.classList.remove("fs-pair");
    root.replaceChildren(hosts[0]);
    right.replaceChildren(hosts[1]);
  } else root.replaceChildren(...hosts);
  const controllers=hosts.map((panel,i)=>mountStory({app,side:i?"rechts":"links",product,locale:"de",panel,
    node,button,listen,onChapter:()=>{const box=root.closest("details");if(box)box.open=true;},select:()=>{}}));
  return ()=>{controllers.forEach(c=>c.destroy());scope.abort();root.replaceChildren();};
}

if (typeof document !== "undefined") {
  const box = document.querySelector("details.fs-intro[data-story]");
  if (box) {
    box.open = firstStory(box.dataset.story);
    const other=document.querySelector("details[data-answer]");
    if (other) {
      other.open=box.open;
      for (const [a,b] of [[box,other],[other,box]]) a.addEventListener("toggle",()=>{b.open=a.open;});
    }
    mountPair(box.querySelector("div"),box.dataset.story,other?.querySelector("div"));
  }
}
