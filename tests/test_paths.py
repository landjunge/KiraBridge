import json
from pathlib import Path

from kirabridge import paths


def test_legacy_fallback_when_no_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("KIRABRIDGE_FAMILY_HOME", str(tmp_path / "fam"))
    home = Path.home()
    assert not paths.layout_active()
    assert paths.config_file() == home / ".config/kirabridge/config.toml"
    assert paths.data_dir() == home / ".local/share/kirabridge"
    assert paths.state_dir() == home / ".local/state/kirabridge"
    assert paths.credentials_file() == home / ".config/kirabridge/credentials.json"
    assert not (tmp_path / "fam").exists()


def test_prepared_manifest_keeps_legacy_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("KIRABRIDGE_FAMILY_HOME", str(tmp_path / "fam"))
    out = paths.write_manifests("1.0")
    assert out["layout_state"] == "prepared"
    assert not paths.layout_active()
    assert paths.config_dir() == Path.home() / ".config/kirabridge"
    paths.write_manifests("1.1")
    tool = json.loads((tmp_path / "fam/KiraBridge/tool.json").read_text())
    assert tool["version"] == "1.1"
    family = json.loads((tmp_path / "fam/family.json").read_text())
    assert family["tools"]["kirabridge"]["dir"] == "KiraBridge"
    assert not (tmp_path / "fam/KiraBridge/config").exists()


def test_active_layout_resolves_new_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("KIRABRIDGE_FAMILY_HOME", str(tmp_path / "fam"))
    paths.write_manifests("1.0")
    tool_json = tmp_path / "fam/KiraBridge/tool.json"
    tool = json.loads(tool_json.read_text())
    tool["layout_state"] = "active"
    tool_json.write_text(json.dumps(tool))
    root = tmp_path / "fam/KiraBridge"
    assert paths.layout_active()
    assert paths.config_file() == root / "config/config.toml"
    assert paths.data_dir() == root / "data"
    assert paths.relay_log_file() == root / "state/logs/kirabridge-remote-relay.log"
    assert paths.write_manifests("2")["layout_state"] == "active"


def test_macos_family_app_paths_keep_documents_and_internal_data_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(paths.sys, "platform", "darwin")
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)

    assert paths.application_work_dir("KirOS") == tmp_path / "Documents/KiraBridge Family/KirOS"
    assert (
        paths.application_data_dir("KirOS")
        == tmp_path / "Library/Application Support/KiraBridge Family/KirOS"
    )
    assert list(tmp_path.iterdir()) == []


def test_family_work_files_are_separate_for_each_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "Data"))
    monkeypatch.setitem(__import__("sys").modules, "winreg", None)
    (tmp_path / "user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="$HOME/Dokumente"\n')
    for platform, docs, internal in (
        ("win32", "Documents", "Local"),
        ("linux", "Dokumente", "Data"),
        ("darwin", "Documents", "Library/Application Support"),
    ):
        monkeypatch.setattr(paths.sys, "platform", platform)
        for app in (
            "KirOS",
            "KiraBridge",
            "4AllPass",
            "ThreadDesk",
            "Agent Authority",
            "TollGate",
            "BlockDesign",
            "KirasShowbox",
        ):
            assert paths.application_work_dir(app) == tmp_path / docs / paths.FAMILY_DIR / app
            assert paths.application_data_dir(app) == tmp_path / internal / paths.FAMILY_DIR / app
        assert paths.work_dir() == paths.application_work_dir("KiraBridge")


def test_family_rejects_non_component_names():
    import pytest

    for app in ("", ".", "..", "../test", "C:\\test", "/tmp"):
        for resolver in (paths.application_work_dir, paths.application_data_dir):
            with pytest.raises(ValueError):
                resolver(app)


def test_fresh_home_keeps_its_profile_through_manifest_update(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)
    monkeypatch.setattr(paths.sys, "platform", "darwin")
    assert paths.config_dir() == paths.tool_root() / "config"
    assert paths.log_dir() == paths.tool_root() / "state/logs"
    work = paths.work_dir() / "piece.md"
    work.parent.mkdir(parents=True)
    work.write_text("unchanged")
    paths.write_manifests("1")
    paths.write_manifests("2")
    assert paths.layout_active()
    assert paths.config_dir() == paths.tool_root() / "config"
    assert work.read_text() == "unchanged"


def test_existing_profile_is_not_split(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)
    (tmp_path / ".local/state/kirabridge").mkdir(parents=True)
    assert paths.config_dir() == tmp_path / ".config/kirabridge"
    assert paths.write_manifests("1")["layout_state"] == "prepared"
