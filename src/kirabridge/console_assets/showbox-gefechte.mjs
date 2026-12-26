// 100 Drahtgitter-Gefechte im selben Stil wie showbox-drahtgitter.mjs: 50 Luftkämpfe und 50 Roboterkämpfe in einer Arena.
// Nutzt dessen Engine (Projektion, Glühen, Nachleuchten, HUD) und fügt Strahlen, Explosionen, Funken, Arena und
// gelenkige Roboterteile hinzu. Eigene Entwürfe, keine Markennamen, keine Logos, kein Ton.
import {
  builder, place, project, world, wire, stars, ground, front, CAM, hsl, clamp, TAU, S, C,
  SHIPS, SHIP_NAMES, SHIP_SCALE, STATION, ROCKS, TURM,
} from './showbox-drahtgitter.mjs';

const lerp = (a, b, t) => a + (b - a) * t;
const ease = v => { const t = clamp(v); return t * t * (3 - 2 * t); };
const hash = n => { const x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };
const add = (a, b) => a.map((c, i) => c + b[i]);
const HUES = [135, 40, 185, 350, 215];

// ---- Effekte -----------------------------------------------------------------------------------------------------------
function beam(ctx, from, to, f, hue, len = 0.14) {            // Strahl von from nach to, f = Fortschritt 0..1
  const p = project(world(from.map((c, i) => c + (to[i] - c) * f))), q = project(world(from.map((c, i) => c + (to[i] - c) * clamp(f + len))));
  if (!p || !q) return;
  ctx.save(); ctx.globalCompositeOperation = 'lighter'; ctx.lineCap = 'round';
  for (const [w, a, l] of [[6, 0.14, 55], [2.4, 0.5, 62], [0.9, 1, 90]]) { ctx.strokeStyle = hsl(hue, 90, l, a); ctx.lineWidth = w; ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); }
  ctx.restore();
}
function sparks(ctx, origin, t, t0, hue, count = 22, reach = 2.6, life = 0.22) {  // Funken- und Trümmerlinien, die nach außen fliegen
  const u = (t - t0) / life; if (u < 0 || u > 1) return;
  ctx.save(); ctx.globalCompositeOperation = 'lighter'; ctx.lineCap = 'round';
  for (let i = 0; i < count; i++) {
    const d = [hash(i) - 0.5, hash(i + 40) * 0.9 + 0.1, hash(i + 80) - 0.5], l = Math.hypot(...d) || 1, k = reach * (0.35 + hash(i + 7)) * u;
    const head = add(origin, [d[0] / l * k, d[1] / l * k - 0.9 * u * u, d[2] / l * k]), tail = add(origin, [d[0] / l * k * 0.7, d[1] / l * k * 0.7 - 0.6 * u * u, d[2] / l * k * 0.7]);
    const p = project(world(head)), q = project(world(tail)); if (!p || !q) continue;
    ctx.strokeStyle = hsl(hue + (i % 3) * 14, 90, 70, (1 - u) * 0.95); ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
  }
  ctx.restore();
}
function explosion(ctx, origin, t, t0, hue) {                    // Drahtgitter-Explosion: Strahlen, Trümmer, Druckring
  const u = (t - t0) / 0.3; if (u < 0 || u > 1) return;
  sparks(ctx, origin, t, t0, hue, 34, 4.2, 0.3);
  const c = project(world(origin)); if (!c) return;
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  for (const [k, a] of [[1, 0.9], [0.7, 0.5]]) { ctx.strokeStyle = hsl(hue + 20, 90, 70, (1 - u) * a); ctx.lineWidth = 1.2; ctx.beginPath(); ctx.ellipse(c[0], c[1], 8 + u * 120 * k, 3 + u * 40 * k, 0, 0, TAU); ctx.stroke(); }
  ctx.fillStyle = hsl(hue, 80, 80, (1 - u) * 0.35); ctx.beginPath(); ctx.arc(c[0], c[1], 6 + u * 26, 0, TAU); ctx.fill();
  ctx.restore();
}

// ---- Luftkämpfe: 10 Choreografien x 5 Paarungen ------------------------------------------------------------------
const sway = (t, k) => Math.sin(t * TAU * 2 + k);
const tail = Math.PI / 2;     // Drehung um Y: Bug zeigt von der Kamera weg ist -PI/2, zur Kamera hin +PI/2
const DOG = [
  { name: 'Kreisduell', text: (a, b) => `Ein ${a} und ein ${b} umkreisen sich und feuern im Wechsel.`,
    make(t, A, B) { const r = t * TAU;
      const a = { m: A.m, s: A.s, pos: [Math.cos(r) * 3.4, Math.sin(r * 2) * 1.2, 13 + Math.sin(r) * 2.4], rot: [0, -r + tail, 0.5 * Math.cos(r)] };
      const b = { m: B.m, s: B.s, pos: [-Math.cos(r) * 3.4, -Math.sin(r * 2) * 1.2, 13 - Math.sin(r) * 2.4], rot: [0, -r - tail, -0.5 * Math.cos(r)] };
      return { objs: [a, b], shots: [[a, b, 0], [b, a, 0.5]] }; } },
  { name: 'Verfolgung', text: (a, b) => `Ein ${a} hängt sich an ein ${b}, das im Zickzack ausweicht.`,
    make(t, A, B) { const path = u => [Math.sin(u * TAU * 2) * 3, Math.cos(u * TAU * 3) * 1.3, 11 + u * 7];
      const b = { m: B.m, s: B.s, pos: path(t), rot: [0, -tail, Math.sin(t * TAU * 2) * 0.8] }, a = { m: A.m, s: A.s, pos: add(path(Math.max(0, t - 0.07)), [0, 0.1, -4.2]), rot: [0, -tail, Math.sin(t * TAU * 2 - 0.5) * 0.7] };
      return { objs: [b, a], shots: [[a, b, 0], [a, b, 0.5]] }; } },
  { name: 'Frontalangriff', text: (a, b) => `Ein ${a} und ein ${b} rasen aufeinander zu, feuern und ziehen aneinander vorbei.`,
    make(t, A, B) { const a = { m: A.m, s: A.s, pos: [-1.8, 0.3, 26 - 19 * t], rot: [0, tail, 0.1 * Math.sin(t * TAU * 3)] }, b = { m: B.m, s: B.s, pos: [1.8, -0.3, 5 + 19 * t], rot: [0, -tail, -0.1] };
      return { objs: [b, a], shots: t < 0.55 ? [[a, b, 0], [b, a, 0.3]] : [] }; } },
  { name: 'Staffelgefecht', text: (a, b) => `Drei ${a} im Keil greifen drei ${b} an, die Strahlen kreuzen sich.`,
    make(t, A, B) { const objs = [], shots = [];
      [[0, 0], [-2.4, 2], [2.4, 2]].forEach(([x, z], i) => objs.push({ m: A.m, s: A.s * 0.7, pos: [-4 + t * 3 + x * 0.6, 0.8 + x * 0.2 + sway(t, i) * 0.2, 15 + z], rot: [0, tail - 0.5, 0.25 * sway(t, i)] }));
      [[0, 0], [-2.4, 2], [2.4, 2]].forEach(([x, z], i) => objs.push({ m: B.m, s: B.s * 0.7, pos: [4 - t * 3 + x * 0.6, -0.6 + x * 0.2 + sway(t, i + 3) * 0.2, 15 - z], rot: [0, -tail - 0.5, 0.25 * sway(t, i + 3)] }));
      for (let i = 0; i < 3; i++) shots.push([objs[i], objs[3 + (i + 1) % 3], i / 3], [objs[3 + i], objs[(i + 2) % 3], i / 3 + 0.5]);
      return { objs, shots }; } },
  { name: 'Loopingduell', text: (a, b) => `Ein ${a} und ein ${b} fliegen gegenläufige Loopings und schießen im Scheitelpunkt.`,
    make(t, A, B) { const r = t * TAU;
      const a = { m: A.m, s: A.s, pos: [-2.6, Math.sin(r) * 2.4, 13 + Math.cos(r) * 2.2], rot: [-r, 0.4, 0] }, b = { m: B.m, s: B.s, pos: [2.6, -Math.sin(r) * 2.4, 13 - Math.cos(r) * 2.2], rot: [r, Math.PI - 0.4, 0] };
      return { objs: [a, b], shots: [[a, b, 0], [b, a, 0.5]] }; } },
  { name: 'Felsenhinterhalt', text: (a, b) => `Ein ${a} lauert hinter rotierenden Felsen und überrascht ein ${b}.`,
    make(t, A, B) { const objs = [], rocks = [[-4, 1.2, 14], [3.5, -1.4, 18], [0.5, 2.4, 22], [-2, -2, 11]];
      rocks.forEach(([x, y, z], i) => objs.push({ m: ROCKS[i], s: 1.2 + i * 0.3, pos: [x, y, z - t * 4 * (1 + i * 0.1)], rot: [t * TAU, t * TAU * 1.4, i] }));
      const b = { m: B.m, s: B.s * 0.8, pos: [-5 + t * 9, 0.4 + Math.sin(t * TAU) * 0.8, 13], rot: [0, 0.1, 0.3] }, a = { m: A.m, s: A.s * 0.8, pos: [3.2 - t * 2, -0.4, 15 - t * 3], rot: [0, -tail * 0.7, -0.2] };
      objs.push(b, a); return { objs, shots: t > 0.35 ? [[a, b, 0], [a, b, 0.4]] : [] }; } },
  { name: 'Kreuzerbeschuss', text: (a, b) => `Ein ${b} unter Beschuss: Jäger vom Typ ${a} umschwärmen ihn, Geschütztürme antworten.`,
    make(t, A, B) { const big = { m: SHIPS[1], s: 2.6, pos: [0, -0.4, 22], rot: [0.1, t * 0.5 + 0.3, 0] }, objs = [big], shots = [];
      for (let i = 0; i < 5; i++) { const r = t * TAU * (i % 2 ? 1 : -1) + i * 1.25; const f = { m: A.m, s: A.s * 0.5, pos: [Math.cos(r) * 5.5, Math.sin(r * 1.5) * 1.6, 17 + Math.sin(r) * 3], rot: [0, -r + (i % 2 ? tail : -tail), 0.4] }; objs.push(f); shots.push([f, big, i * 0.2], [big, f, i * 0.2 + 0.1]); }
      return { objs, shots }; } },
  { name: 'Treffer', text: (a, b) => `Ein ${a} trifft ein ${b}: Der Rumpf zerplatzt in Drahtstücke.`,
    make(t, A, B) { const path = u => [Math.sin(u * TAU * 2) * 2.4, Math.cos(u * TAU * 2) * 1, 11 + u * 6];
      const hit = 0.52, bu = Math.min(t, hit), b = { m: B.m, s: B.s, pos: path(bu), rot: [0, -tail, Math.sin(bu * TAU * 2) * 0.8] }, a = { m: A.m, s: A.s, pos: add(path(Math.max(0, t - 0.08)), [0, 0.1, -4]), rot: [0, -tail, 0.2] };
      return { objs: t < hit ? [b, a] : [a], shots: t < hit ? [[a, b, 0], [a, b, 0.5]] : [], boom: { pos: path(hit), t0: hit } }; } },
  { name: 'Grabenjagd', text: (a, b) => `Ein ${a} jagt ein ${b} durch einen Graben zwischen Türmen und Wänden.`, floor: 'trench',
    make(t, A, B) { const b = { m: B.m, s: B.s * 0.6, pos: [Math.sin(t * TAU * 2) * 1.6, -1.5, 15], rot: [0, -tail, Math.sin(t * TAU * 2) * 0.5] }, a = { m: A.m, s: A.s * 0.6, pos: [Math.sin(t * TAU * 2 - 0.6) * 1.6, -1.5, 9.5], rot: [0, -tail, Math.sin(t * TAU * 2 - 0.6) * 0.5] }, objs = [b, a];
      for (let k = 0; k < 4; k++) objs.push({ m: TURM, s: 1, pos: [k % 2 ? 3.5 : -3.5, -3, ((k * 8 + 4 - t * 32) % 32 + 32) % 32 + 3], rot: [0, 0, 0] });
      return { objs, shots: [[a, b, 0], [a, b, 0.5]] }; } },
  { name: 'Stationsverteidigung', text: (a, b) => `Ein ${a} und ein ${b} kämpfen im Schatten einer Kugelstation.`,
    make(t, A, B) { const r = t * TAU, st = { m: STATION, s: 9, pos: [6, 1.5, 34], rot: [0.2, t * 0.5, 0] };
      const a = { m: A.m, s: A.s * 0.8, pos: [-1 + Math.cos(r) * 3.2, Math.sin(r * 2) * 1, 12 + Math.sin(r) * 2], rot: [0, -r + tail, 0.5 * Math.cos(r)] }, b = { m: B.m, s: B.s * 0.8, pos: [-1 - Math.cos(r) * 3.2, -Math.sin(r * 2) * 1, 12 - Math.sin(r) * 2], rot: [0, -r - tail, -0.5 * Math.cos(r)] };
      return { objs: [st, a, b], shots: [[a, b, 0], [b, a, 0.5], [st, a, 0.25]] }; } },
];

function drawDog(k, ctx, time) {
  const t = clamp(time), type = k % 10, a = Math.floor(k / 10), b = (a + 2 + (k % 3)) % 5, spec = DOG[type], hue = HUES[(k * 2) % 5], hueB = hue + 150;
  ctx.save(); ctx.globalCompositeOperation = 'source-over'; ctx.fillStyle = '#010204'; ctx.fillRect(0, 0, S, S);
  CAM.pitch = 0; CAM.yaw = 0; CAM.x = Math.sin(t * TAU) * 0.3; CAM.y = Math.cos(t * TAU * 2) * 0.15; CAM.roll = Math.sin(t * TAU) * 0.025;
  stars(ctx, (t * 0.3) % 1, hue);
  if (spec.floor === 'trench') ground(ctx, t, hue, -3, true);
  const A = { m: SHIPS[a], s: SHIP_SCALE[a] }, B = { m: SHIPS[b], s: SHIP_SCALE[b] };
  let focus = null, now;
  for (const [back, fade] of [[0.04, 0.1], [0.026, 0.18], [0.013, 0.3], [0, 1]]) {
    const scene = spec.make(Math.max(0, t - back), A, B), objs = [...scene.objs].sort((p, q) => q.pos[2] - p.pos[2]);
    objs.forEach(o => { const box = wire(ctx, o.m, place(o.m, o.pos, o.rot, o.s), o.pos, o.m === B.m ? hueB : hue, 70, o.m === TURM ? 0.75 : 0.9, fade); if (!back && !focus && o.m === A.m && box) focus = box; });
    if (!back) now = scene;
  }
  now.shots.forEach(([from, to, phase], i) => beam(ctx, from.pos, to.pos, ((t * 5 + phase) % 1), i % 2 ? hueB : hue));
  if (now.boom) explosion(ctx, now.boom.pos, t, now.boom.t0, hue + 20);
  front(ctx, t, hue, focus, `${SHIP_NAMES[a].toUpperCase()} GEGEN ${SHIP_NAMES[b].toUpperCase()} · ${spec.name.toUpperCase()}`, `LUFTKAMPF ${String(k + 1).padStart(2, '0')}/50`);
  ctx.restore();
}

// ---- Roboter: Rumpf und gelenkige Teile ----------------------------------------------------------------------------
function chassis() {
  const m = builder(), bl = [-1.2, 0.15, -0.8], pts = [[-1.2, 0.15, -0.8], [1.4, 0.15, -0.8], [1.4, 0.15, 0.8], [-1.2, 0.15, 0.8], [-1.2, 0.75, -0.8], [1.4, 0.3, -0.8], [1.4, 0.3, 0.8], [-1.2, 0.75, 0.8]].map(q => m.p(...q));
  for (const [i, j] of [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]]) m.l(pts[i], pts[j]);
  for (let k = 1; k <= 7; k++) { const f = k / 8, x = -1.2 + 2.6 * f, y = 0.75 + (0.3 - 0.75) * f; m.l(m.p(x, y, -0.8), m.p(x, y, 0.8)); m.l(m.p(x, 0.15, -0.8), m.p(x, y, -0.8)); m.l(m.p(x, 0.15, 0.8), m.p(x, y, 0.8)); }
  m.l(m.p(-1.2, 0.75, 0), m.p(1.4, 0.3, 0)); m.box(-0.9, 0.75, -0.4, -0.2, 0.95, 0.4); void bl;
  return m;
}
function wheel() { const m = builder(), a = m.ring(12, 0.32, 0.12, 'z'), b = m.ring(12, 0.32, -0.12, 'z'), hub = m.ring(5, 0.08, 0.12, 'z'); m.link(a, b); hub.forEach(h => { const c = m.p(0, 0, 0.12); m.l(c, h); }); for (let i = 0; i < 12; i += 2) m.l(a[i], m.p(0, 0, 0.12)); return m; }
function disc() { const m = builder(), pts = [], inner = m.ring(10, 0.25, 0.05, 'y'); for (let i = 0; i < 28; i++) { const a = i * TAU / 28, r = i % 2 ? 1.0 : 1.32; pts.push(m.p(Math.cos(a) * r, 0.05, Math.sin(a) * r)); } pts.forEach((id, i) => m.l(id, pts[(i + 1) % 28])); const low = pts.map(id => m.p(m.v[id][0], -0.05, m.v[id][2])); low.forEach((id, i) => { m.l(id, low[(i + 1) % 28]); m.l(id, pts[i]); }); for (let i = 0; i < 28; i += 4) m.l(pts[i], m.p(0, 0.05, 0)); return m; }
function arm() { const m = builder(); m.box(0, -0.1, -0.1, 1.9, 0.1, 0.1); m.box(1.7, -0.45, -0.5, 2.3, 0.45, 0.5); m.l(m.p(0, 0, 0), m.p(1.7, 0, 0)); const piv = m.ring(8, 0.22, 0, 'z'); piv.forEach((id, i) => m.l(id, piv[(i + 3) % 8])); return m; }
function plate() { const m = builder(); m.box(0, -0.04, -0.75, 1.5, 0.04, 0.75); for (let k = 1; k <= 5; k++) m.l(m.p(k * 0.25, 0.04, -0.75), m.p(k * 0.25, 0.04, 0.75)); m.l(m.p(0, 0.04, 0), m.p(1.5, 0.04, 0)); return m; }
function drum() { const m = builder(), n = 20, ra = [], rb = []; for (let i = 0; i < n; i++) { const a = i * TAU / n, r = i % 2 ? 0.48 : 0.64; ra.push(m.p(Math.cos(a) * r, Math.sin(a) * r, 0.7)); rb.push(m.p(Math.cos(a) * r, Math.sin(a) * r, -0.7)); } ra.forEach((id, i) => { m.l(id, ra[(i + 1) % n]); m.l(rb[i], rb[(i + 1) % n]); m.l(id, rb[i]); }); const axle = m.ring(6, 0.12, 0.9, 'z'); const axle2 = m.ring(6, 0.12, -0.9, 'z'); m.link(axle, axle2); return m; }
const CHASSIS = chassis(), WHEEL = wheel(), DISC = disc(), ARM = arm(), PLATE = plate(), DRUM = drum();
const ROBOT_NAMES = ['Rammer', 'Wirbler', 'Hammerbot', 'Kipper', 'Trommler'];
const WHEELS = [[0.85, 0.1, 0.95], [0.85, 0.1, -0.95], [-0.85, 0.1, 0.95], [-0.85, 0.1, -0.95]];

function robot(kind, pos, yaw, t, swing = 0.3, flip = 0, roll = 0) {         // liefert alle Teile als Objekte der Engine
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cf = Math.cos(flip), sf = Math.sin(flip);
  const K = 1.8, at = o => { const off = [o[0] * K, o[1] * K, o[2] * K], x = off[0] * cy + off[2] * sy, z = -off[0] * sy + off[2] * cy; return [pos[0] + x * cf - off[1] * sf, pos[1] + x * sf + off[1] * cf, pos[2] + z]; };
  const part = (m, off, spin, s = 1) => ({ m, pos: at(off), rot: [roll, yaw, flip], s: s * K, spin });
  const out = [part(CHASSIS, [0, 0, 0])];
  WHEELS.forEach(w => out.push(part(WHEEL, w, ['z', -t * TAU * 6])));
  if (kind === 1) out.push(part(DISC, [0.2, 0.98, 0], ['y', t * TAU * 18]));
  if (kind === 2) out.push(part(ARM, [-0.6, 0.78, 0], ['z', -1.5 + 2.9 * swing]));
  if (kind === 3) out.push(part(PLATE, [1.4, 0.3, 0], ['z', swing * 1.3]));
  if (kind === 4) out.push(part(DRUM, [1.0, 0.45, 0], ['z', t * TAU * 16]));
  return out;
}

// ---- Arena ----------------------------------------------------------------------------------------------------------------
const FLOOR = -0.78, X0 = -9, X1 = 9, Z0 = 7, Z1 = 25;
function arena(ctx, t, hue, pit) {
  const seg = (a, b, alpha, w = 0.8) => { const p = project(world(a)), q = project(world(b)); if (!p || !q) return; ctx.strokeStyle = hsl(hue, 80, 58, alpha); ctx.lineWidth = w; ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); };
  ctx.save(); ctx.globalCompositeOperation = 'lighter';
  for (let x = X0; x <= X1; x++) seg([x, FLOOR, Z0], [x, FLOOR, Z1], x % 3 ? 0.18 : 0.34);
  for (let z = Z0; z <= Z1; z++) seg([X0, FLOOR, z], [X1, FLOOR, z], z % 3 ? 0.18 : 0.34);
  for (const [a, b] of [[[X0, Z0], [X1, Z0]], [[X1, Z0], [X1, Z1]], [[X1, Z1], [X0, Z1]], [[X0, Z1], [X0, Z0]]]) for (const h of [0, 0.5, 1.1]) seg([a[0], FLOOR + h, a[1]], [b[0], FLOOR + h, b[1]], h ? 0.5 : 0.8, h === 1.1 ? 1.3 : 0.9);
  for (let i = 0; i <= 6; i++) { for (const [x, z] of [[X0 + i * 3, Z0], [X0 + i * 3, Z1], [X0, Z0 + i * 3], [X1, Z0 + i * 3]]) seg([x, FLOOR, z], [x, FLOOR + 1.1, z], 0.5); }
  for (const [x, z] of [[X0, Z0], [X1, Z0], [X0, Z1], [X1, Z1]]) { seg([x, FLOOR, z], [x, FLOOR + 2, z], 0.9, 1.3); seg([x - 0.3, FLOOR + 2, z], [x + 0.3, FLOOR + 2, z], 0.5 + 0.4 * Math.sin(t * TAU * 6)); }
  if (pit) { for (let i = 0; i <= 8; i++) { const f = i / 8; seg([pit[0] + f * 3, FLOOR, pit[1]], [pit[0] + f * 3, FLOOR, pit[1] + 3], 0.8); seg([pit[0], FLOOR, pit[1] + f * 3], [pit[0] + 3, FLOOR, pit[1] + f * 3], 0.8); seg([pit[0] + f * 3, FLOOR, pit[1]], [pit[0] + f * 3 - 1.5, FLOOR - 1.4, pit[1] + 1.5], 0.25); } }
  ctx.restore();
}

const MID = 16, FY = -0.45;     // Mitte der Arena und Höhe der Roboterursprünge
const hop = (u, h = 0.35) => Math.max(0, Math.sin(clamp(u) * Math.PI)) * h;
const BOT = [
  { name: 'Rammstoß', text: (a, b) => `${a} und ${b} rasen aufeinander zu und prallen mitten in der Arena zusammen.`,
    make(t, a, b) { const u = ease(t / 0.42), hitT = 0.42, back = t > hitT ? 1 - Math.exp(-(t - hitT) * 7) : 0, lunge = t > 0.72 ? ease((t - 0.72) / 0.1) : 0;
      return { bots: [{ k: a, pos: [lerp(-7.5, -1.1, u) - back * 1.6 + lunge * 1.2, FY + hop((t - hitT) * 5) * (t > hitT ? 1 : 0), MID], yaw: 0, swing: ease((t - 0.3) * 4) }, { k: b, pos: [lerp(7.5, 1.1, u) + back * 1.6 - lunge * 1.2, FY + hop((t - hitT) * 5) * (t > hitT ? 1 : 0), MID], yaw: Math.PI, swing: ease((t - 0.3) * 4) }], hits: [[[0, FY + 0.4, MID], hitT], [[0, FY + 0.4, MID], 0.8]] }; } },
  { name: 'Wirbelangriff', text: (a, b) => `${a} kreist um ${b}, zieht den Kreis enger und trifft.`,
    make(t, a, b) { const r = lerp(6.5, 1.9, ease(t / 0.7)), ang = t * TAU * 1.5, pos = [Math.cos(ang) * r, FY, MID + Math.sin(ang) * r * 0.7];
      return { bots: [{ k: a, pos, yaw: -ang - Math.PI / 2 - 0.4, swing: 0.5 }, { k: b, pos: [Math.sin(t * TAU * 4) * 0.15 + (t > 0.7 ? (t - 0.7) * 5 : 0), FY, MID], yaw: ang * 0.5, swing: 0.3 }], hits: [[[0, FY + 0.5, MID], 0.7], [[0.4, FY + 0.5, MID], 0.85]] }; } },
  { name: 'Hammerschlag', text: (a, b) => `${a} holt aus und schlägt ${b} mit voller Wucht.`,
    make(t, a, b) { const sw = t < 0.4 ? 0 : t < 0.55 ? ease((t - 0.4) / 0.15) : 1 - ease((t - 0.7) / 0.3) * 0.9, x = lerp(-6, -1.8, ease(t / 0.38)), shove = t > 0.55 ? 1 - Math.exp(-(t - 0.55) * 9) : 0;
      return { bots: [{ k: a, pos: [x, FY, MID], yaw: 0, swing: t < 0.4 ? 0.03 : sw }, { k: b, pos: [1.6 + shove * 2.4, FY + hop((t - 0.55) * 4, 0.25) * (t > 0.55 ? 1 : 0), MID], yaw: Math.PI + shove * 0.5, swing: 0.3 }], hits: [[[0.4, FY + 0.5, MID], 0.55]] }; } },
  { name: 'Überschlag', text: (a, b) => `${a} fährt unter ${b}, hebt ihn an und wirft ihn auf den Rücken.`,
    make(t, a, b) { const lift = ease((t - 0.38) / 0.3), land = ease((t - 0.72) / 0.1), x = lerp(-6.5, -0.4, ease(t / 0.38));
      return { bots: [{ k: a, pos: [x, FY, MID], yaw: 0, swing: ease((t - 0.35) / 0.2) * (t < 0.7 ? 1 : 0.2) }, { k: b, pos: [1.2 + lift * 2.4, FY + Math.sin(lift * Math.PI) * 3, MID], yaw: 0, flip: lift * Math.PI, swing: 0.3 }], hits: [[[0.9, FY + 0.5, MID], 0.4], [[3.5, FY + 0.2, MID], 0.76 + land * 0]] }; } },
  { name: 'Arenakreisen', text: (a, b) => `${a} und ${b} umkreisen sich, während die Kamera die Arena umrundet.`, orbit: true,
    make(t, a, b) { const ang = t * TAU; return { bots: [{ k: a, pos: [Math.cos(ang) * 3.4, FY, MID + Math.sin(ang) * 3.4], yaw: -ang - Math.PI / 2 }, { k: b, pos: [-Math.cos(ang) * 3.4, FY, MID - Math.sin(ang) * 3.4], yaw: -ang + Math.PI / 2 }], hits: [] }; } },
  { name: 'In die Ecke', text: (a, b) => `${a} schiebt ${b} Stück für Stück gegen die Wand.`,
    make(t, a, b) { const push = ease(t / 0.85), z = lerp(MID - 1, Z1 - 1.2, push);
      return { bots: [{ k: a, pos: [-0.2, FY, z - 2.6], yaw: -Math.PI / 2, swing: 0.4 }, { k: b, pos: [0.2 + Math.sin(t * TAU * 6) * 0.08, FY, z], yaw: Math.PI / 2 + Math.sin(t * TAU * 5) * 0.15, swing: 0.3 }], hits: [[[0, FY + 0.3, z - 1.2], 0.2], [[0, FY + 0.3, z - 1.2], 0.5], [[0, FY + 0.3, z - 1.2], 0.8]] }; } },
  { name: 'Grube', text: (a, b) => `${a} drängt ${b} an den Rand der Grube, und er stürzt hinein.`, pit: [3, 14],
    make(t, a, b) { const push = ease(t / 0.55), fall = clamp((t - 0.6) / 0.3), x = lerp(-1, 4.5, push);
      return { bots: [{ k: a, pos: [x - 2.6 - fall * 0.2, FY, 15.5], yaw: 0, swing: 0.4 }, { k: b, pos: [x + 0.3 + fall * 0.6, FY - fall * fall * 3.2, 15.5], yaw: 0 + fall * 0.4, flip: fall * 1.1, swing: 0.3 }], hits: [[[x - 1, FY + 0.3, 15.5], 0.3], [[4.8, FY, 15.5], 0.62]] }; } },
  { name: 'Funkenregen', text: (a, b) => `${a} und ${b} schleifen Seite an Seite aneinander entlang, Funken sprühen.`,
    make(t, a, b) { const z = lerp(Z0 + 2, Z1 - 2, ease(t)); return { bots: [{ k: a, pos: [-0.95, FY, z], yaw: Math.PI / 2, swing: 0.5 }, { k: b, pos: [0.95, FY, z - 0.4 * Math.sin(t * TAU * 3)], yaw: Math.PI / 2 + 0.1, swing: 0.5 }], hits: Array.from({ length: 8 }, (_, i) => [[0, FY + 0.3, lerp(Z0 + 2, Z1 - 2, ease(i / 8 + 0.1))], i / 8 + 0.05]), sustain: true }; } },
  { name: 'Dreikampf', text: (a, b) => `Drei Roboter, darunter ${a} und ${b}, jagen sich quer durch die Arena.`,
    make(t, a, b) { const c = (a + 2) % 5, ang = t * TAU, bots = [a, b, c].map((k, i) => ({ k, pos: [Math.cos(ang * (i + 1) * 0.5 + i * 2.1) * 5.5, FY, MID + Math.sin(ang * (i + 1) * 0.5 + i * 2.1) * 3.6], yaw: -(ang * (i + 1) * 0.5 + i * 2.1) - Math.PI / 2 + 0.3, swing: 0.5 }));
      return { bots, hits: [[[0, FY + 0.3, MID], 0.3], [[2, FY + 0.3, MID + 1], 0.62], [[-2, FY + 0.3, MID - 1], 0.85]] }; } },
  { name: 'Rückzug und Angriff', text: (a, b) => `${b} weicht in die Ecke aus, ${a} setzt nach und trifft.`,
    make(t, a, b) { const retreat = ease(t / 0.4), charge = ease((t - 0.4) / 0.35), bx = lerp(2, 7, retreat), ax = lerp(-6, 5.8, charge) - (t < 0.4 ? 0 : 0);
      return { bots: [{ k: a, pos: [ax, FY, lerp(MID, MID + 3, retreat * 0.5)], yaw: -0.2 * (1 - charge), swing: ease((t - 0.6) * 3) }, { k: b, pos: [bx + (t > 0.75 ? (t - 0.75) * 3 : 0), FY, lerp(MID, MID + 3.5, retreat)], yaw: Math.PI - 0.3, swing: 0.3 }], hits: [[[6.8, FY + 0.4, MID + 3.4], 0.78], [[6.8, FY + 0.4, MID + 3.4], 0.9]] }; } },
];

function drawBot(k, ctx, time) {
  const t = clamp(time), type = k % 10, a = Math.floor(k / 10), b = (a + 1 + (k % 4)) % 5, spec = BOT[type], hue = HUES[(k * 2 + 1) % 5], hueB = hue + 150;
  ctx.save(); ctx.globalCompositeOperation = 'source-over'; ctx.fillStyle = '#010204'; ctx.fillRect(0, 0, S, S);
  CAM.pivot = [0, FY, MID]; CAM.pitch = 0.5; CAM.yaw = spec.orbit ? t * TAU * 0.5 : Math.sin(t * TAU) * 0.12;
  CAM.x = 0; CAM.y = 0; CAM.roll = 0;
  stars(ctx, (t * 0.2) % 1, hue);
  arena(ctx, t, hue, spec.pit);
  let focus = null, now;
  for (const [back, fade] of [[0.04, 0.1], [0.026, 0.18], [0.013, 0.3], [0, 1]]) {
    const tt = Math.max(0, t - back), scene = spec.make(tt, a, b), objs = [];
    scene.bots.forEach((bot, i) => robot(bot.k, bot.pos, bot.yaw, tt, bot.swing ?? 0.3, bot.flip ?? 0).forEach(o => objs.push({ ...o, hue: i === 0 ? hue : i === 1 ? hueB : hue + 70, main: i === 0 && o.m === CHASSIS })));
    objs.sort((p, q) => (q.pos[2] - p.pos[2]));
    for (const o of objs) { const box = wire(ctx, o.m, place(o.m, o.pos, o.rot, o.s, o.spin), o.pos, o.hue, 70, 0.85, fade); if (!back && o.main && box) focus = box; }
    if (!back) now = scene;
  }
  for (const [origin, t0] of now.hits) sparks(ctx, origin, t, t0, hue + 30, 24, 2.4, 0.22);
  if (now.sustain) { const z = lerp(Z0 + 2, Z1 - 2, ease(t)); sparks(ctx, [0, FY + 0.3, z], (t * 8) % 1, 0, hue + 30, 16, 1.4, 0.9); }
  front(ctx, t, hue, focus, `${ROBOT_NAMES[a].toUpperCase()} GEGEN ${ROBOT_NAMES[b].toUpperCase()} · ${spec.name.toUpperCase()}`, `ARENA ${String(k + 1).padStart(2, '0')}/50`);
  ctx.restore();
}

// ---- Verzeichnis im selben Format wie ABLAEUFE und DRAHT ---------------------------------------------------------------
const entry = (prefix, produkt, k, titel, text, draw) => Object.freeze({ id: `${prefix}-${String(k + 1).padStart(2, '0')}`, stil: `${prefix}-${String(k + 1).padStart(2, '0')}`, produkt, titel, text, k, draw });
export const LUFTKAEMPFE = Object.freeze(Array.from({ length: 50 }, (_, k) => {
  const a = Math.floor(k / 10), b = (a + 2 + (k % 3)) % 5, spec = DOG[k % 10];
  return entry('luft', 'Luftkampf', k, `${SHIP_NAMES[a]} gegen ${SHIP_NAMES[b]} – ${spec.name}`, spec.text(SHIP_NAMES[a], SHIP_NAMES[b]), (ctx, time) => drawDog(k, ctx, time));
}));
export const ROBOTERKAEMPFE = Object.freeze(Array.from({ length: 50 }, (_, k) => {
  const a = Math.floor(k / 10), b = (a + 1 + (k % 4)) % 5, spec = BOT[k % 10];
  return entry('arena', 'Roboterkampf', k, `${ROBOT_NAMES[a]} gegen ${ROBOT_NAMES[b]} – ${spec.name}`, spec.text(ROBOT_NAMES[a], ROBOT_NAMES[b]), (ctx, time) => drawBot(k, ctx, time));
}));
export const GEFECHTE = Object.freeze([...LUFTKAEMPFE, ...ROBOTERKAEMPFE]);
export const GEFECHT_SCENES = Object.freeze(Object.fromEntries(GEFECHTE.map(g => [g.stil, Object.freeze({ draw: g.draw, still: 0.45 })])));
