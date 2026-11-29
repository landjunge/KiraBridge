from unittest.mock import AsyncMock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import tmux


def pane_row(pane, pid):
    return f"%{pane}\t{pid}\t/dev/pts/{pane}\tzsh\n"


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
