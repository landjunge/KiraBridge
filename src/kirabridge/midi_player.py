"""Plays a planned fader pass on a background thread against a monotonic clock."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from kirabridge.midi_automation import Step


class PassPlayer:
    """One timed pass. `send(step)` performs a step; `release(fader)` lifts a touch."""

    def __init__(
        self,
        steps: list[Step],
        send: Callable[[Step], None],
        release: Callable[[int], None],
        *,
        label: str = "",
    ):
        self.steps = steps
        self._send, self._release = send, release
        self.label = label
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="kirabridge-fader-pass", daemon=True)
        self._lock = threading.Lock()
        self._state = "ready"
        self._sent = 0
        self._error: str | None = None
        self._started_at: float | None = None
        self._finished_at: float | None = None
        self._touched: set[int] = set()

    def start(self) -> None:
        with self._lock:
            self._state = "running"
            self._started_at = time.time()
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        origin = time.monotonic()
        try:
            for step in self.steps:
                if self._stop.wait(max(0.0, origin + step.t_ms / 1000 - time.monotonic())):
                    break
                self._send(step)
                with self._lock:
                    self._sent += 1
                    if step.kind == "touch_on":
                        self._touched.add(step.fader)
                    elif step.kind == "touch_off":
                        self._touched.discard(step.fader)
            else:
                self._finish("finished")
                return
            self._finish("stopped")
        except Exception as exc:  # noqa: BLE001
            self._finish("failed", f"{type(exc).__name__}: {exc}")

    def _finish(self, state: str, error: str | None = None) -> None:
        # Never leave a fader touched: Logic would keep recording under a held touch.
        for fader in sorted(self._touched):
            try:
                self._release(fader)
            except Exception as exc:  # noqa: BLE001
                error = error or f"release failed: {type(exc).__name__}: {exc}"
        with self._lock:
            self._touched.clear()
            self._state, self._error = state, error
            self._finished_at = time.time()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "label": self.label,
                "state": self._state,
                "steps_total": len(self.steps),
                "steps_sent": self._sent,
                "duration_ms": self.steps[-1].t_ms if self.steps else 0,
                "started_at": self._started_at,
                "finished_at": self._finished_at,
                "error": self._error,
                "note": "steps_sent counts MIDI sent; see mcu feedback for what Logic reported",
            }
