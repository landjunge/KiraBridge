import plistlib
import threading
import time

from kirabridge.logicgen import api, catalog, plugins, scan


def _root(root_id, path):
    return scan.Root(root_id, str(path), ("",), "Test scope", 0)


def test_refresh_types_versions_changes_and_deletions(tmp_path, monkeypatch):
    snd = tmp_path / "Logic"
    loops = snd / "Apple Loops" / "Pack"
    loops.mkdir(parents=True)
    (loops / "Example.caf").write_bytes(b"not parsed")
    midi = tmp_path / "MIDI"
    midi.mkdir()
    track = midi / "Small Song.mid"
    track.write_bytes(b"midi")
    au = tmp_path / "Components"
    component = au / "Effect.component" / "Contents"
    component.mkdir(parents=True)
    plist = component / "Info.plist"
    plist.write_bytes(plistlib.dumps({"AudioComponents": [{"name": "Maker: Effect"}]}))
    roots = (
        _root("library_bundle", snd),
        _root("user_midi_library", midi),
        _root("au_user", au),
    )
    monkeypatch.setattr(scan, "DEFAULT_ROOTS", roots)
    monkeypatch.setattr(scan, "DEFAULT_INDEX", str(tmp_path / "test.sqlite"))
    installed = {"version": "12.2", "build": "A", "bundle_id": "com.apple.logic10"}
    monkeypatch.setattr(plugins, "logic_version", lambda: installed.copy())
    monkeypatch.setattr(plugins, "logic_internal_plugins", lambda: [])
    monkeypatch.setattr(api, "_CATALOG", None)

    start = api.catalog_search("tape delay", "stock")
    assert start["results"][0]["id"] == "stock:audio_fx:tape-delay"
    assert start["sync"]["factory"]["status"] == "exact_match"
    loop = api.catalog_search("example", "apple_loop")["results"][0]
    assert loop["metadata"] == {"loop_type": None}
    assert loop["status"]["loaded_in_logic"] is False
    au_hit = api.catalog_search("maker", "au_component")["results"][0]
    assert au_hit["metadata"]["usable_in_logic"] is None
    assert au_hit["status"]["installed"] is True
    assert api.catalog_search("song", "midi_file", visible=lambda _: False)["results"] == []
    midi_hit = api.catalog_search("song", "midi_file", visible=lambda _: True)["results"][0]
    denied = api.catalog_get(midi_hit["id"], visible=lambda _: False)
    assert denied == {"error": "Katalog-ID nicht verfügbar"}
    assert "suggestions" not in api.catalog_get("not-there", visible=lambda _: False)

    track.unlink()
    (midi / "New Song.midi").write_bytes(b"midi")
    plist.write_bytes(plistlib.dumps({"AudioComponents": [{"name": "Maker: Other Name"}]}))
    first = api.get_catalog()
    assert api.get_catalog() is first
    installed.update(version="12.3", build="B")
    result = api.catalog_search("tape delay", "stock")
    assert result["results"] == []
    assert result["sync"]["factory"]["status"] == "unsupported_version"
    assert result["sync"]["logic"]["build"] == "B"
    assert api.get_catalog().scan_stats["reused"] >= 1
    assert api.get_catalog().scan_stats["parsed"] == 2
    assert api.get_catalog().scan_stats["removed"] == 1
    assert not api.catalog_search("small", "midi_file")["results"]
    assert api.catalog_search("new song", "midi_file")["results"]
    assert api.catalog_search("other name", "au_component")["results"]

    # Version switches and stale timestamps both trigger the same incremental path.
    then = time.time() + catalog.REFRESH_INTERVAL + 1
    monkeypatch.setattr(catalog.time, "time", lambda: then)
    (midi / "Third.mid").write_bytes(b"midi")
    assert api.catalog_search("third", "midi_file")["results"]


def test_unavailable_root_and_symlink_are_not_deleted_or_followed(tmp_path, monkeypatch):
    source = tmp_path / "scope"
    root = source / "allowed"
    root.mkdir(parents=True)
    (root / "Retained.mid").write_bytes(b"one")
    monkeypatch.setattr(scan, "DEFAULT_ROOTS", (_root("user_midi_library", root),))
    index = str(tmp_path / "test.sqlite")
    first = catalog.build_catalog(index_path=index)
    assert first.search("retained", "midi_file")[0]["status"]["found"]
    source.rename(tmp_path / "moved")

    unmounted = catalog.build_catalog(index_path=index)
    status = unmounted.search("retained", "midi_file")[0]["status"]
    assert not status["found"] and not status["source_available"]
    assert unmounted.scan_stats["removed"] == 0

    other = tmp_path / "other" / "allowed"
    other.mkdir(parents=True)
    (other / "Outside.mid").write_bytes(b"two")
    source.symlink_to(other.parent, target_is_directory=True)
    blocked = catalog.build_catalog(index_path=index)
    assert blocked.search("outside", "midi_file") == []
    assert not blocked.search("retained", "midi_file")[0]["status"]["source_available"]
    source.unlink()
    (tmp_path / "moved").rename(source)
    (root / "Retained.mid").unlink()
    final = catalog.build_catalog(index_path=index)
    assert not final.search("retained", "midi_file")
    assert final.scan_stats["removed"] == 1


def test_nonblocking_remote_factory_and_pending_inventory(monkeypatch):
    installed = {"version": "12.2", "build": "A"}
    monkeypatch.setattr(plugins, "logic_version", lambda: installed.copy())
    monkeypatch.setattr(api, "_CATALOG", None)
    monkeypatch.setattr(api, "_REFRESH_THREAD", None)
    monkeypatch.setattr(api, "_REFRESH_FAILED_AT", float("-inf"))
    blocked = threading.Event()
    entered = threading.Event()

    def slow_refresh():
        entered.set()
        blocked.wait(2)

    monkeypatch.setattr(api, "_refresh_worker", slow_refresh)
    try:
        start = api.catalog_search("tape delay", "stock", nonblocking=True)
        assert entered.wait(1)
        assert start["results"]
        assert start["sync"]["state"] == "indexing"
        assert api.catalog_search("flute", "apple_loop", nonblocking=True)["sync"]["stale"]
        installed["version"] = "99.0"
        unknown = api.catalog_search("tape delay", "stock", nonblocking=True)
        assert unknown["results"] == []
        assert unknown["sync"]["factory"]["status"] == "unsupported_version"
        assert api.catalog_status(nonblocking=True)["state"] == "indexing"
        assert api.catalog_get("stock:audio_fx:tape-delay", nonblocking=True)["error"]
    finally:
        blocked.set()
        api._REFRESH_THREAD.join(2)
