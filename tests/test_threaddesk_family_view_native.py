"""Check actual ThreadDesk launch selection without opening a GUI or touching user data."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "integrations/desktop"


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS SDK")
def test_threaddesk_uses_exact_installed_app_and_refuses_competing_instances(tmp_path):
    entry = tmp_path / "main.swift"
    entry.write_text(
        """
import Foundation
let installed = URL(fileURLWithPath: "/Applications/ThreadDesk.app", isDirectory: true)
let other = URL(fileURLWithPath: "/tmp/ThreadDesk.app", isDirectory: true)
let target = "threaddesk"
precondition(FamilyWindowMagnet.bundleIDs[target] == "de.netzwerkpunkt.threaddesk.tauri")
for running in [[], [installed]] {
    let url = FamilyWindowMagnet.uniqueTarget(target, preferred: nil, running: running)
    precondition(url == installed)
    let choice = FamilyWindowMagnet.launchTarget(preferredBundle: nil, runningBundles: running,
                                                installedBundle: url)
    precondition(!choice.createsNewInstance && choice.bundle == installed)
}
for competing in [[other], [installed, installed], [installed, other]] {
    precondition(FamilyWindowMagnet.uniqueTarget(target, preferred: nil, running: competing) == nil)
}
precondition(FamilyWindowMagnet.uniqueTarget(target, preferred: other, running: []) == nil)
"""
    )
    binary = tmp_path / "target-check"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            str(DESKTOP / "FamilyWindowMagnet.swift"),
            str(entry),
            "-o",
            str(binary),
        ],
        check=True,
        timeout=160,
    )
    subprocess.run([binary], check=True, timeout=10)


def test_no_embedded_thread_restore_or_connection_needed():
    shell = (DESKTOP / "FamilyShell.swift").read_text()
    main = (DESKTOP / "main.swift").read_text()
    assert "ThreadDeskFamilyView" not in shell + main
    route = shell.split("func showWorkspace(", 1)[1].split("let tabs = FamilyCollectionBar", 1)[0]
    assert "if workspace == .threaddesk" in route and "onOpenStandalone?" in route
    assert "family.collections.threaddesk" not in main + shell
    assert "indicator.openProduct =" in shell and 'navigation.onOpen?("threaddesk")' in shell
    assert (
        "configuration.createsNewApplicationInstance = false"
        in (DESKTOP / "FamilyWindowMagnet.swift").read_text()
    )
    for product in ("kirabridge", "kiros"):
        source = ROOT / f"src/kirabridge/console_assets/hilfe-{product}.json"
        help_text = json.loads(source.read_text())
        entries = [item for section in help_text["gruppen"] for item in section["eintraege"]]
        (opening,) = [item for item in entries if item["name"] == "ThreadDesk öffnen"]
        assert "/Applications/ThreadDesk.app" in opening["hinweis"]
