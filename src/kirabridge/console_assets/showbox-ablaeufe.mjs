// 23 kurze Ablauf-Demos im Stil alter 64k-Intros. Kein Ton, keine Bilddateien, keine Logos:
// Anbieter und Produkte erscheinen nur als Text. Jede Szene besteht aus drei Schichten:
//   hinten  – langsame Gitterstruktur, 20 verschiedene (Gitterboden, Netz, Waben, Globus, ...)
//   mitte   – der konkrete Ablauf: Stationen, ein Datenpaket, Ergebnis
//   vorn    – schnelle Rasterbalken, Sinus-Scroller und Scanlines
// Gezeichnet wird mit demselben Vertrag wie die vorhandenen Szenen: draw(ctx, time 0..1) auf 512x512.
// Der Player ist createShowboxDemo aus showbox-demos.mjs; hier entsteht kein zweiter.

const S = 512;
const TAU = Math.PI * 2;
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const ease = v => { const t = clamp(v); return t * t * (3 - 2 * t); };

// Reihenfolge der Felder: id, Produkt, Titel, Text (Beschreibung für Bildunterschrift), Stationen, Ende, Hintergrund, Farbton
const RAW = [
  ['kb-agent', 'KiraBridge', 'Agent wählen', 'Du sprichst, KiraBridge reicht die Aufgabe an den passenden Agenten weiter.', ['Sprechen', 'Aufgabe', 'Agent', 'Ergebnis'], 'ok', 0, 320],
  ['kb-team', 'KiraBridge', 'Koordinator verteilt', 'Ein Koordinator verteilt Teilaufgaben an Worker und sammelt die Berichte ein.', ['Koordinator', 'Worker', 'Bericht'], 'ok', 1, 20],
  ['kb-antwort', 'KiraBridge', 'Antwort zuordnen', 'Eine Rückmeldung findet über den gemeinsamen Kanal zur richtigen Aufgabe zurück.', ['Rückmeldung', 'Kanal', 'Aufgabe'], 'ok', 2, 200],
  ['td-notiz', 'ThreadDesk', 'Notiz festhalten', 'Aus einer Notiz wird ein Thread, aus dem Thread ein Eintrag auf dem Whiteboard.', ['Notiz', 'Thread', 'Whiteboard'], 'ok', 3, 160],
  ['td-dateien', 'ThreadDesk', 'Dateien finden', 'Importierte Dateien landen im lokalen Index und sind danach durchsuchbar.', ['Import', 'Index', 'Suche'], 'ok', 4, 45],
  ['td-uebergabe', 'ThreadDesk', 'Übergabe und Rückgabe', 'Eine Aufgabe wird übergeben, ausgeführt und mit Ergebnis zurückgemeldet.', ['Übergabe', 'Arbeit', 'Rückgabe'], 'ok', 5, 280],
  ['td-papierkorb', 'ThreadDesk', 'Papierkorb', 'Ein versehentlich entfernter Thread lässt sich aus dem Papierkorb zurückholen.', ['Entfernt', 'Papierkorb', 'Zurück'], 'ok', 6, 5],
  ['td-backup', 'ThreadDesk', 'Backup', 'Ein portables Backup sichert Projektstand und Bibliothekskopien.', ['Projekt', 'Backup', 'Archiv'], 'ok', 7, 120],
  ['ap-import', '4AllPass', 'Browser-Import', 'Du wählst aus, was aus dem Browser kommt, prüfst es und übernimmst es in den Tresor.', ['Browser', 'Prüfen', 'Tresor'], 'ok', 8, 140],
  ['ap-autofill', '4AllPass', 'Autofill nach Wahl', 'Mit eingerichteter Erweiterung trägst du gespeicherte Zugangsdaten gezielt ein.', ['Tresor', 'Eintrag', 'Anmeldung'], 'ok', 9, 190],
  ['ap-backup', '4AllPass', 'Backup und Wiederherstellung', 'Das verschlüsselte Backup und das Wiederherstellungsmaterial werden getrennt aufbewahrt.', ['Tresor', 'Backup', 'Wiederherstellung'], 'ok', 10, 260],
  ['ap-zugriff', '4AllPass', 'Programmzugriff gesperrt', 'Programme kommen noch nicht an den Tresor. Auch nach „Erlauben“ wird die Anfrage abgewiesen.', ['Anfrage', 'Erlaubt', 'Gesperrt'], 'stop', 11, 100],
  ['tg-limit', 'TollGate', 'Limit prüfen', 'Jeder Aufruf über das Gateway wird gegen das Limit geprüft und erlaubt oder gestoppt.', ['Aufruf', 'Limit', 'Erlaubt'], 'ok', 12, 170],
  ['tg-schleife', 'TollGate', 'Tool-Schleife stoppen', 'Wiederholt ein Agent denselben Tool-Aufruf, stoppt TollGate die Schleife.', ['Aufruf', 'Wiederholt', 'Wiederholt', 'Stopp'], 'stop', 13, 350],
  ['tg-failover', 'TollGate', 'Anbieter fällt aus', 'Fällt ein Anbieter aus, wählt Route anhand der Gesundheitsdaten den nächsten.', ['Anbieter A', 'Ausfall', 'Anbieter B'], 'ok', 14, 30],
  ['tg-prove', 'TollGate', 'Ausfall simulieren', 'Prove spielt einen Ausfall durch und zeigt, wie die Erholung verläuft.', ['Simulation', 'Ausfall', 'Erholung'], 'ok', 15, 310],
  ['aa-bericht', 'Agent Authority', 'Beobachtung zum Bericht', 'Ausgewählte lokale Beobachtungen werden gelesen und als Bericht ausgegeben.', ['Beobachtung', 'Lesen', 'Bericht'], 'ok', 16, 210],
  ['aa-beleg', 'Agent Authority', 'Warnung mit Beleg', 'Eine Warnung verweist auf ihre Belege, damit du sie selbst prüfen kannst.', ['Warnung', 'Beleg', 'Prüfung'], 'ok', 17, 340],
  ['ko-team', 'KirOS', 'Team zusammenstellen', 'Ein Team bekommt einen Namen und Mitglieder mit Rolle. Danach steht es im Teammenü.', ['Name', 'Mitglieder', 'Team'], 'ok', 1, 60],
  ['ko-sitzung', 'KirOS', 'Sitzung starten', 'Ein Teammitglied startet seine eigene CLI-Sitzung in einem Terminal.', ['Mitglied', 'Sitzung', 'Terminal'], 'ok', 5, 230],
  ['ko-terminals', 'KirOS', 'Terminals anordnen', 'Mehrere Terminals stehen im Raster. Eines lässt sich groß zeigen oder auskoppeln.', ['Raster', 'Maximieren', 'Auskoppeln'], 'ok', 14, 110],
  ['family', 'Family', 'Die Familie im Kreis', 'ThreadDesk merkt, KiraBridge arbeitet, TollGate begrenzt, 4AllPass schützt.', ['ThreadDesk', 'KiraBridge', 'TollGate', '4AllPass'], 'ok', 18, 80],
  ['showbox', 'Showbox', 'Vom Paket zum Player', 'Ein Paket mit Prüfsumme wird geprüft und im Webplayer abgespielt.', ['Paket', 'Prüfsumme', 'Player'], 'ok', 19, 240],
];

export const ABLAEUFE = Object.freeze(RAW.map(([id, produkt, titel, text, stationen, ende, hintergrund, farbton]) =>
  Object.freeze({ id, stil: `ablauf-${id}`, produkt, titel, text, stationen: Object.freeze(stationen), ende, hintergrund, farbton })));

const hsl = (h, s, l, a = 1) => `hsla(${((h % 360) + 360) % 360},${s}%,${l}%,${a})`;

// ---- Schicht hinten: langsam (Parallaxe-Faktor 0.3). Zwanzig Gitterstrukturen, eine je Demo ----
const C = 256;
const line = (ctx, x1, y1, x2, y2) => { ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); };
const bg = (ctx, color = '#05060c') => { ctx.fillStyle = color; ctx.fillRect(0, 0, S, S); };
const stroke = (ctx, h, l = 40, w = 1.2, a = 1) => { ctx.strokeStyle = hsl(h, 75, l, a); ctx.lineWidth = w; ctx.stroke(); };
const rot = (x, y, a) => [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)];

function perspective(ctx, t, h, curve = 0) {            // Gitterboden mit Fluchtpunkt
  bg(ctx); ctx.beginPath();
  for (let i = -12; i <= 12; i++) line(ctx, C + i * 12, 190, C + i * 70 + Math.sin(t * TAU) * curve, S);
  for (let r = 0; r < 14; r++) { const d = ((r + t * 14) % 14) / 14, y = 190 + d * d * 322; line(ctx, 0, y, S, y); }
  stroke(ctx, h, 48, 1.4);
}
function dots(ctx, t, h, pitch = 24, mode = 0) {          // Punktraster, pulsierend
  bg(ctx);
  for (let y = pitch / 2; y < S; y += pitch) for (let x = pitch / 2; x < S; x += pitch) {
    const d = mode ? Math.sin((x + y) / 40 - t * TAU * 2) : Math.sin(Math.hypot(x - C, y - C) / 30 - t * TAU * 2);
    ctx.fillStyle = hsl(h + d * 20, 80, 30 + (d + 1) * 22); const r = 1.5 + (d + 1) * 2;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
}
function hexes(ctx, t, h) {                                // Wabengitter
  bg(ctx); const r = 26, w = r * 1.732;
  for (let row = -1; row < 12; row++) for (let col = -1; col < 11; col++) {
    const x = col * w + (row & 1 ? w / 2 : 0) - ((t * 60) % w), y = row * r * 1.5;
    ctx.beginPath(); for (let k = 0; k < 6; k++) { const a = TAU / 6 * k + TAU / 12; ctx[k ? 'lineTo' : 'moveTo'](x + Math.cos(a) * (r - 2), y + Math.sin(a) * (r - 2)); }
    ctx.closePath(); const glow = Math.sin(t * TAU + col * 0.7 + row * 0.9);
    if (glow > 0.6) { ctx.fillStyle = hsl(h, 70, 20, 0.7); ctx.fill(); } stroke(ctx, h, 34 + glow * 10, 1.2);
  }
}
function diamonds(ctx, t, h, tilt = 1) {                   // Rauten- bzw. Isometrie-Gitter
  bg(ctx); ctx.beginPath(); const p = 40, o = (t * p * 2) % p;
  for (let i = -14; i < 26; i++) { line(ctx, i * p + o, 0, i * p + o + S * tilt, S); line(ctx, i * p - o + S, 0, i * p - o - S * (tilt - 1) , S * tilt); }
  stroke(ctx, h, 38, 1.2);
}
function radar(ctx, t, h) {                                // Polargitter mit Radarstrahl
  bg(ctx); ctx.beginPath();
  for (let r = 1; r <= 8; r++) { ctx.moveTo(C + r * 34, C); ctx.arc(C, C, r * 34, 0, TAU); }
  for (let k = 0; k < 16; k++) line(ctx, C, C, C + Math.cos(k * TAU / 16) * 300, C + Math.sin(k * TAU / 16) * 300);
  stroke(ctx, h, 34, 1);
  const a = t * TAU * 2, g = ctx.createConicGradient ? ctx.createConicGradient(a - 1.2, C, C) : null;
  if (g) { g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(0.19, hsl(h, 85, 55, 0.45)); g.addColorStop(0.2, 'rgba(0,0,0,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, S, S); }
}
function mesh(ctx, t, h, f) {                              // Netz, dessen Knoten f(x,y,t) verschiebt
  bg(ctx); const n = 16, p = S / n; ctx.beginPath();
  const pt = (i, j) => f(i * p, j * p, t);
  for (let j = 0; j <= n; j++) for (let i = 0; i <= n; i++) {
    const [x, y] = pt(i, j);
    if (i < n) { const [x2, y2] = pt(i + 1, j); line(ctx, x, y, x2, y2); }
    if (j < n) { const [x3, y3] = pt(i, j + 1); line(ctx, x, y, x3, y3); }
  }
  stroke(ctx, h, 44, 1.3);
}
function squares(ctx, t, h, spin) {                        // Tunnel-Quadrate mit Strahlen
  bg(ctx); ctx.beginPath();
  for (let i = 0; i < 14; i++) { const d = ((i + t * 14) % 14) / 14, s = 12 + d * d * 440;
    const pts = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => rot(x * s / 2, y * s / 2, spin * d + t * 0.4));
    pts.forEach(([x, y], k) => ctx[k ? 'lineTo' : 'moveTo'](C + x, C + y)); ctx.closePath(); }
  for (let k = 0; k < 8; k++) { const a = k * TAU / 8 + t * 0.4; line(ctx, C, C, C + Math.cos(a) * 400, C + Math.sin(a) * 400); }
  stroke(ctx, h, 42, 1.3);
}
function cells(ctx, t, h) {                                // Zellen, die zufällig aufleuchten
  bg(ctx); const p = 32;
  for (let y = 0; y < S; y += p) for (let x = 0; x < S; x += p) {
    const v = Math.sin(x * 0.07 + y * 0.11 + Math.floor(t * 8) * 1.7) * Math.cos(y * 0.05 - x * 0.03);
    if (v > 0.35) { ctx.fillStyle = hsl(h + v * 40, 75, 24, 0.8); ctx.fillRect(x + 1, y + 1, p - 2, p - 2); }
  }
  ctx.beginPath(); for (let k = 0; k <= S; k += p) { line(ctx, k, 0, k, S); line(ctx, 0, k, S, k); } stroke(ctx, h, 26, 1);
}
function paper(ctx, t, h) {                                // Millimeterpapier: feine und grobe Linien rollen
  bg(ctx); const o = (t * 160) % 128;
  for (const [step, l, w] of [[16, 22, 1], [64, 40, 1.6]]) { ctx.beginPath(); const off = step === 64 ? o % 64 : (o * 0.5) % 16;
    for (let k = -step; k <= S + step; k += step) { line(ctx, k - off, 0, k - off, S); line(ctx, 0, k - off * 0.6, S, k - off * 0.6); } stroke(ctx, h, l, w); }
}
function triangles(ctx, t, h) {                            // Dreiecksnetz
  bg(ctx); const p = 44, o = (t * p * 2) % (p * 2); ctx.beginPath();
  for (let r = -1; r < 13; r++) for (let c = -2; c < 14; c++) { const x = c * p + (r & 1 ? p / 2 : 0) - o / 2 , y = r * p * 0.866;
    line(ctx, x, y, x + p, y); line(ctx, x, y, x + p / 2, y + p * 0.866); line(ctx, x + p, y, x + p / 2, y + p * 0.866); }
  stroke(ctx, h, 38, 1.2);
}
function rain(ctx, t, h) {                                 // Fallende Spalten im Raster
  bg(ctx); const p = 28;
  for (let c = 0; c < S / p; c++) { const head = ((t * (6 + (c * 7) % 5) + c * 0.37) % 1) * (S / p + 8) - 4;
    for (let k = 0; k < 8; k++) { ctx.fillStyle = hsl(h, 80, 55, (1 - k / 8) * 0.55); ctx.fillRect(c * p + 2, (head - k) * p + 2, p - 4, p - 4); } }
  ctx.beginPath(); for (let k = 0; k <= S; k += p) { line(ctx, k, 0, k, S); line(ctx, 0, k, S, k); } stroke(ctx, h, 22, 1);
}
function brick(ctx, t, h) {                                // Versetztes Ziegelgitter, Reihen gegenläufig
  bg(ctx); const bw = 64, bh = 32; ctx.beginPath();
  for (let r = 0; r <= S / bh; r++) { const o = ((r & 1 ? 1 : -1) * t * bw * 2) % bw; line(ctx, 0, r * bh, S, r * bh);
    for (let k = -1; k <= S / bw + 1; k++) line(ctx, k * bw + o + (r & 1 ? bw / 2 : 0), r * bh, k * bw + o + (r & 1 ? bw / 2 : 0), r * bh + bh); }
  stroke(ctx, h, 36, 1.3);
}
function globe(ctx, t, h) {                                // Drahtgitter-Kugel
  bg(ctx); ctx.beginPath(); const R = 190;
  for (let la = -4; la <= 4; la++) { const y = la / 5 * R, r = Math.sqrt(R * R - y * y); ctx.moveTo(C + r, C + y); ctx.ellipse(C, C + y, r, r * 0.22, 0, 0, TAU); }
  for (let lo = 0; lo < 10; lo++) { const a = lo * Math.PI / 10 + t * TAU, rx = Math.abs(Math.cos(a)) * R; ctx.moveTo(C + rx, C); ctx.ellipse(C, C, Math.max(rx, 0.1), R, 0, 0, TAU); }
  stroke(ctx, h, 46, 1.3);
}
function helix(ctx, t, h) {                                // Zylinder-/Helixgitter
  bg(ctx); ctx.beginPath();
  for (let k = 0; k < 14; k++) { const a = k * TAU / 14 + t * TAU, x = C + Math.cos(a) * 170; line(ctx, x, 40, x, 472); }
  for (let r = 0; r < 12; r++) { const y = 50 + r * 38; ctx.moveTo(C + 170, y); ctx.ellipse(C, y, 170, 30, 0, 0, TAU); }
  stroke(ctx, h, 42, 1.2);
}
function checker(ctx, t, h) {                              // Schachbrett-Boden mit Gitterlinien
  bg(ctx, '#07060a'); const o = Math.floor(t * 8);
  for (let r = 0; r < 18; r++) { const d = r / 18, y = 170 + d * d * 342, y2 = 170 + ((r + 1) / 18) ** 2 * 342;
    for (let c = -12; c < 12; c++) if (((c + r + o) & 1) === 0) { const s = 8 + d * 52, s2 = 8 + (r + 1) / 18 * 52;
      ctx.fillStyle = hsl(h, 60, 14 + d * 22); ctx.beginPath(); ctx.moveTo(C + c * s, y); ctx.lineTo(C + (c + 1) * s, y); ctx.lineTo(C + (c + 1) * s2, y2); ctx.lineTo(C + c * s2, y2); ctx.fill(); } }
  ctx.fillStyle = hsl(h, 60, 7); ctx.fillRect(0, 0, S, 170);
}
function moire(ctx, t, h) {                                // Zwei gegeneinander gedrehte Gitter
  bg(ctx);
  for (const [dir, l] of [[1, 34], [-1, 44]]) { ctx.save(); ctx.translate(C, C); ctx.rotate(dir * t * TAU * 0.5 + (dir > 0 ? 0 : 0.2)); ctx.beginPath();
    for (let k = -420; k <= 420; k += 22) { line(ctx, k, -420, k, 420); line(ctx, -420, k, 420, k); } ctx.restore(); stroke(ctx, h + (dir > 0 ? 0 : 40), l, 1); }
}
function lattice(ctx, t, h) {                              // Rotierendes 3D-Punktgitter
  bg(ctx); const pts = [], n = 5, a = t * TAU, b = 0.5;
  for (let z = 0; z < n; z++) for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    let [px, pz] = rot((x - 2) * 62, (z - 2) * 62, a), py = (y - 2) * 62; [py, pz] = rot(py, pz, b);
    const k = 420 / (420 + pz); pts.push([C + px * k, C + py * k, k]);
  }
  ctx.beginPath(); pts.forEach((p, i) => { if (i % n < n - 1) line(ctx, p[0], p[1], pts[i + 1][0], pts[i + 1][1]); if (((i / n) | 0) % n < n - 1) line(ctx, p[0], p[1], pts[i + n][0], pts[i + n][1]); if (i + n * n < pts.length) line(ctx, p[0], p[1], pts[i + n * n][0], pts[i + n * n][1]); });
  stroke(ctx, h, 34, 1, 0.8);
  for (const [x, y, k] of pts) { ctx.fillStyle = hsl(h, 85, 50 + k * 18); ctx.fillRect(x - 2 * k, y - 2 * k, 4 * k, 4 * k); }
}

// Reihenfolge = Reihenfolge der Abläufe in RAW (Index 0..19)
const BACK = [
  (c, t, h) => perspective(c, t, h, 0),
  (c, t, h) => mesh(c, t, h, (x, y, u) => [x, y + Math.sin(x / 50 + u * TAU) * 22 + Math.sin(y / 40 - u * TAU) * 10]),
  (c, t, h) => dots(c, t, h, 24, 0),
  hexes,
  (c, t, h) => diamonds(c, t, h, 1),
  radar,
  (c, t, h) => mesh(c, t, h, (x, y, u) => { const dx = x - C, dy = y - C, r = Math.hypot(dx, dy) / 360, k = 1 + 0.25 * Math.sin(u * TAU) * r * r; return [C + dx * k, C + dy * k]; }),
  (c, t, h) => squares(c, t, h, 0.5),
  cells,
  paper,
  triangles,
  (c, t, h) => mesh(c, t, h, (x, y, u) => { const d = Math.hypot(x - C, y - C), w = Math.sin(d / 28 - u * TAU * 2) * 9 * Math.exp(-d / 280); return [x + (x - C) / (d + 1) * w, y + (y - C) / (d + 1) * w]; }),
  rain,
  (c, t, h) => dots(c, t, h, 20, 1),
  brick,
  globe,
  helix,
  checker,
  moire,
  lattice,
];

// ---- Schicht mitte: der Ablauf (Faktor 1) ----------------------------------------------------
const SLOTS = {
  2: [[130, 250], [382, 250]],
  3: [[116, 225], [396, 225], [256, 340]],
  4: [[130, 215], [382, 215], [382, 335], [130, 335]],
};

function node(ctx, x, y, label, state, h, bad) {
  const w = 128, hh = 44, lit = state > 0;
  const color = bad ? hsl(0, 85, 62) : hsl(h, 85, 66);
  const grow = 1 + state * 0.06;
  ctx.save(); ctx.translate(x, y); ctx.scale(grow, grow);
  ctx.fillStyle = lit ? hsl(bad ? 0 : h, 60, 14, 0.94) : 'rgba(8,8,16,.82)';
  ctx.fillRect(-w / 2, -hh / 2, w, hh);
  ctx.lineWidth = lit ? 3 : 1.5; ctx.strokeStyle = lit ? color : 'rgba(210,215,230,.45)';
  ctx.strokeRect(-w / 2, -hh / 2, w, hh);
  ctx.font = '700 15px ui-monospace, Menlo, Consolas, monospace'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillStyle = lit ? '#fff' : 'rgba(225,230,240,.8)'; ctx.fillText(label, 0, 1, w - 12);
  ctx.restore();
}

function middle(ctx, flow, t) {
  const n = flow.stationen.length, pos = SLOTS[n], h = flow.farbton;
  const run = clamp(t / 0.82) * (n - 1);                    // Fortschritt des Pakets in Stationen
  const segment = Math.min(Math.floor(run), n - 2), frac = ease(run - segment);
  for (let i = 0; i < n - 1; i++) {                          // Verbindungen
    const [x1, y1] = pos[i], [x2, y2] = pos[i + 1];
    ctx.strokeStyle = run > i ? hsl(h, 85, 66) : 'rgba(210,215,230,.3)'; ctx.lineWidth = 3;
    ctx.setLineDash([8, 6]); ctx.lineDashOffset = -t * 160;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); ctx.setLineDash([]);
  }
  flow.stationen.forEach((label, i) => {
    const last = i === n - 1;
    node(ctx, pos[i][0], pos[i][1], label, clamp(run - i + 0.35), h, last && flow.ende === 'stop' && run >= i - 0.01);
  });
  const [x1, y1] = pos[segment], [x2, y2] = pos[segment + 1];   // Datenpaket mit Schweif
  for (let k = 7; k >= 0; k--) {
    const f = clamp(frac - k * 0.04), px = x1 + (x2 - x1) * f, py = y1 + (y2 - y1) * f;
    ctx.fillStyle = hsl(h, 90, 70, (1 - k / 8) * 0.9); const r = 9 - k;
    ctx.fillRect(px - r / 2, py - r / 2, r, r);
  }
  if (t > 0.82) {                                              // Ergebnis: Haken oder Stopp
    const [ex, ey] = pos[n - 1], pop = ease((t - 0.82) / 0.1), bad = flow.ende === 'stop';
    ctx.save(); ctx.translate(ex + 82, ey - 6); ctx.scale(pop, pop);
    ctx.lineWidth = 7; ctx.lineCap = 'square'; ctx.strokeStyle = bad ? hsl(0, 90, 62) : hsl(140, 70, 58);
    ctx.beginPath();
    if (bad) { ctx.moveTo(-12, -12); ctx.lineTo(12, 12); ctx.moveTo(12, -12); ctx.lineTo(-12, 12); }
    else { ctx.moveTo(-14, 0); ctx.lineTo(-4, 11); ctx.lineTo(14, -12); }
    ctx.stroke(); ctx.restore();
  }
}

// ---- Schicht vorn: schnell (Faktor 2) --------------------------------------------------------
function front(ctx, flow, t) {
  const h = flow.farbton;
  for (let i = 0; i < 3; i++) {                                // Rasterbalken oben und unten
    const y = 10 + i * 6, y2 = S - 16 - i * 6;
    ctx.fillStyle = hsl(h + i * 25 + t * 720, 85, 55 - i * 10);
    ctx.fillRect(0, y, S, 4); ctx.fillRect(0, y2, S, 4);
  }
  ctx.font = '700 22px ui-monospace, Menlo, Consolas, monospace'; ctx.textBaseline = 'middle';
  const head = `${flow.produkt.toUpperCase()}  ·  ${flow.titel.toUpperCase()}`;
  ctx.textAlign = 'left'; ctx.fillStyle = '#000'; ctx.fillText(head, 25, 66, 466); ctx.fillStyle = hsl(h, 90, 78); ctx.fillText(head, 23, 64, 466);
  const text = `   ${flow.text}   ★   ${flow.produkt}   ★   `, width = ctx.measureText(text).width || 600;
  const offset = (t * 2 * width) % width;                      // Sinus-Scroller, doppelt so schnell wie der Hintergrund
  ctx.font = '700 20px ui-monospace, Menlo, Consolas, monospace';
  for (let rep = 0; rep < 2; rep++) {
    let x = -offset + rep * width;
    for (const ch of text) {
      const cw = ctx.measureText(ch).width;
      if (x > -20 && x < S + 20) {
        const y = 436 + Math.sin(x / 38 + t * TAU * 3) * 12;
        ctx.globalAlpha = clamp(Math.min(x, S - x) / 70);       // weich ein- und ausblenden, keine harten Ränder
        ctx.fillStyle = '#000'; ctx.fillText(ch, x + 2, y + 2);
        ctx.fillStyle = hsl(h + x / 4, 85, 72); ctx.fillText(ch, x, y);
        ctx.globalAlpha = 1;
      }
      x += cw;
    }
  }
  ctx.fillStyle = 'rgba(0,0,0,.18)';                           // Scanlines
  for (let y = 0; y < S; y += 4) ctx.fillRect(0, y, S, 1);
  const flash = clamp(1 - Math.abs(t - 0.5) * 40) * 0.08 + clamp(1 - t * 12) * 0.5;
  if (flash > 0) { ctx.fillStyle = `rgba(255,255,255,${flash})`; ctx.fillRect(0, 0, S, S); }
}

function drawFlow(flow, ctx, time) {
  const t = clamp(time);
  ctx.save();
  ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
  BACK[flow.hintergrund](ctx, (t * 0.3) % 1, flow.farbton);   // Schicht 1
  ctx.fillStyle = 'rgba(0,0,0,.35)'; ctx.fillRect(0, 0, S, S);  // Lesbarkeit für die mittlere Schicht
  middle(ctx, flow, t);                                       // Schicht 2
  front(ctx, flow, t);                                        // Schicht 3
  ctx.restore();
}

// Format wie SCENES in showbox-demos.mjs: { draw, still } je Stilname.
export const ABLAUF_SCENES = Object.freeze(Object.fromEntries(
  ABLAEUFE.map(flow => [flow.stil, Object.freeze({ draw: (ctx, time) => drawFlow(flow, ctx, time), still: 0.9 })])));

// Zufällige Reihenfolge, ohne Wiederholung innerhalb einer Runde und ohne denselben Beitrag zweimal in Folge.
export function mischen(items, random = Math.random, previous) {
  const list = [...items];
  for (let i = list.length - 1; i > 0; i--) { const j = Math.floor(random() * (i + 1)); [list[i], list[j]] = [list[j], list[i]]; }
  if (previous !== undefined && list.length > 1 && list[0] === previous) [list[0], list[1]] = [list[1], list[0]];
  return list;
}
