"""Contract between the MCP operation catalog and pre-dispatch validation."""

import pytest
from conftest import request
from jsonschema import Draft202012Validator

from kirabridge.bridge_core.bridge import INPUTS, Bridge
from kirabridge.bridge_core.models import BridgeError, cached_json_schema

CURSOR = "a" * 64
CATALOG = Draft202012Validator(cached_json_schema(INPUTS["session.input"]))


@pytest.mark.parametrize(
    "pane,shell,agent",
    [("terminal:4056:ttys002", 18123, 18212), ("terminal:6527:ttys005", 86300, 86349)],
)
@pytest.mark.parametrize("submit", [False, True])
@pytest.mark.parametrize("pin_pid", [False, True])
@pytest.mark.parametrize("pin_cursor", [False, True])
def test_native_text_guards_match_catalog_and_dispatch(
    pane, shell, agent, submit, pin_pid, pin_cursor
):
    args = dict(pane_id=pane, expected_pid=shell, text="Test", submit=submit)
    if pin_pid:
        args["expected_agent_pid"] = agent
    if pin_cursor:
        args["expected_cursor"] = CURSOR
    CATALOG.validate(args)
    Bridge.validate(None, request("session.input", args))
    model = INPUTS["session.input"].model_validate(args)
    CATALOG.validate(model.model_dump())
    assert model.expected_agent_pid == args.get("expected_agent_pid")
    assert model.expected_cursor == args.get("expected_cursor", "")


PICKER = dict(
    pane_id="kiros:codex#1",
    intent="codex_model",
    expected_model="test",
    expected_agent_pid=42,
    expected_cursor=CURSOR,
)
INTERIM = dict(intent="interim", text="Test", expected_agent_pid=43)


@pytest.mark.parametrize(
    "fields,valid",
    [
        ({}, False),
        (dict(text="Test", expected_cursor="bad"), False),
        (dict(text="Test", pane_id="%1", expected_agent_pid=43), False),
        (dict(text="Test", pane_id="linux:4", expected_cursor=CURSOR), False),
        (dict(text="Test", pane_id="kiros:codex#1"), True),
        (dict(text="Test", expected_model="test"), False),
        (INTERIM, True),
        (dict(INTERIM, expected_cursor=CURSOR), True),
        (dict(INTERIM, require_idle=True), False),
        (dict(INTERIM, expected_agent_pid=None), False),
        (dict(INTERIM, submit=False), False),
        (dict(INTERIM, pane_id="%1"), False),
        (dict(key="enter", expected_cursor=CURSOR), True),
        (dict(key="enter", expected_cursor=CURSOR, text="Test"), False),
        (dict(key="escape", expected_cursor=CURSOR), False),
        (dict(key="escape", expected_cursor=CURSOR, expected_agent_pid=43), True),
        (dict(key="right", expected_cursor=CURSOR, expected_agent_pid=43, submit=False), True),
        (dict(key="right", expected_cursor=CURSOR, expected_agent_pid=43), False),
        (dict(key="right", expected_cursor=CURSOR, submit=False), False),
        (dict(key="right", expected_agent_pid=43, submit=False), False),
        (
            dict(
                key="right",
                pane_id="%1",
                expected_cursor=CURSOR,
                expected_agent_pid=43,
                submit=False,
            ),
            False,
        ),
        (dict(PICKER, key="enter"), True),
        (dict(PICKER, key="down"), False),
        (dict(PICKER, key="down", submit=False), True),
        (dict(PICKER, key="session", submit=False), False),
        (dict(PICKER, key="session", submit=False, expected_effort="low"), True),
        (
            dict(
                PICKER, key="session", submit=False, expected_effort="low", intent="opencode_model"
            ),
            False,
        ),
    ],
)
def test_catalog_expresses_mode_constraints(fields, valid):
    args = {"pane_id": "terminal:100:ttys001", "expected_pid": 42, **fields}
    assert CATALOG.is_valid(args) is valid
    task = request("session.input", args)
    if valid:
        Bridge.validate(None, task)
    else:
        with pytest.raises(BridgeError) as error:
            Bridge.validate(None, task)
        assert error.value.code == "invalid_arguments"


def test_invalid_input_reports_only_the_invalid_field():
    args = dict(
        pane_id="terminal:4056:ttys002",
        expected_pid=18123,
        text="private draft",
        expected_cursor="private cursor",
    )
    with pytest.raises(BridgeError) as error:
        Bridge.validate(None, request("session.input", args))
    assert error.value.code == "invalid_arguments"
    assert "expected_cursor" in str(error.value)
    assert "private" not in str(error.value)


@pytest.mark.parametrize("key", ["left", "backspace", "delete"])
@pytest.mark.parametrize(
    "change",
    [
        {},
        {"submit": True},
        {"text": "x"},
        {"expected_cursor": ""},
        {"expected_agent_pid": None},
        {"pane_id": "%1"},
    ],
)
def test_draft_key_contract(key, change):
    fields = dict(key=key, expected_cursor=CURSOR, expected_agent_pid=43, submit=False)
    fields.update(change)
    test_catalog_expresses_mode_constraints(fields, not change)
