import hashlib
import io
import json
import runpy
import subprocess
import sys
import tarfile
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
            path = (
                value if isinstance(value, Path) else write(history / f"input-{kind}.json", value)
            )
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
    assert (user["version"], chatgpt["version"]) == (2, 2)
    assert user["checks"]["terminal_control"] == {
        "status": "pass",
        "observation": "interactive_tool",
    }
    assert user["checks"]["visible_terminal_workflow"]["status"] == "not_run"
    assert user["checks"]["operation_catalog_resolves"]["status"] == "fail"
    assert chatgpt["checks"]["host_ack"]["status"] == "not_run"
    assert chatgpt["checks"]["message_history"]["status"] == "not_run"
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


@pytest.fixture
def pilot(evidence):
    # Synthetic proof of the parser contract. No test creates or addresses a native window.
    evidence["context"]["environment"]["scope"] = "isolated"
    evidence["user-summary"] = evidence["chatgpt-summary"] = None
    run_id, tty, pane = "d" * 32, "/dev/ttys148", "terminal:1402:ttys148"
    evidence["visible-terminal-evidence"] = {
        "schema": "kirabridge.visible-terminal-pilot.v1",
        "source_commit": "a" * 40,
        "scope": "isolated",
        "os": "darwin",
        "architecture": "x86_64",
        "version": "0.8.0rc1",
        "status": "complete",
        "run_id": run_id,
        "open_calls": 1,
        "before": {"logical_windows": [[101, ["/dev/ttys140"]]], "onscreen_cg_ids": [104]},
        "native_open_return": {
            "opened": True,
            "window_id": 1402,
            "tty": tty,
            "app_pid": 881,
            "creation_bound": True,
        },
        "window": {
            "pane_id": pane,
            "tty": tty,
            "window_id": 1402,
            "cg_window_id": 202,
            "tab_count": 1,
            "separate": True,
            "shell_pid": 2204,
            "owner_pid": 881,
            "owner_start": "1700000000.000001",
        },
        "exit": {
            "pane_id": pane,
            "tty": tty,
            "expected_pid": 2204,
            "exit_code": 0,
            "state": "completed",
            "success": True,
            "task_id": "visible-pilot-" + run_id,
            "operation": "terminal.visible",
            "target_route": "new_controlled_visible_shell",
            "execution_route": "visible_terminal",
        },
        "readback": {
            "window_id": 1402,
            "cg_window_id": 202,
            "owner_pid": 881,
            "owner_start": "1700000000.000001",
            "tty": tty,
            "command_tty": tty,
            "frontmost": True,
            "on_screen": True,
            "marker": "KB_VISIBLE_PILOT_" + run_id,
            "marker_lines": 1,
            "screen_sha256": "b" * 64,
        },
        "cleanup": {
            "request": {"close_sent": True, "window_id": 1402, "tty": tty},
            "tested_shell_pid": 2204,
            "shell_pid_absent": True,
            "after": {"logical_windows": [[101, ["/dev/ttys140"]]], "onscreen_cg_ids": [104]},
        },
    }
    return evidence


def test_native_pilot_import_fills_only_its_versioned_check(tmp_path, pilot):
    report = run(tmp_path, "native", pilot)
    user = report["perspectives"]["user"]
    assert user["version"] == 2 and user["source"] is None
    assert user["checks"]["visible_terminal_workflow"] == {
        "observation": "visible_user_e2e",
        "status": "pass",
    }
    assert all(
        row["status"] == "not_run"
        for name, row in user["checks"].items()
        if name != "visible_terminal_workflow"
    )
    assert all(
        row["status"] == "not_run" for row in report["perspectives"]["chatgpt"]["checks"].values()
    )
    assert user["metrics"]["observed_checks"] == 1 and user["metrics"]["duration_ms"] is None
    assert len(user["visible_terminal_evidence"]["sha256"]) == 64
    assert user["visible_terminal_evidence"]["release_binding"] == {
        "source_commit": "a" * 40,
        "artifact_sha256": None,
    }
    assert "/dev/ttys148" not in json.dumps(report)


@pytest.mark.parametrize(
    "path,value",
    [
        (("native_open_return", "creation_bound"), False),
        (("open_calls",), 2),
        (("status",), "incomplete"),
        (("before", "onscreen_cg_ids"), [202]),
        (("exit", "exit_code"), False),
        (("readback", "command_tty"), "/dev/ttys149"),
        (("readback", "marker_lines"), 0),
        (("readback", "on_screen"), False),
        (("cleanup", "shell_pid_absent"), False),
        (("cleanup", "after", "logical_windows"), [[1550, ["/dev/ttys148"]]]),
        (("cleanup", "after", "onscreen_cg_ids"), [202]),
    ],
)
def test_incomplete_or_conflicting_proof_is_not_a_pass(tmp_path, pilot, path, value):
    raw = pilot["visible-terminal-evidence"]
    for key in path[:-1]:
        raw = raw[key]
    raw[path[-1]] = value
    report = run(tmp_path, "incomplete", pilot)
    user = report["perspectives"]["user"]
    assert user["checks"]["visible_terminal_workflow"]["status"] == "unknown"
    assert user["metrics"]["observed_checks"] == 0


def test_pilot_context_requires_exact_installed_source_and_isolated_scope(tmp_path, pilot):
    pilot["visible-terminal-evidence"]["source_commit"] = "b" * 40
    result = run(tmp_path, "wrong-source", pilot, succeed=False)
    assert "does not match the isolated release context" in result.stderr
    pilot["visible-terminal-evidence"]["source_commit"] = "a" * 40
    pilot["context"]["environment"]["scope"] = "fixture"
    result = run(tmp_path, "wrong-scope", pilot, succeed=False)
    assert "does not match the isolated release context" in result.stderr


def test_pilot_keeps_original_failure_codes_without_copying_raw_evidence():
    report_failure = runpy.run_path(str(RUNNER.with_name("accept_visible_terminal.py")))[
        "pilot_task_failure"
    ]
    task = {
        "state": "unknown",
        "error": {"code": "session_open_unknown"},
        "evidence": {
            "automatic_retry": False,
            "terminal_input_attempted": False,
            "provider_error": {
                "cause_code": "KeyError",
                "cause_message": "'controlled_shell'",
                "command_submission": "not_requested",
                "creation_receipt": {"raw": "private"},
            },
        },
    }
    assert report_failure(task) == {
        "code": "session_open_unknown",
        "cause_code": "KeyError",
        "cause_field": "controlled_shell",
        "command_submission": "not_requested",
        "terminal_input_attempted": False,
        "automatic_retry": False,
    }
    provider = task["evidence"]["provider_error"]
    provider["window_observation"] = {
        "phase": "before_menu",
        "reason": "scripting_window_changed",
        "raw": "private",
    }
    assert report_failure(task)["detach_focus"] == {
        "phase": "before_menu",
        "reason": "scripting_window_changed",
    }
    provider["window_observation"]["reason"] = "unrecognized window title"
    assert "detach_focus" not in report_failure(task)
    assert report_failure({"evidence": {"automatic_retry": False}}) == {}


def release_bundle(root, *, platform="Linux-x86_64", version="0.8.0rc83", commit="a" * 40):
    root.mkdir()
    linux = platform.startswith("Linux-")
    basename = f"KiraBridge-{version}-{platform}" if linux else "KiraBridge-macos"
    package_root = basename if linux else "KiraBridge"
    archive = root / (basename + ".tar.gz")
    manifest = json.dumps(
        {
            "commit": commit,
            "source_commit": commit,
            "version": version,
            **({"platform": platform} if linux else {"platforms": [platform]}),
        }
    ).encode()
    with tarfile.open(archive, "w:gz") as tar:
        member = tarfile.TarInfo(package_root + "/release.json")
        member.size = len(manifest)
        tar.addfile(member, io.BytesIO(manifest))
    context = {
        "environment": {
            "target": "candidate",
            "scope": "isolated",
            "os": "linux" if linux else "darwin",
            "architecture": platform.split("-")[-1],
        },
        "release": {
            "source_commit": commit,
            "artifact_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        },
    }
    return {"release-artifact": archive, "context": context}


def native_linux_evidence(release_input, *, failed=False):
    archive = release_input["release-artifact"]
    release = release_input["context"]["release"]
    health = {
        "source_commit": release["source_commit"],
        "version": archive.name.split("-")[1],
        "verified_package_source_files": True,
        "missing_bearer": 401,
        "wrong_bearer": 401,
    }
    steps = {
        "fresh-package-install": {},
        "authenticated-mcp-health-and-401": health,
        "native-systemd-restart": health,
        "fresh-install-rollback": {},
        "previous-runtime-baseline": {},
        "update-rc40-to-rc41": {"health": health},
        "rollback-with-post-update-data": {},
        "reapply-update": {"health": health},
        "cleanup": {},
    }
    return {
        "schema": "kirabridge.native-linux-acceptance.v1",
        "identity": {"machine": "x86_64", "root": "do-not-copy-to-report"},
        "artifacts": {
            archive.name: {
                "sha256": release["artifact_sha256"],
                "source_commit": health["source_commit"],
                "version": health["version"],
            },
        },
        "steps": [
            {
                "name": name,
                "result": "failed" if failed and name == "cleanup" else "passed",
                "detail": detail,
            }
            for name, detail in steps.items()
        ],
        "result": "failed" if failed else "passed",
        "rollback_preserves_disabled_unit": True,
        "cleanup": {"unit_absent": True, "port_unbound": not failed},
    }


def test_release_acceptance_matches_archive_runtime_outcome_and_comparison(tmp_path):
    first = release_bundle(tmp_path / "package-one")
    proof = first["release-evidence"] = native_linux_evidence(first)
    report = run(tmp_path, "first", first)
    assert report["release"]["version"] == "0.8.0rc83"
    assert report["package"] == {
        "platform": "Linux-x86_64",
        "sha256": first["context"]["release"]["artifact_sha256"],
    }
    assert report["release_acceptance"] == {
        "status": "pass",
        "format": proof["schema"],
        "evidence_sha256": hashlib.sha256(
            (tmp_path / "input-release-evidence.json").read_bytes()
        ).hexdigest(),
        "reason": None,
    }
    assert all(row["metrics"]["observed_checks"] == 0 for row in report["perspectives"].values())

    second = release_bundle(tmp_path / "package-two", version="0.8.0rc84", commit="b" * 40)
    second["release-evidence"] = native_linux_evidence(second, failed=True)
    report = run(tmp_path, "second", second, previous="first")
    assert report["release_acceptance"]["status"] == "fail"
    assert report["comparison"]["release_relation"] == "different_release"
    assert report["comparison"]["release_acceptance"] == {
        "status": "regression",
        "before": "pass",
        "after": "fail",
    }


def test_native_release_lists_predecessor_but_needs_matching_runtime_proof(tmp_path):
    candidate = release_bundle(tmp_path / "candidate")
    predecessor = release_bundle(tmp_path / "predecessor", version="0.8.0rc82", commit="b" * 40)
    proof = native_linux_evidence(candidate)
    proof["artifacts"].update(native_linux_evidence(predecessor)["artifacts"])
    predecessor["release-evidence"] = proof
    report = run(tmp_path, "report", predecessor)
    assert report["release_acceptance"]["status"] == "unknown"
    assert report["release_acceptance"]["reason"] == "candidate_runtime_unconfirmed"


def test_main_archive_does_not_promote_unbound_launchd_or_perspective_evidence(tmp_path, evidence):
    package = release_bundle(tmp_path / "main-package", platform="Darwin-x86_64")
    report = run(tmp_path, "main", package)
    assert report["release_acceptance"]["status"] == "missing"
    native = {
        "scope": "isolated real launchd label, config, port, runtime and data; no production paths",
        "version": "0.8.0rc83",
        "architecture": "x86_64",
        "checks": [
            "built package upgrades 0.8.0rc82; authenticated version/status/start",
            "config/credentials hashes, database row and user file preserved",
            "real rollback restarts previous 0.8.0rc82 wheel and preserves secrets",
        ],
        "passed": True,
        "service_cleanup_absence_verified": True,
        "previous_commit": "a" * 40,
        "previous_wheel_sha256": package["context"]["release"]["artifact_sha256"],
    }
    evidence["user-summary"]["checks"]["visible_terminal_workflow"] = {"ok": True}
    evidence["chatgpt-summary"]["checks"]["host_ack"] = {"ok": True}
    report = run(
        tmp_path,
        "launchd-output",
        {**evidence, **package, "release-evidence": native},
        previous="main",
    )
    assert report["release_acceptance"]["status"] == "unknown"
    assert report["release_acceptance"]["reason"] == "release_identity_unconfirmed"
    assert report["comparison"]["release_acceptance"]["status"] == "coverage_change"
    assert (
        report["perspectives"]["user"]["checks"]["visible_terminal_workflow"]["status"] == "not_run"
    )
    assert report["perspectives"]["chatgpt"]["checks"]["host_ack"]["status"] == "not_run"

    release = package["context"]["release"]
    native.update(
        source_commit=release["source_commit"],
        archive_sha256=release["artifact_sha256"],
    )
    report = run(tmp_path, "pinned-launchd", {**package, "release-evidence": native})
    assert report["release_acceptance"]["status"] == "pass"


def test_smoke_is_a_separate_scope_and_incomplete_proof_stays_unknown(tmp_path):
    package = release_bundle(tmp_path / "package")
    smoke = {
        "platform": "Linux-x86_64",
        "version": "0.8.0rc83",
        "source_commit": package["context"]["release"]["source_commit"],
        "archive_sha256": package["context"]["release"]["artifact_sha256"],
        "packaged_start_command": "passed isolated bundled installer preparation",
        "installed_authenticated_dispatcher": True,
        "concrete_preflight_and_loaded_source_match": True,
        "corrupt_package_rejected_before_install": True,
        "config_and_credentials_preserved": True,
        "ci_container": {
            "userspace": "Ubuntu 24.04",
            "architecture": "x86_64",
            "nonroot": True,
        },
    }
    report = run(tmp_path, "smoke", {**package, "release-evidence": smoke})
    assert report["release_acceptance"]["format"] == "kirabridge.package-smoke.container"
    assert report["release_acceptance"]["status"] == "pass"
    smoke.pop("concrete_preflight_and_loaded_source_match")
    report = run(tmp_path, "smoke-incomplete", {**package, "release-evidence": smoke})
    assert report["release_acceptance"]["status"] == "unknown"
    assert report["comparison"]["release_acceptance"]["status"] == "coverage_change"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("artifact_sha256", "f" * 64, "expected SHA-256"),
        ("source_commit", "f" * 40, "bundled release identity"),
        ("version", "0.8.0rc90", "bundled release identity"),
    ],
)
def test_release_archive_must_match_independent_identity(tmp_path, field, value, reason):
    package = release_bundle(tmp_path / "package")
    package["context"]["release"][field] = value
    result = run(tmp_path, "rejected", package, succeed=False)
    assert reason.lower() in result.stderr.lower()


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("unchanged", [True, False])
def test_history_readback_never_credits_a_delivery_or_ack(tmp_path, evidence, unchanged, legacy):
    check = evidence["chatgpt-summary"]["checks"]["mailbox_round_trip"]
    check.update(
        history_verified=True,
        history_unchanged=unchanged,
        delivered_to_recipient=False,
        acknowledged=False,
        isolation_clean=True,
    )
    rows = evidence["chatgpt-summary"]["checks"]
    if not legacy:
        rows["message_history"] = rows.pop("mailbox_round_trip")
    report = run(tmp_path, "history", evidence)
    checks = report["perspectives"]["chatgpt"]["checks"]
    assert checks["message_history"]["status"] == ("pass" if unchanged else "fail")
    assert checks["mailbox_round_trip"]["status"] == "not_run"
    assert checks["host_addressed_delivery"]["status"] == "not_run"
    assert checks["mailbox_isolation"]["status"] == "pass"
    assert checks["host_ack"]["status"] == "not_run"


@pytest.mark.parametrize(
    "delivery,ack,status",
    [(False, False, "fail"), (True, False, "fail"), (False, True, "fail"), (True, None, "unknown")],
)
def test_round_trip_requires_both_proofs(tmp_path, evidence, delivery, ack, status):
    check = evidence["chatgpt-summary"]["checks"]["mailbox_round_trip"]
    check.update(delivered_to_recipient=delivery, acknowledged=ack)
    checks = run(tmp_path, "delivery", evidence)["perspectives"]["chatgpt"]["checks"]
    assert checks["mailbox_round_trip"]["status"] == status
    assert checks["message_history"]["status"] == "not_run"
    assert checks["host_ack"]["status"] == "not_run"
