"""Logic track header controls and optional mixer readback for German and English Logic."""

import asyncio
import re


def _label(node):
    return node.get("description") or node.get("title") or ""


def _one(nodes):
    if len(nodes) != 1:
        raise ValueError("Missing or ambiguous Logic element")
    return nodes[0]


async def _headers(ui):
    # The track rail is inside two nested split groups. Ignore the timeline and
    # region backgrounds, which can carry the same track description.
    groups = await ui.children(ui.window)
    tracks = _one([g for g in groups if _label(g) in ("Spuren", "Tracks")])
    level = [tracks]
    rails = []
    for _ in range(6):
        following = []
        for parent in level:
            for child in await ui.children(parent):
                role = child.get("role")
                if _label(child) in ("Spuren Titel", "Tracks Headers", "Track Headers"):
                    rails.append(child)
                elif role in ("AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea"):
                    following.append(child)
        if rails:
            break
        level = following
    if len(rails) != 1:
        raise ValueError(f"Expected one Logic track-header rail; found {len(rails)}")
    return await ui.children(rails[0])


def _identity(header):
    match = re.fullmatch(
        r'(?:Spur|Track) (\d+) [„“"](.+)[“”"](?:, (?:stumm|muted))?', _label(header)
    )
    if not match or header.get("description_truncated"):
        raise ValueError("Unreadable selected Logic track")
    number, name = match.groups()
    return int(number), name


async def selected(ui, headers=None):
    headers = await _headers(ui) if headers is None else headers
    active = [h for h in headers if h.get("selected") is True]
    if not active:
        for header in headers:
            if not _label(header).startswith(("Spur ", "Track ")):
                continue
            children = await ui.children(header)
            if any(
                c["role"] == "AXRadioButton"
                and _label(c) in ("Hat Fokus", "Has Focus", "Has focus")
                and c.get("value") == 1
                for c in children
            ):
                active.append(header)
    if len(active) != 1:
        raise ValueError(f"Expected one selected Logic track; found {len(active)}")
    selected = active[0]
    number, name = _identity(selected)
    if ui.number is not None:
        # Number and name together identify a track, also among equal names.
        if number != ui.number or (ui.track and name != ui.track):
            raise ValueError(f"Selected track is {number} {name!r}, not the requested track")
    elif ui.track:
        # Muting adds a suffix outside the quotes. Include muted duplicates too.
        matching = sum(
            _identity(h)[1] == name for h in headers if _label(h).startswith(("Spur ", "Track "))
        )
        if name != ui.track or matching != 1:
            raise ValueError("Selected track changed or name is ambiguous; provide track_number")
    return number, name, selected


def _focus_button(controls):
    return [
        c
        for c in controls
        if c["role"] == "AXRadioButton"
        and _label(c) in ("Hat Fokus", "Has Focus", "Has focus")
        and c.get("enabled") is not False
        and "AXPress" in c.get("actions", ())
    ]


async def select_track(ui, number):
    """Focus exactly one track by number and name through Accessibility, never the pointer."""
    if not ui.track:
        raise ValueError("An exact track name is required")
    headers = await _headers(ui)
    prefixes = (f"Spur {number} ", f"Track {number} ")
    candidates = [h for h in headers if _label(h).startswith(prefixes)]
    if len(candidates) != 1:
        raise ValueError(f"No visible track {number}")
    if _identity(candidates[0]) != (number, ui.track):
        raise ValueError(f"Track {number} is {_identity(candidates[0])[1]!r}, not {ui.track!r}")
    expected = {"track": ui.track, "number": number}
    name, bound, ui.track, ui.number = ui.track, ui.number, None, None
    try:
        current, current_name, _ = await selected(ui, headers)
        before = {"track": current_name, "number": current}
        if before != expected:
            radio = _focus_button(await ui.children(candidates[0]))
            if len(radio) != 1:
                raise ValueError(f"Track {number} offers no Accessibility focus control")
            await ui.press(radio[0])
        after = before
        for _ in range(5):
            await ui.check()
            current, current_name, _ = await selected(ui)
            after = {"track": current_name, "number": current}
            if after == expected:
                return {"verified": True, "before": before, "after": after}
            await asyncio.sleep(0.1)
        return {"verified": False, "before": before, "after": after, "expected": expected}
    finally:
        ui.track, ui.number = name, bound


async def select_neighbor(ui, offset):
    headers = await _headers(ui)
    number, name, _ = await selected(ui, headers)
    candidate = _one(
        [
            h
            for h in headers
            if _label(h).startswith((f"Spur {number + offset} ", f"Track {number + offset} "))
        ]
    )
    target_number, target_name = _identity(candidate)
    controls = await ui.children(candidate)
    radio = _focus_button(controls)
    if len(radio) == 1:
        await ui.press(radio[0])
    else:
        name_field = _one(
            [c for c in controls if c["role"] == "AXTextField" and _label(c) == target_name]
        )
        await ui.click(name_field)
    before = {"track": name, "number": number}
    expected = {"track": target_name, "number": target_number}
    after = before
    bound, ui.track, ui.number = ui.number, None, None
    try:
        for _ in range(5):
            await ui.check()
            number, name, _ = await selected(ui)
            after = {"track": name, "number": number}
            if after == expected:
                return {"verified": True, "before": before, "after": after}
            await asyncio.sleep(0.1)
    finally:
        ui.track, ui.number = before["track"], bound
    return {"verified": False, "before": before, "after": after, "expected": expected}


def strips_named(strips, name):
    """Channel strips carry only the name; among equal names use the selected one."""
    named = [g for g in strips if _label(g) == name]
    if len(named) > 1:
        named = [g for g in named if g.get("selected") is True]
    return named


async def _header(ui):
    number, name, header = await selected(ui)
    controls = await ui.children(header)
    result = {"track": name, "number": int(number)}
    elements = {}
    for key, role, labels in (
        ("mute", "AXCheckBox", ("Mute", "Stumm")),
        ("solo", "AXCheckBox", ("Solo",)),
        ("volume", "AXSlider", ("Volume", "Lautstärke")),
        ("pan", "AXSlider", ("Pan", "Balance", "Pan/Balance", "")),
    ):
        matches = [c for c in controls if c["role"] == role and _label(c) in labels]
        result[key] = None
        if len(matches) == 1:
            node = matches[0]
            raw = node.get("value")
            if role == "AXCheckBox" and raw in (0, 1):
                result[key] = bool(raw)
            elif role == "AXSlider" and type(raw) in (int, float):
                result[key] = raw
            elements[key] = node
    return result, elements


async def _slots(ui, name):
    mixers = [g for g in await ui.children(ui.window) if _label(g) == "Mixer"]
    if len(mixers) != 1:
        return None
    layouts = [g for g in await ui.children(mixers[0]) if g["role"] == "AXLayoutArea"]
    if len(layouts) != 1:
        return None
    strips = strips_named(await ui.children(layouts[0]), name)
    if len(strips) != 1:
        return None
    slots = []
    for item in await ui.children(strips[0]):
        if item["role"] != "AXGroup":
            continue
        buttons = await ui.children(item)
        bypass = [b for b in buttons if _label(b) in ("Umgehen", "Bypass")]
        if len(bypass) == 1:
            data = {"name": _label(item), "bypass": bypass[0].get("value")}
            slots.append((item["position"][1], data))
    return [slot for _, slot in sorted(slots, key=lambda pair: pair[0])]


async def snapshot(ui):
    """Occupied plug-ins in visual order. None means no unique visible mixer strip."""
    result, _ = await _header(ui)
    result["slots"] = await _slots(ui, result["track"])
    return result


async def set_mix(ui, control, value):
    """Set one raw track value, with no second press on uncertain readback."""
    if not ui.track:
        raise ValueError("An exact track name is required")
    toggle = control in ("mute", "solo")
    if toggle:
        if type(value) is not bool:
            raise ValueError("Expected Boolean mute or solo")
    elif control not in ("volume", "pan") or type(value) is not int:
        raise ValueError("Expected integer volume or pan")
    elif not 0 <= value <= {"volume": 173, "pan": 128}[control]:
        raise ValueError("Raw Logic value outside supported range")
    await ui.check()
    before, elements = await _header(ui)
    if before[control] is None:
        raise ValueError("Cannot observe requested track control")
    if before[control] != value:
        target = elements[control]
        await ui.check()
        if toggle:
            await ui.press(target)
        else:
            reached = await ui.step_to(target, value)
            if reached != value:
                after = await snapshot(ui)
                return {**after, "verified": False, "requested": value, "before": before[control]}
    for _ in range(4):
        await ui.check()
        after = await snapshot(ui)
        if after["number"] != before["number"]:
            raise ValueError("Track changed during mixer operation")
        if after[control] == value:
            return after
        await asyncio.sleep(0.1)
    raise ValueError("Mixer outcome uncertain. Read state before retrying.")


async def bypass(ui, effect, value):
    if not effect or type(value) is not bool:
        raise ValueError("Provide exact unique plug-in name and boolean bypass")
    strip = await ui.strip()
    group = _one(
        [c for c in await ui.children(strip) if c["role"] == "AXGroup" and _label(c) == effect]
    )
    button = _one(
        [
            c
            for c in await ui.children(group)
            if c["role"] == "AXCheckBox" and _label(c) in ("Umgehen", "Bypass")
        ]
    )
    before = button.get("value")
    if before not in (0, 1):
        raise ValueError("No readable bypass")
    if before != value:
        await ui.press(button)
    for _ in range(4):
        await ui.check()
        await selected(ui)
        slots = await _slots(ui, ui.track)
        observed = _one([s for s in slots or [] if s["name"] == effect])["bypass"]
        if observed == value:
            return {"verified": True, "before": before, "after": observed, "effect": effect}
        await asyncio.sleep(0.15)
    return {"verified": False, "before": before, "after": observed}
