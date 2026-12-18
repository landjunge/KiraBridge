import uuid

import pytest

from eos_dmx import sacn


def test_roundtrip_full_universe():
    slots = bytes(range(256)) * 2
    packet = sacn.encode_packet(
        1,
        slots,
        uuid.UUID("12345678-1234-5678-1234-567812345678"),
        source_name="test source",
        priority=150,
        sequence=42,
        options=0x80,
    )
    assert len(packet) == 126 + 512
    decoded = sacn.decode_packet(packet)
    assert decoded.universe == 1
    assert decoded.slots == slots
    assert decoded.source_name == "test source"
    assert decoded.priority == 150
    assert decoded.sequence == 42
    assert decoded.preview is True
    assert decoded.stream_terminated is False
    assert str(decoded.cid) == "12345678-1234-5678-1234-567812345678"


def test_roundtrip_single_slot_high_universe():
    packet = sacn.encode_packet(63999, b"\x7f", uuid.uuid4())
    decoded = sacn.decode_packet(packet)
    assert decoded.universe == 63999
    assert decoded.slots == b"\x7f"


@pytest.mark.parametrize(
    ("universe", "group"),
    [(1, "239.255.0.1"), (256, "239.255.1.0"), (63999, "239.255.249.255")],
)
def test_multicast_group(universe, group):
    assert sacn.multicast_group(universe) == group


def test_rejects_bad_preamble():
    packet = bytearray(sacn.encode_packet(1, b"\x00", uuid.uuid4()))
    packet[0] = 0x11
    with pytest.raises(sacn.SacnError):
        sacn.decode_packet(bytes(packet))


def test_rejects_truncated_packet():
    packet = sacn.encode_packet(1, b"\x01\x02\x03", uuid.uuid4())
    with pytest.raises(sacn.SacnError):
        sacn.decode_packet(packet[:-2])


def test_rejects_nonzero_start_code():
    packet = bytearray(sacn.encode_packet(1, b"\x01", uuid.uuid4()))
    packet[125] = 0x01
    with pytest.raises(sacn.SacnError):
        sacn.decode_packet(bytes(packet))


def test_try_decode_returns_none_for_other_traffic():
    assert sacn.try_decode(b"not sacn at all") is None
    assert sacn.is_sacn_packet(sacn.encode_packet(1, b"\x00", uuid.uuid4()))
