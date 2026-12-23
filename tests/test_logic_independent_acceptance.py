"""Offline regression evidence for the independent Logic acceptance evaluator."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "accept_logic_independent.py"
SPEC = importlib.util.spec_from_file_location("accept_logic_independent", RUNNER)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


@pytest.fixture
def acceptance(tmp_path):
    project = str(tmp_path / "Kira-Live-Acceptance-Test.logicx")
    plan = runner.build_plan(project, scope="core")
    identity = {"project": project, "run_id": "test-run-1"}
    rows = []
    tracks = [
        {"id": f"track-{i + 1}", "fader": 0.5, "mute": False, "solo": False} for i in range(8)
    ]
    baseline = {
        **identity,
        "complete": True,
        "tracks": tracks,
        "master": 0.5,
        "isolated": True,
        "protected_project_unchanged": True,
        "playing": False,
        "recording": False,
    }
    curves = [
        {"track_id": "track-1", "parameter": "volume", "points": [[4, 0.2], [5, 0.7]]},
        {"track_id": "track-2", "parameter": "volume", "points": [[12, 0.6], [13, 0.3]]},
    ]
    for pos, check in enumerate(plan["checks"]):
        name = check["id"]
        before = {**deepcopy(baseline), "sequence": 2 * pos + 1}
        after = {**deepcopy(baseline), "sequence": 2 * pos + 2}
        action = {"operation": check["operation"], "status": "ok"}
        if name == "transport":
            action["events"] = ["play", "stop"]
            after["played"] = True
        if name.startswith("fader-"):
            i = int(name.split("-")[-1])
            after["tracks"][i]["fader"] = 0.25 if i % 2 == 0 else 0.75
        if name in {"mute", "solo"}:
            after["tracks"][2][name] = True
        if name == "plugin-parameter":
            before["plugin"] = {
                "track_id": "track-3",
                "slot": 1,
                "name": "Tape Delay",
                "parameter": "Feedback",
                "value": 0.2,
            }
            after["plugin"] = {**before["plugin"], "value": 0.4}
        if name == "touch-write":
            before["automation"] = []
            after["automation"] = deepcopy(curves)
        if name == "save-reopen":
            before["automation"] = deepcopy(curves)
            after["automation"] = deepcopy(curves)
            after["reopen_confirmed"] = True
        rows.append({"id": name, "before": before, "action": action, "after": after})
    return plan, {
        "schema": "kirabridge.logic.independent.evidence.v1",
        "plan_id": plan["plan_id"],
        **identity,
        "observations": rows,
    }


def _row(evidence, name):
    return next(row for row in evidence["observations"] if row["id"] == name)


def test_complete_synthetic_observations_can_pass(acceptance):
    plan, evidence = acceptance
    result = runner.evaluate(plan, evidence)
    assert result["outcome"] == "pass", result


def test_acknowledgement_without_observation_cannot_pass(acceptance):
    plan, evidence = acceptance
    _row(evidence, "fader-0").pop("after")
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


@pytest.mark.parametrize("side_effect", ["second_fader", "master"])
def test_correct_fader_echo_does_not_hide_unrelated_changes(acceptance, side_effect):
    plan, evidence = acceptance
    after = _row(evidence, "fader-0")["after"]
    if side_effect == "master":
        after["master"] = 0.1
    else:
        after["tracks"][1]["fader"] = 0.1
    assert runner.evaluate(plan, evidence)["outcome"] == "fail"


@pytest.mark.parametrize("field", ["run_id", "sequence"])
def test_stale_snapshot_cannot_validate_a_fresh_action(acceptance, field):
    plan, evidence = acceptance
    row = _row(evidence, "fader-0")
    row["after"][field] = "earlier-run" if field == "run_id" else row["before"][field]
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


@pytest.mark.parametrize(
    "identity,wrong",
    [("slot", 2), ("parameter", "Dry"), ("track_id", "track-4"), ("name", "Stereo Delay")],
)
def test_same_value_read_from_wrong_parameter_identity_is_not_success(acceptance, identity, wrong):
    plan, evidence = acceptance
    _row(evidence, "plugin-parameter")["after"]["plugin"][identity] = wrong
    assert runner.evaluate(plan, evidence)["outcome"] == "fail"


def test_reopen_that_loses_second_editable_curve_is_not_success(acceptance):
    plan, evidence = acceptance
    _row(evidence, "save-reopen")["after"]["automation"].pop()
    assert runner.evaluate(plan, evidence)["outcome"] == "fail"


def test_transport_loss_is_not_success_with_later_fader_snapshots(acceptance):
    plan, evidence = acceptance
    row = _row(evidence, "transport")
    row["action"]["status"] = "error"
    row["action"]["events"] = ["play"]
    row["after"]["playing"] = True
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


def test_wrong_project_snapshot_cannot_validate_even_the_correct_number(acceptance):
    plan, evidence = acceptance
    _row(evidence, "fader-0")["after"]["project"] += ".other"
    assert runner.evaluate(plan, evidence)["outcome"] == "fail"


def test_action_success_and_matching_stop_state_do_not_prove_play(acceptance):
    plan, evidence = acceptance
    row = _row(evidence, "transport")
    row["action"]["events"] = ["stop"]
    row["after"].pop("played")
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


def test_fader_that_started_at_target_is_not_independent_movement_evidence(acceptance):
    plan, evidence = acceptance
    row = _row(evidence, "fader-0")
    row["before"]["tracks"][0]["fader"] = row["after"]["tracks"][0]["fader"]
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


def test_reopen_must_persist_the_curves_from_this_runs_touch_probe(acceptance):
    plan, evidence = acceptance
    row = _row(evidence, "save-reopen")
    for snapshot in (row["before"], row["after"]):
        snapshot["automation"][0]["points"][0][1] = 0.45
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


def test_cli_empty_evidence_is_unknown_and_never_opens_test_project(acceptance, tmp_path, capsys):
    plan, evidence = acceptance
    evidence["observations"] = []
    plan_path = tmp_path / "plan.json"
    evidence_path = tmp_path / "evidence.json"
    plan_path.write_text(json.dumps(plan))
    evidence_path.write_text(json.dumps(evidence))
    assert (
        runner.main(["evaluate", "--plan", str(plan_path), "--evidence", str(evidence_path)]) == 2
    )
    report = json.loads(capsys.readouterr().out)
    assert report["outcome"] == "unknown"
    assert report["live_performed_by_this_runner"] is False
    assert not Path(plan["project"]).exists()


def test_unsupported_is_not_a_pass_or_a_negative_product_assertion(acceptance):
    plan, evidence = acceptance
    row = _row(evidence, "plugin-parameter")
    row["action"]["status"] = "unsupported"
    result = runner.evaluate(plan, evidence)
    assert result["checks"]["plugin-parameter"]["outcome"] == "unknown"
    assert result["outcome"] == "unknown"


def test_malformed_numeric_evidence_stays_a_structured_nonpass(acceptance):
    plan, evidence = acceptance
    _row(evidence, "fader-0")["after"]["tracks"][0]["fader"] = 10**400
    assert runner.evaluate(plan, evidence)["outcome"] != "pass"


def test_explicit_disconnect_invalidates_later_prepared_observations(acceptance):
    plan, evidence = acceptance
    _row(evidence, "transport")["action"]["status"] = "disconnected"
    result = runner.evaluate(plan, evidence)
    assert result["checks"]["transport"]["outcome"] == "unknown"
    assert result["checks"]["fader-0"]["outcome"] == "unknown"
    assert "disconnect" in result["checks"]["fader-0"]["reason"]
    assert result["outcome"] == "unknown"


def test_broad_transport_requires_playhead_motion_not_action_ack(acceptance):
    core_plan, evidence = acceptance
    plan = runner.build_plan(core_plan["project"])
    evidence["plan_id"] = plan["plan_id"]
    row = _row(evidence, "transport")
    evidence["observations"] = [row]
    row["before"]["beat"] = 1.0
    row["after"].update(played_beat=1.0, beat=1.0, stopped_beat_repeat=1.0)
    result = runner.evaluate(plan, evidence)
    assert result["checks"]["transport"]["outcome"] == "fail"
    assert "did not advance" in result["checks"]["transport"]["reason"]


def test_broad_plan_scopes_second_bank_and_distinct_duplicate_plugin_instances(acceptance):
    core_plan, _ = acceptance
    plan = runner.build_plan(core_plan["project"])
    by_id = {row["id"]: row for row in plan["checks"]}
    assert by_id["fader-9"]["track_id"] == "track-10"
    assert by_id["fader-10"]["track_id"] == "track-11"
    assert by_id["fader-9"]["bank_start"] == by_id["fader-10"]["bank_start"] == 9
    assert by_id["master-fader"]["operation"] == "set-master"
    plugin_rows = [row for row in plan["checks"] if row["operation"] == "set-plugin-parameter"]
    eq_tracks = {
        row["target"]["track_id"] for row in plugin_rows if row["target"]["name"] == "Channel EQ"
    }
    assert {"track-2", "track-9"} <= eq_tracks
    assert any(row["operation"] == "write-plugin-touch-automation" for row in plan["checks"])
