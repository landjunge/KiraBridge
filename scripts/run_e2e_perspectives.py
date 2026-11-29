"""Normalize completed acceptance evidence without invoking a product or release runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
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
        1,
        {
            "local_chatgpt_principal": (
                "discoverability",
                "connection_check",
                "message_channel_status",
                "team_list",
                "agent_status",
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

    if perspective == "chatgpt" and isinstance(mailbox := rows.get("mailbox_round_trip"), dict):
        received, acknowledged = mailbox.get("delivered_to_recipient"), mailbox.get("acknowledged")
        if type(received) is bool and type(acknowledged) is bool:
            checks["mailbox_round_trip"]["status"] = legacy_state({"ok": received and acknowledged})
        isolation = mailbox.get("isolation_clean")
        if isolation is None:
            state = "skipped" if mailbox.get("ok") is True else "unknown"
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
    }
    user["metrics"].update(check_counts(user["checks"]))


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
    return {
        "status": "compared",
        "previous_run_id": previous["run_id"],
        "previous_release": previous["release"],
        "release_relation": release_relation(current["release"], previous["release"]),
        "perspectives": results,
    }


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
    parser.add_argument("--previous", type=Path, help="Specific earlier report.json")
    args = parser.parse_args(argv)
    if (
        args.user_summary is None
        and args.chatgpt_summary is None
        and args.visible_terminal_evidence is None
    ):
        parser.error("Provide at least one perspective summary or visible Terminal pilot evidence")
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
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(args.output / REPORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
