import uuid

from eos_dmx import artnet, sacn
from eos_dmx.monitor import DmxMonitor


def build_monitor():
    changes = []
    monitor = DmxMonitor(
        universes=(),
        sacn_enabled=False,
        artnet_enabled=False,
        on_change=changes.append,
    )
    return monitor, changes


def test_sacn_change_detection():
    monitor, changes = build_monitor()
    cid = uuid.uuid4()
    monitor.handle_sacn(sacn.encode_packet(1, b"\x00\xff", cid))
    assert len(changes) == 1
    assert changes[0].changed == {2: 255}
    assert monitor.state("sacn", 1).non_zero() == {2: 255}

    monitor.handle_sacn(sacn.encode_packet(1, b"\x00\xff", cid))
    assert len(changes) == 1  # unchanged packet produces no callback

    monitor.handle_sacn(sacn.encode_packet(1, b"\x0a\xff", cid))
    assert changes[-1].changed == {1: 10}


def test_sequence_tracking():
    monitor, _ = build_monitor()
    cid = uuid.uuid4()
    monitor.handle_sacn(sacn.encode_packet(2, b"\x01", cid, sequence=1))
    monitor.handle_sacn(sacn.encode_packet(2, b"\x01", cid, sequence=2))
    state = monitor.state("sacn", 2)
    assert state.sequence_gaps == 0
    monitor.handle_sacn(sacn.encode_packet(2, b"\x01", cid, sequence=4))
    assert monitor.state("sacn", 2).sequence_gaps == 1
    monitor.handle_sacn(sacn.encode_packet(2, b"\x01", cid, sequence=4))
    assert monitor.state("sacn", 2).sequence_reorders == 1


def test_artnet_dmx_and_sync():
    monitor, changes = build_monitor()
    packet = artnet.encode_dmx(1, b"\x00\x7f", sequence=1)
    monitor.handle_artnet(packet)
    assert changes[-1].changed == {2: 127}
    assert monitor.state("artnet", 1).source == ""
    sync = artnet.ARTNET_ID + b"\x00\x52" + b"\x00\x0e" + b"\x00\x00"
    assert monitor.handle_artnet(sync) is None


def test_snapshot_shape():
    monitor, _ = build_monitor()
    monitor.handle_sacn(sacn.encode_packet(1, b"\x05", uuid.uuid4()))
    snapshot = monitor.snapshot()
    assert snapshot["sacn"][1]["slots"] == [5]
    assert snapshot["sacn"][1]["length"] == 1
    assert snapshot["sacn"][1]["protocol"] == "sacn"
