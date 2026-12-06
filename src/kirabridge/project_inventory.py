"""Live per-project state: git position, working tree, and which agent CLI works there.

Collection only — nothing here reads or writes ThreadDesk. A CLI the operator
started by hand in a plain Terminal is recognised with the same executable-name
rule the session catalog uses, so managed and unmanaged runs are not two species.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from kirabridge.agent_manager.cli_versions import cli_for_command
from kirabridge.platform_adapters.terminal_app import _process_name

PS_TIMEOUT = 5.0
GIT_TIMEOUT = 5.0
CWD_TIMEOUT = 10.0
_BYTE_LIMIT = 1 << 20
_RECORD_LIMIT = 512
# `tty` is "?" for a process with no controlling terminal, eg. a daemon or an agent
# started by the bridge itself; those stay visible because they still hold a cwd.
_PS_COLUMNS = "uid=,pid=,tty=,comm="
_GUI_BUNDLE = re.compile(r"\.app/Contents/")


@dataclass(frozen=True)
class ProjectSpec:
    name: str
    path: Path
    board_title: str | None = None


def load_projects(config) -> list[ProjectSpec]:
    """Operator-declared project registry, in declaration order."""
    projects = []
    for name, entry in config.projects.items():
        path = Path(entry.path)
        if not path.is_absolute():
            raise ValueError("Project paths must be absolute")
        projects.append(ProjectSpec(name=name, path=path, board_title=entry.board_title))
    return projects


async def _run(argv: list[str], cwd: Path | None = None) -> tuple[int, str]:
    """Run one read-only child, bounded in time and bytes. Never raises for a bad repo."""
    process = None
    raw = bytearray()
    try:
        async with asyncio.timeout(GIT_TIMEOUT):
            process = await asyncio.create_subprocess_exec(
                *argv,
                **({"cwd": str(cwd)} if cwd is not None else {}),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1"},
            )
            while len(raw) <= _BYTE_LIMIT:
                chunk = await process.stdout.read(min(8192, _BYTE_LIMIT + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            await process.wait()
        if len(raw) > _BYTE_LIMIT:
            return 124, ""
        return process.returncode or 0, raw.decode("utf-8", errors="replace")
    except (TimeoutError, OSError):
        return 124, ""
    finally:
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass


def _commit_line(text: str) -> dict | None:
    lines = text.split("\n")
    if len(lines) < 5 or not lines[0]:
        return None
    return {
        "sha": lines[0],
        "short": lines[1],
        "author": lines[2],
        "date": lines[3],
        "subject": lines[4][:160],
    }


_COMMIT_FORMAT = "--format=%H%n%h%n%an%n%cI%n%s"


async def _last_push(git: str, repo: Path, upstream: str) -> dict | None:
    """The reflog of the remote-tracking ref is the only local proof of a push.

    A fetch also moves that ref, so the reason decides whether this is a proven
    push or merely the last time the local copy of the remote was refreshed.
    """
    code, text = await _run(
        [git, "reflog", "show", "--date=iso-strict", f"refs/remotes/{upstream}"], repo
    )
    if code:
        return None
    for line in text.splitlines():
        stamp = re.search(r"@\{([^}]+)\}", line)
        reason = line.rpartition(": ")[2] if ": " in line else ""
        if not stamp:
            continue
        sha, _, rest = line.partition(" ")
        pushed = reason.startswith("update by push")
        return {
            "sha": sha,
            "when": stamp.group(1),
            "reason": reason[:80],
            "push_confirmed": pushed,
        }
    return None


async def git_state(repo: Path) -> dict:
    """One status call for branch and dirty counts, two log calls for both ends."""
    git = shutil.which("git")
    if git is None or not repo.is_dir():
        return {"available": False, "reason": "git_unavailable"}
    code, text = await _run([git, "status", "--porcelain=v2", "--branch"], cwd=repo)
    if code:
        return {"available": False, "reason": "status_failed"}
    branch, upstream, ahead, behind = None, None, None, None
    tracked = untracked = 0
    for line in text.splitlines():
        if line.startswith("# "):
            key, _, value = line[2:].partition(" ")
            if key == "branch.head":
                branch = None if value in ("(detached", "(detached HEAD)") else value
            elif key == "branch.upstream":
                upstream = value or None
            elif key == "branch.ab":
                parts = value.split()
                ahead = int(parts[0][1:]) if len(parts) > 0 and parts[0][1:].isdigit() else None
                behind = int(parts[1][1:]) if len(parts) > 1 and parts[1][1:].isdigit() else None
        elif line.startswith("?"):
            # Counted the way git presents it: one entry per untracked path, because a
            # clean directory reads as "3 orders" to the operator, not 5367 loose files.
            untracked += 1
        elif line[:1] in {"1", "2", "u"}:
            tracked += 1
    code, local_text = await _run([git, "log", "-1", _COMMIT_FORMAT, "HEAD"], cwd=repo)
    result = {
        "available": True,
        # The porcelain header already knows the branch and a detached head, so no
        # extra child process per repository.
        "branch": "(detached)" if not branch or branch.startswith("(detached") else branch,
        "local_commit": _commit_line(local_text) if code == 0 else None,
        "uncommitted": {"tracked": tracked, "untracked": untracked, "total": tracked + untracked},
        "upstream": upstream,
        "ahead": ahead,
        "behind": behind,
    }
    if upstream:
        code, pushed_ref = await _run(
            [git, "log", "-1", _COMMIT_FORMAT, f"refs/remotes/{upstream}"], cwd=repo
        )
        result["remote_commit"] = _commit_line(pushed_ref) if not code else None
        result["last_push"] = await _last_push(git, repo, upstream)
    else:
        result["remote_commit"] = None
        result["last_push"] = None
    return result


def _parse_processes(text: str, uid: int) -> list[dict]:
    rows, truncated = [], False
    for line in text.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4:
            continue
        owner, pid, tty, comm = fields
        if not pid.isdigit() or int(owner) != uid:
            continue
        name = _process_name(comm)
        if name in {"git", "sh", "bash", "zsh", "login", "distnoted"}:
            continue
        if _GUI_BUNDLE.search(comm):
            # A desktop app helper is not a CLI run, even when it shares the product name.
            continue
        cli = cli_for_command(name) or (name if name in _known_clis() else None)
        if cli is None:
            continue
        rows.append(
            {"pid": int(pid), "tty": tty if tty != "?" else None, "cli": cli, "executable": comm}
        )
        if len(rows) >= _RECORD_LIMIT:
            truncated = True
            break
    return rows[:_RECORD_LIMIT] if truncated else rows


def _known_clis() -> frozenset:
    from kirabridge.agent_manager.cli_versions import CLI_COMMANDS

    return frozenset(CLI_COMMANDS)


async def _working_directories(pids: list[int]) -> dict[int, str]:
    """One batched lsof call; a per-pid loop costs hundreds of milliseconds each."""
    if not pids:
        return {}
    code, text = await _run(
        ["/usr/sbin/lsof", "-a", "-p", ",".join(str(pid) for pid in pids), "-d", "cwd", "-F0pfn"]
    )
    if code and not text:
        return {}
    found, current = {}, None
    for field in text.split("\0"):
        if field.startswith("p") and field[1:].isdigit():
            current = int(field[1:])
        elif field.startswith("n") and current is not None:
            found.setdefault(current, field[1:])
    return found


async def live_agents(projects: list[ProjectSpec], *, include_foreign: bool = True) -> list[dict]:
    """Agent CLI processes of this user, each assigned to a project where possible."""
    if sys.platform not in {"darwin", "linux"}:
        return []
    ps = "/bin/ps" if sys.platform == "darwin" else "/usr/bin/ps"
    if not Path(ps).is_file():
        return []
    uid = os.getuid()
    code, text = await _run([ps, "-U", str(uid), "-o", _PS_COLUMNS])
    if code and not text:
        return []
    rows = _parse_processes(text, uid)
    if not rows:
        return []
    cwds = await _working_directories([row["pid"] for row in rows])
    out = []
    for row in rows:
        directory = cwds.get(row["pid"])
        project = assign_project(directory, projects) if directory else None
        if project is None and not include_foreign:
            continue
        out.append({**row, "cwd": directory, "project": project})
    return out


def assign_project(directory: str | None, projects: list[ProjectSpec]) -> str | None:
    """Longest declared path wins, so a nested checkout keeps its own project."""
    if not directory:
        return None
    try:
        here = Path(directory).resolve(strict=False)
    except OSError:
        return None
    best, best_depth = None, -1
    for spec in projects:
        try:
            root = spec.path.resolve(strict=False)
        except OSError:
            continue
        if here == root or here in root.parents or root in here.parents:
            depth = len(root.parts)
            if depth > best_depth:
                best, best_depth = spec.name, depth
    return best


async def resolve_by_repository(directory: str, projects: list[ProjectSpec]) -> str | None:
    """Map a worktree or scratch checkout onto its main repository through git itself.

    Sibling worktrees such as ~/KiraBridge-<topic> are not under the declared path,
    so a prefix match alone would report them as unrelated directories.
    """
    git = shutil.which("git")
    if git is None:
        return None
    code, text = await _run([git, "rev-parse", "--git-common-dir"], cwd=Path(directory))
    if code or not text.strip():
        return None
    common = Path(text.strip())
    if not common.is_absolute():
        common = Path(directory) / common
    root = common.parent if common.name == ".git" else common
    return assign_project(str(root), projects)


# Each CLI keeps its own per-directory session trail; the escaped directory name is
# the project, so a finished or crash-ended run still leaves a dated owner behind.
_TRANSCRIPT_ROOTS = (
    (".claude/projects", "claude", "jsonl"),
    (".qwen/projects", "qwen", "jsonl"),
)
_ESCAPE = re.compile(r"[^A-Za-z0-9]+")
# Session roots hold hundreds of directories; the newest ones by name are the ones
# that can still be about a live project, and reading files is the expensive part.
_TRANSCRIPT_SCAN_LIMIT = 120


def escape_directory(path: str | Path) -> str:
    """The session-directory name a CLI derives from a working directory."""
    return _ESCAPE.sub("-", str(path))


def decode_directory(name: str) -> str:
    """Reverse an escaped session dir; its leading dash already encodes the root slash.

    Lossy by construction: a path holding a dash or an underscore cannot be told
    apart this way, so callers must fall back to the recorded cwd for those.
    """
    return name.replace("-", "/") if name.startswith("-") else name


_CWD_FIELD = re.compile(rb'"cwd"\s*:\s*"((?:[^"\\]|\\.){1,4096})"')


def recorded_cwd(path: Path) -> str | None:
    """The cwd a CLI stored in its own session file, from the first lines only."""
    try:
        with path.open("rb") as handle:
            head = handle.read(16384)
    except OSError:
        return None
    match = _CWD_FIELD.search(head)
    if match is None:
        return None
    return match.group(1).decode("unicode_escape", errors="replace").replace("\\/", "/")


def _newest_file(directory: Path) -> Path | None:
    try:
        files = [p for p in directory.rglob("*") if p.is_file()]
    except OSError:
        return None
    return max(files, key=lambda p: p.name) if files else None


def _sample_cwd(directory: Path) -> str | None:
    newest = _newest_file(directory)
    return recorded_cwd(newest) if newest is not None else None


def transcript_activity(
    projects: list[ProjectSpec], *, home: Path | None = None, now: float | None = None
) -> dict[str, dict]:
    """Newest recorded CLI activity per project, from the CLIs' own session files."""
    home = Path.home() if home is None else home
    moment = time.time() if now is None else now
    newest: dict[str, dict] = {}
    for relative, cli, _suffix in _TRANSCRIPT_ROOTS:
        root = home / relative
        if not root.is_dir():
            continue
        try:
            candidates = sorted((p for p in root.iterdir() if p.is_dir()), reverse=True)
        except OSError:
            continue
        by_directory = {}
        for candidate in candidates[:_TRANSCRIPT_SCAN_LIMIT]:
            project = assign_project(decode_directory(candidate.name), projects)
            if project is None:
                # Only a name that cannot be decoded needs the file read.
                project = assign_project(_sample_cwd(candidate), projects)
            if project is None:
                continue
            stamp = _newest_mtime(candidate)
            if stamp is None:
                continue
            previous = by_directory.get(project)
            if previous is None or stamp > previous["seen_at"]:
                by_directory[project] = {
                    "cli": cli,
                    "session_dir": candidate.name,
                    "seen_at": stamp,
                    "age_seconds": max(0.0, moment - stamp),
                }
        for project, row in by_directory.items():
            previous = newest.get(project)
            if previous is None or row["seen_at"] > previous["seen_at"]:
                newest[project] = row
    return newest


def _newest_mtime(directory: Path) -> float | None:
    newest = None
    try:
        for path in sorted(directory.rglob("*"), key=lambda p: p.name)[-40:]:
            if not path.is_file():
                continue
            try:
                stamp = path.stat().st_mtime
            except OSError:
                continue
            newest = stamp if newest is None else max(newest, stamp)
    except OSError:
        return None
    return newest


def is_stale(row: dict, *, stale_seconds: float) -> bool:
    """Age alone makes an entry stale; a run that is still live does not."""
    if row.get("agent_running"):
        return False
    seen = row.get("observed_at")
    return not isinstance(seen, (int, float)) or (time.time() - seen) > stale_seconds


async def collect(projects: list[ProjectSpec], *, stale_seconds: float = 3600.0) -> dict:
    """One merged per-project row set, safe to call from a CLI or the daemon."""
    observed_at = time.time()
    processes = await live_agents(projects)
    transcripts = transcript_activity(projects)
    rows = []
    for spec in projects:
        state = await git_state(spec.path)
        here = [row for row in processes if row.get("project") == spec.name]
        trail = transcripts.get(spec.name)
        agents = sorted({row["cli"] for row in here})
        if not agents and trail:
            agents = [trail["cli"]]
        rows.append(
            {
                "project": spec.name,
                "path": str(spec.path),
                "board_title": spec.board_title,
                "git": state,
                "agents": agents,
                "agent_running": bool(here),
                "agent_pids": [row["pid"] for row in here],
                "agent_ttys": sorted({row["tty"] for row in here if row["tty"]}),
                "last_seen": trail["seen_at"] if trail else None,
                "last_seen_age_seconds": round(trail["age_seconds"], 1) if trail else None,
                "last_seen_cli": trail["cli"] if trail else None,
                "observed_at": observed_at,
            }
        )
    for row in rows:
        row["stale"] = is_stale(row, stale_seconds=stale_seconds)
    unresolved = sorted({row["cwd"] for row in processes if not row.get("project") and row["cwd"]})
    for directory in unresolved:
        project = await resolve_by_repository(directory, projects)
        if project is None:
            continue
        for row in rows:
            if row["project"] != project:
                continue
            row["agents"] = sorted(
                {*row["agents"], *[p["cli"] for p in processes if p.get("cwd") == directory]}
            )
            row["agent_running"] = True
            row["agent_pids"] = sorted(
                {*row["agent_pids"], *[p["pid"] for p in processes if p.get("cwd") == directory]}
            )
            row["resolved_via"] = "git_common_dir"
    return {
        "collected_at": observed_at,
        "projects": rows,
        "unassigned": [
            {"pid": row["pid"], "cli": row["cli"], "cwd": row.get("cwd")}
            for row in processes
            if not row.get("project")
        ],
    }
