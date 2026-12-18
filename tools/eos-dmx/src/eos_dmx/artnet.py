"""Art-Net 4 ArtDMX codec (public protocol, not reverse engineered).

Only the parts needed for monitoring and test output are implemented:
ArtDmx (0x5000), ArtSync (0x5200) and the poll opcodes for diagnostics.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

ARTNET_ID = b"Art-Net\x00"
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100
OP_DMX = 0x5000
OP_SYNC = 0x5200

PROTOCOL_VERSION = 14
HEADER_SIZE = 18
MAX_SLOTS = 512


class ArtNetError(ValueError):
    """Raised when a packet is not a valid ArtDmx packet."""


@dataclass(frozen=True)
class ArtDmxPacket:
    """One decoded ArtDmx packet."""

    universe: int  # 15-bit port address
    slots: bytes
    sequence: int
    physical: int

    @property
    def net(self) -> int:
        return (self.universe >> 8) & 0x7F

    @property
    def subnet(self) -> int:
        return (self.universe >> 4) & 0x0F

    @property
    def universe_index(self) -> int:
        return self.universe & 0x0F


@dataclass(frozen=True)
class ArtSyncPacket:
    """ArtSync marker; contained in a separate UDP packet."""

    aux1: int = 0
    aux2: int = 0


def encode_dmx(
    universe: int,
    slots: bytes,
    *,
    sequence: int = 0,
    physical: int = 0,
) -> bytes:
    """Build one ArtDmx packet for a 15-bit port address."""
    if not 0 <= universe <= 0x7FFF:
        raise ArtNetError("universe must be a 15-bit port address")
    if not 1 <= len(slots) <= MAX_SLOTS:
        raise ArtNetError("slots must contain 1..512 bytes")
    length = len(slots)
    if length % 2:
        # Art-Net requires an even number of data bytes.
        slots = slots + b"\x00"
        length += 1
    return (
        ARTNET_ID
        + struct.pack("<H", OP_DMX)
        + struct.pack(">H", PROTOCOL_VERSION)
        + struct.pack(
            ">BBBBH",
            sequence & 0xFF,
            physical & 0xFF,
            universe & 0xFF,  # SubUni = subnet<<4 | universe
            (universe >> 8) & 0x7F,  # Net
            length,
        )
        + bytes(slots)
    )


def decode_dmx(data: bytes) -> ArtDmxPacket:
    """Decode an ArtDmx packet, raising :class:`ArtNetError` otherwise."""
    if len(data) < HEADER_SIZE:
        raise ArtNetError("packet shorter than ArtDmx header")
    if data[:8] != ARTNET_ID:
        raise ArtNetError("bad Art-Net identifier")
    opcode = struct.unpack_from("<H", data, 8)[0]
    if opcode != OP_DMX:
        raise ArtNetError("not an ArtDmx packet")
    protocol = struct.unpack_from(">H", data, 10)[0]
    if protocol < 1:
        raise ArtNetError("bad protocol version")
    sequence, physical, subuni, net, length = struct.unpack_from(">BBBBH", data, 12)
    if not 2 <= length <= MAX_SLOTS or length % 2:
        raise ArtNetError("bad ArtDmx length")
    if len(data) < HEADER_SIZE + length:
        raise ArtNetError("truncated ArtDmx payload")
    return ArtDmxPacket(
        universe=((net & 0x7F) << 8) | subuni,
        slots=bytes(data[HEADER_SIZE : HEADER_SIZE + length]),
        sequence=sequence,
        physical=physical,
    )


def try_decode(data: bytes) -> ArtDmxPacket | None:
    try:
        return decode_dmx(data)
    except (ArtNetError, struct.error):
        return None


def opcode(data: bytes) -> int | None:
    """Return the Art-Net opcode without requiring a valid ArtDmx body."""
    if len(data) < 10 or data[:8] != ARTNET_ID:
        return None
    return struct.unpack_from("<H", data, 8)[0]


def is_sync(data: bytes) -> bool:
    return opcode(data) == OP_SYNC
