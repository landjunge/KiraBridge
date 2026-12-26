"""Shared native Showbox policy against the AppKit and Tauri ownership rules."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "integrations/desktop/FamilyShowboxPolicy.swift"


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS Swift")
def test_four_owned_showbox_routes_and_existing_native_preferences(tmp_path):
    main = tmp_path / "main.swift"
    main.write_text(
        """
import Foundation

final class MemoryPreferences: FamilyShowboxPreferences {
    var values: [String: Bool] = [:]
    func object(forKey key: String) -> Any? { values[key] }
    func bool(forKey key: String) -> Bool { values[key] ?? false }
    func set(_ value: Bool, forKey key: String) { values[key] = value }
}

let preferences = MemoryPreferences()
let channels = FamilyShowboxWorkspace.allCases.flatMap { workspace in
    FamilyShowboxSide.allCases.map { FamilyShowboxChannel(workspace: workspace, side: $0) }
}
let origin = FamilyShowboxChannel.panelOrigin
precondition(origin.host == "localhost" && origin.port == 8766)
precondition(!FamilyShowboxChannel.ownsProductionConsole(URL(string: origin.absoluteString + "/")))
let addresses = channels.map { $0.address(origin: origin, language: "de", theme: "dark")! }
precondition(Set(addresses).count == 4)
precondition(Set(channels.map { $0.key(.visible) }).count == 4)
precondition(Set(channels.map { $0.key(.open) }).count == 4)

for (channel, address) in zip(channels, addresses) {
    precondition(address.absoluteString ==
        "http://localhost:8766/showbox-panel?app=" + channel.workspace.rawValue +
        "&seite=" + channel.side.rawValue + "&lang=de&theme=dark")
    precondition(channel.enabled(in: preferences))
    precondition(!channel.isOpen(in: preferences))
    precondition(FamilyShowboxChannel.permitsNavigation(
        to: address, ownedAddress: address, mainFrame: true
    ))
    precondition(!FamilyShowboxChannel.permitsNavigation(
        to: address, ownedAddress: address, mainFrame: false
    ))
    precondition(addresses.filter { $0 != address }.allSatisfy {
        !FamilyShowboxChannel.permitsNavigation(to: $0, ownedAddress: address, mainFrame: true)
    })
}

channels[0].setOpen(true, in: preferences)
channels[3].setOpen(true, in: preferences)
channels[0].setEnabled(false, in: preferences)
precondition(preferences.values == [
    "family.showbox.kirabridge.links.visible": false,
    "family.showbox.kirabridge.links.open": false,
    "family.showbox.kiros.rechts.open": true,
])
precondition(!channels[0].enabled(in: preferences) && !channels[0].isOpen(in: preferences))
precondition(channels[3].enabled(in: preferences) && channels[3].isOpen(in: preferences))
channels[0].setEnabled(true, in: preferences)
precondition(channels[0].enabled(in: preferences) && !channels[0].isOpen(in: preferences))

let oldFixtureOrigin = URL(string: "http://127.0.0.1:41902")!
let oldFixture = channels[0].address(origin: oldFixtureOrigin, language: "en", theme: "light")
precondition(oldFixture?.port == 41902)
let productionConsole = URL(string: "http://127.0.0.1:8766/?shell=native")
precondition(FamilyShowboxChannel.ownsProductionConsole(productionConsole))
for alternate in [
    "http://localhost:8766/", "http://127.0.0.1:41902/", "https://127.0.0.1:8766/",
    "http://test@127.0.0.1:8766/", "http://127.0.0.1:8766/login",
    "tauri://localhost/",
] {
    precondition(!FamilyShowboxChannel.ownsProductionConsole(URL(string: alternate)))
}
precondition(FamilyShowboxChannel.isFamilySource(URL(string: "https://github.com/landjunge/KirOS/pull/59")))
for refused in [
    "http://github.com/landjunge/KirOS", "https://github.com/other/x", "https://u@github.com/landjunge/x",
    "https://github.com.example.org/landjunge/x", "file:///landjunge/x",
] {
    precondition(!FamilyShowboxChannel.isFamilySource(URL(string: refused)))
}
print("four exact URLs, main-frame navigation and isolated native keys passed")
""",
        encoding="utf-8",
    )
    binary = tmp_path / "family-showbox-policy"
    subprocess.run(
        ["xcrun", "swiftc", "-swift-version", "5", str(POLICY), str(main), "-o", str(binary)],
        check=True,
        timeout=30,
    )
    proof = subprocess.run([str(binary)], capture_output=True, text=True, check=True, timeout=5)
    assert proof.stdout.strip() == (
        "four exact URLs, main-frame navigation and isolated native keys passed"
    )
