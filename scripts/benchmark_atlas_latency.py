"""Alternate two isolated KiraBridge builds on identical warm lookup workloads."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch


def worker(atlas, delta):
    from benchmark_atlas_search import QUERIES, library, populate, runtime, search

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(runtime, "host_platform", return_value="macos"),
        patch.object(runtime, "store", return_value=Path(tmp)),
    ):
        root = Path(tmp)
        if delta:
            (root / "evolution.json").write_bytes(delta.read_bytes())
        for system in ("macos", "windows"):
            library.add_source(root, atlas / "dist" / system)
        for line in sys.stdin:
            command = line.strip()
            if command == "done":
                return
            if command in ("normal", "scaled"):
                if command == "scaled":
                    populate(atlas, root)
                size = search.find(root, catalog_only=True)["total"]
                for q in QUERIES:
                    search.find(root, q, catalog_only=True, limit=5)
                print(json.dumps({"actions": size}), flush=True)
            else:
                q = QUERIES[int(command)]
                start = time.perf_counter_ns()
                search.find(root, q, catalog_only=True, limit=5)
                print(round((time.perf_counter_ns() - start) / 1e6, 4), flush=True)


def paired(args):
    from benchmark_atlas_search import QUERIES, stats

    def request(p, command):
        p.stdin.write(str(command) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    if not args.before or args.rounds < 2:
        raise ValueError("supply the earlier src directory and at least two rounds")
    result = {"queries": QUERIES, "rounds": args.rounds}
    with ExitStack() as stack:
        runners = []
        for source in (args.before, Path(__file__).resolve().parents[1] / "src"):
            cmd = [sys.executable, __file__, str(args.atlas), "--worker"]
            if args.delta and runners:
                cmd.extend(["--delta", str(args.delta)])
            env = dict(
                os.environ,
                PYTHONPATH=str(source.resolve()) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            )
            runners.append(
                stack.enter_context(
                    subprocess.Popen(
                        cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
                    )
                )
            )
        for scale in ("normal", "scaled"):
            a, b = [request(p, scale) for p in runners]
            if a != b:
                raise ValueError("catalog counts differ")
            rows = []
            for n in range(args.rounds):
                for i in range(len(QUERIES)):
                    row = {}
                    for ix in (0, 1) if (n + i) % 2 == 0 else (1, 0):
                        row[("before", "after")[ix]] = request(runners[ix], i)
                    rows.append(row)
            result[scale] = {
                **a,
                "samples": rows,
                **{key: stats([r[key] for r in rows]) for key in ("before", "after")},
            }
        for p in runners:
            p.stdin.write("done\n")
            p.stdin.flush()
            if p.wait(timeout=20):
                raise RuntimeError("benchmark subprocess failed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--delta", type=Path)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.worker:
        worker(options.atlas, options.delta)
    else:
        print(json.dumps(paired(options), indent=2))
