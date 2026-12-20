import pytest

from kirabridge.midi_router import MidiRouter, RouteRule


def rule(**kw):
    base = {"id": "r1", "source": "Keys", "target": "Synth"}
    return RouteRule(**{**base, **kw})


def test_default_rule_forwards_channel_messages_but_not_sysex():
    r = rule()
    assert r.apply([0x90, 60, 100]) == [0x90, 60, 100]
    assert r.apply([0xE2, 1, 2]) == [0xE2, 1, 2]
    assert r.apply([0xF0, 1, 0xF7]) is None
    assert r.apply([0xF8]) is None  # realtime is not a channel message


def test_sysex_forwarded_only_when_requested_and_valid():
    r = rule(kinds=("sysex",))
    assert r.apply([0xF0, 1, 2, 0xF7]) == [0xF0, 1, 2, 0xF7]
    assert r.apply([0xF0, 1, 0x90, 0xF7]) is None
    assert r.apply([0x90, 60, 1]) is None


def test_channel_filter_and_rewrite():
    r = rule(channels=(1, 3), to_channel=10)
    assert r.apply([0x90, 60, 90]) == [0x99, 60, 90]
    assert r.apply([0xB2, 7, 64]) == [0xB9, 7, 64]
    assert r.apply([0x91, 60, 90]) is None


def test_transpose_range_and_bounds():
    r = rule(transpose=12, note_low=40, note_high=100)
    assert r.apply([0x90, 60, 90]) == [0x90, 72, 90]
    assert r.apply([0x80, 60, 0]) == [0x80, 72, 0]
    assert r.apply([0x90, 30, 90]) is None  # below range
    assert r.apply([0x90, 100, 90]) == [0x90, 112, 90]  # upper edge of the range is inside
    assert r.apply([0x90, 101, 90]) is None  # above the range


def test_transpose_never_wraps_outside_midi_range():
    assert rule(transpose=12).apply([0x90, 120, 90]) is None
    assert rule(transpose=-12).apply([0x90, 5, 90]) is None
    assert rule(transpose=12).apply([0xB0, 120, 90]) == [0xB0, 120, 90]  # CC untouched


def test_cc_filter_and_kinds():
    r = rule(kinds=("cc",), cc_numbers=(1, 7))
    assert r.apply([0xB0, 7, 5]) == [0xB0, 7, 5]
    assert r.apply([0xB0, 64, 5]) is None
    assert r.apply([0x90, 60, 5]) is None


def test_truncated_messages_are_dropped():
    assert rule().apply([0x90, 60]) is None
    assert rule().apply([0xC0]) is None
    assert rule().apply([0xC0, 5]) == [0xC0, 5]


def test_disabled_rule_forwards_nothing():
    assert rule(enabled=False).apply([0x90, 60, 1]) is None


@pytest.mark.parametrize(
    "kw",
    [
        {"id": ""},
        {"id": "Bad Id"},
        {"source": ""},
        {"target": "Keys"},
        {"kinds": ()},
        {"kinds": ("bogus",)},
        {"channels": (0,)},
        {"channels": (17,)},
        {"to_channel": 0},
        {"transpose": 49},
        {"transpose": True},
        {"note_low": 70, "note_high": 60},
        {"cc_numbers": (128,)},
        {"enabled": "yes"},
    ],
)
def test_invalid_rules_are_rejected(kw):
    with pytest.raises(ValueError):
        rule(**kw)


def test_rule_roundtrips_through_dict_and_rejects_unknown_fields():
    r = rule(channels=(2,), transpose=-5, kinds=("note", "cc"))
    assert RouteRule.from_dict(r.to_dict()) == r
    with pytest.raises(ValueError):
        RouteRule.from_dict({**r.to_dict(), "extra": 1})
    with pytest.raises(ValueError):
        RouteRule.from_dict({**r.to_dict(), "channels": "1"})
    with pytest.raises(ValueError):
        RouteRule.from_dict("nope")


def test_set_replaces_and_remove_forgets():
    router = MidiRouter()
    router.set(rule(transpose=1))
    router.set(rule(transpose=2))
    assert len(router.rules) == 1 and router.rules["r1"].transpose == 2
    assert router.remove("r1") is True and router.remove("r1") is False
    assert router.describe() == []
