"""Versioned, paired full-flow benchmark. Access only a runner-owned macOS panel."""

import argparse
import hashlib
import importlib
import json
import math
import platform
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from benchmark_atlas_use import Panel, elapsed, visual

FORMAT = "kb-flow-benchmark/1"
METHODS = ("cards", "vision")
KINDS = ("desktop", "web")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def manifest(module):
    cases = module.CASES
    if len(cases) != 10 or len({c["id"] for c in cases}) != 10:
        raise ValueError("expected ten different cases")
    for c in cases:
        if not (
            c["goal"]
            and c["fixture"]
            and len(c["steps"]) >= 4
            and all(isinstance(s, str) and s.strip() for s in c["steps"])
            and c["targets"]
            and isinstance(c["expected"], dict)
            and c["expected"]
        ):
            raise ValueError("missing flow details")
    return cases


def schedule(cases, repeats):
    for cycle in range(repeats):
        for i, case in enumerate(cases):
            # Two matched pairs per repetition, reversing the leader between layouts.
            for j in range(2):
                layout = (j + cycle) % 2
                order = METHODS if (i + j) % 2 == 0 else METHODS[::-1]
                for method in order:
                    yield cycle, layout, case, method


def equal(left, right):
    # JSON comparison distinguishes null, zero and false and includes extra output fields.
    return fingerprint(left) == fingerprint(right)


def trial(panel, module, case, atlas, method, layout, cycle):
    row = dict(
        id=case["id"],
        layout=layout,
        cycle=cycle,
        method=method,
        steps=[],
        failed_attempts=0,
        wrong_clicks=0,
        interventions=0,
        clicks=0,
        success=False,
        quality=0.0,
        result={},
        status="setup_error",
    )
    start = time.perf_counter_ns()
    try:
        ctx = module.setup(panel, case, layout, atlas)
        row["setup_ms"] = elapsed(start)
        start = time.perf_counter_ns()
        for i, label in enumerate(case["steps"]):
            step = {"index": i, "expected": label, "attempts": []}
            row["steps"].append(step)
            for _ in range(2):
                # One re-observation is allowed only before any mouse event.
                obs = {}
                step["attempts"].append(obs)
                then = time.perf_counter_ns()
                if method == "cards":
                    center = module.point(panel, case, ctx, i)
                elif hasattr(module, "visual_point"):
                    center = module.visual_point(panel, case, ctx, i, obs)
                else:
                    center = visual(panel, label, obs)
                obs["locate_ms"] = elapsed(then)
                obs["found"] = center is not None
                if center is not None:
                    break
                row["failed_attempts"] += 1
            if center is None:
                row["status"] = "not_located"
                break
            then = time.perf_counter_ns()
            row["clicks"] += 1
            actual = module.click(panel, case, ctx, i, center)
            step.update(actual=actual, click_ms=elapsed(then))
            if actual != label:
                row["wrong_clicks"] += int(bool(actual))
                row["failed_attempts"] += 1
                row["status"] = "wrong_control" if actual else "no_control"
                break
        else:
            row["status"] = "checking"
        then = time.perf_counter_ns()
        result = module.result(panel, case, ctx)
        row["readback_ms"] = elapsed(then)
        expected = case["expected"]
        row["result"] = result
        row["correct"] = [k for k in expected if k in result and equal(result[k], expected[k])]
        row["quality"] = round(len(row["correct"]) / len(expected), 4)
        if row["status"] == "checking":
            row["success"] = equal(expected, result)
            row["status"] = "confirmed" if row["success"] else "result_mismatch"
            row["failed_attempts"] += int(not row["success"])
    except (RuntimeError, ValueError, OSError, KeyError, IndexError, AssertionError) as exc:
        # Keep a failed attempt in the denominator. No replay of a possibly accepted click.
        row["error"] = type(exc).__name__
        row["failed_attempts"] += 1
        if "setup_ms" in row:
            if row["status"] in {"checking", "setup_error"}:
                row["status"] = "incomplete"
        else:
            row["setup_ms"] = elapsed(start)
            start = None
    # No manual correction is made. Count the point at which the run needs help.
    row["interventions"] = int(not row["success"])
    row["ms"] = elapsed(start) if start is not None else None
    row["including_setup_ms"] = round(row["setup_ms"] + (row["ms"] or 0), 3)
    return row


def median(values):
    return round(statistics.median(values), 3) if values else None


def summary(rows):
    result = {}
    for method in METHODS:
        group = [r for r in rows if r["method"] == method]
        times = sorted(r["ms"] for r in group if r["success"])
        result[method] = {
            "n": len(group),
            "confirmed": len(times),
            "success_p50_ms": median(times),
            "success_p95_ms": times[math.ceil(0.95 * len(times)) - 1] if times else None,
            "total_ms": round(sum(r["ms"] or 0 for r in group), 3),
            "total_with_setup_ms": round(sum(r["including_setup_ms"] for r in group), 3),
            "quality_mean": round(statistics.mean(r["quality"] for r in group), 4),
            "steps": sum(len(r["steps"]) for r in group),
            **{
                k: sum(r[k] for r in group)
                for k in ("clicks", "failed_attempts", "wrong_clicks", "interventions")
            },
        }
    pairs = {}
    for r in rows:
        key = (r["id"], r["cycle"], r["layout"])
        pair = pairs.setdefault(key, {})
        if r["method"] in pair:
            raise ValueError("duplicate attempt")
        pair[r["method"]] = r
    if any(set(pair) != set(METHODS) for pair in pairs.values()):
        raise ValueError("unpaired measurements")
    ratios = [
        p["vision"]["ms"] / p["cards"]["ms"]
        for p in pairs.values()
        if all(t["success"] and t["ms"] for t in p.values())
    ]
    result.update(
        pairs=len(pairs), both_confirmed=len(ratios), median_vision_over_cards=median(ratios)
    )
    return result


def compare(before, current):
    for key in ("format", "protocol", "host", "repeats"):
        if before[key] != current[key]:
            raise ValueError("incompatible " + key)
    if set(before["groups"]) != set(current["groups"]):
        raise ValueError("different suites")
    differences = {}
    for kind, group in current["groups"].items():
        old = before["groups"][kind]
        for check in (old, group):
            if (
                not check["closed"]
                or summary(check["trials"]) != check["summary"]
                or [(r["cycle"], r["layout"], r["id"], r["method"]) for r in check["trials"]]
                != [
                    (n, v, c["id"], m)
                    for n, v, c, m in schedule(check["cases"], current["repeats"])
                ]
                or any(
                    summary([r for r in check["trials"] if r["id"] == c["id"]])
                    != check["by_task"][c["id"]]
                    for c in check["cases"]
                )
            ):
                raise ValueError("unverified baseline rows or aggregates")
        if (
            old["suite"] != group["suite"]
            or old["driver"] != group["driver"]
            or old["cases"] != group["cases"]
        ):
            raise ValueError("changed case definition or stimulus")
        diff = {}
        for case in group["cases"]:
            ident = case["id"]
            diff[ident] = {}
            for method in METHODS:

                def field(g, name, ident=ident, method=method):
                    return g["by_task"][ident][method][name]

                values = {}
                for name in (
                    "confirmed",
                    "failed_attempts",
                    "wrong_clicks",
                    "interventions",
                    "quality_mean",
                    "success_p50_ms",
                    "success_p95_ms",
                ):
                    a, b = field(old, name), field(group, name)
                    values[name] = None if None in (a, b) else round(b - a, 4)
                diff[ident][method] = values
        differences[kind] = diff
    return differences


def run(args):
    from appatlas import window_service

    from kirabridge.appcards import retrieval, search
    from kirabridge.browser import finding

    def sha(p):
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()

    common = {
        "format": FORMAT,
        "protocol": "paired-layouts-one-reobserve/1",
        "repeats": args.repeats,
        "utc": datetime.now(timezone.utc).isoformat(),
        "host": {"os": platform.mac_ver()[0], "arch": platform.machine()},
        "revision": args.revision,
        "groups": {},
        "code": {
            Path(p).name: sha(p)
            for p in (
                __file__,
                retrieval.__file__,
                search.__file__,
                finding.__file__,
                window_service.__file__,
            )
        },
    }
    for kind in KINDS:
        binary = getattr(args, kind)
        if not binary:
            continue
        module = importlib.import_module(f"atlas_{kind}_cases")
        cases = manifest(module)
        rows = []
        fixture = "visual" if kind == "desktop" else kind
        source = Path(__file__).with_name(f"atlas_{fixture}_fixture.swift")
        flow = Path(__file__).with_name(f"atlas_{kind}_flow.swift")
        suite = fingerprint([cases, sha(source), sha(flow)])
        with Panel(binary) as panel:
            for cycle, layout, case, method in schedule(cases, args.repeats):
                row = trial(panel, module, case, args.atlas, method, layout, cycle)
                rows.append(row)
                print(kind, row["id"], layout, method, row["status"], row["ms"], flush=True)
        common["groups"][kind] = {
            "closed": panel.closed,
            "suite": suite,
            "binary": sha(binary),
            "driver": sha(module.__file__),
            "cases": cases,
            "trials": rows,
            "summary": summary(rows),
            "by_task": {c["id"]: summary([r for r in rows if r["id"] == c["id"]]) for c in cases},
        }
    if args.baseline:
        common["delta"] = compare(json.loads(args.baseline.read_text("utf-8")), common)
    return common


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("--desktop", type=Path)
    parser.add_argument("--web", type=Path)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not (args.web or args.desktop) or not 1 <= args.repeats <= 100:
        parser.error("supply a panel binary and 1..100 repetitions")
    if args.out.exists():
        parser.error("use a new report file")
    report = run(args)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    for kind, data in report["groups"].items():
        print(kind, data["summary"])
    return int(any(not row["success"] for g in report["groups"].values() for row in g["trials"]))


if __name__ == "__main__":
    raise SystemExit(main())
