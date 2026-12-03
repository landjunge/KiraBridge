from contextlib import asynccontextmanager

import pytest
from pydantic import ValidationError
from websockets.asyncio.server import serve

from kirabridge.hardware.ui24r_processing import PROCESSING_OPERATIONS, processing_state_keys
from kirabridge.hardware.ui24r_protocol import setting_frame

OPERATIONS = {operation.id: operation for operation in PROCESSING_OPERATIONS}


@asynccontextmanager
async def simulated_mixer(state, *, drop=None):
    state = dict(state)
    writes = []
    snapshots = []

    async def mixer(socket):
        snapshots.append(dict(state))
        await socket.send(
            "3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24\n"
            + "\n".join(setting_frame(key, value)[4:] for key, value in state.items())
        )
        async for message in socket:
            if message == "3:::ALIVE":
                continue
            command, key, raw = message[4:].split("^", 2)
            value = raw if command == "SETS" else float(raw)
            writes.append((key, value))
            if (key, value) != drop:
                state[key] = value

    async with serve(mixer, "127.0.0.1", 0) as server:
        yield f"127.0.0.1:{server.sockets[0].getsockname()[1]}", writes, snapshots


async def write(operation, target, **options):
    return await OPERATIONS[operation].write(target, {"timeout": 0.3, **options})


async def test_eq_band_converts_units_updates_both_link_legs_and_marks_presets():
    baseline = {
        f"i.{index}.{field}": value
        for index in range(2)
        for field, value in {
            "stereoIndex": index,
            "eq.b2.freq": 0.5,
            "eq.b2.q": 0.4,
            "eq.b2.gain": 0.5,
            "eq.prmod": 0,
            "eq.prname": "Original",
        }.items()
    }
    async with simulated_mixer(baseline) as (target, writes, snapshots):
        result = await write(
            "mixer.input.eq.band.set",
            target,
            channel=1,
            band=2,
            frequency_hz=1000,
            q=1,
            gain_db=6,
        )

    assert result.status == "confirmed"
    assert len(snapshots) == 2
    assert len(writes) == 8
    for index in range(2):
        prefix = f"i.{index}"
        final = snapshots[1]
        assert final[f"{prefix}.eq.b2.freq"] == pytest.approx(0.5584347738)
        assert final[f"{prefix}.eq.b2.q"] == pytest.approx(0.5252185347)
        assert final[f"{prefix}.eq.b2.gain"] == pytest.approx(0.65)
        assert final[f"{prefix}.eq.prmod"] == 1
        assert final[f"{prefix}.eq.prname"] == "Original"


async def test_input_noop_keeps_preset_marker_and_topology_mismatch_prevents_write():
    baseline = {
        "i.0.stereoIndex": -1,
        "i.1.stereoIndex": -1,
        "i.0.eq.b1.gain": 0.5,
        "i.1.eq.b1.gain": 0.5,
        "i.0.eq.prmod": 0,
        "i.1.eq.prmod": 0,
    }
    async with simulated_mixer(baseline) as (target, writes, snapshots):
        result = await write("mixer.input.eq.band.set", target, channel=1, band=1, gain_db=0)

    assert result.status == "already_set"
    assert not writes
    assert len(snapshots) == 1

    baseline["i.0.stereoIndex"] = 0
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write("mixer.input.eq.band.set", target, channel=1, band=1, gain_db=4)

    assert result.status == "not_sent"
    assert result.data["reason"] == "invalid_stereo_topology"
    assert not writes


@pytest.mark.parametrize(
    ("operation", "options", "expected"),
    [
        (
            "mixer.input.eq.filter.set",
            {"filter": "lpf", "frequency_hz": 22_050, "slope_db_per_octave": 24},
            {"eq.lpf.freq": 1.0, "eq.lpf.slope": 1, "eq.prmod": 1},
        ),
        (
            "mixer.input.dynamics.set",
            {"threshold_db": -18, "ratio": 4, "attack_ms": 400, "makeup_gain_db": 0},
            {
                "dyn.threshold": 0.75,
                "dyn.ratio": 0.25,
                "dyn.attack": 1.0,
                "dyn.outgain": 1 / 3,
                "dyn.prmod": 1,
            },
        ),
        (
            "mixer.input.gate.set",
            {"depth_db": -30, "release_ms": 2000, "hold_ms": 2000},
            {"gate.depth": 0.5, "gate.release": 1.0, "gate.hold": 1.0, "gate.prmod": 1},
        ),
        (
            "mixer.input.deesser.set",
            {"enabled": True, "frequency_hz": 15_000, "ratio": "limiter"},
            {"deesser.enabled": 1, "deesser.freq": 1.0, "deesser.ratio": 0.0},
        ),
    ],
)
async def test_channel_processing_wire_parameters(operation, options, expected):
    baseline = {"i.0.stereoIndex": -1, "i.1.stereoIndex": -1}
    baseline.update({f"i.{index}.{field}": 0.125 for index in range(2) for field in expected})
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write(operation, target, channel=1, **options)

    assert result.status == "confirmed"
    assert dict(writes) == {
        f"i.0.{field}": pytest.approx(value) for field, value in expected.items()
    }


@pytest.mark.parametrize(
    ("operation", "options"),
    [
        ("mixer.input.eq.band.set", {"channel": 1, "band": 5, "gain_db": 0}),
        ("mixer.input.eq.filter.set", {"channel": 1, "filter": "hpf", "frequency_hz": 5000}),
        ("mixer.input.dynamics.set", {"channel": 1}),
        ("mixer.input.dynamics.set", {"channel": 1, "ratio": float("inf")}),
        ("mixer.input.gate.set", {"channel": 1, "release_ms": 4}),
        ("mixer.fx.type.set", {"slot": 1, "effect": "delay"}),
        ("mixer.fx.send.set", {"slot": 2, "source": "line", "channel": 3, "level": 0.1}),
        ("mixer.fx.send.set", {"slot": 1, "source": "subgroup", "channel": 7, "muted": True}),
        ("mixer.fx.return.set", {"slot": 5, "pan": 0.2}),
        ("mixer.fx.parameters.set", {"slot": 3, "effect": "chorus", "par4": 0.2}),
        ("mixer.fx.bpm.set", {"slot": 2, "bpm": 401}),
        ("mixer.afs.bus.set", {"bus": 11, "enabled": True}),
    ],
)
async def test_invalid_operation_options_fail_before_transport(operation, options):
    with pytest.raises(ValidationError):
        await write(operation, "not a valid target", **options)


def _delay_slot(bypass=0):
    return {
        "f.2.fxtype": 1,
        "f.2.bpm": 132,
        "f.2.bypass": bypass,
        "f.2.prmod": 1,
        "f.2.prname": "Old Delay",
        **{f"f.2.par{index}": 0.25 for index in range(1, 7)},
    }


@pytest.mark.parametrize(("source", "stem"), [("input", "i"), ("line", "l"), ("player", "p")])
async def test_fx_send_mirrors_linked_sources(source, stem):
    baseline = {
        f"{stem}.{index}.{key}": value
        for index in range(2)
        for key, value in {
            "stereoIndex": index,
            "fx.3.value": 0.3,
            "fx.3.mute": 0,
            "fx.3.post": 1,
        }.items()
    }
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write(
            "mixer.fx.send.set",
            target,
            slot=4,
            source=source,
            channel=1,
            level=0.25,
            muted=True,
            post_fader=False,
        )

    assert result.status == "confirmed"
    assert writes == [
        (f"{stem}.{index}.fx.3.{key}", value)
        for index in range(2)
        for key, value in {"value": 0.25, "mute": 1, "post": 0}.items()
    ]


async def test_fx_subgroup_send_writes_one_inherently_stereo_strip():
    baseline = {"s.5.fx.0.value": 0.0, "s.4.fx.0.value": 0.8}
    async with simulated_mixer(baseline) as (target, writes, snapshots):
        result = await write(
            "mixer.fx.send.set",
            target,
            slot=1,
            source="subgroup",
            channel=6,
            level=0.2,
        )

    assert result.status == "confirmed"
    assert writes == [("s.5.fx.0.value", 0.2)]
    assert snapshots[-1]["s.4.fx.0.value"] == 0.8


async def test_fx_return_writes_fader_and_rounded_pan_to_the_selected_strip():
    baseline = {"f.1.mix": 0.3, "f.1.pan": 0.5}
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write("mixer.fx.return.set", target, slot=2, level=0.75, pan=0.37761)

    assert result.status == "confirmed"
    assert writes == [("f.1.mix", 0.75), ("f.1.pan", 0.378)]


def _fx_return_mute_baseline(*, mask=0, vca=-1):
    return {
        "mgmask": mask,
        "f.1.mgmask": 0,
        "f.1.forceunmute": 0,
        "f.1.mute": 0,
        "f.1.vca": vca,
        **{
            f"v.{index}.{key}": 0 for index in range(6) for key in ("mute", "mgmask", "forceunmute")
        },
    }


async def test_fx_mute_group_override_leaves_group_and_local_mute_intact():
    async with simulated_mixer(_fx_return_mute_baseline(mask=1 << 22)) as (
        target,
        writes,
        snapshots,
    ):
        unmute = await write("mixer.fx.return.set", target, slot=2, muted=False)
        mute = await write("mixer.fx.return.set", target, slot=2, muted=True)

    assert unmute.status == mute.status == "confirmed"
    assert writes == [("f.1.forceunmute", 1), ("f.1.forceunmute", 0)]
    assert snapshots[-1]["mgmask"] == 1 << 22
    assert snapshots[-1]["f.1.mute"] == 0


async def test_fx_return_follows_vca_mute_and_disables_override_on_explicit_local_mute():
    baseline = _fx_return_mute_baseline(vca=1)
    baseline["v.1.mute"] = 1
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write("mixer.fx.return.set", target, slot=2, muted=False)
    assert result.status == "confirmed"
    assert writes == [("f.1.forceunmute", 1)]

    baseline["v.1.mute"] = 0
    baseline["f.1.forceunmute"] = 1
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write("mixer.fx.return.set", target, slot=2, muted=True)
    assert result.status == "confirmed"
    assert writes == [("f.1.mute", 1), ("f.1.forceunmute", 0)]


@pytest.mark.parametrize("multiple", [0, 1])
async def test_fx_return_solo_uses_current_solo_mode(multiple):
    baseline = {
        f"{stem}.{index}.solo": 0
        for stem, count in (("i", 24), ("l", 2), ("p", 2), ("f", 4), ("s", 6), ("a", 10))
        for index in range(count)
    }
    baseline.update({"settings.multiplesolo": multiple, "i.4.solo": 1, "v.0.solo": 1})
    async with simulated_mixer(baseline) as (target, writes, snapshots):
        result = await write("mixer.fx.return.set", target, slot=2, solo=True)

    assert result.status == "confirmed"
    expected = [("f.1.solo", 1)] if multiple else [("i.4.solo", 0), ("f.1.solo", 1)]
    assert writes == expected
    assert snapshots[-1]["v.0.solo"] == 1


@pytest.mark.parametrize("bypass", [0, 1])
async def test_fx_type_uses_stock_sequence_and_retains_bpm_and_bypass(bypass):
    async with simulated_mixer(_delay_slot(bypass)) as (target, writes, snapshots):
        result = await write("mixer.fx.type.set", target, slot=3, effect="chorus")

    assert result.status == "confirmed"
    expected = [
        ("f.2.fxtype", -1),
        ("f.2.prmod", 0),
        ("f.2.prname", ""),
        *[
            (f"f.2.par{index}", value)
            for index, value in enumerate((0.4, 0.5, 1.0, 0.0, 0.0, 0.0), 1)
        ],
        ("f.2.fxtype", 2),
    ]
    if bypass == 0:
        expected = [("f.2.bypass", 1), *expected, ("f.2.bypass", 0)]
        assert len(snapshots) == 4
        assert snapshots[1]["f.2.bypass"] == snapshots[2]["f.2.bypass"] == 1
    else:
        assert len(snapshots) == 2
    assert writes == expected
    assert snapshots[-1]["f.2.bpm"] == 132
    assert snapshots[-1]["f.2.bypass"] == bypass


async def test_fx_partial_type_change_remains_unknown_after_fresh_readback():
    async with simulated_mixer(_delay_slot(), drop=("f.2.fxtype", 2)) as (
        target,
        writes,
        snapshots,
    ):
        result = await write("mixer.fx.type.set", target, slot=3, effect="chorus")

    assert result.status == "unknown"
    assert result.data["reason"] == "readback_mismatch"
    assert result.data["observed"]["f.2.fxtype"] == -1
    assert result.data["observed"]["f.2.bypass"] == 1
    assert ("f.2.bypass", 0) not in writes
    assert writes.count(("f.2.fxtype", 2)) == 1
    assert len(snapshots) == 2


async def test_fx_parameter_requires_matching_live_effect_type():
    async with simulated_mixer(_delay_slot()) as (target, writes, _):
        result = await write(
            "mixer.fx.parameters.set",
            target,
            slot=3,
            effect="chorus",
            par3=0.25,
        )
        assert result.status == "not_sent"
        assert result.data["reason"] == "unexpected_fx_type"
        assert not writes

        result = await write("mixer.fx.bpm.set", target, slot=3, bpm=140)

    assert result.status == "confirmed"
    assert writes == [("f.2.bpm", 140)]


async def test_afs_uses_global_enable_and_lock_retains_filter_mode():
    baseline = {
        "afs.enabled": 0,
        "a.9.afs.enabled": 0,
        "a.9.afs.logic": 1,
        "a.9.afs.fmode": 1,
        "a.9.afs.sensitivity": 0.5,
    }
    async with simulated_mixer(baseline) as (target, writes, _):
        result = await write("mixer.afs.bus.set", target, bus=10, enabled=True)
        assert result.status == "not_sent"
        assert result.data["reason"] == "afs_globally_disabled"
        assert not writes
        assert (await write("mixer.afs.global.set", target, enabled=True)).status == "confirmed"
        result = await write(
            "mixer.afs.bus.set",
            target,
            bus=10,
            enabled=True,
            mode="lock",
            sensitivity_db=3,
        )

    assert result.status == "confirmed"
    assert result.data["observed"]["a.9.afs.fmode"] == 1
    assert writes == [
        ("afs.enabled", 1),
        ("a.9.afs.enabled", 1),
        ("a.9.afs.sensitivity", 0.75),
        ("a.9.afs.logic", 0),
    ]


def test_processing_state_selects_only_requested_input_channels_and_bounded_fx_afs():
    keys = processing_state_keys((2, 24))
    assert len(set(keys)) == len(keys)
    assert {key.split(".", 2)[1] for key in keys if key.startswith("i.")} == {"1", "23"}
    assert "i.1.eq.b4.freq" in keys
    assert "i.1.eq.b5.freq" not in keys
    assert {"f.3.par6", "afs.enabled", "m.afs.eq.11", "a.9.afs.eq.11"} <= set(keys)
    assert {"i.1.fx.0.value", "i.23.fx.3.post", "l.1.fx.0.mute", "p.1.fx.0.value"} <= set(keys)
    assert {"s.5.fx.3.value", "f.3.mix", "f.3.mute", "f.3.solo", "f.3.pan"} <= set(keys)
    assert "s.5.stereoIndex" not in keys
    assert "a.10.afs.eq.11" not in keys
