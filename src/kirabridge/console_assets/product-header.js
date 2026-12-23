/* KiraBridge host adapter: reuse authenticated control snapshots and the native
 * family switch. Only a catalog ID crosses the web→native boundary here; no
 * URL, argv, PID or shell is ever accepted from this renderer. */
import {createElapsed} from "./networkpunkt-appbar-state.js";
import {APP_CATALOG} from "./networkpunkt-appbar-catalog.js";
import {mountProductHeader} from "./networkpunkt-product-header.js";
let latest = null;
const slot = document.querySelector("[data-product-header]");
const eventSource = slot?.dataset.statusSource === "control-events";
const query = new URLSearchParams(location.search);
const nativeShell = query.get("shell") === "native";
const tauriDock = window.__kbNativeFamilyDock === true;
let locale = document.documentElement.lang;
if(nativeShell){
  const requested = query.get("lang");
  if(["de","en"].includes(requested)) locale = requested;
}else try { const saved = localStorage.getItem("kirabridge.locale"); if (["de","en"].includes(saved)) locale = saved; } catch { /* Existing cosmetic preference is optional. */ }
const labels = {
  de:{serviceStatus:"Status",inbox:"Postfach",refreshPage:"Aktualisieren",protocol:"Protokoll ↗",services:"Dienste",overview:"Übersicht",terminals:"Terminals",keyboard:"Tastatur",doctor:"Doktor",permissions:"Rechte",identity:"Mit wem arbeitest du?",peers:"Teamnachrichten",currentPermission:"Aktuelle Freigabe",help:"Etwas funktioniert nicht?",openDoctor:"Doktor öffnen →",yourTerminals:"Deine Terminals",agents:"Agenten",agentSessions:"Agentensitzungen",coordinatorRefresh:"Aktualisieren",coordinatorTeam:"Team",repairDoctor:"Reparatur-Doktor",protocolTitle:"Was tatsächlich passiert",older:"Ältere Einträge",voiceAssistants:"Sprachassistenten",voiceStatusNote:"Status aus den letzten Prüfungen",cliAgents:"Agenten-CLIs",reload:"Neu laden",details:"Details",placeholder:"Vorschau",agentDetails:"Agentendetails",selectAgentHint:"Wähle eine Karte, um den Status zu sehen. Weitere Inhalte folgen.",workContext:"Arbeitskontext",workContextPlaceholder:"Auftrag, Sitzungs-ID und Rechner werden hier ergänzt.",settingsHeading:"Einstellungen",settingsButton:"⚙ Einstellungen",rightsButton:"◈ Rechte",backToOverview:"Zur Übersicht",displaySettings:"Darstellung",displaySettingsHelp:"Sprache und Seitenleisten werden lokal für diese Konsole gespeichert. Berechtigungen werden separat verwaltet.",language:"Sprache",appearance:"Farbschema",light:"Hell",dark:"Dunkel",sidebars:"Seitenleisten",processSidebar:"Agenten",detailsSidebar:"Details",layout:"Layout",resetLayout:"Standardlayout wiederherstellen",coordinatorUnknown:"Koordinator ungeprüft",coordinatorUnavailable:"Koordinatorstatus nicht verfügbar",protocolWindowHint:"Nur das Protokoll öffnet ein eigenes Fenster."},
  en:{serviceStatus:"Status",inbox:"Inbox",refreshPage:"Refresh",protocol:"Activity log ↗",services:"Services",overview:"Overview",terminals:"Terminals",keyboard:"Keyboard",doctor:"Doctor",permissions:"Permissions",identity:"Who are you working with?",peers:"Team messages",currentPermission:"Current permission",help:"Something not working?",openDoctor:"Open doctor →",yourTerminals:"Your terminals",agents:"Agents",agentSessions:"Agent sessions",coordinatorRefresh:"Refresh",coordinatorTeam:"Team",repairDoctor:"Repair doctor",protocolTitle:"What actually happened",older:"Older entries",voiceAssistants:"Voice assistants",voiceStatusNote:"Status from recent checks",cliAgents:"Agent CLIs",reload:"Reload",details:"Details",placeholder:"Preview",agentDetails:"Agent details",selectAgentHint:"Select a card to inspect its status. More details will follow.",workContext:"Work context",workContextPlaceholder:"Assignment, session ID, and host will be added here.",settingsHeading:"Settings",settingsButton:"⚙ Settings",rightsButton:"◈ Permissions",backToOverview:"Back to overview",displaySettings:"Display",displaySettingsHelp:"Language and sidebars are saved locally for this console. Permissions are managed separately.",language:"Language",appearance:"Color scheme",light:"Light",dark:"Dark",sidebars:"Sidebars",processSidebar:"Agents",detailsSidebar:"Details",layout:"Layout",resetLayout:"Restore default layout",coordinatorUnknown:"Coordinator not checked",coordinatorUnavailable:"Coordinator status unavailable",protocolWindowHint:"Only the activity log opens in a separate window."}
};
Object.assign(labels.de, {checkingConnections:"Verbindungen werden geprüft …",retry:"Erneut prüfen",checkingAgents:"Agentenstatus wird geladen …",closeDetails:"Schließen",checkingStatus:"Wird geprüft …",selectAgentHint:"Öffne die Details einer Agentenkarte.",terminalCheck:"Prüfen",terminalSession:"Sitzung",terminalCodex:"Codex öffnen",terminalSend:"Senden",terminalKeyboardHelp:"Enter sendet deinen Text. Im leeren Feld sendet Enter nur die Taste.",doctorDescription:"Prüft Dienste, Teamrechte und Terminals.",doctorInitial:"Noch keine Prüfung durchgeführt.",doctorRepair:"Dienste wiederherstellen",permissionScope:"Gilt für alle Zugänge",accessFull:"Voll erlaubt",accessFullHelp:"Aktionen im Rahmen deiner erteilten Rechte, ohne zusätzliche Nachfrage.",accessMedium:"Mittel",accessMediumHelp:"Lesen automatisch. Änderungen und Ausführung nach deiner Freigabe.",accessAsk:"Nur mit Erlaubnis",accessAskHelp:"Aufträge warten auf Freigabe. Dauerhafte Ausnahmen stehen unten.",permissionApply:"Übernehmen"});
Object.assign(labels.en, {checkingConnections:"Checking connections …",retry:"Try again",checkingAgents:"Loading agent status …",closeDetails:"Close",checkingStatus:"Checking …",selectAgentHint:"Open details on an agent card.",terminalCheck:"Check",terminalSession:"Session",terminalCodex:"Open Codex",terminalSend:"Send",terminalKeyboardHelp:"Enter sends your text. With an empty field, Enter sends only the key.",doctorDescription:"Checks services, team permissions, and terminals.",doctorInitial:"No checks have run yet.",doctorRepair:"Restore services",permissionScope:"Applies to all accounts",accessFull:"Full access",accessFullHelp:"Actions within your granted permissions run without another prompt.",accessMedium:"Medium",accessMediumHelp:"Reads run automatically. Changes and execution need your approval.",accessAsk:"Approval required",accessAskHelp:"Requests wait for approval. Permanent exceptions are listed below.",permissionApply:"Apply"});
function setLanguage(value) {
  locale = value === "en" ? "en" : "de";
  document.documentElement.lang = locale;
  if(!nativeShell)try { localStorage.setItem("kirabridge.locale", locale); } catch { /* Cosmetic only. */ }
  document.querySelectorAll("[data-kb-language]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.kbLanguage === locale)));
  document.querySelectorAll("[data-kb-text]").forEach(element => {
    const value = labels[locale][element.dataset.kbText]; if (value) element.textContent = value;
  });
  window.dispatchEvent(new Event("np-kirabridge-language"));
}
// The native desktop shell owns the visible DE/EN segment and drives this one switcher.
window.kbSetLanguage = setLanguage;
document.querySelectorAll("[data-kb-language]").forEach(button => button.addEventListener("click", () => setLanguage(button.dataset.kbLanguage)));
if (document.querySelector("[data-kb-language]")||nativeShell) setLanguage(locale);
function metadata(data) {
  const bridge = data?.bridge;
  if (!bridge || typeof bridge !== "object") return {state:"unknown"};
  return {state:bridge.error ? "error" : data.maintenance ? "busy" : bridge.dispatcher_active === true ? "confirmed" : bridge.dispatcher_active === false ? "disconnected" : "unknown",
    version:bridge.runtime?.version};
}

/** Native family-switch bridge. The native host injects `window.__kbFamilySwitch`
 * which accepts exactly one catalog ID and resolves to one of
 * "focused" | "failed" | "uncertain" | "missing".
 * No URL/argv/PID leaves the renderer; a missing bridge is an honest "missing". */
function openDockWorkspace(view) {
  const control = document.querySelector(`[data-view="${view}"]`);
  if (!control) return "missing";
  control.click();
  const panel = document.getElementById(view);
  if (!panel || panel.hidden) return "failed";
  control.focus();
  return "focused";
}

async function openTarget(appId) {
  if (!APP_CATALOG.some((app) => app.id === appId)) return "failed";
  const bridge = window.__kbFamilySwitch;
  if (typeof bridge !== "function") {
    if (eventSource && appId === "kirabridge") {
      const area = document.querySelector(".main-panel");
      area?.setAttribute("tabindex", "-1");
      area?.focus();
      return "focused";
    }
    return "missing";
  }
  try {
    const outcome = await bridge(appId);
    return ["focused","failed","uncertain","missing"].includes(outcome)
      ? outcome : "uncertain";
  } catch {
    return "uncertain";
  }
}

const header = slot ? mountProductHeader(slot, {selfId:"kirabridge", locale, openTarget,
  readSelf:async ({signal}) => {
    if (eventSource) return !latest || latest.age() >= 8000 ? {state:"unknown"} : metadata(latest.data);
    let token;
    try { token = localStorage.getItem("kirabridge.session") || ""; } catch { return {state:"unknown"}; }
    if (!token) return {state:"unknown"};
    const response = await fetch("/api/control/status", {signal,cache:"no-store",headers:{Authorization:"Bearer "+token}});
    if (response.status === 401 || response.status === 403) return {state:"unknown"};
    if (!response.ok) throw Error("Control status unavailable");
    return metadata(await response.json());
  }}) : null;
window.addEventListener("np-kirabridge-status", event => {
  latest = {data:event.detail,age:createElapsed(()=>performance.now(),()=>Date.now())};
  if (eventSource) header?.refresh();
});
window.addEventListener("np-kirabridge-unreachable", () => {latest = null; if (eventSource) header?.refresh();});

const toolSwitcher = document.querySelector(".kb-tool-switcher");
if (toolSwitcher && !nativeShell) {
  const nameButton = ({id, name, color}) => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.familyDockApp = id;
    button.textContent = name.de;
    button.style.setProperty("--tool-accent", color);
    if (id === "kirabridge") button.setAttribute("aria-current", "page");
    return button;
  };
  for (const app of APP_CATALOG) {
    const button = nameButton(app);
    button.addEventListener("click", () => {
      if (tauriDock && app.id === "kirabridge") openDockWorkspace("overview");
      else slot.querySelector(`[data-app-id="${app.id}"]`)?.click();
    });
    toolSwitcher.append(button);
  }

  const kiros = {id:"kiros", name:{de:"KirOS"}, color:"#4fe08e"};
  const iconButton = document.createElement("button");
  iconButton.type = "button";
  iconButton.className = "kb-kiros-icon";
  iconButton.setAttribute("aria-label", "KirOS");
  const icon = document.createElement("img");
  icon.src = "/kiros-product-icon.svg";
  icon.alt = "";
  icon.width = 32;
  icon.height = 32;
  iconButton.append(icon);
  slot.parentElement.append(iconButton);

  const dialog = document.createElement("dialog");
  dialog.className = "np-appbar-dialog";
  const title = document.createElement("h2");
  title.id = "kb-kiros-dialog-title";
  title.textContent = "KirOS";
  dialog.setAttribute("aria-labelledby", title.id);
  const message = document.createElement("p");
  const close = document.createElement("button");
  close.type = "button";
  close.addEventListener("click", () => dialog.close());
  dialog.append(title, message, close);
  document.body.append(dialog);

  const say = (de, en) => {
    message.textContent = locale === "de" ? de : en;
    close.textContent = locale === "de" ? "Schließen" : "Close";
    if (!dialog.open) dialog.showModal();
  };
  const showHint = () => say("Öffne KirOS in der KiraBridge-Mac-App.", "Open KirOS in the KiraBridge Mac app.");
  const showMissing = () => say("KirOS ist nicht installiert/registriert.", "KirOS is not installed/registered.");
  const showUncertain = () => say("Ausgang unklar – KirOS prüfen.", "Outcome unclear – check KirOS.");
  // kiros-open:start
  let kirosPending = false;
  const openKirOS = async () => {
    // KirOS is its own Family app (owner decision 10.12.2026). The Tauri console has no
    // local KirOS view, so there is no local fallback: only "missing" shows a notice.
    // "failed" (switch running, ThreadDesk opening, refused admission) stays silent and
    // "uncertain" asks the user to check KirOS instead of starting a second action.
    if (!tauriDock) { showHint(); return; }
    if (kirosPending) return;
    kirosPending = true;
    try {
      const bridge = window.__kbFamilySwitch;
      let outcome = "missing";
      if (typeof bridge === "function") {
        try {
          const received = await bridge("kiros");
          outcome = ["focused", "failed", "uncertain", "missing"].includes(received) ? received : "uncertain";
        } catch (error) {
          outcome = /family_target_invalid/.test(String(error?.code ?? error?.message ?? error)) ? "missing" : "uncertain";
        }
      }
      if (outcome === "missing") showMissing();
      else if (outcome === "uncertain") showUncertain();
    } finally {
      kirosPending = false;
    }
  };
  // kiros-open:end
  const button = nameButton(kiros);
  button.addEventListener("click", openKirOS);
  iconButton.addEventListener("click", openKirOS);
  toolSwitcher.append(button);
  if (tauriDock) {
    // The local work area does not use AppBar's external-open cooldown.
    const kiraIcon = slot.querySelector('button[data-app-id="kirabridge"]');
    kiraIcon?.addEventListener("click", event => {
      event.stopImmediatePropagation();
      openDockWorkspace("overview");
    }, {capture: true});
    const selectWorkspace = workspace => {
      for (const id of ["kirabridge", "kiros"]) {
        const name = toolSwitcher.querySelector(`[data-family-dock-app="${id}"]`);
        const icon = id === "kirabridge" ? kiraIcon : iconButton;
        for (const control of [name, icon]) {
          if (id === workspace) control?.setAttribute("aria-current", "page");
          else control?.removeAttribute("aria-current");
        }
      }
    };
    selectWorkspace(document.getElementById("family-workspace")?.dataset.familyWorkspaceApp ?? "kirabridge");
    window.addEventListener("np-kirabridge-workspace", event => selectWorkspace(event.detail));
  }
  const localize = () => toolSwitcher.setAttribute("aria-label", locale === "de" ? "Produkte der Familie" : "Family products");
  window.addEventListener("np-kirabridge-language", localize);
  localize();
}
