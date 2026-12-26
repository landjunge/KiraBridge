const APPS = new Set(["kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros"]);
const SIDES = new Set(["links", "rechts"]);
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const VERSION = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const MEDIA_PATH = /^medien\/[A-Za-z0-9][A-Za-z0-9._-]{0,62}\.(png|mp4)$/;
const SHA256 = /^[a-f0-9]{64}$/;
const MIB = 1024 * 1024;
const MAX_MEDIA_BYTES = 20 * MIB;
const MAX_PACKAGE_BYTES = 40 * MIB;
const MAX_DURATION_MS = 600_000;
const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";
const MESSAGES = {
  de: {
    left: "Showbox links", right: "Showbox rechts", next: "Nächste Kampagne",
    previous: "Vorherige Kampagne", play: "Abspielen", stop: "Stoppen",
    mute: "Ton ausschalten", unmute: "Ton einschalten",
    loading: "Kampagne wird geladen.", unavailable: "Keine Kampagne verfügbar.",
    stale: "Letzte gültige Kampagne. Aktualisierung derzeit nicht verfügbar.",
  },
  en: {
    left: "Left showbox", right: "Right showbox", next: "Next campaign",
    previous: "Previous campaign", play: "Play", stop: "Stop",
    mute: "Mute", unmute: "Unmute",
    loading: "Loading campaign.", unavailable: "No campaign is available.",
    stale: "Showing the last valid campaign. Updates are currently unavailable.",
  },
};

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

function matches(value, pattern) {
  return typeof value === "string" && value.trim() === value && pattern.test(value) && !value.includes("..");
}

function isRecord(value) {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function integer(value, minimum, maximum) {
  return Number.isSafeInteger(value) && value >= minimum && value <= maximum;
}

export function validatePointer(value, app, seite) {
  requireValue(isRecord(value) && value.app === app && value.seite === seite, "Showbox channel mismatch");
  requireValue(matches(value.kampagne, ID) && matches(value.version, VERSION), "Invalid campaign identifier or version");
  requireValue(integer(value.veroeffentlichung, 1, Number.MAX_SAFE_INTEGER), "Invalid publication number");
  requireValue(value.paket === `pakete/${value.kampagne}/${value.version}/`, "Invalid package path");
  requireValue(matches(value.sha256, SHA256), "Invalid project checksum");
  return value;
}

function layerMetadata(layer, media, duration) {
  if (layer === null) return null;
  requireValue(isRecord(layer) && (layer.skalierung === undefined || layer.skalierung === "contain"),
    "Invalid Showbox layer or scaling");
  const start = layer.start_ms === undefined ? 0 : layer.start_ms;
  const length = layer.dauer_ms === undefined ? duration - start : layer.dauer_ms;
  const fadeIn = layer.einblendung_ms === undefined ? 0 : layer.einblendung_ms;
  const fadeOut = layer.ausblendung_ms === undefined ? 0 : layer.ausblendung_ms;
  requireValue(integer(start, 0, duration - 1) && integer(length, 1, duration - start),
    "Invalid layer timing");
  requireValue(integer(fadeIn, 0, length) && integer(fadeOut, 0, length - fadeIn),
    "Invalid layer fade timing");
  if (layer.typ === "text") {
    requireValue(layer.medium === undefined && typeof layer.text === "string"
      && layer.text.trim() && Array.from(layer.text).length <= 500, "Invalid Showbox text layer");
  } else {
    requireValue((layer.typ === "bild" || layer.typ === "video")
      && matches(layer.medium, MEDIA_PATH) && Object.hasOwn(media, layer.medium)
      && layer.medium.endsWith(layer.typ === "bild" ? ".png" : ".mp4"), "Invalid Showbox media layer");
  }
  return { ...layer, start, end: start + length, fadeIn, fadeOut };
}

export function validateProject(value, pointer) {
  requireValue(isRecord(value) && ["app", "seite", "kampagne", "version"].every(key => value[key] === pointer[key]),
    "Showbox project identity mismatch");
  requireValue(value.format === 1 && integer(value.dauer_ms, 1, MAX_DURATION_MS), "Unsupported project format or duration");
  requireValue(value.wiederholen === undefined || typeof value.wiederholen === "boolean", "Invalid loop setting");
  requireValue(isRecord(value.medien) && Array.isArray(value.ebenen) && value.ebenen.length === 3
    && value.ebenen.some(layer => layer !== null), "Expected three Showbox layers");
  const layers = value.ebenen.map(layer => layerMetadata(layer, value.medien, value.dauer_ms));
  const used = new Set(layers.flatMap(layer => layer?.medium ? [layer.medium] : []));
  const entries = Object.entries(value.medien);
  requireValue(entries.length === used.size, "Media must be declared and used");
  let size = 0;
  for (const [path, record] of entries) {
    requireValue(matches(path, MEDIA_PATH) && used.has(path) && isRecord(record)
      && matches(record.sha256, SHA256) && integer(record.bytes, 1, MAX_MEDIA_BYTES), "Invalid media manifest");
    size += record.bytes;
  }
  requireValue(size <= MAX_PACKAGE_BYTES, "Showbox package is too large");
  return { ...value, wiederholen: value.wiederholen ?? true, ebenen: layers };
}

function comparePublication(current, offered) {
  const difference = offered.veroeffentlichung - (current?.veroeffentlichung ?? 0);
  if (difference === 0) {
    requireValue(current.paket === offered.paket && current.sha256 === offered.sha256,
      "Inconsistent Showbox publication number");
  }
  return Math.sign(difference);
}

async function digest(bytes) {
  const result = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(result), value => value.toString(16).padStart(2, "0")).join("");
}

function parseJSON(bytes) {
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
}

async function collect(bytesStream, limit) {
  const reader = bytesStream.getReader();
  const parts = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > limit) {
        await reader.cancel();
        throw new Error("Showbox response is too large");
      }
      parts.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) {
    bytes.set(part, offset);
    offset += part.byteLength;
  }
  return bytes;
}

async function fetchBytes(fetcher, url, limit, signal, cache) {
  const response = await fetcher(url, {
    signal, cache, credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
  });
  requireValue(response.ok, `Showbox fetch failed (HTTP ${response.status})`);
  if (Number(response.headers.get("content-length")) > limit) {
    await response.body?.cancel();
    throw new Error("Showbox response is too large");
  }
  if (response.body) return collect(response.body, limit);
  const bytes = new Uint8Array(await response.arrayBuffer());
  requireValue(bytes.byteLength <= limit, "Showbox response is too large");
  return bytes;
}

function baseAddress(value) {
  const url = new URL(value, globalThis.location?.href);
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  requireValue((url.protocol === "https:" || (url.protocol === "http:" && loopback))
    && !url.username && !url.password && !url.search && !url.hash, "Invalid Showbox base URL");
  if (!url.pathname.endsWith("/")) url.pathname += "/";
  return url;
}

function mediaType(path) {
  return path.endsWith(".png") ? "image/png" : "video/mp4";
}

function mediaSignature(path, bytes) {
  if (path.endsWith(".mp4")) {
    return [102, 116, 121, 112].every((value, index) => bytes[index + 4] === value);
  }
  if (bytes.length < 24 || ![137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82]
    .every((value, index) => bytes[index] === value)) return false;
  const header = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return integer(header.getUint32(16), 1, 4096) && integer(header.getUint32(20), 1, 4096);
}

function requestSignal(parent, timeoutMs) {
  const controller = new AbortController();
  const abort = () => controller.abort(parent.reason);
  if (parent.aborted) abort();
  else parent.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(() => controller.abort(new Error("Showbox request timed out")), timeoutMs);
  return {
    signal: controller.signal,
    release() {
      clearTimeout(timer);
      parent.removeEventListener("abort", abort);
      controller.abort();
    },
  };
}

export async function fetchCampaign({
  app, seite, baseUrl, current, fetcher = globalThis.fetch,
  signal = new AbortController().signal, timeoutMs = 15_000,
}) {
  requireValue(APPS.has(app) && SIDES.has(seite), "Invalid Showbox channel");
  const channel = new URL(`${app}/${seite}/`, baseAddress(baseUrl));
  const request = requestSignal(signal, timeoutMs);
  try {
    const currentBytes = await fetchBytes(fetcher, new URL("current.json", channel), 8192, request.signal, "no-store");
    const pointer = validatePointer(parseJSON(currentBytes), app, seite);
    const order = comparePublication(current, pointer);
    requireValue(order >= 0, "Outdated Showbox publication number");
    if (order === 0) return null;
    const directory = new URL(pointer.paket, channel);
    const projectBytes = await fetchBytes(fetcher, new URL("projekt.json", directory), 65_536,
      request.signal, "force-cache");
    requireValue(await digest(projectBytes) === pointer.sha256, "Showbox project checksum mismatch");
    const project = validateProject(parseJSON(projectBytes), pointer);
    const files = await Promise.all(Object.entries(project.medien).map(async ([path, record]) => {
      const bytes = await fetchBytes(fetcher, new URL(path, directory), record.bytes, request.signal, "force-cache");
      requireValue(bytes.byteLength === record.bytes && await digest(bytes) === record.sha256,
        "Showbox media checksum mismatch");
      requireValue(mediaSignature(path, bytes), "Invalid Showbox media signature");
      return [path, bytes.buffer];
    }));
    return { pointer, project, files: Object.fromEntries(files) };
  } finally {
    request.release();
  }
}


const ZIP_END = 0x06054b50;
const ZIP_ENTRY = 0x02014b50;
const ZIP_LOCAL = 0x04034b50;
const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, value) => {
  for (let bit = 0; bit < 8; bit += 1) {
    value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  }
  return value;
});

function crc32(bytes) {
  let sum = 0xffffffff;
  for (const byte of bytes) sum = CRC_TABLE[(sum ^ byte) & 255] ^ (sum >>> 8);
  return (sum ^ 0xffffffff) >>> 0;
}

function readZip(buffer) {
  const view = new DataView(buffer);
  const bytes = new Uint8Array(buffer);
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let end = bytes.length - 22;
  const minimum = Math.max(0, end - 65_535);
  while (end >= minimum && (view.getUint32(end, true) !== ZIP_END
    || end + 22 + view.getUint16(end + 20, true) !== bytes.length)) end -= 1;
  requireValue(end >= minimum && view.getUint32(end + 4, true) === 0, "Invalid Showbox ZIP directory");
  const count = view.getUint16(end + 10, true);
  const directory = view.getUint32(end + 16, true);
  requireValue(integer(count, 1, 128) && view.getUint16(end + 8, true) === count
    && directory + view.getUint32(end + 12, true) === end, "Invalid Showbox ZIP directory");
  const entries = new Map();
  let offset = directory;
  for (let index = 0; index < count; index += 1) {
    requireValue(offset + 46 <= end && view.getUint32(offset, true) === ZIP_ENTRY, "Invalid Showbox ZIP entry");
    const flags = view.getUint16(offset + 8, true);
    const method = view.getUint16(offset + 10, true);
    const crc = view.getUint32(offset + 16, true);
    const compressed = view.getUint32(offset + 20, true);
    const size = view.getUint32(offset + 24, true);
    const nameSize = view.getUint16(offset + 28, true);
    const local = view.getUint32(offset + 42, true);
    const next = offset + 46 + nameSize + view.getUint16(offset + 30, true) + view.getUint16(offset + 32, true);
    requireValue(next <= end && integer(nameSize, 1, 256) && view.getUint16(offset + 34, true) === 0,
      "Invalid Showbox ZIP entry metadata");
    const name = decoder.decode(bytes.subarray(offset + 46, offset + 46 + nameSize));
    const segments = name.replace(/\/$/, "").split("/");
    requireValue(!name.includes("\\") && !name.includes("\0")
      && segments.every(segment => segment && segment !== "." && segment !== ".."), "Invalid Showbox ZIP path");
    offset = next;
    if (name.endsWith("/") || segments[0] === "__MACOSX" || segments.at(-1) === ".DS_Store") continue;

    requireValue(!entries.has(name) && (flags & ~0x80e) === 0 && (method === 0 || method === 8)
      && local + 30 <= directory && view.getUint32(local, true) === ZIP_LOCAL
      && view.getUint16(local + 6, true) === flags && view.getUint16(local + 8, true) === method
      && view.getUint16(local + 26, true) === nameSize, "Unsupported or duplicate Showbox ZIP entry");
    const payload = local + 30 + nameSize + view.getUint16(local + 28, true);
    requireValue(payload + compressed <= directory
      && decoder.decode(bytes.subarray(local + 30, local + 30 + nameSize)) === name, "Inconsistent Showbox ZIP entry");
    entries.set(name, { method, crc, size, bytes: bytes.subarray(payload, payload + compressed) });
  }
  requireValue(offset === end, "Unexpected Showbox ZIP directory data");
  return entries;
}

async function unpackZipEntry(entry, limit) {
  requireValue(entry && integer(entry.size, 1, limit), "Missing or oversized Showbox ZIP file");
  let bytes = entry.bytes;
  if (entry.method === 8) {
    const compressed = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    bytes = await collect(compressed, entry.size);
  }
  requireValue(bytes.byteLength === entry.size && crc32(bytes) === entry.crc, "Showbox ZIP checksum mismatch");
  return bytes;
}

export async function readCampaignZip(file, app, seite) {
  requireValue(APPS.has(app) && SIDES.has(seite), "Invalid Showbox channel");
  requireValue(file instanceof Blob && integer(file.size, 22, MAX_PACKAGE_BYTES + MIB), "Invalid Showbox ZIP size");
  const entries = readZip(await file.arrayBuffer());
  const projects = [...entries.keys()].filter(name => /^([^/]+\/)?projekt\.json$/.test(name));
  requireValue(projects.length === 1, "Showbox ZIP needs one projekt.json");
  const name = projects[0];
  const prefix = name.slice(0, -("projekt.json".length));
  const projectBytes = await unpackZipEntry(entries.get(name), 65_536);
  const source = parseJSON(projectBytes);
  requireValue(isRecord(source) && isRecord(source.medien) && Array.isArray(source.ebenen)
    && matches(source.kampagne, ID) && matches(source.version, VERSION), "Invalid Showbox ZIP project");
  const normalise = media => typeof media === "string" ? media.replace(/^Medien\//, "medien/") : media;
  const paths = Object.keys(source.medien);
  const manifest = Object.fromEntries(paths.map(path => [normalise(path), source.medien[path]]));
  requireValue(Object.keys(manifest).length === paths.length && entries.size === paths.length + 1,
    "Unexpected or duplicate Showbox ZIP media");
  const layers = source.ebenen.map(layer => isRecord(layer) && layer.medium !== undefined
    ? { ...layer, medium: normalise(layer.medium) } : layer);
  const pointer = {
    app, seite, kampagne: source.kampagne, version: source.version,
    paket: "pakete/" + source.kampagne + "/" + source.version + "/", sha256: await digest(projectBytes),
  };
  const project = validateProject({ ...source, medien: manifest, ebenen: layers }, pointer);
  const files = [];
  for (const path of paths) {
    const key = normalise(path);
    const record = project.medien[key];
    const bytes = await unpackZipEntry(entries.get(prefix + path), record.bytes);
    requireValue(await digest(bytes) === record.sha256 && mediaSignature(key, bytes), "Invalid Showbox ZIP media");
    files.push([key, bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength)]);
  }
  return { pointer, project, files: Object.fromEntries(files) };
}

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("Showbox-v1", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("channels");
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close();
      resolve(request.result);
    };
    request.onerror = () => reject(request.error);
  });
}

function operation(database, key, update) {
  return new Promise((resolve, reject) => {
    const transaction = database.transaction("channels", update ? "readwrite" : "readonly");
    const store = transaction.objectStore("channels");
    const request = store.get(key);
    let value;
    let failure;
    request.onsuccess = () => {
      try {
        value = request.result;
        if (update) {
          value = update(value);
          store.put(value, key);
        }
      } catch (error) {
        failure = error;
        transaction.abort();
      }
    };
    transaction.oncomplete = () => resolve(value);
    transaction.onabort = () => reject(failure ?? transaction.error ?? new Error("Showbox storage aborted"));
  });
}

function channelStore(key) {
  let connection;
  const database = () => connection ??= openDatabase().catch(error => {
    connection = undefined;
    throw error;
  });
  return {
    async read() {
      return (await operation(await database(), key)) ?? {};
    },
    async accept(campaign) {
      return operation(await database(), key, state => {
        if (comparePublication(state?.active?.pointer, campaign.pointer) <= 0) return state;
        return { ...state, active: campaign, previous: state?.active };
      });
    },
    async select(kampagne) {
      return operation(await database(), key, state => ({ ...state, selection: kampagne }));
    },
    async saveImported(campaign) {
      return operation(await database(), key, state => {
        const { kampagne } = campaign.pointer;
        requireValue(state?.active?.pointer.kampagne !== kampagne, "The campaign ID is in use by the server feed");
        const imported = { ...state?.imported, [kampagne]: campaign };
        return { ...state, imported, selection: kampagne };
      });
    },
    close() {
      connection?.then(database => database.close()).catch(() => {});
    },
  };
}

function matchingPackage(first, second) {
  return first?.pointer?.sha256 === second?.pointer?.sha256
    && first?.pointer?.paket === second?.pointer?.paket;
}

function mediaReady(element, signal) {
  return new Promise((resolve, reject) => {
    const image = element.tagName === "IMG";
    const readyEvent = image ? "load" : "loadedmetadata";
    const ready = () => {
      if (!image && (element.videoWidth > 4096 || element.videoHeight > 4096)) {
        finish(new Error("Showbox video exceeds supported dimensions"));
      } else {
        finish();
      }
    };
    const bad = () => finish(new Error("Showbox media could not be decoded"));
    const abort = () => finish(signal.reason);
    const finish = error => {
      signal.removeEventListener("abort", abort);
      element.removeEventListener(readyEvent, ready);
      element.removeEventListener("error", bad);
      if (error) reject(error);
      else resolve();
    };
    if (signal.aborted) return abort();
    if (image && element.complete && element.naturalWidth > 0) return ready();
    if (!image && element.readyState >= 1) return ready();
    signal.addEventListener("abort", abort, { once: true });
    element.addEventListener(readyEvent, ready, { once: true });
    element.addEventListener("error", bad, { once: true });
  });
}

export function makeShowboxLayer(document) {
  const layer = document.createElement("div");
  layer.className = "showbox-layer";
  return layer;
}

export function makeShowboxStage(document) {
  const stage = document.createElement("div");
  stage.className = "showbox-stage";
  return stage;
}

async function preparePresentation(campaign, document, parentSignal) {
  const request = requestSignal(parentSignal, 8000);
  const layers = [];
  function dispose() {
    for (const layer of layers) {
      if (!layer.media) continue;
      if (layer.video) layer.media.pause();
      layer.media.removeAttribute("src");
      if (layer.video) layer.media.load();
      URL.revokeObjectURL(layer.url);
    }
  }
  try {
    for (const metadata of campaign.project.ebenen) {
      if (metadata === null) continue;
      const element = makeShowboxLayer(document);
      if (metadata.typ === "text") {
        element.classList.add("showbox-layer-text");
        element.textContent = metadata.text;
        layers.push({ element, metadata });
        continue;
      }
      const video = metadata.typ === "video";
      const media = document.createElement(video ? "video" : "img");
      if (video) {
        media.preload = "auto";
        media.playsInline = true;
        media.muted = true;
      } else {
        media.alt = "";
      }
      const bytes = campaign.files[metadata.medium];
      // Some WKWebView data stores cannot commit Blobs. Persist binary data
      // as ArrayBuffers and create a Blob when rendering. Accept Blob records
      // written by the original player when restoring an existing catalogue.
      const blob = bytes instanceof Blob ? bytes : new Blob([bytes], { type: mediaType(metadata.medium) });
      const url = URL.createObjectURL(blob);
      layers.push({ element, metadata, video, media, url });
      media.src = url;
      element.append(media);
    }
    await Promise.all(layers.flatMap(layer => layer.media ? [mediaReady(layer.media, request.signal)] : []));
    return { layers, dispose };
  } catch (error) {
    dispose();
    throw error;
  } finally {
    request.release();
  }
}

function makeButton(document, kind) {
  const button = document.createElement("button");
  const icon = document.createElement("span");
  button.type = "button";
  button.className = "showbox-button";
  button.dataset.showboxControl = kind;
  icon.className = "showbox-icon";
  icon.setAttribute("aria-hidden", "true");
  button.append(icon);
  return button;
}

function availableCampaigns(state) {
  const campaigns = [state.active, ...Object.values(state.imported ?? {}), state.previous].filter(Boolean);
  return [...new Map(campaigns.reverse().map(campaign => [campaign.pointer.kampagne, campaign])).values()].reverse();
}

function selectedCampaign(state) {
  const campaigns = availableCampaigns(state);
  return campaigns.find(campaign => campaign.pointer.kampagne === state.selection) ?? state.active ?? campaigns[0];
}

function layerOpacity(metadata, time, reduced) {
  if (reduced) return metadata.start <= time && time < metadata.end ? 1 : 0;
  if (time < metadata.start || time >= metadata.end) return 0;
  if (metadata.fadeIn > 0 && time < metadata.start + metadata.fadeIn) {
    return (time - metadata.start) / metadata.fadeIn;
  }
  if (metadata.fadeOut > 0 && time > metadata.end - metadata.fadeOut) {
    return (metadata.end - time) / metadata.fadeOut;
  }
  return 1;
}

export function mountShowbox(host, {
  app, seite, baseUrl, pollIntervalMs = 30_000, locale = "de", onStatus, canSync = () => true, storage: suppliedStorage,
}) {
  requireValue(APPS.has(app) && SIDES.has(seite), "Invalid Showbox channel");
  requireValue(integer(pollIntervalMs, 250, 3_600_000), "Invalid Showbox sync interval");
  const document = host.ownerDocument;
  const window = document.defaultView;
  const motion = window.matchMedia(REDUCED_MOTION);
  const scope = new AbortController();
  const storage = suppliedStorage ?? channelStore(`${app}/${seite}`);
  const root = document.createElement("section");
  const stage = makeShowboxStage(document);
  const toolbar = document.createElement("div");
  const status = document.createElement("p");
  const buttons = Object.fromEntries(["next", "previous", "play", "sound"]
    .map(kind => [kind, makeButton(document, kind)]));

  root.className = "showbox";
  root.dataset.showboxApp = app;
  root.dataset.showboxSeite = seite;
  toolbar.className = "showbox-toolbar";
  toolbar.append(...Object.values(buttons));
  status.className = "showbox-status";
  status.setAttribute("role", "status");
  root.append(stage, toolbar, status);
  host.append(root);

  let words = MESSAGES.de;
  let state = {};
  let statusName = "loading";
  let statusError;
  let active;
  let presentation;
  let playing = !motion.matches;
  let muted = true;
  let visible = true;
  let started;
  let frame;
  let pending;
  let mutation = Promise.resolve();

  function label(button, text) {
    button.setAttribute("aria-label", text);
    button.title = text;
  }

  function showStatus(next, error) {
    statusName = next;
    statusError = error;
    const label = words[next] ?? "";
    if (status.textContent !== label) status.textContent = label;
    status.hidden = !label;
    if (root.dataset.showboxState !== next) root.dataset.showboxState = next;
    onStatus?.({
      state: next,
      pointer: state.active?.pointer,
      displayed: active?.pointer,
      selection: state.selection ?? null,
      error,
    });
  }

  function controls() {
    label(buttons.next, words.next);
    label(buttons.previous, words.previous);
    label(buttons.play, playing ? words.stop : words.play);
    label(buttons.sound, muted ? words.unmute : words.mute);
    buttons.play.dataset.active = String(playing);
    buttons.sound.dataset.active = String(!muted);
    buttons.play.disabled = !active;
    buttons.sound.disabled = !presentation?.layers.some(layer => layer.video);
    const navigationDisabled = availableCampaigns(state).length < 2;
    buttons.next.disabled = navigationDisabled;
    buttons.previous.disabled = navigationDisabled;
  }

  function setLocale(next) {
    words = String(next).toLowerCase().startsWith("en") ? MESSAGES.en : MESSAGES.de;
    root.setAttribute("aria-label", seite === "links" ? words.left : words.right);
    controls();
    showStatus(statusName, statusError);
  }

  function stopFrame() {
    if (frame !== undefined) window.cancelAnimationFrame(frame);
    frame = undefined;
    started = undefined;
  }

  function paint(time, run) {
    if (!presentation) return;
    for (const layer of presentation.layers) {
      const { element, metadata, video, media } = layer;
      const opacity = layerOpacity(metadata, time, motion.matches);
      const value = opacity.toFixed(3);
      if (element.style.opacity !== value) element.style.opacity = value;
      // Keep video time aligned with its layer. Seeking is limited to loop
      // boundaries and when an offscreen panel starts playing again.
      if (video) {
        const elapsed = Math.max(0, (time - metadata.start) / 1000);
        const desired = run && time >= metadata.start && time < metadata.end;
        media.muted = muted;
        if (desired && (!layer.running || time < layer.lastTime)) {
          media.currentTime = Math.min(elapsed, media.duration || 0);
          media.play().catch(() => {});
        } else if (!desired && layer.running) {
          media.pause();
        }
        if (!run && time === 0 && media.currentTime !== 0) media.currentTime = 0;
        layer.running = desired;
        layer.lastTime = time;
      }
    }
  }

  function animate(now) {
    frame = undefined;
    if (!active || !playing || !visible || document.hidden) return;
    started ??= now;
    const duration = active.project.dauer_ms;
    const elapsed = now - started;
    if (elapsed >= duration && !active.project.wiederholen) {
      playing = false;
      started = undefined;
      paint(duration - 1, false);
      controls();
      return;
    }
    paint(elapsed % duration, true);
    frame = window.requestAnimationFrame(animate);
  }

  function resetPlayback() {
    stopFrame();
    paint(0, false);
    if (active && playing && visible && !document.hidden) {
      frame = window.requestAnimationFrame(animate);
    }
  }

  function commitPresentation(campaign, prepared) {
    const former = presentation;
    active = campaign;
    presentation = prepared;
    stage.replaceChildren(...prepared.layers.map(layer => layer.element));
    root.dataset.showboxVersion = campaign.pointer.version;
    root.dataset.showboxPublication = String(campaign.pointer.veroeffentlichung ?? "");
    root.dataset.showboxCampaign = campaign.pointer.kampagne;
    former?.dispose();
    resetPlayback();
  }

  async function display(next, staged) {
    const campaign = selectedCampaign(next);
    if (campaign && !matchingPackage(campaign, active)) {
      const prepared = staged ?? await preparePresentation(campaign, document, scope.signal);
      if (scope.signal.aborted) {
        prepared.dispose();
        return;
      }
      commitPresentation(campaign, prepared);
    } else {
      staged?.dispose();
      if (campaign && campaign !== active) {
        active = campaign;
        root.dataset.showboxPublication = String(campaign.pointer.veroeffentlichung ?? "");
      }
    }
    state = next;
    controls();
  }

  // Serialise user selection and in-flight sync within a tab. IndexedDB also
  // compares the publication inside its write transaction across open tabs.
  function enqueue(action) {
    const result = mutation.then(() => { if (!scope.signal.aborted) return action(); });
    mutation = result.catch(() => {});
    return result;
  }

  const restored = enqueue(async () => {
    try {
      await display(await storage.read());
      if (active) showStatus("ready");
    } catch (error) {
      if (!scope.signal.aborted) showStatus("unavailable", error);
    }
  });

  async function sync() {
    await restored;
    if (scope.signal.aborted || !canSync()) return;
    if (!baseUrl) {
      showStatus(active ? "ready" : "unavailable");
      return;
    }
    try {
      const candidate = await fetchCampaign({
        app, seite, baseUrl, current: state.active?.pointer, signal: scope.signal,
      });
      if (candidate) {
        await enqueue(async () => {
          if (scope.signal.aborted) return;
          const prepared = await preparePresentation(candidate, document, scope.signal);
          let next;
          try {
            next = await storage.accept(candidate);
          } catch (error) {
            prepared.dispose();
            throw error;
          }
          if (matchingPackage(selectedCampaign(next), candidate)) await display(next, prepared);
          else {
            prepared.dispose();
            await display(next);
          }
        });
      }
      if (!scope.signal.aborted) showStatus(active ? "ready" : "unavailable");
    } catch (error) {
      if (!scope.signal.aborted) showStatus(active ? "stale" : "unavailable", error);
    }
  }

  function refresh() {
    return pending ??= sync().finally(() => { pending = undefined; });
  }

  async function selectCampaign(id) {
    return enqueue(async () => {
      if (scope.signal.aborted) return;
      requireValue(id === null || availableCampaigns(state).some(campaign => campaign.pointer.kampagne === id),
        "Showbox campaign is unavailable");
      await display(await storage.select(id));
      showStatus(statusName, statusError);
    });
  }

  function move(amount) {
    const campaigns = availableCampaigns(state);
    const index = campaigns.findIndex(campaign => campaign.pointer.kampagne === active?.pointer.kampagne);
    if (campaigns.length < 2 || index < 0) return;
    const choice = campaigns[(index + amount + campaigns.length) % campaigns.length];
    const id = choice === state.active ? null : choice.pointer.kampagne;
    selectCampaign(id).catch(error => showStatus(active ? "stale" : "unavailable", error));
  }

  buttons.next.addEventListener("click", () => move(1));
  buttons.previous.addEventListener("click", () => move(-1));
  buttons.play.addEventListener("click", () => {
    playing = !playing;
    resetPlayback();
    controls();
  });
  buttons.sound.addEventListener("click", () => {
    muted = !muted;
    for (const layer of presentation?.layers ?? []) {
      if (layer.video) layer.media.muted = muted;
    }
    controls();
  });
  function visibility() {
    resetPlayback();
    if (!document.hidden) refresh();
  }
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("online", refresh);
  motion.addEventListener("change", resetPlayback);
  const intersection = window.IntersectionObserver ? new window.IntersectionObserver(([entry]) => {
    if (visible === entry.isIntersecting) return;
    visible = entry.isIntersecting;
    resetPlayback();
  }) : null;
  intersection?.observe(root);
  const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, pollIntervalMs);
  setLocale(locale);
  refresh();

  return {
    refresh,
    setLocale,
    selectCampaign,
    listCampaigns() {
      return availableCampaigns(state).map(({ pointer }) => ({
        kampagne: pointer.kampagne, version: pointer.version, selected: pointer.kampagne === active?.pointer.kampagne,
      }));
    },
    getSelectedCampaign() {
      return active?.pointer.kampagne ?? null;
    },
    async importCampaign(file) {
      requireValue(!scope.signal.aborted, "Showbox is closed");
      return enqueue(async () => {
        const campaign = await readCampaignZip(file, app, seite);
        if (scope.signal.aborted) return;
        const prepared = await preparePresentation(campaign, document, scope.signal);
        let next;
        try {
          next = await storage.saveImported(campaign);
        } catch (error) {
          prepared.dispose();
          throw error;
        }
        await display(next, prepared);
        showStatus("ready");
        return campaign.pointer;
      });
    },
    destroy() {
      if (scope.signal.aborted) return;
      scope.abort();
      stopFrame();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("online", refresh);
      motion.removeEventListener("change", resetPlayback);
      intersection?.disconnect();
      presentation?.dispose();
      storage.close();
      root.remove();
    },
  };
}
