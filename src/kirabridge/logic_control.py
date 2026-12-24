"""Bounded Logic Pro commands through the gateway's normal native permissions."""

import asyncio
import math
import re
import time

from . import logic_mixer as mixer
from . import logic_patches as patches
from .logic_project_switch import _is_dialog, _is_sharing_overlay, _named_window


class Halt(Exception):
    pass


class Logic:
    number = None
    # One call stays short; a long fader travel continues with the next request.
    step_seconds = 20

    def __init__(self, read, submit, project, track, request_id, number=None):
        self.read, self.submit = read, submit
        self.project, self.track, self.request_id = project, track, request_id
        self.number = number
        self.target = {}
        self.steps = []
        self.editor = None
        self.window_token = None
        self.editor_token = None

    async def check(self):
        if not self.target:
            inventory = await self.read("apps.list", {"limit": 1000})
            if inventory.get("eof") is False:
                raise ValueError("Incomplete Logic process inventory")
            apps = inventory["applications"]
            app = mixer._one([a for a in apps if a.get("bundle_id") == "com.apple.logic10"])
            self.target = {"pid": app["pid"], "expected_started_at": app["started_at"]}
        process = {key: self.target[key] for key in ("pid", "expected_started_at")}
        root = await self.read("accessibility.inspect", {**process, "limit": 250})
        if (self.submit and not root["application"]["active"]) or root.get("eof") is False:
            raise ValueError("Logic must be foreground with an unambiguous project")
        for key in ("helper_pid", "worker_generation"):
            if self.target.setdefault(key, root[key]) != root[key]:
                raise ValueError("Native helper changed")
        windows = [
            w
            for w in root["children"]
            if (w["role"] == "AXWindow" or _is_dialog(w)) and not await _is_sharing_overlay(self, w)
        ]
        projects = [w for w in windows if _named_window(w)]
        if len(projects) != 1:
            raise ValueError(
                f"Expected one Logic project window; AX reports {self.window_names(windows)}"
            )
        self.window = projects[0]
        token = self.window["element_token"]
        if self.window_token is not None and token != self.window_token:
            raise ValueError("Logic project window was replaced")
        self.window_token = token
        others = [w for w in windows if w is not self.window and w.get("minimized") is not True]
        dialogs = [w for w in (*others, *await self.children(self.window)) if _is_dialog(w)]
        if dialogs:
            raise ValueError(f"Logic dialog blocks control: {self.window_names(dialogs)}")
        if self.editor is not None:
            panels = [
                w
                for w in others
                if w.get("title")
                and not w.get("title_truncated")
                and (not self.editor or w["title"] == self.editor)
            ]
            if len(panels) != 1 or any(w is not panels[0] and not self.utility(w) for w in others):
                raise ValueError(
                    f"Cannot isolate Logic plug-in editor: {self.window_names(others)}"
                )
            self.panel = panels[0]
            token = self.panel["element_token"]
            if self.editor_token is not None and token != self.editor_token:
                raise ValueError("Logic plug-in editor was replaced")
            self.editor_token = token
            self.editor = self.panel["title"]
        else:
            blockers = [w for w in others if not self.utility(w)]
            if blockers:
                raise ValueError(
                    f"Other Logic window blocks control: {self.window_names(blockers)}"
                )
        title = self.window["title"]
        if self.project is None:
            self.project = title
        if title != self.project:
            raise ValueError(f"Logic project changed to {title}")

    @staticmethod
    def window_names(windows):
        return (
            ", ".join(
                repr(w.get("title") or w.get("description") or w.get("identifier") or "untitled")
                + f" ({w.get('subrole') or w['role']})"
                for w in windows
            )
            or "no windows"
        )

    @staticmethod
    def utility(window):
        return window.get("subrole") == "AXFloatingWindow" or (
            window.get("size") in ([0, 0], [1, 1])
            and not any(window.get(k) for k in ("title", "description", "identifier", "focused"))
        )

    async def inspect(self, node, **extra):
        if not node.get("element_token"):
            raise ValueError(f"Logic {node.get('role', 'element')} has no observation token")
        return await self.read(
            "accessibility.inspect",
            {**self.target, "element_token": node["element_token"], "limit": 250, **extra},
        )

    async def children(self, node):
        page = await self.inspect(node)
        items = list(page["children"])
        while not page["eof"]:
            if not page["children"] or len(items) >= 2000:
                raise ValueError("Incomplete Logic element list")
            page = await self.inspect(node, offset=len(items), expected_revision=page["revision"])
            items.extend(page["children"])
        return items

    async def strip(self, expected_name=None):
        await self.check()
        original = self.track
        try:
            self.track = expected_name or original
            _, name, _ = await mixer.selected(self)
        finally:
            self.track = original
        group = patches._one(await self.children(self.window), "AXGroup", "Mixer")
        area = patches._one(await self.children(group), "AXLayoutArea")
        strips = mixer.strips_named(await self.children(area), name)
        return patches._one(strips, "AXLayoutItem", name)

    async def write(self, node, operation, **args):
        await self.check()
        await mixer.selected(self)
        transport, _, _ = await self.transport()
        if transport["recording"] not in (False, 0):
            raise ValueError("Recording active or unknown before Logic action")
        live = (await self.inspect(node))["element"]
        if live["revision"] != node["revision"]:
            raise ValueError("Logic element changed before action")
        if operation == "mouse.click":
            if min(live["size"]) <= 0:
                raise ValueError("No visible click target")
            args = dict(
                zip(
                    ("x", "y"),
                    [round(p + s / 2) for p, s in zip(live["position"], live["size"], strict=True)],
                    strict=True,
                )
            )
            window = self.panel if self.editor is not None else self.window
            expected_start = f"{self.target['expected_started_at']:.6f}"
            inventory = await self.read(
                "windows.list",
                {
                    "owner_pid": self.target["pid"],
                    "expected_start": expected_start,
                    "include_titles": True,
                    "limit": 100,
                },
            )
            if inventory.get("truncated"):
                raise ValueError("Incomplete Logic display window inventory")
            bounds = dict(
                zip(("X", "Y", "Width", "Height"), window["position"] + window["size"], strict=True)
            )
            matches = [
                w
                for w in inventory["windows"]
                if w.get("on_screen") is True
                and w.get("layer") == 0
                and w.get("title", window["title"]) == window["title"]
                and all(
                    abs(w.get("bounds", {}).get(k, math.inf) - v) <= 2 for k, v in bounds.items()
                )
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Cannot bind click to the visible Logic window {window['title']!r}"
                )
            display = matches[0]
            args["window"] = {
                "window_id": display["window_id"],
                "expected_pid": self.target["pid"],
                "expected_start": expected_start,
                "expected_revision": display["revision"],
            }
        else:
            args.update(
                self.target, element_token=node["element_token"], expected_revision=live["revision"]
            )
        step = f"logic-{self.request_id}-{len(self.steps)}"
        self.steps.append(step)
        result = await self.submit(operation, args, step)
        if result.get("state") != "completed":
            raise Halt(result)

    async def step_to(self, node, target):
        """Move a Logic slider by its own steps, reading each result.

        Logic accepts a written value but moves only one step, so the value is never
        written. Stop as soon as a step does not bring it closer to the target.
        """
        deadline = time.monotonic() + self.step_seconds
        value = (await self.inspect(node))["element"].get("value")
        while value != target and time.monotonic() < deadline:
            live = (await self.inspect(node))["element"]
            value = live.get("value")
            if type(value) not in (int, float) or value == target:
                break
            action = "increment" if target > value else "decrement"
            step = f"logic-{self.request_id}-{len(self.steps)}"
            self.steps.append(step)
            result = await self.submit(
                "accessibility.action",
                {
                    **self.target,
                    "element_token": node["element_token"],
                    "expected_revision": live["revision"],
                    "action": action,
                },
                step,
            )
            if result.get("state") != "completed":
                raise Halt(result)
            moved = value
            for _ in range(10):
                moved = (await self.inspect(node))["element"].get("value")
                if moved != value:
                    break
                await asyncio.sleep(0.03)
            if type(moved) not in (int, float) or abs(target - moved) >= abs(target - value):
                return moved
            value = moved
        return value

    async def show_mixer(self):
        """Channel strips exist only while the mixer is open."""
        if patches._find(await self.children(self.window), "AXGroup", "Mixer"):
            return
        _, _, nodes = await self.transport()
        if not (await self.toggle_mixer(True, nodes))["verified"]:
            raise ValueError("Logic mixer could not be opened")

    async def press(self, node, action="press"):
        await self.write(node, "accessibility.action", action=action)

    async def select_child(self, parent, child):
        """Make `child` the only selected element of its container."""
        await self.write(
            parent,
            "accessibility.set",
            attribute="selected_children",
            value=child["element_token"],
        )

    async def set_value(self, node, value):
        await self.write(node, "accessibility.set", attribute="value", value=value)

    async def click(self, node):
        await self.write(node, "mouse.click")

    async def transport(self):
        bar = patches._one(
            await self.children(self.window), "AXGroup", "Steuerungsleiste", "Control Bar"
        )
        nodes = await self.children(bar)
        controls = {}
        for key, labels in {
            "playing": ("Wiedergabe", "Play"),
            "cycle": ("Cycle",),
            "recording": ("Aufnahme", "Record"),
        }.items():
            matches = patches._find(nodes, "AXCheckBox", *labels)
            if len(matches) == 1:
                controls[key] = matches[0]
        return (
            {key: controls.get(key, {}).get("value") for key in ("playing", "cycle", "recording")},
            controls,
            nodes,
        )

    async def toggle_mixer(self, wanted, nodes):
        if type(wanted) is not bool:
            raise ValueError("Provide the desired mixer visibility as a Boolean")
        button = patches._one(nodes, "AXCheckBox", "Mixer")
        before = button.get("value")
        if before not in (0, 1):
            raise ValueError("Mixer button state is unreadable")
        if before != wanted:
            await self.press(button)
        for _ in range(6):
            await self.check()
            await mixer.selected(self)
            _, _, controls = await self.transport()
            observed = patches._one(controls, "AXCheckBox", "Mixer").get("value")
            panel = bool(patches._find(await self.children(self.window), "AXGroup", "Mixer"))
            if observed == wanted and panel == wanted:
                return {"verified": True, "before": bool(before), "after": wanted}
            await asyncio.sleep(0.1)
        return {
            "verified": False,
            "before": bool(before),
            "button": observed,
            "mixer_visible": panel,
        }

    async def sliders(self, effect):
        await self.check()
        number, track, _ = await mixer.selected(self)
        if self.editor != track and (
            not effect
            or self.editor
            not in (
                f"{effect} – {track}",
                f"{effect} - {track}",
                f"{track} – {effect}",
                f"{track} - {effect}",
            )
        ):
            raise ValueError(
                f"Plug-in editor {self.editor!r} does not identify selected track {track!r}"
            )
        nodes = [(self.panel, 0)]
        sliders = []
        names = {self.editor} if self.editor != track else set()
        slots = await mixer._slots(self, track)
        slot_names = {slot["name"] for slot in slots or []}
        examined = 0
        while nodes:
            node, depth = nodes.pop()
            children = await self.children(node)
            examined += len(children)
            if depth >= 14 or examined > 1024:
                raise ValueError("Editor exceeds inspection limit")
            for child in children:
                if _is_dialog(child):
                    raise ValueError(f"Editor dialog blocks control: {self.window_names([child])}")
                role = child["role"]
                label = mixer._label(child)
                readable = not (child.get("description_truncated") or child.get("title_truncated"))
                if readable and role in ("AXGroup", "AXStaticText", "AXImage") and depth <= 3:
                    if label in slot_names:
                        names.add(label)
                    if role == "AXStaticText" and not label and child.get("value_sha256"):
                        reading = await self.inspect(child)
                        if reading.get("value_eof") and reading.get("value") in slot_names:
                            names.add(reading["value"])
                if role in (
                    "AXGroup",
                    "AXScrollArea",
                    "AXSplitGroup",
                    "AXTabGroup",
                    "AXLayoutArea",
                    "AXLayoutItem",
                    "AXRow",
                    "AXCell",
                    "AXTable",
                    "AXList",
                    "AXUnknown",
                ):
                    nodes.append((child, depth + 1))
                if (
                    role == "AXSlider"
                    and label
                    and readable
                    and type(child.get("value")) in (float, int)
                ):
                    sliders.append(child)
        if effect:
            matches = [slot for slot in slots or [] if slot["name"] == effect]
            if len(matches) != 1 or (effect not in names and self.editor == track):
                raise ValueError(
                    f"Cannot bind editor {self.editor!r} to one {effect!r} on {track!r}"
                )
        observed_effects = sorted(names & slot_names)
        return (
            number,
            track,
            effect or (observed_effects[0] if len(observed_effects) == 1 else None),
            sliders,
        )

    @staticmethod
    def slider_readback(node):
        return {
            "name": mixer._label(node),
            "value": node["value"],
            "display_value": node.get("value_description"),
        }

    async def parameter(self, effect, parameter, current, target):
        if self.submit is not None and not effect:
            raise ValueError("Provide the exact plug-in name")
        number, track, observed_effect, sliders = await self.sliders(effect)
        if self.submit is None:
            return {
                "project": self.project,
                "track": track,
                "number": number,
                "effect": observed_effect,
                "editor": self.editor,
                "sliders": [self.slider_readback(x) for x in sliders],
            }
        state, _, _ = await self.transport()
        if state["recording"] != 0 or state["playing"] != 0:
            raise ValueError("Stop transport before editing")
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (current, target)):
            raise ValueError("Provide numeric current and target values")
        node = mixer._one([x for x in sliders if mixer._label(x) == parameter])
        if (
            not math.isclose(node["value"], current, rel_tol=1e-8, abs_tol=1e-8)
            or node.get("enabled") is False
        ):
            raise ValueError("Slider changed or disabled")
        if current != target:
            await self.set_value(node, target)
        before = self.slider_readback(node)
        for _ in range(5):
            number_after, _, _, after = await self.sliders(effect)
            if number_after != number:
                raise ValueError("Selected track number changed during editor operation")
            observed = self.slider_readback(
                mixer._one([x for x in after if mixer._label(x) == parameter])
            )
            if math.isclose(observed["value"], target, rel_tol=1e-8, abs_tol=1e-8):
                return {"verified": True, "before": before, "after": observed}
            await asyncio.sleep(0.1)
        return {"verified": False, "before": before, "after": observed}

    async def run(self, command, value, category, effect, format_name, patch):
        if command != "status" and (
            not self.project
            or not self.track
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", self.request_id)
        ):
            raise ValueError("Require exact window title, track and unique request ID")
        await self.check()
        state, controls, nodes = await self.transport()
        if command == "status":
            return {"project": self.project, **state, **await mixer.snapshot(self)}
        if state["recording"] not in (False, 0):
            raise ValueError("Recording active or unknown")
        if command in ("previous_track", "next_track"):
            return await mixer.select_neighbor(self, -1 if command == "previous_track" else 1)
        if command == "select_track" and self.number is None:
            raise ValueError("Provide track_number together with the track name")
        if self.number is not None and command in (
            "select_track",
            "mute",
            "solo",
            "volume",
            "pan",
            "insert",
            "load_patch",
            "bypass",
            "parameter",
        ):
            chosen = await mixer.select_track(self, self.number)
            if command == "select_track" or not chosen["verified"]:
                return chosen
        if command == "mixer":
            return await self.toggle_mixer(value, nodes)
        if command in ("reverb_automation", "pan_automation", "phrase_end_delay"):
            raise ValueError("Passage-based automation and phrase-end delay are unsupported")
        if command == "bypass":
            await self.show_mixer()
            return await mixer.bypass(self, effect, value)
        if command in ("mute", "solo", "volume", "pan"):
            return {"verified": True, **await mixer.set_mix(self, command, value)}
        if command in ("insert", "load_patch"):
            if state["playing"] not in (False, 0):
                raise ValueError("Stop playback first")
            await self.show_mixer()
            if command == "insert":
                return await patches.insert(self, category, effect, format_name)
            return await patches.load_patch(self, patch)
        if command not in ("play", "stop", "cycle"):
            raise ValueError("Unsupported Logic command")
        key = "cycle" if command == "cycle" else "playing"
        wanted = value if key == "cycle" else command == "play"
        if type(wanted) is not bool or state[key] not in (0, 1):
            raise ValueError("Require observable transport and boolean target")
        await mixer.selected(self)
        if state[key] != wanted:
            await self.press(
                patches._one(nodes, "AXButton", "Stoppen", "Stop")
                if command == "stop"
                else controls[key]
            )
            for _ in range(6):
                await asyncio.sleep(0.1)
                await self.check()
                state, _, _ = await self.transport()
                if state[key] == wanted:
                    break
        return {"verified": state[key] == wanted, **state}
