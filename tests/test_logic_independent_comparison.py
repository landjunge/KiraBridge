import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "compare_logic_independent_reports",
    Path(__file__).parents[1] / "scripts/compare_logic_independent_reports.py",
)
assert _SPEC is not None and _SPEC.loader is not None
_runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_runner)
SCHEMA = _runner.SCHEMA
compare = _runner.compare


def report(run_id, **checks):
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "project": f"/scratch/{run_id}.logicx",
        "checks": {key: {"outcome": value} for key, value in checks.items()},
    }


def test_difference_is_not_a_causal_diagnosis_or_silent_agreement():
    result = compare(
        report("a", fader="pass", plugin="unknown", master="fail", only_a="pass"),
        report("b", fader="fail", plugin="unknown", master="fail"),
    )
    assert not result["same_project_path"]
    assert result["counts"] == {
        "agree": 1,
        "disagree": 1,
        "not_comparable": 1,
        "not_in_both_runs": 1,
    }


def test_run_cannot_be_compared_with_itself():
    with pytest.raises(ValueError, match="same run"):
        compare(report("a", master="pass"), report("a", master="pass"))
