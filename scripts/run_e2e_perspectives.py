"""Normalize completed acceptance evidence without invoking a product or release runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import tarfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
OBSERVED = {"pass", "fail"}
STATES = ("pass", "fail", "unknown", "skipped", "not_run")
METRIC_KEYS = ("duration_ms", "tool_calls", "steps", "limits")
ENVIRONMENT_SCOPES = {"fixture", "isolated", "installed"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}\Z")
REPORT = "report.json"
PILOT_SCHEMA = "kirabridge.visible-terminal-pilot.v1"
LINUX_NATIVE_SCHEMA = "kirabridge.native-linux-acceptance.v1"
MAX_RELEASE_MANIFEST = 2 * 1024 * 1024
TTY = re.compile(r"/dev/ttys[0-9]+\Z")

# These IDs are part of the perspective versions. Bump the affected version when changing
# check identity, evidence requirements, or measurements in an incompatible way.
KIRABRIDGE = {
    "user": (
        2,
        {
            "operator_mcp": (
                "discoverability",
                "bridge_health",
                "session_catalog",
                "task_list",
                "policy_inspect",
                "agent_status",
                "agent_inventory",
                "queue_catalog",
                "operation_catalog_resolves",
                "operation:system.info",
                "operation:windows.list",
                "operation:apps.list",
                "operation:process.list",
            ),
            "interactive_tool": ("terminal_control", "clipboard_round_trip"),
            "visible_user_e2e": ("visible_desktop_workflow", "visible_terminal_workflow"),
        },
    ),
    "chatgpt": (
        2,
        {
            "local_chatgpt_principal": (
                "discoverability",
                "connection_check",
                "message_channel_status",
                "team_list",
                "agent_status",
                "message_history",
                "mailbox_round_trip",
                "mailbox_isolation",
                "recipient_not_rewritten",
            ),
            "real_chatgpt_host": (
                "host_tool_discovery",
                "host_addressed_delivery",
                "host_ack",
                "host_delegation",
                "host_completion",
            ),
        },
    ),
}


def read_object(path: Path) -> dict:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def require_identifier(value, field):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"Invalid {field}")
    return value


def context(raw: dict) -> dict:
    environment = raw.get("environment", {})
    release = raw.get("release", {})
    versions = raw.get("versions", {})
    if not all(isinstance(value, dict) for value in (environment, release, versions)):
        raise ValueError("Expected environment, release and versions objects")
    scope = environment.get("scope")
    if not isinstance(scope, str) or scope not in ENVIRONMENT_SCOPES:
        raise ValueError("Environment scope must be fixture, isolated, or installed")
    clean_environment = {
        field: require_identifier(environment.get(field), "environment." + field).lower()
        for field in ("target", "os", "architecture")
    }
    clean_environment["os"] = {"macos": "darwin", "win32": "windows"}.get(
        clean_environment["os"], clean_environment["os"]
    )
    clean_environment["architecture"] = {
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "arm64",
    }.get(clean_environment["architecture"], clean_environment["architecture"])
    clean_environment["scope"] = scope
    os_version = environment.get("os_version")
    clean_environment["os_version"] = (
        require_identifier(os_version, "environment.os_version") if os_version is not None else None
    )
    version = release.get("version")
    clean_release = {
        "version": require_identifier(version, "release.version") if version is not None else None,
        "source_commit": None,
        "artifact_sha256": None,
    }
    for field, pattern in (
        ("source_commit", r"[0-9a-fA-F]{40}"),
        ("artifact_sha256", r"[0-9a-fA-F]{64}"),
    ):
        value = release.get(field)
        if value is not None:
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise ValueError(f"Invalid release.{field}")
            clean_release[field] = value.lower()
    return {
        "environment": clean_environment,
        "release": clean_release,
        "versions": {
            require_identifier(name, "version name"): require_identifier(value, "version value")
            for name, value in sorted(versions.items())
        },
    }


def legacy_state(entry) -> str:
    if isinstance(entry, dict):
        if entry.get("skipped") is True:
            return "skipped"
        if entry.get("state") in ("unknown", "running", "queued") or entry.get("uncertain") is True:
            return "unknown"
        if type(entry.get("ok")) is bool:
            return "pass" if entry["ok"] else "fail"
    return "unknown"


def seconds_to_ms(value):
    if type(value) not in (int, float) or value < 0 or value > 2**53 / 1000:
        return None
    return round(value * 1000) if math.isfinite(value) else None


def round_trip_state(entry):
    if entry is None:
        return "not_run"
    status = legacy_state(entry)
    if status != "pass":
        return status
    delivered = entry.get("delivered_to_recipient")
    acknowledged = entry.get("acknowledged")
    if type(delivered) is not bool or type(acknowledged) is not bool:
        return "unknown"
    return "pass" if delivered and acknowledged else "fail"


def history_state(entry):
    if entry is None:
        return "not_run"
    if not isinstance(entry, dict) or legacy_state(entry) in ("skipped", "unknown"):
        return legacy_state(entry)
    # Isolation is evaluated separately and can make the aggregate ok false.
    verified = (
        entry.get("history_verified") is True
        and entry.get("history_unchanged") is True
        and entry.get("delivered_to_recipient") is False
        and entry.get("acknowledged") is False
    )
    return "pass" if verified else "fail"


def normalize_kirabridge(perspective: str, source: Path | None) -> dict:
    version, groups = KIRABRIDGE[perspective]
    rows, provenance, duration = {}, None, None
    if source is not None:
        data = source.read_bytes()
        raw = json.loads(data)
        if not isinstance(raw, dict) or not isinstance(raw.get("checks"), dict):
            raise ValueError(f"Invalid {perspective} summary")
        rows = raw["checks"]
        recognized = {
            check
            for observation, group in groups.items()
            if observation not in {"visible_user_e2e", "real_chatgpt_host"}
            for check in group
        }
        relevant = rows.keys() & recognized
        if not relevant or relevant <= {"discoverability", "agent_status"}:
            raise ValueError(f"No distinguishing checks in {perspective} summary")
        provenance = {
            "format": f"kirabridge.legacy.{perspective}",
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        duration = seconds_to_ms(raw.get("duration_seconds"))

    checks = {}
    for observation, group in groups.items():
        for check in group:
            # A legacy summary cannot attest to either higher evidence tier even if a future
            # script or an arbitrary input adds one of the reserved names to its result dict.
            status = "not_run"
            if observation not in {"visible_user_e2e", "real_chatgpt_host"} and check in rows:
                status = legacy_state(rows[check])
            checks[check] = {"observation": observation, "status": status}

    if perspective == "chatgpt":
        # Older passive probes used the round-trip key despite dispatch=False.
        trip = rows.get("mailbox_round_trip")
        history = rows.get("message_history")
        if isinstance(trip, dict) and ("history_verified" in trip or "history_unchanged" in trip):
            if "message_history" not in rows:
                history = trip
            trip = None
        checks["mailbox_round_trip"]["status"] = round_trip_state(trip)
        checks["message_history"]["status"] = history_state(history)
        probe = history if isinstance(history, dict) else trip
        if isinstance(probe, dict):
            isolation = probe.get("isolation_clean")
            if isolation is None:
                state = "skipped" if probe.get("ok") is True else "unknown"
            else:
                state = legacy_state({"ok": isolation})
            checks["mailbox_isolation"]["status"] = state

    return {
        "version": version,
        "source": provenance,
        "checks": checks,
        "metrics": {
            "duration_ms": duration,
            "tool_calls": None,
            "steps": None,
            "limits": None,
            **check_counts(checks),
        },
    }


def check_counts(checks):
    counts = {state: sum(check["status"] == state for check in checks.values()) for state in STATES}
    return {
        "planned_checks": len(checks),
        "observed_checks": counts["pass"] + counts["fail"],
        **counts,
    }


def positive_pid(value):
    return type(value) is int and value > 0


def inventory_excludes(inventory, window):
    logical, physical = inventory["logical_windows"], inventory["onscreen_cg_ids"]
    if not isinstance(logical, list) or not isinstance(physical, list):
        return False
    seen = set()
    for window_id, ttys in logical:
        if (
            not positive_pid(window_id)
            or window_id in seen
            or window_id == window["window_id"]
            or not isinstance(ttys, list)
            or any(not isinstance(tty, str) or not TTY.fullmatch(tty) for tty in ttys)
            or window["tty"] in ttys
        ):
            return False
        seen.add(window_id)
    return (
        all(positive_pid(value) for value in physical)
        and len(physical) == len(set(physical))
        and window["cg_window_id"] not in physical
    )


def complete_pilot(raw):
    if (
        raw.get("status") != "complete"
        or raw.get("error") is not None
        or type(raw.get("open_calls")) is not int
        or raw["open_calls"] != 1
    ):
        return False
    try:
        run = raw["run_id"]
        if not re.fullmatch(r"[a-f0-9]{32}", run):
            return False
        window, opened = raw["window"], raw["native_open_return"]
        tty, logical_id, shell_pid = window["tty"], window["window_id"], window["shell_pid"]
        if not (
            TTY.fullmatch(tty)
            and all(
                positive_pid(window[key])
                for key in ("window_id", "cg_window_id", "owner_pid", "shell_pid")
            )
            and shell_pid != window["owner_pid"]
            and re.fullmatch(r"[0-9]+\.[0-9]{6}", window["owner_start"])
            and window["pane_id"] == f"terminal:{logical_id}:{tty.removeprefix('/dev/')}"
            and type(window["tab_count"]) is int
            and window["tab_count"] == 1
            and window["separate"] is True
            and opened
            == {
                "opened": True,
                "creation_bound": True,
                "window_id": logical_id,
                "tty": tty,
                "app_pid": window["owner_pid"],
            }
            and opened["opened"] is True
            and opened["creation_bound"] is True
            and inventory_excludes(raw["before"], window)
        ):
            return False
        result = raw["exit"]
        if not (
            result["state"] == "completed"
            and result["task_id"] == "visible-pilot-" + run
            and result["operation"] == "terminal.visible"
            and result["execution_route"] == "visible_terminal"
            and result["target_route"] == "new_controlled_visible_shell"
            and result["success"] is True
            and type(result["exit_code"]) is int
            and result["exit_code"] == 0
            and (result["pane_id"], result["tty"], result["expected_pid"])
            == (window["pane_id"], tty, shell_pid)
        ):
            return False
        readback, cleanup = raw["readback"], raw["cleanup"]
        return (
            all(
                readback[key] == window[key]
                for key in ("window_id", "cg_window_id", "tty", "owner_pid", "owner_start")
            )
            and readback["command_tty"] == tty
            and readback["frontmost"] is True
            and readback["on_screen"] is True
            and readback["marker"] == "KB_VISIBLE_PILOT_" + run
            and type(readback["marker_lines"]) is int
            and readback["marker_lines"] == 1
            and bool(re.fullmatch(r"[a-f0-9]{64}", readback["screen_sha256"]))
            and cleanup["request"] == {"close_sent": True, "window_id": logical_id, "tty": tty}
            and cleanup["request"]["close_sent"] is True
            and cleanup["tested_shell_pid"] == shell_pid
            and cleanup["shell_pid_absent"] is True
            and inventory_excludes(cleanup["after"], window)
        )
    except (ValueError, TypeError, KeyError):
        return False


def import_visible_terminal(report, path):
    if report["product"] != "kirabridge":
        raise ValueError("Visible Terminal pilot evidence is specific to KiraBridge")
    data = path.read_bytes()
    raw = json.loads(data)
    if not isinstance(raw, dict) or raw.get("schema") != PILOT_SCHEMA:
        raise ValueError("Invalid visible Terminal pilot evidence schema")
    environment, release = report["environment"], report["release"]
    if (
        environment["scope"] != "isolated"
        or environment["os"] != "darwin"
        or any(raw.get(key) != environment[key] for key in ("scope", "os", "architecture"))
        or environment["os_version"] is not None
        and raw.get("os_version") != environment["os_version"]
        or not release["source_commit"]
        or raw.get("source_commit") != release["source_commit"]
        or release["version"] is not None
        and raw.get("version") != release["version"]
    ):
        raise ValueError(
            "Visible Terminal pilot evidence does not match the isolated release context"
        )
    user = report["perspectives"]["user"]
    status = "pass" if complete_pilot(raw) else "unknown"
    user["checks"]["visible_terminal_workflow"]["status"] = status
    user["visible_terminal_evidence"] = {
        "format": PILOT_SCHEMA,
        "sha256": hashlib.sha256(data).hexdigest(),
        "release_binding": {"source_commit": release["source_commit"], "artifact_sha256": None},
    }
    user["metrics"].update(check_counts(user["checks"]))


def verify_release_artifact(report, path):
    """Verify the independently pinned archive and read its bundled release identity."""
    release, environment = report["release"], report["environment"]
    expected = release["artifact_sha256"]
    if not expected or not release["source_commit"]:
        raise ValueError("Release artifact requires expected source_commit and artifact_sha256")
    target = environment["os"], environment["architecture"]
    if target in {("darwin", "x86_64"), ("darwin", "arm64")}:
        platform = "Darwin-" + target[1]
        if path.name != "KiraBridge-macos.tar.gz":
            raise ValueError("Expected the original macOS release archive filename")
        member_name = "KiraBridge/release.json"
    elif target == ("linux", "x86_64") and re.fullmatch(
        r"KiraBridge-[A-Za-z0-9.+_-]+-Linux-x86_64[.]tar[.]gz", path.name
    ):
        platform = "Linux-x86_64"
        member_name = path.name.removesuffix(".tar.gz") + "/release.json"
    else:
        raise ValueError("Unsupported release archive for this target")

    with path.open("rb") as artifact:
        if hashlib.file_digest(artifact, "sha256").hexdigest() != expected:
            raise ValueError("Release archive does not match the expected SHA-256")
        artifact.seek(0)
        with tarfile.open(fileobj=artifact, mode="r:gz") as archive:
            manifests = [member for member in archive if member.name == member_name]
            if (
                len(manifests) != 1
                or not manifests[0].isfile()
                or not 0 < manifests[0].size <= MAX_RELEASE_MANIFEST
            ):
                raise ValueError("Release archive must contain one bounded release.json")
            with archive.extractfile(manifests[0]) as stream:
                manifest = json.load(stream)

    if not isinstance(manifest, dict):
        raise ValueError("Invalid bundled release manifest")
    version = require_identifier(manifest.get("version"), "bundled release version")
    if (
        manifest.get("source_commit") != release["source_commit"]
        or manifest.get("commit", release["source_commit"]) != release["source_commit"]
        or release["version"] not in (None, version)
    ):
        raise ValueError("Bundled release identity does not match the expected release")
    expected_platform = (
        manifest.get("platform") == platform
        and path.name == f"KiraBridge-{version}-{platform}.tar.gz"
        if target[0] == "linux"
        else manifest.get("platforms") == [platform]
    )
    if not expected_platform:
        raise ValueError("Bundled release platform does not match the report target")
    release["version"] = version
    return {"platform": platform, "sha256": expected}


def release_identity_matches(raw, release, digest):
    return (
        digest == release["artifact_sha256"]
        and raw.get("source_commit") == release["source_commit"]
        and raw.get("version") == release["version"]
    )


def native_linux_result(raw, archive_name, report):
    release, environment = report["release"], report["environment"]
    if environment["scope"] != "isolated" or environment["os"] != "linux":
        return "unknown", "environment_mismatch"
    identity, artifacts = raw.get("identity"), raw.get("artifacts")
    if not isinstance(identity, dict) or identity.get("machine") != environment["architecture"]:
        return "unknown", "environment_mismatch"
    archive = artifacts.get(archive_name) if isinstance(artifacts, dict) else None
    if not isinstance(archive, dict) or not release_identity_matches(
        archive, release, archive.get("sha256")
    ):
        return "unknown", "release_identity_unconfirmed"

    steps = raw.get("steps")
    if not isinstance(steps, list) or not all(
        isinstance(step, dict) and isinstance(step.get("name"), str) for step in steps
    ):
        return "unknown", "evidence_incomplete"
    by_name = {step["name"]: step for step in steps}
    if len(by_name) != len(steps):
        return "unknown", "evidence_incomplete"
    passed = {name for name, step in by_name.items() if step.get("result") == "passed"}
    initial = "authenticated-mcp-health-and-401"
    update = "update-rc40-to-rc41"  # The current native harness uses this fixed step ID.

    def verified_runtime(name):
        detail = by_name[name].get("detail") if name in passed else None
        if isinstance(detail, dict) and name != initial:
            detail = detail.get("health")
        return (
            isinstance(detail, dict)
            and detail.get("source_commit") == release["source_commit"]
            and detail.get("version") == release["version"]
            and detail.get("verified_package_source_files") is True
            and detail.get("missing_bearer") == detail.get("wrong_bearer") == 401
        )

    # Both archives are listed. A candidate runtime readback excludes the predecessor.
    if not any(verified_runtime(name) for name in (initial, update, "reapply-update")):
        return "unknown", "candidate_runtime_unconfirmed"
    if raw.get("result") == "failed" or any(step.get("result") == "failed" for step in steps):
        return "fail", "native_acceptance_failed"
    required = {update, "previous-runtime-baseline", "rollback-with-post-update-data", "cleanup"}
    if "previous_attempt" not in raw:
        required |= {
            initial,
            "fresh-package-install",
            "native-systemd-restart",
            "fresh-install-rollback",
        }
    cleanup = raw.get("cleanup")
    if (
        raw.get("result") == "passed"
        and required <= passed
        and verified_runtime("reapply-update")
        and raw.get("rollback_preserves_disabled_unit") is True
        and isinstance(cleanup, dict)
        and cleanup.get("unit_absent") is True
        and cleanup.get("port_unbound") is True
    ):
        return "pass", None
    return "unknown", "evidence_incomplete"


def native_macos_result(raw, archive_name, report):
    release, environment = report["release"], report["environment"]
    if (
        environment["scope"] != "isolated"
        or environment["os"] != "darwin"
        or raw.get("architecture") != environment["architecture"]
    ):
        return "unknown", "environment_mismatch"
    digests = raw.get("artifact_sha256")
    digest = digests.get(archive_name) if isinstance(digests, dict) else raw.get("archive_sha256")
    if not release_identity_matches(raw, release, digest):
        return "unknown", "release_identity_unconfirmed"
    if raw.get("passed") is False:
        return "fail", "native_acceptance_failed"
    cleanup = (
        raw.get("service_cleanup_absence_verified") is True
        or raw.get("isolated_launchd_labels_removed") is True
    )
    checks = raw.get("checks")
    if (
        raw.get("passed") is True
        and cleanup
        and isinstance(checks, list)
        and all(isinstance(check, str) for check in checks)
        and "config/credentials hashes, database row and user file preserved" in checks
        and any(check.startswith("built package upgrades ") for check in checks)
        and any(check.startswith("real rollback restarts previous ") for check in checks)
        and "service_cleanup_error" not in raw
        and "helper_cleanup_error" not in raw
    ):
        return "pass", None
    return "unknown", "evidence_incomplete"


def package_smoke_result(raw, report):
    if (
        report["environment"]["scope"] != "isolated"
        or raw.get("platform") != report["package"]["platform"]
    ):
        return "unknown", "environment_mismatch"
    if not release_identity_matches(raw, report["release"], raw.get("archive_sha256")):
        return "unknown", "release_identity_unconfirmed"
    if "ci_container" in raw:
        container = raw["ci_container"]
        if (
            not isinstance(container, dict)
            or container.get("nonroot") is not True
            or container.get("architecture") != report["environment"]["architecture"]
        ):
            return "unknown", "evidence_incomplete"
    if raw.get("packaged_start_command") == "passed isolated bundled installer preparation" and all(
        raw.get(key) is True
        for key in (
            "installed_authenticated_dispatcher",
            "concrete_preflight_and_loaded_source_match",
            "corrupt_package_rejected_before_install",
            "config_and_credentials_preserved",
        )
    ):
        return "pass", None
    return "unknown", "evidence_incomplete"


def import_release_acceptance(report, archive, source):
    report["package"] = verify_release_artifact(report, archive)
    if source is None:
        return {
            "status": "missing",
            "format": None,
            "evidence_sha256": None,
            "reason": "not_supplied",
        }
    data = source.read_bytes()
    raw = json.loads(data)
    if not isinstance(raw, dict):
        raise ValueError("Expected a release acceptance JSON object")
    if raw.get("schema") == LINUX_NATIVE_SCHEMA:
        kind = LINUX_NATIVE_SCHEMA
        if "previous_attempt" in raw:
            kind += ".resume"
        status, reason = native_linux_result(raw, archive.name, report)
    elif (
        raw.get("scope")
        == "isolated real launchd label, config, port, runtime and data; no production paths"
        and "checks" in raw
    ):
        kind = "kirabridge.native-macos-acceptance"
        if raw.get("upgrade_only") is True:
            kind += ".upgrade-only"
        if raw.get("hold_completion") is True:
            kind += ".hold-completion"
        status, reason = native_macos_result(raw, archive.name, report)
    elif "packaged_start_command" in raw:
        kind = "kirabridge.package-smoke"
        if "ci_container" in raw:
            kind += ".container"
        status, reason = package_smoke_result(raw, report)
    else:
        kind, status, reason = None, "unknown", "unsupported_evidence_format"
    return {
        "status": status,
        "format": kind,
        "evidence_sha256": hashlib.sha256(data).hexdigest(),
        "reason": reason,
    }


def compare_release_acceptance(current, previous):
    old, new = previous.get("release_acceptance"), current.get("release_acceptance")
    before_status, after_status = (row["status"] if row else "missing" for row in (old, new))
    same_format = (old or {}).get("format") == (new or {}).get("format")
    if same_format and before_status == after_status:
        status = "unchanged"
    elif not same_format or before_status not in OBSERVED or after_status not in OBSERVED:
        status = "coverage_change"
    else:
        status = "regression" if after_status == "fail" else "recovery"
    return {"status": status, "before": before_status, "after": after_status}


ADAPTERS = {"kirabridge": normalize_kirabridge}


def compatible(current: dict, previous: dict) -> bool:
    return (
        current["schema_version"] == previous.get("schema_version")
        and current["product"] == previous.get("product")
        and current["environment"] == previous.get("environment")
    )


def release_relation(current: dict, previous: dict) -> str:
    for field in ("artifact_sha256", "source_commit"):
        before, after = previous.get(field), current.get(field)
        if before and after:
            return "within_release" if before == after else "different_release"
    return "unknown"


def compare(current: dict, previous: dict) -> dict:
    if not compatible(current, previous):
        return {"status": "incomparable", "reason": "different_schema_product_or_environment"}
    results = {}
    for perspective, now in current["perspectives"].items():
        then = previous["perspectives"][perspective]
        if now["version"] != then["version"]:
            results[perspective] = {
                "status": "incomparable",
                "reason": "different_perspective_version",
            }
            continue
        old, new = then["checks"], now["checks"]
        regressions, recoveries, coverage_changes = [], [], []
        for check in sorted(old.keys() | new.keys()):
            before = old.get(check, {"status": "not_run", "observation": None})
            after = new.get(check, {"status": "not_run", "observation": None})
            if before == after:
                continue
            if (
                before["observation"] != after["observation"]
                or before["status"] not in OBSERVED
                or after["status"] not in OBSERVED
            ):
                coverage_changes.append({"check": check, "before": before, "after": after})
            elif after["status"] == "fail":
                regressions.append(check)
            else:
                recoveries.append(check)
        deltas = dict.fromkeys(METRIC_KEYS)
        has_observation = any(row["status"] in OBSERVED for row in new.values())
        if has_observation and not coverage_changes:
            for key in ("duration_ms", "tool_calls", "steps"):
                before, after = then["metrics"].get(key), now["metrics"].get(key)
                if type(before) is int and type(after) is int:
                    deltas[key] = after - before
        results[perspective] = {
            "status": "compared",
            "regressions": regressions,
            "recoveries": recoveries,
            "coverage_changes": coverage_changes,
            "metric_deltas": deltas,
        }
    comparison = {
        "status": "compared",
        "previous_run_id": previous["run_id"],
        "previous_release": previous["release"],
        "release_relation": release_relation(current["release"], previous["release"]),
        "perspectives": results,
    }
    if "release_acceptance" in current or "release_acceptance" in previous:
        comparison["release_acceptance"] = compare_release_acceptance(current, previous)
    return comparison


def find_previous(directory: Path, current: dict) -> dict | None:
    candidates = []
    for path in directory.glob(f"*/{REPORT}"):
        try:
            other = read_object(path)
            if compatible(current, other):
                # Verify it can be compared before accepting it as a predecessor.
                compare(current, other)
                recorded = datetime.fromisoformat(other["recorded_at"])
                if recorded.tzinfo is not None and isinstance(other["run_id"], str):
                    candidates.append((recorded, other["run_id"], other))
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    latest = max(candidates, key=lambda run: (run[0], run[1]), default=None)
    return latest[2] if latest else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", choices=ADAPTERS, default="kirabridge")
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New run directory")
    parser.add_argument("--user-summary", type=Path)
    parser.add_argument("--chatgpt-summary", type=Path)
    parser.add_argument("--visible-terminal-evidence", type=Path)
    parser.add_argument(
        "--release-artifact", type=Path, help="Verified macOS or Linux release archive"
    )
    parser.add_argument("--release-evidence", type=Path, help="Original package-acceptance JSON")
    parser.add_argument("--previous", type=Path, help="Specific earlier report.json")
    args = parser.parse_args(argv)
    if args.release_evidence is not None and args.release_artifact is None:
        parser.error("--release-evidence requires --release-artifact")
    if not any(
        (
            args.user_summary,
            args.chatgpt_summary,
            args.visible_terminal_evidence,
            args.release_artifact,
        )
    ):
        parser.error("Provide at least one perspective summary, visible pilot or release artifact")
    try:
        adapter = ADAPTERS[args.product]
        report = {
            "schema_version": SCHEMA_VERSION,
            "run_id": uuid.uuid4().hex,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "product": args.product,
            **context(read_object(args.context)),
            "perspectives": {
                "user": adapter("user", args.user_summary),
                "chatgpt": adapter("chatgpt", args.chatgpt_summary),
            },
        }
        if args.release_artifact is not None:
            report["release_acceptance"] = import_release_acceptance(
                report, args.release_artifact, args.release_evidence
            )
        if args.visible_terminal_evidence is not None:
            import_visible_terminal(report, args.visible_terminal_evidence)
        previous = (
            read_object(args.previous)
            if args.previous
            else find_previous(args.output.parent, report)
        )
        report["comparison"] = compare(report, previous) if previous else {"status": "no_baseline"}
        output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        args.output.mkdir(mode=0o700, parents=True)
        temporary = args.output / ".report.tmp"
        temporary.write_text(output, encoding="utf-8")
        temporary.replace(args.output / REPORT)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, tarfile.TarError) as exc:
        parser.error(str(exc))
    print(args.output / REPORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
