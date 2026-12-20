import pytest

from kirabridge import mcu
from kirabridge.mcu import McuSurface


def test_button_notes_match_the_published_mcu_map():
    assert mcu.BUTTONS["rec1"] == 0 and mcu.BUTTONS["rec8"] == 7
    assert mcu.BUTTONS["solo1"] == 8 and mcu.BUTTONS["mute1"] == 16
    assert mcu.BUTTONS["select1"] == 24 and mcu.BUTTONS["vpot1"] == 32
    expected = {
        "assign_track": 40, "bank_left": 46, "bank_right": 47, "flip": 50, "f1": 54, "f8": 61,
        "shift": 70, "read_off": 74, "group": 79, "save": 80, "enter": 83, "markers": 84,
        "click": 89, "rewind": 91, "fast_forward": 92, "stop": 93, "play": 94, "record": 95,
        "up": 96, "zoom": 100, "scrub": 101,
        "fader_touch1": 104, "fader_touch9": 112,
    }  # fmt: skip
    for name, note in expected.items():
        assert mcu.BUTTONS[name] == note, name
    assert len(set(mcu.BUTTONS.values())) == len(mcu.BUTTONS)


def test_surface_messages_to_host():
    assert mcu.button_message("play", True) == [0x90, 94, 0x7F]
    assert mcu.button_message("play", False) == [0x90, 94, 0x00]
    assert mcu.fader_messages(2, 1.0) == [
        [0x90, 106, 0x7F],
        [0xE2, 0x7F, 0x7F],
        [0x90, 106, 0x00],
    ]
    assert mcu.fader_messages(8, 0.0)[1] == [0xE8, 0, 0]
    assert mcu.vpot_message(0, 1) == [0xB0, 0x10, 0x01]
    assert mcu.vpot_message(7, -3) == [0xB0, 0x17, 0x43]
    assert mcu.jog_message(-1) == [0xB0, 0x3C, 0x41]


@pytest.mark.parametrize(
    "call",
    [
        lambda: mcu.button_message("nope", True),
        lambda: mcu.fader_messages(9, 0.5),
        lambda: mcu.fader_messages(0, 1.5),
        lambda: mcu.fader_messages(0, True),
        lambda: mcu.vpot_message(8, 1),
        lambda: mcu.vpot_message(0, 0),
        lambda: mcu.jog_message(64),
    ],
)
def test_surface_messages_reject_invalid_input(call):
    with pytest.raises(ValueError):
        call()


def test_handshake_replies_and_confirms_without_verifying_response():
    surface = McuSurface()
    assert surface.handshake == "waiting"
    (query,) = surface.receive(mcu.sysex(mcu.CMD_DEVICE_QUERY))
    assert query[:6] == [0xF0, 0, 0, 0x66, 0x14, 0x01] and query[-1] == 0xF7
    assert bytes(query[6:13]) == mcu.SERIAL and len(query) == 6 + 7 + 4 + 1
    assert surface.handshake == "query_sent"
    reply = mcu.sysex(mcu.CMD_HOST_REPLY, [*mcu.SERIAL, 1, 2, 3, 4])
    assert surface.receive(reply) == [mcu.sysex(mcu.CMD_HOST_CONFIRM, mcu.SERIAL)]
    assert surface.handshake == "confirmed"


def test_reply_for_another_serial_is_ignored():
    surface = McuSurface()
    assert surface.receive(mcu.sysex(mcu.CMD_HOST_REPLY, [*b"OTHER00", 1, 2, 3, 4])) == []
    assert surface.handshake == "waiting"
    assert surface.counters["sysex_unhandled"] == 1


def test_host_state_is_tracked():
    surface = McuSurface()
    surface.receive([0x90, mcu.BUTTONS["play"], 0x7F])
    surface.receive([0x90, mcu.BUTTONS["solo2"], 0x01])
    surface.receive([0x90, mcu.BUTTONS["mute1"], 0x7F])
    surface.receive([0x80, mcu.BUTTONS["mute1"], 0x00])
    surface.receive([0xE3, 0x7F, 0x7F])
    surface.receive([0xB0, 0x31, 0b01100101])  # strip 2: dot on, mode 2, value 5
    surface.receive([0xD0, 0x4B])  # strip 4 level 11
    surface.receive([0xD0, 0x4E])  # strip 4 overload set
    snap = surface.snapshot()
    assert snap["leds"] == {"play": "on", "solo2": "blink"}
    assert snap["faders"][3] == 1.0 and snap["faders"][0] == 0.0
    assert snap["rings"][1] == {"mode": 2, "value": 5, "dot": True}
    assert snap["meters"][4] == 0x0B and snap["overload"][4] is True
    assert snap["revision"] == 8


def test_lcd_text_and_strip_cells():
    surface = McuSurface()
    surface.receive(mcu.sysex(mcu.CMD_LCD, [0x00, *b"Kick   Snare  "]))
    surface.receive(mcu.sysex(mcu.CMD_LCD, [0x38, *b"-3.0dB 0.0dB  "]))
    display = surface.snapshot()["display"]
    assert display["upper"] == "Kick   Snare"
    assert display["strip_upper"][:2] == ["Kick", "Snare"]
    assert display["lower"].startswith("-3.0dB") and display["strip_lower"][1] == "0.0dB"


def test_lcd_write_past_the_buffer_is_clipped():
    surface = McuSurface()
    surface.receive(mcu.sysex(mcu.CMD_LCD, [0x6E, *b"abcdef"]))
    assert surface.lcd[110:] == ["a", "b"]


def test_timecode_digits_read_right_to_left():
    surface = McuSurface()
    # "01.02": CC 0x40 is the rightmost digit; bit 6 adds a dot after the character.
    for controller, char, dot in ((0x40, "2", False), (0x41, "0", True), (0x42, "1", False)):
        surface.receive([0xB0, controller, ord(char) & 0x3F | (0x40 if dot else 0)])
    assert surface.timecode_text().endswith("10.2")  # leading digits stay blank


def test_unknown_and_foreign_messages_are_counted_not_applied():
    surface = McuSurface()
    assert surface.receive([]) == []
    assert surface.receive([0xF0, 0x7E, 0x00, 0xF7]) == []  # other manufacturer
    assert surface.receive([0xF0, 0, 0, 0x66, 0x14, 0x7F, 0xF7]) == []
    assert surface.receive([0xB5, 0x10, 1]) == []
    assert surface.counters["ignored"] == 3 and surface.counters["sysex_unhandled"] == 1
    assert surface.revision == 0


def test_reset_clears_state_but_keeps_connection_and_counters():
    surface = McuSurface()
    surface.receive(mcu.sysex(mcu.CMD_DEVICE_QUERY))
    surface.receive([0xE0, 1, 1])
    surface.receive(mcu.sysex(mcu.CMD_RESET))
    assert surface.faders[0] == 0 and surface.handshake == "query_sent"
    assert surface.counters["received"] == 3


def test_validate_sysex():
    assert mcu.validate_sysex([0xF0, 1, 2, 0xF7]) == (0xF0, 1, 2, 0xF7)
    for bad in ([0xF0, 1], [1, 2, 0xF7], [0xF0, 0x80, 0xF7], [0xF0, 1, 0xF6], "x"):
        with pytest.raises(ValueError):
            mcu.validate_sysex(bad)
