#!/usr/bin/env python3
"""Compare two independently graded Logic runs without touching either project."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

SCHEMA = "kirabridge.logic.independent.report.v1"
VALID = {"pass", "fail", "unknown", "not_run", "blocked", "unsupported"}


def compare(first: dict, second: dict) -> dict:
    """Compare like-named checks without elevating equal unknowns to evidence."""

    def entries(report: dict) -> dict:
        if not isinstance(report, dict) or report.get("schema") != SCHEMA:
            raise ValueError("Both inputs must be independent acceptance reports")
        rows = report.get("checks")
        if not isinstance(rows, dict) or not rows:
            raise ValueError("Report checks are missing")
        for key, row in rows.items():
            if (
                not isinstance(key, str)
                or not isinstance(row, dict)
                or row.get("outcome") not in VALID
            ):
                raise ValueError(f"Unrecognized result for check {key!r}")
        return rows

    a, b = entries(first), entries(second)
    if first.get("run_id") and first.get("run_id") == second.get("run_id"):
        raise ValueError("Inputs have the same run identity")
    rows = []
    for key in dict.fromkeys([*a, *b]):
        left, right = a.get(key), b.get(key)
        pair = None if left is None or right is None else (left["outcome"], right["outcome"])
        if pair is None:
            relation = "not_in_both_runs"
        elif not all(value in {"pass", "fail"} for value in pair):
            relation = "not_comparable"
        elif pair[0] == pair[1]:
            relation = "agree"
        else:
            relation = "disagree"
        rows.append({"check": key, "run_a": left, "run_b": right, "relation": relation})
    return {
        "schema": "kirabridge.logic.independent.comparison.v1",
        "run_a": first.get("run_id"),
        "run_b": second.get("run_id"),
        "same_project_path": first.get("project") == second.get("project"),
        "counts": {
            kind: sum(row["relation"] == kind for row in rows)
            for kind in ("agree", "disagree", "not_comparable", "not_in_both_runs")
        },
        "checks": rows,
        "interpretation": (
            "Check IDs alone do not prove equal fixtures, builds or capture conditions. "
            "Disagreement is evidence to inspect, not a causal verdict."
        ),
    }


def _read(path: Path) -> Any:
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Report exceeds 1 MiB")
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args(argv)
    try:
        result = compare(_read(args.first), _read(args.second))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
