import argparse
import asyncio
import json
import sys
from contextlib import suppress
from http import HTTPStatus

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from kirabridge.hardware import cli
from kirabridge.hardware.registry import (
    HardwareAdapter,
    HardwareObservation,
    HardwareWriteOperation,
    build_registry,
    registered_adapters,
)


async def _hardware_cli(*args):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "kirabridge.cli",
        "hardware",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=12)
    assert not stderr, stderr.decode()
    return process.returncode, json.loads(stdout)


async def test_hardware_cli_lists_adapter_with_read_schema():
    code, result = await _hardware_cli("list")
    assert code == 0
    adapter = next(adapter for adapter in result["adapters"] if adapter["id"] == "soundcraft-ui24r")
    assert adapter["transport"] == "websocket"
    assert "mixer.input.mute.read" in adapter["capabilities"]
    assert adapter["read_options"]["properties"]["channels"]["items"]["maximum"] == 24
    mute = next(op for op in adapter["write_operations"] if op["id"] == "mixer.input.mute.set")
    assert mute["options"]["properties"]["muted"]["type"] == "boolean"


async def test_another_adapter_uses_its_own_target_shape_and_options(monkeypatch):
    class MidiReadOptions(BaseModel):
        model_config = ConfigDict(extra="forbid")

        bank: int

    observed = []

    async def read_midi(target, options):
        observed.append((target, options.bank))
        return HardwareObservation(
            status="ready", data={"current_bank": options.bank, "adapter": "ignored"}
        )

    adapter = HardwareAdapter(
        id="test-midi",
        name="Independent MIDI test adapter",
        transport="midi",
        capabilities=("midi.bank.read",),
        read_options=MidiReadOptions,
        reader=read_midi,
    )
    builtin = registered_adapters()
    with pytest.raises(ValueError, match="duplicate hardware adapter ID"):
        build_registry((adapter, adapter))
    monkeypatch.setattr(
        cli, "registered_adapters", lambda: build_registry((*builtin.values(), adapter))
    )
    parser = argparse.ArgumentParser()
    cli.configure_parser(parser)
    rows = (await cli.execute(parser.parse_args(["list"])))["adapters"]
    assert {row["id"] for row in rows} == {*builtin, adapter.id}

    args = parser.parse_args(["read", "test-midi", "midi://usb/port-2", "--options", '{"bank":2}'])
    assert await cli.execute(args) == {"adapter": "test-midi", "status": "ready", "current_bank": 2}
    assert observed == [("midi://usb/port-2", 2)]

    args.options = '{"channels":[1]}'
    with pytest.raises(ValidationError):
        await cli.execute(args)
    assert observed == [("midi://usb/port-2", 2)]


async def test_hardware_cli_reads_a_real_websocket_session():
    outgoing = []

    async def mixer(socket):
        await socket.send("1::")
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        await socket.send("3:::SETD^i.0.mix^0.45\nSETD^i.0.mute^0")
        outgoing.append(await asyncio.wait_for(socket.recv(), timeout=3))
        await socket.send("3:::SETD^i.23.mix^0.7\nSETD^i.23.mute^1")
        async for message in socket:
            outgoing.append(message)

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        code, result = await _hardware_cli(
            "read", "soundcraft-ui24r", f"127.0.0.1:{port}", "--options", '{"channels":[1,24]}'
        )

    assert code == 0
    assert result["adapter"] == "soundcraft-ui24r"
    assert result["status"] == "ready"
    assert result["observed_identity"]["firmware"] == "3.3.8293-ui24"
    assert result["channels"] == {
        "1": {"fader_normalized": 0.45, "mute": False},
        "24": {"fader_normalized": 0.7, "mute": True},
    }
    assert outgoing == ["3:::ALIVE"]


async def test_ui24r_read_returns_unconfirmed_values_for_an_unknown_profile():
    async def mixer(socket):
        await socket.send("3:::SETD^i.0.mix^0.45\nSETD^i.0.mute^1")
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.6.8341-ui24")
        await socket.wait_closed()

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = registered_adapters()["soundcraft-ui24r"]
        result = await adapter.read(f"127.0.0.1:{port}", {"channels": [1]})

    assert result.status == "unsupported_identity"
    assert result.data["observed_identity"]["firmware"] == "3.6.8341-ui24"
    assert result.data["channels"] == {"1": {"fader_normalized": None, "mute": None}}


async def test_ui24r_adapter_does_not_follow_a_redirect_to_another_device():
    redirected_connections = []

    async def second_device(socket):
        redirected_connections.append(socket)

    def redirect(connection, request):
        response = connection.respond(HTTPStatus.FOUND, "Try another server")
        response.headers["Location"] = destination
        return response

    async def unexpected_upgrade(socket):
        pytest.fail("the redirect server must not upgrade")

    async with serve(second_device, "127.0.0.1", 0) as other:
        destination = f"ws://127.0.0.1:{other.sockets[0].getsockname()[1]}"
        async with serve(unexpected_upgrade, "127.0.0.1", 0, process_request=redirect) as first:
            port = first.sockets[0].getsockname()[1]
            adapter = registered_adapters()["soundcraft-ui24r"]
            result = await adapter.read(f"127.0.0.1:{port}", {"channels": [1]})

    assert result.status == "disconnected"
    assert result.data["end_reason"] == "connection_error"
    assert not redirected_connections


async def test_another_adapter_registers_and_validates_its_own_write_operation(monkeypatch):
    class PresetOptions(BaseModel):
        model_config = ConfigDict(extra="forbid")

        preset: int

    observed = []

    async def read_device(target, options):
        pytest.fail("the writer is a separate operation")

    async def recall(target, options):
        observed.append((target, options.preset))
        return HardwareObservation("confirmed", {"preset": options.preset})

    op = HardwareWriteOperation("preset.recall", "Recall preset", PresetOptions, recall)
    adapter = HardwareAdapter(
        "test-midi", "MIDI test adapter", "midi", ("preset.recall",), BaseModel, read_device, (op,)
    )
    monkeypatch.setattr(cli, "registered_adapters", lambda: build_registry((adapter,)))
    parser = argparse.ArgumentParser()
    cli.configure_parser(parser)
    args = parser.parse_args(
        ["write", "test-midi", "midi://port-1", "preset.recall", "--options", '{"preset":4}']
    )
    assert await cli.execute(args) == {
        "adapter": "test-midi",
        "operation": "preset.recall",
        "status": "confirmed",
        "preset": 4,
    }
    args.options = '{"channel":4,"muted":true}'
    with pytest.raises(ValidationError):
        await cli.execute(args)
    assert observed == [("midi://port-1", 4)]


async def _write_mute(port, muted):
    return await _hardware_cli(
        "write",
        "soundcraft-ui24r",
        f"127.0.0.1:{port}",
        "mixer.input.mute.set",
        "--options",
        json.dumps({"channel": 24, "muted": muted, "timeout": 1}),
    )


async def test_hardware_cli_checks_mute_and_restore_on_new_sessions():
    muted = False
    connections = []

    async def mixer(socket):
        nonlocal muted
        sent = []
        connections.append(sent)
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        await socket.send(f"3:::SETD^i.23.stereoIndex^-1\nSETD^i.23.mute^{int(muted)}")
        async for message in socket:
            sent.append(message)
            if message == "3:::SETD^i.23.mute^1":
                muted = True
            elif message == "3:::SETD^i.23.mute^0":
                muted = False

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        code, result = await _write_mute(port, True)
        assert code == 0
        assert result["status"] == "confirmed"
        assert result["previous_muted"] is False
        assert result["muted"] is True

        code, result = await _write_mute(port, False)
        assert code == 0
        assert result["status"] == "confirmed"
        assert result["previous_muted"] is True
        assert result["muted"] is False

    assert muted is False
    assert connections == [["3:::SETD^i.23.mute^1"], [], ["3:::SETD^i.23.mute^0"], []]


@pytest.mark.parametrize(
    ("parameters", "expected_status", "expected_reason"),
    [
        ("SETD^i.23.mute^1\nSETD^i.23.stereoIndex^-1", "already_set", None),
        ("SETD^i.23.mute^0\nSETD^i.23.stereoIndex^0", "not_sent", "stereo_linked"),
        ("SETD^i.23.mute^0", "not_sent", "observation_timeout"),
    ],
)
async def test_ui24r_write_stays_idle_without_an_independent_input_change(
    parameters, expected_status, expected_reason
):
    outgoing = []

    async def mixer(socket):
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        await socket.send(f"3:::{parameters}")
        async for message in socket:
            outgoing.append(message)

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        operation = registered_adapters()["soundcraft-ui24r"].write_operations[0]
        result = await operation.write(
            f"127.0.0.1:{port}", {"channel": 24, "muted": True, "timeout": 0.5}
        )

    assert result.status == expected_status
    assert result.data.get("reason") == expected_reason
    assert outgoing == []


async def test_ui24r_write_ignores_local_echo_and_reports_unknown_on_readback_mismatch():
    connections = []

    async def mixer(socket):
        seen = []
        connections.append(seen)
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        await socket.send("3:::SETD^i.23.stereoIndex^-1\nSETD^i.23.mute^0")
        async for message in socket:
            seen.append(message)
            with suppress(ConnectionClosed):
                await socket.send(message)

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        code, result = await _write_mute(port, True)

    assert code == 3
    assert result["status"] == "unknown"
    assert result["reason"] == "readback_mismatch"
    assert result["muted"] is False
    assert connections == [["3:::SETD^i.23.mute^1"], []]


@pytest.mark.parametrize("ignored_index", [None, 23])
async def test_ui24r_sets_and_verifies_twenty_four_input_faders(ignored_index):
    levels = [0.0] * 24
    frames = []

    async def mixer(socket):
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        fields = [
            f"SETD^i.{index}.mix^{level}\nSETD^i.{index}.stereoIndex^-1"
            for index, level in enumerate(levels)
        ]
        await socket.send("3:::" + "\n".join(fields))
        async for message in socket:
            frames.append(message)
            key, value = message.removeprefix("3:::SETD^").split("^", 1)
            index = int(key.split(".")[1])
            if index != ignored_index:
                levels[index] = float(value)

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        code, result = await _hardware_cli(
            "write",
            "soundcraft-ui24r",
            f"127.0.0.1:{port}",
            "mixer.input.fader.set",
            "--options",
            json.dumps({"channels": list(range(1, 25)), "level": 0.3}),
        )

    assert code == (0 if ignored_index is None else 3)
    assert result["status"] == ("confirmed" if ignored_index is None else "unknown")
    assert result["observed_levels"] == {
        str(index + 1): value for index, value in enumerate(levels)
    }
    assert frames == [f"3:::SETD^i.{index}.mix^0.3" for index in range(24)]


async def test_ui24r_fader_does_not_change_an_unselected_stereo_partner():
    frames = []

    async def mixer(socket):
        await socket.send("3:::SETS^model^ui24\nSETS^firmware^3.3.8293-ui24")
        await socket.send("3:::SETD^i.0.stereoIndex^0\nSETD^i.0.mix^0")
        async for message in socket:
            frames.append(message)

    async with serve(mixer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        adapter = registered_adapters()["soundcraft-ui24r"]
        operation = next(op for op in adapter.write_operations if op.id == "mixer.input.fader.set")
        result = await operation.write(f"127.0.0.1:{port}", {"channels": [1], "level": 0.3})

    assert result.status == "not_sent"
    assert result.data["reason"] == "stereo_partner_outside_selection"
    assert not frames
