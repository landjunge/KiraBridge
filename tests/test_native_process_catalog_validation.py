"""Native ps format keeps paths with spaces and refuses partial/invalid inventories."""

import asyncio
import json
import os
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

VALID = f"  {os.getuid()}   345   1 ttys004 /bin/zsh\n".encode()
SPACE_PATH = "/Applications/Example Name.app/Contents/MacOS/Example Binary"


def catalog_transport(monkeypatch, output, returncode=0):
    transport = TerminalAppTransport(asyncio.Lock(), desktop=object())
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.sys", SimpleNamespace(platform="darwin")
    )
    transport.native = AsyncMock(
        return_value=[{"window_id": 123, "tty": "/dev/ttys004", "busy": False}]
    )
    child = SimpleNamespace(
        stdout=SimpleNamespace(read=AsyncMock(side_effect=[output, b""])),
        wait=AsyncMock(),
        communicate=AsyncMock(return_value=(b"", b"")),
        returncode=returncode,
    )
    spawn = AsyncMock(return_value=child)
    cleanup = AsyncMock()
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.asyncio.create_subprocess_exec", spawn
    )
    monkeypatch.setattr("kirabridge.platform_adapters.terminal_app.reap_process", cleanup)
    return transport, child, cleanup


@pytest.mark.parametrize(
    "output,returncode",
    [
        (VALID, 1),
        (b"", 0),
        (VALID + b"partial row\n", 0),
        (VALID + b"501 nope 1 ttys005 /bin/zsh\n", 0),
        (VALID + b"501 456 1 ttys005\n", 0),
        (VALID + b"\xff 456 1 ttys005 /bin/zsh\n", 0),
        (VALID + "² 456 1 ttys005 /bin/zsh\n".encode(), 0),
        (VALID + b"-2 -456 1 ?? /bin/sh\n", 0),
        (VALID + b"-2 456 -1 ?? /bin/sh\n", 0),
        (VALID + b"--2 456 1 ?? /bin/sh\n", 0),
        (VALID + "−2 456 1 ?? /bin/sh\n".encode(), 0),
        (VALID + VALID, 0),
    ],
)
async def test_invalid_native_inventory_raises_typed_observation_error(
    monkeypatch, output, returncode
):
    transport, child, cleanup = catalog_transport(monkeypatch, output, returncode)
    with pytest.raises(BridgeError) as error:
        await transport.catalog()
    assert error.value.code == "session_observation_invalid"
    assert error.value.provider_error["phase"] == "native_process_catalog"
    cleanup.assert_awaited_once_with(child, process_group=False)


@pytest.mark.parametrize(
    "windows",
    [[], {"windows": []}, [{"window_id": 123, "busy": False}]],
    ids=["empty-array", "non-array", "missing-tty"],
)
async def test_native_tab_listing_distinguishes_empty_from_invalid(monkeypatch, windows):
    transport, _, _ = catalog_transport(monkeypatch, VALID)
    transport.native.return_value = windows
    if windows == []:
        assert await transport.catalog() == []
        assert transport.last_catalog_incomplete is False
    else:
        with pytest.raises(BridgeError) as error:
            await transport.catalog()
        assert error.value.code == "session_observation_invalid"
        assert error.value.provider_error == {
            "phase": "native_window_catalog",
            "reason": "invalid_rows",
        }


async def test_real_mac_ps_field_layout_retains_spaced_executable_paths(monkeypatch):
    output = (
        b"    0   0    0 ?? kernel_task\n"
        + VALID
        + f" {os.getuid()} 346 345 ttys004 {SPACE_PATH}\n".encode()
        + b"    0 999 1 console /System/Library/CoreServices/loginwindow.app/loginwindow\n"
    )
    transport, child, cleanup = catalog_transport(monkeypatch, output)
    rows = await transport.catalog()
    assert len(rows) == 1 and rows[0]["expected_pid"] == 345
    assert rows[0]["processes"][-1]["image"] == SPACE_PATH
    assert rows[0]["processes"][-1]["name"] == "Example Binary"
    cleanup.assert_awaited_once_with(child, process_group=False)


@pytest.mark.parametrize(
    "native_tag", [{"controlled_shell": True}, {"controlled_shell": "true"}, {}]
)
async def test_native_catalog_preserves_only_the_observed_controlled_shell_flag(
    monkeypatch, native_tag
):
    transport, _, _ = catalog_transport(monkeypatch, VALID)
    transport.native.return_value = [
        {
            "window_id": 123,
            "index": 1,
            "frontmost": True,
            "miniaturized": False,
            "bounds": {"x": 0, "y": 0, "width": 720, "height": 440},
            "script_tab_count": 1,
            "tab_index_in_script_window": 1,
            "tty": "/dev/ttys004",
            "busy": False,
            "selected": True,
            **native_tag,
        }
    ]
    [session] = await transport.catalog()
    assert (session["pane_id"], session["tty"], session["expected_pid"]) == (
        "terminal:123:ttys004",
        "/dev/ttys004",
        345,
    )
    assert session["controlled_shell"] is (native_tag.get("controlled_shell") is True)


@pytest.mark.parametrize("layout", ["stable", "changed", "same-window-tty"])
async def test_shared_tty_exit_is_scoped_to_the_exact_tab(monkeypatch, layout):
    node = shutil.which("node")
    if node is None:
        pytest.skip("JavaScript runtime unavailable")
    output = VALID + f"{os.getuid()} 349 1 ttys005 /bin/zsh\n".encode()
    transport, _, _ = catalog_transport(monkeypatch, output)
    fixture = r"""
const vm = require('node:vm');
let moved = false;
function tab(tty, ended) {
    return {
        tty: () => '/dev/' + tty,
        busy: () => false,
        selected: () => ended,
        titleDisplaysCustomTitle: () => false,
        contents: () => {
            if (ended && cfg.layout === 'changed') moved = true;
            return ended ? '[Process completed]' : '$ ';
        },
    };
}
const ended = tab('ttys004', true);
const sibling = tab('ttys005', false);
const live = tab('ttys004', false);
function win(id, tabs) {
    return {
        id: () => id, index: () => id, tabs, selectedTab: () => tabs()[0],
        bounds: () => ({x: id, y: 0, width: 720, height: 440}),
        frontmost: () => id === 200, miniaturized: () => false,
    };
}
const first = win(100, () => cfg.layout === 'same-window-tty'
    ? [ended, sibling, live] : moved ? [sibling, ended] : [ended, sibling]);
const windows = [first];
if (cfg.layout !== 'same-window-tty') windows.push(win(200, () => [live]));
function Application() { return {running: () => true, windows: () => windows}; }
process.stdout.write(vm.runInNewContext(cfg.source, {Application}));
"""

    async def native(source):
        code = "const cfg = " + json.dumps({"source": source, "layout": layout}) + ";\n"
        completed = await asyncio.to_thread(
            subprocess.run,
            [node, "-e", code + fixture],
            text=True,
            capture_output=True,
            check=True,
            timeout=3,
        )
        return json.loads(completed.stdout)

    transport.native = AsyncMock(side_effect=native)
    rows = await transport.catalog()
    by_pane = {row["pane_id"]: row for row in rows}

    assert by_pane["terminal:100:ttys005"]["expected_pid"] == 349
    if layout == "stable":
        assert set(by_pane) == {"terminal:100:ttys005", "terminal:200:ttys004"}
        assert by_pane["terminal:100:ttys005"]["tab_count"] == 1
        assert not by_pane["terminal:200:ttys004"]["identity_ambiguous"]
        assert transport.last_catalog_incomplete is False
    else:
        assert by_pane["terminal:100:ttys004"]["identity_ambiguous"]
        assert transport.last_catalog_incomplete is True


async def test_grouped_catalog_keeps_live_views_legacy_root_and_foreign_boundaries(monkeypatch):
    output = (
        b"0 344 1 ttys000 /usr/bin/login\n"
        b"501 345 344 ttys000 /bin/zsh\n"
        b"501 346 345 ttys000 /Applications/Name With Spaces.app/Contents/MacOS/codex\n"
        b"502 347 1 ttys000 /foreign/worker\n"
        b"501 400 1 ttys003 /bin/zsh\n"
        b"501 401 1 ttys003 /bin/zsh\n"
    )
    transport, _, _ = catalog_transport(monkeypatch, output)
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.os", SimpleNamespace(getuid=lambda: 501)
    )
    transport.native.return_value = [
        {
            "window_id": window,
            "tty": "/dev/ttys000",
            "busy": window != 102,
            "ended": window == 102,
        }
        for window in (100, 101, 102)
    ] + [{"window_id": 103, "tty": "/dev/ttys003", "busy": False}]

    rows = await transport.catalog()

    assert [row["pane_id"] for row in rows] == ["terminal:100:ttys000", "terminal:101:ttys000"]
    assert all(row["expected_pid"] == 345 and row["legacy_expected_pid"] == 344 for row in rows)
    assert all(row["identity_ambiguous"] for row in rows)
    assert all([p["pid"] for p in row["processes"]] == [345, 346] for row in rows)
    assert transport.last_catalog_incomplete is True
    transport.native.assert_awaited_once()


async def test_signed_system_uids_remain_foreign_and_keep_owned_tty_tree(monkeypatch):
    output = (
        b"-2 700 1 ?? /bin/sh\n"
        b"-2 701 700 ?? /usr/bin/find\n"
        b"-2 702 700 ?? /usr/libexec/locate.code\n"
        b"-2 703 702 ?? /bin/sh\n"
        b"0 344 1 ttys000 /usr/bin/login\n"
        b"501 345 344 ttys000 /bin/zsh\n"
        b"501 346 345 ttys000 /Applications/Example Name.app/Contents/MacOS/codex\n"
        b"-2 704 1 ttys000 /foreign/worker\n"
        b"-501 705 1 ttys000 /foreign/same-uid-magnitude\n"
        b"-2 706 1 ttys003 /bin/zsh\n"
    )
    transport, child, cleanup = catalog_transport(monkeypatch, output)
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.os", SimpleNamespace(getuid=lambda: 501)
    )
    transport.native.return_value = [
        {"window_id": 100, "tty": "/dev/ttys000", "busy": True},
        {"window_id": 103, "tty": "/dev/ttys003", "busy": False},
    ]

    rows = await transport.catalog()

    assert len(rows) == 1
    row = rows[0]
    assert row["pane_id"] == "terminal:100:ttys000"
    assert row["expected_pid"] == 345 and row["legacy_expected_pid"] == 344
    assert row["busy"] is True and row["process_owner_verified"] is True
    assert [process["pid"] for process in row["processes"]] == [345, 346]
    assert row["processes"][1]["ppid"] == 345
    assert row["processes"][1]["image"].endswith("Example Name.app/Contents/MacOS/codex")
    assert transport.last_catalog_incomplete is True
    cleanup.assert_awaited_once_with(child, process_group=False)


QWEN_NODE = "/Users/landjunge/.local/lib/qwen-code/node/bin/node"


@pytest.mark.parametrize(
    "image,name",
    [
        (QWEN_NODE, "qwen"),
        ("/usr/local/bin/node", "node"),
        ("/Users/u/.local/share/grok/node/bin/node", "grok"),
        ("/Users/u/projects/grok/node_modules/.bin/node", "node"),
        ("/Users/u/projects/qwen-code/node", "node"),
    ],
)
async def test_interpreter_in_cli_install_dir_is_named_after_cli(monkeypatch, image, name):
    uid = os.getuid()
    output = f"{uid} 345 1 ttys004 /bin/zsh\n{uid} 346 345 ttys004 {image}\n".encode()
    transport, _, _ = catalog_transport(monkeypatch, output)
    [session] = await transport.catalog()
    assert [p["name"] for p in session["processes"] if p["pid"] == 346] == [name]
