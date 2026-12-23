"""Profile status with synthetic identities, no app, terminal or service."""

import shutil
import subprocess
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[1] / "integrations/desktop"


def test_shared_sidebar_refreshes_without_replacing_rows():
    shell = (DESKTOP / "FamilyShell.swift").read_text()
    sidebar = (DESKTOP / "FamilySidebar.swift").read_text()
    assert "processes: kirosWorkspace?.profileProcesses ?? [:]" in shell
    assert "row.updateProcesses(processes[member.id] ?? [])" in sidebar
    assert "card.updateProcesses(processes[member.id] ?? [])" in sidebar
    assert "header.setAccessibilityValue(description)" in sidebar
    assert 'workspaceText("Arbeit unbestätigt", "Work unverified")' in sidebar
    assert "process.stringValue +" in sidebar
    assert "work.stringValue" in sidebar


@pytest.mark.skipif(not shutil.which("swift"), reason="Swift interpreter required")
def test_profile_process_evidence_and_scoping():
    source = (DESKTOP / "KirOSWorkspace.swift").read_text()
    states = source[
        source.index("enum KirOSProfileProcess:") : source.index(
            "@MainActor\nfinal class KirOSWorkspaceDrain"
        )
    ]
    projection = source[
        source.index("    var profileProcesses:") : source.index("    var selectedTerminal:")
    ]
    # Only the read-only identity fields are available to the real projection.
    script = (
        """
import Foundation
var german = false
func workspaceText(_ de: String, _ en: String) -> String { german ? de : en }
struct Member { let id: UUID }
struct Pane { let id: UUID; let memberID: UUID }
struct Layout { let panes: [Pane] }
struct Team { let id: UUID; let layout: Layout }
struct Identity { let pid: Int32; let bridgeSessionID: String? }
struct Terminal { let processID: Int32?; let bridgeSessionID: String?; var processConfirmed = true }
struct Lifetime { let closed: Bool?; let identity: Identity? }
struct Session {
    let member: Member
    let teamID: UUID
    var terminal: Terminal
    let lifetime: Lifetime
    var closing = false
    var window: Bool? = nil
}
"""
        + states
        + """
struct Workspace {
    var selectedTeam: Team?
    var sessions: [UUID: Session]
"""
        + projection
        + """
}
typealias State = KirOSProfileProcess
func state(_ recorded: Int32?, _ live: Int32?, match: Bool = true,
           closing: Bool = false, closed: Bool? = nil) -> State {
    State.observed(closed: closed, closing: closing, startedPID: recorded, currentPID: live,
                   sameSession: match, detached: false)
}
precondition(state(nil, nil) == .starting)
precondition(state(nil, 33) == .unverified)
precondition(state(33, nil) == .unverified)
precondition(state(33, 34) == .unverified)
precondition(state(33, 33, match: false) == .unverified)
precondition(state(33, 33, closing: true) == .closing)
precondition(state(33, 33, closed: false) == .unverified)
precondition(state(33, 33, closed: true) == .ended)
let a = Member(id: UUID()), b = Member(id: UUID())
let first = Pane(id: UUID(), memberID: a.id), second = Pane(id: UUID(), memberID: a.id)
let other = Pane(id: UUID(), memberID: b.id)
let team = Team(id: UUID(), layout: Layout(panes: [first, second, other]))
let live = Session(member: a, teamID: team.id,
                   terminal: Terminal(processID: 33, bridgeSessionID: "test"),
                   lifetime: Lifetime(closed: nil,
                                      identity: Identity(pid: 33, bridgeSessionID: "test")))
var workspace = Workspace(selectedTeam: team, sessions: [:])
precondition(workspace.profileProcesses[a.id] == [.saved, .saved])
workspace.sessions[first.id] = live
workspace.sessions[other.id] = live
precondition(workspace.profileProcesses[b.id] == [.saved])
precondition(workspace.profileProcesses[a.id] == [.running, .saved])
workspace.sessions[first.id]?.terminal.processConfirmed = false
precondition(workspace.profileProcesses[a.id] == [.unverified, .saved])
workspace.sessions[first.id] = live
workspace.sessions[second.id] = live
workspace.sessions[second.id]?.window = true
precondition(workspace.profileProcesses[a.id] == [.running, .detached])
workspace.selectedTeam = Team(id: UUID(), layout: team.layout)
precondition(workspace.profileProcesses[a.id] == [.saved, .saved])
workspace.selectedTeam = nil
precondition(workspace.profileProcesses.isEmpty)
precondition(State.summary([]) == "No local session")
precondition(State.summary([.running, .running]) == "Sessions · 2 running")
precondition(State.summary([.ended, .running]) == "Sessions · 1 running · 1 ended")
german = true
precondition(State.summary([.saved]) == "Gespeichert · kein eigener Prozess")
precondition(State.summary([.running]) == "Prozess läuft")
precondition(State.summary([.unverified]) == "Prozess ungeklärt")
"""
    )
    subprocess.run(["swift", "-"], input=script, text=True, check=True, timeout=60)
