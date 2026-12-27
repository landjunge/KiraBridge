from unittest.mock import AsyncMock, Mock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import tmux


def pane_row(pane, pid):
    return f"%{pane}|{pid}|/dev/pts/{pane}|zsh\n"


async def test_invalid_and_duplicate_tmux_rows_mark_inventory_incomplete_then_reset(monkeypatch):
    transport = tmux.TmuxTransport({"PATH": "/isolated"})
    listing = (
        pane_row(4, 415)
        + "broken row\n"
        + pane_row(5, "²")
        + pane_row(6, 0)
        + pane_row(7, 716)
        + pane_row(7, 717)
        + pane_row(7, 718)
    )
    command = AsyncMock(side_effect=[listing, ""])
    monkeypatch.setattr(transport, "command", command)

    rows = await transport.catalog()
    assert [(row["pane_id"], row["expected_pid"]) for row in rows] == [("%4", 415)]
    assert transport.last_catalog_incomplete is True
    assert transport.last_catalog_truncated is False

    assert await transport.catalog() == []
    assert transport.last_catalog_incomplete is False
    assert transport.last_catalog_truncated is False


async def test_tmux_catalog_cap_is_reported_separately_from_malformed_rows(monkeypatch):
    transport = tmux.TmuxTransport({"PATH": "/isolated"})
    listing = "".join(pane_row(n, n + 500) for n in range(101))
    monkeypatch.setattr(transport, "command", AsyncMock(return_value=listing))

    rows = await transport.catalog()
    assert len(rows) == 100
    assert rows[0]["pane_id"] == "%0"
    assert rows[-1]["pane_id"] == "%99"
    assert transport.last_catalog_truncated is True
    assert transport.last_catalog_incomplete is False


async def test_tmux_catalog_spawn_error_remains_typed_without_detail(monkeypatch):
    transport = tmux.TmuxTransport({"PATH": "/isolated"})
    monkeypatch.setattr(tmux.shutil, "which", lambda *a, **k: "/isolated/tmux")
    spawn = AsyncMock(side_effect=FileNotFoundError("private executable path"))
    monkeypatch.setattr(tmux.asyncio, "create_subprocess_exec", spawn)

    with pytest.raises(BridgeError) as error:
        await transport.catalog()

    assert error.value.code == "session_transport_unavailable"
    assert "private executable path" not in str(error.value)
    assert transport.last_catalog_incomplete is True
    spawn.assert_awaited_once()


@pytest.mark.parametrize(
    "root,diagnostic,status,stdout,socket_name,env,stat_error,empty",
    [
        ("/private/tmp", "No such file or directory", 1, b"", None, {}, FileNotFoundError, True),
        ("/tmp", "No such file or directory", 1, b"", None, {}, FileNotFoundError, True),
        ("/tmp", "Permission denied", 1, b"", None, {}, FileNotFoundError, False),
        ("/tmp", "No such file or directory", 1, b"", None, {}, PermissionError, False),
        ("/tmp", "No such file or directory", 1, b"", None, {}, None, False),
        ("/tmp", "No such file or directory", 2, b"", None, {}, FileNotFoundError, False),
        ("/tmp", "No such file or directory", 1, b"partial", None, {}, FileNotFoundError, False),
        ("/tmp", "No such file or directory", 1, b"", "named", {}, FileNotFoundError, False),
        (
            "/tmp",
            "No such file or directory",
            1,
            b"",
            None,
            {"TMUX": "other"},
            FileNotFoundError,
            False,
        ),
        (
            "/tmp",
            "No such file or directory",
            1,
            b"",
            None,
            {"TMUX_TMPDIR": "/other"},
            FileNotFoundError,
            False,
        ),
    ],
)
async def test_catalog_only_accepts_confirmed_absent_default_socket(
    monkeypatch, root, diagnostic, status, stdout, socket_name, env, stat_error, empty
):
    transport = tmux.TmuxTransport({"PATH": "/isolated", **env}, socket_name=socket_name)
    socket = f"{root}/tmux-501/default"
    message = f"error connecting to {socket} ({diagnostic})\n".encode()
    system = Mock()
    system.getuid.return_value = 501
    system.lstat.side_effect = stat_error
    monkeypatch.setattr(tmux, "os", system)
    monkeypatch.setattr(tmux.shutil, "which", lambda *a, **k: "/isolated/tmux")
    child = Mock(returncode=status, wait=AsyncMock())
    child.stdout.read = AsyncMock(side_effect=[stdout, b""])
    child.stderr.read = AsyncMock(return_value=message)
    monkeypatch.setattr(tmux.asyncio, "create_subprocess_exec", AsyncMock(return_value=child))
    monkeypatch.setattr(tmux, "reap_process", AsyncMock())

    if empty:
        assert await transport.catalog() == []
        system.lstat.assert_called_once_with(socket)
    else:
        with pytest.raises(BridgeError) as error:
            await transport.catalog()
        assert error.value.code == "session_transport_unavailable"
        assert socket not in str(error.value)
    assert transport.last_catalog_incomplete is not empty
    assert transport.last_catalog_truncated is False
    tmux.reap_process.assert_awaited_once_with(child, process_group=False)


async def test_tmux_uses_printable_format_and_keeps_command_delimiters(monkeypatch):
    transport = tmux.TmuxTransport({"PATH": "/isolated"})

    async def render(*args):
        assert args[:3] == ("list-panes", "-a", "-F")
        fmt = args[3].replace("\t", "_")
        for field, value in {
            "pane_id": "%12",
            "pane_pid": "123",
            "pane_tty": "/dev/ttys012",
            "pane_current_command": "test|cli",
        }.items():
            fmt = fmt.replace("#{" + field + "}", value)
        return fmt + "\n"

    monkeypatch.setattr(transport, "command", render)
    (row,) = await transport.catalog()
    assert (row["pane_id"], row["expected_pid"], row["command"]) == ("%12", 123, "test|cli")
    assert transport.last_catalog_incomplete is False
