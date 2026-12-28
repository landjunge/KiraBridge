"""Both authenticated Dock controls must route through the verified standalone broker."""

from pathlib import Path


def test_tauri_threaddesk_dock_has_no_embedded_route():
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    host = (desktop / "tauri/FamilyTauriProductShell.swift").read_text()
    route = host.split("func switchDock(", 1)[1].split("private func presentTollGate", 1)[0]
    assert "familyDockAdmission(" in route and "probeAuthenticatedProductConsole(" in route
    assert 'target == "threaddesk"' not in route
    assert "dockSwitch.perform(target," in route
    assert "threadDeskSidebarControl" not in host and "threadDeskOpening" not in host
    assert (
        'port.paths[request.target] != "/Applications/ThreadDesk.app"'
        in (desktop / "FamilyWindowNative.swift").read_text()
    )
    for path in (desktop / "tauri/build.rs", root / "scripts/build_desktop_app.py"):
        sources = path.read_text()
        assert "ThreadDeskFamilyView.swift" not in sources
        assert "FamilyTauriThreadDeskWorkspace.swift" not in sources
