import { mountShowbox } from "./showbox.mjs";
import { mountFamilyShowbox } from "./showbox-family.mjs";

export const SHOWBOX_ORIGIN = "https://v2202608211799501333.goodsrv.de/showbox/v1/";

const LABELS = {
  de: {
    links: "Showbox links", rechts: "Showbox rechts", settings: "Kampagne verwalten",
    automatic: "Automatisch vom Server", campaign: "Kampagne", archive: "Kampagnen-ZIP importieren",
    imported: "Kampagne importiert.", invalid: "Die ZIP-Datei ist für diese Showbox ungültig.",
    unavailable: "Die Kampagne konnte nicht gewählt werden.",
  },
  en: {
    links: "Left showbox", rechts: "Right showbox", settings: "Manage campaign",
    automatic: "Automatic from server", campaign: "Campaign", archive: "Import campaign ZIP",
    imported: "Campaign imported.", invalid: "The ZIP file is invalid for this showbox.",
    unavailable: "The campaign could not be selected.",
  },
};

export function showboxLabels(locale) {
  return locale === "en" ? LABELS.en : LABELS.de;
}

export function mountShowboxPanel(host, app, seite, locale) {
  const panel = document.createElement("div");
  const management = document.createElement("details");
  const summary = document.createElement("summary");
  const pickerLabel = document.createElement("label");
  const pickerCaption = document.createElement("span");
  const picker = document.createElement("select");
  const fileLabel = document.createElement("label");
  const fileCaption = document.createElement("span");
  const file = document.createElement("input");
  const result = document.createElement("p");
  let labels = showboxLabels(locale);
  let explicit = null;
  let controller;

  panel.className = "family-showbox-stage";
  management.className = "family-showbox-management";
  file.type = "file";
  file.accept = ".zip,application/zip";
  result.setAttribute("role", "status");
  pickerLabel.append(pickerCaption, picker);
  fileLabel.append(fileCaption, file);
  management.append(summary, pickerLabel, fileLabel, result);
  const program = document.createElement("div");
  program.className = "family-showbox-program";
  program.append(panel, management);
  let family;
  let familyLocale;
  let programOpen = () => false;

  // The family program follows the panel language; the campaign player itself is kept.
  function showFamily(language) {
    if (family && familyLocale === language) return;
    family?.destroy();
    familyLocale = language;
    family = mountFamilyShowbox(host, {
      app, side: seite, locale: language, baseUrl: SHOWBOX_ORIGIN, pointing: false, weather: false,
      helpUrl: `/hilfe-${app}.json`,
      mountProgram: (container, open) => {
        programOpen = open;
        container.append(program);
        return { refresh: () => controller.refresh() };
      },
    });
  }

  function updateOptions() {
    const choices = controller?.listCampaigns() ?? [];
    const key = JSON.stringify([labels.automatic, choices.map(({ kampagne, version }) => [kampagne, version])]);
    if (picker.dataset.options !== key) {
      picker.replaceChildren(new Option(labels.automatic, ""), ...choices.map(({ kampagne, version }) =>
        new Option(kampagne + " · " + version, kampagne)));
      picker.dataset.options = key;
    }
    picker.value = explicit ?? "";
    if (picker.selectedIndex < 0) picker.value = "";
  }

  controller = mountShowbox(panel, {
    app, seite, baseUrl: SHOWBOX_ORIGIN, locale,
    canSync: () => programOpen(),  // campaigns are read only while the Program tab is open
    onStatus({ selection }) {
      explicit = selection;
      updateOptions();
    },
  });
  picker.addEventListener("change", async () => {
    try {
      await controller.selectCampaign(picker.value || null);
      result.textContent = "";
    } catch {
      result.textContent = labels.unavailable;
      updateOptions();
    }
  });
  file.addEventListener("change", async () => {
    const archive = file.files[0];
    if (!archive) return;
    file.disabled = true;
    try {
      await controller.importCampaign(archive);
      result.textContent = labels.imported;
    } catch {
      result.textContent = labels.invalid;
    } finally {
      file.value = "";
      file.disabled = false;
    }
  });

  function setLocale(language) {
    labels = showboxLabels(language);
    summary.textContent = labels.settings;
    pickerCaption.textContent = labels.campaign;
    fileCaption.textContent = labels.archive;
    controller.setLocale(language);
    showFamily(language === "en" ? "en" : "de");
  }

  setLocale(locale);
  return {
    setLocale,
    destroy() {
      family.destroy();
      controller.destroy();
      program.remove();
    },
  };
}

const standalone = document.querySelector("[data-family-showbox-document]");
if (standalone) {
  const query = new URLSearchParams(location.search);
  const app = query.get("app");
  const seite = query.get("seite");
  if (["kirabridge", "kiros"].includes(app) && ["links", "rechts"].includes(seite)) {
    const controller = mountShowboxPanel(standalone, app, seite, query.get("lang"));
    window.updateFamilyShowbox = (lang, theme) => {
      document.documentElement.lang = lang === "en" ? "en" : "de";
      document.documentElement.dataset.showboxTheme = theme === "light" ? "light" : "dark";
      controller.setLocale(document.documentElement.lang);
    };
    window.updateFamilyShowbox(query.get("lang"), query.get("theme"));
  }
}
