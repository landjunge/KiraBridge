"""Verify the Family window store and the real AppKit window adapter in isolation."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS AppKit")
def test_family_window_magnet_propagates_outer_frames(tmp_path):
    root = Path(__file__).resolve().parents[1]
    fixture = tmp_path / "main.swift"
    fixture.write_text(
        """
import AppKit
import Darwin

NSApplication.shared.setActivationPolicy(.prohibited)
let directory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let store = FamilyMagnetStore(directory: directory)
let ownership = directory.appendingPathComponent("shared")
let owner = try FamilyWindowMagnet.claimKirOS(directory: ownership)!
let competing = try FamilyWindowMagnet.claimKirOS(directory: ownership)
precondition(competing == nil)
close(owner)
let nextOwner = try FamilyWindowMagnet.claimKirOS(directory: ownership)!
close(nextOwner)
let workArea = NSRect(x: -100, y: 25, width: 1728, height: 1117)
let preferred = FamilyWindowMagnet.centeredFrame(size: NSSize(width: 1440, height: 780),
                                                 in: workArea)
precondition(FamilyWindowMagnet.installedURL("agent-authority")?.path ==
             "/Applications/Agent Authority.app")
precondition(FamilyWindowMagnet.installedURL("../Archive") == nil)
for id in FamilyWindowMagnet.bundleIDs.keys {
    precondition(FamilyWindowMagnet.installedURL(id)?.deletingLastPathComponent().path ==
                 "/Applications")
}
let activeBundle = URL(fileURLWithPath: "/release/active/native/KirOS.app")
let olderBundle = URL(fileURLWithPath: "/release/older/native/KirOS.app")
let activeTarget = FamilyWindowMagnet.launchTarget(
    preferredBundle: activeBundle, runningBundles: [olderBundle], installedBundle: olderBundle)
precondition(activeTarget.bundle == olderBundle && !activeTarget.createsNewInstance)
let ambiguous = FamilyWindowMagnet.launchTarget(
    preferredBundle: activeBundle, runningBundles: [olderBundle, activeBundle],
    installedBundle: activeBundle)
precondition(ambiguous.bundle == nil && !ambiguous.createsNewInstance)
let fresh = FamilyWindowMagnet.launchTarget(
    preferredBundle: activeBundle, runningBundles: [], installedBundle: olderBundle)
precondition(fresh.bundle == activeBundle && !fresh.createsNewInstance)
let existingTarget = FamilyWindowMagnet.launchTarget(
    preferredBundle: activeBundle, runningBundles: [activeBundle], installedBundle: olderBundle)
precondition(existingTarget.bundle == activeBundle && !existingTarget.createsNewInstance)
let fallbackTarget = FamilyWindowMagnet.launchTarget(
    preferredBundle: nil, runningBundles: [olderBundle], installedBundle: activeBundle)
precondition(fallbackTarget.bundle == olderBundle && !fallbackTarget.createsNewInstance)
precondition(preferred.size == NSSize(width: 1440, height: 780))
precondition(abs(preferred.midX - workArea.midX) <= 0.5)
precondition(abs(preferred.midY - workArea.midY) <= 0.5)
let initial = FamilyWindowMagnet.centeredFrame(size: NSSize(width: 1200, height: 800),
                                               in: workArea)
let first = NSWindow(contentRect: initial, styleMask: [.titled, .resizable],
                     backing: .buffered, defer: false)
let second = NSWindow(contentRect: initial, styleMask: [.titled, .resizable],
                      backing: .buffered, defer: false)
let firstHost = FamilyWindowMagnet(window: first, store: store, initialFrame: initial,
                                   hasPeers: false, workAreas: { [initial] })
let secondHost = FamilyWindowMagnet(window: second, store: store, initialFrame: initial,
                                    hasPeers: true, workAreas: { [initial] })
precondition(firstHost.state?.enabled == true, "cold join disabled Magnet")
precondition(first.frame == initial, "first frame \\(first.frame) != \\(initial)")
precondition(second.frame == initial, "peer frame \\(second.frame) != \\(initial)")
precondition(first.minSize == FamilyWindowMagnet.minimumFrameSize)
precondition(FamilyWindowMagnet.icon.isTemplate && FamilyWindowMagnet.icon.size.width == 17)

func waitFor(_ condition: () -> Bool) {
    let deadline = Date().addingTimeInterval(3)
    while !condition() && Date() < deadline {
        RunLoop.main.run(until: Date().addingTimeInterval(0.03))
    }
    precondition(condition())
}

let moved = NSRect(x: 100, y: 40, width: 1000, height: 720)
first.setFrame(moved, display: false)
let initialState = try store.read()
precondition(try! store.publish(initial).revision == initialState.revision)
let movedState = try store.publish(first.frame)
precondition(movedState.revision == initialState.revision + 1)
waitFor { second.frame == first.frame }

firstHost.toggle()
waitFor { secondHost.state?.enabled == false }
let independent = NSRect(x: 130, y: 80, width: 950, height: 680)
second.setFrame(independent, display: false)
let pausedState = try store.read()
precondition(try! store.publish(first.frame) == pausedState)
precondition(first.frame != second.frame)
secondHost.toggle()
waitFor { firstHost.state?.enabled == true && first.frame == second.frame }
precondition((try! store.read()).frame?.rect == independent)

let third = NSWindow(contentRect: initial, styleMask: [.titled, .resizable],
                     backing: .buffered, defer: false)
let thirdHost = FamilyWindowMagnet(window: third, store: store, initialFrame: initial,
                                   hasPeers: true, workAreas: { [initial] })
precondition(thirdHost.state?.enabled == true && third.frame == independent)
let restarted = try store.join(at: initial, hasPeers: false)
precondition(restarted.frame?.rect == initial)
waitFor { first.frame == initial && second.frame == initial && third.frame == initial }

let policies: [NSApplication.ActivationPolicy] = [.regular, .accessory, .prohibited]
precondition(policies.filter(FamilyWindowMagnet.ownsDesktop) == [.regular])
precondition([.regular, .regular, .accessory].filter(FamilyWindowMagnet.ownsDesktop).count == 2)
var failure: FamilyWindowMagnet.FocusFailure?
FamilyWindowMagnet.focus("external-app") { if case .failure(let reason) = $0 { failure = reason } }
precondition(failure == .unavailable)
precondition(NSApplication.shared.windows.allSatisfy { !$0.isVisible })
print("AppKit frames, toggle, cold join and change observation passed")
""",
        encoding="utf-8",
    )
    binary = tmp_path / "family-magnet"
    compile_result = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            str(root / "integrations/desktop/FamilyWindowMagnet.swift"),
            str(fixture),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert compile_result.returncode == 0, compile_result.stderr
    result = subprocess.run(
        [str(binary), str(tmp_path / "shared")], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "AppKit frames, toggle, cold join and change observation passed" in result.stdout
