"""Passive sACN/Art-Net monitor and universe state tracker.

The monitor only listens.  It never sends DMX, so it is safe to run next to
a live console.  One socket per joined sACN group avoids fighting Eos for
the wildcard UDP port; Art-Net is received on the usual broadcast port.
"""

from __future__ import annotations

import select
import socket
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Callable

from . import artnet, sacn

SACN_PORT = 5568
ARTNET_PORT = 6454


@dataclass
class UniverseState:
    """Latest known slot values of one universe/protocol pair."""

    protocol: str
    universe: int
    slots: bytearray = field(default_factory=lambda: bytearray(512))
    length: int = 0
    source: str = ""
    priority: int = 0
    packets: int = 0
    sequence: int | None = None
    sequence_gaps: int = 0
    sequence_reorders: int = 0
    first_seen: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)
    last_change: float = field(default_factory=time.monotonic)

    def values(self) -> list[int]:
        return list(self.slots[: self.length])

    def non_zero(self) -> dict[int, int]:
        return {
            index + 1: value
            for index, value in enumerate(self.slots[: self.length])
            if value
        }

    def as_dict(self) -> dict:
        return {
            "protocol": self.protocol,
            "universe": self.universe,
            "length": self.length,
            "source": self.source,
            "priority": self.priority,
            "packets": self.packets,
            "sequence": self.sequence,
            "sequence_gaps": self.sequence_gaps,
            "sequence_reorders": self.sequence_reorders,
            "last_seen": self.last_seen,
            "last_change": self.last_change,
            "slots": self.values(),
        }


@dataclass
class DmxChange:
    """One packet that changed at least one slot value."""

    protocol: str
    universe: int
    source: str
    changed: dict[int, int]  # 1-based offset -> new value
    state: UniverseState


ChangeCallback = Callable[[DmxChange], None]


class DmxMonitor:
    """Listen for sACN and/or Art-Net and keep the latest universe state."""

    def __init__(
        self,
        universes: Sequence[int] = (1,),
        *,
        sacn_enabled: bool = True,
        artnet_enabled: bool = True,
        interface: str = "0.0.0.0",
        sacn_unicast_port: int | None = None,
        on_change: ChangeCallback | None = None,
    ) -> None:
        self.universes = list(universes)
        self.sacn_enabled = sacn_enabled
        self.artnet_enabled = artnet_enabled
        self.interface = interface
        self.sacn_unicast_port = sacn_unicast_port
        self.on_change = on_change

        self.states: dict[tuple[str, int], UniverseState] = {}
        self._sockets: dict[int, socket.socket] = {}
        self._unicast_socket: socket.socket | None = None
        self._artnet_socket: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.errors: list[str] = []

    # -- lifecycle ---------------------------------------------------------

    def _open_sacn(self) -> None:
        if self.sacn_unicast_port is not None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            try:
                sock.bind(("", self.sacn_unicast_port))
                sock.setblocking(False)
                self._unicast_socket = sock
            except OSError as exc:
                self.errors.append(
                    f"sACN unicast: cannot bind :{self.sacn_unicast_port}: {exc}"
                )
                sock.close()
            return

        for universe in self.universes:
            group = sacn.multicast_group(universe)
            sock = self._bind(group, SACN_PORT)
            if sock is None:
                self.errors.append(
                    f"sACN: cannot bind {group}:{SACN_PORT}; "
                    "run with --no-sacn or another interface"
                )
                continue
            try:
                mreq = socket.inet_aton(group) + socket.inet_aton(self.interface)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError as exc:
                self.errors.append(f"sACN: join {group} failed: {exc}")
                sock.close()
                continue
            self._sockets[universe] = sock

    def _bind(self, group: str, port: int) -> socket.socket | None:
        """Bind a multicast socket, preferring the group address itself."""
        for address in (group, ""):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            try:
                sock.bind((address, port))
                sock.setblocking(False)
                return sock
            except OSError:
                sock.close()
        return None

    def _open_artnet(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        try:
            sock.bind(("", ARTNET_PORT))
            sock.setblocking(False)
            self._artnet_socket = sock
        except OSError as exc:
            self.errors.append(f"Art-Net: cannot bind :{ARTNET_PORT}: {exc}")
            sock.close()

    def open(self) -> None:
        if self.sacn_enabled:
            self._open_sacn()
        if self.artnet_enabled:
            self._open_artnet()

    def close(self) -> None:
        for sock in self._sockets.values():
            sock.close()
        self._sockets.clear()
        if self._unicast_socket is not None:
            self._unicast_socket.close()
            self._unicast_socket = None
        if self._artnet_socket is not None:
            self._artnet_socket.close()
            self._artnet_socket = None

    # -- packet handling ---------------------------------------------------

    def handle_sacn(self, data: bytes, source: str = "") -> DmxChange | None:
        packet = sacn.try_decode(data)
        if packet is None:
            return None
        return self._update(
            "sacn",
            packet.universe,
            packet.slots,
            source=packet.source_name or source,
            priority=packet.priority,
            sequence=packet.sequence,
        )

    def handle_artnet(self, data: bytes, source: str = "") -> DmxChange | None:
        if artnet.is_sync(data):
            return None
        packet = artnet.try_decode(data)
        if packet is None:
            return None
        return self._update(
            "artnet",
            packet.universe,
            packet.slots,
            source=source,
            priority=0,
            sequence=packet.sequence,
        )

    def _update(
        self,
        protocol: str,
        universe: int,
        slots: bytes,
        *,
        source: str,
        priority: int,
        sequence: int,
    ) -> DmxChange | None:
        now = time.monotonic()
        key = (protocol, universe)
        with self._lock:
            state = self.states.get(key)
            if state is None:
                state = UniverseState(protocol=protocol, universe=universe)
                self.states[key] = state

            previous = state.slots
            changed: dict[int, int] = {}
            limit = min(len(previous), len(slots))
            for index in range(limit):
                if previous[index] != slots[index]:
                    changed[index + 1] = slots[index]
            for index in range(limit, len(slots)):
                if slots[index]:
                    changed[index + 1] = slots[index]

            state.slots = bytearray(slots[:512])
            state.length = min(len(slots), 512)
            state.source = source or state.source
            state.priority = priority
            state.packets += 1
            state.last_seen = now

            if sequence:
                if state.sequence is not None:
                    expected = (state.sequence + 1) & 0xFF
                    if sequence != expected:
                        if sequence == state.sequence:
                            state.sequence_reorders += 1
                        elif ((sequence - expected) & 0xFF) < 128:
                            state.sequence_gaps += 1
                        else:
                            state.sequence_reorders += 1
                state.sequence = sequence

            if changed:
                state.last_change = now
            change = (
                DmxChange(protocol, universe, state.source, changed, state)
                if changed
                else None
            )

        if change is not None and self.on_change is not None:
            self.on_change(change)
        return change

    # -- run loop ----------------------------------------------------------

    def poll(self, timeout: float = 0.2) -> int:
        """Read whatever is ready and return the number of packets handled."""
        sockets: list[socket.socket] = list(self._sockets.values())
        if self._unicast_socket is not None:
            sockets.append(self._unicast_socket)
        if self._artnet_socket is not None:
            sockets.append(self._artnet_socket)
        if not sockets:
            time.sleep(timeout)
            return 0
        try:
            ready, _, _ = select.select(sockets, [], [], timeout)
        except InterruptedError:
            return 0
        handled = 0
        for sock in ready:
            try:
                data, address = sock.recvfrom(4096)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                continue
            if sock is self._artnet_socket:
                self.handle_artnet(data, source=address[0])
            else:
                self.handle_sacn(data, source=address[0])
            handled += 1
        return handled

    def run(self, duration: float | None = None) -> None:
        deadline = time.monotonic() + duration if duration else None
        while not self._stop.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                break
            self.poll(0.2)

    def start(self) -> None:
        self.open()
        self._thread = threading.Thread(
            target=self.run, name="eos-dmx-monitor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.close()

    # -- reading -----------------------------------------------------------

    def snapshot(self) -> dict[str, dict[int, dict]]:
        with self._lock:
            result: dict[str, dict[int, dict]] = {"sacn": {}, "artnet": {}}
            for (protocol, universe), state in self.states.items():
                result.setdefault(protocol, {})[universe] = state.as_dict()
            return result

    def state(self, protocol: str, universe: int) -> UniverseState | None:
        with self._lock:
            return self.states.get((protocol, universe))
