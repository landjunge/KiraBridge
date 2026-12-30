"""Evidence per DAW and the stops that follow from it. No application is involved."""

import pytest
from pydantic import ValidationError
from test_mcu_batch import FADER, Clock, Synthetic, batch, run

from kirabridge import automation_points, daw_profiles

OTHERS = [name for name in daw_profiles.PROFILES if name != "logic"]


def test_the_planned_applications_are_listed():
    assert list(daw_profiles.PROFILES) == [
        "logic",
        "cubase",
        "ableton_live",
        "reaper",
        "studio_one",
        "bitwig",
        "fl_studio",
        "pro_tools",
    ]
    assert daw_profiles.PROFILES["pro_tools"].protocol == "hui"


@pytest.mark.parametrize("daw", OTHERS)
def test_speaking_the_protocol_marks_nothing_as_supported(daw):
    row = daw_profiles.PROFILES[daw].row()
    assert {cell["any"] for cell in row.values()} == {daw_profiles.UNVERIFIED}
    assert daw_profiles.OBSERVED not in {cell["surface"] for cell in row.values()}


@pytest.mark.parametrize("daw", list(daw_profiles.PROFILES))
def test_points_are_not_a_surface_function_and_live_modes_are_separate(daw):
    profile = daw_profiles.PROFILES[daw]
    for capability in daw_profiles.POINTS:
        assert profile.surface_status(capability) == daw_profiles.NOT_IN_PROTOCOL
        expected = daw_profiles.PARTIAL if daw == "logic" else daw_profiles.UNVERIFIED
        assert profile.status(capability) == expected
    for capability in daw_profiles.LIVE_AUTOMATION:
        assert profile.status(capability) == daw_profiles.UNVERIFIED


@pytest.mark.parametrize("daw", [d for d in OTHERS if d != "pro_tools"])
def test_an_unverified_application_is_simulated_but_never_written(daw):
    clock = Clock()
    surface = Synthetic(clock)
    planned = run(batch(FADER, daw=daw, dry_run=True), surface, clock)
    assert planned["status"] == "simulated"
    assert planned["unverified"] == ["fader", "track_names"]
    real = run(batch(FADER, daw=daw), surface, clock)
    assert real["status"] == "refused" and surface.writes == []


def test_pro_tools_waits_for_a_hui_profile_and_plugins_stay_display_only():
    clock = Clock()
    surface = Synthetic(clock)
    assert "hui" in run(batch(FADER, daw="pro_tools", dry_run=True), surface, clock)["reason"]
    plugin = {"op": "plugin", "channel": "a", "plugin": "EQ", "parameter": "Gain", "value": 0.2}
    assert run(batch(plugin), surface, clock)["unverified"] == ["plugin_parameter"]
    assert surface.writes == []


def request(**changes):
    return {
        "format": automation_points.FORMAT,
        "daw": "reaper",
        "op": "create",
        "time_unit": "beats",
        "target": {"track": {"number": 1, "name": "Test 1"}, "parameter": "volume"},
        "points": [{"at": 0.0, "value": 0.5}, {"at": 4.0, "value": 0.25}],
        **changes,
    }


@pytest.mark.parametrize("daw", list(daw_profiles.PROFILES))
def test_every_points_request_stops_without_changing_anything(daw):
    result = automation_points.check(request(daw=daw, dry_run=False))
    assert (result["status"], result["evidence"], result["changed"]) == (
        "refused",
        "observed_partially" if daw == "logic" else "unverified",
        False,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"time_unit": "bars"},
        {"points": [{"at": 4.0, "value": 0.5}, {"at": 0.0, "value": 0.5}]},
        {"points": [{"at": 0.0, "value": 1.5}]},
        {"points": [{"at": float("nan"), "value": 0.5}]},
        {"points": []},
        {"script": "os.system"},
        {"target": {"track": {"number": 1, "name": "a"}, "parameter": "plugin"}},
        {"op": "read", "points": None},
    ],
)
def test_malformed_points_requests_are_rejected(changes):
    with pytest.raises(ValidationError):
        automation_points.check(request(**changes))


def test_read_and_edit_requests_have_their_own_shape():
    base = {k: v for k, v in request().items() if k != "points"}
    read = automation_points.check({**base, "op": "read", "start": 0.0, "end": 8.0})
    edit = {"at": 4.0, "expect": 0.25, "value": 0.3}
    changed = automation_points.check({**base, "op": "edit", "edits": [edit]})
    assert read["capability"] == "automation_points_read"
    assert changed["capability"] == "automation_points_edit"
    with pytest.raises(ValueError, match="op must be"):
        automation_points.check({**base, "op": "delete"})
