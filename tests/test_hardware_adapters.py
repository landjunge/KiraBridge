import argparse
import asyncio
import json
import sys
from http import HTTPStatus

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from websockets.asyncio.server import serve

from kirabridge.hardware import cli
from kirabridge.hardware.registry import (
    HardwareAdapter,
    HardwareObservation,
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
