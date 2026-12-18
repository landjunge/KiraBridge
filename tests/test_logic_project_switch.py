"""A pending save prompt is bound to the exact Logic project and AX control."""

import pytest

from kirabridge.logic_control import Halt
from kirabridge.logic_project_switch import inspect_save_dialog, resolve_save_dialog

CURRENT = "Current.logicx - Tracks"
NEXT = "Next.logicx - Tracks"
PROMPT = "Do you want to save the changes you made to the project “Current”?"


def node(role, token, **fields):
    return {"role": role, "element_token": token, "revision": token, **fields}


class FakeLogic:
    def __init__(self, *, standalone=False):
        self.target = {}
        self.project = CURRENT
        self.request_id = "switch-1"
        self.steps = []
        self.window = None
        self.current = node("AXWindow", "current", subrole="AXStandardWindow", title=CURRENT)
        self.dialog = node("AXWindow" if standalone else "AXSheet", "dialog", subrole="AXDialog")
        self.windows = [self.dialog, self.current] if standalone else [self.current]
        self.attached = [] if standalone else [self.dialog]
        self.buttons = [
            node("AXButton", label, title=label, enabled=True, actions=["AXPress"])
            for label in ("Save", "Don't Save", "Cancel")
        ]
        self.prompt = PROMPT
        self.active = True
        self.recording = 0
        self.calls = []
        self.result = {"state": "completed"}
        self.next_title = NEXT

    async def read(self, operation, arguments):
        if operation == "apps.list":
            return {
                "applications": [{"bundle_id": "com.apple.logic10", "pid": 42, "started_at": 1.0}]
            }
        assert operation == "accessibility.inspect"
        assert arguments["pid"] == 42
        return {
            "application": {"active": self.active},
            "children": self.windows,
            "eof": True,
            "helper_pid": 6,
            "worker_generation": "g",
        }

    async def children(self, object_node):
        token = object_node["element_token"]
        if token == "current":
            return self.attached
        if token == "dialog":
            return [node("AXStaticText", "prompt"), *self.buttons]
        return []

    async def inspect(self, object_node):
        assert object_node["element_token"] == "prompt"
        return {"element": object_node, "value": self.prompt, "value_eof": True}

    async def transport(self):
        return {"recording": self.recording, "playing": 0}, {}, []

    async def submit(self, op, args, step):
        self.calls.append((op, args, step))
        if self.result["state"] == "completed":
            title = CURRENT if args["element_token"] == "Cancel" else self.next_title
            self.windows = [node("AXWindow", "after", subrole="AXStandardWindow", title=title)]
        return self.result


@pytest.mark.parametrize(("choice", "token"), [("save", "Save"), ("discard", "Don't Save")])
async def test_exact_choice_and_target(choice, token):
    logic = FakeLogic(standalone=True)
    view = await inspect_save_dialog(logic)
    assert view["dialog_text"] == PROMPT and view["choices"][choice] == token
    result = await resolve_save_dialog(
        logic, dialog_text=view["dialog_text"], choice=choice, expected_project=NEXT
    )
    assert result == {"verified": True, "choice": choice, "project": NEXT}
    assert logic.calls == [
        (
            "accessibility.action",
            {
                "pid": 42,
                "expected_started_at": 1.0,
                "helper_pid": 6,
                "worker_generation": "g",
                "element_token": token,
                "expected_revision": token,
                "action": "press",
            },
            "logic-switch-1-0",
        )
    ]


async def test_cancel_keeps_original_project():
    logic = FakeLogic()
    result = await resolve_save_dialog(logic, dialog_text=PROMPT, choice="cancel")
    assert result == {"verified": True, "choice": "cancel", "project": CURRENT}
    assert len(logic.calls) == 1


async def test_intel_standalone_modal_can_hide_the_project_ax_window():
    logic = FakeLogic(standalone=True)
    logic.windows = [logic.dialog]
    view = await inspect_save_dialog(logic)
    with pytest.raises(ValueError, match="hides the project transport"):
        await resolve_save_dialog(
            logic, dialog_text=view["dialog_text"], choice="discard", expected_project=NEXT
        )
    assert not logic.calls
    result = await resolve_save_dialog(
        logic,
        dialog_text=view["dialog_text"],
        choice="discard",
        expected_project=NEXT,
        stopped_target=dict(logic.target),
    )
    assert result == {"verified": True, "choice": "discard", "project": NEXT}


async def test_standalone_cancel_can_restore_project_even_when_transport_is_hidden():
    logic = FakeLogic(standalone=True)
    logic.windows = [logic.dialog]
    result = await resolve_save_dialog(logic, dialog_text=PROMPT, choice="cancel")
    assert result == {"verified": True, "choice": "cancel", "project": CURRENT}


@pytest.mark.parametrize(
    "reason",
    [
        "wrong-prompt",
        "other-project",
        "wrong-buttons",
        "recording",
        "wrong-target",
        "background",
        "parked-dialog",
    ],
)
async def test_ambiguous_or_unrequested_dialog_is_never_pressed(reason):
    logic = FakeLogic(standalone=reason == "other-project")
    expected = NEXT
    received = PROMPT
    if reason == "wrong-prompt":
        received += " Changed."
    elif reason == "other-project":
        logic.prompt = received = PROMPT.replace("Current", "Other")
    elif reason == "wrong-buttons":
        logic.buttons[0]["title"] = "Open autosaved"
    elif reason == "recording":
        logic.recording = None
    elif reason == "wrong-target":
        expected = CURRENT
    elif reason == "background":
        logic.active = False
    elif reason == "parked-dialog":
        logic.windows.insert(0, node("AXWindow", "another-window"))
    with pytest.raises(ValueError):
        await resolve_save_dialog(
            logic, dialog_text=received, choice="save", expected_project=expected
        )
    assert not logic.calls


async def test_pending_native_task_is_not_replayed():
    logic = FakeLogic()
    logic.result = {"state": "running"}
    with pytest.raises(Halt):
        await resolve_save_dialog(logic, dialog_text=PROMPT, choice="cancel")
    assert len(logic.calls) == 1


async def test_wrong_project_after_press_is_never_verified(monkeypatch):
    async def immediate(_):
        pass

    monkeypatch.setattr("kirabridge.logic_project_switch.asyncio.sleep", immediate)
    logic = FakeLogic()
    logic.next_title = "Other.logicx - Tracks"
    result = await resolve_save_dialog(
        logic, dialog_text=PROMPT, choice="save", expected_project=NEXT
    )
    assert not result["verified"] and result["project"] == logic.next_title
    assert result["automatic_retry"] is False
    assert len(logic.calls) == 1


async def test_german_button_labels_are_returned_verbatim():
    logic = FakeLogic()
    logic.prompt = "Möchtest du die Änderungen am aktuellen Projekt sichern?"
    for button, label in zip(logic.buttons, ("Sichern", "Nicht sichern", "Abbrechen"), strict=True):
        button["title"] = label
    view = await inspect_save_dialog(logic)
    assert view == {
        "project": CURRENT,
        "dialog_text": logic.prompt,
        "choices": {"save": "Sichern", "discard": "Nicht sichern", "cancel": "Abbrechen"},
    }


async def test_replaced_button_is_not_pressed():
    logic = FakeLogic()
    children = logic.children

    async def after_change(object_node):
        result = await children(object_node)
        if object_node.get("element_token") == "dialog":
            button = logic.buttons[0]
            logic.buttons[0] = {**button, "revision": "new-button"}
        return result

    logic.children = after_change
    with pytest.raises(ValueError, match="changed"):
        await resolve_save_dialog(logic, dialog_text=PROMPT, choice="save", expected_project=NEXT)
    assert not logic.calls
