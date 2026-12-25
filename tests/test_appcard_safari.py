"""Safari tab actions in appcard.run: what a caller gets back from the Atlas adapter."""

import pytest

from kirabridge.appcards import execute, schema
from kirabridge.bridge_core.models import UncertainExecution


class Safari:
    class Blocked(Exception):
        pass

    class Uncertain(Exception):
        pass

    def __init__(self, reply):
        self.reply = reply

    def run(self, route, values):
        if isinstance(self.reply, Exception):
            raise self.reply
        return dict(self.reply)


def run(reply):
    route = {"adapter": "macos.safari", "operation": "close"}
    plan = {"script": Safari(reply), "app_name": "Safari", "route": route, "values": {}}
    return execute.run_adapter(plan)


def test_the_adapters_own_read_back_is_reported():
    reply = {"accepted": True, "value": {"closed": 1}, "verification": "absent"}
    assert run(reply) == {"success": True, "value": {"closed": 1}, "verification": "absent"}


def test_an_unconfirmed_change_says_not_to_repeat_it():
    result = run({"accepted": True, "value": None, "verification": "not_confirmed"})
    assert result["success"] and "Nicht wiederholen" in result["blocker"]


def test_several_matching_tabs_are_offered_instead_of_one_being_taken():
    result = run({"accepted": False, "error": "ambiguous_target", "choices": [{"tab": "a"}]})
    assert result["outcome"] == "rejected" and result["choices"] == [{"tab": "a"}]


def test_nothing_done_and_unknown_outcome_stay_apart():
    assert run(Safari.Blocked("url must be http"))["outcome"] == "rejected"
    with pytest.raises(UncertainExecution):
        run(Safari.Uncertain("lost"))


def test_the_schema_knows_the_seven_operations():
    assert set(schema.ADAPTER_OPS["macos.safari"]) == {
        "tabs",
        "find",
        "read",
        "open",
        "navigate",
        "select",
        "close",
    }


def test_notes_runs_the_same_way_and_appending_asks_for_the_destructive_right():
    route = {"adapter": "macos.notes", "operation": "read"}
    reply = {"accepted": True, "value": {"text": "a"}}
    plan = {"script": Safari(reply), "app_name": "Notes", "route": route, "values": {}}
    assert execute.run_adapter(plan) == {"success": True, "value": {"text": "a"}}
    assert schema.ADAPTER_OPS["macos.notes"]["append"][0] == "destructive"
