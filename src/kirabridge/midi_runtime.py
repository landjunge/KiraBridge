"""Long-lived MIDI runtime: router ports, the virtual MCU surface, keys and automation.

`midi_router`, `mcu`, `midi_keys` and `midi_automation` decide what to do; this module owns
the open ports, the pass thread and the saved configuration. RtMidi calls input callbacks
on its own native thread, so callbacks read an immutable route table and never raise.
Rules, the MCU layout, keys and curves persist in `<state>/midi/runtime.json` so the same
configuration returns after a bridge restart.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kirabridge.coremidi import MidiSystem
from kirabridge.midi_automation import Curve, FaderRun, plan
from kirabridge.midi_keys import KeyBinding, KeyMap
from kirabridge.midi_mcu_bank import MAX_BLOCKS, MCU_PORT_NAME, McuBank, close_handle
from kirabridge.midi_player import PassPlayer
from kirabridge.midi_poller import MidiPoller
from kirabridge.midi_router import MidiRouter, RouteRule

STATE_VERSION = 1


class MidiRuntime:
    """Rules, open router ports, the MCU surface, keys and curves behind one lock."""

    def __init__(self, system_factory: Callable[[], MidiSystem], state_file: Path | None = None):
        self._system_factory = system_factory
        self._state_file = state_file
        self._lock = threading.RLock()
        self.poller = MidiPoller()
        self.router = MidiRouter()
        self.keys = KeyMap()
        self.curves: dict[str, Curve] = {}
        self._inputs: dict[str, Any] = {}
        self._input_sysex: dict[str, bool] = {}
        self._outputs: dict[str, Any] = {}
        self._problems: dict[str, str] = {}
        # Immutable snapshot read by native callback threads without taking the lock:
        # closing a port can wait for a running callback, so a callback must never wait for us.
        self._routes: dict[str, tuple[tuple[RouteRule, Any, Any], ...]] = {}
        self._mcu_wanted: dict[str, Any] | None = None  # {"name": str, "blocks": int}
        self.bank: McuBank | None = None
        self.mcu_error: str | None = None
        self.player: PassPlayer | None = None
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
            keys = [KeyBinding.from_dict(item) for item in data.get("keys", [])]
            curves = [Curve.from_dict(item) for item in data.get("curves", [])]
            mcu = data.get("mcu")
            if mcu is not None:
                if not (
                    isinstance(mcu, dict)
                    and set(mcu) == {"name", "blocks"}
                    and isinstance(mcu["name"], str)
                    and 0 < len(mcu["name"]) <= 64
                    and type(mcu["blocks"]) is int
                    and 1 <= mcu["blocks"] <= MAX_BLOCKS
                ):
                    raise ValueError("invalid MCU layout")
            loaded = KeyMap()
            for binding in keys:
                loaded.load(binding)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            # Keep the unreadable file untouched; the user can repair or remove it.
            self.load_error = f"{type(exc).__name__}: {exc}"
            return
        with self._lock:
            for rule in rules:
                self.router.set(rule)
            self.keys = loaded
            self.curves = {curve.name: curve for curve in curves}
            self._mcu_wanted = mcu

    def _save(self) -> None:
        if self._state_file is None:
            return
        data = {
            "version": STATE_VERSION,
            "rules": [r.to_dict() for r in self.router.rules.values()],
            "keys": self.keys.describe(),
            "curves": [c.to_dict() for c in self.curves.values()],
            "mcu": self._mcu_wanted,
        }
        self._state_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self._state_file.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        os.replace(temporary, self._state_file)

    def _commit(self, mutate: Callable[[], None], undo: Callable[[], None]) -> None:
        """Apply a change and save it; if saving fails the change is taken back."""
        mutate()
        try:
            self._save()
        except BaseException:
            undo()
            raise

    # ---- lifecycle ---------------------------------------------------------------------
    def start(self) -> dict[str, Any]:
        """Restore persisted configuration. Failures are recorded, never raised."""
        with self._lock:
            self.load()
            self.started = True
            if self.router.rules:
                self._sync()
            if self._mcu_wanted:
                self._open_mcu(**self._mcu_wanted)
            return self.status()

    def stop(self) -> None:
        with self._lock:
            self.started = False
            self._stop_pass()
            self._close_all()
            self._close_mcu()
            self.poller.close()

    def _close_all(self) -> None:
        self._routes = {}
        for name in list(self._inputs):
            self.poller.remove(("router", name))
        for handle in (*self._inputs.values(), *self._outputs.values()):
            close_handle(handle)
        self._inputs.clear()
        self._input_sysex.clear()
        self._outputs.clear()

    def _close_mcu(self) -> None:
        if self.bank is None:
            return
        # The host can reuse a port name, but a handle still belongs to the old
        # endpoint. Drop only the router connections to this bank. _open_mcu
        # will resolve the replacement endpoints after publication.
        destinations = {device.name for device in self.bank.devices}
        sources = destinations.copy()
        if self.bank.keys is not None:
            sources.add(self.bank.keys.name)
        for name in sources.intersection(self._inputs):
            self._close_input(name)
        retired = [self._outputs.pop(name) for name in destinations.intersection(self._outputs)]
        if retired:
            self._publish()
        self.bank.close()
        self.bank = None
        for handle in retired:
            close_handle(handle)

    def _close_input(self, name: str) -> None:
        self.poller.remove(("router", name))
        close_handle(self._inputs.pop(name))
        self._input_sysex.pop(name, None)

    # ---- router ------------------------------------------------------------------------
    def _sync(self) -> None:
        """Open exactly the ports the enabled rules need; close the rest."""
        wanted_in = {r.source for r in self.router.rules.values() if r.enabled}
        wanted_out = {r.target for r in self.router.rules.values() if r.enabled}
        # CoreMIDI drops SysEx at an input unless it is opened with sysex=True, so a rule that
        # lists "sysex" never sees one otherwise. Ask for it only on inputs that need it.
        wanted_sysex = {
            r.source for r in self.router.rules.values() if r.enabled and "sysex" in r.kinds
        }
        for name in set(self._inputs):
            sysex_changed = (name in wanted_sysex) != self._input_sysex.get(name, False)
            if name not in wanted_in or sysex_changed:
                self._close_input(name)
        for name in set(self._outputs) - wanted_out:
            close_handle(self._outputs.pop(name))
        problems: dict[str, str] = {}
        try:
            system = self._system_factory()
        except Exception as exc:  # noqa: BLE001 - e.g. python-rtmidi is not installed
            self._problems = {"backend": f"{type(exc).__name__}: {exc}"}
            self._publish()
            return
        for name in sorted(wanted_in - set(self._inputs)):
            try:
                handle = system.open_input(name, sysex=name in wanted_sysex)
                self._inputs[name] = handle
                self._input_sysex[name] = name in wanted_sysex
                self.poller.add(("router", name), handle, self._input_callback(name))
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

    def _input_callback(self, source: str) -> Callable[[list[int]], None]:
        def callback(message: list[int]) -> None:
            self.dispatch(source, message)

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
            self._commit(
                lambda: self.router.set(rule),
                lambda: (
                    self.router.remove(rule.id) if previous is None else self.router.set(previous)
                ),
            )
            self._sync()
            return self.status()

    def enable_rule(self, rule_id: str, enabled: bool) -> dict[str, Any]:
        """Switch one saved route on or off without redefining it."""
        with self._lock:
            previous = self.router.rules.get(rule_id)
            if previous is None:
                raise ValueError(f"Route {rule_id!r} does not exist")
            changed = RouteRule.from_dict({**previous.to_dict(), "enabled": enabled})
            self._commit(lambda: self.router.set(changed), lambda: self.router.set(previous))
            self._sync()
            return self.status()

    def remove_rule(self, rule_id: str) -> dict[str, Any]:
        with self._lock:
            previous = self.router.rules.get(rule_id)
            if previous is None:
                raise ValueError(f"Route {rule_id!r} does not exist")
            self._commit(lambda: self.router.remove(rule_id), lambda: self.router.set(previous))
            self._sync()
            return self.status()

    def rescan(self) -> dict[str, Any]:
        """Close and reopen every router port, e.g. after a device was replugged."""
        with self._lock:
            self._close_all()
            self._sync()
            if self._mcu_wanted and self.bank is None:
                self._open_mcu(**self._mcu_wanted)
            return self.status()

    # ---- MCU surface -------------------------------------------------------------------
    def _open_mcu(self, name: str, blocks: int) -> None:
        try:
            self.bank = McuBank(self._system_factory(), self.poller, name, blocks)
            self.mcu_error = None
        except Exception as exc:  # noqa: BLE001
            self.bank = None
            self.mcu_error = f"{type(exc).__name__}: {exc}"
            return
        # A rule may name the surface's own virtual port, which only exists from now on. Open
        # what was missing; otherwise that rule keeps no output and every message it carries
        # is counted as an error until some later change happens to resync the router.
        if self.router.rules:
            self._sync()

    def mcu_start(self, name: str = MCU_PORT_NAME, blocks: int = 1) -> dict[str, Any]:
        """Publish `blocks` MCU/XT blocks of eight faders. Changing the layout reopens them."""
        with self._lock:
            if not isinstance(name, str) or not 0 < len(name) <= 64:
                raise ValueError("MCU port name must be 1-64 characters")
            if type(blocks) is not int or not 1 <= blocks <= MAX_BLOCKS:
                raise ValueError(f"MCU blocks must be a whole number from 1 to {MAX_BLOCKS}")
            wanted = {"name": name, "blocks": blocks}
            if self.bank is not None and self._mcu_wanted == wanted:
                return self.mcu_status()
            previous = self._mcu_wanted
            self._stop_pass()
            self._close_mcu()
            self._mcu_wanted = wanted
            self._open_mcu(name, blocks)
            if self.bank is None:
                error = self.mcu_error
                self._mcu_wanted = previous
                if previous:
                    self._open_mcu(**previous)  # keep the surface the user already had
                self.mcu_error = error
                raise RuntimeError(error or "MCU surface could not start")
            try:
                self._save()
            except BaseException:
                self._close_mcu()
                self._mcu_wanted = previous
                if previous:
                    self._open_mcu(**previous)
                raise
            return self.mcu_status()

    def mcu_stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_pass()
            self._close_mcu()
            self._mcu_wanted = None
            self.mcu_error = None
            self._save()
            return self.mcu_status()

    def mcu_status(self) -> dict[str, Any]:
        with self._lock:
            if self.bank is None:
                return {"running": False, "error": self.mcu_error, "wanted": self._mcu_wanted}
            return {"running": True, "error": None, **self.bank.snapshot()}

    def _require_bank(self) -> McuBank:
        if self.bank is None:
            raise RuntimeError("The MCU surface is not running")
        return self.bank

    def mcu_act(self, action: str, **arguments: Any) -> dict[str, Any]:
        """Send one surface gesture to the host. `sent` is transport, not a DAW effect."""
        with self._lock:
            sent = self._require_bank().act(action, **arguments)
            return {"state": "sent", "action": action, "messages": sent}

    # ---- keys --------------------------------------------------------------------------
    def key_set(self, key_id: str, kind: str, label: str = "", button: str | None = None):
        with self._lock:
            before = dict(self.keys.keys)
            holder: dict[str, KeyBinding] = {}

            def apply() -> None:
                holder["binding"] = self.keys.set(key_id, kind, label=label, button=button)

            def undo() -> None:
                self.keys.keys = before

            self._commit(apply, undo)
            return holder["binding"].to_dict()

    def key_remove(self, key_id: str) -> dict[str, Any]:
        with self._lock:
            if key_id not in self.keys.keys:
                raise ValueError(f"Key {key_id!r} does not exist")
            before = dict(self.keys.keys)
            self._commit(
                lambda: self.keys.remove(key_id), lambda: setattr(self.keys, "keys", before)
            )
            return self.key_status()

    def key_press(self, key_id: str) -> dict[str, Any]:
        """Send a key's trigger. It never answers a dialog Logic may open in response."""
        with self._lock:
            binding = self.keys.keys.get(key_id)
            if binding is None:
                raise ValueError(f"Key {key_id!r} does not exist")
            return {**self._require_bank().press_key(binding), "key": key_id}

    def key_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "keys": self.keys.describe(),
                "keys_port": None if self.bank is None else self.bank.keys.name,
            }

    # ---- automation --------------------------------------------------------------------
    def curve_set(self, curve: Curve) -> dict[str, Any]:
        with self._lock:
            previous = self.curves.get(curve.name)

            def undo() -> None:
                if previous is None:
                    self.curves.pop(curve.name, None)
                else:
                    self.curves[curve.name] = previous

            self._commit(lambda: self.curves.__setitem__(curve.name, curve), undo)
            return self.automation_status()

    def curve_remove(self, name: str) -> dict[str, Any]:
        with self._lock:
            previous = self.curves.get(name)
            if previous is None:
                raise ValueError(f"Curve {name!r} does not exist")
            if self.player is not None and self.player.running:
                raise RuntimeError("A pass is running; stop it before deleting curves")
            self._commit(
                lambda: self.curves.pop(name), lambda: self.curves.__setitem__(name, previous)
            )
            return self.automation_status()

    def automation_play(
        self, runs: list[FaderRun], *, rate_hz: int = 50, touch: bool = True
    ) -> dict[str, Any]:
        """Start one pass that moves every listed fader on a shared timeline."""
        with self._lock:
            bank = self._require_bank()
            if self.player is not None and self.player.running:
                raise RuntimeError("A pass is already running; stop it first")
            bank.check_faders([run.fader for run in runs])
            steps = plan(self.curves, runs, rate_hz=rate_hz, touch=touch)
            label = ",".join(f"{run.fader}:{run.curve}" for run in runs)
            self.player = PassPlayer(steps, bank.step, bank.release, label=label)
            self.player.start()
            return self.automation_status()

    def _stop_pass(self) -> None:
        player = self.player
        if player is not None and player.running:
            player.stop()

    def automation_stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_pass()
            return self.automation_status()

    def automation_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "curves": [
                    {**c.to_dict(), "duration_ms": c.duration_ms} for c in self.curves.values()
                ],
                "pass": None if self.player is None else self.player.status(),
            }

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
