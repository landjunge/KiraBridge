"""Bounded Logic Pro commands through the gateway's normal native permissions."""

import asyncio
import math
import re

from . import logic_mixer as mixer
from . import logic_patches as patches


class Halt(Exception):
    pass


class Logic:
    def __init__(self, read, submit, project, track, request_id):
        self.read, self.submit = read, submit
        self.project, self.track, self.request_id = project, track, request_id
        self.target = {}
        self.steps = []
        self.editor = None

    async def check(self, floating=False):
        if not self.target:
            apps = (await self.read("apps.list", {"limit": 1000}))["applications"]
            app = mixer._one([a for a in apps if a.get("bundle_id") == "com.apple.logic10"])
            self.target = {"pid": app["pid"], "expected_started_at": app["started_at"]}
        process = {key: self.target[key] for key in ("pid", "expected_started_at")}
        root = await self.read("accessibility.inspect", {**process, "limit": 250})
        if (self.submit and not root["application"]["active"]) or root.get("eof") is False:
            raise ValueError("Logic must be foreground with an unambiguous project")
        for key in ("helper_pid", "worker_generation"):
            if self.target.setdefault(key, root[key]) != root[key]:
                raise ValueError("Native helper changed")
        windows = [w for w in root["children"] if w["role"] == "AXWindow"]
        self.window = mixer._one(
            [
                w
                for w in windows
                if w.get("subrole") == "AXStandardWindow"
                and w["title"].endswith((" - Spuren", " - Tracks"))
                and not w.get("title_truncated")
            ]
        )
        if self.editor is not None:
            if len(windows) != 2 or windows[0] == self.window or windows[0].get("title_truncated"):
                raise ValueError("Require one foreground plug-in editor and one project")
            self.panel = windows[0]
            if not self.panel["title"] or (self.editor and self.editor != self.panel["title"]):
                raise ValueError("Editor changed")
            self.editor = self.panel["title"]
            floating = True
        if not floating and (windows[0] != self.window or len(windows) != 1):
            raise ValueError("Close additional Logic windows before controlling Logic")
        title = self.window["title"]
        if self.project is None:
            self.project = title
        if title != self.project or any(
            c["role"] == "AXSheet" for c in await self.children(self.window)
        ):
            raise ValueError("Project changed or dialog open")

    async def inspect(self, node, **extra):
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
        await self.check(floating=expected_name is not None)
        original = self.track
        try:
            self.track = expected_name or original
            _, name, _ = await mixer.selected(self)
        finally:
            self.track = original
        group = patches._one(await self.children(self.window), "AXGroup", "Mixer")
        area = patches._one(await self.children(group), "AXLayoutArea")
        return patches._one(await self.children(area), "AXLayoutItem", name)

    async def write(self, node, operation, **args):
        await self.check()
        await mixer.selected(self)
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
        else:
            args.update(
                self.target, element_token=node["element_token"], expected_revision=live["revision"]
            )
        step = f"logic-{self.request_id}-{len(self.steps)}"
        self.steps.append(step)
        result = await self.submit(operation, args, step)
        if result.get("state") != "completed":
            raise Halt(result)

    async def press(self, node, action="press"):
        await self.write(node, "accessibility.action", action=action)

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

    async def sliders(self):
        await self.check()
        _, track, _ = await mixer.selected(self)
        nodes = [self.panel]
        sliders = []
        for _ in range(64):
            if not nodes:
                return track, sliders
            for child in await self.children(nodes.pop()):
                if child["role"] in ("AXSheet", "AXDialog"):
                    raise ValueError("Close editor dialogs")
                if child["role"] in ("AXGroup", "AXScrollArea", "AXSplitGroup", "AXTabGroup"):
                    nodes.append(child)
                if (
                    child["role"] == "AXSlider"
                    and mixer._label(child)
                    and not (child.get("description_truncated") or child.get("title_truncated"))
                    and type(child.get("value")) in (float, int)
                ):
                    sliders.append(child)
        raise ValueError("Editor exceeds inspection limit")

    async def parameter(self, effect, parameter, current, target):
        track, sliders = await self.sliders()
        if self.submit is None:
            return {
                "project": self.project,
                "track": track,
                "editor": self.editor,
                "sliders": [{"name": mixer._label(x), "value": x["value"]} for x in sliders],
            }
        if not effect or effect not in self.editor or track not in self.editor:
            raise ValueError("Editor title must identify the track and plug-in")
        slots = await mixer._slots(self, track)
        mixer._one([x for x in slots or [] if x["name"] == effect])
        state, _, _ = await self.transport()
        if state["recording"] != 0 or state["playing"] != 0:
            raise ValueError("Stop transport before editing")
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (current, target)):
            raise ValueError("Provide numeric current and target values")
        node = mixer._one([x for x in sliders if mixer._label(x) == parameter])
        if node["value"] != current or not node.get("enabled"):
            raise ValueError("Slider changed or disabled")
        if current != target:
            await self.set_value(node, target)
        _, after = await self.sliders()
        observed = mixer._one([x for x in after if mixer._label(x) == parameter])["value"]
        return {"verified": observed == target, "before": current, "after": observed}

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
        if command == "bypass":
            return await mixer.bypass(self, effect, value)
        if command in ("mute", "solo", "volume", "pan"):
            return {"verified": True, **await mixer.set_mix(self, command, value)}
        if command in ("insert", "load_patch"):
            if state["playing"] not in (False, 0):
                raise ValueError("Stop playback first")
            if command == "insert":
                return await patches.insert(self, category, effect, format_name)
            return await patches.load_patch(self, patch)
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
