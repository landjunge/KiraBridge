"""Check the large fixture against independent coverage and wrong-channel oracles."""

from __future__ import annotations

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "accept_logic_independent", Path(__file__).parents[1] / "scripts/accept_logic_independent.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_runner)
EVIDENCE_SCHEMA = _runner.EVIDENCE_SCHEMA
build_plan = _runner.build_plan
evaluate = _runner.evaluate

PROJECT = "/isolated/test-copy.logicx"


def test_full_fixture_expands_to_four_banks_and_all_planned_insert_targets():
    plan = build_plan(PROJECT)
    checks = plan["checks"]
    assert plan["scope"] == "broad"
    assert len({c["id"] for c in checks}) == len(checks)
    faders = [c for c in checks if c["id"].startswith("fader-")]
    assert len(faders) == 32
    assert {c["bank_start"] for c in faders} == {1, 9, 17, 25}
    fixtures = json.loads(
        (Path(__file__).parents[1] / "scripts/fixtures/logic_independent_matrix.json").read_text()
    )["plugin_instances"]
    expected = {
        (f"track-{int(p['track'][1:])}", p["slot"], p["plugin"], control)
        for p in fixtures
        for control in p["targets"]
    }
    rows = [c for c in checks if c["operation"] == "set-plugin-parameter"]
    actual = {
        (
            c["target"]["track_id"],
            c["target"]["slot"],
            c["target"]["name"],
            c["target"]["parameter"],
        )
        for c in rows
    }
    assert expected <= actual
    assert sum(c["operation"] == "write-plugin-touch-automation" for c in checks) >= 7
    assert any("group" in c["operation"] for c in checks)
    bank_moves = [(c["from"], c["bank_start"]) for c in checks if c["operation"] == "select-bank"]
    assert all(pair in bank_moves for pair in [(1, 9), (9, 17), (17, 25)])
    assert any(target < source for source, target in bank_moves)


def test_wrong_fourth_bank_is_failure_not_fader_feedback_success():
    plan = build_plan(PROJECT)
    ids = plan["track_ids"]
    spec = next(c for c in plan["checks"] if c["id"] == "fader-31")
    first = {
        "project": PROJECT,
        "run_id": "test",
        "complete": True,
        "sequence": 1,
        "tracks": [{"id": t, "fader": 0.5} for t in ids],
        "master": 0.5,
        "bank_start": 17,
        "recording": False,
        "playing": False,
        "dialog_open": False,
        "isolated": True,
        "automation_mode": "read",
    }
    after = deepcopy(first)
    after["sequence"] = 2
    after["tracks"][-1]["fader"] = spec["value"]
    out = evaluate(
        plan,
        {
            "schema": EVIDENCE_SCHEMA,
            "plan_id": plan["plan_id"],
            "project": PROJECT,
            "run_id": "test",
            "observations": [
                {
                    "id": spec["id"],
                    "before": first,
                    "after": after,
                    "action": {"operation": spec["operation"], "status": "ok"},
                }
            ],
        },
    )
    assert out["checks"][spec["id"]]["outcome"] == "fail"
    assert "bank" in out["checks"][spec["id"]]["reason"]


def test_select_is_not_a_pass_when_it_adds_a_channel_to_a_group():
    plan = build_plan(PROJECT)
    spec = next(c for c in plan["checks"] if c.get("physical_strip") == 3)
    assert {c.get("physical_strip") for c in plan["checks"] if c.get("physical_strip")} == {2, 3, 5}
    first = {
        "project": PROJECT,
        "run_id": "test",
        "complete": True,
        "sequence": 1,
        "tracks": [{"id": t, "fader": 0.5} for t in plan["track_ids"]],
        "master": 0.5,
        "bank_start": 9,
        "selected_track": "track-9",
        "groups": {"group-a": ["track-10", "track-11"]},
        "recording": False,
        "playing": False,
        "dialog_open": False,
        "isolated": True,
        "automation_mode": "read",
    }
    after = deepcopy(first)
    after.update(sequence=2, selected_track=spec["target"])
    after["groups"]["group-a"].append("track-3")
    result = evaluate(
        plan,
        {
            "schema": EVIDENCE_SCHEMA,
            "plan_id": plan["plan_id"],
            "project": PROJECT,
            "run_id": "test",
            "observations": [
                {
                    "id": spec["id"],
                    "before": first,
                    "after": after,
                    "action": {"operation": spec["operation"], "status": "ok"},
                }
            ],
        },
    )
    row = result["checks"][spec["id"]]
    assert row["outcome"] == "fail"
    assert row["reason"] == "Select changed group membership"
