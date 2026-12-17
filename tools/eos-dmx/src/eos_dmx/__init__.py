"""Eos DMX toolkit: read the patch, monitor sACN/Art-Net, verify output.

The DMX protocols are public standards; the Eos-specific part is the patch,
which is read over OSC from a running console.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .artnet import ArtDmxPacket
from .artnet import decode_dmx as decode_artdmx
from .artnet import encode_dmx as encode_artdmx
from .monitor import DmxChange, DmxMonitor, UniverseState
from .patch import (
    DmxRange,
    PatchEntry,
    PatchTable,
    absolute_address,
    parse_patch_messages,
    read_patch,
    split_absolute,
)
from .sacn import SacnPacket
from .sacn import decode_packet as decode_sacn
from .sacn import encode_packet as encode_sacn
from .sender import ArtNetSender, SacnSender

__all__ = [
    "ArtDmxPacket",
    "ArtNetSender",
    "DmxChange",
    "DmxMonitor",
    "DmxRange",
    "PatchEntry",
    "PatchTable",
    "SacnPacket",
    "SacnSender",
    "UniverseState",
    "absolute_address",
    "decode_artdmx",
    "decode_sacn",
    "encode_artdmx",
    "encode_sacn",
    "parse_patch_messages",
    "read_patch",
    "split_absolute",
]
