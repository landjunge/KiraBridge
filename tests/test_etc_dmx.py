import asyncio
import socket

import pytest
from test_team_manager import domain as domain_fixture  # noqa: F401

from kirabridge import etc_control
from kirabridge.mcp_gateway.server import create_server


def free_udp_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


@pytest.mark.asyncio
async def test_read_patch_table_maps_universe_and_footprint(monkeypatch):
    dmx = etc_control._dmx_toolkit()
    table = dmx.PatchTable(
        [
            dmx.PatchEntry(
                channel=1,
                part=1,
                manufacturer="Generic",
                fixture_type="Dimmer",
                address=50689,
                intensity_address=50689,
                level=0,
                part_count=1,
                end_address=50689,
            ),
            dmx.PatchEntry(
                channel=2,
                part=1,
                manufacturer="Generic",
                fixture_type="Dimmer",
                address=50690,
                intensity_address=50690,
                level=0,
                part_count=1,
                end_address=50693,
            ),
        ]
    )

    def fake_read_patch(*_args, **kwargs):
        assert kwargs["expected_show"] == "Test Show"
        return table

    monkeypatch.setattr(dmx, "read_patch", fake_read_patch)
    result = await etc_control.read_patch_table("Test Show")
    assert result["verified"] is True
    assert result["count"] == 2
    first, second = result["entries"]
    assert (first["universe"], first["offset"], first["footprint"]) == (100, 1, 1)
    assert (second["universe"], second["offset"], second["footprint"]) == (100, 2, 4)


@pytest.mark.asyncio
async def test_monitor_universes_receives_isolated_unicast():
    dmx = etc_control._dmx_toolkit()
    port = free_udp_port()
    task = asyncio.create_task(
        etc_control.monitor_universes(
            [],
            duration=0.6,
            sacn_unicast_port=port,
            artnet=False,
        )
    )
    await asyncio.sleep(0.15)
    sender = dmx.SacnSender(target="127.0.0.1", port=port, source_name="eos-dmx-test")
    try:
        sender.send_values(100, {1: 128, 2: 128})
    finally:
        sender.close()
    result = await task
    assert result["verified"] is True
    assert result["received"] is True
    state = result["universes"]["sacn"][100]
    assert state["slots"][:2] == [128, 128]
    assert state["source"] == "eos-dmx-test"


def test_diff_captures_reports_only_changed_addresses():
    before = {"universes": {"sacn": {100: {"slots": [0, 0, 10]}}}}
    after = {"universes": {"sacn": {100: {"slots": [128, 0, 12]}}}}
    result = etc_control.diff_captures(before, after)
    assert result["count"] == 2
    assert result["changes"] == [
        {"protocol": "sacn", "universe": 100, "address": 1, "before": 0, "after": 128},
        {"protocol": "sacn", "universe": 100, "address": 3, "before": 10, "after": 12},
    ]


def test_diff_captures_rejects_invalid_slots():
    with pytest.raises(ValueError):
        etc_control.diff_captures(
            {"universes": {"sacn": {1: {"slots": [0, 300]}}}},
            {"universes": {"sacn": {1: {"slots": [0, 0]}}}},
        )


@pytest.mark.asyncio
async def test_mcp_patch_read_is_callable(monkeypatch, request):
    domain = request.getfixturevalue("domain_fixture")

    async def fake_read(_show):
        return {"verified": True, "entries": [{"channel": 1, "universe": 100}]}

    monkeypatch.setattr(etc_control, "read_patch_table", fake_read)
    server = create_server(domain.bridge)
    _, result = await server.call_tool("etc_patch_read", {"expected_show": "Test Show"})
    assert result["entries"][0]["channel"] == 1


@pytest.mark.asyncio
async def test_mcp_dmx_monitor_is_callable(monkeypatch, request):
    domain = request.getfixturevalue("domain_fixture")

    async def fake_monitor(universes, **_kwargs):
        return {
            "verified": True,
            "received": False,
            "universes": {"sacn": {}},
            "requested": universes,
        }

    monkeypatch.setattr(etc_control, "monitor_universes", fake_monitor)
    server = create_server(domain.bridge)
    _, result = await server.call_tool("etc_dmx_monitor", {"universes": [100], "duration": 0.2})
    assert result["verified"] is True
    assert result["requested"] == [100]


@pytest.mark.asyncio
async def test_mcp_dmx_diff_is_callable(request):
    domain = request.getfixturevalue("domain_fixture")
    server = create_server(domain.bridge)
    before = {"universes": {"sacn": {100: {"slots": [0, 0]}}}}
    after = {"universes": {"sacn": {100: {"slots": [128, 0]}}}}
    _, result = await server.call_tool("etc_dmx_diff", {"before": before, "after": after})
    assert result["count"] == 1
    assert result["changes"][0]["address"] == 1
