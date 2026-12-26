// 50 Drahtgitter-Szenen im Stil früher Vektorgrafik: Raumjäger, Kreuzer, Station, Graben, Asteroiden.
// Eigene Entwürfe, keine Markennamen, keine Logos, kein Ton, keine Bilddateien.
// Drei Schichten: hinten Sterne und Boden/Planet (langsam), mitte die Drahtmodelle, vorn Zielanzeige und Scanlines.
// Gleicher Vertrag wie die übrigen Szenen: draw(ctx, time 0..1) auf 512x512, abgespielt von createShowboxDemo.

const S = 512, C = 256, TAU = Math.PI * 2;
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const hsl = (h, s, l, a = 1) => `hsla(${((h % 360) + 360) % 360},${s}%,${l}%,${a})`;
const FOCAL = 330;

// ---- Modelle: { v: [[x,y,z]], e: [[i,j]], round? }, Bug zeigt nach +x ---------------------------------------------
function builder() {
  const v = [], e = [], seen = new Set();
  const api = {
    v, e,
    p: (x, y, z) => v.push([x, y, z]) - 1,
    l(a, b) { const k = a < b ? `${a}:${b}` : `${b}:${a}`; if (a !== b && !seen.has(k)) { seen.add(k); e.push([a, b]); } },
    ring(n, r, c, axis = 'x', phase = 0, loop = true) {
      const ids = [];
      for (let i = 0; i < n; i++) { const a = phase + i * TAU / n, u = Math.cos(a) * r, w = Math.sin(a) * r;
        ids.push(axis === 'x' ? api.p(c, u, w) : axis === 'y' ? api.p(u, c, w) : api.p(u, w, c)); }
      if (loop) ids.forEach((id, i) => api.l(id, ids[(i + 1) % n]));
      return ids;
    },
    link(a, b) { a.forEach((id, i) => api.l(id, b[i])); },
    hub(ids, x, y, z) { const h = api.p(x, y, z); ids.forEach(id => api.l(h, id)); return h; },
    box(x1, y1, z1, x2, y2, z2) { const q = []; for (const x of [x1, x2]) for (const y of [y1, y2]) for (const z of [z1, z2]) q.push(api.p(x, y, z));
      for (const [a, b] of [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]]) api.l(q[a], q[b]); return q; },
    ball(n, m, r, cx, cy, cz) { const rows = []; for (let i = 1; i < n; i++) { const a = Math.PI * i / n; const ring = []; for (let j = 0; j < m; j++) { const b = TAU * j / m; ring.push(api.p(cx + r * Math.cos(a), cy + r * Math.sin(a) * Math.cos(b), cz + r * Math.sin(a) * Math.sin(b))); } ring.forEach((id, j) => api.l(id, ring[(j + 1) % m])); rows.push(ring); }
      rows.forEach((row, i) => i && api.link(row, rows[i - 1])); },
  };
  return api;
}

function zwillingsfluegler() {                                   // Kugelkanzel, zwei Sechseckflügel entlang z
  const m = builder(), rings = [];
  for (let k = -3; k <= 3; k++) { const z = k * 0.15; rings.push(m.ring(14, Math.sqrt(0.62 * 0.62 - z * z), z, 'z', TAU / 28)); }
  rings.forEach((row, i) => i && m.link(row, rings[i - 1]));
  const w1 = m.ring(10, 0.24, 0.6, 'x'), w2 = m.ring(10, 0.13, 0.64, 'x'); m.link(w1, w2); m.hub(w2, 0.67, 0, 0);
  const wf = m.ring(6, 0.34, 0.5, 'x', TAU / 12); wf.forEach((id, i) => m.l(id, w1[(i * 2) % 10]));
  for (const s of [-1, 1]) {
    for (const dy of [-0.1, 0.1]) { const a = m.p(0, dy, s * 0.62), b = m.p(0, dy, s * 1.15); m.l(a, b); }
    const rim = [1.15, 1.3].map(z => m.ring(6, 1.6, s * z, 'z', Math.PI / 2));
    const mid = m.ring(6, 1.1, s * 1.3, 'z', Math.PI / 2), mid2 = m.ring(6, 0.62, s * 1.3, 'z', Math.PI / 2), core = m.ring(6, 0.3, s * 1.3, 'z', Math.PI / 2);
    m.link(rim[0], rim[1]); m.link(rim[1], mid); m.link(mid, mid2); m.link(mid2, core);
    const c = m.p(0, 0, s * 1.3); core.forEach(id => m.l(c, id));
    rim[1].forEach((id, i) => { const nx = rim[1][(i + 1) % 6], mx = m.p((m.v[id][0] + m.v[nx][0]) / 2, (m.v[id][1] + m.v[nx][1]) / 2, s * 1.3); m.l(id, mx); m.l(mx, nx); m.l(mx, mid[i]); m.l(mx, mid[(i + 1) % 6]); });
    const strut = m.p(0, 0, s * 1.15); m.l(strut, m.p(0, 0, s * 1.3));
  }
  return m;
}
function keilkreuzer() {                                          // langes Keildeck mit Brückenturm, Geschützen, Triebwerken
  const m = builder(), A = [3.4, 0], B = [-3.1, 1.8], Cc = [-3.1, -1.8];
  const tri = (y, k) => [m.p(A[0] * k, y, 0), m.p(B[0] * k + (k < 1 ? 0.3 : 0), y, B[1] * k), m.p(Cc[0] * k + (k < 1 ? 0.3 : 0), y, Cc[1] * k)];
  const top = tri(0.2, 1), bot = tri(-0.2, 1), deck = tri(0.34, 0.72), ridge = tri(0.2, 0.9);
  [top, bot, deck].forEach(t => t.forEach((id, i) => m.l(id, t[(i + 1) % 3]))); m.link(top, bot); m.link(top, deck);
  for (let k = 1; k <= 18; k++) { const f = k / 19, a = [A[0] + (B[0] - A[0]) * f, A[1] + (B[1] - A[1]) * f], b = [A[0] + (Cc[0] - A[0]) * f, A[1] + (Cc[1] - A[1]) * f];
    m.l(m.p(a[0], 0.2, a[1]), m.p(b[0], 0.2, b[1])); if (k % 2) m.l(m.p(a[0], -0.2, a[1]), m.p(b[0], -0.2, b[1])); }
  for (let k = -8; k <= 8; k++) { const f = k / 8; m.l(m.p(A[0], 0.2, 0), m.p(B[0], 0.2, B[1] * f)); }
  for (let k = 1; k <= 7; k++) { const f = k / 8; m.l(m.p(-3.1, -0.2, -1.8 + 3.6 * f), m.p(-3.1, 0.2, -1.8 + 3.6 * f)); }
  m.box(-2.7, 0.34, -0.7, -1.5, 0.8, 0.7); m.box(-2.5, 0.8, -0.45, -1.8, 1.15, 0.45); m.box(-2.35, 1.15, -0.28, -2.0, 1.45, 0.28);
  for (const z of [-0.18, 0.18]) m.l(m.p(-2.2, 1.45, z), m.p(-2.2, 1.95, z * 0.4));
  m.ball(4, 8, 0.16, -2.0, 1.45, -0.55); m.ball(4, 8, 0.16, -2.0, 1.45, 0.55);
  for (let k = -2; k <= 2; k++) { const r = m.ring(8, 0.28, -3.1, 'x'); r.forEach(id => m.v[id][2] += k * 0.62); const r2 = m.ring(8, 0.28, -3.5, 'x'); r2.forEach(id => m.v[id][2] += k * 0.62); m.link(r, r2); }
  for (let k = 0; k < 8; k++) { const f = 0.15 + k * 0.1, z = (k % 2 ? 1 : -1) * (0.3 + f * 1.1), x = 3.1 - f * 5.2; m.box(x - 0.14, 0.2, z - 0.1, x + 0.14, 0.32, z + 0.1); }
  return m;
}
function kreuzfluegler() {                                        // Rumpf, vier Flügel, Kanonen, Triebwerke
  const m = builder(), stations = [[2.2, 0.06], [1.7, 0.2], [0.8, 0.36], [-0.6, 0.5], [-2, 0.55]];
  const rings = stations.map(([x, r]) => m.ring(8, r, x, 'x', TAU / 16)); rings.forEach((r, i) => i && m.link(r, rings[i - 1]));
  m.hub(rings[0], 3.2, 0, 0);
  const can = m.ring(8, 0.3, 0.3, 'x', TAU / 16), can2 = m.ring(8, 0.34, -0.9, 'x', TAU / 16); m.link(can, can2);
  m.ball(5, 8, 0.2, -1.2, 0.5, 0); const cw = m.ring(6, 0.2, 0.9, 'y'); cw.forEach(id => m.v[id][1] += 0.3);
  for (const sy of [-1, 1]) for (const sz of [-1, 1]) {
    const R1 = m.p(0.1, sy * 0.3, sz * 0.3), R2 = m.p(-2, sy * 0.45, sz * 0.45), T1 = m.p(-1.2, sy * 2.3, sz * 2.3), T2 = m.p(-2.3, sy * 2.3, sz * 2.3);
    [[R1, T1], [T1, T2], [T2, R2], [R1, R2]].forEach(([a, b]) => m.l(a, b));
    for (let k = 1; k <= 4; k++) { const f = k / 5, a = m.p(0.1 + (-1.2 - 0.1) * f, sy * (0.3 + 2 * f), sz * (0.3 + 2 * f)), b = m.p(-2 + (-2.3 + 2) * f, sy * (0.45 + 1.85 * f), sz * (0.45 + 1.85 * f)); m.l(a, b); }
    const e1 = m.ring(8, 0.2, -1.0, 'x', 0), e2 = m.ring(8, 0.2, -2.7, 'x', 0), e3 = m.ring(8, 0.1, -2.75, 'x', 0);
    [e1, e2, e3].forEach(r => r.forEach(id => { m.v[id][1] += sy * 0.9; m.v[id][2] += sz * 0.9; })); m.link(e1, e2); m.link(e2, e3);
    m.l(T1, m.p(1.4, sy * 2.3, sz * 2.3)); m.l(m.p(-1.2, sy * 2.38, sz * 2.38), m.p(1.4, sy * 2.38, sz * 2.38));
  }
  return m;
}
function faehre() {
  const m = builder(), N = m.p(2.6, 0, 0), a = [], b = [];
  for (const [y, z] of [[0.35, 0.5], [0.35, -0.5], [-0.35, -0.5], [-0.35, 0.5]]) a.push(m.p(0.2, y, z));
  for (const [y, z] of [[0.6, 0.6], [0.6, -0.6], [-0.4, -0.6], [-0.4, 0.6]]) b.push(m.p(-1.6, y, z));
  a.forEach((id, i) => { m.l(N, id); m.l(id, a[(i + 1) % 4]); m.l(id, b[i]); m.l(b[i], b[(i + 1) % 4]); });
  for (let k = 1; k <= 5; k++) { const f = k / 6, ring = [[0.35, 0.5], [0.35, -0.5], [-0.35, -0.5], [-0.35, 0.5]].map(([y, z], i) => m.p(0.2 + (-1.8) * f, y + (m.v[b[i]][1] - y) * f, z * (1 + 0.2 * f))); ring.forEach((id, i) => m.l(id, ring[(i + 1) % 4])); }
  const cw = m.ring(6, 0.18, 1.4, 'x'); cw.forEach(id => { m.v[id][1] += 0.2; }); m.hub(cw, 1.5, 0.2, 0);
  const f0 = m.p(0.2, 0.35, 0), f1 = m.p(-0.6, 2.5, 0), f2 = m.p(-1.6, 0.6, 0), f3 = m.p(-0.2, 1.4, 0); m.l(f0, f1); m.l(f1, f2); m.l(f3, m.p(-1.2, 1.3, 0)); m.l(f1, m.p(-1.4, 2.5, 0)); m.l(m.p(-1.4, 2.5, 0), f2);
  for (const s of [-1, 1]) { const w0 = m.p(0.1, -0.1, s * 0.5), w1 = m.p(-0.9, 0.2, s * 2.4), w2 = m.p(-1.5, -0.1, s * 0.55), w3 = m.p(-1.3, 0.2, s * 2.4); m.l(w0, w1); m.l(w1, w3); m.l(w3, w2); for (let k = 1; k <= 3; k++) { const f = k / 4; m.l(m.p(0.1 - f, -0.1 + 0.3 * f, s * (0.5 + 1.9 * f)), m.p(-1.5 + 0.2 * f, -0.1 + 0.3 * f, s * (0.55 + 1.85 * f))); } const e = m.ring(8, 0.17, -1.6, 'x'), e2 = m.ring(8, 0.17, -2.1, 'x'); [...e, ...e2].forEach(id => { m.v[id][2] += s * 0.45; m.v[id][1] -= 0.05; }); m.link(e, e2); }
  return m;
}
function frachter() {
  const m = builder(); m.box(-2.4, -0.35, -0.5, 1.4, 0.35, 0.5); m.box(1.4, -0.25, -0.35, 2.4, 0.3, 0.35); m.box(1.7, 0.3, -0.18, 2.1, 0.62, 0.18);
  for (let k = -3; k <= 1; k++) { const x = k * 0.8 - 0.2; m.l(m.p(x, 0.35, -0.5), m.p(x, 0.35, 0.5)); m.l(m.p(x, 0.35, -0.5), m.p(x, -0.35, -0.5)); m.l(m.p(x, 0.35, 0.5), m.p(x, -0.35, 0.5)); }
  for (const z of [-0.2, 0.2]) m.l(m.p(-2.4, 0.35, z), m.p(1.4, 0.35, z));
  for (const k of [-1, 0, 1]) m.box(-2.1 + (k + 1) * 1.2, 0.35, -0.38, -1.4 + (k + 1) * 1.2, 0.62, 0.38);
  for (const z of [-0.85, 0, 0.85]) { const r = m.ring(10, 0.3, -2.4, 'x'), r2 = m.ring(10, 0.3, -3.2, 'x'), r3 = m.ring(10, 0.16, -3.3, 'x'); [...r, ...r2, ...r3].forEach(id => { m.v[id][2] += z; }); m.link(r, r2); m.link(r2, r3); }
  m.l(m.p(1.9, 0.62, 0), m.p(1.6, 1.3, 0));
  return m;
}
function sphere(lat, lon) {
  const m = builder(), rows = []; m.round = true;
  for (let i = 1; i < lat; i++) { const a = Math.PI * i / lat, ids = []; for (let j = 0; j < lon; j++) { const b = TAU * j / lon; ids.push(m.p(Math.cos(a), Math.sin(a) * Math.cos(b), Math.sin(a) * Math.sin(b))); } rows.push(ids); ids.forEach((id, j) => m.l(id, ids[(j + 1) % lon])); }
  rows.forEach((row, i) => i && m.link(row, rows[i - 1]));
  const n = m.p(1, 0, 0), s = m.p(-1, 0, 0); rows[0].forEach(id => m.l(n, id)); rows.at(-1).forEach(id => m.l(s, id));
  return m;
}
function kugelstation() {
  const m = sphere(14, 28), n = [0.55, 0.45, 0.7], len = Math.hypot(...n), nn = n.map(c => c / len);
  const u0 = [-nn[2], 0, nn[0]], ul = Math.hypot(...u0), u = u0.map(c => c / ul), w = [nn[1] * u[2] - nn[2] * u[1], nn[2] * u[0] - nn[0] * u[2], nn[0] * u[1] - nn[1] * u[0]];
  const at = (rad, a, h) => m.p(...nn.map((c, i) => c * h + rad * (Math.cos(a) * u[i] + Math.sin(a) * w[i])));
  const rings = [0.34, 0.22, 0.1].map((r, k) => Array.from({ length: 16 }, (_, j) => at(r, j * TAU / 16, 1.0 - k * 0.04))); rings.forEach(r => r.forEach((id, j) => m.l(id, r[(j + 1) % 16])));
  rings[0].forEach((id, j) => m.l(id, rings[1][j])); rings[1].forEach((id, j) => m.l(id, rings[2][j]));
  const tip = m.p(...nn.map(c => c * 1.28)), base = m.p(...nn.map(c => c * 0.95)); m.l(tip, base);
  for (const side of [-1, 1]) { const r = m.ring(40, Math.sqrt(1 - 0.0049) * 1.004, side * 0.07, 'y'); const r2 = m.ring(40, 1.012, side * 0.07 * 0.4, 'y'); m.link(r, r2); }
  return m;
}
function asteroid(seed) {
  const m = builder(); m.round = true; let sd = seed * 9301 + 49297; const rnd = () => (sd = (sd * 9301 + 49297) % 233280) / 233280;
  const g = (1 + Math.sqrt(5)) / 2, base = [[-1, g, 0], [1, g, 0], [-1, -g, 0], [1, -g, 0], [0, -1, g], [0, 1, g], [0, -1, -g], [0, 1, -g], [g, 0, -1], [g, 0, 1], [-g, 0, -1], [-g, 0, 1]].map(p => { const l = Math.hypot(...p); return p.map(c => c / l); });
  const adj = (i, j) => Math.hypot(...base[i].map((c, k) => c - base[j][k])) < 1.2, faces = [];
  for (let i = 0; i < 12; i++) for (let j = i + 1; j < 12; j++) if (adj(i, j)) for (let k = j + 1; k < 12; k++) if (adj(i, k) && adj(j, k)) faces.push([i, j, k]);
  const mids = new Map(), verts = base.map(p => p.slice()), jitter = p => { const l = Math.hypot(...p), r = 0.62 + rnd() * 0.42; return p.map(c => c / l * r); };
  const mid = (i, j) => { const key = i < j ? `${i}:${j}` : `${j}:${i}`; if (!mids.has(key)) { verts.push([0, 1, 2].map(k => (verts[i][k] + verts[j][k]) / 2)); mids.set(key, verts.length - 1); } return mids.get(key); };
  const tris = []; for (const [a, b, c] of faces) { const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a); tris.push([a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]); }
  const ids = verts.map(p => { const q = jitter(p); return m.p(q[0] * 0.8, q[1] * 0.8, q[2] * 0.8); });
  for (const [a, b, c] of tris) { m.l(ids[a], ids[b]); m.l(ids[b], ids[c]); m.l(ids[c], ids[a]); }
  return m;
}
const turm = () => { const m = builder(); m.box(-0.5, 0, -0.5, 0.5, 2.6, 0.5); for (const y of [0.6, 1.2, 1.8]) { m.l(m.p(-0.5, y, -0.5), m.p(0.5, y, -0.5)); m.l(m.p(-0.5, y, 0.5), m.p(0.5, y, 0.5)); } m.box(-0.2, 2.6, -0.2, 0.2, 3.1, 0.2); return m; };

const SHIPS = [zwillingsfluegler(), keilkreuzer(), kreuzfluegler(), faehre(), frachter()];
const SHIP_NAMES = ['Zwillingsflügler', 'Keilkreuzer', 'Kreuzflügler', 'Fähre', 'Frachter'];
const SHIP_SCALE = [1.15, 1.5, 1.15, 1.3, 1.3];
const STATION = kugelstation(), PLANET = sphere(16, 36), ROCKS = [1, 2, 3, 4, 5, 6].map(asteroid), TURM = turm();

// ---- Projektion mit leichter Kamerabewegung -------------------------------------------------------------------------
const CAM = { x: 0, y: 0, roll: 0, pitch: 0, yaw: 0, pivot: [0, 0, 16] };
function world(p) {                                              // Kamera: leichtes Atmen, optional Neigung (Blick von oben) und Drehung
  let x = p[0] - CAM.x, y = p[1] - CAM.y, z = p[2];
  if (CAM.pitch || CAM.yaw) {
    const [px, py, pz] = CAM.pivot; x -= px; y -= py; z -= pz;
    const cy = Math.cos(CAM.yaw), sy = Math.sin(CAM.yaw); let t = x * cy + z * sy; z = -x * sy + z * cy; x = t;
    const f = -CAM.pitch, cf = Math.cos(f), sf = Math.sin(f); t = y * cf - z * sf; z = y * sf + z * cf; y = t;
    x += px; y += py; z += pz;
  }
  return [x, y, z];
}
function place(model, pos, rot, scale = 1, spin) {
  const [rx, ry, rz] = rot, cx = Math.cos(rx), sx = Math.sin(rx), cy = Math.cos(ry), sy = Math.sin(ry), cz = Math.cos(rz), sz = Math.sin(rz);
  return model.v.map(([x, y, z]) => {
    x *= scale; y *= scale; z *= scale;
    if (spin) { const [axis, a] = spin, c = Math.cos(a), n = Math.sin(a); let q;
      if (axis === 'z') { q = x * c - y * n; y = x * n + y * c; x = q; } else if (axis === 'y') { q = x * c + z * n; z = -x * n + z * c; x = q; } else { q = y * c - z * n; z = y * n + z * c; y = q; } }
    let t = y * cx - z * sx; z = y * sx + z * cx; y = t;
    t = x * cy + z * sy; z = -x * sy + z * cy; x = t;
    t = x * cz - y * sz; y = x * sz + y * cz; x = t;
    return world([x + pos[0], y + pos[1], z + pos[2]]);
  });
}
const project = ([x, y, z]) => {
  if (z <= 0.4) return null;
  const u = x / z * FOCAL, w = y / z * FOCAL, c = Math.cos(CAM.roll), s = Math.sin(CAM.roll);
  return [C + u * c - w * s, C - (u * s + w * c), z];
};

function wire(ctx, model, pts, pos, hue, light = 70, width = 0.85, alphaScale = 1) {
  const P = pts.map(project), front = [], back = []; let near = 99, count = 0;
  const [cx, cy, cz] = world(pos);
  for (const [a, b] of model.e) {
    const p = P[a], q = P[b]; if (!p || !q) continue;
    near = Math.min(near, p[2], q[2]); count++;
    let hidden = false;
    if (model.round) { const A = pts[a], B = pts[b], mx = (A[0] + B[0]) / 2, my = (A[1] + B[1]) / 2, mz = (A[2] + B[2]) / 2; hidden = (mx - cx) * -mx + (my - cy) * -my + (mz - cz) * -mz < 0; }
    (hidden ? back : front).push(p, q);
  }
  if (!count) return null;
  const alpha = clamp(1.3 - near / 50, 0.2, 1) * alphaScale;
  const trace = (list) => { ctx.beginPath(); for (let i = 0; i < list.length; i += 2) { ctx.moveTo(list[i][0], list[i][1]); ctx.lineTo(list[i + 1][0], list[i + 1][1]); } };
  ctx.save(); ctx.globalCompositeOperation = 'lighter'; ctx.lineJoin = 'round'; ctx.lineCap = 'round';
  if (back.length) { trace(back); ctx.lineWidth = width; ctx.strokeStyle = hsl(hue, 70, 40, alpha * 0.22); ctx.stroke(); }
  trace(front);
  ctx.lineWidth = width * 5; ctx.strokeStyle = hsl(hue, 95, 50, alpha * 0.07); ctx.stroke();       // weites Glühen
  ctx.lineWidth = width * 2.4; ctx.strokeStyle = hsl(hue, 95, 58, alpha * 0.16); ctx.stroke();      // enges Glühen
  ctx.lineWidth = width; ctx.strokeStyle = hsl(hue, 55, light + 14, alpha); ctx.stroke();           // heller, feiner Kern
  ctx.restore();
  let x1 = 1e9, y1 = 1e9, x2 = -1e9, y2 = -1e9; for (const p of P) if (p) { x1 = Math.min(x1, p[0]); y1 = Math.min(y1, p[1]); x2 = Math.max(x2, p[0]); y2 = Math.max(y2, p[1]); }
  return { x1, y1, x2, y2, z: near };
}

// ---- Schicht hinten: Sterne mit Parallaxe und Funkeln, feines Bodengitter mit Tiefenabfall -----------------------
const STARS = Array.from({ length: 230 }, (_, i) => [((i * 197) % 1000) / 1000, ((i * 331) % 1000) / 1000, 0.25 + ((i * 53) % 9) / 9, (i * 7) % 11]);
function stars(ctx, t, hue, streak = 0) {
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  for (const [sx, sy, depth, tw] of STARS) {
    const x = ((sx - t * 0.3 * depth) % 1 + 1) % 1 * S, y = sy * S, tint = tw % 4 === 0 ? hue + 60 : hue;
    const a = (0.25 + depth * 0.55) * (0.75 + 0.25 * Math.sin(t * TAU * 3 + tw));
    if (streak) { ctx.strokeStyle = hsl(tint, 40, 75, a); ctx.lineWidth = 0.8; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + (x - C) * streak * depth, y + (y - C) * streak * depth); ctx.stroke(); }
    else { ctx.fillStyle = hsl(tint, 40, 80, a); const r = depth > 0.85 ? 1.4 : 0.9; ctx.fillRect(x - r / 2, y - r / 2, r, r); }
  }
  ctx.restore();
}
function ground(ctx, t, hue, y0 = -3, walls = false) {
  const seg = (a, b, alpha, w = 0.8) => { const p = project(a), q = project(b); if (!p || !q) return;
    ctx.strokeStyle = hsl(hue, 80, 55, alpha); ctx.lineWidth = w; ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); };
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  for (let x = -24; x <= 24; x += 1.5) for (let k = 0; k < 8; k++) { const z1 = 1 + k * 9, z2 = z1 + 9; seg([x, y0, z1], [x, y0, z2], clamp(0.5 - z1 / 90, 0.04, 0.5)); }
  for (let k = 0; k < 44; k++) { const z = 1.5 + (k + 1 - (t * 6) % 1) * 1.5; seg([-24, y0, z], [24, y0, z], clamp(0.6 - z / 80, 0.04, 0.6), k % 4 === 0 ? 1.1 : 0.7); }
  if (walls) for (const s of [-1, 1]) {
    for (let y = y0; y <= y0 + 6; y += 1) seg([s * 6, y, 1], [s * 6, y, 70], clamp(0.5 - (y - y0) * 0.05, 0.1, 0.5));
    for (let k = 0; k < 44; k++) { const z = 1.5 + (k + 1 - (t * 6) % 1) * 1.5; seg([s * 6, y0, z], [s * 6, y0 + 6, z], clamp(0.55 - z / 80, 0.04, 0.55)); }
  }
  const h = project([0, y0, 70]); if (h) { const g = ctx.createLinearGradient(0, h[1] - 26, 0, h[1] + 4); g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(1, hsl(hue, 80, 50, 0.22)); ctx.fillStyle = g; ctx.fillRect(0, h[1] - 26, S, 30); }
  ctx.restore();
}

// ---- Szenentypen: geben die Objekte je Zeitpunkt zurück ----------------------------------------------------------
const rock = (i, t, x, y, z) => ({ m: ROCKS[i % 6], pos: [x, y, z], rot: [t * TAU * (1 + i % 3), t * TAU * (2 - i % 2), 0.3 * i], s: 0.9 + (i % 4) * 0.35 });
const TYPES = [
  { name: 'Vorbeiflug', floor: 'none', text: s => `Ein ${s} zieht in einem weiten Bogen am Betrachter vorbei.`,
    make: (t, ship, sc) => [{ m: ship, pos: [-9 + 18 * t, Math.sin(t * TAU) * 1.4, 12 - 6 * Math.sin(t * Math.PI)], rot: [t * TAU * 2, 0.2 * Math.sin(t * TAU), 0.15], s: sc }] },
  { name: 'Umkreisung', floor: 'none', text: s => `Die Kamera umrundet ein ${s} und zeigt jede Kante des Drahtmodells.`,
    make: (t, ship, sc) => [{ m: ship, pos: [0, 0, 9], rot: [0.35, t * TAU, 0], s: sc }] },
  { name: 'Verfolgung', floor: 'none', text: s => `Blick von hinten auf ein ${s}, das im Zickzack davonfliegt.`,
    make: (t, ship, sc) => [{ m: ship, pos: [Math.sin(t * TAU * 2) * 2.5, Math.sin(t * TAU * 3) * 1.1, 7 + t * 9], rot: [0, -Math.PI / 2, Math.sin(t * TAU * 2) * 0.7], s: sc }] },
  { name: 'Grabenflug', floor: 'trench', text: s => `Ein ${s} jagt durch einen Graben, links und rechts ziehen Wände vorbei.`,
    make: (t, ship, sc) => { const o = [{ m: ship, pos: [Math.sin(t * TAU * 2) * 1.6, -1.4, 9], rot: [0, -Math.PI / 2, Math.sin(t * TAU * 2) * 0.45], s: sc * 0.7 }];
      for (let k = 0; k < 4; k++) { const z = ((k * 8 + 4 - t * 32) % 32 + 32) % 32 + 3; o.push({ m: TURM, pos: [k % 2 ? 3.5 : -3.5, -3, z], rot: [0, 0, 0], s: 1 }); } return o; } },
  { name: 'Luftkampf', floor: 'none', bolts: true, text: s => `Zwei Schiffe, darunter ein ${s}, umkreisen sich und feuern Strahlen ab.`,
    make: (t, ship, sc, other) => { const a = t * TAU; return [
      { m: ship, pos: [Math.cos(a) * 3.2, Math.sin(a * 2) * 1.2, 12 + Math.sin(a) * 2], rot: [0, -a + Math.PI / 2, 0.5 * Math.cos(a)], s: sc },
      { m: other, pos: [-Math.cos(a) * 3.2, -Math.sin(a * 2) * 1.2, 12 - Math.sin(a) * 2], rot: [0, -a - Math.PI / 2, -0.5 * Math.cos(a)], s: SHIP_SCALE[SHIPS.indexOf(other)] }]; } },
  { name: 'Stationsanflug', floor: 'none', text: s => `Ein ${s} nähert sich einer Kugelstation mit Parabolschüssel.`,
    make: (t, ship, sc) => [{ m: STATION, pos: [4, 0.4, 26 - t * 4], rot: [0.2, t * 0.7, 0], s: 7 }, { m: ship, pos: [-2.2 + t * 3, -1.4 + Math.sin(t * TAU) * 0.3, 10], rot: [0, -0.5, 0.2], s: sc * 0.55 }] },
  { name: 'Formation', floor: 'ground', text: s => `Drei ${s} fliegen in Keilformation über ein Gitterfeld.`,
    make: (t, ship, sc) => [[0, 0], [-2.6, -1.6], [2.6, -1.6]].map(([x, z], i) => ({ m: ship, pos: [x + Math.sin(t * TAU + i) * 0.3, 0.6 + Math.sin(t * TAU * 2 + i) * 0.2, 14 + z * 1.2 - t * 2], rot: [0, -Math.PI / 2, Math.sin(t * TAU + i) * 0.2], s: sc * 0.75 })) },
  { name: 'Asteroidenfeld', floor: 'none', text: s => `Ein ${s} weicht rotierenden Gesteinsbrocken aus.`,
    make: (t, ship, sc) => { const o = [{ m: ship, pos: [Math.sin(t * TAU) * 1.8, Math.cos(t * TAU * 2) * 0.9, 8], rot: [0, -Math.PI / 2, Math.sin(t * TAU) * 0.6], s: sc * 0.6 }];
      for (let i = 0; i < 7; i++) o.push(rock(i, t, Math.sin(i * 2.3) * 5, Math.cos(i * 1.7) * 3, ((i * 6 - t * 42) % 42 + 42) % 42 + 4)); return o; } },
  { name: 'Planetenhorizont', floor: 'planet', text: s => `Ein ${s} quert den Horizont eines Gitterplaneten.`,
    make: (t, ship, sc) => [{ m: PLANET, pos: [0, -36, 52], rot: [0, t * 1.2, 0.3], s: 34 }, { m: ship, pos: [-6 + t * 12, 3 + Math.sin(t * TAU) * 0.6, 14], rot: [0, 0.2, 0.15], s: sc * 0.8 }] },
  { name: 'Sprungspur', floor: 'streak', text: s => `Ein ${s} springt: die Sterne ziehen sich zu Linien.`,
    make: (t, ship, sc) => [{ m: ship, pos: [Math.sin(t * TAU * 6) * 0.05, Math.sin(t * TAU * 5) * 0.05, 8], rot: [0, -Math.PI / 2, t * TAU * 0.5], s: sc * 0.9 }] },
];
const HUES = [135, 40, 185, 350, 215];

function drawScene(type, shipIndex, k, ctx, time) {
  const t = clamp(time), spec = TYPES[type], ship = SHIPS[shipIndex], hue = HUES[(k * 3) % 5], other = SHIPS[(shipIndex + 1 + (k % 4)) % 5];
  ctx.save(); ctx.globalCompositeOperation = 'source-over'; ctx.fillStyle = '#010204'; ctx.fillRect(0, 0, S, S);
  CAM.pitch = 0; CAM.yaw = 0;
  CAM.x = Math.sin(t * TAU) * 0.25; CAM.y = Math.cos(t * TAU * 2) * 0.12; CAM.roll = Math.sin(t * TAU) * 0.02;   // Kamera atmet leicht
  stars(ctx, (t * 0.3) % 1, hue, spec.floor === 'streak' ? 0.1 + t * 0.35 : 0);                                      // Schicht 1
  if (spec.floor === 'ground') ground(ctx, t, hue); else if (spec.floor === 'trench') ground(ctx, t, hue, -3, true);
  let focus = null, lead = null;
  for (const [back, fade] of [[0.045, 0.1], [0.03, 0.18], [0.015, 0.3], [0, 1]]) {                                  // Schicht 2: Nachleuchten, dann das Bild
    const tt = Math.max(0, t - back), objs = spec.make(tt, ship, SHIP_SCALE[shipIndex], other).sort((a, b) => b.pos[2] - a.pos[2]);
    for (const o of objs) {
      const box = wire(ctx, o.m, place(o.m, o.pos, o.rot, o.s), o.pos, o.m === TURM ? hue - 25 : hue, o.m === ship ? 70 : 56, o.m === ship ? 0.9 : 0.75, fade);
      if (!back && o.m === ship && box) focus = box;
    }
    if (!back) lead = objs;
  }
  if (spec.bolts && lead.length > 1) {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    for (let b = 0; b < 3; b++) { const f = (t * 6 + b / 3) % 1, from = lead[b % 2].pos, to = lead[(b + 1) % 2].pos;
      const p = project(from.map((c, i) => c + (to[i] - c) * f)), q = project(from.map((c, i) => c + (to[i] - c) * clamp(f + 0.12)));
      if (p && q) for (const [w, a] of [[6, 0.15], [2.4, 0.5], [1, 1]]) { ctx.strokeStyle = hsl(hue + 150, 90, w === 1 ? 88 : 62, a); ctx.lineWidth = w; ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); } }
    ctx.restore();
  }
  front(ctx, t, hue, focus, `${SHIP_NAMES[shipIndex].toUpperCase()} · ${spec.name.toUpperCase()}`, `SZENE ${String(k + 1).padStart(2, '0')}/50`);                // Schicht 3
  ctx.restore();
}

function front(ctx, t, hue, box, title, tag) {
  const vg = ctx.createRadialGradient(C, C, 150, C, C, 370); vg.addColorStop(0, 'rgba(0,0,0,0)'); vg.addColorStop(1, 'rgba(0,0,0,0.6)'); ctx.fillStyle = vg; ctx.fillRect(0, 0, S, S);
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = hsl(hue, 80, 55, 0.85); ctx.lineWidth = 1; ctx.beginPath();
  for (const [x, y, dx, dy] of [[14, 14, 1, 1], [S - 14, 14, -1, 1], [14, S - 14, 1, -1], [S - 14, S - 14, -1, -1]]) { ctx.moveTo(x + dx * 30, y); ctx.lineTo(x, y); ctx.lineTo(x, y + dy * 30); }
  ctx.stroke();
  ctx.strokeStyle = hsl(hue, 70, 55, 0.45); ctx.beginPath();                                      // laufende Skala links und rechts
  const off = (t * 96) % 12;
  for (let y = 70; y < S - 70; y += 12) { const major = Math.round((y - off) / 12) % 5 === 0, yy = y - off + 6; if (yy < 60 || yy > S - 60) continue; ctx.moveTo(14, yy); ctx.lineTo(major ? 26 : 20, yy); ctx.moveTo(S - 14, yy); ctx.lineTo(S - (major ? 26 : 20), yy); }
  ctx.stroke();
  if (box && Number.isFinite(box.x1)) {
    const lock = 1 - clamp(t * 4) * 0.12, pad = 10, w = (box.x2 - box.x1) * lock / 2 + pad, h = (box.y2 - box.y1) * lock / 2 + pad, cx = (box.x1 + box.x2) / 2, cy = (box.y1 + box.y2) / 2, a = Math.min(14, w, h);
    ctx.strokeStyle = hsl(hue + 150, 90, 66, 0.95); ctx.lineWidth = 1.1; ctx.beginPath();
    for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) { ctx.moveTo(cx + sx * w, cy + sy * (h - a)); ctx.lineTo(cx + sx * w, cy + sy * h); ctx.lineTo(cx + sx * (w - a), cy + sy * h); }
    ctx.stroke();
  }
  ctx.strokeStyle = hsl(hue, 70, 60, 0.6); ctx.lineWidth = 0.8; ctx.beginPath(); ctx.arc(C, C, 9, 0, TAU);
  ctx.moveTo(C - 22, C); ctx.lineTo(C - 12, C); ctx.moveTo(C + 12, C); ctx.lineTo(C + 22, C); ctx.moveTo(C, C - 22); ctx.lineTo(C, C - 12); ctx.moveTo(C, C + 12); ctx.lineTo(C, C + 22); ctx.stroke();
  ctx.font = '600 14px ui-monospace, Menlo, Consolas, monospace'; ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left'; ctx.fillStyle = hsl(hue, 85, 72, 0.95);
  ctx.fillText(title, 36, 44, 440);
  ctx.font = '600 11px ui-monospace, Menlo, Consolas, monospace'; ctx.fillStyle = hsl(hue, 70, 62, 0.85);
  ctx.fillText(tag, 36, S - 34);
  ctx.textAlign = 'right'; ctx.fillText(`ABSTAND ${String(Math.round(900 - t * 640)).padStart(4, '0')}`, S - 36, S - 34);
  ctx.restore();
  ctx.fillStyle = 'rgba(0,0,0,.16)'; for (let y = 0; y < S; y += 3) ctx.fillRect(0, y, S, 1);
}

export const DRAHT = Object.freeze(Array.from({ length: 50 }, (_, k) => {
  const type = k % 10, ship = Math.floor(k / 10), spec = TYPES[type];
  return Object.freeze({ id: `draht-${String(k + 1).padStart(2, '0')}`, stil: `draht-${String(k + 1).padStart(2, '0')}`, produkt: 'Drahtgitter', titel: `${SHIP_NAMES[ship]} – ${spec.name}`, text: spec.text(SHIP_NAMES[ship]), type, ship, k });
}));

export const DRAHT_SCENES = Object.freeze(Object.fromEntries(DRAHT.map(d =>
  [d.stil, Object.freeze({ draw: (ctx, time) => drawScene(d.type, d.ship, d.k, ctx, time), still: 0.4 })])));

export { builder, place, project, world, wire, stars, ground, front, CAM, hsl, clamp, TAU, S, C, SHIPS, SHIP_NAMES, SHIP_SCALE, STATION, ROCKS, TURM };
