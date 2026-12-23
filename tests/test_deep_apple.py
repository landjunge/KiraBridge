"""Only disposable test bundles, no apps or existing tests."""

import plistlib
import subprocess

import pytest

from kirabridge.app_controls import deep


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data))


def fixture(root, bundle, **fields):
    write(root / "Contents/Info.plist", {"CFBundleIdentifier": bundle, **fields})
    return root / "Contents/Resources"


def test_preview_wrong_page_is_not_success(tmp_path, monkeypatch):
    bundle = "com.apple.Preview"
    resources = fixture(
        tmp_path,
        bundle,
        CFBundleDocumentTypes=[
            {"LSItemContentTypes": ["com.adobe.pdf"], "CFBundleTypeRole": "Editor"}
        ],
    )
    write(
        resources / "MainMenu.loctable",
        {"de": {"action": "Gehe zu Seite …"}, "fr": {"action": "Aller à la page…"}},
    )
    monkeypatch.setattr(
        deep.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout=b"2 0 210 480"),
    )
    assert deep.probe(bundle, tmp_path)["status"] == "blocked"


@pytest.mark.parametrize("duplicate", [True, False])
def test_finder_isolated_size_and_duplicate_label(tmp_path, duplicate):
    bundle = "com.apple.finder"
    resources = fixture(tmp_path, bundle)
    for lang, action, heading, label in (
        ("de", "Informationen", "Allgemein", "Größe"),
        ("fr", "Lire les informations", "Général", "Taille"),
    ):
        folder = resources / (lang + ".lproj")
        write(folder / "MenuBar.strings", {"entry": action})
        table = {"heading": heading, "field": label}
        if duplicate and lang == "fr":
            table["another"] = label
        write(folder / "InfoWindowGeneralView.strings", table)
    result = deep.probe(bundle, tmp_path)
    assert result["status"] == ("blocked" if duplicate else "adapter")
    if not duplicate:
        assert "4097" in result["evidence"]


def test_calculator_must_resolve_same_function(tmp_path):
    bundle = "com.apple.calculator"
    resources = fixture(tmp_path, bundle)
    file = resources / "Localizable.loctable"
    loc = {
        lang: {"Scientific": mode, "Scientific_Menu": mode, "target": label}
        for lang, mode, label in (
            ("de", "Wissenschaftlich", "Quadratwurzel"),
            ("fr", "Scientifique", "Racine carrée"),
        )
    }
    write(file, loc)
    assert "42" in deep.probe(bundle, tmp_path)["evidence"]
    loc["fr"]["different"] = loc["fr"].pop("target")
    write(file, loc)
    assert deep.probe(bundle, tmp_path)["status"] == "blocked"


def test_settings_requires_panel_link_and_child(tmp_path, monkeypatch):
    bundle = "com.apple.systempreferences"
    panel = bundle + ".GeneralSettings"
    section = "com.apple.SystemProfiler.AboutExtension"
    resources = fixture(tmp_path, bundle)
    about = tmp_path / "AboutExtension.appex/Contents"
    monkeypatch.setattr(deep, "_ABOUT", about)
    parent = resources.parent / "PlugIns/GeneralSettings.appex/Contents"
    write(resources / "Sidebar.plist", [{"content": [panel]}, {"catch_all": True}])
    write(
        parent / "Info.plist",
        {
            "CFBundleIdentifier": panel,
            "EXAppExtensionAttributes": {
                "SettingsExtensionAttributes": {
                    "presentsInSidebar": True,
                    "hosted_bundles": [section],
                }
            },
        },
    )
    write(about / "Info.plist", {"CFBundleIdentifier": section})
    for folder, label in [(parent, "Allgemein"), (about, "Info")]:
        write(
            folder / "Resources/InfoPlist.loctable",
            {lang: {"CFBundleDisplayName": label} for lang in ("de", "fr")},
        )
    write(
        about / "Resources/SPInfo.loctable", {lang: {"OS_LABEL": "macOS"} for lang in ("de", "fr")}
    )
    assert deep.probe(bundle, tmp_path)["status"] == "resources"
    write(about / "Info.plist", {"CFBundleIdentifier": "wrong"})
    assert deep.probe(bundle, tmp_path)["status"] == "blocked"
