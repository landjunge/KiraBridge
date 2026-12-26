import { ABLAUF_SCENES } from './showbox-ablaeufe.mjs';
import { DRAHT_SCENES } from './showbox-drahtgitter.mjs';
import { GEFECHT_SCENES } from './showbox-gefechte.mjs';

const SIZE = 512;
const DURATION = 6000;
const TAU = Math.PI * 2;

const clamp = (value, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const mix = (from, to, portion) => from + (to - from) * portion;
const smooth = value => {
  const t = clamp(value);
  return t * t * (3 - 2 * t);
};

function path(ctx, points, fill, stroke, weight = 1) {
  ctx.beginPath();
  ctx.moveTo(...points[0]);
  for (const point of points.slice(1)) ctx.lineTo(...point);
  ctx.closePath();
  if (fill) {
    ctx.fillStyle = fill;
    ctx.fill();
  }
  if (stroke) {
    ctx.lineWidth = weight;
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }
}

function ellipse(ctx, x, y, rx, ry, fill, stroke, weight = 1, angle = 0) {
  ctx.beginPath();
  ctx.ellipse(x, y, rx, ry, angle, 0, TAU);
  if (fill) {
    ctx.fillStyle = fill;
    ctx.fill();
  }
  if (stroke) {
    ctx.lineWidth = weight;
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }
}

function line(ctx, x1, y1, x2, y2, color, width = 1) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.lineWidth = width;
  ctx.strokeStyle = color;
  ctx.stroke();
}

function glow(ctx, x, y, distance, center, edge) {
  const gradient = ctx.createRadialGradient(x, y, 0, x, y, distance);
  gradient.addColorStop(0, center);
  gradient.addColorStop(1, edge);
  ctx.fillStyle = gradient;
  ctx.fillRect(x - distance, y - distance, distance * 2, distance * 2);
}

const COMIC = {
  ink: '#260e31', paper: '#fff3d4', cream: '#ffdd83', light: '#ff8abd', pink: '#f22c83',
  purple: '#66267e', violet: '#ae64ad', dark: '#471659', cherry: '#a72768',
};

function halftone(ctx, x, y, width, height, pitch, radius, color) {
  ctx.fillStyle = color;
  ctx.beginPath();
  for (let row = y; row < y + height; row += pitch) {
    const offset = (row - y) % (2 * pitch) === 0 ? 0 : pitch / 2;
    for (let column = x + offset; column < x + width; column += pitch) {
      const size = radius * mix(0.5, 1, (row - y) / height);
      ctx.moveTo(column + size, row);
      ctx.arc(column, row, size, 0, TAU);
    }
  }
  ctx.fill();
}

function burst(ctx, x, y, radius, color, rotation = 0, rays = 12) {
  const points = Array.from({ length: rays * 2 }, (_, index) => {
    const angle = rotation + index * Math.PI / rays;
    const size = index % 2 ? radius * 0.52 : radius * (0.8 + (index % 6) / 20);
    return [x + Math.cos(angle) * size, y + Math.sin(angle) * size];
  });
  path(ctx, points, color, COMIC.ink, 4);
}

function comicLettering(ctx, word, x, y, size, color) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(-0.15);
  ctx.transform(1, 0, -0.15, 1, 0, 0);
  ctx.font = `900 ${size}px system-ui, sans-serif`;
  ctx.lineJoin = 'round';
  ctx.strokeStyle = COMIC.ink;
  ctx.lineWidth = 9;
  ctx.strokeText(word, 0, 3);
  ctx.fillStyle = color;
  ctx.fillText(word, 0, 0);
  ctx.restore();
}

function courier(ctx, x, y, scale, tilt) {
  const { ink, paper, cream, light, pink, purple, violet, dark, cherry } = COMIC;
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(scale, scale);
  ctx.rotate(tilt);
  ctx.lineJoin = 'round';

  // The sleeve and scarf overlap the unevenly inked helmet silhouette.
  path(ctx, [[18, 68], [58, 60], [117, 92], [140, 171], [-60, 171], [-58, 115], [-32, 79]], dark, ink, 8);
  path(ctx, [[-58, 138], [-25, 115], [-2, 120], [19, 170], [-60, 170]], violet, ink, 5);
  path(ctx, [[25, 101], [47, 150], [85, 170], [95, 140], [78, 111]], purple, ink, 5);
  path(ctx, [[10, 65], [64, 77], [118, 47], [193, 44], [166, 68], [189, 79], [107, 112], [48, 113], [6, 94]], pink, ink, 7);
  line(ctx, 93, 91, 151, 63, light, 6);
  line(ctx, 134, 83, 171, 71, paper, 4);
  path(ctx, [[73, 123], [138, 96], [181, 111], [157, 125], [177, 139], [118, 157], [84, 150]], cherry, ink, 5);

  ellipse(ctx, -5, -12, 88, 85, purple, ink, 9, -0.2);
  ellipse(ctx, -17, -33, 75, 58, pink, null, 0, -0.29);
  path(ctx, [[-75, -45], [-45, -70], [-8, -77], [-34, -60], [-38, -49], [-64, -35]], light);
  ellipse(ctx, -58, -37, 7, 12, paper, null, 0, 0.69);
  ctx.beginPath();
  ctx.moveTo(-74, -12);
  ctx.bezierCurveTo(-52, -44, 49, -55, 74, -24);
  ctx.bezierCurveTo(93, 0, 68, 34, 21, 44);
  ctx.bezierCurveTo(-24, 53, -78, 32, -74, -12);
  ctx.fillStyle = ink;
  ctx.fill();
  ctx.save();
  ctx.clip();
  path(ctx, [[-80, -12], [39, -49], [68, -36], [-46, 7], [-85, 22]], dark);
  ellipse(ctx, -16, 5, 13, 19, paper, null, 0, -0.21);
  ellipse(ctx, 33, -2, 9, 15, paper, null, 0, -0.24);
  ellipse(ctx, -11, 6, 5, 11, pink);
  ellipse(ctx, 36, -4, 4, 8, pink);
  line(ctx, -74, -1, -28, -19, light, 3);
  line(ctx, 24, 28, 63, 12, violet, 4);
  ctx.restore();
  ellipse(ctx, -71, 16, 19, 23, cream, ink, 6, -0.25);
  ellipse(ctx, -72, 18, 7, 10, pink, ink, 3, -0.25);
  line(ctx, -24, 64, 21, 74, ink, 5);
  line(ctx, 39, 68, 53, 60, light, 5);
  ctx.restore();
}

function comic(ctx, time) {
  const { ink, paper, cream, light, pink, violet, dark, cherry } = COMIC;
  const beat = Math.floor(time * 3);
  const inBeat = time * 3 - beat;
  const pulse = (1 - smooth(inBeat * 2)) * (beat === 1 ? 10 : 4);
  ctx.fillStyle = paper;
  ctx.fillRect(0, 0, SIZE, SIZE);
  const main = [[18, 19], [493, 19], [490, 301], [18, 375]];
  ctx.save();
  path(ctx, main, beat === 1 ? cream : light);
  ctx.clip();
  halftone(ctx, 16, 14, 482, 374, 11, 3.8, beat === 1 ? '#ef7a94' : '#dc4e9f');
  path(ctx, [[190, 210], [0, 146], [0, 258], [225, 251], [460, 420], [531, 373], [465, 310]], pink);
  for (let index = 0; index < 17; index += 1) {
    const y = 16 + index * 23;
    line(ctx, 0, y, 65 + index * 9, y - (12 + index * 2), index % 4 === 0 ? paper : '#984173', index % 4 === 0 ? 5 : 2);
  }
  burst(ctx, 400, 135, 192, beat === 1 ? paper : cream, time * 0.35, 18);
  courier(ctx, 164 + pulse, 192 + Math.sin(time * TAU) * 5, beat === 1 ? 1.33 : 1.2, -0.17 + inBeat * 0.12);
  if (beat === 1) comicLettering(ctx, 'BAM!', 310, 154, 61, pink);
  else comicLettering(ctx, 'ZACK!', 276, 155, 61, paper);
  ctx.restore();
  path(ctx, main, null, ink, 5);

  const left = [[18, 395], [240, 359], [203, 494], [18, 494]];
  ctx.save();
  path(ctx, left, dark);
  ctx.clip();
  halftone(ctx, 20, 365, 233, 137, 8, 2.4, violet);
  const starX = 129 + 12 * Math.sin(time * TAU);
  burst(ctx, starX, 435, beat === 1 ? 75 : 55, beat === 2 ? light : cream, 0.8 + time * TAU / 3, 10);
  ellipse(ctx, starX, 435, 10, 9, paper, ink, 4);
  ctx.restore();
  path(ctx, left, null, ink, 5);

  const right = [[260, 355], [490, 321], [493, 494], [223, 494]];
  ctx.save();
  path(ctx, right, beat === 2 ? cream : pink);
  ctx.clip();
  halftone(ctx, 229, 321, 265, 172, 9, 2.9, beat === 2 ? '#ee8d80' : cherry);
  for (let index = 0; index < 13; index += 1) {
    line(ctx, 302 + index * 17, 332, 259 + index * 23, 464, index % 3 === 0 ? paper : ink, index % 3 === 0 ? 3 : 1.4);
  }
  burst(ctx, 412, 479, 87 + pulse, paper, -0.6 - time * 0.4, 10);
  if (beat === 2) comicLettering(ctx, 'LOS!', 325, 466, 44, dark);
  else burst(ctx, 421, 461, 29, pink, -0.5, 5);
  ctx.restore();
  path(ctx, right, null, ink, 5);
}

function randomSequence(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 0x100000000;
  };
}

const random = randomSequence(0x4142f9);
const stars = Array.from({ length: 64 }, () => [random() * SIZE, random() * SIZE, random()]);
const particles = Array.from({ length: 244 }, (_, index) => ({
  angle: random() * TAU,
  radius: 45 + random() * 200,
  depth: random(),
  speed: 0.4 + random(),
  turn: random() * TAU,
  along: index / 244,
  width: 0.75 + random() * 2.4,
}));

function atmosphericGrid(ctx, origin, color) {
  for (let index = 0; index < 14; index += 1) {
    const x = -230 + index * 77;
    line(ctx, 256 + (x - 256) * 0.02, origin, x, SIZE, color);
  }
  for (let index = 0; index < 13; index += 1) {
    const y = origin + Math.pow(index / 12, 2.8) * (SIZE - origin);
    line(ctx, 0, y, SIZE, y, color);
  }
}

function specks(ctx, time, colors) {
  for (const [x, y, strength] of stars) {
    ctx.globalAlpha = 0.15 + strength * 0.34 + 0.12 * Math.sin(time * TAU * 2 + strength * 12);
    ellipse(ctx, x, y, 0.65 + strength, 0.65 + strength, colors[strength > 0.68 ? 0 : 1]);
  }
  ctx.globalAlpha = 1;
}

function orbitFrame(ctx, time) {
  const t = time * TAU;
  const gradient = ctx.createLinearGradient(0, 0, SIZE, SIZE);
  gradient.addColorStop(0, '#081929');
  gradient.addColorStop(0.52, '#10102e');
  gradient.addColorStop(1, '#062934');
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, SIZE, SIZE);
  glow(ctx, 265, 237, 255, '#066b7961', '#041a2200');
  atmosphericGrid(ctx, 316, '#65f5ef17');
  specks(ctx, time, ['#ccff9d', '#a8fff4']);

  for (let index = 0; index < 5; index += 1) {
    const width = 145 + index * 13;
    ellipse(ctx, 256, 244, width, 43 + index * 15, null, ['#5efcf52e', '#4885c445', '#73cef92c', '#9d83eb25', '#83ffa915'][index], 1.4, -0.48 + index * 0.19);
  }
  ctx.setLineDash([2, 6]);
  ellipse(ctx, 256, 244, 211, 210, null, '#aaffef42');
  ctx.setLineDash([]);
  for (let index = 0; index < 18; index += 1) {
    const angle = index * TAU / 18 + t * 0.25;
    const x = 256 + Math.cos(angle) * 202;
    const y = 244 + Math.sin(angle) * 202;
    line(ctx, x, y, x + Math.cos(angle) * 8, y + Math.sin(angle) * 8, '#b8fff16f', 1.3);
  }

  // The vortex tightens into a luminous heart, then releases the same particles.
  const gathering = smooth((time - 0.05) / 0.37) * (1 - smooth((time - 0.66) / 0.30));
  const heartbeat = 1 + Math.pow(Math.max(0, Math.sin(t * 3)), 5) * 0.045;
  const flare = 0.55 + gathering * 0.4;
  ctx.globalCompositeOperation = 'screen';
  ctx.globalAlpha = flare;
  glow(ctx, 254, 226, 150, '#5686a89b', '#110c2000');
  ctx.globalAlpha = gathering * 0.73;
  glow(ctx, 211, 195, 106, '#84fdac74', '#180b2500');
  glow(ctx, 304, 194, 110, '#5dd2ff83', '#180b2500');
  ctx.globalAlpha = 1;
  for (const particle of particles) {
    const angle = particle.angle + t * (particle.depth < 0.42 ? -1 : 1);
    const center = 255 + Math.sin(t + particle.turn) * 12;
    const radius = particle.radius * (0.75 + 0.2 * Math.cos(t + particle.turn));
    const orbitalX = center + Math.cos(angle) * radius;
    const orbitalY = 240 + Math.sin(angle) * radius * (0.3 + particle.depth * 0.55);
    const shape = particle.along * TAU;
    const size = heartbeat * mix(0.46, 1.03, Math.pow(particle.depth, 0.65));
    const drift = (1 - gathering) * 17 + 3;
    const heartX = 256 + 8.6 * 16 * Math.pow(Math.sin(shape), 3) * size + Math.cos(angle) * drift;
    const heartY = 235 - 8.6 * (13 * Math.cos(shape) - 5 * Math.cos(2 * shape) - 2 * Math.cos(3 * shape) - Math.cos(4 * shape)) * size + Math.sin(angle) * drift;
    const x = mix(orbitalX, heartX, gathering);
    const y = mix(orbitalY, heartY, gathering);
    const tail = (1 - gathering) * particle.speed * 13 + 2;
    const hue = 144 + particle.depth * 107 - gathering * Math.sin(shape) * 25;
    const brightness = 56 + particle.depth * 30 + gathering * 9;
    const color = `hsl(${hue} 98% ${brightness}%)`;
    ctx.globalAlpha = 0.2 + particle.depth * 0.63;
    line(ctx, x, y, x + Math.sin(angle) * tail, y - Math.cos(angle) * tail, color, particle.width * 0.75);
    ellipse(ctx, x, y, particle.width, particle.width, color);
    if (particle.depth > 0.94) {
      ctx.globalAlpha = 0.38 + Math.sin(t * 4 + particle.turn) * 0.18;
      line(ctx, x - 5, y, x + 5, y, '#e5fff7', 1.15);
      line(ctx, x, y - 5, x, y + 5, '#e5fff7', 1.15);
    }
  }
  ctx.globalCompositeOperation = 'source-over';
  ctx.globalAlpha = 1;
}

const FIRST_GATE = [116, 330];
const SECOND_GATE = [391, 177];

function tracePoint(phase) {
  const t = phase * TAU;
  const step = (1 - Math.cos(t)) / 2;
  // The endpoints of both arcs are exactly the centers of the two targets.
  return [mix(FIRST_GATE[0], SECOND_GATE[0], step) + 47 * Math.sin(t),
    mix(FIRST_GATE[1], SECOND_GATE[1], step) - 104 * Math.sin(t) + 45 * Math.sin(t * 2)];
}

function ringTarget(ctx, goal, time, trigger, primary, secondary) {
  const [x, y] = goal;
  const distance = Math.min(Math.abs(time - trigger), 1 - Math.abs(time - trigger));
  const charge = 1 - smooth(distance * 10);
  ctx.save();
  ctx.globalAlpha = 0.48 + charge * 0.5;
  glow(ctx, x, y, 120 + 20 * charge, `${primary}92`, `${primary}00`);
  ctx.translate(x, y);
  ctx.rotate(-0.5);
  ellipse(ctx, 0, 0, 58 + charge * 15, 39 + charge * 10, null, `${secondary}80`, 1.3);
  ellipse(ctx, 0, 0, 49, 33, null, `${primary}b9`, 3);
  ellipse(ctx, 0, 0, 41, 28, null, `${secondary}d6`, 2);
  ctx.setLineDash([11, 8]);
  ellipse(ctx, 0, 0, 69, 48, null, `${primary}b4`, 2.2);
  ctx.setLineDash([]);
  for (let index = 0; index < 12; index += 1) {
    const angle = index * TAU / 12 + time * TAU;
    line(ctx, Math.cos(angle) * 50, Math.sin(angle) * 33, Math.cos(angle) * 57, Math.sin(angle) * 37, secondary, 1.6);
  }
  ellipse(ctx, 0, 0, 10 + charge * 4, 7 + charge * 3, secondary);
  ellipse(ctx, 0, 0, 3.5 + charge * 2, 3.5 + charge * 2, '#fff5e0');
  ctx.restore();
}

function lightCity(ctx, time) {
  const gradient = ctx.createLinearGradient(0, 0, 0, SIZE);
  gradient.addColorStop(0, '#0f0823');
  gradient.addColorStop(0.48, '#40184d');
  gradient.addColorStop(0.67, '#701e58');
  gradient.addColorStop(1, '#150b2b');
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, SIZE, SIZE);
  glow(ctx, 263, 286, 256, '#ff547152', '#15103200');
  specks(ctx, time, ['#fab0ea', '#c096ff']);

  // Behind the portals, stepped silhouettes and a low slanting light grid establish depth.
  path(ctx, [[0, 363], [45, 349], [45, 315], [81, 315], [81, 351], [121, 352], [134, 309], [155, 309], [156, 354],
    [188, 360], [188, 327], [219, 327], [219, 361], [249, 359], [268, 315], [300, 315], [310, 360], [348, 355],
    [348, 311], [365, 311], [365, 296], [392, 296], [392, 356], [440, 356], [440, 325], [474, 325], [474, 359], [512, 350], [512, 512], [0, 512]], '#170e2f');
  line(ctx, 0, 392, 512, 347, '#ff75ad62', 1.5);
  atmosphericGrid(ctx, 374, '#ef9dff27');
  for (let index = 0; index < 12; index += 1) {
    const x = 12 + index * 43;
    line(ctx, x, 402 + index % 3 * 6, x + 13, 400 + index % 3 * 6, '#ed78aa57', 2);
  }

  ringTarget(ctx, FIRST_GATE, time, 0, '#f14aa7', '#ffe8a6');
  ringTarget(ctx, SECOND_GATE, time, 0.5, '#ae66ff', '#ffd6fb');

  ctx.globalCompositeOperation = 'screen';
  for (let index = 64; index > 0; index -= 1) {
    const fade = index / 64;
    const previous = tracePoint(time - fade * 0.32);
    const next = tracePoint(time - (index - 1) / 64 * 0.32);
    const intensity = Math.pow(1 - fade, 1.45);
    const color = `hsl(${315 - 38 * fade} 99% 65%)`;
    ctx.globalAlpha = intensity * 0.25;
    line(ctx, ...previous, ...next, color, 19 * intensity + 4);
    ctx.globalAlpha = intensity * 0.62;
    line(ctx, ...previous, ...next, color, 7 * intensity + 2);
    ctx.globalAlpha = intensity;
    line(ctx, ...previous, ...next, '#ffe4f9', 2.5 * intensity + 0.7);
  }
  const [x, y] = tracePoint(time);
  ctx.globalAlpha = 0.85;
  glow(ctx, x, y, 62, '#ffd4fba8', '#feb2ff00');
  const [lastX, lastY] = tracePoint(time - 0.015);
  ellipse(ctx, x, y, 9, 4.5, '#fff0fb', null, 0, Math.atan2(y - lastY, x - lastX));
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'source-over';
}

const SCENES = Object.freeze({
  comic: { draw: comic, still: 0.43 },
  partikel: { draw: orbitFrame, still: 0.52 },
  lichtspur: { draw: lightCity, still: 0.40 },
  ...ABLAUF_SCENES,
  ...DRAHT_SCENES,
  ...GEFECHT_SCENES,
});

function cssVisible(element, view) {
  if (typeof element.checkVisibility === 'function') {
    return element.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true, contentVisibilityAuto: true });
  }
  for (let node = element; node; node = node.parentElement) {
    const { visibility, display, opacity, contentVisibility } = view.getComputedStyle(node);
    if (node.hidden || display === 'none' || visibility !== 'visible' || Number(opacity) === 0
        || contentVisibility === 'hidden') return false;
  }
  return true;
}

export function createShowboxDemo(document, style) {
  if (!Object.hasOwn(SCENES, style)) throw new RangeError('Unknown Showbox demo');
  const scene = SCENES[style];
  const element = document.createElement('canvas');
  element.className = 'showbox-demo-canvas';
  element.setAttribute('aria-hidden', 'true');
  element.width = element.height = SIZE;
  element.style.display = 'block';
  element.style.width = '100%';
  element.style.height = 'auto';
  element.style.aspectRatio = '1 / 1';

  const ctx = element.getContext('2d');
  const view = document.defaultView;
  if (!ctx || !view) return { element, play() {}, pause() {}, destroy() {} };

  const motion = view.matchMedia('(prefers-reduced-motion: reduce)');
  let requested = false;
  let destroyed = false;
  let intersecting = typeof view.IntersectionObserver !== 'function';
  let visible = false;
  let elapsed = 0;
  let lastTime = null;
  let frame = null;
  let needsPaint = true;
  let observedParents = [];

  function stop() {
    if (frame !== null) view.cancelAnimationFrame(frame);
    frame = null;
    lastTime = null;
  }

  function onscreen() {
    if (!element.isConnected || document.hidden || !intersecting) return false;
    const { bottom, height, left, right, top, width } = element.getBoundingClientRect();
    return width > 0 && height > 0 && bottom > 0 && right > 0
      && top < view.innerHeight && left < view.innerWidth;
  }

  function paint() {
    const density = Math.min(view.devicePixelRatio || 1, 2);
    const width = element.getBoundingClientRect().width;
    const resolution = Math.round(clamp(width * density, 128, SIZE * 2));
    if (element.width !== resolution || element.height !== resolution) element.width = element.height = resolution;
    const scale = resolution / SIZE;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    scene.draw(ctx, motion.matches ? scene.still : elapsed / DURATION);
    needsPaint = false;
  }

  function tick(now) {
    frame = null;
    if (!requested || destroyed || motion.matches || !visible || !onscreen() || !cssVisible(element, view)) {
      stop();
      return;
    }
    if (lastTime !== null) elapsed = (elapsed + Math.max(0, now - lastTime)) % DURATION;
    lastTime = now;
    paint();
    frame = view.requestAnimationFrame(tick);
  }

  function reconcile() {
    if (destroyed) return;
    visible = onscreen() && cssVisible(element, view);
    if (!visible || !requested || motion.matches) stop();
    if (!visible) return;
    if (needsPaint) paint();
    if (requested && !motion.matches && frame === null) frame = view.requestAnimationFrame(tick);
  }

  function bindParents() {
    if (!styleWatch) return;
    const parents = [];
    for (let node = element; node; node = node.parentElement) parents.push(node);
    if (parents.length === observedParents.length && parents.every((parent, index) => parent === observedParents[index])) return;
    styleWatch.disconnect();
    for (const parent of parents) styleWatch.observe(parent, {
      attributes: true,
      attributeFilter: ['class', 'style', 'hidden', 'open'],
      childList: true,
    });
    observedParents = parents;
  }

  function geometryChanged() {
    bindParents();
    reconcile();
  }

  function resize() {
    needsPaint = true;
    geometryChanged();
  }

  const styleWatch = typeof view.MutationObserver === 'function' ? new view.MutationObserver(geometryChanged) : null;
  const intersection = typeof view.IntersectionObserver === 'function' ? new view.IntersectionObserver(entries => {
    const entry = entries[entries.length - 1];
    intersecting = entry.isIntersecting && entry.intersectionRatio > 0;
    geometryChanged();
  }) : null;
  const sizeWatch = typeof view.ResizeObserver === 'function' ? new view.ResizeObserver(resize) : null;
  intersection?.observe(element);
  sizeWatch?.observe(element);
  document.addEventListener('visibilitychange', geometryChanged);
  document.addEventListener('transitionend', geometryChanged, true);
  document.addEventListener('animationend', geometryChanged, true);
  view.addEventListener('resize', resize);
  if (!intersection) view.addEventListener('scroll', geometryChanged, { capture: true, passive: true });
  if (motion.addEventListener) motion.addEventListener('change', resize);
  else motion.addListener(resize);
  bindParents();

  return {
    element,
    play() {
      if (destroyed) return;
      requested = true;
      geometryChanged();
    },
    pause() {
      requested = false;
      stop();
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      stop();
      intersection?.disconnect();
      sizeWatch?.disconnect();
      styleWatch?.disconnect();
      observedParents = [];
      document.removeEventListener('visibilitychange', geometryChanged);
      document.removeEventListener('transitionend', geometryChanged, true);
      document.removeEventListener('animationend', geometryChanged, true);
      view.removeEventListener('resize', resize);
      if (!intersection) view.removeEventListener('scroll', geometryChanged, true);
      if (motion.removeEventListener) motion.removeEventListener('change', resize);
      else motion.removeListener(resize);
    },
  };
}
