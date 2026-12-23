"""Reproduce the missing search-field token and verify independent patch readback."""

import pytest

from kirabridge import logic_patches as patches


@pytest.mark.parametrize("observed_patch", ["Warm Synth Pad", "Classic Pad"])
async def test_confirm_uses_fresh_token_and_readback_binds_patch_to_track(
    monkeypatch, observed_patch
):
    class Logic:
        window = {}
        track = "Classic Pad"
        changed = False

        async def check(self):
            pass

        async def children(self, _):
            return [{"role": "AXGroup", "title": "Library"}]

        async def strip(self, expected_name=None):
            assert expected_name in (None, "Classic Pad", "Warm Synth Pad")
            return {}

        async def set_value(self, node, value):
            assert (node["element_token"], value) == ("pre-search", "Warm Synth Pad")

        async def inspect(self, node):
            if node["element_token"] == "patch-row":
                return {"value": "Warm Synth Pad", "element": {"position": [1, 2]}}
            assert node["element_token"] == "new-field"
            return {
                "value": "Warm Synth Pad",
                "element_token": "live-field",
                "element": {"role": "AXTextField", "revision": "new-revision"},
            }

        async def press(self, node, action):
            assert action == "confirm"
            assert (node["element_token"], node["revision"]) == ("live-field", "new-revision")

        async def click(self, node):
            assert node["element_token"] == "patch-row"
            self.changed = True

    searches = iter(("pre-search", "new-field"))

    async def search(_):
        return {"element_token": next(searches)}

    async def slots(ui, _):
        return ["Alchemy"] if ui.changed else ["ES2"]

    async def current_patch(ui):
        return observed_patch if ui.changed else "Classic Pad"

    async def selected(ui):
        return 16, "Warm Synth Pad" if ui.changed else "Classic Pad", {}

    async def hit(_, patch):
        assert patch == "Warm Synth Pad"
        return {"element_token": "patch-row", "position": [1, 2]}

    async def immediate(_):
        pass

    monkeypatch.setattr(patches, "_search", search)
    monkeypatch.setattr(patches, "_slots", slots)
    monkeypatch.setattr(patches, "_patch_name", current_patch)
    monkeypatch.setattr(patches, "_hit", hit)
    monkeypatch.setattr(patches.tracks, "selected", selected)
    monkeypatch.setattr(patches.asyncio, "sleep", immediate)
    result = await patches.load_patch(Logic(), "Warm Synth Pad")
    assert result["before"]["slots"] == ["ES2"]
    assert result["after"] == {
        "number": 16,
        "track": "Warm Synth Pad",
        "patch": observed_patch,
        "slots": ["Alchemy"],
    }
    assert result["verified"] is (observed_patch == "Warm Synth Pad")
