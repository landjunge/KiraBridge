"""sACN and Art-Net senders for tests and direct fixture control.

Default target is loopback, so nothing reaches a live lighting network
unless the caller explicitly passes a multicast group or broadcast address.
"""

from __future__ import annotations

import socket
import time
import uuid
from dataclasses import dataclass, field

from . import artnet, sacn


@dataclass
class SacnSender:
    """Send E1.31 data packets.

    ``target`` may be ``127.0.0.1`` (input testing), a unicast address, or a
    multicast group (for example ``239.255.0.1`` for universe 1).
    """

    target: str = "127.0.0.1"
    port: int = 5568
    cid: uuid.UUID = field(default_factory=uuid.uuid4)
    source_name: str = "eos-dmx"
    priority: int = 100
    interface: str = "0.0.0.0"

    def __post_init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sequence: dict[int, int] = {}
        if self.target.startswith("239."):
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 32)
            if self.interface != "0.0.0.0":
                self._socket.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_IF,
                    socket.inet_aton(self.interface),
                )

    def close(self) -> None:
        self._socket.close()

    def __enter__(self) -> SacnSender:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def send(
        self, universe: int, slots: bytes, *, sequence: int | None = None
    ) -> bytes:
        if sequence is None:
            sequence = self._sequence.get(universe, 0)
            self._sequence[universe] = (sequence + 1) & 0xFF
        packet = sacn.encode_packet(
            universe,
            slots,
            self.cid,
            source_name=self.source_name,
            priority=self.priority,
            sequence=sequence,
        )
        self._socket.sendto(packet, (self.target, self.port))
        return packet

    def send_values(
        self, universe: int, values: dict[int, int], *, size: int = 512
    ) -> bytes:
        slots = bytearray(size)
        for offset, value in values.items():
            if not 1 <= offset <= size:
                raise ValueError(f"offset {offset} outside 1..{size}")
            if not 0 <= value <= 255:
                raise ValueError(f"value {value} outside 0..255")
            slots[offset - 1] = value
        return self.send(universe, bytes(slots))

    def stream(
        self,
        universe: int,
        slots: bytes,
        *,
        rate_hz: float = 40.0,
        duration: float = 1.0,
    ) -> int:
        if rate_hz <= 0:
            raise ValueError("rate_hz must be positive")
        interval = 1.0 / rate_hz
        deadline = time.monotonic() + duration
        sent = 0
        while time.monotonic() < deadline:
            self.send(universe, slots)
            sent += 1
            time.sleep(interval)
        return sent


@dataclass
class ArtNetSender:
    """Send ArtDmx packets; loopback by default like :class:`SacnSender`."""

    target: str = "127.0.0.1"
    port: int = 6454

    def __post_init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if self.target.endswith(".255") or self.target == "255.255.255.255":
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

    def close(self) -> None:
        self._socket.close()

    def __enter__(self) -> ArtNetSender:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def send(self, universe: int, slots: bytes, *, sequence: int = 0) -> bytes:
        packet = artnet.encode_dmx(universe, slots, sequence=sequence)
        self._socket.sendto(packet, (self.target, self.port))
        return packet

    def send_values(
        self, universe: int, values: dict[int, int], *, size: int = 512
    ) -> bytes:
        slots = bytearray(size)
        for offset, value in values.items():
            if not 1 <= offset <= size:
                raise ValueError(f"offset {offset} outside 1..{size}")
            if not 0 <= value <= 255:
                raise ValueError(f"value {value} outside 0..255")
            slots[offset - 1] = value
        return self.send(universe, bytes(slots))
