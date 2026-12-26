// Gemeinsames Family-Programm der Showbox: Filme, Aktivhilfe, News und Extras.
// Jede App bindet dieselbe Datei ein. Netzabrufe passieren erst, wenn der
// Nutzer den betreffenden Reiter öffnet oder den Knopf drückt.
import { mountStory } from "./family-story.mjs";
import { createShowboxDemo } from "./showbox-demos.mjs";
import { ABLAEUFE, mischen } from "./showbox-ablaeufe.mjs";
import { DRAHT } from "./showbox-drahtgitter.mjs";
import { LUFTKAEMPFE, ROBOTERKAEMPFE } from "./showbox-gefechte.mjs";

export const FILMS = Object.freeze([...ABLAEUFE, ...DRAHT, ...LUFTKAEMPFE, ...ROBOTERKAEMPFE]);
export const FILM_MS = 60_000;
const PRODUCTS = Object.freeze({
  kirabridge: "KiraBridge", threaddesk: "ThreadDesk", "4allpass": "4AllPass",
  tollgate: "TollGate", "agent-authority": "Agent Authority", kiros: "KirOS",
});

// Allgemeine Filme laufen überall, Filme zu einem Produkt nur in dessen eigener App.
export function filmsFor(app) {
  const others = Object.entries(PRODUCTS).filter(([id]) => id !== app).map(([, name]) => name);
  return FILMS.filter(film => !others.includes(film.produkt));
}
const WEATHER = "https://api.open-meteo.com/v1/forecast?latitude=52.52&longitude=13.405&current=temperature_2m&timezone=Europe%2FBerlin";

const WORDS = {
  de: {
    program: "Programm", films: "Filme", help: "Hilfe", news: "News", extras: "Extras", tabs: "Showbox-Programm",
    previous: "Vorheriger Film", next: "Nächster Film", pause: "Film anhalten", play: "Film abspielen",
    active: "Aktivhilfe", activeTip: "Ein: Zeige auf ein Bedienelement der App oder wähle es mit der Tastatur. Esc beendet.",
    search: "Hilfe durchsuchen", none: "Kein passender Eintrag.", loading: "Wird geladen.", failed: "Gerade nicht verfügbar.",
    stand: "Geprüfter Stand", how: "Bedienung", result: "Ergebnis", note: "Beachte",
    source: "Quelle", newsNote: "Stand des Quellcodes. Veröffentlichte Installer können älter sein.",
    music: "Eigene MP3 abspielen (bleibt auf diesem Gerät)", badTrack: "Diese Datei lässt sich nicht abspielen. Wähle eine MP3.", weather: "Wetter Berlin abrufen",
    weatherTip: "Sendet eine Anfrage an open-meteo.com.",
  },
  en: {
    program: "Program", films: "Films", help: "Help", news: "News", extras: "Extras", tabs: "Showbox program",
    previous: "Previous film", next: "Next film", pause: "Pause film", play: "Play film",
    active: "Active help", activeTip: "On: point at a control in the app or focus it with the keyboard. Esc turns it off.",
    search: "Search help", none: "No matching entry.", loading: "Loading.", failed: "Not available right now.",
    stand: "Checked against", how: "How to", result: "Result", note: "Note",
    source: "Source", newsNote: "Source code state. Published installers may be older.",
    music: "Play your own MP3 (stays on this device)", badTrack: "This file cannot be played. Choose an MP3.", weather: "Get Berlin weather",
    weatherTip: "Sends a request to open-meteo.com.",
  },
};

export function normalizeName(value) {
  return String(value ?? "").toLocaleLowerCase("de").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Ein Hilfeeintrag kann mehrere Knöpfe nennen ("Threads · Suche", "DE / EN", "Neu → Anlegen");
// "knoepfe" nennt weitere genaue Beschriftungen und hat Vorrang.
export function findHelp(entries, candidates) {
  const wanted = candidates.map(normalizeName).filter(Boolean);
  if (!wanted.length) return null;
  const hits = names => names.map(normalizeName).some(name => name && wanted.includes(name));
  return entries.find(entry => hits(entry.knoepfe ?? []))
    ?? entries.find(entry => hits([entry.name, ...String(entry.name).split(/[·/|,→]/)])) ?? null;
}

export function validNews(value) {
  return Array.isArray(value?.meldungen) && value.meldungen.every(item =>
    /^\d{4}-\d{2}-\d{2}$/.test(item?.datum) && typeof item.titel === "string" && typeof item.text === "string"
    && typeof item.produkt === "string" && /^https:\/\/github\.com\//.test(item.quelle));
}

export function mountFamilyShowbox(host, {
  app, side = "links", relay, onChapter, locale = "de", baseUrl = "", assetBase = new URL(".", import.meta.url).href,
  helpRoot, helpUrl, mountProgram, weather = true, pointing = true,
}) {
  const document = host.ownerDocument;
  const window = document.defaultView;
  const words = String(locale).toLowerCase().startsWith("en") ? WORDS.en : WORDS.de;
  const scope = new AbortController();
  const listen = (target, type, handler) => target.addEventListener(type, handler, { signal: scope.signal });
  const appDocument = helpRoot ?? document;

  const node = (tag, className, text) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const button = (text, tip = text) => {
    const item = node("button", "sf-button", text);
    item.type = "button";
    item.title = tip;
    item.setAttribute("aria-label", tip);
    return item;
  };
  const json = async url => {
    const response = await window.fetch(url, { credentials: "omit", cache: "no-cache", signal: scope.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  };

  const root = node("section", "showbox-family");
  const bar = node("div", "sf-tabs");
  bar.setAttribute("role", "tablist");
  bar.setAttribute("aria-label", words.tabs);
  root.append(bar);
  host.append(root);

  const names = ["story", ...(mountProgram ? ["program"] : []), "films", "help", "news", "extras"];
  const panels = {};
  const tabs = {};
  let current = names[0];

  for (const name of names) {
    const tab = button(name === "story" ? "Story" : words[name]);
    tab.classList.add("sf-tab");
    tab.setAttribute("role", "tab");
    tab.dataset.sfTab = name;
    const panel = node("div", "sf-panel");
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-label", words[name]);
    panel.hidden = true;
    tabs[name] = tab;
    panels[name] = panel;
    bar.append(tab);
    root.append(panel);
    listen(tab, "click", () => select(name));
  }
  listen(bar, "keydown", event => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = names[(names.indexOf(current) + step + names.length) % names.length];
    select(next);
    tabs[next].focus();
  });

  // Filme in Zufallsfolge, jede Minute der nächste. Jeder läuft einmal, dann wird neu gemischt.
  // Unterbrechungen (Pause, anderer Reiter, ausgeblendet) behalten die Restzeit des Films.
  const films = filmsFor(app);
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const stage = node("div", "sf-stage");
  const filmTitle = node("h3");
  const filmText = node("p");
  const controls = node("div", "sf-controls");
  const previous = button("‹", words.previous);
  const toggle = button("", words.pause);
  const next = button("›", words.next);
  controls.append(previous, toggle, next);
  panels.films.append(stage, filmTitle, filmText, controls);
  let order = mischen(films);
  let index = 0;
  let player;
  let timer;
  let deadline = null;
  let remaining = FILM_MS;
  let paused = motion.matches;
  let visible = true;

  function playback() {
    window.clearTimeout(timer);
    if (deadline !== null) remaining = Math.max(0, deadline - window.performance.now());
    deadline = null;
    toggle.textContent = paused ? "▶" : "❚❚";
    toggle.title = paused ? words.play : words.pause;
    toggle.setAttribute("aria-label", toggle.title);
    if (!player) return;
    if (paused || !visible || current !== "films" || document.hidden) return player.pause();
    player.play();
    deadline = window.performance.now() + remaining;
    timer = window.setTimeout(() => step(1), remaining);
  }

  function show() {
    const film = order[index];
    player?.destroy();
    player = createShowboxDemo(document, film.stil);
    stage.replaceChildren(player.element);
    filmTitle.textContent = `${film.produkt}: ${film.titel}`;
    filmText.textContent = film.text;
    deadline = null;
    remaining = FILM_MS;
    playback();
  }

  function step(direction) {
    const target = index + direction;
    if (target >= order.length) {
      order = mischen(films, Math.random, order[index]);
      index = 0;
    } else index = target < 0 ? order.length - 1 : target;
    show();
  }
  listen(previous, "click", () => step(-1));
  listen(next, "click", () => step(1));
  listen(toggle, "click", () => { paused = !paused; playback(); });
  listen(document, "visibilitychange", playback);
  listen(motion, "change", () => { paused = motion.matches; playback(); });
  // Ausgeblendete Showbox: keine Filme im Hintergrund.
  const watcher = window.IntersectionObserver && new window.IntersectionObserver(seen => {
    visible = seen.at(-1).isIntersecting;
    playback();
  });
  watcher?.observe(root);

  // Separate Aktivhilfe: Suche, Liste und Zeigen auf Bedienelemente der App.
  const activeButton = button(words.active, words.activeTip);
  activeButton.setAttribute("aria-pressed", "false");
  const search = node("input", "sf-search");
  search.type = "search";
  search.placeholder = words.search;
  search.setAttribute("aria-label", words.search);
  const card = node("div", "sf-card");
  card.setAttribute("aria-live", "polite");
  const list = node("ul", "sf-list");
  const stand = node("small");
  panels.help.append(...(pointing ? [activeButton] : []), search, card, list, stand);
  let entries;
  let active = false;
  const tooltips = new Set();

  function explain(entry) {
    card.replaceChildren(node("h3", "", entry.name), node("p", "", entry.zweck));
    for (const [label, value] of [[words.how, entry.bedienung], [words.result, entry.ergebnis], [words.note, entry.hinweis]]) {
      if (value) card.append(node("p", "", `${label}: ${value}`));
    }
  }

  function renderList() {
    const query = normalizeName(search.value);
    const found = entries.filter(entry => !query || normalizeName(`${entry.name} ${entry.zweck}`).includes(query));
    list.replaceChildren(...found.map(entry => {
      const item = node("li");
      const open = button(entry.name, entry.zweck);
      open.addEventListener("click", () => explain(entry));
      item.append(open);
      return item;
    }));
    if (!found.length) list.append(node("li", "", words.none));
  }

  let helpLoad;
  function loadHelp() {
    return helpLoad ??= json(helpUrl ?? `${assetBase}hilfe/${app}.json`).then(data => {
      entries = data.gruppen.flatMap(group => group.eintraege);
      stand.textContent = `${words.stand}: ${data.stand}`;
      renderList();
    }).catch(() => { helpLoad = undefined; card.textContent = words.failed; });
  }

  function point(event) {
    if (!active || !entries) return;
    const target = event.target.closest?.("button, a[href], summary, input, select, [role=tab], [role=button], label");
    if (!target || root.contains(target)) return;
    const entry = findHelp(entries, [
      target.getAttribute("aria-label"), target.getAttribute("title"), target.textContent, target.getAttribute("placeholder"),
      // Ohne angehängte Tastenkürzel und Zähler in eigenen Elementen.
      [...target.childNodes].filter(child => child.nodeType === 3).map(child => child.data).join(" "),
    ]);
    if (!entry) return;
    explain(entry);
    if (!target.hasAttribute("title")) {
      target.title = entry.zweck;
      tooltips.add(target);
    }
  }

  function setActive(value) {
    active = value;
    activeButton.setAttribute("aria-pressed", String(value));
    if (value) return;
    for (const target of tooltips) target.removeAttribute("title");
    tooltips.clear();
  }
  listen(activeButton, "click", () => setActive(!active));
  listen(search, "input", () => entries && renderList());
  listen(appDocument, "pointerover", point);
  listen(appDocument, "focusin", point);
  listen(appDocument, "keydown", event => { if (event.key === "Escape" && active) setActive(false); });

  // Family-News: erst der veröffentlichte Stand, sonst die mitgelieferte Datei.
  const newsList = node("ul", "sf-news");
  panels.news.append(node("small", "", words.newsNote), newsList);
  let newsLoad;
  function loadNews() {
    const read = url => json(url).then(data => {
      if (!validNews(data)) throw new Error("Invalid news");
      return data;
    });
    const local = () => read(`${assetBase}family-news.json`);
    return newsLoad ??= (baseUrl ? read(new URL("family-news.json", baseUrl).href).catch(local) : local())
      .then(data => {
        newsList.replaceChildren(...[...data.meldungen].sort((a, b) => b.datum.localeCompare(a.datum)).map(item => {
          const row = node("li");
          const link = node("a", "", `${words.source}: ${item.quelle.slice("https://".length)}`);
          link.href = item.quelle;
          link.target = "_blank";
          link.rel = "noreferrer noopener";
          link.title = item.quelle;
          row.append(node("strong", "", `${item.datum} · ${item.produkt}: ${item.titel}`), node("p", "", item.text), link);
          return row;
        }));
      }).catch(() => { newsLoad = undefined; newsList.replaceChildren(node("li", "", words.failed)); });
  }

  // Gimmicks: Uhr, eigene Musik, Wetter auf Knopfdruck. Erst beim Öffnen gebaut.
  let clock;
  let clockTimer;
  let trackUrl;
  let audio;
  const tick = () => { clock.textContent = new Date().toLocaleTimeString(locale); };
  function buildExtras() {
    if (clock) return;
    clock = node("p", "sf-clock");
    const musicLabel = node("label", "sf-music", words.music);
    const file = node("input");
    file.type = "file";
    file.accept = ".mp3,audio/mpeg";
    file.title = words.music;
    musicLabel.append(file);
    audio = node("audio");
    audio.controls = true;
    audio.hidden = true;
    const trackStatus = node("p");
    trackStatus.setAttribute("role", "status");
    panels.extras.append(clock, musicLabel, audio, trackStatus);
    listen(audio, "error", () => { audio.hidden = true; trackStatus.textContent = words.badTrack; });
    listen(file, "change", () => {
      if (!file.files[0]) return;
      trackStatus.textContent = "";
      if (trackUrl) window.URL.revokeObjectURL(trackUrl);
      trackUrl = window.URL.createObjectURL(file.files[0]);
      audio.src = trackUrl;
      audio.hidden = false;
    });
    if (weather) {
      const ask = button(words.weather, words.weatherTip);
      const reading = node("p");
      reading.setAttribute("role", "status");
      panels.extras.append(ask, reading);
      listen(ask, "click", async () => {
        reading.textContent = words.loading;
        try {
          const { current: value } = await json(WEATHER);
          if (!Number.isFinite(value?.temperature_2m)) throw new Error("Invalid reading");
          reading.textContent = `${value.temperature_2m} °C · ${String(value.time).slice(11)} Berlin`;
        } catch {
          reading.textContent = words.failed;
        }
      });
    }
  }

  let story;
  function select(name, broadcast = true) {
    const returning = name === "program" && current !== name;
    current = name;
    for (const key of names) {
      tabs[key].setAttribute("aria-selected", String(key === name));
      tabs[key].tabIndex = key === name ? 0 : -1;
      panels[key].hidden = key !== name;
    }
    if (name !== "help" && active) setActive(false);
    window.clearInterval(clockTimer);
    if (name === "extras") { buildExtras(); tick(); clockTimer = window.setInterval(tick, 1000); }
    if (name === "help") loadHelp();
    if (name === "news") loadNews();
    if (name === "films" && !player) show();
    else playback();
    story?.select(name, broadcast);
    if (returning) program?.refresh?.();
  }

  // Der Kampagnen-Player darf nur abrufen, solange sein Reiter offen ist (zweites Argument).
  const program = mountProgram?.(panels.program, () => current === "program");
  story = mountStory({app, side, locale, product: PRODUCTS[app], panel: panels.story, node, button, listen, relay, onChapter, select});
  select(story.start ? "story" : (story.previous === "program" && mountProgram ? "program" : "films"), false);

  return {
    select,
    destroy() {
      setActive(false);
      story.destroy();
      scope.abort();
      watcher?.disconnect();
      window.clearTimeout(timer);
      window.clearInterval(clockTimer);
      // Ein entferntes Audioelement spielt sonst ohne Bedienung weiter.
      if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); }
      if (trackUrl) window.URL.revokeObjectURL(trackUrl);
      player?.destroy();
      program?.destroy?.();
      root.remove();
    },
  };
}
