"""Resolve a pending Logic project switch without directing arbitrary dialogs."""

from __future__ import annotations

import asyncio
import re
from typing import Literal

from . import logic_mixer as mixer

_TRACKS_SUFFIX = (" - Spuren", " - Tracks")
_BUTTONS = (
    {"save": ("Sichern",), "discard": ("Nicht sichern",), "cancel": ("Abbrechen",)},
    {"save": ("Save",), "discard": ("Don't Save", "Don’t Save"), "cancel": ("Cancel",)},
)
_DIALOG_ROLES = {"AXSheet", "AXDialog"}


def _named_window(node: dict) -> bool:
    return (
        node["role"] == "AXWindow"
        and node.get("subrole") == "AXStandardWindow"
        and not node.get("title_truncated")
        and node.get("title", "").endswith(_TRACKS_SUFFIX)
    )


def _is_dialog(node: dict) -> bool:
    return node["role"] in _DIALOG_ROLES or (
        node["role"] == "AXWindow" and node.get("subrole") in {"AXDialog", "AXSystemDialog"}
    )


async def _is_sharing_overlay(logic, window: dict) -> bool:
    """macOS can expose its title-bar sharing button as a separate AXDialog."""
    size = window.get("size", [])
    if (
        window.get("title") != "Window"
        or window.get("subrole") != "AXDialog"
        or window.get("description")
        or window.get("focused") is not False
        or len(size) != 2
        or not (0 < size[0] <= 64 and 0 < size[1] <= 32)
    ):
        return False
    children = await logic.children(window)
    return (
        len(children) == 1
        and children[0]["role"] == "AXButton"
        and children[0].get("title") == "WindowSharingSessionButton"
    )


async def _snapshot(logic) -> list[dict]:
    if not logic.target:
        result = await logic.read("apps.list", {"limit": 1000})
        if result.get("eof") is False:
            raise ValueError("Incomplete Logic process list")
        app = mixer._one(
            [app for app in result["applications"] if app.get("bundle_id") == "com.apple.logic10"]
        )
        logic.target = {"pid": app["pid"], "expected_started_at": app["started_at"]}
    process = {k: logic.target[k] for k in ("pid", "expected_started_at")}
    result = await logic.read("accessibility.inspect", {**process, "limit": 250})
    if result["application"].get("active") is not True or not result.get("eof"):
        raise ValueError("Logic must be foreground with a complete window observation")
    for key in ("helper_pid", "worker_generation"):
        if logic.target.setdefault(key, result[key]) != result[key]:
            raise ValueError("Native helper changed")
    return [
        node
        for node in result["children"]
        if (node["role"] == "AXWindow" or _is_dialog(node))
        and not await _is_sharing_overlay(logic, node)
    ]


async def _dialog_nodes(logic, dialog: dict) -> list[dict]:
    nodes = await logic.children(dialog)
    flattened = []
    for node in nodes:
        if node["role"] == "AXGroup":
            flattened.extend(await logic.children(node))
        else:
            flattened.append(node)
    if any(_is_dialog(node) for node in flattened):
        raise ValueError("Multiple Logic dialogs are open")
    return flattened


def _save_prompt(text: str) -> bool:
    folded = " ".join(text.casefold().split())
    return "save the changes" in folded or (
        "änderungen" in folded and ("sichern" in folded or "speichern" in folded)
    )


def _mentions_project(text: str, project: str) -> bool:
    name = project.rsplit(" - ", 1)[0]
    return any(
        f"{left}{candidate}{right}" in text
        for candidate in {name, name.removesuffix(".logicx")}
        for left, right in (("“", "”"), ("„", "“"), ("„", "”"), ('"', '"'), ("«", "»"))
    )


async def _controls(logic) -> tuple[dict | None, str, dict[str, dict]]:
    windows = await _snapshot(logic)
    projects = [w for w in windows if _named_window(w)]
    window = mixer._one(projects) if projects else None
    if window is not None and window["title"] != logic.project:
        raise ValueError(f"Logic shows a different project: {window['title']}")
    attached = [node for node in await logic.children(window) if _is_dialog(node)] if window else []
    outside = [node for node in windows if node != window]
    standalone = not attached
    if standalone:
        dialog = mixer._one(outside)
        if not _is_dialog(dialog):
            raise ValueError("The save dialog cannot be bound to the current project")
    else:
        dialog = mixer._one(attached)
        if outside:
            raise ValueError("Other Logic windows prevent unambiguous save-dialog control")

    nodes = await _dialog_nodes(logic, dialog)
    prompts: set[str] = set()
    for node in nodes:
        if node["role"] != "AXStaticText":
            continue
        page = await logic.inspect(node)
        element = page["element"]
        for field in ("title", "description"):
            text = element.get(field)
            if text and not element.get(f"{field}_truncated") and _save_prompt(text):
                prompts.add(text)
        value = page.get("value")
        if isinstance(value, str) and page.get("value_eof") and _save_prompt(value):
            prompts.add(value)
    prompt = mixer._one(sorted(prompts))
    if standalone and not _mentions_project(prompt, logic.project):
        raise ValueError("Standalone dialog does not name the current Logic project")

    buttons = [
        node
        for node in nodes
        if node["role"] == "AXButton"
        and node.get("enabled") is True
        and not (node.get("title_truncated") or node.get("description_truncated"))
        and "AXPress" in node.get("actions", ())
    ]
    for labels in _BUTTONS:
        matches = {
            choice: [
                node for node in buttons if (node.get("title") or node.get("description")) in names
            ]
            for choice, names in labels.items()
        }
        if len(buttons) == 3 and all(len(nodes) == 1 for nodes in matches.values()):
            return window, prompt, {choice: nodes[0] for choice, nodes in matches.items()}
    raise ValueError("Expected exact Save, Don't Save and Cancel buttons")


async def inspect_save_dialog(logic) -> dict:
    """Get the full primary prompt and explicit choice labels without acting."""
    _, prompt, choices = await _controls(logic)
    return {
        "project": logic.project,
        "dialog_text": prompt,
        "choices": {
            choice: node.get("title") or node.get("description") for choice, node in choices.items()
        },
    }


async def resolve_save_dialog(
    logic,
    *,
    dialog_text: str,
    choice: Literal["save", "discard", "cancel"],
    expected_project: str | None = None,
    stopped_target: dict | None = None,
) -> dict:
    """Apply one explicit choice and confirm the exact post-dialog project."""
    from .logic_control import Halt

    if (
        not logic.submit
        or not logic.project
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", logic.request_id or "")
        or not isinstance(dialog_text, str)
        or not dialog_text.strip()
        or len(dialog_text) > 4096
    ):
        raise ValueError("Require the current project, complete prompt and unique request ID")
    if choice == "cancel":
        if expected_project and expected_project != logic.project:
            raise ValueError("Cancel keeps the current project")
        expected_project = logic.project
    elif choice in {"save", "discard"}:
        if (
            not expected_project
            or expected_project == logic.project
            or not expected_project.endswith(_TRACKS_SUFFIX)
        ):
            raise ValueError("Require an exact, different next project title for save/discard")
    else:
        raise ValueError("Choose save, discard or cancel explicitly")

    logic.window, current, choices = await _controls(logic)
    if current != dialog_text:
        raise ValueError("Logic save prompt changed")
    if logic.window is not None:
        states, _, _ = await logic.transport()
        if any(states.get(key) not in (False, 0) for key in ("playing", "recording")):
            raise ValueError("Logic must have positively stopped recording and playback")
    elif choice != "cancel" and stopped_target != logic.target:
        raise ValueError(
            "The modal hides the project transport. "
            "Prepare this project switch before opening another project."
        )
    _, fresh, observed_choices = await _controls(logic)
    button = observed_choices[choice]
    if fresh != current or any(
        button[key] != choices[choice][key] for key in ("element_token", "revision")
    ):
        raise ValueError("Logic save prompt or selected control changed")

    args = {
        **logic.target,
        "element_token": button["element_token"],
        "expected_revision": button["revision"],
        "action": "press",
    }
    step = f"logic-{logic.request_id}-{len(logic.steps)}"
    logic.steps.append(step)
    result = await logic.submit("accessibility.action", args, step)
    if result.get("state") != "completed":
        raise Halt(result)

    observed = None
    for _ in range(10):
        await asyncio.sleep(0.2)
        try:
            windows = await _snapshot(logic)
            if len(windows) == 1 and _named_window(windows[0]):
                observed = windows[0]["title"]
                if observed == expected_project and not any(
                    _is_dialog(node) for node in await logic.children(windows[0])
                ):
                    return {"verified": True, "choice": choice, "project": observed}
        except ValueError:
            continue
    return {
        "verified": False,
        "choice": choice,
        "project": observed,
        "expected_project": expected_project,
        "automatic_retry": False,
    }
