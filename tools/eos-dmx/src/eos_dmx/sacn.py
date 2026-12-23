"""sACN / ANSI E1.31 packet codec.

The wire format is public (ANSI E1.31-2018), so this module implements it
directly instead of guessing at ETC internals.  Only the data packet
(0x00000004) is needed for monitoring and verification; universe-discovery
and synchronisation packets are recognised but not interpreted.
"""

from __future__ import annotations

import struct
import uuid
from dataclasses import dataclass

PREAMBLE_SIZE = 0x0010
POST_AMBLE_SIZE = 0x0000
ACN_PACKET_ID = b"ASC-E1.17\x00\x00\x00"

VECTOR_ROOT_E131_DATA = 0x00000004
VECTOR_ROOT_E131_EXTENDED = 0x00000008
VECTOR_E131_DATA_PACKET = 0x00000002
VECTOR_DMP_SET_PROPERTY = 0x00000002

ADDRESS_TYPE_AND_DATA_TYPE = 0xA1
START_CODE_DMX = 0x00

HEADER_SIZE = 126
MIN_UNIVERSE = 1
MAX_UNIVERSE = 63999
MAX_SLOTS = 512

FLAGS_LENGTH_MASK = 0x0FFF


class SacnError(ValueError):
    """Raised when a packet is not a valid sACN data packet."""


@dataclass(frozen=True)
class SacnPacket:
    """One decoded E1.31 data packet."""

    universe: int
    slots: bytes
    cid: uuid.UUID
    source_name: str
    priority: int
    sequence: int
    options: int
    sync_address: int = 0

    @property
    def preview(self) -> bool:
        return bool(self.options & 0x80)

    @property
    def stream_terminated(self) -> bool:
        return bool(self.options & 0x40)


def multicast_group(universe: int) -> str:
    """Return the E1.31 IPv4 multicast group for a universe."""
    if not MIN_UNIVERSE <= universe <= MAX_UNIVERSE:
        raise SacnError(f"universe {universe} outside 1..{MAX_UNIVERSE}")
    return f"239.255.{(universe >> 8) & 0xFF}.{universe & 0xFF}"


def _flags_length(length: int) -> bytes:
    if not 0 <= length <= FLAGS_LENGTH_MASK:
        raise SacnError("PDU too long")
    return struct.pack(">H", 0x7000 | length)


def encode_packet(
    universe: int,
    slots: bytes,
    cid: uuid.UUID,
    *,
    source_name: str = "eos-dmx",
    priority: int = 100,
    sequence: int = 0,
    options: int = 0,
) -> bytes:
    """Build one sACN data packet.

    ``slots`` are DMX slot values (1..512 bytes), without the start code.
    """
    if not MIN_UNIVERSE <= universe <= MAX_UNIVERSE:
        raise SacnError(f"universe {universe} outside 1..{MAX_UNIVERSE}")
    if not 1 <= len(slots) <= MAX_SLOTS:
        raise SacnError("slots must contain 1..512 bytes")
    if not 0 <= priority <= 200:
        raise SacnError("priority must be 0..200")
    name = source_name.encode("utf-8")[:63]

    total = HEADER_SIZE + len(slots)

    root = bytearray()
    root += struct.pack(">HH", PREAMBLE_SIZE, POST_AMBLE_SIZE)
    root += ACN_PACKET_ID
    root += _flags_length(total - 16)
    root += struct.pack(">I", VECTOR_ROOT_E131_DATA)
    root += cid.bytes

    framing = bytearray()
    framing += _flags_length(total - 38)
    framing += struct.pack(">I", VECTOR_E131_DATA_PACKET)
    framing += name.ljust(64, b"\x00")
    framing += struct.pack(">BHBBH", priority, 0, sequence & 0xFF, options, universe)

    dmp = bytearray()
    dmp += _flags_length(total - 115)
    dmp += struct.pack(">B", VECTOR_DMP_SET_PROPERTY)
    dmp += struct.pack(">B", ADDRESS_TYPE_AND_DATA_TYPE)
    dmp += struct.pack(">HHH", 0x0000, 0x0001, len(slots) + 1)
    dmp += bytes((START_CODE_DMX,))

    return bytes(root) + bytes(framing) + bytes(dmp) + bytes(slots)


def decode_packet(data: bytes) -> SacnPacket:
    """Decode one sACN data packet.

    Raises :class:`SacnError` for anything that is not an E1.31 data packet;
    callers that sniff mixed traffic should use :func:`try_decode`.
    """
    if len(data) < HEADER_SIZE:
        raise SacnError("packet shorter than sACN header")
    if struct.unpack_from(">H", data, 0)[0] != PREAMBLE_SIZE:
        raise SacnError("bad preamble")
    if data[4:16] != ACN_PACKET_ID:
        raise SacnError("bad ACN packet identifier")

    root_length = struct.unpack_from(">H", data, 16)[0] & FLAGS_LENGTH_MASK
    if root_length != len(data) - 16:
        raise SacnError("root length mismatch")
    if struct.unpack_from(">I", data, 18)[0] != VECTOR_ROOT_E131_DATA:
        raise SacnError("not an E1.31 data packet")

    cid = uuid.UUID(bytes=bytes(data[22:38]))
    framing_length = struct.unpack_from(">H", data, 38)[0] & FLAGS_LENGTH_MASK
    if framing_length != len(data) - 38:
        raise SacnError("framing length mismatch")
    if struct.unpack_from(">I", data, 40)[0] != VECTOR_E131_DATA_PACKET:
        raise SacnError("unsupported framing vector")

    source_name = data[44:108].split(b"\x00", 1)[0].decode("utf-8", "replace")
    priority, _reserved, sequence, options, universe = struct.unpack_from(
        ">BHBBH", data, 108
    )

    dmp_length = struct.unpack_from(">H", data, 115)[0] & FLAGS_LENGTH_MASK
    if dmp_length != len(data) - 115:
        raise SacnError("DMP length mismatch")
    if data[117] != VECTOR_DMP_SET_PROPERTY:
        raise SacnError("unsupported DMP vector")
    if data[118] != ADDRESS_TYPE_AND_DATA_TYPE:
        raise SacnError("unsupported address type")
    _first, increment, count = struct.unpack_from(">HHH", data, 119)
    if increment != 1:
        raise SacnError("unsupported address increment")
    if count < 1 or count > MAX_SLOTS + 1:
        raise SacnError("bad property value count")
    if data[125] != START_CODE_DMX:
        raise SacnError("only DMX start code 0 is supported")
    slots = bytes(data[126 : 125 + count])
    if len(slots) != count - 1:
        raise SacnError("truncated slot data")

    return SacnPacket(
        universe=universe,
        slots=slots,
        cid=cid,
        source_name=source_name,
        priority=priority,
        sequence=sequence,
        options=options,
    )


def try_decode(data: bytes) -> SacnPacket | None:
    """Decode if the packet is sACN, else return ``None``."""
    try:
        return decode_packet(data)
    except (SacnError, ValueError, struct.error):
        return None


def is_sacn_packet(data: bytes) -> bool:
    return data[:2] == b"\x00\x10" and ACN_PACKET_ID in data[:16]
