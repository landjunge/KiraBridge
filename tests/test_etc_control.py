import pytest
from test_team_manager import domain as domain_fixture  # noqa: F401

from kirabridge import etc_control
from kirabridge.bridge_core.models import UncertainExecution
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
        addresses = {message.address for message in messages}
        if "/eos/get/group/2" in addresses:
            if len(calls) == 1:
                return [etc_control.OSCMessage("/eos/out/get/group/count", (1,))]
            return [
                etc_control.OSCMessage("/eos/out/get/group/count", (2,)),
                etc_control.OSCMessage("/eos/out/get/group/2/list/0/3", (1, "uid", "")),
                etc_control.OSCMessage(
                    "/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2")
                ),
            ]
        if "/eos/newcmd" in addresses:
            return [
                etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Chan 1 + 2 Record Group 2 #", 0))
            ]
        pytest.fail(f"unexpected request {addresses}")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.record_group([1, 2], 2, "kirabridgeetctest")

    assert result["verified"] is True
    assert result["group_readback"] == "1-2"
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_record_group_rejects_show_change_immediately_before_write(monkeypatch):
    shows = iter(("kirabridgeetctest", "another-show"))
    calls = []

    async def fake_status():
        return {"connected": True, "show": next(shows)}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        assert {message.address for message in messages} == {
            "/eos/get/group/count",
            "/eos/get/group/2",
        }
        return [etc_control.OSCMessage("/eos/out/get/group/count", (1,))]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.record_group([1, 2], 2, "kirabridgeetctest")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_record_group_refuses_existing_empty_group(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        return [
            etc_control.OSCMessage("/eos/out/get/group/count", (1,)),
            etc_control.OSCMessage("/eos/out/get/group/2/list/0/3", (0, "uid", "Empty Group")),
        ]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="already exists"):
        await etc_control.record_group([1, 2], 2, "kirabridgeetctest")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_record_group_does_not_confirm_creation_without_count_increase(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        addresses = {message.address for message in messages}
        if "/eos/get/group/2" in addresses:
            if len(calls) == 1:
                return [etc_control.OSCMessage("/eos/out/get/group/count", (1,))]
            return [
                etc_control.OSCMessage("/eos/out/get/group/count", (1,)),
                etc_control.OSCMessage("/eos/out/get/group/2/list/0/3", (0, "uid", "Group 2")),
                etc_control.OSCMessage("/eos/out/get/group/2/channels/list/0/3", (0, "uid", "1-2")),
            ]
        if "/eos/newcmd" in addresses:
            return [etc_control.OSCMessage("/eos/out/cmd", ("LIVE: Record Group 2 #", 0))]
        pytest.fail(f"unexpected request {addresses}")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.record_group([1, 2], 2, "kirabridgeetctest")

    assert result["verified"] is False
    assert result["created"] is False
    assert result["reason"] == "group_creation_readback_incomplete"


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
        assert {message.address for message in messages} == {
            "/eos/get/group/count",
            "/eos/get/group/2",
        }
        return [
            etc_control.OSCMessage("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2"))
        ]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="refusing overwrite"):
        await etc_control.record_group([2], 2, "kirabridgeetctest")


def _cue_packet(cue: int = 20, label: str = "Glow 25%") -> etc_control.OSCMessage:
    args = [
        0,
        "test-uid",
        label,
        5000,
        0,
        -1,
        -1,
        -1,
        -1,
        -1,
        -1,
        -1,
        -1,
        False,
        "0",
        100,
        "",
        "",
        "",
        0,
        -1,
        -1,
        False,
        -1,
        False,
        "",
        0,
        "",
        "",
        False,
        -1,
    ]
    return etc_control.OSCMessage(f"/eos/out/get/cue/1/{cue}/0/list/0/31", tuple(args))


@pytest.mark.asyncio
async def test_read_cue_returns_documented_metadata_without_claiming_channel_levels(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_request(messages, *, timeout=2.0):
        calls.append(messages)
        assert messages[0].address == "/eos/get/cue/1/20"
        return [_cue_packet()]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.read_cue(20, "kirabridgeetctest")

    assert result["verified"] is True
    assert result["parts"][0]["label"] == "Glow 25%"
    assert result["parts"][0]["up_time_ms"] == 5000
    assert result["stored_channel_values_readable"] is False
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_play_cue_fires_documented_address_and_requires_active_feedback(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 0}}

    async def fake_read_cue(_cue, _show, _cue_list=1):
        return {"verified": True, "parts": [{"label": "Glow 25%"}]}

    async def fake_request(messages, *, timeout=2.0, on_attempt=None):
        calls.append(messages[0].address)
        if messages[0].address == "/eos/cue/1/20/fire":
            if on_attempt is not None:
                on_attempt()
            return [etc_control.OSCMessage("/eos/out/event/cue/1/20/fire", ("Glow 25%",))]
        if messages[0].address == "/eos/get/cue/1/20":
            return [
                etc_control.OSCMessage("/eos/out/active/cue/1/20", (1.0,)),
                etc_control.OSCMessage("/eos/out/active/cue/text", ("1/20 Glow 25% 5.0 100%",)),
            ]
        pytest.fail(f"unexpected request {messages[0].address}")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", fake_read_cue)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.play_cue(20, "kirabridgeetctest")

    assert result["verified"] is True
    assert result["active_cue_text"] == "1/20 Glow 25% 5.0 100%"
    assert result["patch_count"] == 0
    assert calls == ["/eos/cue/1/20/fire", "/eos/get/cue/1/20"]


@pytest.mark.asyncio
async def test_play_cue_blocks_patched_show_without_explicit_output_consent(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 2}}

    async def forbidden_read_cue(*_args, **_kwargs):
        pytest.fail("must block before cue read/fire when output consent is missing")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", forbidden_read_cue)
    result = await etc_control.play_cue(20, "kirabridgeetctest")

    assert result["verified"] is False
    assert result["reason"] == "physical_output_confirmation_required"


@pytest.mark.asyncio
async def test_play_cue_allows_patched_show_only_with_explicit_output_consent(monkeypatch):
    calls = []

    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 2}}

    async def fake_read_cue(_cue, _show, _cue_list=1):
        return {"verified": True, "parts": [{"label": "Glow 25%"}]}

    async def fake_request(messages, *, timeout=2.0, on_attempt=None):
        calls.append(messages[0].address)
        if messages[0].address == "/eos/cue/1/20/fire":
            if on_attempt is not None:
                on_attempt()
            return [etc_control.OSCMessage("/eos/out/event/cue/1/20/fire", ("Glow 25%",))]
        return [etc_control.OSCMessage("/eos/out/active/cue/1/20", (1.0,))]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", fake_read_cue)
    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.play_cue(20, "kirabridgeetctest", allow_physical_output=True)

    assert result["verified"] is True
    assert result["patch_count"] == 2
    assert calls == ["/eos/cue/1/20/fire", "/eos/get/cue/1/20"]


@pytest.mark.asyncio
async def test_play_cue_refuses_without_fire_event_feedback(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 0}}

    async def fake_read_cue(_cue, _show, _cue_list=1):
        return {"verified": True, "parts": [{"label": "Glow 25%"}]}

    async def missing_feedback(_messages, *, timeout=2.0, on_attempt=None):
        if on_attempt is not None:
            on_attempt()
        return []

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", fake_read_cue)
    monkeypatch.setattr(etc_control, "request", missing_feedback)
    result = await etc_control.play_cue(20, "kirabridgeetctest")
    assert result["verified"] is False
    assert result["reason"] == "cue_fire_feedback_missing"


@pytest.mark.asyncio
async def test_play_cue_timeout_after_socket_write_is_unknown_and_never_replay(monkeypatch):
    async def fake_status():
        return {"connected": True, "show": "kirabridgeetctest"}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 0}}

    async def fake_read_cue(_cue, _show, _cue_list=1):
        return {"verified": True, "parts": [{"label": "Glow 25%"}]}

    async def timed_out_after_write(_messages, *, timeout=2.0, on_attempt=None):
        assert on_attempt is not None
        on_attempt()
        raise TimeoutError("reply window expired")

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", fake_read_cue)
    monkeypatch.setattr(etc_control, "request", timed_out_after_write)
    with pytest.raises(UncertainExecution, match="may have reached Eos"):
        await etc_control.play_cue(20, "kirabridgeetctest")


@pytest.mark.asyncio
async def test_play_cue_rejects_show_change_before_final_readback(monkeypatch):
    shows = iter(
        (
            "kirabridgeetctest",
            "kirabridgeetctest",
            "kirabridgeetctest",
            "different-show",
        )
    )

    async def fake_status():
        return {"connected": True, "show": next(shows)}

    async def fake_inventory(_show):
        return {"verified": True, "counts": {"patch": 0}}

    async def fake_read_cue(_cue, _show, _cue_list=1):
        return {"verified": True, "parts": [{"label": "Glow 25%"}]}

    async def fake_request(messages, *, timeout=2.0, on_attempt=None):
        if messages[0].address == "/eos/cue/1/20/fire":
            if on_attempt is not None:
                on_attempt()
            return [etc_control.OSCMessage("/eos/out/event/cue/1/20/fire", ("Glow 25%",))]
        return [etc_control.OSCMessage("/eos/out/active/cue/1/20", (1.0,))]

    monkeypatch.setattr(etc_control, "status", fake_status)
    monkeypatch.setattr(etc_control, "show_inventory", fake_inventory)
    monkeypatch.setattr(etc_control, "read_cue", fake_read_cue)
    monkeypatch.setattr(etc_control, "request", fake_request)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.play_cue(20, "kirabridgeetctest")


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
        "etc_read_cue",
        "etc_play_cue",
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


@pytest.mark.asyncio
async def test_mcp_cue_play_requires_admin_execute_before_osc(monkeypatch, request):
    domain = request.getfixturevalue("domain_fixture")
    domain.bridge.config.principals["local"].capabilities = [
        capability
        for capability in domain.bridge.config.principals["local"].capabilities
        if capability != "admin.execute"
    ]

    async def forbidden_play(*_args, **_kwargs):
        pytest.fail("cue playback must not run without admin.execute")

    monkeypatch.setattr(etc_control, "play_cue", forbidden_play)
    server = create_server(domain.bridge)
    _, result = await server.call_tool(
        "etc_play_cue", {"cue": 20, "expected_show": "kirabridgeetctest"}
    )
    assert result["error"]["code"] == "forbidden"
