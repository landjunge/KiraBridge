"""`appcard.run` along the optimal path, with stand-ins for App Atlas' rules and the app."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from kirabridge.appcards import execute, optimal


class Stop(Exception):
    def __init__(self, step, blocker, choices=()):
        self.step, self.blocker, self.choices = step, blocker, list(choices)


def action(command, effect, *names):
    params = {n: {"type": "app_object" if n != "value" else "text"} for n in names}
    route = {"id": "jxa", "kind": "apple_event", "command": command, "class": "note"}
    return {"id": command, "effect": effect, "params": params, "routes": [route]}


def plan(subject, values, app, **pathway):
    calls = []

    def invoke(adapter, operation, params, *, timeout, grants):
        calls.append(operation)
        status, data, error = app(operation, params)
        return SimpleNamespace(status=status, data=data, error=error)

    built = {
        "action": subject,
        "card": {"app": {"id": "com.apple.Notes"}},
        "route": subject["routes"][0],
        "values": values,
        "targets": {},
        "steps": [("launch", {}), (subject["routes"][0]["command"], values)],
        "timeout": 1,
        "shared": SimpleNamespace(invoke=invoke, permission=lambda a, op: op),
        "adapter": SimpleNamespace(
            operations={o: o for o in ("launch", "get", "set", "make", "list")}, dictionary={}
        ),
        "pathway": SimpleNamespace(Stop=Stop, stamps=lambda a, v: {}, **pathway),
        "translate": lambda route, given: (route["command"], dict(given)),
        "check": lambda given: None,
    }
    return built, calls


def answers(operation, params):
    return "ok", {"value": {"id": "N1"}}, None


def test_an_omitted_target_is_resolved_then_the_change_is_checked_once():
    def resolve(app, route, name, given, call, known):
        assert given is None
        return "F-default"

    def verify(card, subject, route, values, reply, execute_read, before):
        assert values["container"] == "F-default" and reply == {"value": "N1"}
        return "exists", True

    built, calls = plan(
        action("make", "write", "container"), {}, answers, resolve=resolve, verify=verify
    )
    result = execute.run_apple(built)
    assert (result["success"], result["verification"]) == (True, "exists")
    assert calls == ["launch", "make"] and built["targets"] == {"container": "F-default"}


@pytest.mark.parametrize("outcome", ["mismatch", "broken"])
def test_an_unconfirmed_change_stays_done_and_is_never_repeated(outcome):
    def verify(card, subject, route, values, reply, execute_read, before):
        if outcome == "broken":
            raise RuntimeError("cannot read")
        return "readback", False

    built, calls = plan(
        action("set", "write", "object", "value"),
        {"object": "kbref:[]", "value": "x"},
        answers,
        verify=verify,
    )
    result = execute.run_apple(built)
    assert (result["success"], result["verification"]) == (True, "not_confirmed")
    assert "Nicht wiederholen" in result["blocker"] and calls.count("set") == 1


@pytest.mark.parametrize(
    "blocker,error", [("mehrdeutig", "ambiguous_target"), ("fehlt", "target_required")]
)
def test_nothing_runs_without_one_clear_target(blocker, error):
    def resolve(app, route, name, given, call, known):
        raise Stop(3, blocker, ["a", "b"] if blocker == "mehrdeutig" else [])

    built, calls = plan(action("make", "write", "container"), {}, answers, resolve=resolve)
    result = execute.run_apple(built)
    assert (result["success"], result["error"], result["step"]) == (False, error, 3)
    assert calls == ["launch"]


def test_a_value_that_is_no_known_name_or_id_reaches_the_app_unchanged():
    def resolve(app, route, name, given, call, known):
        raise Stop(3, "kein Objekt")

    built, _ = plan(
        action("set", "write", "object", "value"),
        {"object": "unknown", "value": "x"},
        answers,
        resolve=resolve,
    )
    assert optimal.resolve_targets(built) is None
    assert built["steps"] == [("set", {"object": "unknown", "value": "x"})]


@pytest.mark.parametrize(
    "arguments",
    [{}, {"card_id": "c"}, {"app": "Notes"}, {"card_id": "c", "action_id": "a", "app": "Notes"}],
)
def test_the_action_is_named_by_ids_or_by_app_and_intent(arguments):
    with pytest.raises(ValidationError):
        execute.AppCardRunInput(**arguments)
    execute.AppCardRunInput(app="Notes", intent="neue Notiz")


def test_resolving_and_checking_use_the_route_that_runs():
    subject = action("set", "write", "object", "value")
    other = {"id": "second", "kind": "apple_event", "command": "set", "class": "folder"}
    subject["routes"].append(other)
    seen = []

    def resolve(app, route, name, given, call, known):
        seen.append(route["id"])
        return given

    def verify(card, subject, route, values, reply, execute_read, before):
        seen.append(route["id"])
        read = {"id": "read", "kind": "apple_event", "command": "get", "class": "folder"}
        assert execute_read({}, read, {})["accepted"]
        return "readback", True

    built, calls = plan(
        subject, {"object": "x", "value": "y"}, answers, resolve=resolve, verify=verify
    )
    built["route"] = other
    assert execute.run_apple(built)["verification"] == "readback"
    assert seen == ["second", "second"] and calls == ["launch", "set", "get"]


def test_an_output_file_counts_only_if_this_run_wrote_it(tmp_path):
    target = tmp_path / "out.txt"
    built = {
        "action": {"params": {"out": {"type": "output_file"}}},
        "targets": {"out": str(target)},
    }
    missing = execute.output_files(built)
    assert execute.written_files(built, missing) == "not_confirmed"
    target.write_text("old")
    assert execute.written_files(built, missing) == "output_file"
    old = execute.output_files(built)
    assert execute.written_files(built, old) == "not_confirmed"
    target.write_text("")
    assert execute.written_files(built, old) == "not_confirmed"
    target.write_text("new content")
    assert execute.written_files(built, old) == "output_file"
    assert execute.written_files({"action": {"params": {}}, "targets": {}}, {}) is None


def test_calendar_creation_checks_returned_uid_in_original_calendar():
    def verify(card, subject, route, values, reply, execute, before):
        assert values["calendar"] == "Test"
        assert reply["value"] == "E1"
        return "exists", True

    subject = action("make", "write", "container")
    subject["routes"][0]["class"] = "event"
    built, calls = plan(subject, {"container": "Test"}, answers, verify=verify)
    built["card"]["app"]["id"] = "com.apple.iCal"
    result = {"ref": "kbref:opaque", "value": {"id": "E1"}}
    assert optimal.confirm(built, result) == {"verification": "exists"}
    assert built["values"] == {"container": "Test"}
    assert not calls


@pytest.mark.parametrize("old,expected", [(True, "not_confirmed"), (False, "readback")])
def test_calendar_rename_checks_both_names(old, expected):
    def verify(card, subject, route, values, reply, execute, before):
        assert values == {"object": "New", "value": "New"}
        return "readback", True

    def app(operation, params):
        assert params == {"object": "Old"}
        return "ok", {"value": old}, None

    subject = action("set", "write", "object", "value")
    subject["id"] = "set.calendar.name"
    exists = action("exists", "read", "object")
    exists["id"] = "script.exists.calendar"
    built, calls = plan(subject, {"object": "Old", "value": "New"}, app, verify=verify)
    built["adapter"].operations["exists"] = "exists"
    built["card"] = {"app": {"id": "com.apple.iCal"}, "actions": [exists, subject]}
    assert optimal.confirm(built, {})["verification"] == expected
    assert calls == ["exists"]


@pytest.mark.parametrize("prefix", [True, False])
def test_cmp_accepts_only_fresh_empty_stdout(tmp_path, prefix):
    target = tmp_path / "report"
    args = (["-n", "{count}"] if prefix else []) + ["{source}", "{other}"]
    route = {"tool": "cmp", "args": args, "stdout": "{target}"}
    plan = {
        "card_id": "macos.cmp",
        "action_id": "identical-prefix" if prefix else "identical",
        "action": {"params": {"target": {"type": "output_file"}}},
        "route": route,
        "targets": {"target": str(target)},
    }
    before = execute.output_files(plan)
    assert execute.written_files(plan, before) == "not_confirmed"
    target.touch()
    assert execute.written_files(plan, before) == "output_file"
    assert execute.written_files(plan, execute.output_files(plan)) == "not_confirmed"
    for change in ({"tool": "diff"}, {"args": []}, {"stdout": "{other}"}):
        assert (
            execute.written_files(dict(plan, route={**route, **change}), before) == "not_confirmed"
        )
    assert execute.written_files(dict(plan, action_id="other"), before) == "not_confirmed"
    assert execute.written_files(dict(plan, card_id="macos.diff"), before) == "not_confirmed"
    target.write_bytes(b"unexpected")
    assert execute.written_files(plan, before) == "not_confirmed"
    old = execute.output_files(plan)
    target.write_bytes(b"")
    assert execute.written_files(plan, old) == "not_confirmed"
    target.unlink()
    target.mkdir()
    assert execute.written_files(plan, before) == "not_confirmed"
