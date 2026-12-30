"""Offline inspection only. No GitHub writes, runner execution or token handling."""

import argparse
import hashlib
import json
import re
from pathlib import Path

REPO = "landjunge/KiraBridge"
WORKFLOW = ".github/workflows/release-candidate.yml"
RUNNER = "actions-runner-linux-x64-2.339.1.tar.gz"
DIGEST = "54f810059f43463d2caf9d57fec2fc04fab8f57fd207c6d77be57ff7f07ba11f"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_archive(path):
    require(path.name == RUNNER and not path.is_symlink() and path.is_file(), "runner archive")
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == DIGEST, "runner checksum")


def plan(approved, main, actor, run_id, run, page):
    """Match saved REST responses to one independently approved dispatch and pending job."""
    require(
        re.fullmatch("[0-9a-f]{40}", approved) and approved != "0" * 40 and approved == main,
        "reviewed main SHA",
    )
    require(
        actor and run["actor"]["login"] == actor == run["triggering_actor"]["login"],
        "dispatch actor",
    )
    require(type(run_id) is int and run_id > 0 and run.get("id") == run_id, "run ID")
    require(
        run.get("workflow_id") == 388408753
        and run.get("path") == WORKFLOW
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == "main"
        and run.get("head_sha") == approved
        and run.get("run_attempt") == 1
        and run.get("status") in {"queued", "in_progress"}
        and run.get("conclusion") is None
        and all(run[key]["full_name"] == REPO for key in ("repository", "head_repository")),
        "run binding",
    )
    label = f"kirabridge-linux-smoke-{run_id}-1"
    jobs = page["jobs"]
    require(page.get("total_count") == len(jobs), "incomplete job list")
    pending = []
    for job in jobs:
        require(
            job.get("run_id") == run_id
            and job.get("head_sha") == approved
            and job.get("run_attempt") == 1,
            "job binding",
        )
        if job.get("status") == "completed" and job.get("conclusion") == "skipped":
            continue
        pending.append(job)
    require(len(pending) == 1, "expected exactly one pending job")
    job = pending[0]
    require(
        job.get("name") == "Linux x64 package and smoke"
        and type(job.get("id")) is int
        and job["id"] > 0
        and job.get("status") == "queued"
        and job.get("conclusion") is None
        and not job.get("runner_id")
        and not job.get("runner_name")
        and job.get("labels") == [label],
        "unexpected job or runner",
    )
    return {
        "repository": REPO,
        "sha": approved,
        "run": run_id,
        "job": job["id"],
        "name": f"kb-linux-{run_id}-1",
        "label": label,
        "flags": ["--ephemeral", "--no-default-labels", "--disableupdate"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--approved")
    parser.add_argument("--main")
    parser.add_argument("--actor")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--jobs", type=Path)
    args = parser.parse_args()
    binding = (args.approved, args.main, args.actor, args.run_id, args.run, args.jobs)
    try:
        verify_archive(args.archive)
        if all(value is None for value in binding):
            print("Archive verified only. No job selected.")
            return
        if any(value is None for value in binding):
            parser.error("supply the entire dispatch binding")
        print(
            json.dumps(
                plan(
                    args.approved,
                    args.main,
                    args.actor,
                    args.run_id,
                    json.loads(args.run.read_bytes()),
                    json.loads(args.jobs.read_bytes()),
                )
            )
        )
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        parser.error("archive or dispatch verification failed")


if __name__ == "__main__":
    main()
