import pytest

from eos_dmx import artnet


def test_roundtrip_universe_one():
    packet = artnet.encode_dmx(1, bytes(range(32)), sequence=7, physical=1)
    decoded = artnet.decode_dmx(packet)
    assert decoded.universe == 1
    assert decoded.net == 0
    assert decoded.subnet == 0
    assert decoded.universe_index == 1
    assert decoded.slots == bytes(range(32))
    assert decoded.sequence == 7
    assert decoded.physical == 1


def test_roundtrip_high_port_address():
    packet = artnet.encode_dmx(0x7FFF, b"\x00\xff")
    decoded = artnet.decode_dmx(packet)
    assert decoded.universe == 0x7FFF
    assert decoded.net == 0x7F
    assert decoded.subnet == 0x0F
    assert decoded.universe_index == 0x0F


def test_odd_length_is_padded():
    packet = artnet.encode_dmx(1, b"\x01\x02\x03")
    decoded = artnet.decode_dmx(packet)
    assert decoded.slots == b"\x01\x02\x03\x00"


def test_rejects_bad_identifier():
    packet = bytearray(artnet.encode_dmx(1, b"\x00\x00"))
    packet[0] = ord("B")
    with pytest.raises(artnet.ArtNetError):
        artnet.decode_dmx(bytes(packet))


def test_rejects_wrong_opcode():
    packet = bytearray(artnet.encode_dmx(1, b"\x00\x00"))
    packet[8:10] = b"\x01\x50"
    with pytest.raises(artnet.ArtNetError):
        artnet.decode_dmx(bytes(packet))


def test_rejects_truncated_payload():
    packet = artnet.encode_dmx(1, b"\x00\x00")
    with pytest.raises(artnet.ArtNetError):
        artnet.decode_dmx(packet[:-1])


def test_sync_detection():
    sync = artnet.ARTNET_ID + b"\x00\x52" + b"\x00\x0e" + b"\x00\x00"
    assert artnet.is_sync(sync) is True
    assert artnet.opcode(sync) == artnet.OP_SYNC
    assert artnet.try_decode(sync) is None
