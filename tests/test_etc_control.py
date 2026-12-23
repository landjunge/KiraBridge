import asyncio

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


OSC = etc_control.OSCMessage
SHOW = "kirabridgeetctest"


class FakeEos:
    """In-memory Eos that mirrors the ordering observed live on ETCnomad 3.3.11.29.

    A connection first gets a state burst (including stale command lines), pings echo
    in order, ``/eos/user`` switches only this connection, and command-line feedback
    arrives after the synchronous replies that were already queued.
    """

    def __init__(self, *, show=SHOW, console_user=1, locked=0, gets=None, commands=None):
        self.show, self.console_user, self.locked = show, console_user, locked
        self.gets = gets or {}
        self.commands = commands or {}
        self.sent: list[etc_control.OSCMessage] = []
        self.connections = 0

    async def connect(self):
        self.connections += 1
        reader = asyncio.StreamReader()
        return reader, _FakeWriter(self, reader)


class _FakeWriter:
    def __init__(self, eos: FakeEos, reader: asyncio.StreamReader):
        self.eos, self.reader, self.user = eos, reader, eos.console_user
        self.decoder = etc_control.SlipStreamDecoder()
        self._emit(
            OSC("/eos/out/user", (self.user,)),
            OSC("/eos/out/show/name", (eos.show,)),
            OSC("/eos/out/event/locked", (eos.locked,)),
            OSC("/eos/out/user/90/cmd", ("LIVE: Stale 99 #", 0)),
        )

    def _emit(self, *messages):
        if not self.reader.at_eof():
            self.reader.feed_data(b"".join(etc_control.encode(m) for m in messages))

    def write(self, data):
        for message in self.decoder.feed(data):
            self.eos.sent.append(message)
            self._handle(message)

    def _handle(self, message):
        address, args = message.address, message.arguments
        if address == "/eos/ping":
            self._emit(OSC("/eos/out/ping", args))
        elif address == "/eos/user":
            self.user = args[0]
            self._emit(OSC("/eos/out/user", args))
        elif address.endswith("/newcmd"):
            user = int(address.split("/")[3])
            reply = self.eos.commands.get(args[0])
            if reply is not None:
                feedback = OSC(f"/eos/out/user/{user}/cmd", reply)
                asyncio.get_running_loop().call_later(0.01, self._emit, feedback)
        elif address.startswith("/eos/get/"):
            path = address.removeprefix("/eos/get/")
            reply = self.eos.gets.get(path, [])
            self._emit(*(reply(self.user) if callable(reply) else reply))

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        self.reader.feed_eof()

    async def wait_closed(self):
        return None


@pytest.fixture
def eos(monkeypatch):
    def install(**kwargs):
        fake = FakeEos(**kwargs)

        async def fake_status():
            return {"connected": True, "show": fake.show}

        def fake_session(show):
            from kirabridge.etc_session import EosSession

            return EosSession(show, user=90, timeout=0.5, connect=fake.connect)

        async def forbidden_request(*_args, **_kwargs):
            pytest.fail("command paths must use the own-user session, not request()")

        monkeypatch.setattr(etc_control, "status", fake_status)
        monkeypatch.setattr(etc_control, "_session", fake_session)
        monkeypatch.setattr(etc_control, "request", forbidden_request)
        return fake

    return install


def _user_chans(selected):
    return lambda user: [OSC("/eos/out/get/chans", (selected if user == 90 else "225",))]


async def test_session_ignores_stale_burst_and_waits_for_async_feedback():
    from kirabridge.etc_session import EosSession

    fake = FakeEos(commands={"Chan 2 Enter": ("LIVE: Chan 2 #", 0)})
    async with EosSession(SHOW, user=90, timeout=0.5, connect=fake.connect) as session:
        feedback = await session.command("Chan 2 Enter")
    assert feedback.text == "LIVE: Chan 2 #" and feedback.error is False
    assert [m.address for m in fake.sent][:3] == ["/eos/ping", "/eos/user", "/eos/ping"]
    assert OSC("/eos/user/90/newcmd", ("Chan 2 Enter",)) in fake.sent


async def test_session_reports_missing_feedback_as_unconfirmed():
    from kirabridge.etc_session import EosSession

    fake = FakeEos()
    async with EosSession(SHOW, user=90, timeout=0.2, connect=fake.connect) as session:
        assert await session.command("Chan 2 Enter") is None


async def test_session_refuses_console_user_wrong_show_and_lock():
    from kirabridge.etc_session import EosSession

    for fake, message in (
        (FakeEos(console_user=90), "console's own OSC user"),
        (FakeEos(show="other"), "show changed"),
        (FakeEos(locked=1), "locked"),
    ):
        with pytest.raises(ValueError, match=message):
            async with EosSession(SHOW, user=90, timeout=0.5, connect=fake.connect):
                pass
        assert not any(m.address.endswith("/newcmd") for m in fake.sent)


def test_configured_user_rejects_background_user(monkeypatch):
    from kirabridge.etc_session import configured_user

    monkeypatch.setenv("KIRABRIDGE_ETC_USER", "0")
    with pytest.raises(ValueError):
        configured_user()
    monkeypatch.setenv("KIRABRIDGE_ETC_USER", "")
    assert configured_user() == 90


def test_assemble_lists_requires_contiguous_arguments():
    from kirabridge.etc_session import assemble_lists

    split = [
        OSC("/eos/out/get/group/2/channels/list/0/4", (1, "uid")),
        OSC("/eos/out/get/group/2/channels/list/2/4", ("1-2", "7")),
        OSC("/eos/out/get/fx/901/list/0/8", (0, "uid", "Circle")),
    ]
    records = assemble_lists(split)
    assert records["/eos/out/get/group/2/channels"].arguments == (1, "uid", "1-2", "7")
    assert records["/eos/out/get/group/2/channels"].complete is True
    assert records["/eos/out/get/fx/901"].complete is False


async def test_channel_select_runs_as_own_user_and_reads_back_on_same_connection(eos):
    fake = eos(
        commands={"Chan 2 Enter": ("LIVE: Chan 2 #", 0)},
        gets={"chans": _user_chans("2")},
    )
    result = await etc_control.select_channel(2, SHOW)
    assert result["verified"] is True
    assert result["selected_channels"] == "2"
    assert result["eos_user"] == 90
    assert fake.connections == 1


async def test_channel_select_hard_fails_on_eos_error_flag(eos):
    fake = eos(commands={"Chan 2 Enter": ("LIVE: Chan  Error: Syntax Error", 1)})
    result = await etc_control.select_channel(2, SHOW)
    assert result["verified"] is False
    assert result["reason"] == "command_rejected"
    assert sum(m.address.endswith("/newcmd") for m in fake.sent) == 1


async def test_channel_select_without_feedback_is_not_confirmed(eos):
    eos(gets={"chans": _user_chans("2")})
    result = await etc_control.select_channel(2, SHOW)
    assert result["verified"] is False
    assert result["reason"] == "command_not_confirmed"


async def test_channel_select_rejects_mismatched_show_before_command(eos):
    fake = eos(show="another-show")
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.select_channel(1, SHOW)
    assert fake.sent == []


async def test_channel_select_does_not_read_back_from_a_new_show(eos, monkeypatch):
    fake = eos(commands={"Chan 2 Enter": ("LIVE: Chan 2 #", 0)}, gets={"chans": _user_chans("2")})
    shows = iter((SHOW, "different-show"))

    async def fake_status():
        return {"connected": True, "show": next(shows)}

    monkeypatch.setattr(etc_control, "status", fake_status)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.select_channel(2, SHOW)
    assert not any(m.address == "/eos/get/chans" for m in fake.sent)


def _group_gets(state):
    def count(_user):
        return [OSC("/eos/out/get/group/count", (state["count"],))]

    def group(_user):
        if state["members"] is None:
            return []
        return [
            OSC("/eos/out/get/group/2/list/0/3", (1, "uid", state["label"])),
            OSC("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", state["members"])),
        ]

    return {"group/count": count, "group/2": group}


async def test_record_group_checks_command_and_separate_membership_readback(eos):
    state = {"count": 1, "members": None, "label": ""}
    fake = eos(gets=_group_gets(state))

    def record(*_):
        state.update(count=2, members="1-2")
        return ("LIVE: Chan 1 + 2 Record Group 2 #", 0)

    class Commands(dict):
        def get(self, key, default=None):
            return record() if key == "Chan 1 + 2 Record Group 2 Enter" else default

    fake.commands = Commands()
    result = await etc_control.record_group([1, 2], 2, SHOW)
    assert result["verified"] is True
    assert result["created"] is True
    assert result["group_readback"] == "1-2"


async def test_record_group_is_idempotent_for_identical_members(eos):
    fake = eos(gets=_group_gets({"count": 1, "members": "1-2", "label": "G"}))
    result = await etc_control.record_group([1, 2], 2, SHOW)
    assert result == {
        "verified": True,
        "created": False,
        "show": SHOW,
        "group": 2,
        "channels": [1, 2],
        "group_readback": "1-2",
    }
    assert not any(m.address.endswith("/newcmd") for m in fake.sent)


async def test_record_group_refuses_to_overwrite_different_members(eos):
    fake = eos(gets=_group_gets({"count": 1, "members": "1-2", "label": "G"}))
    with pytest.raises(ValueError, match="refusing overwrite"):
        await etc_control.record_group([2], 2, SHOW)
    assert not any(m.address.endswith("/newcmd") for m in fake.sent)


async def test_record_group_refuses_existing_empty_group(eos):
    fake = eos(
        gets={
            "group/count": [OSC("/eos/out/get/group/count", (1,))],
            "group/2": [OSC("/eos/out/get/group/2/list/0/3", (0, "uid", "Empty Group"))],
        }
    )
    with pytest.raises(ValueError, match="already exists"):
        await etc_control.record_group([1, 2], 2, SHOW)
    assert not any(m.address.endswith("/newcmd") for m in fake.sent)


async def test_record_group_does_not_confirm_creation_without_count_increase(eos):
    state = {"count": 1, "members": None, "label": "Group 2"}
    fake = eos(gets=_group_gets(state))

    class Commands(dict):
        def get(self, key, default=None):
            state["members"] = "1-2"
            return ("LIVE: Record Group 2 #", 0)

    fake.commands = Commands()
    result = await etc_control.record_group([1, 2], 2, SHOW)
    assert result["verified"] is False
    assert result["created"] is False
    assert result["reason"] == "group_creation_readback_incomplete"


async def test_record_group_rejects_show_change_immediately_before_write(eos, monkeypatch):
    fake = eos(gets=_group_gets({"count": 1, "members": None, "label": ""}))
    shows = iter((SHOW, "another-show"))

    async def fake_status():
        return {"connected": True, "show": next(shows)}

    monkeypatch.setattr(etc_control, "status", fake_status)
    with pytest.raises(ValueError, match="show changed"):
        await etc_control.record_group([1, 2], 2, SHOW)
    assert not any(m.address.endswith("/newcmd") for m in fake.sent)


async def test_select_group_verifies_expanded_channel_range_on_own_user(eos, monkeypatch):
    eos(commands={"Group 2 Enter": ("LIVE: Group 2 #", 0)}, gets={"chans": _user_chans("1-2")})

    async def fake_request(messages, *, timeout=2.0):
        assert messages[0].address == "/eos/get/group/2"
        return [OSC("/eos/out/get/group/2/channels/list/0/3", (-1, "uid", "1-2"))]

    monkeypatch.setattr(etc_control, "request", fake_request)
    result = await etc_control.select_group(2, SHOW)
    assert result["verified"] is True
    assert result["expected_channels"] == [1, 2]
    assert result["eos_user"] == 90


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


async def test_list_records_reads_count_and_every_index(eos):
    fx = {
        0: [OSC("/eos/out/get/fx/901/list/0/3", (0, "uid-1", "Circle"))],
        1: [
            OSC("/eos/out/get/fx/902/list/0/4", (1, "uid-2")),
            OSC("/eos/out/get/fx/902/list/2/4", ("Square", 50)),
        ],
    }
    gets = {"fx/count": [OSC("/eos/out/get/fx/count", (2,))]}
    gets.update({f"fx/index/{i}": reply for i, reply in fx.items()})
    fake = eos(gets=gets)
    result = await etc_control.list_records("fx", SHOW)
    assert result["verified"] is True
    assert [r["id"] for r in result["records"]] == ["901", "902"]
    assert result["records"][1]["arguments"] == [1, "uid-2", "Square", 50]
    assert not any(m.address.endswith("/newcmd") for m in fake.sent)


async def test_list_records_keeps_sublists_and_flags_gaps(eos):
    gets = {
        "group/count": [OSC("/eos/out/get/group/count", (3,))],
        "group/index/0": [
            OSC("/eos/out/get/group/1/list/0/3", (0, "uid", "Front")),
            OSC("/eos/out/get/group/1/channels/list/0/3", (0, "uid", "1-4")),
        ],
        "group/index/1": [OSC("/eos/out/get/group/0", (0,))],
        "group/index/2": [OSC("/eos/out/get/group/3/list/2/5", ("partial",))],
    }
    eos(gets=gets)
    result = await etc_control.list_records("group", SHOW)
    assert result["verified"] is False
    assert result["records"][0]["sublists"] == {"channels": [0, "uid", "1-4"]}
    assert result["missing_indexes"] == [1]
    assert result["incomplete_indexes"] == [2]


async def test_list_records_marks_truncation_and_rejects_unknown_kind(eos):
    eos(gets={"macro/count": [OSC("/eos/out/get/macro/count", (5,))]})
    result = await etc_control.list_records("macro", SHOW, limit=1)
    assert result["truncated"] is True and result["verified"] is False
    with pytest.raises(ValueError, match="kind must be"):
        await etc_control.list_records("shell", SHOW)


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
        "etc_list_records",
        "etc_patch_read",
        "etc_dmx_monitor",
        "etc_dmx_diff",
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
