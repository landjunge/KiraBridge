"""Logic Pro 12.2 desktop. Resolve controls on demand and never replay a write."""

import asyncio

from . import logic_mixer as tracks


def _name(element):
    return element.get("title") or element.get("description") or ""


def _find(elements, role, *names):
    return [e for e in elements if e["role"] == role and (not names or _name(e) in names)]


def _one(elements, role, *names):
    hits = _find(elements, role, *names)
    if len(hits) != 1:
        raise ValueError(f"Expected one {role} {names}, found {len(hits)}")
    return hits[0]


async def _descend(ui, element, *roles):
    for role in roles:
        element = _one(await ui.children(element), role)
    return element


async def _slots(ui, strip):
    """Keep actual gaps, omitting the half-height insertion handles."""
    rows = []
    for child in await ui.children(strip):
        if child["role"] == "AXGroup":
            if _find(await ui.children(child), "AXCheckBox", "Umgehen", "Bypass"):
                rows.append((child["position"][1], _name(child), child["size"][1]))
        elif child["role"] == "AXButton" and _name(child) in ("Audio-Plug-in", "Audio Plug-in"):
            rows.append((child["position"][1], None, child["size"][1]))
    height = max((h for _, name, h in rows if name), default=0)
    if not height or len({y for y, _, _ in rows}) != len(rows):
        raise ValueError("Cannot establish occupied instrument and slot order")
    return [name for _, name, h in sorted(rows) if name or h >= height * 0.8]


async def _verify(ui, before, expected_name, predicate):
    # A patch can replace the whole strip. Require two matching fresh observations.
    previous = None
    for _ in range(12):
        await asyncio.sleep(0.2)
        try:
            after = await _slots(ui, await ui.strip(expected_name))
        except ValueError:
            previous = None
            continue
        if after == previous and predicate(after):
            return {"verified": True, "before": before, "after": after}
        previous = after
    return {"verified": False, "before": before, "after": previous}


async def insert(ui, category, effect, format_name):
    """Append a stock effect using its complete menu path."""
    if not all((category, effect, format_name)) or category == "Audio Units":
        raise ValueError("Supply a stock category, effect and format")
    await ui.check()
    before = await _slots(ui, await ui.strip())
    if None in before:
        raise ValueError("Non-contiguous inserts require explicit slot selection")
    strip = await ui.strip()
    slot = _one(await ui.children(strip), "AXButton", "Audio-Plug-in", "Audio Plug-in")
    await ui.click(slot)
    mixer = _one(await ui.children(ui.window), "AXGroup", "Mixer")
    item = await _descend(ui, mixer, "AXLayoutArea")
    for title in (category, effect, format_name):
        menu = await _descend(ui, item, "AXMenu")
        item = _one(await ui.children(menu), "AXMenuItem", title)
    await ui.check()
    if await _slots(ui, await ui.strip()) != before:
        raise ValueError("Channel changed while choosing effect")
    await ui.press(item, "pick")
    return await _verify(ui, before, ui.track, lambda slots: slots == [*before, effect])


async def _library_split(ui):
    group = _one(await ui.children(ui.window), "AXGroup", "Bibliothek", "Library")
    return await _descend(ui, group, "AXGroup", "AXGroup", "AXSplitGroup")


async def _library(ui):
    return _find(await ui.children(await _library_split(ui)), "AXGroup")


async def _search(ui):
    fields = []
    for group in await _library(ui):
        fields.extend(e for e in await ui.children(group) if e.get("subrole") == "AXSearchField")
    return _one(fields, "AXTextField")


async def _patch_name(ui):
    """The Library header is distinct from the track name and the search text."""
    header = _one(await ui.children(await _library_split(ui)), "AXStaticText")
    page = await ui.inspect(header)
    if page.get("value_eof") and isinstance(page.get("value"), str):
        return page["value"]
    if header.get("title") and not header.get("title_truncated"):
        return header["title"]
    raise ValueError("Current Library patch name is not observable")


async def _verify_patch(ui, original, patch, before):
    previous = None
    observed = None
    ui.track = None
    try:
        for _ in range(12):
            await asyncio.sleep(0.2)
            try:
                await ui.check()
                number, name, _ = await tracks.selected(ui)
                if number != original:
                    raise ValueError("Selected track number changed after applying the patch")
                chain = await _slots(ui, await ui.strip(name))
                observed = {
                    "number": number,
                    "track": name,
                    "patch": await _patch_name(ui),
                    "slots": chain,
                }
                if observed == previous and observed["patch"] == patch and any(chain):
                    return {"verified": True, "before": before, "after": observed}
                previous = observed
            except ValueError:
                previous = None
    finally:
        ui.track = before["track"]
    return {"verified": False, "before": before, "after": observed}


async def _hit(ui, patch):
    tables = []
    for group in await _library(ui):
        for area in _find(await ui.children(group), "AXScrollArea"):
            tables.extend((area, t) for t in _find(await ui.children(area), "AXTable"))
    if not tables:
        return None
    if len(tables) != 1:
        raise ValueError("Ambiguous Library result table")
    area, table = tables[0]
    matches = []
    for row in _find(await ui.children(table), "AXRow"):
        cells = _find(await ui.children(row), "AXCell")
        if not cells:
            raise ValueError("Unreadable patch result")
        label = await _descend(ui, cells[0], "AXStaticText")
        if (await ui.inspect(label)).get("value") == patch:
            matches.append(label)
    if len(matches) > 1:
        raise ValueError("Ambiguous patch name")
    if not matches:
        return None
    label = matches[0]
    for start, span, pos, size in zip(
        area["position"], area["size"], label["position"], label["size"], strict=True
    ):
        if size <= 0 or not start <= pos + size / 2 < start + span:
            raise ValueError("Patch result is outside the visible Library area")
    return label


async def load_patch(ui, patch):
    """Select the exact Library result on the current software instrument track."""
    if not patch.strip() or patch == ui.track:
        raise ValueError("Use a distinct patch name to verify the change")
    await ui.check()
    number, name, _ = await tracks.selected(ui)
    before_slots = await _slots(ui, await ui.strip())
    if not _find(await ui.children(ui.window), "AXGroup", "Bibliothek", "Library"):
        bar = _one(await ui.children(ui.window), "AXGroup", "Steuerungsleiste", "Control Bar")
        await ui.press(_one(await ui.children(bar), "AXCheckBox", "Bibliothek", "Library"))
        await ui.check()
    before = {
        "number": number,
        "track": name,
        "patch": await _patch_name(ui),
        "slots": before_slots,
    }
    search = await _search(ui)
    await ui.set_value(search, patch)
    await ui.check()
    updated = await ui.inspect(await _search(ui))
    if updated.get("value") != patch:
        raise ValueError("Library search did not accept patch name")
    confirmed_field = {**updated["element"], "element_token": updated["element_token"]}
    await ui.press(confirmed_field, "confirm")
    for _ in range(6):
        await asyncio.sleep(0.2)
        await ui.check()
        label = await _hit(ui, patch)
        if label:
            break
    else:
        raise ValueError("No exact Library result")
    if await _slots(ui, await ui.strip()) != before_slots:
        raise ValueError("Channel changed during search")
    await ui.check()
    live = await ui.inspect(label)
    if live.get("value") != patch or live["element"]["position"] != label["position"]:
        raise ValueError("Patch result moved or changed")
    await ui.click(label)
    return await _verify_patch(ui, number, patch, before)
