"""Download the GitHub-built Apple Silicon PKG of a main commit, verify its SHA256, print its path.

Usage: python3 scripts/fetch_release.py [--sha COMMIT] [--out DIR] [--wait [SECONDS]]
Default commit: origin/main. Needs `gh` (authenticated).
--wait [SECONDS] waits for a queued or running build (bare flag: 900 s).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = "landjunge/KiraBridge"
WORKFLOW = "macos-arm-pkg.yml"
POLL = 10


def run(*cmd):
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"{' '.join(cmd[:3])} failed: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


def say(message):
    print(message, file=sys.stderr, flush=True)


def find_run(sha, wait):
    """Return the successful run id for sha; with wait seconds, poll queued/running runs."""
    deadline = time.time() + wait
    last = None
    while True:
        rows = json.loads(
            run(
                "gh",
                "run",
                "list",
                "-R",
                REPO,
                "-w",
                WORKFLOW,
                "-c",
                sha,
                "--json",
                "databaseId,status,conclusion",
            )
        )
        for row in rows:
            if row["conclusion"] == "success":
                return str(row["databaseId"])
        active = [row for row in rows if row["status"] != "completed"]
        if not active and rows:
            done = ", ".join(f"{r['databaseId']}={r['conclusion']}" for r in rows)
            raise SystemExit(f"Build for {sha} did not succeed: {done}")
        if time.time() >= deadline:
            state = f"run {active[0]['databaseId']} {active[0]['status']}" if active else "no run"
            raise SystemExit(f"Timeout for {sha}: {state} (wait {wait} s)")
        state = f"run {active[0]['databaseId']} {active[0]['status']}" if active else "no run yet"
        if state != last:
            say(f"{sha[:7]}: {state}, polling every {POLL} s")
            last = state
        time.sleep(POLL)


def verify(part):
    package = part / "KiraBridge-macOS-AppleSilicon.pkg"
    checksum = part / (package.name + ".sha256")
    if set(part.iterdir()) != {package, checksum} or any(
        p.is_symlink() or not p.is_file() for p in (package, checksum)
    ):
        raise SystemExit("Unexpected Apple Silicon artifact inventory")
    with package.open("rb") as stream:
        if stream.read(4) != b"xar!":
            raise SystemExit("Not a flat macOS installer package")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum.read_text() != f"{digest}  {package.name}\n":
        raise SystemExit("PKG checksum mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sha", help="full commit SHA (default: origin/main)")
    parser.add_argument("--out", type=Path, default=Path.home() / "kirabridge-downloads")
    parser.add_argument(
        "--wait",
        nargs="?",
        type=int,
        const=900,
        default=0,
        metavar="SECONDS",
        help="wait for a queued/running build (bare flag: 900 s)",
    )
    args = parser.parse_args()
    # `gh run list --commit` needs the full SHA; resolve short ones (or main) first.
    sha = args.sha or "main"
    if len(sha) != 40:
        sha = json.loads(run("gh", "api", f"repos/{REPO}/commits/{sha}"))["sha"]
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise SystemExit("Invalid commit")
    run_id = find_run(sha, args.wait)  # nothing is created before a run exists
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / sha
    with tempfile.TemporaryDirectory(dir=args.out) as scratch:
        part = Path(scratch) / "pkg"
        run(
            "gh",
            "run",
            "download",
            run_id,
            "-R",
            REPO,
            "-n",
            f"KiraBridge-macos-arm64-{sha}",
            "-D",
            str(part),
        )
        verify(part)
        if target.exists() or target.is_symlink():
            raise SystemExit("Existing download preserved; use a new --out directory")
        part.rename(target)  # only a verified package appears at the final path
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
