"""Bind tracks by number and name, step faders and read them back, on a synthetic Logic tree."""

import pytest

from kirabridge import logic_mixer
from kirabridge.logic_control import Logic


class Synthetic(Logic):
    """Headers and sliders as Logic 12 exposes them; a step moves one unit."""

    def __init__(self, number, name, tracks=("Studio Grand", "Taiko Drums", "Taiko Drums")):
        super().__init__(None, self.press_step, "Test.logicx - Spuren", name, "t1", number)
        self.tracks, self.focus, self.stuck = tracks, 1, False
        self.values = {"pan": 64, "volume": 173}
        self.actions = []

    async def check(self):
        pass

    async def children(self, element):
        token = element.get("element_token")
        if token == "window":
            return [{"role": "AXGroup", "description": "Spuren", "element_token": "tracks"}]
        if token == "tracks":
            return [{"role": "AXGroup", "description": "Spuren Titel", "element_token": "rail"}]
        if token == "rail":
            return [
                {
                    "role": "AXLayoutItem",
                    "description": f"Spur {index} „{name}“",
                    "selected": index == self.focus,
                    "element_token": f"track{index}",
                }
                for index, name in enumerate(self.tracks, 1)
            ]
        index = int(token.removeprefix("track"))
        return [
            {
                "role": "AXRadioButton",
                "description": "Hat Fokus",
                "value": int(index == self.focus),
                "actions": ["AXPress"],
                "element_token": f"focus{index}",
            },
            {"role": "AXSlider", "description": "", "element_token": "pan", "value": 64},
            {"role": "AXSlider", "description": "Volume", "element_token": "volume", "value": 173},
        ]

    async def press(self, node, action="press"):
        self.actions.append(node["element_token"])
        self.focus = int(node["element_token"].removeprefix("focus"))

    async def inspect(self, node, **extra):
        token = node["element_token"]
        value = self.values[token]
        return {"element": {"value": value, "revision": str(value)}}

    async def press_step(self, operation, args, step):
        assert operation == "accessibility.action"
        self.actions.append(args["action"])
        if not self.stuck:
            delta = 1 if args["action"] == "increment" else -1
            self.values[args["element_token"]] += delta
        return {"state": "completed"}


@pytest.fixture
def ui_window(monkeypatch):
    async def no_slots(*_):
        return None

    monkeypatch.setattr(logic_mixer, "_slots", no_slots)

    def build(*args, **kwargs):
        ui = Synthetic(*args, **kwargs)
        ui.window = {"element_token": "window"}
        return ui

    return build


async def test_number_and_name_focus_one_of_two_equal_tracks(ui_window):
    ui = ui_window(3, "Taiko Drums")
    result = await logic_mixer.select_track(ui, 3)
    assert result["verified"] and result["after"] == {"track": "Taiko Drums", "number": 3}
    assert ui.actions == ["focus3"]
    assert (await logic_mixer.selected(ui))[:2] == (3, "Taiko Drums")


async def test_wrong_name_for_the_number_changes_nothing(ui_window):
    ui = ui_window(1, "Taiko Drums")
    with pytest.raises(ValueError, match="Track 1 is 'Studio Grand'"):
        await logic_mixer.select_track(ui, 1)
    assert ui.actions == [] and ui.focus == 1


async def test_name_alone_stays_ambiguous_for_equal_tracks(ui_window):
    ui = ui_window(None, "Taiko Drums")
    ui.focus = 2
    with pytest.raises(ValueError, match="provide track_number"):
        await logic_mixer.selected(ui)


async def test_pan_steps_to_the_target_instead_of_writing_it(ui_window):
    ui = ui_window(2, "Taiko Drums")
    ui.focus = 2
    assert await ui.step_to({"element_token": "pan"}, 55) == 55
    assert ui.actions == ["decrement"] * 9


async def test_a_step_without_progress_stops_and_reports_the_value(ui_window):
    ui = ui_window(2, "Taiko Drums")
    ui.stuck = True
    assert await ui.step_to({"element_token": "pan"}, 55) == 64
    assert ui.actions == ["decrement"]


@pytest.mark.parametrize(
    "description",
    ["Spur 1 „Trap Heat“, stumm", "Track 1 “Trap Heat”, muted", 'Track 1 "Trap Heat"'],
)
async def test_selected_track_status_suffix_is_not_its_name(ui_window, description):
    ui = ui_window(None, "Trap Heat")
    header = {"selected": True, "description": description}
    assert await logic_mixer.selected(ui, [header]) == (1, "Trap Heat", header)
    header["description_truncated"] = True
    with pytest.raises(ValueError, match="Unreadable"):
        await logic_mixer.selected(ui, [header])


async def test_muted_duplicate_still_requires_number(ui_window):
    ui = ui_window(None, "Strings")
    headers = [
        {"selected": True, "description": "Spur 1 „Strings“"},
        {"selected": False, "description": "Spur 2 „Strings“, stumm"},
    ]
    with pytest.raises(ValueError, match="ambiguous"):
        await logic_mixer.selected(ui, headers)
    ui.number = 1
    assert await logic_mixer.selected(ui, headers) == (1, "Strings", headers[0])


def test_mute_inside_quotes_is_part_of_the_name():
    assert logic_mixer._identity({"description": "Spur 3 „Bass, stumm“"}) == (3, "Bass, stumm")
    with pytest.raises(ValueError):
        logic_mixer._identity({"description": "Spur 3 „Bass“, unrecognized"})
