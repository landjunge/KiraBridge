import json
import subprocess
import sys
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[1] / "scripts/run_e2e_perspectives.py"


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


@pytest.fixture
def evidence(tmp_path):
    # Summary shapes emitted by the existing scripts. All identifiers and values are synthetic.
    context = {
        "environment": {
            "target": "intel-mac",
            "os": "macOS",
            "architecture": "AMD64",
            "scope": "fixture",
        },
        "release": {"version": "0.8.0rc1", "source_commit": "A" * 40},
        "versions": {"python": "3.11.14"},
        "session_secret": "do-not-copy-to-report",
    }
    user = {
        "scope": "INSTALLED PRODUCTION BRIDGE; principal=local; read-only only",
        "checks": {
            "discoverability": {
                "ok": True,
                "tool_count": 37,
                "capabilities_checked": 3,
                "missing_tool_route": [],
                "thin_description": [],
            },
            "bridge_health": {"ok": True},
            "operation:system.info": {"ok": True},
            "operation_catalog_resolves": {"ok": False, "resolved": []},
        },
        "duration_seconds": 2.35,
        "all_ok": True,
    }
    chatgpt = {
        "scope": "INSTALLED PRODUCTION BRIDGE; principal=chatgpt sending, local receiving",
        "checks": {
            "connection_check": {"ok": True},
            "mailbox_round_trip": {
                "ok": True,
                "message_id": "do-not-copy-to-report",
                "delivered_to_recipient": True,
                "acknowledged": True,
                "isolation_clean": None,
            },
            "recipient_not_rewritten": {"ok": True, "recorded_recipient": "codex"},
        },
        "duration_seconds": 1.21,
        "all_ok": True,
    }
    return {
        "context": context,
        "user-summary": user,
        "chatgpt-summary": chatgpt,
    }


def run(history, name, evidence, *, previous=None, succeed=True):
    output = history / name
    argv = [sys.executable, "-I", str(RUNNER), "--output", str(output)]
    for kind, value in evidence.items():
        if value is not None:
            path = write(history / f"input-{kind}.json", value)
            argv.extend((f"--{kind}", str(path)))
    if previous is not None:
        argv.extend(("--previous", str(history / previous / "report.json")))
    result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    if not succeed:
        assert result.returncode == 2
        return result
    assert result.returncode == 0, result.stderr
    report = (output / "report.json").read_text()
    assert "do-not-copy-to-report" not in report
    assert str(history) not in report
    return json.loads(report)


def test_legacy_summaries_keep_their_real_evidence_scope(tmp_path, evidence):
    user = evidence["user-summary"]["checks"]
    user["terminal_control"] = {
        "ok": True,
        "state": "completed",
        "exit_code": 0,
        "output_matched": True,
    }
    user["visible_terminal_workflow"] = {"ok": True}
    evidence["chatgpt-summary"]["checks"]["host_ack"] = {"ok": True}
    report = run(tmp_path, "first", evidence)
    assert report["release"] == {
        "version": "0.8.0rc1",
        "source_commit": "a" * 40,
        "artifact_sha256": None,
    }
    assert report["environment"]["architecture"] == "x86_64"
    assert report["environment"]["os"] == "darwin"
    user, chatgpt = (report["perspectives"][key] for key in ("user", "chatgpt"))
    assert (user["version"], chatgpt["version"]) == (1, 1)
    assert user["checks"]["terminal_control"] == {
        "status": "pass",
        "observation": "interactive_tool",
    }
    assert user["checks"]["visible_terminal_workflow"]["status"] == "not_run"
    assert user["checks"]["operation_catalog_resolves"]["status"] == "fail"
    assert chatgpt["checks"]["host_ack"]["status"] == "not_run"
    assert chatgpt["checks"]["mailbox_round_trip"]["status"] == "pass"
    assert chatgpt["checks"]["mailbox_isolation"]["status"] == "skipped"
    assert user["metrics"]["duration_ms"] == 2350
    assert user["metrics"]["observed_checks"] == 5
    assert all(user["metrics"][key] is None for key in ("tool_calls", "steps", "limits"))
    assert len(chatgpt["source"]["sha256"]) == 64
    assert report["comparison"] == {"status": "no_baseline"}


def test_compare_matching_observations_then_report_missing_coverage(tmp_path, evidence):
    first = run(tmp_path, "first", evidence)
    user = evidence["user-summary"]
    user["checks"]["bridge_health"]["ok"] = False
    user["checks"]["operation_catalog_resolves"]["ok"] = True
    user["duration_seconds"] += 0.13
    evidence["context"]["release"]["version"] = "0.8.0rc2"
    evidence["context"]["release"]["source_commit"] = "b" * 40
    second = run(tmp_path, "second", evidence)
    comparison = second["comparison"]
    assert comparison["previous_run_id"] == first["run_id"]
    assert comparison["release_relation"] == "different_release"
    user_comparison = comparison["perspectives"]["user"]
    assert user_comparison["regressions"] == ["bridge_health"]
    assert user_comparison["recoveries"] == ["operation_catalog_resolves"]
    assert user_comparison["metric_deltas"]["duration_ms"] == 130
    assert user_comparison["metric_deltas"]["tool_calls"] is None

    user["checks"]["terminal_control"] = {"ok": False, "state": "unknown"}
    user["checks"].pop("bridge_health")
    evidence["chatgpt-summary"] = None
    third = run(tmp_path, "third", evidence)
    comparison = third["comparison"]
    assert comparison["previous_run_id"] == second["run_id"]
    assert comparison["release_relation"] == "within_release"
    user_comparison = comparison["perspectives"]["user"]
    assert user_comparison["regressions"] == []
    assert {row["after"]["status"] for row in user_comparison["coverage_changes"]} == {
        "not_run",
        "unknown",
    }
    assert user_comparison["metric_deltas"]["duration_ms"] is None
    assert third["perspectives"]["chatgpt"]["source"] is None
    assert comparison["perspectives"]["chatgpt"]["regressions"] == []
    assert comparison["perspectives"]["chatgpt"]["coverage_changes"]


def test_wrong_scope_cannot_be_a_baseline_and_malformed_neighbors_are_ignored(tmp_path, evidence):
    run(tmp_path, "fixture", evidence)
    rejected_neighbor = tmp_path / "bad-neighbor"
    rejected_neighbor.mkdir()
    (rejected_neighbor / "report.json").write_text("{incomplete", encoding="utf-8")
    evidence["context"]["environment"]["scope"] = "isolated"
    isolated = run(tmp_path, "isolated", evidence)
    assert isolated["comparison"] == {"status": "no_baseline"}
    report = run(tmp_path, "explicit", evidence, previous="fixture")
    assert report["comparison"]["status"] == "incomparable"


def test_swapping_perspective_sources_or_reusing_output_fails(tmp_path, evidence):
    report = run(tmp_path, "first", evidence)
    result = run(tmp_path, "first", evidence, succeed=False)
    assert "File exists" in result.stderr
    assert json.loads((tmp_path / "first/report.json").read_text())["run_id"] == report["run_id"]
    evidence["user-summary"], evidence["chatgpt-summary"] = (
        evidence["chatgpt-summary"],
        evidence["user-summary"],
    )
    result = run(tmp_path, "swapped", evidence, succeed=False)
    assert "No distinguishing checks in user summary" in result.stderr
    assert not (tmp_path / "swapped").exists()
