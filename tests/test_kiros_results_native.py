"""Check the shared results-file boundary with synthetic directories."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_kiros_results_recheck_the_selected_regular_file_in_the_team_folder(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS Swift compiler required")
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    source = (desktop / "KirOSResultsView.swift").read_text()
    start = "enum KirOSWorkFolder {"
    end = "/// Right column in the KirOS tab"
    assert source.count(start) == source.count(end) == 1
    native = tmp_path / "KirOSWorkFolder.swift"
    native.write_text(
        "import Foundation\nimport Darwin\n\n" + start + source.split(start, 1)[1].split(end, 1)[0]
    )
    fixture = tmp_path / "main.swift"
    fixture.write_text(r"""
import Foundation

let fm = FileManager.default
let directory = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
let selectedTeam = directory.appendingPathComponent("selected-team")
let anotherTeam = directory.appendingPathComponent("another-team")
for folder in [selectedTeam, anotherTeam] {
    try fm.createDirectory(at: folder, withIntermediateDirectories: false)
}
let old = selectedTeam.appendingPathComponent("older.txt")
let current = selectedTeam.appendingPathComponent("current.txt")
let unrelated = anotherTeam.appendingPathComponent("outside.txt")
for file in [old, current, unrelated, selectedTeam.appendingPathComponent(".hidden")] {
    try Data("fixture".utf8).write(to: file)
}
try fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: 100)], ofItemAtPath: old.path)
try fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: 200)],
                    ofItemAtPath: current.path)
let fileAlias = selectedTeam.appendingPathComponent("aliased-file.txt")
let folderAlias = selectedTeam.appendingPathComponent("aliased-folder")
try fm.createSymbolicLink(at: fileAlias, withDestinationURL: unrelated)
try fm.createSymbolicLink(at: folderAlias, withDestinationURL: anotherTeam)

let listed = KirOSWorkFolder.recent(in: selectedTeam)
precondition(listed.map { $0.url.lastPathComponent } == ["current.txt", "older.txt"])
precondition(KirOSWorkFolder.recent(in: selectedTeam, limit: 1) == [listed[0]])
precondition(KirOSWorkFolder.recent(in: folderAlias).isEmpty)
precondition(!KirOSWorkFolder.isDirectory(folderAlias))
precondition(KirOSWorkFolder.stillAvailable(listed[0], in: selectedTeam))
precondition(!KirOSWorkFolder.stillAvailable(listed[0], in: anotherTeam))

// Holding the original inode outside the result root makes replacement distinct from editing it.
try fm.moveItem(at: current, to: directory.appendingPathComponent("original.txt"))
try Data("replacement".utf8).write(to: current)
precondition(!KirOSWorkFolder.stillAvailable(listed[0], in: selectedTeam))
let new = KirOSWorkFolder.recent(in: selectedTeam)
    .first { $0.url.lastPathComponent == "current.txt" }!
precondition(KirOSWorkFolder.stillAvailable(new, in: selectedTeam))
try fm.removeItem(at: current)
try fm.createSymbolicLink(at: current, withDestinationURL: unrelated)
precondition(!KirOSWorkFolder.stillAvailable(new, in: selectedTeam))
print("exact selected file, team boundary, replacement, hidden and symlink results")
""")
    binary = tmp_path / "test-results"
    build = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            str(desktop / "FamilyConfiguration.swift"),
            str(native),
            str(fixture),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert build.returncode == 0, build.stderr
    result = subprocess.run(
        [str(binary), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert (
        result.stdout
        == "exact selected file, team boundary, replacement, hidden and symlink results\n"
    )
