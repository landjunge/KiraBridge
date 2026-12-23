"""Verify editor binding and distinguish the displayed unit from the AX value."""

import pytest

from kirabridge import logic_mixer
from kirabridge.logic_control import Logic


@pytest.mark.parametrize("effect_in_editor", [True, False])
async def test_nested_slider_requires_channel_and_plugin_then_reads_the_display(
    monkeypatch, effect_in_editor
):
    class Editor(Logic):
        project = "Abnahme A.logicx - Tracks"
        editor = "Studio Grand"
        panel = {"element_token": "panel"}
        submit = True
        value = 0.3
        writes = []

        def __init__(self):
            pass

        async def check(self):
            pass

        async def children(self, element):
            return {
                "panel": [
                    {
                        "role": "AXGroup",
                        "title": "ChromaVerb" if effect_in_editor else "Space D",
                        "element_token": "body",
                    }
                ],
                "body": [{"role": "AXLayoutArea", "element_token": "layout"}],
                "layout": [{"role": "AXRow", "element_token": "row"}],
                "row": [
                    {
                        "role": "AXSlider",
                        "title": "Wet",
                        "value": self.value,
                        "value_description": f"{self.value:.0%}",
                        "enabled": True,
                    }
                ],
            }[element["element_token"]]

        async def transport(self):
            return {"playing": 0, "recording": 0}, {}, []

        async def set_value(self, node, value):
            self.writes.append(node["title"])
            self.value = value

    async def selected(_):
        return 1, "Studio Grand", {}

    async def slots(_, name):
        assert name == "Studio Grand"
        return [{"name": "ChromaVerb"}, {"name": "Space D"}]

    monkeypatch.setattr(logic_mixer, "selected", selected)
    monkeypatch.setattr(logic_mixer, "_slots", slots)
    ui = Editor()
    if not effect_in_editor:
        with pytest.raises(ValueError, match="Cannot bind editor"):
            await ui.parameter("ChromaVerb", "Wet", 0.3, 0.4)
        assert ui.writes == []
        return
    result = await ui.parameter("ChromaVerb", "Wet", 0.3, 0.4)
    assert ui.writes == ["Wet"]
    assert result == {
        "verified": True,
        "before": {"name": "Wet", "value": 0.3, "display_value": "30%"},
        "after": {"name": "Wet", "value": 0.4, "display_value": "40%"},
    }
