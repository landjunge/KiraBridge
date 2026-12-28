"""The lookups `appcard.run` does before every call."""

import plistlib
from types import SimpleNamespace

import pytest
from test_appcard_run import finder_card

from kirabridge.appcards import library, package, runtime, schema


def bundle(folder, identifier, build="1"):
    contents = folder / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundleIdentifier": identifier,
        "CFBundleShortVersionString": "15",
        "CFBundleVersion": build,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    return str(folder)


def test_spotlight_is_asked_once_and_updates_still_show(tmp_path, monkeypatch):
    app = bundle(tmp_path / "Finder.app", "com.apple.finder")
    asked = []

    def run(*args, **kwargs):
        asked.append(args)
        return SimpleNamespace(stdout=f"{app}\n")

    monkeypatch.setattr(runtime.sys, "platform", "darwin")
    monkeypatch.setattr(runtime.subprocess, "run", run)
    monkeypatch.setattr(runtime, "_bundles", {})
    assert runtime.installed("com.apple.finder")["build"] == "1"
    bundle(tmp_path / "Finder.app", "com.apple.finder", "2")
    assert runtime.installed("com.apple.finder")["build"] == "2" and len(asked) == 1
    bundle(tmp_path / "Finder.app", "com.example.other")
    assert runtime.installed("com.apple.finder") is None and len(asked) == 2


def test_finding_a_card_reads_only_that_card(tmp_path, monkeypatch):
    library.add(tmp_path, package.build(finder_card()))
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(library, "cards", lambda *args: pytest.fail("every card unpacked"))
    assert runtime.find("macos.com.apple.finder")["card"]["version"] == 1
    for unknown in ("macos.com.apple.notes", "../macos"):
        with pytest.raises(schema.CardError):
            runtime.find(unknown)


def test_system_bundle_is_verified_before_spotlight(tmp_path, monkeypatch):
    identifier = "com.apple.TextEdit"
    path = tmp_path / "TextEdit.app"
    app = bundle(path, identifier)
    asked = []

    def search(*args, **kwargs):
        asked.append(args)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(runtime.sys, "platform", "darwin")
    monkeypatch.setattr(runtime.subprocess, "run", search)
    monkeypatch.setattr(runtime, "_bundles", {})
    monkeypatch.setattr(runtime, "_SYSTEM_APPS", {identifier: app})
    assert runtime.installed(identifier)["bundle"] == app
    bundle(path, identifier, "2")
    assert runtime.installed(identifier)["build"] == "2"
    assert not asked
    bundle(path, "com.example.other")
    assert runtime.installed(identifier) is None
    info = path / "Contents/Info.plist"
    info.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1", "CFBundleVersion": "3"}))
    assert runtime.installed(identifier) is None
    assert len(asked) == 2
