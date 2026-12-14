"""Private temporary files and synthetic Codex RPC. No daemon, PTY or application."""

import copy
import json
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import pytest

from kirabridge import kiros_original as reader
from kirabridge.platform_adapters.codex_host import CodexHost

TEAM, THREAD, SESSION, OTHER = (str(UUID(int=n)) for n in range(1, 5))
UNKNOWN = {"state": "unknown"}


class FakeHost(CodexHost):
    def __init__(self, directory):
        self.calls = []
        self.generation = "first"
        self.root = dict(
            id=THREAD,
            sessionId=SESSION,
            source="cli",
            cwd=str(directory),
            parentThreadId=None,
            attachedToThreadId=None,
            status={"type": "active"},
        )
        self.turn = dict(
            id="turn",
            status="inProgress",
            items=[
                dict(type="userMessage", content=[dict(type="text", text="PRIVATE")]),
                dict(type="reasoning", text="PRIVATE"),
                dict(type="commandExecution", text="PRIVATE"),
                dict(type="agentMessage", phase="analysis", text="PRIVATE"),
                dict(type="agentMessage", phase="commentary", visibility="private", text="PRIVATE"),
                dict(type="agentMessage", phase="commentary", isPrivate=True, text="PRIVATE"),
                dict(type="agentMessage", phase="commentary", recipient="tool", text="PRIVATE"),
                dict(type="agentMessage", phase="commentary", role="user", text="PRIVATE"),
                dict(type="agentMessage", phase="commentary", text="Public\nprogress"),
            ],
        )
        self.after_list = lambda: None

    @asynccontextmanager
    async def connection(self, binding):
        yield self, self.generation

    async def call(self, method, params):
        self.calls.append(method)
        if method == "thread/read":
            assert params == {"threadId": THREAD, "includeTurns": False}
            return {"thread": copy.deepcopy(self.root)}
        assert method == "thread/turns/list"
        assert params == dict(threadId=THREAD, itemsView="full", sortDirection="desc", limit=1)
        page = {"data": [copy.deepcopy(self.turn)]}
        self.after_list()
        return page


def save(path, data):
    path.write_text(json.dumps(data))
    path.chmod(0o600)


@pytest.fixture
def host(tmp_path, monkeypatch):
    folder = tmp_path.resolve()
    folder.chmod(0o700)
    monkeypatch.setattr(reader.paths, "config_dir", lambda: folder)
    host = FakeHost(folder)
    host.grant = folder / f"kiros-original-{TEAM}.json"
    host.workspace = folder / "kiros-workspace.json"
    save(
        host.workspace,
        dict(
            version=1,
            workspace=dict(
                selectedTeamID=TEAM.upper(),
                teams=[dict(id=TEAM, members=[], layout=dict(mode="grid", panes=[]))],
            ),
        ),
    )
    save(
        host.grant,
        dict(
            team_id=TEAM,
            cwd=str(folder),
            binding=dict(
                thread_id=THREAD,
                session_id=SESSION,
                source="cli",
                codex_home=str(folder),
                host_executable=str(folder / "not-executed"),
            ),
        ),
    )
    return host


async def choose(host):
    offered = await reader.original_frame(TEAM, host=host)
    assert offered["thread"] == THREAD and offered["session"] == SESSION
    assert offered["state"] == "candidate" and not offered["lines"] and not host.calls
    host.calls.clear()
    return offered["selection"]


async def test_explicit_read_replaces_frame_and_never_exposes_user_or_tool_items(host):
    files = {p: p.read_bytes() for p in host.workspace.parent.iterdir()}
    key = await choose(host)
    first = await reader.original_frame(TEAM, key, host=host)
    assert first["lines"] == [dict(phase="commentary", text="Public\nprogress")]
    host.root["status"]["type"] = "idle"
    host.turn.update(status="completed")
    host.turn["items"].append(dict(type="agentMessage", phase="final_answer", text="Answer"))
    last = await reader.original_frame(TEAM, key, host=host)
    assert last == await reader.original_frame(TEAM, key, host=host)
    assert last["lines"] == first["lines"] + [dict(phase="final_answer", text="Answer")]
    assert "PRIVATE" not in json.dumps(last)
    assert host.calls == ["thread/read", "thread/turns/list", "thread/read"] * 3
    assert files == {p: p.read_bytes() for p in host.workspace.parent.iterdir()}


@pytest.mark.parametrize(
    "change",
    [
        "grant",
        "workspace",
        "generation",
        "thread",
        "session",
        "source",
        "child",
        "attached",
        "cwd",
        "unloaded",
        "state",
        "timeout",
    ],
)
@pytest.mark.parametrize("during", [False, True])
async def test_change_never_discloses_frame(host, change, during):
    key = await choose(host)

    def mutate():
        if change == "grant":
            grant = json.loads(host.grant.read_text())
            grant["binding"]["session_id"] = OTHER
            save(host.grant, grant)
        elif change == "workspace":
            saved = json.loads(host.workspace.read_text())
            saved["workspace"]["selectedTeamID"] = OTHER
            save(host.workspace, saved)
        elif change == "generation":
            host.generation = "next"
        elif change == "timeout":
            raise TimeoutError("PRIVATE")
        else:
            host.root.update(
                {
                    "thread": {"id": OTHER},
                    "session": {"sessionId": OTHER},
                    "source": {"source": "vscode"},
                    "child": {"parentThreadId": OTHER},
                    "attached": {"attachedToThreadId": OTHER},
                    "cwd": {"cwd": str(host.workspace.parent.parent)},
                    "unloaded": {"status": {"type": "notLoaded"}},
                    "state": {"status": {"type": "idle"}},
                }[change]
            )

    if during:
        host.after_list = mutate
    elif change == "timeout":

        @asynccontextmanager
        async def fail(binding):
            raise TimeoutError("PRIVATE")
            yield

        host.connection = fail
    else:
        mutate()
    assert await reader.original_frame(TEAM, key, host=host) == UNKNOWN
    if not during and change != "state":
        assert "thread/turns/list" not in host.calls


@pytest.mark.parametrize(
    "case", ["missing", "symlink", "permissions", "team", "bad-key", "no-generation"]
)
async def test_no_inferred_binding(host, case):
    if case == "missing":
        host.grant.unlink()
    if case == "symlink":
        real = host.grant.rename(host.grant.with_suffix(".other"))
        host.grant.symlink_to(real)
    if case == "permissions":
        host.grant.chmod(0o644)
    if case == "team":
        save(host.grant, dict(json.loads(host.grant.read_text()), team_id=OTHER))
    if case == "no-generation":
        host.generation = None
    assert (
        await reader.original_frame(TEAM, "wrong" if case == "bad-key" else None, host=host)
        == UNKNOWN
    )
    assert not host.calls


@pytest.mark.parametrize("case", ["status", "turn", "controls", "limit", "no-public"])
async def test_projection_limits(host, case):
    key = await choose(host)
    if case == "status":
        host.turn["status"] = "completed"
    if case == "turn":
        host.turn["id"] = ""
    if case == "controls":
        host.turn["items"][-1]["text"] = "unsafe\x1b"
    if case == "limit":
        host.turn["items"] = [dict(type="agentMessage", phase="commentary", text="x" * 3000)] * 20
    if case == "no-public":
        host.turn["items"].pop()
    frame = await reader.original_frame(TEAM, key, host=host)
    if case == "limit":
        assert len(frame["lines"]) == 12 and len(frame["lines"][0]["text"]) == 2048
    elif case == "no-public":
        assert frame["state"] == "active" and frame["lines"] == []
    else:
        assert frame == UNKNOWN


def test_native_grid_uses_a_transient_non_terminal_cell():
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"
    source = (desktop / "KirOSWorkspace.swift").read_text()
    view = source[
        source.index("private final class KirOSOriginal") : source.index(
            "private var displayedPanes"
        )
    ]
    for required in (
        "host.show(scroll)",
        "text?.isEditable = false",
        "text?.isSelectable = false",
        "original === cell",
        "frame.selection == selected.selection",
        "frame.thread == selected.thread",
        "frame.session == selected.session",
        "store.load()",
        "host.show(nil)",
    ):
        assert required in view
    assert view.count("stillSelected(cell)") >= 3
    for forbidden in (
        "focusSelection(",
        "makeFirstResponder(",
        "startPane(",
        "selectPane(",
        "makeTerminal(",
        "commit(",
        "sessions[",
        "UserDefaults",
        "pasteboard",
    ):
        assert forbidden not in view
    assert "original?.host.frame = cell(panes.count)" in source
    assert "host.show(session.terminal.view)" in source
    for file in ("main.swift", "tauri/KirOSTauriWorkspaceAdapter.swift"):
        assert ".readOriginal =" in (desktop / file).read_text()


def vscode_message(index):
    return {
        "completedAtMs": 1700000000100 + index,
        "delivery": None,
        "id": f"synthetic-{index}",
        "memoryCitation": None,
        "moderation": None,
        "phase": "commentary",
        "questions": None,
        "startedAtMs": 1700000000000 + index,
        "text": f"Public step {index}",
        "type": "agentMessage",
    }


@pytest.mark.parametrize("version", ["0.169.0", "0.177.4"])
async def test_real_host_reader_over_synthetic_protocol_only(host, version):
    from types import SimpleNamespace

    from test_native_codex_delivery import ROOT, Protocol

    grant = json.loads(host.grant.read_text())
    grant["binding"].update(
        thread_id=ROOT, session_id=ROOT, source="vscode", protocol_version=version
    )
    save(host.grant, grant)
    protocol = Protocol(reader.NativeCodexBinding.model_validate(grant["binding"]))
    expected = [dict(phase="commentary", text="Public\nprogress")]
    if version == "0.177.4":
        horizontal_workspace(host)
        host.turn["items"] = [vscode_message(1), vscode_message(2)]
        expected = [dict(phase="commentary", text=f"Public step {i}") for i in (1, 2)]
    protocol.reply_turns = [host.turn]
    transport = CodexHost(
        socket_factory=lambda _: (SimpleNamespace(close=lambda: None), protocol.generation),
        connector=protocol.connector,
    )
    offer = await reader.original_frame(TEAM, host=transport)
    assert offer["lines"] == []
    frame = await reader.original_frame(TEAM, offer["selection"], host=transport)
    assert frame["lines"] == expected
    verify = ["initialize", "initialized", "thread/read"]
    assert [r["method"] for r in protocol.calls] == verify[:2] + verify + [
        "thread/turns/list"
    ] + verify


def horizontal_workspace(host):
    grant = json.loads(host.grant.read_text())
    config = host.workspace.parent / "config.toml"
    config.write_text(
        "[visible_handoffs.native_codex]\n"
        + "".join(f"{field} = {json.dumps(value)}\n" for field, value in grant["binding"].items())
    )
    config.chmod(0o600)
    host.grant.unlink()
    saved = json.loads(host.workspace.read_text())
    layout = saved["workspace"]["teams"][0]["layout"]
    layout.update(
        mode="horizontal",
        panes=[dict(id=str(UUID(int=i)), memberID=str(UUID(int=i + 10))) for i in range(10, 16)],
    )
    layout["selectedPaneID"] = layout["panes"][2]["id"]
    save(host.workspace, saved)
    return config


async def test_horizontal_six_slots_without_view_file_or_recipient(host):
    config = horizontal_workspace(host)
    files = {path: path.read_bytes() for path in (config, host.workspace)}
    key = await choose(host)
    assert not host.calls
    frame = await reader.original_frame(TEAM, key, host=host)
    assert frame["lines"] == [dict(phase="commentary", text="Public\nprogress")]
    host.root["cwd"] = str(config.parent.parent)
    host.calls.clear()
    assert await reader.original_frame(TEAM, key, frame["directory"], host=host) == UNKNOWN
    assert host.calls == ["thread/read"]
    assert files == {path: path.read_bytes() for path in config.parent.iterdir()}


@pytest.mark.parametrize(
    "change", ["candidate", "mode", "generation", "invalid-pin", "missing", "during"]
)
async def test_no_fallback_to_a_different_original(host, change):
    config = horizontal_workspace(host)
    key = await choose(host)

    def replace():
        config.write_text(config.read_text().replace(THREAD, OTHER))

    if change == "during":
        host.after_list = replace
    elif change == "candidate":
        replace()
    elif change == "generation":
        host.generation = "different"
    elif change == "invalid-pin":
        host.grant.symlink_to(config.with_name("absent"))
    elif change == "missing":
        config.unlink()
    else:
        saved = json.loads(host.workspace.read_text())
        saved["workspace"]["teams"][0]["layout"]["mode"] = "grid"
        save(host.workspace, saved)
    assert await reader.original_frame(TEAM, key, host=host) == UNKNOWN
    if change != "during":
        assert not host.calls


def test_horizontal_geometry_uses_real_split_with_six_occupied_slots(tmp_path):
    """Interpret just the Foundation layout code against six stand-in views."""
    import shutil
    import subprocess
    import sys

    if sys.platform != "darwin" or not shutil.which("swift"):
        pytest.skip("macOS Swift interpreter required")
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"
    source = (desktop / "KirOSWorkspace.swift").read_text()
    model = (desktop / "KirOSWorkspaceModel.swift").read_text()
    script = (
        "import CoreGraphics\n"
        + model[: model.index("struct KirOSWorkspace:")]
        + source[
            source.index("private extension KirOSPaneFrame") : source.index(
                "private final class KirOSCanvas"
            )
        ]
        + """
final class Box {
    var frame = NSRect.zero
    var bounds = NSRect(x:0,y:0,width:1050,height:640)
    var cell: Box? { nil }
    func cellSize(forBounds rect:NSRect) -> NSSize { rect.size }
}
struct Extra { let host = Box() }
final class Fixture {
    let canvas = Box()
    let canvasMessage:Box? = nil
    var original:Extra?
    var readOriginal:Bool? = true
    let maximized:[UUID:UUID] = [:]
    var selectedTeam:KirOSTeam?
    var dragPreview:KirOSLayout?
    var displayedPanes:[KirOSPane] { selectedTeam!.layout.panes }
    var hosts:[UUID:Box] = [:]
    var splitHandles:[Box] = []
"""
        + source[
            source.index("    private var originalTeamID:") : source.index(
                "    private func discardOriginal()"
            )
        ]
        + source[
            source.index("    private func placePanes()") : source.index(
                "    private func dragDivider("
            )
        ]
        + """
    func check(_ width: CGFloat, _ height: CGFloat) {
        canvas.bounds = NSRect(x:0,y:0,width:width,height:height)
        let panes = (1...6).map { KirOSPane(memberID: UUID(),horizontalWeight: Double($0)) }
        let layout = KirOSLayout(mode:.horizontal,panes:panes,selectedPaneID:panes[2].id)
        let team = KirOSTeam(name:"fixture",layout:layout)
        selectedTeam = team
        assert(originalTeamID == team.id)
        let terminals = panes.map { _ in Box() }
        hosts = Dictionary(uniqueKeysWithValues: zip(panes.map { $0.id },terminals))
        splitHandles = (1...5).map { _ in Box() }
        let all = terminals + splitHandles
        placePanes()
        let previous = all.map { $0.frame }
        original = Extra()
        placePanes()
        let extra = original!.host.frame
        assert(extra.width == width && extra.height > 0 && abs(extra.maxY-height) < 0.001)
        for (box, old) in zip(all, previous) {
            assert(box.frame.minX == old.minX && box.frame.width == old.width)
            assert(box.frame.height > 0 && box.frame.maxY < extra.minY)
        }
        for (pane, view) in zip(panes, terminals) { assert(hosts[pane.id] === view) }
        assert(selectedTeam == team)
        original = nil
        placePanes()
        assert(all.map { $0.frame } == previous)
    }
}
let fixture = Fixture()
fixture.check(1050, 640)
fixture.check(670, 380)
fixture.check(1800, 1060)
"""
    )
    result = subprocess.run(
        ["swift", "-"], input=script, cwd=tmp_path, text=True, capture_output=True, timeout=90
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "change",
    [
        {"delivery": "private"},
        {"moderation": {}},
        {"memoryCitation": {"text": "SECRET"}},
        {"questions": []},
        {"questions": False},
        {"unknown": None},
        {"visibility": "private"},
        {"role": "user"},
        {"recipient": "tool"},
        {"type": "commandExecution"},
        {"phase": "analysis"},
        {"startedAtMs": True},
        {"completedAtMs": "SECRET"},
        {"startedAtMs": -1},
    ],
)
def test_vscode_metadata_never_releases_hidden_content(change):
    hidden = {**vscode_message(1), "text": "SECRET", **change}
    public = {**vscode_message(2), "phase": "final_answer"}
    page = {"data": [dict(id="turn", status="completed", items=[hidden, public])]}
    assert reader._public_lines(page, "idle") == [
        {"phase": "final_answer", "text": "Public step 2"}
    ]


async def test_long_turn_uses_bounded_view_transport_only(host, monkeypatch):
    from kirabridge.platform_adapters.codex_host import MAX_RESPONSE

    observed = {}

    def capture(uri, **options):
        observed.update(options)
        return uri

    monkeypatch.setattr("websockets.asyncio.client.connect", capture)
    assert reader._view_connector("ws://localhost/", max_size=MAX_RESPONSE) == "ws://localhost/"
    assert MAX_RESPONSE == 1024 * 1024
    assert observed == {"max_size": 8 * MAX_RESPONSE, "max_queue": 1}
    host.turn["items"].insert(0, {"type": "commandExecution", "text": "x" * (MAX_RESPONSE + 1)})
    offer = await reader.original_frame(TEAM, host=host)
    frame = await reader.original_frame(TEAM, offer["selection"], host=host)
    assert frame["lines"] == [{"phase": "commentary", "text": "Public\nprogress"}]
