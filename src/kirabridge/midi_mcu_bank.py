"""The virtual control surface as Logic sees it: one MCU block and up to three XT blocks.

Every block is its own pair of virtual MIDI ports (a source Logic reads and a destination
Logic writes), because Logic addresses extensions as separate devices. Faders are numbered
globally: block 0 holds 0-7, block 1 holds 8-15, and so on up to 31; 32 is the master
fader of block 0. Callers never need to know the block layout.
"""

from __future__ import annotations

import threading
from typing import Any

from kirabridge import mcu
from kirabridge.coremidi import MidiSystem
from kirabridge.midi_automation import MAX_FADER, Step
from kirabridge.midi_keys import KeyBinding
from kirabridge.midi_poller import MidiPoller

MCU_PORT_NAME = "KiraBridge MCU"
MAX_BLOCKS = 4  # one MCU plus three XT extensions: 32 faders without bank switching
MASTER = MAX_FADER  # global index of the master fader


def close_handle(handle: Any) -> None:
    try:
        if handle.is_port_open():
            handle.close_port()
    except Exception:  # noqa: BLE001 - closing a dead port must not hide the first error
        pass


def block_name(base: str, block: int) -> str:
    return base if block == 0 else f"{base} XT {block}"


class McuDevice:
    """One block: a published source and destination plus its surface state."""

    def __init__(self, system: MidiSystem, poller: MidiPoller, name: str, block: int):
        self.name, self.block = name, block
        self._poller = poller
        self.surface = mcu.McuSurface(
            device_id=mcu.DEVICE_MAIN if block == 0 else mcu.DEVICE_XT,
            serial=mcu.SERIAL if block == 0 else f"KIRABX{block}".encode(),
        )
        self.lock = threading.RLock()
        self.send_errors = 0
        self.last_error: str | None = None
        self._out = system.open_virtual_output(name)
        try:
            self._in = system.open_virtual_input(name, sysex=True)
        except BaseException:
            close_handle(self._out)
            raise
        poller.add(("mcu", name), self._in, self._from_host)

    def _from_host(self, message: list[int]) -> None:
        try:
            with self.lock:
                for reply in self.surface.receive(message):
                    self._out.send_message(reply)
        except Exception as exc:  # noqa: BLE001 - never raise into the native callback thread
            self.send_errors += 1
            self.last_error = f"{type(exc).__name__}: {exc}"

    def send(self, messages: list[list[int]]) -> list[list[int]]:
        with self.lock:
            for message in messages:
                self._out.send_message(message)
        return messages

    def button(self, name: str) -> list[list[int]]:
        with self.lock:
            sent = self.send([mcu.button_message(name, True), mcu.button_message(name, False)])
            self.surface.note_sent_button(name, True)
            return sent

    def fader(self, strip: int, position: float) -> list[list[int]]:
        with self.lock:
            sent = self.send(mcu.fader_messages(strip, position))
            self.surface.note_sent_fader(strip, position)
            return sent

    def fader_step(self, strip: int, step: Step) -> None:
        touch = mcu.BUTTONS[f"fader_touch{strip + 1}"]
        with self.lock:
            if step.kind == "move":
                value = round(step.value * mcu.FADER_MAX)
                self.send([[0xE0 | strip, value & 0x7F, value >> 7]])
                self.surface.note_sent_fader(strip, step.value)
            else:
                self.send([[0x90, touch, 0x7F if step.kind == "touch_on" else 0x00]])

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                **self.surface.snapshot(),
                "name": self.name,
                "block": self.block,
                "device": "mcu" if self.block == 0 else "xt",
                "send_errors": self.send_errors,
                "last_error": self.last_error,
            }

    def close(self) -> None:
        self._poller.remove(("mcu", self.name))
        close_handle(self._in)
        close_handle(self._out)


class KeysPort:
    """A source-only virtual port for learned keys, kept apart from the MCU notes."""

    def __init__(self, system: MidiSystem, name: str):
        self.name = name
        self.lock = threading.Lock()
        self._out = system.open_virtual_output(name)

    def send(self, message: list[int]) -> None:
        with self.lock:
            self._out.send_message(message)

    def close(self) -> None:
        close_handle(self._out)


class McuBank:
    def __init__(self, system: MidiSystem, poller: MidiPoller, base: str, blocks: int):
        if type(blocks) is not int or not 1 <= blocks <= MAX_BLOCKS:
            raise ValueError(f"MCU blocks must be a whole number from 1 to {MAX_BLOCKS}")
        self.base, self.devices = base, []
        self.keys: KeysPort | None = None
        try:
            for block in range(blocks):
                self.devices.append(McuDevice(system, poller, block_name(base, block), block))
            self.keys = KeysPort(system, f"{base} Keys")
        except BaseException:
            self.close()
            raise

    @property
    def fader_count(self) -> int:
        return len(self.devices) * mcu.STRIPS

    def target(self, fader: int) -> tuple[McuDevice, int]:
        """Block and strip behind a global fader number."""
        if type(fader) is not int or not 0 <= fader <= MASTER:
            raise ValueError("Fader must be an integer from 0 to 31, or 32 for master")
        if fader == MASTER:
            return self.devices[0], mcu.STRIPS
        if fader >= self.fader_count:
            raise ValueError(
                f"Fader {fader} needs block {fader // mcu.STRIPS}; only "
                f"{len(self.devices)} block(s) are running"
            )
        return self.devices[fader // mcu.STRIPS], fader % mcu.STRIPS

    def check_faders(self, faders: list[int]) -> None:
        for fader in faders:
            self.target(fader)

    def act(self, action: str, **a: Any) -> list[list[int]]:
        if action == "button":
            block = a.get("block", 0)
            if type(block) is not int or not 0 <= block < len(self.devices):
                raise ValueError(f"MCU block {block!r} is not running")
            return self.devices[block].button(a["name"])
        if action == "fader":
            device, strip = self.target(a["fader"])
            return device.fader(strip, a["position"])
        if action == "vpot":
            device, strip = self.target(a["fader"])
            if strip >= mcu.STRIPS:
                raise ValueError("The master fader has no V-Pot")
            return device.send([mcu.vpot_message(strip, a["delta"])])
        if action == "jog":
            return self.devices[0].send([mcu.jog_message(a["delta"])])
        raise ValueError(f"Unknown MCU action {action!r}")

    def step(self, step: Step) -> None:
        device, strip = self.target(step.fader)
        device.fader_step(strip, step)

    def release(self, fader: int) -> None:
        device, strip = self.target(fader)
        device.fader_step(strip, Step(0, fader, "touch_off"))

    def press_key(self, binding: KeyBinding) -> dict[str, Any]:
        port, press = binding.messages(True)
        _, lift = binding.messages(False)
        if port == "mcu":
            self.devices[0].button(binding.button)
        else:
            self.keys.send(press)
            self.keys.send(lift)
        return {"state": "sent", "port": port, "messages": [press, lift]}

    def faders(self) -> list[dict[str, Any]]:
        """Every fader by global number: what was sent and what Logic reported, apart."""
        rows = []
        for device in self.devices:
            snap = device.snapshot()
            for strip in range(mcu.STRIPS):
                rows.append(
                    {
                        "fader": device.block * mcu.STRIPS + strip,
                        **snap["feedback"]["faders"][strip],
                    }
                )
        master = self.devices[0].snapshot()["feedback"]["faders"][mcu.STRIPS]
        return [*rows, {"fader": MASTER, **master}]

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.base,
            "blocks": [device.snapshot() for device in self.devices],
            "block_count": len(self.devices),
            "fader_count": self.fader_count,
            "keys_port": None if self.keys is None else self.keys.name,
            "faders": self.faders(),
        }

    def close(self) -> None:
        if self.keys is not None:
            self.keys.close()
        for device in self.devices:
            device.close()
