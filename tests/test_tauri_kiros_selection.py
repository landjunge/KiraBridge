"""Exercise the shared Family layout and existing KirOS store in a private home."""

import hashlib
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_kiros_product_pickers_keep_saved_workspace_and_check_other_writers(tmp_path):
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        pytest.skip("macOS Swift compiler required")
    root = Path(__file__).resolve().parents[1] / "integrations/desktop"
    fixture = tmp_path / "main.swift"
    fixture.write_text("""
import Foundation

let home = URL(fileURLWithPath: CommandLine.arguments[1])
let family = home.appendingPathComponent("Family layout")
let standalone = home.appendingPathComponent(".config/kirabridge/kiros-workspace.json")
let config = family.appendingPathComponent("KiraBridge/config")
let active = config.appendingPathComponent("kiros-workspace.json")
let manifest = config.deletingLastPathComponent().appendingPathComponent("tool.json")
let legacy = KirOSWorkspaceSelection.store(home: home.path, familyHome: family.path)
precondition(legacy.url == standalone)
try FileManager.default.createDirectory(at: config, withIntermediateDirectories: true)
try Data(#"{"layout_state":"active"}"#.utf8).write(to: manifest)
try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: manifest.path)
let store = KirOSWorkspaceSelection.store(home: home.path, familyHome: family.path)
precondition(store.url == active)
precondition(FamilyConfiguration.registrationPath(home: home.path, familyHome: family.path) ==
             config.appendingPathComponent("family-windows.json").path)

var member = KirOSMember(name: "Probe", cli: .codex, model: "server-fixture", role: .coordinator)
member.executionHost = .server
let first = KirOSPane(memberID: member.id, horizontalWeight: 3, verticalWeight: 2)
let second = KirOSPane(memberID: member.id, frame: .init(x: 0.1, y: 0.2, width: 0.3, height: 0.4))
let layout = KirOSLayout(mode: .free, panes: [first, second], selectedPaneID: first.id)
let team = KirOSTeam(name: "Probe", threadID: "test-thread", bridgeTeamID: "test_team",
                     members: [member], layout: layout)
let other = KirOSTeam(name: "Probe")
let baseline = KirOSWorkspace(teams: [team, other], selectedTeamID: other.id)
try store.save(baseline, expected: KirOSWorkspace())
let chosen = try KirOSWorkspaceSelection.team(team.id).save(in: store, expected: baseline)
precondition(chosen.teams == baseline.teams && chosen.selectedTeamID == team.id)
let pane = try KirOSWorkspaceSelection.pane(team: team.id, id: second.id)
    .save(in: store, expected: chosen)
var expected = chosen
expected.teams[0].layout.selectedPaneID = second.id
precondition(pane == expected)
let disk = try store.load()
precondition(disk == expected)
precondition(disk.teams[0].members[0].host == .server)
let before = try Data(contentsOf: active)
let repeated = try KirOSWorkspaceSelection.pane(team: team.id, id: second.id)
    .save(in: store, expected: pane)
let unchanged = try Data(contentsOf: active)
precondition(repeated == expected && unchanged == before)
let file = try JSONSerialization.jsonObject(with: before) as! [String: Any]
precondition(file["version"] as? Int == 1)
let attributes = try FileManager.default.attributesOfItem(atPath: active.path)
precondition((attributes[.posixPermissions] as? NSNumber)?.intValue == 0o600)

var writer = expected
writer.teams[0].name = "Newer AppKit writer"
try store.save(writer, expected: expected)
let writerBytes = try Data(contentsOf: active)
do {
    _ = try KirOSWorkspaceSelection.team(other.id).save(in: store, expected: expected)
    fatalError("A stale selection displaced the concurrent write")
} catch KirOSWorkspaceError.workspaceChanged {}
let newer = try store.load()
let afterStale = try Data(contentsOf: active)
precondition(newer == writer && afterStale == writerBytes)
do {
    _ = try KirOSWorkspaceSelection.pane(team: other.id, id: second.id)
        .save(in: store, expected: writer)
    fatalError("A foreign team acquired a session slot")
} catch KirOSWorkspaceError.missingTeam {}
let noTeam = try KirOSWorkspaceSelection.team(nil).save(in: store, expected: writer)
precondition(noTeam.teams == writer.teams && noTeam.selectedTeamID == nil)
precondition(!FileManager.default.fileExists(atPath: standalone.path))

try FileManager.default.setAttributes([.posixPermissions: 0o622], ofItemAtPath: manifest.path)
precondition(
    KirOSWorkspaceSelection.store(home: home.path, familyHome: family.path).url == standalone
)
try FileManager.default.removeItem(at: manifest)
let elsewhere = home.appendingPathComponent("elsewhere.json")
try Data(#"{"layout_state":"active"}"#.utf8).write(to: elsewhere)
try FileManager.default.createSymbolicLink(at: manifest, withDestinationURL: elsewhere)
precondition(
    KirOSWorkspaceSelection.store(home: home.path, familyHome: family.path).url == standalone
)
""")
    binary = tmp_path / "workspace-selection-check"
    subprocess.run(
        [
            "swiftc",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            str(fixture),
            str(root / "FamilyConfiguration.swift"),
            str(root / "KirOSWorkspaceModel.swift"),
            str(root / "tauri/KirOSWorkspaceSelection.swift"),
            "-o",
            str(binary),
        ],
        check=True,
        timeout=60,
    )
    subprocess.run([str(binary), str(tmp_path / "synthetic-home")], check=True, timeout=10)


def test_kiros_launcher_checks_owned_exact_release_without_preparing_a_session(tmp_path):
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        pytest.skip("macOS Swift compiler required")
    root = Path(__file__).resolve().parents[1] / "integrations/desktop"
    home = tmp_path / "synthetic-home"
    bundle = tmp_path / "isolated-package"
    version, commit = "0.8.0rc84", "b" * 40
    prefix = home / ".local/share/kirabridge/install"
    release = prefix / "releases" / f"{version}-{commit[:12]}"
    executable = release / "source/.venv/bin/kiros"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"pure marker bytes, never invoked")
    executable.chmod(0o700)
    interpreter = executable.with_name("python")
    interpreter.write_bytes(b"pure marker bytes, never invoked")
    interpreter.chmod(0o700)
    for directory in (prefix, release.parent, release):
        directory.chmod(0o700)
    native_path = "native/KiraBridge.app"
    members = (
        "Contents/MacOS/KiraBridge",
        "Contents/MacOS/FamilyPTYChild",
        *(
            f"Contents/Resources/FamilyTerminal/{name}"
            for name in ("index.html", "terminal.js", "terminal.css", "xterm.js", "xterm.css")
        ),
    )
    files = {}
    for member in members:
        path = bundle / member
        path.parent.mkdir(parents=True, exist_ok=True)
        content = member.encode()
        path.write_bytes(content)
        path.chmod(0o755 if member.startswith("Contents/MacOS/") else 0o644)
        files[f"{native_path}/{member}"] = hashlib.sha256(content).hexdigest()
    pin = {
        "commit": commit,
        "version": version,
        "files": files,
        "native_app": {
            "schema": "kirabridge.native-app.v1",
            "path": native_path,
            "source_commit": commit,
            "binary_sha256": files[f"{native_path}/{members[0]}"],
        },
        "kiros": "a" * 40,
        "kiros_launcher_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
    }
    for path, data in (
        (prefix / "current.json", dict(pin, release=str(release))),
        (release / "release.json", pin),
    ):
        path.write_text(json.dumps(data))
        path.chmod(0o600)

    main = tmp_path / "main.swift"
    main.write_text("""
import Foundation

let home = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let bundle = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let authority = FamilyKirOSLaunchAuthority(home: home, bundle: bundle,
                                           version: CommandLine.arguments[3],
                                           commit: CommandLine.arguments[4])
let workspace = KirOSWorkspaceStore(url: home.appendingPathComponent("workspace.json"))
let empty = KirOSWorkspace()
var calls = 0
let noSlot = KirOSTauriLauncherCheck.check(store: workspace, expected: empty) {
    calls += 1
    return true
}
precondition(noSlot.outcome == .noSavedSlot && calls == 0)

let member = KirOSMember(cli: .kiros)
let pane = KirOSPane(memberID: member.id)
let layout = KirOSLayout(mode: .single, panes: [pane], selectedPaneID: pane.id)
let team = KirOSTeam(name: "Locked release fixture", members: [member], layout: layout)
let valid = KirOSWorkspace(teams: [team], selectedTeamID: team.id)
try workspace.save(valid, expected: empty)
let fingerprint = try Data(contentsOf: workspace.url)
let launch = authority.resolve()!
precondition(launch.executable.path == CommandLine.arguments[5])
precondition(launch.interpreter ==
    launch.executable.deletingLastPathComponent().appendingPathComponent("python"))
precondition(launch.launcher == bundle.appendingPathComponent("Contents/MacOS/FamilyPTYChild"))
precondition(launch.document ==
    bundle.appendingPathComponent("Contents/Resources/FamilyTerminal/index.html"))
let verified = KirOSTauriLauncherCheck.check(store: workspace, expected: valid) {
    calls += 1
    return authority.resolve()?.interpreter != nil
}
let unchanged = try Data(contentsOf: workspace.url)
precondition(verified.outcome == .verified && verified.workspace == valid && calls == 1)
precondition(unchanged == fingerprint)
let interpreter = launch.interpreter!
try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: interpreter.path)
let unreadableInterpreter = KirOSTauriLauncherCheck.check(store: workspace, expected: valid) {
    authority.resolve()?.interpreter != nil
}
precondition(unreadableInterpreter.outcome == .releaseUnavailable)
try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: interpreter.path)

let script = bundle.appendingPathComponent("Contents/Resources/FamilyTerminal/terminal.js")
let original = try Data(contentsOf: script)
try Data([0]).write(to: script)
let rejected = KirOSTauriLauncherCheck.check(store: workspace, expected: valid) {
    authority.resolve() != nil
}
precondition(rejected.outcome == .releaseUnavailable)
try original.write(to: script)
let launcher = launch.executable
let originalLauncher = try Data(contentsOf: launcher)
try Data("untrusted new launcher".utf8).write(to: launcher)
precondition(authority.resolve() == nil)
try originalLauncher.write(to: launcher)
let release = URL(fileURLWithPath: CommandLine.arguments[6])
try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: release.path)
precondition(authority.resolve() == nil)
try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: release.path)
precondition(authority.resolve() == launch)

let stale = KirOSTauriLauncherCheck.check(store: workspace, expected: empty) {
    calls += 1
    return true
}
precondition(stale.outcome == .workspaceChanged && stale.workspace == valid && calls == 1)
var competingWriter = valid
competingWriter.selectedTeamID = nil
let race = KirOSTauriLauncherCheck.check(store: workspace, expected: valid) {
    try! workspace.save(competingWriter, expected: valid)
    return authority.resolve()?.interpreter != nil
}
let newest = try workspace.load()
precondition(race.outcome == .workspaceChanged && race.workspace == competingWriter &&
    newest == competingWriter)
precondition(!KirOSTauriLauncherCheck.verifyProductRelease())
""")
    binary = tmp_path / "read-only-launcher-check"
    subprocess.run(
        [
            "swiftc",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            str(main),
            str(root / "KirOSWorkspaceModel.swift"),
            str(root / "FamilyKirOSLaunchAuthority.swift"),
            str(root / "tauri/KirOSOwnedSession.swift"),
            str(root / "tauri/KirOSTauriLauncherCheck.swift"),
            "-o",
            str(binary),
        ],
        check=True,
        timeout=60,
    )
    subprocess.run(
        [
            str(binary),
            str(home),
            str(bundle),
            version,
            commit,
            str(executable),
            str(release / "release.json"),
        ],
        check=True,
        timeout=10,
    )


def test_kiros_owned_session_cleanup_keeps_exact_child_and_lease(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS Swift compiler required")
    repo = Path(__file__).resolve().parents[1]
    desktop = repo / "integrations/desktop"
    pty = desktop / "pty"
    child = tmp_path / "FamilyPTYChild"
    transport = tmp_path / "FamilyOwnedPTY.o"
    target = f"{platform.machine()}-apple-macosx12.0"
    clang = ["xcrun", "clang", "-target", target]
    subprocess.run(
        [*clang, str(pty / "FamilyPTYChild.c"), "-o", str(child)], check=True, timeout=30
    )
    subprocess.run(
        [*clang, "-c", str(pty / "FamilyOwnedPTY.c"), "-o", str(transport)], check=True, timeout=30
    )
    machine = tmp_path / "kiros-owned-session"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-target",
            target,
            "-import-objc-header",
            str(pty / "FamilyOwnedPTY.h"),
            str(desktop / "KirOSWorkspaceModel.swift"),
            str(desktop / "tauri/KirOSOwnedSession.swift"),
            str(repo / "tests/fixtures/kiros_workspace/OwnedSession.swift"),
            str(transport),
            "-o",
            str(machine),
        ],
        check=True,
        timeout=45,
    )
    result = subprocess.run(
        [str(machine), str(child), str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=12,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert "Exact owned PID and lease cleaned once" in result.stdout
