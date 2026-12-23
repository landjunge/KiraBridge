import pytest
from pydantic import ValidationError
from websockets.asyncio.server import serve

from kirabridge.hardware.ui24r_monitor import MONITOR_OPERATIONS, monitor_state_keys

OPERATIONS = {operation.id: operation for operation in MONITOR_OPERATIONS}


class MixerSimulator:
    def __init__(self, state, *, ignore_writes=(), after_write=None):
        self.state = state.copy()
        self.ignore_writes = ignore_writes
        self.after_write = after_write
        self.connections = 0
        self.writes = []

    async def accept(self, socket):
        self.connections += 1
        snapshot = ["SETS^model^ui24", "SETS^firmware^3.3.8293-ui24"]
        snapshot.extend(f"SETD^{key}^{value}" for key, value in self.state.items())
        await socket.send("3:::" + "\n".join(snapshot))
        async for message in socket:
            if message == "3:::ALIVE":
                continue
            command, key, value = message.split("^")
            assert command == "3:::SETD"
            self.writes.append((key, float(value)))
            if key not in self.ignore_writes:
                self.state[key] = float(value)
            if self.after_write is not None:
                self.after_write(self.state)

    async def apply(self, operation, **options):
        async with serve(self.accept, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            return await OPERATIONS[operation].write(
                f"127.0.0.1:{port}", {"timeout": 0.3, **options}
            )


def _aux_links(*, source_stereo=True, destination_stereo=True):
    return {
        "i.0.stereoIndex": 0 if source_stereo else -1,
        "i.1.stereoIndex": 1 if source_stereo else -1,
        "a.0.stereoIndex": 0 if destination_stereo else -1,
        "a.1.stereoIndex": 1 if destination_stereo else -1,
        "a.0.matrix": 0,
        "a.1.matrix": 0,
    }


async def test_aux_send_mirrors_level_and_taps_but_keeps_source_pan_independent():
    state = _aux_links()
    for source in range(2):
        for bus in range(2):
            stem = f"i.{source}.aux.{bus}"
            state.update({f"{stem}.{field}": 0 for field in ("value", "post", "mute")})
            state.update({f"{stem}.{field}": 1 for field in ("postproc", "pan")})
    mixer = MixerSimulator(state)

    result = await mixer.apply(
        "mixer.aux.send.set",
        source="input",
        channel=1,
        bus=1,
        level=0.4,
        muted=True,
        post_fader=True,
        post_processing=False,
        pan=0.4567,
    )

    assert result.status == "confirmed"
    assert mixer.connections == 2
    expected = {}
    for source in range(2):
        for bus in range(2):
            values = {"value": 0.4, "mute": 1, "post": 1, "postproc": 0}
            if source == 0:
                values["pan"] = 0.457
            expected.update(
                {f"i.{source}.aux.{bus}.{field}": value for field, value in values.items()}
            )
    assert dict(mixer.writes) == expected
    assert mixer.state["i.1.aux.0.pan"] == 1
    assert mixer.state["i.1.aux.1.pan"] == 1


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"a.0.stereoIndex": -1, "a.1.stereoIndex": -1}, "pan_requires_stereo_bus"),
        ({"a.0.matrix": 1, "a.1.matrix": 1}, "unexpected_bus_mode"),
        ({"a.1.stereoIndex": -1}, "invalid_stereo_topology"),
    ],
)
async def test_aux_pan_does_not_send_on_an_incompatible_destination(change, reason):
    mixer = MixerSimulator({**_aux_links(), "i.0.aux.0.pan": 0.5, "i.0.aux.1.pan": 0.5, **change})

    result = await mixer.apply("mixer.aux.send.set", source="input", channel=1, bus=1, pan=0.25)

    assert result.status == "not_sent"
    assert result.data["reason"] == reason
    assert mixer.writes == []


async def test_matrix_mode_updates_pair_and_main_send_uses_both_unsuffixed_slots():
    mixer = MixerSimulator(
        {
            **_aux_links(),
            "a.2.stereoIndex": -1,
            "a.2.matrix": 0,
            "m.mtx.0.value": 0,
            "m.mtx.1.value": 0,
        }
    )

    mode_result = await mixer.apply("mixer.aux.mode.set", bus=2, mode="matrix")
    send_result = await mixer.apply("mixer.matrix.send.set", bus=1, source="main", level=0.7)

    assert mode_result.status == send_result.status == "confirmed"
    assert mixer.writes == [
        ("a.1.matrix", 1),
        ("a.0.matrix", 1),
        ("m.mtx.0.value", 0.7),
        ("m.mtx.1.value", 0.7),
    ]


async def test_matrix_rejects_an_aux_source_already_in_matrix_mode():
    mixer = MixerSimulator(
        {
            **{f"a.{index}.stereoIndex": -1 for index in range(3)},
            "a.0.matrix": 1,
            "a.1.matrix": 1,
            "a.2.matrix": 0,
            **{f"a.{source}.mtx.{bus}.value": 0 for source in range(2) for bus in range(3)},
        }
    )

    result = await mixer.apply("mixer.matrix.send.set", bus=2, source="aux", channel=1, level=0.7)

    assert result.status == "not_sent"
    assert result.data["reason"] == "matrix_source_is_not_aux"
    assert mixer.writes == []


async def test_aux_send_from_fx_needs_no_neighbor_source_topology():
    mixer = MixerSimulator({**_aux_links(), "f.0.aux.0.value": 0, "f.0.aux.1.value": 0})

    result = await mixer.apply("mixer.aux.send.set", source="fx", channel=1, bus=1, level=0.1)

    assert result.status == "confirmed"
    assert mixer.writes == [("f.0.aux.0.value", 0.1), ("f.0.aux.1.value", 0.1)]


async def test_aux_output_readback_detects_topology_change_and_does_not_replay():
    state = {
        **_aux_links(),
        "a.0.mix": 0,
        "a.1.mix": 0,
        "a.0.delay": 0,
        "a.0.link2master": 0,
        "a.1.link2master": 0,
    }
    mixer = MixerSimulator(state, after_write=lambda state: state.update({"a.1.stereoIndex": -1}))

    result = await mixer.apply("mixer.aux.output.set", bus=1, level=0.4, delay_ms=12)

    assert result.status == "unknown"
    assert result.data["reason"] == "readback_mismatch"
    assert dict(mixer.writes) == {"a.0.mix": 0.4, "a.1.mix": 0.4, "a.0.delay": 12}
    assert len(mixer.writes) == 3


async def test_subgroup_vca_assignments_and_automix_groups_use_stock_state_keys():
    mixer = MixerSimulator(
        {
            **_aux_links(),
            "i.0.vca": -1,
            "i.1.vca": -1,
            "i.0.subgroup": 1,
            "i.1.subgroup": 1,
            "v.5.mix": 0,
            "s.5.exclude": 0,
            "i.0.amixgroup": -1,
            "i.1.amixgroup": -1,
            "i.0.amix": 0.5,
            "i.1.amix": 0.5,
            "automix.b.on": 0,
            "automix.time": 0.4,
        }
    )

    calls = [
        ("mixer.group.assignment.set", {"source": "input", "channel": 1, "subgroup": 0, "vca": 6}),
        ("mixer.group.output.set", {"kind": "subgroup", "group": 6, "exclude_from_main": True}),
        ("mixer.group.output.set", {"kind": "vca", "group": 6, "level": 0.75}),
        ("mixer.automix.input.set", {"channel": 1, "group": "b", "weight": 0.6}),
        ("mixer.automix.set", {"b_enabled": True, "response_time": 0.95}),
    ]
    for operation, options in calls:
        assert (await mixer.apply(operation, **options)).status == "confirmed"
    assert dict(mixer.writes) == {
        "i.0.subgroup": -1,
        "i.1.subgroup": -1,
        "i.0.vca": 5,
        "i.1.vca": 5,
        "s.5.exclude": 1,
        "v.5.mix": 0.75,
        "i.0.amixgroup": 1,
        "i.1.amixgroup": 1,
        "i.0.amix": 0.6,
        "i.1.amix": 0.6,
        "automix.b.on": 1,
        "automix.time": 0.95,
    }


async def test_mute_group_changes_only_requested_bit_per_independent_mask():
    previous = (1 << 23) | (1 << 3)
    mixer = MixerSimulator({**_aux_links(), "mgmask": previous, "i.0.mgmask": 4, "i.1.mgmask": 8})

    global_result = await mixer.apply("mixer.mute_group.set", group="fx", active=True)
    member_result = await mixer.apply(
        "mixer.mute_group.membership.set",
        source="input",
        channel=1,
        group=1,
        member=True,
    )
    repeated = await mixer.apply("mixer.mute_group.set", group="fx", active=True)

    assert global_result.status == member_result.status == "confirmed"
    assert repeated.status == "already_set"
    assert mixer.writes == [("mgmask", previous | (1 << 22)), ("i.0.mgmask", 5), ("i.1.mgmask", 9)]


def test_monitoring_profile_and_typed_options():
    keys = monitor_state_keys((1, 24))
    assert {"a.9.matrix", "a.9.stereoIndex", "s.5.exclude", "v.5.mix", "automix.time"} <= keys
    assert {"i.0.amixgroup", "i.23.amixgroup"} <= keys
    assert "i.1.amixgroup" not in keys
    with pytest.raises(ValidationError, match="out of range"):
        OPERATIONS["mixer.aux.send.set"].options(source="line", channel=3, bus=1, level=0.1)
    with pytest.raises(ValidationError, match="no channel number"):
        OPERATIONS["mixer.matrix.send.set"].options(source="main", channel=1, bus=1, level=0.1)
    with pytest.raises(ValidationError, match="boolean"):
        OPERATIONS["mixer.mute_group.set"].options(group=1, active=1)
