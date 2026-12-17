import socket

from eos_dmx import artnet, sacn
from eos_dmx.sender import ArtNetSender, SacnSender


def test_sacn_sender_roundtrip():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(2.0)
    port = receiver.getsockname()[1]
    sender = SacnSender(target="127.0.0.1", port=port)
    try:
        sender.send_values(3, {1: 255, 512: 7})
        data, _ = receiver.recvfrom(2048)
    finally:
        sender.close()
        receiver.close()
    packet = sacn.decode_packet(data)
    assert packet.universe == 3
    assert packet.slots[0] == 255
    assert packet.slots[511] == 7
    assert packet.source_name == "eos-dmx"


def test_sacn_sender_sequences_per_universe():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(2.0)
    port = receiver.getsockname()[1]
    sender = SacnSender(target="127.0.0.1", port=port)
    try:
        sender.send_values(1, {1: 1})
        first = sacn.decode_packet(receiver.recvfrom(2048)[0])
        sender.send_values(1, {1: 2})
        second = sacn.decode_packet(receiver.recvfrom(2048)[0])
        sender.send_values(2, {1: 1})
        third = sacn.decode_packet(receiver.recvfrom(2048)[0])
    finally:
        sender.close()
        receiver.close()
    assert first.sequence == 0
    assert second.sequence == 1
    assert third.sequence == 0


def test_artnet_sender_roundtrip():
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(2.0)
    port = receiver.getsockname()[1]
    sender = ArtNetSender(target="127.0.0.1", port=port)
    try:
        sender.send_values(5, {1: 128, 2: 64})
        data, _ = receiver.recvfrom(2048)
    finally:
        sender.close()
        receiver.close()
    packet = artnet.decode_dmx(data)
    assert packet.universe == 5
    assert packet.slots[:2] == b"\x80\x40"
