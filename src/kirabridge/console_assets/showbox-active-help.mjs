import { makeShowboxLayer, makeShowboxStage } from "./showbox.mjs";

// Control IDs are local to the app namespace. The host resolves only these
// exact, unique targets inside its header. Content never receives DOM objects.
export const ACTIVE_HELP_REGISTRY = {
  kirabridge: [
    {
      id: "kirabridge.header.permissions",
      selector: '.kb-header-actions button[data-go="permissions"]',
      de: {
        title: "Rechte", purpose: "Hier siehst du die verfügbaren Freigaben für KiraBridge.",
        steps: ["Öffne „Rechte“ in der Kopfleiste.", "Lies die aktuelle Freigabe und prüfe eine Änderung vor dem Speichern."],
        result: "Im Hauptbereich erscheint die Ansicht „Rechte“.",
        warning: "Wenn eine Freigabe fehlt, prüfe die aktive Sitzung und die angezeigte Entscheidung.",
      },
      en: {
        title: "Permissions", purpose: "See the permissions available to KiraBridge.",
        steps: ["Open “Permissions” in the header.", "Read the current permission and review any change before saving."],
        result: "The main area shows the Permissions view.",
        warning: "If a permission is missing, check the active session and the displayed decision.",
      },
    },
    {
      id: "kirabridge.header.settings",
      selector: '.kb-header-actions button[data-go="settings"]',
      de: {
        title: "Einstellungen", purpose: "Hier findest du Einstellungen zur Darstellung und zu den Showbox-Registerkarten.",
        steps: ["Öffne „Einstellungen“ in der Kopfleiste.", "Suche die gewünschte Einstellung in der geöffneten Ansicht."],
        result: "Im Hauptbereich erscheint die Ansicht „Einstellungen“.",
        warning: "Fehlen die Showbox-Registerkarten, prüfe zuerst, ob du die Browser- oder die Desktop-Ansicht verwendest.",
      },
      en: {
        title: "Settings", purpose: "Find display settings and Showbox tab options.",
        steps: ["Open “Settings” in the header.", "Find the setting you want in the open view."],
        result: "The main area shows the Settings view.",
        warning: "If the Showbox tabs are missing, first check whether you are in the browser or desktop view.",
      },
    },
    {
      id: "kirabridge.header.service-status",
      selector: "#bridge-indicator[role=status]",
      de: {
        title: "Dienststatus", purpose: "Der Punkt neben KiraBridge zeigt den zuletzt ermittelten Zustand des Dienstes.",
        steps: ["Fahre über den Statuspunkt oder setze im Aktivhilfe-Modus den Tastaturfokus darauf.", "Lies die dazugehörige Statusmeldung."],
        result: "Die Statusanzeige meldet beispielsweise Bereitschaft, laufende Arbeit oder einen unbekannten Zustand.",
        warning: "Bei unbekanntem Status kannst du über „Prüfen“ eine neue Prüfung anstoßen.",
      },
      en: {
        title: "Service status", purpose: "The dot next to KiraBridge shows the latest observed service state.",
        steps: ["Hover over the status dot or focus it with the keyboard while Active help is on.", "Read the associated status message."],
        result: "The status shows, for example, that the service is ready, working, or in an unknown state.",
        warning: "If the status is unknown, use “Check” to run another check.",
      },
    },
  ],
};

const labels = {
  de: {
    mode: "Aktivhilfe", select: "Bedienelement wählen", empty: "Fahre über ein Bedienelement, fokussiere es oder wähle es hier aus.",
    steps: "Bedienung", result: "Sichtbares Ergebnis", warning: "Bei Problemen",
  },
  en: {
    mode: "Active help", select: "Choose a control", empty: "Hover over a control, focus it, or choose it here.",
    steps: "Steps", result: "What you’ll see", warning: "If something goes wrong",
  },
};

export function attachActiveHelpReference(header, slot, onModeChange) {
  const document = header.ownerDocument;
  const create = (tag, text) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  };
  const registry = new Map();
  for (const entry of ACTIVE_HELP_REGISTRY.kirabridge) {
    const matches = header.querySelectorAll(entry.selector);
    if (matches.length === 1) registry.set(matches[0], entry);
  }
  const byID = new Map([...registry.values()].map(entry => [entry.id, entry]));
  // The return channel is in the overview, outside the header hit targets.
  byID.set("kirabridge.return-channel", {
    de: {
      title: "ChatGPT-Rückkanal", purpose: "Browser und Desktop teilen eine Kopplung pro Anschluss.",
      steps: ["Öffne Übersicht → ChatGPT → Rückkanal prüfen.", "Vergleiche das Zielabo, erlaube eine Probe und bestätige den achtstelligen Code aus dem Chat."],
      result: "Die Übersicht unterscheidet Empfangsprobe und aktives Dauerabo.",
      warning: "Fehlt die Abo-Funktion, prüfe Cloud-Modus und Plugin-Rechte. Bestehende Kopplung behalten.",
    },
    en: {
      title: "ChatGPT return channel", purpose: "Browser and desktop share one pairing per connector.",
      steps: ["Open Overview → ChatGPT → Check return channel.", "Match the subscription, allow one probe and confirm the eight-digit code from the chat."],
      result: "Overview distinguishes a confirmed probe from an active persistent subscription.",
      warning: "If subscriptions are unavailable, check cloud mode and plugin permissions. Keep the existing pairing.",
    },
  });
  const statusTarget = [...registry.keys()].find(node => node.id === "bridge-indicator");
  const originalTabIndex = statusTarget?.getAttribute("tabindex") ?? null;
  const toggle = create("button");
  toggle.className = "quiet np-button showbox-active-help-toggle";
  toggle.type = "button";
  toggle.setAttribute("aria-controls", "showbox-active-help");
  toggle.setAttribute("aria-pressed", "false");
  header.querySelector(".kb-header-actions").append(toggle);

  const root = create("section");
  root.className = "showbox showbox-active-help";
  root.id = "showbox-active-help";
  root.hidden = true;
  root.setAttribute("aria-labelledby", "showbox-active-help-title");
  const stage = makeShowboxStage(document);
  const title = create("h2");
  title.id = "showbox-active-help-title";
  const caption = create("span");
  const select = create("select");
  const picker = create("label");
  picker.append(caption, select);
  const layers = ["context", "steps", "outcome"].map(name => {
    const layer = makeShowboxLayer(document);
    layer.dataset.helpLayer = name;
    return layer;
  });
  const purpose = create("p");
  const stepsHeading = create("h3");
  const steps = create("ol");
  const resultHeading = create("h3");
  const result = create("p");
  const warningHeading = create("h3");
  const warning = create("p");
  layers[0].append(title, purpose);
  layers[1].append(stepsHeading, steps);
  layers[2].append(resultHeading, result, warningHeading, warning);
  stage.append(...layers);
  const announcement = create("p");
  announcement.className = "sr-only";
  announcement.setAttribute("role", "status");
  root.append(picker, stage, announcement);
  slot.append(root);

  let enabled = false;
  let language;
  let hovered = null;
  let focused = null;
  let picked = null;
  let rendered;
  let modality = "";

  function render() {
    const words = labels[language];
    const id = enabled ? hovered ?? focused ?? picked : null;
    const source = id ? modality : "";
    if (rendered?.id === id && rendered?.language === language && rendered?.source === source) return;
    rendered = { id, language, source };
    const entry = byID.get(id)?.[language];
    root.dataset.helpId = id ?? "";
    root.dataset.helpSource = source;
    title.textContent = entry?.title ?? words.mode;
    purpose.textContent = entry?.purpose ?? words.empty;
    layers[1].hidden = layers[2].hidden = !entry;
    steps.replaceChildren(...(entry?.steps ?? []).map(step => create("li", step)));
    result.textContent = entry?.result ?? "";
    warning.textContent = entry?.warning ?? "";
    announcement.textContent = entry?.title ?? "";
  }

  function identify(node) {
    for (const [target, entry] of registry) {
      if (target === node || (node?.nodeType && target.contains(node))) return entry.id;
    }
    return null;
  }

  function setEnabled(value) {
    if (enabled === value) return;
    enabled = value;
    hovered = focused = picked = null;
    select.value = "";
    if (enabled) statusTarget?.setAttribute("tabindex", "0");
    else if (originalTabIndex === null) statusTarget?.removeAttribute("tabindex");
    else statusTarget?.setAttribute("tabindex", originalTabIndex);
    toggle.setAttribute("aria-pressed", String(enabled));
    root.hidden = !enabled;
    render();
    onModeChange();
  }

  function pointer(event) {
    if (!enabled || event.pointerType === "touch") return;
    hovered = identify(event.type === "pointerover" ? event.target : event.relatedTarget);
    modality = hovered ? "pointer" : focused ? "focus" : "selection";
    render();
  }

  function focus(event) {
    if (!enabled) return;
    focused = identify(event.type === "focusin" ? event.target : event.relatedTarget);
    if (focused && event.type === "focusin") hovered = null;
    modality = hovered ? "pointer" : focused ? "focus" : "selection";
    render();
  }

  header.addEventListener("pointerover", pointer);
  header.addEventListener("pointerout", pointer);
  header.addEventListener("focusin", focus);
  header.addEventListener("focusout", focus);
  toggle.addEventListener("click", () => setEnabled(!enabled));
  select.addEventListener("change", () => {
    picked = byID.has(select.value) ? select.value : null;
    hovered = focused = null;
    modality = "selection";
    render();
  });

  function localize(locale) {
    const next = locale === "en" ? "en" : "de";
    if (next === language) return;
    language = next;
    const words = labels[language];
    toggle.textContent = words.mode;
    caption.textContent = words.select;
    const options = [["", "—"], ...[...byID].map(([id, entry]) => [id, entry[language].title])];
    select.replaceChildren(...options.map(([id, label]) => {
      const option = create("option", label);
      option.value = id;
      return option;
    }));
    select.value = picked ?? "";
    stepsHeading.textContent = words.steps;
    resultHeading.textContent = words.result;
    warningHeading.textContent = words.warning;
    render();
  }

  localize(document.documentElement.lang);
  return {
    get enabled() { return enabled; },
    localize,
    setAvailable(available) {
      toggle.hidden = !available;
      if (!available) setEnabled(false);
    },
  };
}
