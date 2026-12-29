"""Reconcile Logic 12.2 controls with visible tracks in the same project."""

import time


def _header(rows, number, name):
    hits = [row for row in rows if row["name"] == name]
    if len(hits) == 1 and hits[0]["number"] == number:
        return hits[0]


def _added(before, after):
    """Logic can display 1, 27, 28. A list index is not a track number."""
    names = [row["name"] for row in after]
    candidates = [
        row
        for i, row in enumerate(after)
        if names[:i] + names[i + 1 :] == before and names.count(row["name"]) == 1
    ]
    if len(candidates) == 1:
        return {key: candidates[0][key] for key in ("number", "name")}


def _guard(live, project):
    ax = live.logic_live
    app = ax.logic()
    name, _ = ax.project_window(app)
    if name not in (project, project + ".logicx") or not ax.attr(app, "AXFrontmost"):
        raise ax.LogicError("project_not_in_front")
    state = ax.transport(project)
    if state["dialogs"] or state.get("playing") is not False or state.get("recording") is not False:
        raise ax.LogicError("stop_transport_or_resolve_dialog")
    return app


def _mute(live, v, app, write):
    ax, w = live.logic_live, live.logic_write
    project, number, name = v["project"], v["strip"], v["name"]
    if v["value"] not in (0, 1):
        raise ax.LogicError("invalid_mute_value")

    def read():
        tracks = ax.tracks(project)
        header = _header(tracks["tracks"], number, name)
        if tracks["dialogs"] or not header or type(header["mute"]) is not bool:
            raise ax.LogicError("mute_header_unconfirmed")
        return header["mute"]

    strip = w._find_strip(app, project, number, name)
    if live.logic_routing._names(app, project).count(name) != 1:
        raise ax.LogicError("ambiguous_strip")
    button = ax._child(strip, ax.MUTE)
    if button is None:
        raise ax.LogicError("control_missing")
    before, wanted = read(), bool(v["value"])
    if before != wanted:
        _guard(live, project)
        write(w._press, button)
        time.sleep(0.3)
    after = read()
    return dict(
        strip=number,
        name=name,
        control="mute",
        before=before,
        wanted=wanted,
        applied=before != wanted,
        after=after,
        reached=after == wanted,
    )


def _delete(live, v, app, write):
    ax, tracks = live.logic_live, live.logic_tracks
    project, number, name = v["project"], v["track"], v["name"]
    rows = tracks._headers(app, project)
    before = [t for _, t, _ in rows]
    if [(n, t) for n, t, _ in rows if n == number] != [(number, name)] or before.count(name) != 1:
        raise ax.LogicError("track_does_not_match")
    if [n for n, _, h in rows if ax.attr(h, "AXSelected")] != [number]:
        tracks._focus(app, project, number, name)
    _guard(live, project)
    focused = tracks._headers(app, project)
    if [(n, t) for n, t, _ in focused] != [(n, t) for n, t, _ in rows] or [
        (n, t) for n, t, h in focused if ax.attr(h, "AXSelected")
    ] != [(number, name)]:
        raise ax.LogicError("track_not_focused")
    write(tracks._menu, app, ("Spur", "Spur löschen"))
    after = tracks._names(app, project)
    return dict(
        number=number,
        name=name,
        before=before,
        after=after,
        applied=True,
        reached=after == [t for t in before if t != name] and not ax.blocking(app),
    )


def _marker(live, app, project, bar, create, write):
    """Keep the same marker list open for preflight and verification."""
    ax, timeline = live.logic_live, live.logic_timeline
    if timeline._marker_window(app) is not None:
        raise ax.LogicError("close_existing_marker_list")
    with timeline._Markers(app, project) as listed:
        before = listed.read()
        here = [m for m in before if m["bar"] == bar]
        if create and here:
            raise ax.LogicError("marker_exists")
        if not create and len(here) != 1:
            raise ax.LogicError("missing_or_ambiguous_marker")
        timeline._front(app, project)
        _guard(live, project)
        if timeline._position(app, project) != (bar, 1):
            write(timeline._step, app, project, "Takt", bar)
            write(timeline._step, app, project, "Beat", 1)
        _guard(live, project)
        if timeline._position(app, project) != (bar, 1) or listed.read() != before:
            raise ax.LogicError("marker_target_changed")
        entry = "Marker erstellen" if create else "Marker an Abspielposition löschen"
        write(timeline._menu, app, ("Navigieren", entry))
        deadline = time.monotonic() + 1
        while True:
            if timeline._marker_window(app) is None:
                raise ax.LogicError("lost_marker_list")
            after = listed.read()
            if after != before or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        unchanged = [m for m in before if m["bar"] != bar] == [m for m in after if m["bar"] != bar]
        reached = unchanged and sum(m["bar"] == bar for m in after) == int(create)
        return dict(before=before, after=after, applied=True, reached=reached)


def run(live, route, values):
    """Use the installed Atlas primitives. Never retry a write after losing its result."""
    op = route.get("operation")
    mute = op == "set_strip" and values.get("control") == "mute"
    marker = op in ("create_marker", "delete_marker")
    if not mute and not marker and op not in ("set_playhead", "delete_track", "add_track", "mixer"):
        return live.run(route, values)
    if route["adapter"] != live.ADAPTER or set(route["params"]) != set(live.OPERATIONS[op][1]):
        raise live.Blocked("invalid_logic_route")
    ax = live.logic_live
    project = values["project"]
    changed = False

    def write(fn, *args):
        nonlocal changed
        changed = True
        return fn(*args)

    try:
        if op == "mixer":
            result = live.run(route, values)
            if result["accepted"]:
                strips = result["value"]["strips"]
                names = [s["name"] for s in strips]
                try:
                    rows = ax.tracks(project)["tracks"]
                except ax.LogicError:
                    return result
                for n, strip in enumerate(strips, 1):
                    head = _header(rows, n, strip["name"])
                    if head and names.count(strip["name"]) == 1 and type(head["mute"]) is bool:
                        strip["mute"] = head["mute"]
            return result
        live.logic_write._prepare()
        app = _guard(live, project)
        if marker:
            value = _marker(live, app, project, int(values["bar"]), op == "create_marker", write)
        elif mute:
            value = _mute(live, values, app, write)
        elif op == "delete_track":
            value = _delete(live, values, app, write)
        elif op == "add_track":
            tracks = live.logic_tracks
            before = tracks._names(app, project)
            areas = tracks._group(tracks._window(app, project), "Spuren enthält")
            if not areas:
                raise ax.LogicError("missing_tracks_area")
            tracks._true(areas[-1], "AXFocused")
            _guard(live, project)
            write(tracks._menu, app, ("Spur", "Neue Spur für Software-Instrument"))
            # The menu already waits for Logic. Only wait longer while headers are stale.
            deadline = time.monotonic() + 2
            while True:
                rows = tracks._headers(app, project)
                after = [name for _, name, _ in rows]
                track = _added(before, [dict(number=n, name=t) for n, t, _ in rows])
                if track or time.monotonic() >= deadline or ax.blocking(app):
                    break
                time.sleep(0.1)
            value = dict(before=before, after=after, applied=True, track=track, reached=bool(track))
        else:
            timeline = live.logic_timeline
            before = timeline._position(app, project)
            target = int(values["bar"]), int(values["beat"])
            # In Cycle mode the return button goes to the left locator, not necessarily bar 1.
            if "Zum linken Locator-Punkt gehen" not in timeline._bar(app, project):
                return live.run(route, values)
            for label, amount in zip(("Takt", "Beat"), target, strict=True):
                _guard(live, project)
                write(timeline._step, app, project, label, amount)
            after = timeline._position(app, project)
            value = dict(
                before=list(before), after=list(after), applied=True, reached=after == target
            )
        _guard(live, project)
        return {
            "accepted": value["reached"],
            "value": value,
            "error": None if value["reached"] else "value_not_reached",
        }
    except (ax.LogicError, ValueError, TypeError, KeyError, OSError, StopIteration) as exc:
        if changed:
            raise live.Uncertain("check_logic_state") from exc
        return {
            "accepted": False,
            "error": str(exc) if isinstance(exc, ax.LogicError) else "unreadable_target",
        }
