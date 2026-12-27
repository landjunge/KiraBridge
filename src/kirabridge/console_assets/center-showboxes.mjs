const workspace = document.getElementById("family-workspace");
const settings = document.getElementById("family-showbox-settings");
const leftPanel = document.getElementById("agent-sidebar") ? "agent-sidebar" : "process-panel";
const layout = [["links", leftPanel], ["rechts", "details-panel"]];
const labels = {
  de: { regular: ["Prozesse", "Details"], kirOSRegular: ["Sitzungen", "Arbeitsbereich"], settings: "Showbox-Registerkarten" },
  en: { regular: ["Processes", "Details"], kirOSRegular: ["Sessions", "Workspace"], settings: "Showbox tabs" },
};
let currentApp = "kirabridge";
let rails = [];
let lastKirOSStatus = null;
let helpReference;

function element(tag, attributes = {}) {
  const item = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) item.setAttribute(key, value);
  return item;
}

function readPreference(side, feature) {
  try {
    return localStorage.getItem("family.showbox." + currentApp + "." + side + "." + feature);
  } catch {
    return null;
  }
}

function savePreference(side, feature, value) {
  try {
    localStorage.setItem("family.showbox." + currentApp + "." + side + "." + feature, value);
  } catch {
    // When browser storage is unavailable, the open view still works.
  }
}

function createRail([side, id], index) {
  const aside = document.getElementById(id);
  const tabs = element("div", { class: "family-showbox-tabs", role: "tablist" });
  const button = (name, controls) => element("button", {
    id: id + "-" + name + "-tab", type: "button", role: "tab", "aria-controls": controls, class: "np-button",
  });
  const regularTab = button("regular", id + "-regular");
  const showboxTab = button("showbox", id + "-showbox");
  const regular = element("div", { id: id + "-regular", role: "tabpanel", "aria-labelledby": regularTab.id });
  const kirOS = element("div", { "data-family-kiros-regular": "", hidden: "" });
  const base = element("div", { "data-family-showbox-regular": "" });
  const content = element("iframe", { id: id + "-showbox", "data-family-showbox-content": "",
    role: "tabpanel", "aria-labelledby": showboxTab.id, title: "", loading: "lazy",
    referrerpolicy: "no-referrer", sandbox: "allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox", allow: "autoplay", hidden: "" });
  const enabled = element("input", { type: "checkbox" });
  const name = element("span");
  const field = element("label", { class: "settings-row" });
  const status = element("p", { class: "small" });
  const kirOSHeading = element("h2");

  base.append(...aside.childNodes);
  kirOS.append(kirOSHeading, status);
  regular.append(base, kirOS);
  tabs.append(regularTab, showboxTab);
  aside.append(tabs, regular, content);
  field.append(enabled, name);
  settings.append(field);
  regularTab.addEventListener("click", () => select(rail, false));
  showboxTab.addEventListener("click", () => select(rail, true));
  tabs.addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key) || !rail.enabled.checked) return;
    event.preventDefault();
    select(rail, event.key === "End" || (event.key !== "Home" && event.target === regularTab), true);
  });
  enabled.addEventListener("change", () => {
    savePreference(side, "visible", String(enabled.checked));
    if (!enabled.checked) select(rail, false);
    updateRail(rail);
  });
  const rail = { side, index, tabs, aside, regularTab, showboxTab, base, kirOS, regular, kirOSHeading,
    content, enabled, name, status, showing: false };
  return rail;
}

function select(rail, show, keyFocus = false) {
  rail.showing = show && rail.enabled.checked;
  savePreference(rail.side, "open", String(rail.showing));
  updateRail(rail);
  if (keyFocus) (rail.showing ? rail.showboxTab : rail.regularTab).focus();
}

function updateStatus() {
  const language = document.documentElement.lang;
  const text = lastKirOSStatus
    ?? (language === "en" ? "KirOS status is being checked." : "Der KirOS-Status wird geprüft.");
  for (const rail of rails) rail.status.textContent = text;
}

function showboxName(locale, side) {
  const en = locale === "en";
  return side === "links"
    ? (en ? "Left showbox" : "Showbox links")
    : (en ? "Right showbox" : "Showbox rechts");
}

function showboxURL(rail) {
  const url = new URL("/showbox-panel", location.origin);
  url.hostname = "localhost";
  url.searchParams.set("app", currentApp);
  url.searchParams.set("seite", rail.side);
  url.searchParams.set("lang", document.documentElement.lang);
  url.searchParams.set(
    "theme",
    document.documentElement.dataset.theme === "light" ? "light" : "dark",
  );
  return url.href;
}

function unloadFrame(rail) {
  rail.content.removeAttribute("src");
  delete rail.content.dataset.src;
  rail.content.remove();
}

function panelVisible(rail) {
  const style = getComputedStyle(rail.aside);
  return style.display !== "none"
    && style.visibility !== "hidden"
    && rail.aside.getClientRects().length > 0;
}

function loadFrame(rail, title) {
  const src = showboxURL(rail);
  rail.content.title = title;
  if (rail.content.parentElement !== rail.aside) rail.aside.append(rail.content);
  if (rail.content.dataset.src !== src) {
    rail.content.dataset.src = src;
    rail.content.src = src;
  }
}

function updateRail(rail) {
  const locale = document.documentElement.lang;
  const words = labels[locale] ?? labels.de;
  const name = showboxName(locale, rail.side);
  const showingKirOS = currentApp === "kiros";
  rail.base.hidden = showingKirOS;
  rail.kirOS.hidden = !showingKirOS;
  rail.kirOSHeading.textContent = words.kirOSRegular[rail.index];
  rail.tabs.setAttribute("aria-label", showingKirOS ? "KirOS" : "KiraBridge");
  rail.regularTab.textContent = (showingKirOS ? words.kirOSRegular : words.regular)[rail.index];
  rail.showboxTab.textContent = name;
  rail.name.textContent = name;
  rail.aside.dataset.familyShowboxApp = currentApp;
  const helping = rail.side === "links" && helpReference?.enabled;
  rail.tabs.hidden = helping || !rail.enabled.checked;
  rail.regular.hidden = helping || rail.showing;
  rail.regularTab.setAttribute("aria-selected", String(!rail.showing));
  rail.showboxTab.setAttribute("aria-selected", String(rail.showing));
  rail.regularTab.tabIndex = rail.showing ? -1 : 0;
  rail.showboxTab.tabIndex = rail.showing ? 0 : -1;
  const playerVisible = !helping && rail.enabled.checked && rail.showing && panelVisible(rail);
  rail.content.hidden = !playerVisible;
  if (!playerVisible) {
    unloadFrame(rail);
  } else {
    loadFrame(rail, name);
  }
  workspace.classList.toggle("family-showbox-layout", rails.some(item => item.enabled.checked));
}

function switchApp(app) {
  if (currentApp !== app) {
    for (const rail of rails) {
      unloadFrame(rail);
    }
  }
  currentApp = app;
  for (const rail of rails) {
    rail.enabled.checked = readPreference(rail.side, "visible") !== "false";
    rail.showing = rail.enabled.checked && readPreference(rail.side, "open") !== "false";
  }
  helpReference?.setAvailable(app === "kirabridge");
  for (const rail of rails) updateRail(rail);
}

if (settings && window.__kbNativeFamilyShowboxes === true) settings.hidden = true;

if (workspace && settings && !settings.hidden && !document.documentElement.classList.contains("native-shell")) {
  rails = layout.map(createRail);
  function localize() {
    helpReference?.localize(document.documentElement.lang);
    settings.querySelector("h3").textContent = (labels[document.documentElement.lang] ?? labels.de).settings;
    updateStatus();
    for (const rail of rails) updateRail(rail);
  }
  const refreshRails = () => {
    for (const rail of rails) updateRail(rail);
  };
  const observer = new MutationObserver(refreshRails);
  observer.observe(workspace, { attributes: true, attributeFilter: ["class"] });
  window.addEventListener("resize", refreshRails);
  window.addEventListener("np-kirabridge-workspace", event => switchApp(event.detail));
  window.addEventListener("np-kirabridge-language", localize);
  window.addEventListener("np-kirabridge-theme", () => {
    for (const rail of rails) {
      if (rail.showing) updateRail(rail);
    }
  });
  window.addEventListener("np-kiros-catalog", event => {
    lastKirOSStatus = event.detail;
    updateStatus();
  });
  switchApp(workspace.dataset.familyWorkspaceApp ?? "kirabridge");
  localize();
  if (new URLSearchParams(location.search).get("showbox-help") === "reference") {
    const { attachActiveHelpReference } = await import("./showbox-active-help.mjs");
    const header = document.querySelector(".kb-top-chrome");
    if (header?.querySelector(".kb-header-actions")) {
      helpReference = attachActiveHelpReference(header, rails[0].aside, () => updateRail(rails[0]));
      helpReference.setAvailable(currentApp === "kirabridge");
    }
  }
}
