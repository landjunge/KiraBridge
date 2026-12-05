"""Project inventory reads git state and finds agent CLIs the operator started by hand."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from kirabridge import project_inventory as pi
from kirabridge.project_inventory import ProjectSpec

GIT_ENV = {
    "PATH": "/usr/bin:/bin:/usr/local/bin",
    "HOME": "/tmp",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "LC_ALL": "C",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A real repo with a real remote, so a push leaves the proof a push should leave."""
    work = tmp_path / "proj"
    remote = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-q", str(remote)], check=True, env=GIT_ENV, capture_output=True
    )
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "test@example.invalid")
    _git(work, "config", "user.name", "Test")
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "erster Schritt")
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "-u", "origin", "main")
    return work


async def test_git_state_reports_branch_commit_push_and_dirty_counts(repo: Path):
    # One commit ahead of the pushed state, plus one staged edit and one new file.
    (repo / "a.txt").write_text("geändert\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "zweiter Schritt")
    (repo / "a.txt").write_text("nochmal\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    (repo / "neu.txt").write_text("untracked\n", encoding="utf-8")

    state = await pi.git_state(repo)

    assert state["available"] is True
    assert state["branch"] == "main"
    assert state["local_commit"]["subject"] == "zweiter Schritt"
    assert state["remote_commit"]["subject"] == "erster Schritt"
    assert state["ahead"] == 1 and state["behind"] == 0
    assert state["uncommitted"] == {"tracked": 1, "untracked": 1, "total": 2}
    push = state["last_push"]
    assert push["push_confirmed"] is True and push["reason"] == "update by push"


async def test_branch_without_upstream_stays_honest_about_push(tmp_path: Path):
    work = tmp_path / "solo"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "test@example.invalid")
    _git(work, "config", "user.name", "Test")
    (work / "x.txt").write_text("x\n", encoding="utf-8")
    _git(work, "add", "x.txt")
    _git(work, "commit", "-q", "-m", "nur lokal")

    state = await pi.git_state(work)

    assert state["upstream"] is None
    assert state["last_push"] is None and state["remote_commit"] is None


def test_assign_project_prefers_the_deepest_declared_path(tmp_path: Path):
    outer = ProjectSpec("outer", tmp_path)
    inner = ProjectSpec("inner", tmp_path / "inner")
    projects = [outer, inner]

    assert pi.assign_project(str(tmp_path / "inner" / "src"), projects) == "inner"
    assert pi.assign_project(str(tmp_path / "elsewhere"), projects) == "outer"
    assert pi.assign_project("/somewhere/else", projects) is None
    assert pi.assign_project(None, projects) is None


async def test_sibling_worktree_maps_back_to_its_main_repo(repo: Path, tmp_path: Path):
    tree = tmp_path / "proj-worktree-feature"
    _git(repo, "worktree", "add", "-q", "-b", "feature", str(tree), "main")
    projects = [ProjectSpec("proj", repo)]

    direct = pi.assign_project(str(tree), projects)
    resolved = await pi.resolve_by_repository(str(tree), projects)

    assert direct is None  # a sibling directory is not under the declared path
    assert resolved == "proj"


async def test_live_agents_matches_cli_names_and_skips_gui_bundles(monkeypatch):
    # The uid must be the real one: live_agents only sees this user's processes, and a
    # hardcoded id would silently match nothing on another machine.
    mine, other = os.getuid(), os.getuid() + 1
    ps_output = "\n".join(
        (
            f"  {mine}  100 ttys001 /Users/x/.local/lib/qwen-code/node/bin/node",
            f"  {mine}  101 ttys002 /Users/x/.codex/packages/current/bin/codex",
            f"  {mine}  102 ??       /Applications/Claude.app/Contents/MacOS/Claude",
            f"  {mine}  103 ttys003 /usr/bin/git",
            f"  {other}  104 ttys004 /Users/x/.local/bin/claude",
        )
    )
    cwds = {100: "/Users/x/KiraBridge", 101: "/Users/x/other", 102: "/"}

    async def fake_run(argv, cwd=None):
        if argv[0].endswith("ps"):
            return 0, ps_output
        return 0, "\0".join(
            part for pid, directory in cwds.items() for part in (f"p{pid}", "fcwd", f"n{directory}")
        )

    monkeypatch.setattr(pi, "_run", fake_run)
    projects = [ProjectSpec("KiraBridge", Path("/Users/x/KiraBridge"))]

    rows = await pi.live_agents(projects)

    assert {row["cli"] for row in rows} == {"qwen", "codex"}  # GUI bundle and root rows dropped
    assert next(row for row in rows if row["cli"] == "qwen")["project"] == "KiraBridge"
    assert next(row for row in rows if row["cli"] == "codex")["project"] is None


def test_transcript_activity_reads_the_newest_session_dir(tmp_path: Path):
    project = tmp_path / "KiraBridge"
    project.mkdir()
    projects = [ProjectSpec("KiraBridge", project)]
    session = tmp_path / ".claude" / "projects" / pi.escape_directory(project)
    session.mkdir(parents=True)
    stamp = session / "s.jsonl"
    # A lossy directory name is decoded by reading the cwd the CLI recorded itself.
    stamp.write_text(json.dumps({"type": "user", "cwd": str(project)}) + "\n", encoding="utf-8")
    old = time.time() - 7200
    os.utime(stamp, (old, old))

    found = pi.transcript_activity(projects, home=tmp_path, now=time.time())

    entry = found["KiraBridge"]
    assert entry["cli"] == "claude"
    assert 7100 < entry["age_seconds"] < 7300


def test_directory_escape_roundtrip():
    assert pi.decode_directory(pi.escape_directory("/Users/x/KiraBridge")) == "/Users/x/KiraBridge"


async def test_collect_merges_processes_git_and_staleness(repo: Path, monkeypatch):
    projects = [ProjectSpec("proj", repo)]
    ps_output = f"  {os.getuid()}  900 ttys001 /Users/x/.local/bin/claude\n"

    async def fake_run(argv, cwd=None):
        if argv[0].endswith("ps"):
            return 0, ps_output
        if argv[0].endswith("lsof"):
            return 0, "\0".join(("p900", "fcwd", f"n{repo}"))
        return await real_run(argv, cwd)

    real_run = pi._run
    monkeypatch.setattr(pi, "_run", fake_run)

    snapshot = await pi.collect(projects, stale_seconds=3600)

    row = snapshot["projects"][0]
    assert row["agents"] == ["claude"] and row["agent_running"] is True
    assert row["stale"] is False
    assert row["git"]["available"] is True


def test_stale_only_when_nothing_runs():
    assert (
        pi.is_stale({"agent_running": True, "observed_at": time.time() - 99999}, stale_seconds=60)
        is False
    )
    assert (
        pi.is_stale({"agent_running": False, "observed_at": time.time() - 99999}, stale_seconds=60)
        is True
    )
    assert (
        pi.is_stale({"agent_running": False, "observed_at": time.time()}, stale_seconds=60) is False
    )
    assert pi.is_stale({"agent_running": False}, stale_seconds=60) is True
