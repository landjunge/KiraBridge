import pytest

from kirabridge.midi_keys import KeyBinding, KeyMap


def test_mcu_key_sends_the_mcu_button_to_the_surface():
    key = KeyMap().set("sichern", "mcu", label="Sichern", button="save")
    assert key.messages(True) == ("mcu", [0x90, 80, 0x7F])
    assert key.messages(False) == ("mcu", [0x90, 80, 0x00])


def test_learn_keys_get_distinct_stable_notes_on_channel_16():
    keys = KeyMap()
    a = keys.set("neues-projekt", "learn", label="Neues leeres Projekt")
    b = keys.set("other", "learn")
    assert (a.note, b.note) == (0, 1)
    assert a.messages(True) == ("keys", [0x9F, 0, 0x7F])
    again = keys.set("neues-projekt", "learn", label="renamed")
    assert again.note == 0  # Logic's learned assignment must survive an edit
    keys.remove("neues-projekt")
    assert keys.set("third", "learn").note == 0  # freed notes are reused


def test_switching_kind_changes_binding_cleanly():
    keys = KeyMap()
    keys.set("k", "learn")
    assert keys.set("k", "mcu", button="stop").note is None
    assert keys.set("k", "learn").note == 0


def test_full_learn_pool():
    keys = KeyMap()
    for i in range(128):
        keys.set(f"k{i}", "learn")
    with pytest.raises(ValueError, match="128"):
        keys.set("one-more", "learn")


@pytest.mark.parametrize(
    "args",
    [
        ("Bad Id", "mcu", "", "save", None),
        ("k", "weird", "", None, None),
        ("k", "mcu", "", "nope", None),
        ("k", "mcu", "", "save", 3),
        ("k", "mcu", "", None, None),
        ("k", "learn", "", "save", 5),
        ("k", "learn", "", None, 128),
        ("k", "learn", "", None, None),
        ("k", "mcu", "x" * 81, "save", None),
    ],
)
def test_invalid_bindings_are_rejected(args):
    with pytest.raises(ValueError):
        KeyBinding(*args)


def test_roundtrip_and_duplicate_notes_on_load():
    keys = KeyMap()
    binding = keys.set("a", "learn")
    assert KeyBinding.from_dict(binding.to_dict()) == binding
    other = KeyMap()
    other.load(binding)
    with pytest.raises(ValueError):
        other.load(KeyBinding("b", "learn", note=binding.note))
    with pytest.raises(ValueError):
        KeyBinding.from_dict({"id": "a", "kind": "mcu", "extra": 1})
