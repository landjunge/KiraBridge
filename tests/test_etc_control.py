import pytest
from test_team_manager import domain as domain_fixture  # noqa: F401

from kirabridge import etc_control
from kirabridge.mcp_gateway.server import create_server


def test_osc_slip_round_trip():
    message = etc_control.OSCMessage("/eos/out/show/name", ("kirabridgeetctest",))
    assert etc_control.decode_slip(etc_control.encode(message)) == [message]


def test_osc_slip_stream_decoder_handles_every_tcp_split():
    message = etc_control.OSCMessage("/eos/out/show/name", ("kirabridgeetctest",))
    encoded = etc_control.encode(message)
    for split in range(len(encoded) + 1):
        decoder = etc_control.SlipStreamDecoder()
        assert decoder.feed(encoded[:split]) + decoder.feed(encoded[split:]) == [message]


@pytest.mark.asyncio
async def test_channel_select_is_command_then_independent_readback(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        if messages[0].address == "/eos/newcmd":
            return [etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Chan 2 #", 0))]
        return [etc_control.OSCMessage("/eos/out/get/chans", ("2",))]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.select_channel(2, "kirabridgeetctest")

    assert result["verified"] is True
    assert result["selected_channels"] == "2"
    assert len(calls) == 2
    assert calls[0][0].address == "/eos/newcmd"
    assert calls[1][0].address == "/eos/get/chans"


@pytest.mark.asyncio
async def test_channel_select_rejects_mismatched_show_before_command(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "another-show"}

    async def forbidden_request(*_args, **_kwargs):
        pytest.fail("OSC command must not be sent for a mismatched show")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", forbidden_request)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.select_channel(1, "kirabridgeetctest")


@pytest.mark.asyncio
async def test_channel_select_does_not_read_back_from_a_new_show(monkeypatch):
    shows = iter(("kirabridgeetctest", "different-show"))

    async def fake_status():
        return {"connected": True, "show": next(shows)}

    async def fake_request(messages, *, timeout=2.0):
        assert messages[0].address == "/eos/newcmd"
        return [etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Chan 2 #", 0))]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.select_channel(2, "kirabridgeetctest")


@pytest.mark.asyncio
async def test_show_inventory_is_guarded_and_read_only(monkeypatch):
    paths = (
        "patch/count",
        "group/count",
        "cuelist/count",
        "cue/1/count",
        "ip/count",
        "cp/count",
        "fp/count",
        "bp/count",
        "preset/count",
        "fx/count",
    )
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest", "version": "3.3.11.29"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        return [etc_control.OSCMessage(f"/eos/out/get/{path}", (0,)) for path in paths]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.show_inventory("kirabridgeetctest")

    assert result["verified"] is True
    assert result["counts"]["patch"] == 0
    assert result["counts"]["cue_1"] == 0
    assert result["counts"]["fx"] == 0
    assert len(calls) == 1
    assert all(message.address.startswith("/eos/get/") for message in calls[0])


@pytest.mark.asyncio
async def test_record_group_checks_command_and_separate_membership_readback(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        address = messages[0].address
        if address == "/eos/get/group/2":
            if len(calls) == 1:
                return [etc_control.OSCMessage("/eos/out/get/group/2", ())]
            return [
                etc_control.OSCMessage("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2"))
            ]
        if address == "/eos/newcmd":
            return [
                etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Chan 1 + 2 Record Group 2 #", 0))
            ]
        if address == "/eos/get/group/count":
            return [etc_control.OSCMessage("/eos/out/get/group/count", (2,))]
        pytest.fail(f"unexpected request {address}")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.record_group([1, 2], 2, "kirabridgeetctest")

    assert result["verified"] is True
    assert result["group_readback"] == "1-2"
    assert len(calls) == 4


@pytest.mark.asyncio
async def test_select_group_verifies_expanded_channel_range(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        address = messages[0].address
        if address == "/eos/get/group/2":
            return [
                etc_control.OSCMessage("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2"))
            ]
        if address == "/eos/newcmd":
            return [etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Group 2 #", 0))]
        if address == "/eos/get/chans":
            return [etc_control.OSCMessage("/eos/out/get/chans", ("1-2",))]
        pytest.fail(f"unexpected request {address}")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.select_group(2, "kirabridgeetctest")
    assert result["verified"] is True
    assert result["expected_channels"] == [1, 2]


@pytest.mark.asyncio
async def test_record_group_refuses_to_overwrite_different_members(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        assert messages[0].address == "/eos/get/group/2"
        return [
            etc_control.OSCMessage("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2"))
        ]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="refusing overwrite"):
        await etc_control.record_group([2], 2, "kirabridgeetctest")


@pytest.mark.asyncio
async def test_mcp_gateway_exposes_etc_controls(request):
    domain = request.getfixturevalue("domain_fixture")
    tools = {tool.name for tool in await create_server(domain.bridge).list_tools()}
    assert {
        "etc_status",
        "etc_show_inventory",
        "etc_select_channel",
        "etc_record_group",
        "etc_read_group",
        "etc_select_group",
    } <= tools


@pytest.mark.asyncio
async def test_mcp_write_requires_admin_execute_before_osc(monkeypatch, request):
    domain = request.getfixturevalue("domain_fixture")
    domain.bridge.config.principals["local"].capabilities = [
        capability
        for capability in domain.bridge.config.principals["local"].capabilities
        if capability != "admin.execute"
    ]

    async def forbidden_select(*_args, **_kwargs):
        pytest.fail("OSC must not be called without admin.execute")

    monkeypatch.setattr(etc_control, "select_channel", forbidden_select)
    server = create_server(domain.bridge)
    _, result = await server.call_tool(
        "etc_select_channel", {"channel": 1, "expected_show": "kirabridgeetctest"}
    )
    assert result["error"]["code"] == "forbidden"
