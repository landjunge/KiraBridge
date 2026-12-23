import socket
import threading

import pytest

from eos_dmx import osc
from eos_dmx.patch import (
    PatchEntry,
    PatchTable,
    absolute_address,
    parse_patch_messages,
    read_patch,
    split_absolute,
)


def patch_args(
    channel,
    *,
    label="Label",
    manufacturer="ETC_Fixtures",
    fixture_type="Generic_Dimmer",
    address=1,
    intensity=None,
    level=0,
    gel="",
    texts=("",) * 10,
    part_count=1,
    end=None,
):
    args = (
        0,
        f"uid-{channel}",
        label,
        manufacturer,
        fixture_type,
        address,
        intensity if intensity is not None else address,
        level,
        gel,
        *texts,
        part_count,
        end if end is not None else address,
    )
    assert len(args) == 21
    return args


def patch_message(channel, part, args, *, offset=0, total=21):
    return osc.OscMessage(
        f"/eos/out/get/patch/{channel}/{part}/list/{offset}/{total}", args
    )


def test_absolute_address_roundtrip():
    assert split_absolute(1) == (1, 1)
    assert split_absolute(512) == (1, 512)
    assert split_absolute(513) == (2, 1)
    assert absolute_address(2, 1) == 513
    assert absolute_address(3, 512) == 1536
    with pytest.raises(ValueError):
        split_absolute(0)


def test_parse_single_record():
    entries = parse_patch_messages([patch_message(7, 1, patch_args(7, address=513))])
    entry = entries[(7, 1)]
    assert entry.channel == 7
    assert entry.part == 1
    assert entry.address == 513
    assert entry.range.universe == 2
    assert entry.range.offset == 1
    assert entry.range.footprint == 1


def test_parse_split_record():
    args = patch_args(3, address=100, end=105, part_count=1)
    messages = [
        patch_message(3, 1, args[:10], offset=0, total=21),
        patch_message(3, 1, args[10:], offset=10, total=21),
    ]
    entries = parse_patch_messages(messages)
    entry = entries[(3, 1)]
    assert entry.address == 100
    assert entry.end_address == 105
    assert entry.range.footprint == 6


def test_parse_incomplete_record_is_skipped():
    args = patch_args(3, address=100)
    messages = [patch_message(3, 1, args[:10], offset=0, total=21)]
    assert parse_patch_messages(messages) == {}


def test_parse_rejects_overlapping_chunks():
    args = patch_args(3, address=100)
    messages = [
        patch_message(3, 1, args[:10], offset=0, total=21),
        patch_message(3, 1, args[9:], offset=9, total=21),
    ]
    assert parse_patch_messages(messages) == {}


def test_patch_table_owner_and_coverage():
    entry = PatchEntry(channel=1, part=1, address=513, end_address=516)
    table = PatchTable([entry])
    owner, slot = table.address_owner(2, 3)
    assert owner is entry
    assert slot == 2
    assert table.address_owner(2, 5) is None
    assert len(table.coverage()) == 4


class FakeEos:
    """Answer patch queries like Eos, including list splitting and show name."""

    def __init__(self, records, index_keys, *, show="Test Show"):
        self.records = records
        self.index_keys = index_keys
        self.show = show
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _send(self, conn, message):
        conn.sendall(osc.slip_encode(osc.encode_message(message.address, message.args)))

    def _serve(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            self._send(conn, osc.OscMessage("/eos/out/show/name", (self.show,)))
            decoder = osc.SlipDecoder()
            while True:
                data = conn.recv(65535)
                if not data:
                    return
                for frame in decoder.feed(data):
                    message = osc.decode_message(frame)
                    if message.address == "/eos/user":
                        self._send(conn, osc.OscMessage("/eos/out/user", message.args))
                    elif message.address == "/eos/get/patch/count":
                        self._send(
                            conn,
                            osc.OscMessage(
                                "/eos/out/get/patch/count", (len(self.index_keys),)
                            ),
                        )
                    elif message.address.startswith("/eos/get/patch/index/"):
                        index = int(message.address.rsplit("/", 1)[1])
                        key = self.index_keys[index]
                        record = self.records.get(key)
                        if record is not None:
                            self._send(conn, record)
                    elif message.address == "/eos/ping":
                        self._send(conn, osc.OscMessage("/eos/out/ping", message.args))
                    elif message.address.startswith("/eos/get/patch/"):
                        rest = message.address.split("/")[4:]
                        if len(rest) == 2 and rest[0].isdigit():
                            key = (int(rest[0]), int(rest[1]))
                            if key in self.records:
                                self._send(conn, self.records[key])

    def close(self):
        self.sock.close()


def test_read_patch_end_to_end():
    records = {
        (1, 1): patch_message(1, 1, patch_args(1, label="Front L", address=1)),
        (5, 1): patch_message(
            5,
            1,
            patch_args(5, label="Spot", address=513, end=516, part_count=2),
        ),
        (5, 2): patch_message(
            5, 2, patch_args(5, label="Spot Part 2", address=517, end=517, part_count=2)
        ),
    }
    server = FakeEos(records, [(1, 1), (5, 1), (5, 2)])
    try:
        table = read_patch(
            "127.0.0.1", server.port, timeout=2.0, expected_show="Test Show"
        )
    finally:
        server.close()
    by_channel = table.by_channel()
    assert sorted(by_channel) == [1, 5]
    assert by_channel[1][0].label == "Front L"
    assert by_channel[5][0].range.universe == 2
    assert by_channel[5][0].range.offset == 1
    assert len(by_channel[5]) == 2
    assert table.complete is True
    assert table.missing_count == 0


def test_read_patch_marks_incomplete():
    records = {(1, 1): patch_message(1, 1, patch_args(1, address=1))}
    server = FakeEos(records, [(1, 1), (5, 1)])
    try:
        table = read_patch("127.0.0.1", server.port, user=None, timeout=1.5)
    finally:
        server.close()
    assert table.complete is False
    assert table.missing_count == 1
    assert len(table.by_channel()) == 1


def test_read_patch_rejects_wrong_show():
    records = {(1, 1): patch_message(1, 1, patch_args(1, address=1))}
    server = FakeEos(records, [(1, 1)])
    try:
        with pytest.raises(osc.OscError, match="show changed"):
            read_patch(
                "127.0.0.1",
                server.port,
                timeout=1.5,
                expected_show="Other Show",
            )
    finally:
        server.close()
