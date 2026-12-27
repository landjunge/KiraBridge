"""The route to the open Logic project, against a synthetic App Atlas adapter."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kirabridge.appcards import execute, schema
from kirabridge.bridge_core.models import UncertainExecution


class Blocked(Exception):
    pass


class Uncertain(RuntimeError):
    pass


def plan(reply):
    def run(route, values):
        if isinstance(reply, Exception):
            raise reply
        return reply

    live = SimpleNamespace(run=run, Blocked=Blocked, Uncertain=Uncertain)
    return {"route": {"adapter": "macos.logic.live"}, "values": {}, "live": live}


def test_reads_and_writes_are_named_with_their_effect():
    operations = schema.ADAPTER_OPS["macos.logic.live"]
    by_effect = {}
    for name, operation in operations.items():
        by_effect.setdefault(operation[0], set()).add(name)
    assert by_effect["read"] == {
        "tracks",
        "mixer",
        "transport",
        "parameters",
        "automation_points",
        "presets",
        "regions",
        "markers",
        "dialogs",
    }
    assert by_effect["destructive"] == {
        "remove_effect",
        "remove_send",
        "replace_effect",
        "move_effect",
        "delete_region",
        "delete_marker",
        "answer_dialog",
        "delete_track",
        "clear_automation",
    }
    assert set(by_effect) == {"read", "write", "destructive"}


@pytest.mark.parametrize(
    "reply,expected",
    [
        ({"accepted": True, "value": {"a": 1}}, {"success": True, "value": {"a": 1}}),
        (
            {"accepted": False, "error": "mixer_not_open", "value": None},
            {"success": False, "error": "mixer_not_open", "outcome": "rejected"},
        ),
        (
            {"accepted": False, "error": "value_not_reached", "value": {"after": 3}},
            {
                "success": False,
                "error": "value_not_reached",
                "outcome": "failed",
                "value": {"after": 3},
            },
        ),
        (
            Blocked("not a live Logic route"),
            {"success": False, "error": "not a live Logic route", "outcome": "rejected"},
        ),
    ],
)
def test_outcomes(reply, expected):
    assert execute.run_adapter(plan(reply)) == expected


def test_an_error_after_writing_began_stays_unknown():
    with pytest.raises(UncertainExecution):
        execute.run_adapter(plan(Uncertain("lost")))


def test_pin_names_every_operation_and_its_evidence():
    pin = json.loads((Path(__file__).parents[1] / "docs/logic-live-pin.json").read_text("utf-8"))
    shipped, open_ = set(pin["card"]["action_digests"]), set(pin["without_evidence"])
    assert pin["card"]["actions"] == len(shipped) and not shipped & open_
    assert shipped | open_ == set(schema.ADAPTER_OPS["macos.logic.live"])
    assert len(pin["atlas"]["commit"]) == 40
    assert len(pin["adapter"]["fingerprint"]) == len(pin["card"]["package_sha256"]) == 64
