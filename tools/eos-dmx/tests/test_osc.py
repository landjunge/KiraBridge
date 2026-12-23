import pytest

from eos_dmx import osc


def test_message_roundtrip():
    raw = osc.encode_message("/eos/get/patch/count")
    assert osc.decode_message(raw) == osc.OscMessage("/eos/get/patch/count", ())
    raw = osc.encode_message("/eos/ping", ("token", 7, 1.5))
    decoded = osc.decode_message(raw)
    assert decoded.address == "/eos/ping"
    assert decoded.args == ("token", 7, 1.5)


def test_slip_escapes_special_bytes():
    payload = b"/a\xc0b\xdbc"
    framed = osc.slip_encode(payload)
    assert b"\xc0" not in framed[:-1]
    decoder = osc.SlipDecoder()
    assert decoder.feed(framed) == [payload]


def test_split_at_every_boundary():
    framed = osc.slip_encode(osc.encode_message("/eos/ping", ("x",)))
    for split in range(len(framed) + 1):
        decoder = osc.SlipDecoder()
        frames = decoder.feed(framed[:split]) + decoder.feed(framed[split:])
        assert len(frames) == 1
        assert osc.decode_message(frames[0]).address == "/eos/ping"


def test_escape_split_between_feeds():
    decoder = osc.SlipDecoder()
    assert decoder.feed(b"/a\xdb") == []
    frames = decoder.feed(b"\xdcb\xc0")
    assert frames == [b"/a\xc0b"]


def test_rejects_missing_type_tags():
    raw = osc._osc_string("/eos/ping") + osc._osc_string("i")
    with pytest.raises(osc.OscError):
        osc.decode_message(raw)
