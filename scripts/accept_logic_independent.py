#!/usr/bin/env python3
"""Offline, non-writing Logic acceptance plan and independent evidence evaluator.

No Logic, CoreMIDI, GUI, network, or service calls are made. A separately
authorized collector must record observations from the named disposable project.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path, PurePath
from typing import Any

PLAN_SCHEMA = "kirabridge.logic.independent.plan.v1"
EVIDENCE_SCHEMA = "kirabridge.logic.independent.evidence.v1"
REPORT_SCHEMA = "kirabridge.logic.independent.report.v1"
TRACK_IDS = tuple(f"track-{n}" for n in range(1, 9))
BROAD_TRACK_IDS = tuple(f"track-{n}" for n in range(1, 33))
MATRIX_SOURCE = Path(__file__).parent / "fixtures" / "logic_independent_matrix.json"
EPSILON = 0.002
MAX_JSON = 1024 * 1024
MAX_OBSERVATIONS = 100
PLUGIN = {"track_id": "track-3", "slot": 1, "name": "Tape Delay", "parameter": "Feedback"}
WINDOWS = {"track-1": (4, 8), "track-2": (12, 16)}


class MissingObservation(ValueError):
    """The evidence cannot establish the result."""


class ContraryObservation(ValueError):
    """The observed state contradicts a required assertion."""


def _project_path(project: str) -> str:
    if not isinstance(project, str) or not project.strip() or "\0" in project:
        raise ValueError("project must be a non-empty absolute .logicx path")
    path = PurePath(project)
    if not path.is_absolute() or ".." in path.parts or path.suffix.casefold() != ".logicx":
        raise ValueError("project must be a non-empty absolute .logicx path without '..'")
    return str(path)


def _fingerprint(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_plan(project: str, *, scope: str = "broad") -> dict:
    """Describe ordered probes; this never opens, modifies, or verifies a project."""
    if scope not in ("core", "broad"):
        raise ValueError("scope must be core or broad")
    tracks = BROAD_TRACK_IDS if scope == "broad" else TRACK_IDS
    rows = [
        {"id": "preflight", "operation": "observe-baseline"},
        {"id": "transport", "operation": "play-observe-stop"},
    ]
    rows.extend(
        {
            "id": f"fader-{index}",
            "operation": "set-fader",
            "track_id": track,
            "value": 0.25 if index % 2 == 0 else 0.75,
            **({"bank_start": 1 + (index // 8) * 8} if scope == "broad" else {}),
        }
        for index, track in enumerate(tracks[:8])
    )
    if scope == "broad":
        rows.extend(_extra_banks())
    rows.extend(
        [
            {"id": "mute", "operation": "toggle-mute", "track_id": "track-3"},
            {"id": "solo", "operation": "toggle-solo", "track_id": "track-3"},
            {
                "id": "plugin-parameter",
                "operation": "set-plugin-parameter",
                "target": dict(PLUGIN),
                "value": 0.40,
            },
            {
                "id": "touch-write",
                "operation": "write-touch-automation",
                "beat_windows": {track: list(window) for track, window in WINDOWS.items()},
            },
            {"id": "save-reopen", "operation": "save-close-reopen"},
            {"id": "isolation", "operation": "observe-final-isolation"},
        ]
    )
    if scope == "broad":
        # Insert all scoped fixture controls and Touch anchors before the save proof.
        rows[
            rows.index(next(row for row in rows if row["id"] == "plugin-parameter")) : rows.index(
                next(row for row in rows if row["id"] == "touch-write")
            )
        ] = _fixture_checks()
        save = next(row for row in rows if row["id"] == "save-reopen")
        save["plugin_anchors"] = [
            row["target"] for row in rows if row["operation"] == "write-plugin-touch-automation"
        ]
    plan = {
        "schema": PLAN_SCHEMA,
        "project": _project_path(project),
        "scope": scope,
        "track_ids": list(tracks),
        "execution": "offline_evidence_only",
        "requires_disposable_copy": True,
        "requires_independent_observer": True,
        "stages": rows,
        "checks": rows,
    }
    return {**plan, "plan_id": _fingerprint(plan)}


def _extra_banks() -> list[dict]:
    rows = []
    previous = 1
    for bank in (9, 17, 25):
        rows.append(
            {
                "id": f"bank-to-{bank}",
                "operation": "select-bank",
                "from": previous,
                "bank_start": bank,
            }
        )
        if bank == 9:
            rows.extend(
                [
                    {
                        "id": "select-native-t9",
                        "operation": "select-native-track",
                        "target": "track-9",
                    },
                    *(
                        {
                            "id": f"select-mcu-bank-2-strip-{strip}",
                            "operation": "select-mcu-track",
                            "target": f"track-{8 + strip}",
                            "physical_strip": strip,
                            "bank_start": 9,
                        }
                        for strip in (2, 3, 5)
                    ),
                ]
            )
        rows.extend(
            {
                "id": f"fader-{index}",
                "operation": "set-fader",
                "track_id": BROAD_TRACK_IDS[index],
                "value": 0.25 if index % 2 == 0 else 0.75,
                "bank_start": bank,
            }
            for index in range(bank - 1, bank + 7)
        )
        previous = bank
    rows.extend(
        [
            {"id": "jump-25-to-9", "operation": "select-bank", "from": 25, "bank_start": 9},
            {
                "id": "group-a-fader",
                "operation": "set-group-fader",
                "bank_start": 9,
                "group_id": "group-a",
                "track_id": "track-10",
                "members": ["track-10", "track-11"],
                "delta": 0.10,
            },
            {"id": "jump-9-to-25", "operation": "select-bank", "from": 9, "bank_start": 25},
            {
                "id": "select-mcu-t32",
                "operation": "select-mcu-track",
                "target": "track-32",
                "bank_start": 25,
            },
            {"id": "bank-to-1", "operation": "select-bank", "from": 25, "bank_start": 1},
            {"id": "master-fader", "operation": "set-master", "value": 0.60},
            {"id": "cycle-toggle", "operation": "toggle-cycle"},
        ]
    )
    return rows


def _fixture_checks() -> list[dict]:
    matrix = _read_json(MATRIX_SOURCE)
    fixtures = matrix.get("plugin_instances")
    if matrix.get("schema") != "kirabridge.logic.independent.matrix.v1" or not fixtures:
        raise ValueError("missing or incompatible fixture matrix")
    controls = []
    anchors = []
    inventory = []
    for fixture in fixtures:
        label = fixture["track"]
        track_id = f"track-{int(label[1:])}"
        if track_id not in BROAD_TRACK_IDS:
            raise ValueError("fixture plug-in assigned outside the acceptance project")
        instance = {"track_id": track_id, "slot": fixture["slot"], "name": fixture["plugin"]}
        inventory.append({**instance, "parameters": fixture["targets"]})
        for parameter in fixture["targets"]:
            slug = parameter.replace(" ", "-")
            target = {**instance, "parameter": parameter}
            binary = any(token in parameter for token in ("enabled", "sync", "invert", "mono"))
            controls.append(
                {
                    "id": f"plugin-{label.lower()}-{slug}",
                    "operation": "set-plugin-parameter",
                    "target": target,
                    "negative_target": {
                        "track_id": "track-2" if track_id == "track-9" else "track-9",
                        "slot": "audio_fx_1",
                        "name": "Channel EQ",
                        "parameter": "bell gain",
                    },
                    "toggle": binary,
                    "value": True if binary else 0.40,
                }
            )
        parameter = fixture.get("automation_anchor")
        if parameter:
            target = {**instance, "parameter": parameter}
            first = 20 + len(anchors) * 8
            anchors.append(
                {
                    "id": f"touch-plugin-{label.lower()}",
                    "operation": "write-plugin-touch-automation",
                    "target": target,
                    "beat_window": [first, first + 4],
                }
            )
    if len(fixtures) < 8:
        raise ValueError("broad scope requires all eight plug-in fixture instances")
    return [
        {"id": "plugin-inventory", "operation": "observe-plugin-inventory", "instances": inventory},
        *controls,
        *anchors,
    ]


def _get(record: dict, key: str) -> Any:
    if key not in record or record[key] is None:
        raise MissingObservation(f"missing observation: {key}")
    return record[key]


def _flag(record: dict, key: str, expected: bool) -> None:
    value = _get(record, key)
    if type(value) is not bool:
        raise MissingObservation(f"{key} must be a boolean")
    if value is not expected:
        raise ContraryObservation(f"{key} was {value}, expected {expected}")


def _number(value: Any, label: str, *, normalized: bool = True) -> float:
    if type(value) not in (int, float):
        raise MissingObservation(f"{label} must be a finite number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise MissingObservation(f"{label} must be a finite number") from exc
    if not math.isfinite(value):
        raise MissingObservation(f"{label} must be a finite number")
    if normalized and not 0 <= value <= 1:
        raise MissingObservation(f"{label} must be normalized to 0..1")
    return value


def _close(value: float, expected: float) -> bool:
    return abs(value - expected) <= EPSILON


def _same(got: float, want: float, label: str) -> None:
    if not _close(got, want):
        raise ContraryObservation(f"{label} is {got:.4f}, expected {want:.4f}")


def _tracks(record: dict, track_ids: tuple[str, ...]) -> list[dict]:
    tracks = _get(record, "tracks")
    if not isinstance(tracks, list) or not all(isinstance(track, dict) for track in tracks):
        raise MissingObservation("tracks must include all independently observed rows")
    observed = [_get(track, "id") for track in tracks]
    if observed != list(track_ids):
        raise ContraryObservation("track order/identity differs from the test fixture")
    return tracks


def _faders(
    before: dict,
    after: dict,
    track_ids: tuple[str, ...],
    target: str = "",
    expected: float = 0.0,
) -> None:
    a, b = _tracks(before, track_ids), _tracks(after, track_ids)
    for old, new in zip(a, b, strict=True):
        track = old["id"]
        start = _number(_get(old, "fader"), f"{track} before")
        end = _number(_get(new, "fader"), f"{track} after")
        if track == target:
            if _close(start, expected):
                raise MissingObservation(f"{track} already at target before command")
            _same(end, expected, track)
        else:
            _same(end, start, f"unaddressed {track}")
    start = _number(_get(before, "master"), "master before")
    if target == "master":
        if _close(start, expected):
            raise MissingObservation("master already at target before command")
        _same(_number(_get(after, "master"), "master after"), expected, "addressed master")
    else:
        _same(_number(_get(after, "master"), "master after"), start, "unaddressed master")


def _group_fader(row: dict, before: dict, after: dict, track_ids: tuple[str, ...]) -> None:
    for snapshot in (before, after):
        if _get(snapshot, "bank_start") != row["bank_start"]:
            raise ContraryObservation("group test used the wrong bank")
        groups = _get(snapshot, "groups")
        if not isinstance(groups, dict) or row["group_id"] not in groups:
            raise MissingObservation("active group assignment not independently observed")
        if groups[row["group_id"]] != row["members"]:
            raise ContraryObservation("fixture group membership is wrong")
    for a, b in zip(_tracks(before, track_ids), _tracks(after, track_ids), strict=True):
        old = _number(_get(a, "fader"), f"{a['id']} before")
        new = _number(_get(b, "fader"), f"{a['id']} after")
        expected = old + row["delta"] if a["id"] in row["members"] else old
        if not 0 <= expected <= 1:
            raise MissingObservation("group test baseline risks fader clamping")
        _same(new, expected, f"group fixture {a['id']}")
    _same(
        _number(_get(after, "master"), "master after"),
        _number(_get(before, "master"), "master before"),
        "unaddressed group master",
    )


def _bool_change(
    before: dict,
    after: dict,
    kind: str,
    target: str,
    track_ids: tuple[str, ...],
) -> None:
    for old, new in zip(_tracks(before, track_ids), _tracks(after, track_ids), strict=True):
        initial, final = _get(old, kind), _get(new, kind)
        if type(initial) is not bool or type(final) is not bool:
            raise MissingObservation(f"{kind} requires boolean values for all fixture tracks")
        if old["id"] == target:
            if initial:
                raise MissingObservation(f"target {kind} already enabled before command")
            if not final:
                raise ContraryObservation(f"target {kind} did not become enabled")
        elif final != initial:
            raise ContraryObservation(f"unaddressed {old['id']} {kind} changed")
    _faders(before, after, track_ids)


def _curves(
    record: dict,
    field: str = "automation",
) -> dict[tuple[str, str], list[tuple[float, float]]]:
    collection = _get(record, field)
    if not isinstance(collection, list):
        raise MissingObservation("automation must be an observed list (empty if no curves)")
    out = {}
    for curve in collection:
        if not isinstance(curve, dict):
            raise MissingObservation("invalid observed curve")
        track, parameter = _get(curve, "track_id"), _get(curve, "parameter")
        if not isinstance(track, str) or not isinstance(parameter, str):
            raise MissingObservation("curve lacks stable track/parameter identity")
        key = (track, parameter)
        points = _get(curve, "points")
        if key in out or not isinstance(points, list):
            raise MissingObservation("duplicated curve or missing point list")
        observed = []
        for point in points:
            if not isinstance(point, list) or len(point) != 2:
                raise MissingObservation("each automation point must be [beat, normalized value]")
            observed.append(
                (
                    _number(point[0], "beat", normalized=False),
                    _number(point[1], "value"),
                )
            )
        if observed != sorted(observed) or len({p[0] for p in observed}) != len(observed):
            raise MissingObservation("automation beats must be strictly ordered")
        out[key] = observed
    return out


def _window(curves: dict, key: tuple[str, str], window: tuple | list) -> None:
    first, last = window
    points = curves.get(key)
    if not points or len(points) < 2:
        raise ContraryObservation(f"{key} lacks two observed automation points")
    if not all(first <= beat <= last for beat, _ in points):
        raise ContraryObservation(f"{key} automation falls outside the assigned beat window")
    values = [value for _, value in points]
    if max(values) - min(values) < 0.02:
        raise ContraryObservation(f"{key} automation did not move appreciably")


def _curves_expected(curves: dict) -> None:
    for track, window in WINDOWS.items():
        _window(curves, (track, "volume"), window)


def _same_curves(first: dict, second: dict, label: str) -> None:
    if first.keys() != second.keys():
        raise ContraryObservation(f"{label}: automation occupied different tracks or parameters")
    for key in first:
        a, b = first[key], second[key]
        if len(a) != len(b):
            raise ContraryObservation(f"{label}: automation point counts differ")
        for (t1, v1), (t2, v2) in zip(a, b, strict=True):
            _same(t1, t2, f"{label} beat")
            _same(v1, v2, f"{label} value")


def _route(
    snapshot: dict,
    target: dict,
    *,
    strong_identity: bool,
    field: str = "plugin",
) -> dict:
    plugin = _get(snapshot, field)
    if not isinstance(plugin, dict):
        raise MissingObservation("plugin must include track, insert, name and parameter")
    for key, value in target.items():
        if _get(plugin, key) != value:
            raise ContraryObservation(f"wrong plug-in route: {key}")
    if strong_identity and not all(
        isinstance(_get(plugin, key), str) and plugin[key].strip()
        for key in ("instance_id", "page", "parameter_id")
    ):
        raise MissingObservation("plug-in route lacks stable instance/page/parameter identity")
    return plugin


def _inventory(row: dict, after: dict) -> None:
    inventory = _get(after, "plugin_inventory")
    if not isinstance(inventory, list):
        raise MissingObservation("explicit inventory of readable plug-in parameters required")
    instances = set()
    for expected in row["instances"]:
        matches = [
            instance
            for instance in inventory
            if isinstance(instance, dict)
            and all(instance.get(key) == expected[key] for key in ("track_id", "slot", "name"))
        ]
        if len(matches) != 1:
            raise MissingObservation("missing or ambiguous observed plug-in instance")
        observed = matches[0]
        instance_id = _get(observed, "instance_id")
        if not isinstance(instance_id, str) or not instance_id:
            raise MissingObservation("plug-in instance identity is not stable")
        if instance_id in instances:
            raise ContraryObservation("multiple fixtures resolve to one plug-in instance")
        instances.add(instance_id)
        controls = _get(observed, "controls")
        if not isinstance(controls, dict):
            raise MissingObservation("readability and writability classifications absent")
        if set(expected["parameters"]) - controls.keys():
            raise MissingObservation("one or more planned parameters were not discovered")
        if any(value not in ("writable", "read_only", "unknown") for value in controls.values()):
            raise MissingObservation("invalid parameter classification")
        if any(value == "unknown" for value in controls.values()):
            raise MissingObservation("unknown parameter capabilities remain")
        if any(
            value == "writable" and key not in expected["parameters"]
            for key, value in controls.items()
        ):
            raise MissingObservation("unplanned writable controls need separate acceptance rows")


def _run_assertions(
    row: dict,
    before: dict,
    action: dict,
    after: dict,
    track_ids: tuple[str, ...],
    broad: bool,
) -> None:
    check, operation = row["id"], row["operation"]
    if check == "preflight":
        for snapshot in (before, after):
            _flag(snapshot, "isolated", True)
            _flag(snapshot, "recording", False)
            _flag(snapshot, "playing", False)
            if broad:
                _flag(snapshot, "dialog_open", False)
                if _get(snapshot, "bank_start") != 1:
                    raise ContraryObservation("preflight must start in bank 1")
        _faders(before, after, track_ids)
    elif check == "transport":
        _flag(before, "playing", False)
        _flag(after, "played", True)
        _flag(after, "playing", False)
        if _get(action, "events") != ["play", "stop"]:
            raise ContraryObservation("expected Play and then Stop")
        if broad:
            initial = _number(_get(before, "beat"), "initial beat", normalized=False)
            played = _number(_get(after, "played_beat"), "playing beat", normalized=False)
            stopped = _number(_get(after, "beat"), "stopped beat", normalized=False)
            stable = _number(_get(after, "stopped_beat_repeat"), "stable beat", normalized=False)
            if played <= initial:
                raise ContraryObservation("transport position did not advance")
            _same(stopped, stable, "transport position after Stop")
    elif check.startswith("fader-"):
        if broad and any(_get(part, "bank_start") != row["bank_start"] for part in (before, after)):
            raise ContraryObservation("fader was not tested on the intended bank")
        _faders(before, after, track_ids, row["track_id"], row["value"])
    elif operation == "set-group-fader":
        _group_fader(row, before, after, track_ids)
    elif check == "master-fader":
        _faders(before, after, track_ids, "master", row["value"])
    elif operation == "select-bank":
        if (
            _get(before, "bank_start") != row["from"]
            or _get(after, "bank_start") != row["bank_start"]
        ):
            raise ContraryObservation("bank move did not reach the requested offset")
        _faders(before, after, track_ids)
    elif operation in ("select-native-track", "select-mcu-track"):
        if broad:
            initial_groups, final_groups = (_get(part, "groups") for part in (before, after))
            if not all(
                isinstance(groups, dict)
                and "group-a" in groups
                and all(
                    isinstance(members, list)
                    and all(isinstance(v, str) and v in track_ids for v in members)
                    and len(members) == len(set(members))
                    for members in groups.values()
                )
                for groups in (initial_groups, final_groups)
            ):
                raise MissingObservation(
                    "selection requires independently observed group membership"
                )
            if {k: set(v) for k, v in initial_groups.items()} != {
                k: set(v) for k, v in final_groups.items()
            }:
                raise ContraryObservation("Select changed group membership")
        if _get(before, "selected_track") == row["target"]:
            raise MissingObservation("target was already selected before command")
        if _get(after, "selected_track") != row["target"]:
            raise ContraryObservation("wrong selected track")
        if "bank_start" in row and _get(after, "bank_start") != row["bank_start"]:
            raise ContraryObservation("wrong selected bank")
        _faders(before, after, track_ids)
    elif check == "cycle-toggle":
        _flag(before, "cycle", False)
        _flag(after, "cycle_seen", True)
        _flag(after, "cycle", False)
        cycle_range = _get(after, "cycle_range")
        if cycle_range != [4, 8]:
            raise ContraryObservation("cycle range does not match fixture")
    elif check in ("mute", "solo"):
        _bool_change(before, after, check, row["track_id"], track_ids)
    elif check == "plugin-inventory":
        _inventory(row, after)
    elif operation == "set-plugin-parameter":
        a, b = (_route(part, row["target"], strong_identity=broad) for part in (before, after))
        if broad:
            for field in ("instance_id", "page", "parameter_id", "unit"):
                if _get(a, field) != _get(b, field):
                    raise ContraryObservation(f"plug-in {field} changed during readback")
        if row.get("toggle"):
            if _get(a, "value") is not False:
                raise MissingObservation("toggle needs a confirmed false baseline")
            if _get(b, "value") is not True:
                raise ContraryObservation("toggle readback did not become true")
        else:
            start = _number(_get(a, "value"), "plug-in value before")
            if _close(start, row["value"]):
                raise MissingObservation("plug-in parameter already at target")
            _same(
                _number(_get(b, "value"), "plug-in value after"),
                row["value"],
                "plug-in parameter readback",
            )
        if broad:
            duplicate_a, duplicate_b = (
                _route(part, row["negative_target"], strong_identity=True, field="negative_control")
                for part in (before, after)
            )
            if duplicate_a["instance_id"] == a["instance_id"]:
                raise ContraryObservation("negative control aliases the addressed plug-in instance")
            fields = ("instance_id", "parameter_id", "page", "unit")
            if any(_get(duplicate_a, field) != _get(duplicate_b, field) for field in fields):
                raise ContraryObservation("unaddressed plug-in instance identity changed")
            _same(
                _number(_get(duplicate_a, "value"), "negative control before"),
                _number(_get(duplicate_b, "value"), "negative control after"),
                "unaddressed plug-in parameter",
            )
        _faders(before, after, track_ids)
    elif operation == "write-plugin-touch-automation":
        old, new = _curves(before), _curves(after)
        target = row["target"]
        key = (target["track_id"], target["parameter"])
        if key in old:
            raise MissingObservation("baseline already contains the targeted plug-in lane")
        a, b = (_route(part, target, strong_identity=True) for part in (before, after))
        if a["instance_id"] != b["instance_id"] or a["parameter_id"] != b["parameter_id"]:
            raise ContraryObservation("wrong plug-in instance or parameter lane")
        _window(new, key, row["beat_window"])
        _same_curves(old, {k: v for k, v in new.items() if k != key}, "unaddressed automation")
    elif check == "touch-write":
        old, new = _curves(before), _curves(after)
        target = {(track, "volume") for track in WINDOWS}
        if target & old.keys():
            raise MissingObservation("baseline already contains targeted automation")
        _curves_expected(new)
        _same_curves(
            {k: v for k, v in old.items() if k not in target},
            {k: v for k, v in new.items() if k not in target},
            "unaddressed automation",
        )
    elif check == "save-reopen":
        old, new = _curves(before), _curves(after)
        _flag(after, "reopen_confirmed", True)
        _curves_expected(old)
        _same_curves(old, new, "save/reopen")
        if broad:
            for anchor in row["plugin_anchors"]:
                key = (anchor["track_id"], anchor["parameter"])
                if not old.get(key):
                    raise ContraryObservation("required plug-in automation absent before save")
            _flag(after, "replay_observed_without_input", True)
            keys = {(track, "volume") for track in WINDOWS}
            keys.update(
                (target["track_id"], target["parameter"]) for target in row["plugin_anchors"]
            )
            witnesses = _curves(after, "replay")
            if keys - witnesses.keys():
                raise MissingObservation("missing replay capture for one or more tested lanes")
            # Evidence may include raw intermediate readings; compare sampled curve endpoints.
            for key in keys:
                if len(witnesses[key]) < 2:
                    raise MissingObservation("missing start/end replay samples")
                for observed, expected in zip(
                    (witnesses[key][0], witnesses[key][-1]),
                    (new[key][0], new[key][-1]),
                    strict=True,
                ):
                    _same(observed[0], expected[0], "replay position")
                    _same(observed[1], expected[1], "replay parameter")
    elif check == "isolation":
        _flag(after, "isolated", True)
        _flag(after, "recording", False)
        _flag(after, "playing", False)
        _flag(after, "protected_project_unchanged", True)
        if broad and _get(after, "automation_mode") != "read":
            raise ContraryObservation("automation mode not restored to Read")
        _faders(before, after, track_ids)


def _snapshot(record: dict, key: str, project: str, run_id: str) -> tuple[dict, int]:
    snapshot = _get(record, key)
    if not isinstance(snapshot, dict):
        raise MissingObservation(f"{key} is not a snapshot")
    if _get(snapshot, "project") != project or _get(snapshot, "run_id") != run_id:
        raise ContraryObservation(f"{key} identity is not the bound project/run")
    if snapshot.get("complete") is not True:
        raise MissingObservation(f"{key} snapshot not independently complete")
    sequence = _get(snapshot, "sequence")
    if type(sequence) is not int or sequence < 0:
        raise MissingObservation(f"{key} sequence must be a nonnegative integer")
    return snapshot, sequence


def evaluate(plan: dict, evidence: dict) -> dict:
    """Evaluate prepared observations without opening files or accessing any live tool."""
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise ValueError("invalid plan schema")
    project = _project_path(plan.get("project"))
    if plan != build_plan(project, scope=plan.get("scope")):
        raise ValueError("plan differs from the canonical plan for this test project")
    if not isinstance(evidence, dict) or evidence.get("schema") != EVIDENCE_SCHEMA:
        raise ValueError("invalid evidence schema")
    if evidence.get("plan_id") != plan["plan_id"] or evidence.get("project") != project:
        raise ValueError("evidence belongs to a different plan or test project")
    run_id = evidence.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 128:
        raise ValueError("evidence must include a bounded run_id")
    rows = evidence.get("observations")
    if not isinstance(rows, list) or len(rows) > MAX_OBSERVATIONS:
        raise ValueError("observations must be a bounded list")
    ids = {row["id"]: i for i, row in enumerate(plan["checks"])}
    observations: dict[str, dict] = {}
    for record in rows:
        key = record.get("id") if isinstance(record, dict) else None
        if not isinstance(key, str) or key not in ids or key in observations:
            raise ValueError("unknown or duplicate observation ID")
        observations[key] = record
    if list(observations) != sorted(observations, key=ids.__getitem__):
        raise ValueError("observations must preserve plan order")

    checks = {}
    latest = -1
    stopped = False
    written_curves = None
    written_plugin_lanes = {}
    for row in plan["checks"]:
        key = row["id"]
        record = observations.get(key)
        try:
            if stopped:
                raise MissingObservation(
                    "endpoint disconnected; subsequent observations not accepted"
                )
            if record is None:
                raise MissingObservation("no observation captured")
            before, first = _snapshot(record, "before", project, run_id)
            action = _get(record, "action")
            if not isinstance(action, dict):
                raise MissingObservation("action must be recorded")
            if _get(action, "operation") != row["operation"]:
                raise ContraryObservation("action does not match the approved plan row")
            status = _get(action, "status")
            if status == "disconnected":
                stopped = True
                raise MissingObservation("endpoint disconnected; session no longer bound")
            if status in ("unsupported", "timeout", "unavailable"):
                raise MissingObservation(f"{status}: no usable readback")
            if status == "error":
                raise ContraryObservation("observed explicit action error")
            if status != "ok":
                raise MissingObservation("action status is not recognized")
            after, last = _snapshot(record, "after", project, run_id)
            if first < latest or last <= first:
                raise MissingObservation("stale or reordered snapshot sequence")
            latest = last
            if key == "save-reopen":
                if written_curves is None:
                    raise MissingObservation("same-run Touch write evidence is unavailable")
                saving = _curves(before)
                _same_curves(written_curves, saving, "same-run Touch to save")
                for anchor in row.get("plugin_anchors", []):
                    lane = (anchor["track_id"], anchor["parameter"])
                    if lane not in written_plugin_lanes:
                        raise MissingObservation(f"same-run plug-in Touch evidence absent: {lane}")
                    _same_curves(
                        {lane: written_plugin_lanes[lane]},
                        {lane: saving.get(lane, [])},
                        "same-run plug-in Touch to save",
                    )
            _run_assertions(
                row,
                before,
                action,
                after,
                tuple(plan["track_ids"]),
                plan["scope"] == "broad",
            )
            if key == "touch-write":
                written_curves = _curves(after)
            elif row["operation"] == "write-plugin-touch-automation":
                target = row["target"]
                lane = (target["track_id"], target["parameter"])
                written_plugin_lanes[lane] = _curves(after)[lane]
        except MissingObservation as exc:
            outcome, reason = "unknown", str(exc)
        except ContraryObservation as exc:
            outcome, reason = "fail", str(exc)
        else:
            outcome, reason = "pass", "observed assertions met"
        checks[key] = {"outcome": outcome, "reason": reason}
    outcomes = [check["outcome"] for check in checks.values()]
    outcome = "fail" if "fail" in outcomes else "unknown" if "unknown" in outcomes else "pass"
    return {
        "schema": REPORT_SCHEMA,
        "plan_id": plan["plan_id"],
        "project": project,
        "run_id": run_id,
        "outcome": outcome,
        "checks": checks,
        "counts": {value: outcomes.count(value) for value in ("pass", "fail", "unknown")},
        "live_performed_by_this_runner": False,
    }


def _read_json(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise ValueError(f"{path.name}: JSON input exceeds {MAX_JSON} bytes")
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    planner = sub.add_parser("plan")
    planner.add_argument("--project", required=True)
    planner.add_argument("--scope", choices=("core", "broad"), default="broad")
    planner.add_argument("--output", type=Path)
    evaluator = sub.add_parser("evaluate")
    evaluator.add_argument("--plan", required=True, type=Path)
    evaluator.add_argument("--evidence", required=True, type=Path)
    evaluator.add_argument("--output", type=Path)
    args = p.parse_args(argv)
    try:
        if args.command == "plan":
            result, exit_code = build_plan(args.project, scope=args.scope), 0
        else:
            result = evaluate(_read_json(args.plan), _read_json(args.evidence))
            exit_code = {"pass": 0, "fail": 1, "unknown": 2}[result["outcome"]]
        serialized = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.output is None:
            sys.stdout.write(serialized)
        else:
            if args.output.suffix.casefold() != ".json":
                raise ValueError("--output must be a new .json file")
            with args.output.open("x", encoding="utf-8") as file:
                file.write(serialized)
    except (OSError, ValueError) as exc:
        print(f"accept_logic_independent: {exc}", file=sys.stderr)
        return 3
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
