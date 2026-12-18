"""Long-lived MIDI runtime: the router's open ports and the virtual MCU surface.

`midi_router` and `mcu` decide what to do with a message; this module owns the open
ports and threads. RtMidi calls input callbacks on its own native thread, so all shared
state sits behind one lock and callbacks never raise. Rules and the MCU choice persist in
`<state>/midi/runtime.json` so the same configuration returns after a bridge restart.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kirabridge.coremidi import MidiSystem
from kirabridge.mcu import McuSurface, button_message, fader_messages, jog_message, vpot_message
from kirabridge.midi_router import MidiRouter, RouteRule

MCU_PORT_NAME = "KiraBridge MCU"
STATE_VERSION = 1


class McuDevice:
    """The virtual surface: one published source and one published destination."""

    def __init__(self, system: MidiSystem, name: str, surface: McuSurface | None = None):
        self.name = name
        self.surface = surface or McuSurface()
        self.lock = threading.RLock()
        self.send_errors = 0
        self.last_error: str | None = None
        self._out = system.open_virtual_output(name)
        try:
            self._in = system.open_virtual_input(name, self._from_host, sysex=True)
        except BaseException:
            self._close(self._out)
            raise

    @staticmethod
    def _close(handle: Any) -> None:
        try:
            if handle.is_port_open():
                handle.close_port()
        except Exception:  # noqa: BLE001 - closing a dead port must not hide the first error
            pass

    def _from_host(self, event: Any, data: Any = None) -> None:
        try:
            with self.lock:
                replies = self.surface.receive(list(event[0]))
                for reply in replies:
                    self._out.send_message(reply)
        except Exception as exc:  # noqa: BLE001 - never raise into the native callback thread
            self.send_errors += 1
            self.last_error = f"{type(exc).__name__}: {exc}"

    def send(self, messages: list[list[int]]) -> list[list[int]]:
        with self.lock:
            for message in messages:
                self._out.send_message(message)
        return messages

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                **self.surface.snapshot(),
                "name": self.name,
                "send_errors": self.send_errors,
                "last_error": self.last_error,
            }

    def close(self) -> None:
        self._close(self._in)
        self._close(self._out)


class MidiRuntime:
    """Rules, open router ports and the optional MCU device behind one lock."""

    def __init__(self, system_factory: Callable[[], MidiSystem], state_file: Path | None = None):
        self._system_factory = system_factory
        self._state_file = state_file
        self._lock = threading.RLock()
        self.router = MidiRouter()
        self._inputs: dict[str, Any] = {}
        self._outputs: dict[str, Any] = {}
        self._problems: dict[str, str] = {}
        # Immutable snapshot read by native callback threads without taking the lock:
        # closing a port can wait for a running callback, so a callback must never wait for us.
        self._routes: dict[str, tuple[tuple[RouteRule, Any, Any], ...]] = {}
        self._mcu_wanted: str | None = None
        self.mcu: McuDevice | None = None
        self.mcu_error: str | None = None
        self.started = False
        self.load_error: str | None = None

    # ---- persistence -------------------------------------------------------------------
    def load(self) -> None:
        if self._state_file is None or not self._state_file.exists():
            return
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            if data.get("version") != STATE_VERSION:
                raise ValueError("unsupported MIDI runtime state version")
            rules = [RouteRule.from_dict(item) for item in data.get("rules", [])]
            mcu = data.get("mcu")
            if mcu is not None and not (isinstance(mcu, str) and 0 < len(mcu) <= 64):
                raise ValueError("invalid MCU port name")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            # Keep the unreadable file untouched; the user can repair or remove it.
            self.load_error = f"{type(exc).__name__}: {exc}"
            return
        with self._lock:
            for rule in rules:
                self.router.set(rule)
            self._mcu_wanted = mcu

    def _save(self) -> None:
        if self._state_file is None:
            return
        data = {
            "version": STATE_VERSION,
            "rules": [r.to_dict() for r in self.router.rules.values()],
            "mcu": self._mcu_wanted,
        }
        self._state_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self._state_file.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        os.replace(temporary, self._state_file)

    # ---- lifecycle ---------------------------------------------------------------------
    def start(self) -> dict[str, Any]:
        """Restore persisted configuration. Failures are recorded, never raised."""
        with self._lock:
            self.load()
            self.started = True
            if self.router.rules or self._mcu_wanted:
                self._sync()
                if self._mcu_wanted:
                    self._open_mcu(self._mcu_wanted)
            return self.status()

    def stop(self) -> None:
        with self._lock:
            self.started = False
            self._close_all()
            self._close_mcu()

    def _close_all(self) -> None:
        self._routes = {}
        for handle in (*self._inputs.values(), *self._outputs.values()):
            McuDevice._close(handle)
        self._inputs.clear()
        self._outputs.clear()

    def _close_mcu(self) -> None:
        if self.mcu is not None:
            self.mcu.close()
            self.mcu = None

    # ---- router ------------------------------------------------------------------------
    def _sync(self) -> None:
        """Open exactly the ports the enabled rules need; close the rest."""
        wanted_in = {r.source for r in self.router.rules.values() if r.enabled}
        wanted_out = {r.target for r in self.router.rules.values() if r.enabled}
        for name in set(self._inputs) - wanted_in:
            McuDevice._close(self._inputs.pop(name))
        for name in set(self._outputs) - wanted_out:
            McuDevice._close(self._outputs.pop(name))
        problems: dict[str, str] = {}
        try:
            system = self._system_factory()
        except Exception as exc:  # noqa: BLE001 - e.g. python-rtmidi is not installed
            self._problems = {"backend": f"{type(exc).__name__}: {exc}"}
            self._publish()
            return
        for name in sorted(wanted_in - set(self._inputs)):
            try:
                self._inputs[name] = system.open_input(name, self._input_callback(name))
            except Exception as exc:  # noqa: BLE001
                problems[f"input:{name}"] = f"{type(exc).__name__}: {exc}"
        for name in sorted(wanted_out - set(self._outputs)):
            try:
                self._outputs[name] = system.open_output(name)
            except Exception as exc:  # noqa: BLE001
                problems[f"output:{name}"] = f"{type(exc).__name__}: {exc}"
        self._problems = problems
        self._publish()

    def _publish(self) -> None:
        table: dict[str, list[tuple[RouteRule, Any, Any]]] = {}
        for rule in self.router.rules.values():
            if rule.enabled:
                table.setdefault(rule.source, []).append(
                    (rule, self._outputs.get(rule.target), self.router.stats[rule.id])
                )
        self._routes = {source: tuple(items) for source, items in table.items()}

    def _input_callback(self, source: str) -> Callable[[Any, Any], None]:
        def callback(event: Any, data: Any = None) -> None:
            self.dispatch(source, list(event[0]))

        return callback

    def dispatch(self, source: str, message: list[int]) -> None:
        """Route one incoming message; send errors are counted per rule, never raised."""
        try:
            for rule, output, stats in self._routes.get(source, ()):
                forwarded = rule.apply(message)
                if forwarded is None:
                    stats.filtered += 1
                    continue
                try:
                    if output is None:
                        raise RuntimeError(f"output {rule.target!r} is not open")
                    output.send_message(forwarded)
                    stats.forwarded += 1
                except Exception as exc:  # noqa: BLE001
                    stats.errors += 1
                    stats.last_error = f"{type(exc).__name__}: {exc}"
        except Exception:  # noqa: BLE001 - last line of defense for the native thread
            pass

    def set_rule(self, rule: RouteRule) -> dict[str, Any]:
        with self._lock:
            previous = self.router.rules.get(rule.id)
            self.router.set(rule)
            try:
                self._save()
            except BaseException:
                if previous is None:
                    self.router.remove(rule.id)
                else:
                    self.router.set(previous)
                raise
            self._sync()
            return self.status()

    def remove_rule(self, rule_id: str) -> dict[str, Any]:
        with self._lock:
            previous = self.router.rules.get(rule_id)
            if previous is None:
                raise ValueError(f"Route {rule_id!r} does not exist")
            self.router.remove(rule_id)
            try:
                self._save()
            except BaseException:
                self.router.set(previous)
                raise
            self._sync()
            return self.status()

    def rescan(self) -> dict[str, Any]:
        """Close and reopen every router port, e.g. after a device was replugged."""
        with self._lock:
            self._close_all()
            self._sync()
            if self._mcu_wanted and self.mcu is None:
                self._open_mcu(self._mcu_wanted)
            return self.status()

    # ---- MCU ---------------------------------------------------------------------------
    def _open_mcu(self, name: str) -> None:
        try:
            self.mcu = McuDevice(self._system_factory(), name)
            self.mcu_error = None
        except Exception as exc:  # noqa: BLE001
            self.mcu = None
            self.mcu_error = f"{type(exc).__name__}: {exc}"

    def mcu_start(self, name: str = MCU_PORT_NAME) -> dict[str, Any]:
        with self._lock:
            if self.mcu is not None:
                if self.mcu.name != name:
                    raise ValueError(f"The MCU surface is already running as {self.mcu.name!r}")
                return self.mcu_status()
            self._mcu_wanted = name
            self._open_mcu(name)
            if self.mcu is None:
                self._mcu_wanted = None
                raise RuntimeError(self.mcu_error or "MCU surface could not start")
            try:
                self._save()
            except BaseException:
                self._close_mcu()
                self._mcu_wanted = None
                raise
            return self.mcu_status()

    def mcu_stop(self) -> dict[str, Any]:
        with self._lock:
            self._close_mcu()
            self._mcu_wanted = None
            self.mcu_error = None
            self._save()
            return self.mcu_status()

    def mcu_status(self) -> dict[str, Any]:
        with self._lock:
            if self.mcu is None:
                return {"running": False, "error": self.mcu_error, "wanted": self._mcu_wanted}
            return {"running": True, "error": None, **self.mcu.snapshot()}

    def mcu_act(self, action: str, **arguments: Any) -> dict[str, Any]:
        """Send one surface gesture to the host. `sent` is transport, not a DAW effect."""
        with self._lock:
            if self.mcu is None:
                raise RuntimeError("The MCU surface is not running")
            if action == "button":
                messages = [
                    button_message(arguments["name"], True),
                    button_message(arguments["name"], False),
                ]
            elif action == "fader":
                messages = fader_messages(arguments["strip"], arguments["position"])
            elif action == "vpot":
                messages = [vpot_message(arguments["strip"], arguments["delta"])]
            elif action == "jog":
                messages = [jog_message(arguments["delta"])]
            else:
                raise ValueError(f"Unknown MCU action {action!r}")
            sent = self.mcu.send(messages)
            return {"state": "sent", "action": action, "messages": sent}

    # ---- status ------------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "started": self.started,
                "rules": self.router.describe(),
                "open_inputs": sorted(self._inputs),
                "open_outputs": sorted(self._outputs),
                "problems": dict(self._problems),
                "load_error": self.load_error,
                "mcu": self.mcu_status(),
            }
