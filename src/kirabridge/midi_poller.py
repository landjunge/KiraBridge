"""Drains MIDI inputs by polling instead of native callbacks.

python-rtmidi's callback mode runs Python on CoreMIDI's delivery thread. Opening or closing
any port holds the GIL while CoreMIDI waits for in-flight deliveries to finish, and such a
delivery waits for the GIL: the process freezes (seen with six virtual ports on macOS).
Queue mode never calls into Python from CoreMIDI, so ports can be opened and closed at
any time. One thread drains every registered input a millisecond apart.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

POLL_SECONDS = 0.001


class MidiPoller:
    def __init__(self, interval: float = POLL_SECONDS):
        self._interval = interval
        self._items: dict[Any, tuple[Any, Callable[[list[int]], None]]] = {}
        self._lock = threading.RLock()  # held while a handle is drained, so remove() waits
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._cycles = 0
        self._stopping = False

    def add(self, key: Any, handle: Any, callback: Callable[[list[int]], None]) -> None:
        with self._lock:
            self._items[key] = (handle, callback)
            self._stopping = False
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="kirabridge-midi-poller", daemon=True
                )
                self._thread.start()
        self._wake.set()

    def remove(self, key: Any) -> None:
        """Forget an input. When this returns no callback for it is running or will run."""
        with self._lock:
            self._items.pop(key, None)

    def keys(self) -> list[Any]:
        with self._lock:
            return list(self._items)

    def close(self) -> None:
        with self._lock:
            self._items.clear()
            self._stopping = True
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(2.0)

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until every message queued before this call has been delivered."""
        with self._lock:
            target = self._cycles + 2
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if self._cycles >= target:
                    return True
            time.sleep(0.002)
        return False

    def _run(self) -> None:
        while True:
            with self._lock:
                if self._stopping:
                    return
                keys = list(self._items)
            for key in keys:
                with self._lock:
                    entry = self._items.get(key)
                    if entry is None:
                        continue
                    handle, callback = entry
                    try:
                        while (event := handle.get_message()) is not None:
                            callback(list(event[0]))
                    except Exception:  # noqa: BLE001 - a dead port must not stop the others
                        self._items.pop(key, None)
            with self._lock:
                self._cycles += 1
                idle = not self._items
            if idle:
                self._wake.clear()
                self._wake.wait(0.5)
            else:
                time.sleep(self._interval)
