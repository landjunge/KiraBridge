#!/usr/bin/env python3
"""Pinned, foreground KiraBridge installation. Does not need the checkout's venv."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import math
import os
import platform
import plistlib
import re
import selectors
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import types
import uuid
from pathlib import Path

LABEL = "com.kirabridge.bridge"
SYSTEM_APPLICATIONS = Path("/Applications")
PYTHON_SERVICE_OVERRIDES = frozenset(
    {"PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"}
)
PRESENTER = None
OUTPUT_TARGET = None
ERROR_LANGUAGE = "de"
ACTIVE_TERMINAL_TASK_ENV = "KIRABRIDGE_ACTIVE_TERMINAL_TASK_ID"
ACTIVE_TERMINAL_PRINCIPAL_ENV = "KIRABRIDGE_ACTIVE_TERMINAL_PRINCIPAL"


class NonBlockingOutput:
    """A separately opened owned FD; never changes another stream's flags."""

    def __init__(self, fd, encoding="utf-8"):
        self.fd, self.encoding = fd, encoding

    def fileno(self):
        return self.fd

    def isatty(self):
        return os.isatty(self.fd)

    def flush(self):
        pass

    def write(self, text):
        data = text.encode(self.encoding)
        # Decoration never waits for output space, even with a paused terminal.
        if os.write(self.fd, data) != len(data):
            raise BlockingIOError("Decorative output not fully accepted")
        return len(text)

    def write_bytes(self, data):
        """One nonblocking attempt; the presenter retains unaccepted bytes."""
        try:
            return os.write(self.fd, data)
        except BlockingIOError:
            return 0

    def write_child(self, data, deadline, process, timeout):
        view = memoryview(data)
        with selectors.DefaultSelector() as selector:
            selector.register(self.fd, selectors.EVENT_WRITE)
            while view:
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(process.args, timeout)
                try:
                    count = os.write(self.fd, view)
                    if count <= 0:
                        raise OSError("Child output stream closed")
                    view = view[count:]
                except BlockingIOError:
                    selector.select(min(0.05, max(0, deadline - time.monotonic())))

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def own_terminal_output(stream):
    fd = None
    try:
        if not stream.isatty():
            return None
        original = os.fstat(stream.fileno())
        fd = os.open(
            os.ttyname(stream.fileno()),
            os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC | os.O_NOFOLLOW,
        )
        opened = os.fstat(fd)
        if not stat.S_ISCHR(opened.st_mode) or opened.st_rdev != original.st_rdev:
            raise OSError("TTY identity changed")
        return NonBlockingOutput(fd, getattr(stream, "encoding", None) or "utf-8")
    except (AttributeError, OSError, ValueError):
        if fd is not None:
            os.close(fd)
        return None


def say(message):
    if PRESENTER is not None:
        PRESENTER.say(message)
    else:
        print(message, file=sys.stderr, flush=True)


PLAIN_MARKS = {"phase": "==", "ok": "OK", "note": "--", "warn": "!!", "fail": "XX"}


def short(path):
    """Display form only: the home directory as ~, everything else unchanged."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home) :] if text == home or text.startswith(home + os.sep) else text


def report(kind, message, *, detail=None, hint=None):
    """Structured status line; plain text when the presenter is absent or older."""
    method = getattr(PRESENTER, kind, None) if PRESENTER is not None else None
    if callable(method):
        if kind == "phase":
            method(message)
        elif hint:
            method(message, detail=detail, hint=hint)
        else:
            method(message, detail=detail)
        return
    text = f"{PLAIN_MARKS.get(kind, '--')} {message}" + (f" ({detail})" if detail else "")
    say(text + (f"\n   -> {hint}" if hint else ""))


DOCTOR_KINDS = {"ok": "ok", "warn": "warn", "fail": "fail", "info": "note"}


def final_check(args, release):
    """Read-only live doctor of the activated release; it never changes the result."""
    report("phase", "Abschlussprüfung")
    if getattr(args, "test_label", None):
        report(
            "note",
            "Host-wide checks skipped for the isolated service"
            if getattr(args, "language", "de") == "en"
            else "Hostweite Prüfungen beim isolierten Dienst ausgelassen",
        )
        return
    try:
        live = cli(release, args.config, "doctor", "--live", "--json", timeout=60)["live"]
        sections = live["sections"]
    except Exception as exc:  # noqa: BLE001 - shown, the installation stays complete
        report("note", "Abschlussprüfung nicht möglich", detail=str(exc)[:240])
        return
    for section in sections:
        entries = [e for e in section.get("items", []) if e.get("status") != "info"]
        problems = [e for e in entries if e.get("status") != "ok"]
        if not problems:
            count = len(entries)
            report("ok", section.get("title", "?"), detail=f"{count} Prüfungen in Ordnung")
            continue
        for entry in problems:
            # Login approval belongs in doctor. Skip it here without reporting a false OK.
            if (
                section.get("title") == "macOS · Autostart"
                and entry.get("status") == "warn"
                and entry.get("detail") == "Autostart braucht Freigabe"
            ):
                continue
            report(
                DOCTOR_KINDS.get(entry.get("status"), "note"),
                f"{section.get('title', '?')}: {entry.get('label', '?')}",
                detail=entry.get("detail") or None,
                hint=entry.get("hint") or None,
            )


def report_summary(title, rows, *, success=True):
    method = getattr(PRESENTER, "summary", None) if PRESENTER is not None else None
    if callable(method):
        method(title, rows=rows, success=success)
        return
    say(title + "".join(f"\n   {label}: {value}" for label, value in rows))


def _safe_failure_detail(error):
    """Keep useful bounded installer diagnostics without emitting credential values."""
    detail = " ".join(str(error).split())
    detail = re.sub(r"(?i)\b(?:bearer|basic)\s+[^\s,;]+", "[redacted authorization]", detail)
    detail = re.sub(
        r"(?i)([\"']?(?:access[_-]?token|refresh[_-]?token|token|secret|password|credential|api[_-]?key)[\"']?\s*[:=]\s*[\"']?)[^\s,;\"'}]+",
        r"\1[redacted]",
        detail,
    )
    return f"{type(error).__name__}: {detail[:400]}"


def report_heading(args):
    """Wordmark, then the action with version and source of what is being installed."""
    titles = {
        "install": "Installation",
        "prepare": "Vorbereitung",
        "rollback": "Rückweg",
    }
    if getattr(args, "language", "de") == "en":
        titles.update(prepare="Preparation", rollback="Restore previous version")
    title = "KiraBridge · " + titles.get(args.action, args.action)
    meta = ""
    try:
        manifest = json.loads((Path(args.bundle) / "release.json").read_text())
        meta = f"{manifest['version']} · {manifest['commit'][:7]}"
    except (TypeError, OSError, ValueError, KeyError):
        if getattr(args, "ref", None):
            meta = args.ref[:7]
    if PRESENTER is not None and callable(getattr(PRESENTER, "heading", None)):
        PRESENTER.begin()
        PRESENTER.finish()
        PRESENTER.heading(title, meta=meta)
        return
    say(title + (f"  {meta}" if meta else ""))


def presentation_error(message):
    if PRESENTER is not None:
        PRESENTER.error(message)
    else:
        print(message, file=sys.stderr, flush=True)


def begin_presentation(bundle, *, language="de", motion="auto"):
    global PRESENTER, OUTPUT_TARGET
    try:
        root = Path(bundle).resolve(strict=True)
        manifest = json.loads((root / "release.json").read_text())
        path = root / "installer/presentation.py"
        expected = manifest.get("files", {}).get("installer/presentation.py")
        if (
            not isinstance(expected, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected)
            or path.is_symlink()
            or not path.resolve(strict=True).is_relative_to(root)
        ):
            return
        verified = path.read_bytes()
        if hashlib.sha256(verified).hexdigest() != expected:
            return
        module = types.ModuleType("_kirabridge_installer_presentation")
        module.__file__ = str(path)
        exec(compile(verified, str(path), "exec"), module.__dict__)
        OUTPUT_TARGET = own_terminal_output(sys.stderr)
        PRESENTER = module.create_presentation(
            root, language=language, motion=motion, exclusive_output=OUTPUT_TARGET is not None
        )
        if PRESENTER is not None and OUTPUT_TARGET is not None:
            PRESENTER.graphic_stream = OUTPUT_TARGET
        elif OUTPUT_TARGET is not None:
            OUTPUT_TARGET.close()
            OUTPUT_TARGET = None
    except Exception:
        # Decoration is optional; the full package-integrity gate remains mandatory.
        PRESENTER = None
        if OUTPUT_TARGET is not None:
            OUTPUT_TARGET.close()
            OUTPUT_TARGET = None


def relay_child_output(process, timeout):
    """Own both child pipes; real output releases our frame area before forwarding."""
    deadline = time.monotonic() + timeout
    output_seen = False
    with selectors.DefaultSelector() as selector:
        for stream in (process.stdout, process.stderr):
            selector.register(stream, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, timeout)
            events = selector.select(min(0.05, remaining))
            if not events and not output_seen and PRESENTER is not None:
                PRESENTER.begin()
                PRESENTER.tick()
            for key, _ in events:
                data = os.read(key.fileobj.fileno(), 65536)
                if not data:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                if PRESENTER is not None:
                    # A partial graphic is discarded, never finalized across logs.
                    PRESENTER.cancel()
                output_seen = True
                prefix = getattr(PRESENTER, "output_prefix", "") if PRESENTER is not None else ""
                OUTPUT_TARGET.write_child(
                    prefix.encode(OUTPUT_TARGET.encoding) + data,
                    deadline,
                    process,
                    timeout,
                )
                if prefix:
                    PRESENTER.acknowledge_output_prefix()
        process.wait(timeout=max(0, deadline - time.monotonic()))


def require_visible_terminal(args):
    if not getattr(args, "require_visible_terminal", False):
        return
    path = Path(__file__).with_name("visible_terminal.py")
    if path.is_symlink():
        raise RuntimeError("Visible-terminal verifier symlink refused")
    verified = path.read_bytes()
    if args.bundle:
        manifest = json.loads((args.bundle / "release.json").read_text())
        expected = manifest.get("files", {}).get("installer/visible_terminal.py")
        if not expected or hashlib.sha256(verified).hexdigest() != expected:
            raise RuntimeError("Visible-terminal verifier missing or checksum changed")
    namespace = {"__name__": "kirabridge_visible_installer", "__file__": str(path)}
    exec(compile(verified, str(path), "exec"), namespace)
    args.visible_terminal_proof = namespace["confirm_visible_terminal"](
        getattr(args, "visible_terminal_proof", None)
    )


def run(argv, *, capture=False, timeout=600, **kwargs):
    if "env" not in kwargs:
        kwargs["env"] = {
            k: v
            for k, v in os.environ.items()
            if k not in {"PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"}
        }
    controlled = not capture and PRESENTER is not None and OUTPUT_TARGET is not None
    process = subprocess.Popen(
        [str(x) for x in argv],
        start_new_session=True,
        stdout=subprocess.PIPE if capture or controlled else None,
        stderr=subprocess.PIPE if capture or controlled else None,
        **kwargs,
    )
    try:
        if controlled:
            relay_child_output(process, timeout)
            stdout = None
        else:
            stdout, _ = process.communicate(timeout=timeout)
        if process.returncode:
            raise RuntimeError(f"command failed ({process.returncode}): {Path(str(argv[0])).name}")
        return stdout if capture else None
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
        raise
    finally:
        if controlled:
            for stream in (process.stdout, process.stderr):
                stream.close()


def private_dir(path):
    if path.is_symlink():
        raise RuntimeError(f"symlink directory refused: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(f"owner-only directory required, permissions not changed: {path}")


def atomic(
    path,
    data,
    mode=0o600,
    *,
    exact_mode=False,
    before_replace=None,
    no_replace=False,
    before_publish=None,
):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not no_replace and path.is_symlink():
        if before_replace is not None:
            before_replace()
        raise RuntimeError(f"symlink destination refused: {path}")
    temporary = path.with_name("." + path.name + "-" + uuid.uuid4().hex)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
    try:
        if exact_mode:
            # Bootstrap uses umask 077; native archive modes are explicit and pinned.
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode() if isinstance(data, str) else data)
            stream.flush()
            os.fsync(stream.fileno())
            if before_publish is not None:
                before_publish(os.fstat(stream.fileno()))
        if before_replace is not None:
            before_replace()
        if no_replace:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def jwrite(path, value):
    # The active receipt embeds the rollback chain. Indenting it grows
    # quadratically and can exceed the native launcher's 4 MiB read cap.
    if path.name in {"current.json", "transaction.json"}:
        atomic(path, json.dumps(value, separators=(",", ":")) + "\n")
    else:
        atomic(path, json.dumps(value, indent=2) + "\n")


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def settings(config):
    return tomllib.loads(config.read_text())


def state_file(config):
    return Path(settings(config)["data_dir"]).expanduser() / "bridge.sqlite3"


def _process_ancestry(pid=None):
    """Return the live caller and parent PIDs; fail closed if native ancestry is unreadable."""
    current = os.getpid() if pid is None else pid
    chain = set()
    for _ in range(64):
        if type(current) is not int or current <= 1 or current in chain:
            break
        chain.add(current)
        try:
            result = subprocess.run(
                ["ps", "-o", "ppid=", "-p", str(current)],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            break
        if result.returncode != 0:
            break
        try:
            parent = int(result.stdout.strip())
        except ValueError:
            break
        if parent <= 1 or parent == current:
            break
        current = parent
    return chain


def _current_tty():
    try:
        return os.ttyname(0)
    except (OSError, ValueError):
        return None


def _verified_terminal_task_id(db, *, environ=None, tty=None, process_ids=None, now=None):
    """Authenticate the one active visible-terminal task running this installer process.

    The ID is carried only by the Core-generated one-shot terminal runner. It is not
    sufficient by itself: the current durable task row, lease, RUNNING event, exact
    terminal pane/PID/TTY, and live OS process ancestry must all agree.
    """
    environ = os.environ if environ is None else environ
    task_id = environ.get(ACTIVE_TERMINAL_TASK_ENV)
    task_principal = environ.get(ACTIVE_TERMINAL_PRINCIPAL_ENV)
    if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
        return None
    if not isinstance(task_principal, str) or not task_principal or len(task_principal) > 128:
        return None
    if any(character in task_id or character in task_principal for character in "\x00\r\n"):
        return None
    if tty is None:
        tty = _current_tty()
        if tty is None:
            return None
    if process_ids is None:
        process_ids = _process_ancestry()
    if now is None:
        now = time.time()
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        required = {
            "id",
            "principal",
            "operation",
            "state",
            "args",
            "evidence",
            "lease_owner",
            "lease_until",
        }
        if not required.issubset(columns):
            return None
        row = db.execute(
            "SELECT id,principal,operation,state,args,evidence,lease_owner,lease_until "
            "FROM tasks WHERE id=?",
            (task_id,),
        ).fetchone()
        if (
            row is None
            or row[0] != task_id
            or row[1] != task_principal
            or row[2] != "terminal.visible"
            or row[3] != "running"
            or not isinstance(row[6], str)
            or not row[6]
            or type(row[7]) not in {int, float}
            or not math.isfinite(row[7])
            or row[7] <= now
        ):
            return None
        args, evidence = json.loads(row[4]), json.loads(row[5])
        if not isinstance(args, dict) or not isinstance(evidence, dict):
            return None
        pane_id, expected_pid, expected_tty = (
            evidence.get("pane_id"),
            evidence.get("expected_pid"),
            evidence.get("tty"),
        )
        route = evidence.get("execution_route")
        mac_pane_match = (
            re.fullmatch(r"terminal:[0-9]+:(ttys[0-9]+)", pane_id)
            if isinstance(pane_id, str)
            else None
        )
        linux_pane_match = (
            re.fullmatch(r"linux:([0-9]+)", pane_id) if isinstance(pane_id, str) else None
        )
        expected_pid_valid = type(expected_pid) is int and expected_pid > 1
        mac_identity = (
            route == "visible_terminal"
            and expected_pid_valid
            and mac_pane_match is not None
            and isinstance(expected_tty, str)
            and os.path.basename(expected_tty) == mac_pane_match.group(1)
            and expected_pid in process_ids
        )
        linux_identity = (
            route == "linux_owned_pty"
            and expected_pid_valid
            and linux_pane_match is not None
            and int(linux_pane_match.group(1)) == expected_pid
            and expected_pid == os.getpid()
            and expected_pid in process_ids
            and isinstance(expected_tty, str)
            and re.fullmatch(r"/dev/pts/[0-9]+", expected_tty) is not None
        )
        if (
            not expected_pid_valid
            or not isinstance(expected_tty, str)
            or tty != expected_tty
            or not (mac_identity or linux_identity)
            or args.get("pane_id") not in (None, pane_id)
            or args.get("expected_pid") not in (None, expected_pid)
        ):
            return None
        event = db.execute(
            "SELECT evidence FROM events WHERE task_id=? AND state='running' "
            "ORDER BY seq DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if event is None or json.loads(event[0]) != evidence:
            return None
    except (sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
        return None
    return task_id


def _native_cli_launch_is_live(args, evidence):
    """Recognize a native agent process independent of the Bridge service lifetime."""
    if sys.platform != "darwin" or not isinstance(args, dict) or not isinstance(evidence, dict):
        return False
    argv = args.get("argv")
    shell = evidence.get("expected_pid")
    tty = evidence.get("tty")
    pane = evidence.get("pane_id")
    if (
        evidence.get("evidence_type") != "visible_command_posted"
        or evidence.get("execution_route") != "visible_terminal"
        or type(shell) is not int
        or shell <= 1
        or not isinstance(tty, str)
        or not re.fullmatch(r"/dev/ttys[0-9]+", tty)
        or not isinstance(pane, str)
        or not re.fullmatch(r"terminal:[0-9]+:" + re.escape(os.path.basename(tty)), pane)
        or args.get("pane_id") != pane
        or args.get("expected_pid") != shell
        or not isinstance(argv, list)
        or not argv
        or not isinstance(argv[0], str)
        or not os.path.isabs(argv[0])
        or Path(argv[0]).name not in {"claude", "codex", "grok", "opencode", "qwen", "gemini"}
        or not isinstance(evidence.get("shell_identity"), str)
    ):
        return False
    try:
        env = dict(os.environ, LC_ALL="C", LANG="C")
        identity = subprocess.run(
            ["/bin/ps", "-p", str(shell), "-o", "uid=", "-o", "tty=", "-o", "lstart="],
            check=True,
            text=True,
            capture_output=True,
            timeout=3,
            env=env,
        ).stdout.split()
        if identity != evidence["shell_identity"].split() or identity[:2] != [
            str(os.getuid()),
            os.path.basename(tty),
        ]:
            return False
        rows = subprocess.run(
            ["/bin/ps", "-axo", "pid=,ppid=,uid=,tty=,comm="],
            check=True,
            text=True,
            capture_output=True,
            timeout=3,
            env=env,
        ).stdout.splitlines()
        processes = {}
        for line in rows:
            fields = line.strip().split(None, 4)
            if len(fields) == 5 and fields[2:4] == identity[:2]:
                processes[int(fields[0])] = (int(fields[1]), fields[4])
        target = os.path.realpath(argv[0])
        matches = []
        for pid, (parent, executable) in processes.items():
            if pid == shell or not os.path.isabs(executable):
                continue
            if os.path.realpath(executable) != target:
                continue
            seen = {pid}
            while parent in processes and parent not in seen:
                if parent == shell:
                    matches.append(pid)
                    break
                seen.add(parent)
                parent = processes[parent][0]
        if len(matches) != 1:
            return False
        # The agent is an actual descendant of the exact native terminal shell.
        # It is not a Bridge-owned subprocess; restarting Bridge does not stop it.
        final_identity = subprocess.run(
            ["/bin/ps", "-p", str(shell), "-o", "uid=", "-o", "tty=", "-o", "lstart="],
            check=True,
            text=True,
            capture_output=True,
            timeout=3,
            env=env,
        ).stdout.split()
        return final_identity == identity
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _verified_persistent_cli_tasks(db):
    """Exclude only proven live interactive launches, never a generic terminal command."""
    if sys.platform != "darwin":
        return []
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        required = {
            "id",
            "principal",
            "operation",
            "state",
            "args",
            "evidence",
            "lease_owner",
            "lease_until",
        }
        if not required.issubset(columns):
            return []
        rows = db.execute(
            "SELECT id, principal, args, evidence, lease_owner, lease_until FROM tasks "
            "WHERE operation='terminal.visible' AND state='running'"
        ).fetchall()
        found = []
        for task_id, principal, raw_args, raw_evidence, owner, lease in rows:
            if (
                not principal
                or not owner
                or type(lease) not in (int, float)
                or not math.isfinite(lease)
                or lease <= time.time()
            ):
                continue
            try:
                args, evidence = json.loads(raw_args), json.loads(raw_evidence)
                event = db.execute(
                    "SELECT evidence FROM events WHERE task_id=? AND state='running' "
                    "ORDER BY seq DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
                if (
                    event
                    and json.loads(event[0]) == evidence
                    and _native_cli_launch_is_live(args, evidence)
                ):
                    found.append(task_id)
            except (TypeError, ValueError):
                continue
        return found
    except sqlite3.Error:
        return []


IDLE_GUARD_TIMEOUT = 30
LOCK_RETRY_SECONDS = 600


def _locked(error):
    return isinstance(error, sqlite3.OperationalError) and "database is locked" in str(error)


def _guard_connection(path, retry_seconds):
    """Writer reservation; a busy database is waited for again, never given up early."""
    deadline = time.monotonic() + retry_seconds
    while True:
        db = sqlite3.connect(
            f"file:{path}?mode=rw", uri=True, isolation_level=None, timeout=IDLE_GUARD_TIMEOUT
        )
        try:
            db.execute("BEGIN IMMEDIATE")
            return db
        except sqlite3.OperationalError as error:
            db.close()
            if not _locked(error) or time.monotonic() >= deadline:
                raise
            report(
                "note",
                "Datenbank gerade belegt",
                detail=f"Erneuter Versuch mit {IDLE_GUARD_TIMEOUT} s Wartezeit",
            )
            time.sleep(1)


@contextlib.contextmanager
def idle_guard(config, *, retry_seconds=0):
    path = state_file(config)
    if not path.exists():
        yield None
        return
    db = _guard_connection(path, retry_seconds)
    try:
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        current_task_id = _verified_terminal_task_id(db)
        persistent_cli = _verified_persistent_cli_tasks(db) if "tasks" in tables else []
        excluded_tasks = sorted(
            set(persistent_cli + ([current_task_id] if current_task_id else []))
        )
        tasks = (
            db.execute(
                "select count(*) from tasks "
                "where state in ('created','queued','accepted','running')"
                + (
                    " and id not in (" + ",".join("?" for _ in excluded_tasks) + ")"
                    if excluded_tasks
                    else ""
                ),
                excluded_tasks,
            ).fetchone()[0]
            if "tasks" in tables
            else 0
        )
        if persistent_cli:
            report(
                "ok",
                "Eigenständige CLI-Sitzungen bleiben geöffnet",
                detail=f"{len(persistent_cli)} nachgewiesene native Agentenstarts",
            )
        # Queued jobs with an unresolved (unknown) handoff or a withdrawal are
        # dead reservations: reported, never blocking. Nothing is changed.
        dead = []
        if "queue_holds" in tables:
            dead.append(
                "select 1 from queue_holds h "
                "where h.queue_id='messages' and h.item_id=message_jobs.message_id"
            )
        if "queue_withdrawals" in tables:
            dead.append(
                "select 1 from queue_withdrawals w "
                "where w.queue_id='messages' and w.item_id=message_jobs.message_id"
            )
        if "visible_handoffs" in tables:
            dead.append(
                "select 1 from visible_handoffs v "
                "where v.state='unknown' and v.message_id=message_jobs.message_id "
                "and not exists (select 1 from visible_handoffs a "
                "where a.message_id=v.message_id and a.state in "
                "('planned','inserting','inserted','submitting','return_sent','sent','confirmed'))"
            )
        has_evidence = "evidence" in {r[1] for r in db.execute("pragma table_info(message_jobs)")}
        if "visible_handoffs" in tables and has_evidence:
            # Jobs often link to the handoff only through their evidence
            # (observation.handoff_id), whose message_id differs from the job's.
            dead.append(
                "select 1 from visible_handoffs v "
                "where v.state='unknown' and v.id=json_extract("
                "case when json_valid(message_jobs.evidence) then message_jobs.evidence "
                "else '{}' end,'$.observation.handoff_id') "
                "and not exists (select 1 from visible_handoffs a "
                "where a.message_id=v.message_id and a.state in "
                "('planned','inserting','inserted','submitting','return_sent','sent',"
                "'confirmed'))"
            )
        if has_evidence:
            # The receiver fails a job itself once its stored retry deadline has
            # passed; without any terminal input that is no delivery in progress.
            dead.append(
                "select 1 where json_valid(message_jobs.evidence) "
                "and json_extract(message_jobs.evidence,'$.terminal_input_attempted')=0 "
                "and json_extract(message_jobs.evidence,'$.receiver_retry.deadline')"
                " <= cast(strftime('%s','now') as real)"
            )
        skipped = []
        jobs = 0
        if "message_jobs" in tables:
            where = "state in ('queued','running')"
            if dead:
                is_dead = " or ".join(f"exists ({d})" for d in dead)
                skipped = [
                    r[0]
                    for r in db.execute(
                        f"select message_id from message_jobs where state='queued' and ({is_dead})"
                    )
                ]
                where += f" and (state='running' or not ({is_dead}))"
            jobs = db.execute("select count(*) from message_jobs where " + where).fetchone()[0]
        team_work = (
            db.execute(
                "select count(*) from team_work where state in "
                "('queued','dispatching','created','accepted','running','processing_result')"
            ).fetchone()[0]
            if "team_work" in tables
            else 0
        )
        if tasks or jobs or team_work:
            raise RuntimeError(
                f"BUSY: {tasks} tasks, {jobs} receiver jobs, {team_work} team jobs. "
                "Nothing switched."
            )
        if skipped:
            report(
                "warn",
                f"{len(skipped)} unbekannte Reservierung(en) übersprungen: "
                + ", ".join(skipped[:10])
                + (f" +{len(skipped) - 10} weitere" if len(skipped) > 10 else "")
                + "; kein Neuversand",
            )
        report(
            "ok",
            "Keine laufende Arbeit",
            detail="Unter Schreibsperre geprüft: 0 Aufträge, 0 Empfängerjobs",
        )
        yield db
    finally:
        db.rollback()
        db.close()


def python(release):
    """Prefer the macOS bundle venv, then a Linux source-tree venv."""
    for relative in (
        "source/.venv/bin/python",
        "source/.venv/bin/python3",
        ".venv/bin/python",
        ".venv/bin/python3",
    ):
        candidate = release / relative
        # uv venv executables normally link to its managed Python installation.
        # Package import containment is verified separately by release_source().
        if candidate.is_file():
            return candidate
    return release / "source/.venv/bin/python"


def release_venv(release):
    for relative in ("source/.venv", ".venv"):
        candidate = release / relative
        if candidate.is_symlink():
            raise RuntimeError("Target runtime imports a package outside its release")
        if candidate.is_dir():
            return candidate.resolve(strict=True)
    raise RuntimeError("Target runtime imports a package outside its release")


def cli(release, config, *args, timeout=30):
    return json.loads(
        run(
            [python(release), "-m", "kirabridge.cli", "--config", config, *args],
            capture=True,
            timeout=timeout,
        )
    )


def wait_previous_health(release, config, *, seconds=120):
    """Wait briefly for authenticated, read-only status before switching a service."""
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            health = cli(release, config, "service", "status", timeout=min(30, remaining))
            if isinstance(health, dict) and isinstance(health.get("version"), str):
                return health
        except (RuntimeError, subprocess.TimeoutExpired, ValueError):
            pass
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.5, remaining))
    raise RuntimeError("Existing service health unavailable; no switch")


def bundle_member(root, name):
    if not isinstance(name, str):
        raise RuntimeError("Unsafe bundle member")
    relative = Path(name)
    if (
        not relative.parts
        or relative.is_absolute()
        or ".." in relative.parts
        or relative.as_posix() != name
    ):
        raise RuntimeError("Unsafe bundle member")
    current = root
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise RuntimeError("Unsafe bundle member symlink")
    if not current.is_file() or not stat.S_ISREG(current.stat().st_mode):
        raise RuntimeError("Unsafe bundle member type")
    return current


def native_contract(root, manifest, commit, version):
    """Manifest-verified regular files; legacy single-app releases remain valid."""
    entries = {
        name: value for name, value in manifest["files"].items() if name.startswith("native/")
    }
    descriptor = manifest.get("native_app")
    native_apps = manifest.get("native_apps")
    if descriptor is None:
        if (
            manifest.get("native_app_required")
            or manifest.get("native_apps_required")
            or native_apps is not None
            or entries
            or manifest.get("file_modes")
            or "payload/src/kirabridge/platform_adapters/macos/system_transport.py"
            in manifest["files"]
        ):
            raise RuntimeError("Required native app descriptor is missing")
        return None
    if (
        not isinstance(descriptor, dict)
        or descriptor.get("schema") != "kirabridge.native-app.v1"
        or descriptor.get("path") != "native/KiraBridge.app"
        or type(descriptor.get("protocol")) is not int
        or descriptor.get("protocol") != 1
        or descriptor.get("source_commit") != commit
        or descriptor.get("signing") != "ad-hoc"
        or descriptor.get("architecture") not in {"x86_64", "arm64"}
        or not isinstance(descriptor.get("binary_sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", descriptor["binary_sha256"])
        or manifest.get("native_app_required") is not True
    ):
        raise RuntimeError("Native app descriptor identity is invalid")
    if (
        manifest.get("platforms", ["Darwin-" + descriptor["architecture"]])
        != ["Darwin-" + descriptor["architecture"]]
        or sys.platform == "darwin"
        and descriptor["architecture"] != platform.machine()
    ):
        raise RuntimeError("Native app architecture does not match this host")

    expected = {
        "kirabridge": ("native/KiraBridge.app", "de.netzwerkpunkt.kirabridge", "KiraBridge"),
        "kiros": ("native/KirOS.app", "de.netzwerkpunkt.kiros", "KirOS"),
    }
    if native_apps is None:
        if manifest.get("native_apps_required"):
            raise RuntimeError("Required standalone KirOS app descriptor is missing")
        app_descriptors = {
            "kirabridge": {
                **descriptor,
                "bundle_id": expected["kirabridge"][1],
                "executable": expected["kirabridge"][2],
            }
        }
    else:
        if (
            manifest.get("native_apps_required") is not True
            or not isinstance(native_apps, dict)
            or set(native_apps) != set(expected)
        ):
            raise RuntimeError("Native app set identity is invalid")
        expected_primary = {
            **descriptor,
            "bundle_id": expected["kirabridge"][1],
            "executable": expected["kirabridge"][2],
        }
        if native_apps.get("kirabridge") != expected_primary:
            raise RuntimeError("Primary native app set descriptor differs")
        app_descriptors = native_apps
    for app_id, app_descriptor in app_descriptors.items():
        bundle_path, bundle_id, executable = expected[app_id]
        descriptor_keys = {
            "schema",
            "path",
            "bundle_id",
            "executable",
            "source_commit",
            "binary_sha256",
            "signing",
            "architecture",
        }
        if app_id == "kirabridge":
            descriptor_keys.add("protocol")
        if (
            not isinstance(app_descriptor, dict)
            or set(app_descriptor) != descriptor_keys
            or app_descriptor.get("schema") != "kirabridge.native-app.v1"
            or app_descriptor.get("path") != bundle_path
            or app_descriptor.get("bundle_id") != bundle_id
            or app_descriptor.get("executable") != executable
            or app_descriptor.get("source_commit") != commit
            or app_descriptor.get("signing") != "ad-hoc"
            or app_descriptor.get("architecture") != descriptor["architecture"]
            or not isinstance(app_descriptor.get("binary_sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", app_descriptor["binary_sha256"])
            or (app_id == "kirabridge" and app_descriptor.get("protocol") != 1)
        ):
            raise RuntimeError(f"Native {app_id} app descriptor identity is invalid")

    if not entries or len(entries) > 2000:
        raise RuntimeError("Native app file inventory is incomplete")
    prefixes = tuple(app["path"] + "/" for app in app_descriptors.values())
    if any(not name.startswith(prefixes) for name in entries):
        raise RuntimeError("Native app file belongs to an undeclared bundle")
    modes = manifest.get("file_modes")
    if not isinstance(modes, dict) or set(modes) != set(entries):
        raise RuntimeError("Native app file modes are incomplete")
    actual = set()
    native = root / "native"
    if native.is_symlink() or not native.is_dir():
        raise RuntimeError("Unsafe native app directory")
    for path in native.rglob("*"):
        if path.is_symlink():
            raise RuntimeError("Unsafe native app symlink")
        if path.is_dir():
            continue
        actual.add(path.relative_to(root).as_posix())
    if actual != set(entries):
        raise RuntimeError("Native app has unlisted or missing members")
    totals = {app_id: 0 for app_id in app_descriptors}
    counts = {app_id: 0 for app_id in app_descriptors}
    for name in entries:
        app_id = next(
            key for key, app in app_descriptors.items() if name.startswith(app["path"] + "/")
        )
        path = bundle_member(root, name)
        mode = modes[name]
        if (
            type(mode) is not int
            or mode not in {0o644, 0o755}
            or stat.S_IMODE(path.stat().st_mode) != mode
        ):
            raise RuntimeError("Native app file mode mismatch")
        size = path.stat().st_size
        totals[app_id] += size
        counts[app_id] += 1
        if size > 32 * 1024 * 1024 or totals[app_id] > 64 * 1024 * 1024 or counts[app_id] > 1000:
            raise RuntimeError(f"Native {app_id} app exceeds package limits")
        if sha(path) != entries[name]:
            raise RuntimeError("Native app checksum mismatch")
    for app_id, app_descriptor in app_descriptors.items():
        prefix = app_descriptor["path"] + "/"
        binary = prefix + "Contents/MacOS/" + app_descriptor["executable"]
        required = {
            prefix + "Contents/Info.plist",
            binary,
            prefix + "Contents/_CodeSignature/CodeResources",
        }
        if (
            not required.issubset(entries)
            or modes[binary] != 0o755
            or entries[binary] != app_descriptor["binary_sha256"]
        ):
            raise RuntimeError(f"Native {app_id} app files are incomplete or unpinned")
        info = plistlib.loads(bundle_member(root, prefix + "Contents/Info.plist").read_bytes())
        if (
            info.get("CFBundleIdentifier") != app_descriptor["bundle_id"]
            or info.get("CFBundleExecutable") != app_descriptor["executable"]
            or info.get("KiraBridgeSourceCommit") != commit
            or info.get("KiraBridgeVersion") != version
        ):
            raise RuntimeError(f"Native {app_id} app plist identity mismatch")
        if app_id == "kirabridge" and (
            type(info.get("KiraBridgeSystemProtocol")) is not int
            or info.get("KiraBridgeSystemProtocol") != 1
        ):
            raise RuntimeError("Native KiraBridge system protocol mismatch")
        if app_id == "kiros" and any(
            key in info
            for key in (
                "KiraBridgeSystemProtocol",
                "KiraBridgeKeyboardProtocol",
                "KiraBridgeMouseProtocol",
                "KiraBridgeFamilyWindowProtocol",
            )
        ):
            raise RuntimeError("Standalone KirOS has KiraBridge-only protocols")
        with bundle_member(root, binary).open("rb") as stream:
            header = stream.read(32)
        architecture = {0x01000007: "x86_64", 0x0100000C: "arm64"}.get(
            int.from_bytes(header[4:8], "little")
        )
        if (
            len(header) != 32
            or header[:4] != b"\xcf\xfa\xed\xfe"
            or int.from_bytes(header[12:16], "little") != 2
            or architecture != app_descriptor["architecture"]
        ):
            raise RuntimeError(f"Native {app_id} Mach-O architecture differs from descriptor")
    result = {
        "native_app_required": True,
        "native_app": descriptor,
        "files": entries,
        "file_modes": modes,
    }
    if native_apps is not None:
        result.update(native_apps=native_apps, native_apps_required=True)
    return result


def copy_native(root, destination, contract):
    """Copy verified bytes once; never execute the app or modify user Applications."""
    private_dir(destination)
    (destination / "native").mkdir(mode=0o700)
    for name, expected in contract["files"].items():
        source = bundle_member(root, name)
        if not name.startswith(("native/KiraBridge.app/", "native/KirOS.app/")):
            raise RuntimeError("Unexpected native app member")
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size > 32 * 1024 * 1024:
                raise RuntimeError("Unsafe native app source")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(32 * 1024 * 1024 + 1)
            after = os.fstat(fd)
            if (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ) or hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError("Native app changed during verified copy")
        finally:
            os.close(fd)
        target = destination / name
        mode = contract["file_modes"][name]
        atomic(target, data, mode, exact_mode=True, no_replace=True)
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != mode
        ):
            raise RuntimeError("Native app copy has unexpected ownership or mode")


def prepare_bundle(args):
    report("phase", "Paket prüfen")
    bundle = args.bundle.resolve()
    manifest = json.loads((bundle / "release.json").read_text())
    ref, version = manifest["commit"], manifest["version"]
    if not re.fullmatch("[a-f0-9]{40}", ref):
        raise RuntimeError("Invalid bundle commit")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version):
        raise RuntimeError("Invalid bundle version")
    if not isinstance(manifest.get("files"), dict):
        raise RuntimeError("Invalid bundle checksum declaration")
    for name, expected in manifest["files"].items():
        path = bundle_member(bundle, name)
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise RuntimeError("Invalid bundle checksum declaration")
        if sha(path) != expected:
            raise RuntimeError(f"Bundle checksum mismatch: {name}")
    wheel_name = manifest.get("wheel")
    if (
        not isinstance(wheel_name, str)
        or wheel_name not in manifest["files"]
        or not wheel_name.endswith(".whl")
    ):
        raise RuntimeError("Bundle wheel must be a checksum-pinned member")
    wheel = bundle_member(bundle, wheel_name)
    native = native_contract(bundle, manifest, ref, version)
    report(
        "ok",
        "Prüfsummen stimmen",
        detail=f"{len(manifest['files'])} Dateien · Version {version} · Quelle {ref[:12]}",
    )
    library = threaddesk_library(args, bundle, manifest)
    kiros, kiros_wheel = bundled_kiros(bundle, manifest)
    tollgate, tollgate_wheel = bundled_wheel(bundle, manifest, "tollgate")
    releases = args.prefix / "releases"
    private_dir(releases)
    destination = releases / (version + "-" + ref[:12])
    if destination.is_symlink():
        raise RuntimeError("Existing release symlink refused; preserved")
    if destination.exists():
        saved = json.loads((destination / "release.json").read_text())
        if saved["commit"] != ref or cli_version(destination) != version:
            raise RuntimeError("Existing release identity differs; preserved")
        if native is not None:
            if any(saved.get(key) != value for key, value in native.items()):
                raise RuntimeError("Existing native release identity differs; preserved")
            native_contract(destination, saved, ref, version)
        if saved.get("threaddesk") != library:
            raise RuntimeError("Existing release ThreadDesk library differs; preserved")
        if saved.get("kiros") != kiros:
            raise RuntimeError("Existing release KirOS differs; preserved")
        if (saved.get("tollgate") or {}).get("commit") != tollgate:
            raise RuntimeError("Existing release TollGate differs; preserved")
        if library:
            check_threaddesk_pdf(destination)
        report("ok", "Diese Version ist bereits vorbereitet", detail=short(destination))
        return destination
    uv = shutil.which("uv")
    if not uv or run([uv, "--version"], capture=True).decode().split()[:2] != ["uv", "0.11.6"]:
        raise RuntimeError("uv 0.11.6 is required")
    private_dir(destination)
    try:
        shutil.copytree(bundle / "payload", destination / "source")
        if native is not None:
            copy_native(bundle, destination, native)
            native_contract(destination, {**manifest, **native}, ref, version)
            app_descriptors = native.get("native_apps") or {"kirabridge": native["native_app"]}
            for app in app_descriptors.values():
                run(
                    [
                        "/usr/bin/codesign",
                        "--verify",
                        "--deep",
                        "--strict",
                        destination / app["path"],
                    ],
                    capture=True,
                    timeout=30,
                )
        source = destination / "source"
        run(
            [
                uv,
                "sync",
                "--project",
                source,
                "--locked",
                "--no-dev",
                *(
                    ["--group", "desktop"]
                    if (source / "pyproject.toml").is_file()
                    and "desktop"
                    in tomllib.loads((source / "pyproject.toml").read_text()).get(
                        "dependency-groups", {}
                    )
                    else []
                ),
                "--no-install-project",
                "--no-build",
                "--quiet",
                "--python",
                sys.executable,
                "--cache-dir",
                args.cache_dir,
            ]
        )
        run(
            [
                uv,
                "pip",
                "install",
                "--quiet",
                "--python",
                python(destination),
                "--no-deps",
                "--cache-dir",
                args.cache_dir,
                wheel,
            ]
        )
        if cli_version(destination) != version:
            raise RuntimeError("Installed wheel version mismatch")
        if library:
            check_threaddesk_pdf(destination)
        if kiros:
            # Same venv, one update: kirabridge is already installed, so --no-deps.
            run(
                [
                    uv,
                    "pip",
                    "install",
                    "--quiet",
                    "--python",
                    python(destination),
                    "--no-deps",
                    "--cache-dir",
                    args.cache_dir,
                    kiros_wheel,
                ]
            )
            kiros_smoke(destination)
            launcher = bundle_member(destination, "source/.venv/bin/kiros")
            kiros_launcher_digest = sha(launcher)
            report("ok", "KirOS eingerichtet", detail=f"Befehl kiros · Quelle {kiros[:12]}")
        tollgate_record = None
        if tollgate:
            run(
                [
                    uv,
                    "pip",
                    "install",
                    "--quiet",
                    "--python",
                    python(destination),
                    "--no-deps",
                    "--cache-dir",
                    args.cache_dir,
                    tollgate_wheel,
                ]
            )
            tollgate_record = {
                "commit": tollgate,
                "package_sha256": tollgate_fingerprint(destination),
            }
            report(
                "ok",
                "Lokale TollGate-Budgetprüfung und Kostenbuch eingerichtet",
                detail=f"Quelle {tollgate[:12]} · Der Webserver wird separat eingerichtet.",
            )
        jwrite(
            destination / "release.json",
            {
                "version": version,
                "commit": ref,
                "source_commit": ref,
                "lock_sha256": sha(source / "uv.lock"),
                **(native or {}),
                **({"threaddesk": library} if library else {}),
                **(
                    {
                        "kiros": kiros,
                        "kiros_launcher_sha256": kiros_launcher_digest,
                    }
                    if kiros
                    else {}
                ),
                **({"tollgate": tollgate_record} if tollgate_record else {}),
            },
        )
    except BaseException:
        shutil.rmtree(destination)
        raise
    report(
        "ok",
        "Laufzeit eingerichtet",
        detail=f"{short(destination)} · bisherige Installation unverändert",
    )
    return destination


def prepare_linux_kiros(root, bundle, manifest, saved, expected, uv):
    """Verify the package pin and prepare only the CLI in the Linux release venv."""
    package = json.loads(bundle_member(bundle, "release.json").read_text())
    if (
        not isinstance(package, dict)
        or package.get("platform") != "Linux-x86_64"
        or package.get("gui_parity") is not False
        or "tollgate" in package
        or "native_apps" in package
        or "threaddesk" in package
        or not isinstance(package.get("files"), dict)
        or any(package.get(key) != manifest[key] for key in manifest)
        or python(root).parent != root / ".venv/bin"
        or (root / ".venv").is_symlink()
        or (root / ".venv/bin").is_symlink()
    ):
        raise RuntimeError("Linux package and prepared runtime differ")
    if saved is not None and any(saved.get(key) != value for key, value in manifest.items()):
        raise RuntimeError("Existing Linux release receipt differs")
    files = package["files"]

    def verified_payload(name):
        member = "payload/" + name
        source = bundle_member(bundle, member)
        installed = bundle_member(root, name)
        if (
            not source.stat().st_size
            or sha(source) != files.get(member)
            or sha(installed) != files[member]
        ):
            raise RuntimeError("Linux payload mismatch: " + name)
        return installed

    for name in ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"):
        verified_payload("integrations/chat-events/" + name)
    versions = json.loads(verified_payload("src/kirabridge/release-versions.json").read_text())
    if (
        versions.get("version") != manifest["version"]
        or versions.get("schema") != "kirabridge.release-versions.v1"
        or versions.get("repositories", {}).get("KIROS") != expected
    ):
        raise RuntimeError("Linux source pin mismatch")
    verified_payload("pyproject.toml")
    locked = tomllib.loads(verified_payload("uv.lock").read_text())["package"]
    pdf = [item["version"] for item in locked if item["name"] == "pypdf"]
    if (
        len(pdf) != 1
        or run([python(root), "-I", "-c", "import pypdf;print(pypdf.__version__)"], capture=True)
        .decode()
        .strip()
        != pdf[0]
    ):
        raise RuntimeError("Linux PDF runtime mismatch")
    pin, wheel = bundled_kiros(bundle, package)
    if not pin or pin == "0" * 40 or pin != expected:
        raise RuntimeError("Linux KirOS pin missing or mismatched")
    wheel_digest = package["files"][package["kiros"]["wheel"]]
    if {name for name in files if name.endswith(".whl")} != {package["kiros"]["wheel"]} or set(
        (bundle / "kiros").glob("*.whl")
    ) != {wheel}:
        raise RuntimeError("Unexpected Linux wheel inventory")
    if not wheel.stat().st_size or sha(wheel) != wheel_digest:
        raise RuntimeError("Linux KirOS wheel checksum mismatch")
    receipt = {"kiros": pin, "kiros_wheel_sha256": wheel_digest}
    if saved is None:
        if not uv or os.path.lexists(root / ".venv/bin/kiros"):
            raise RuntimeError("Missing Linux KirOS bootstrap or receipt")
        run(
            [
                uv,
                "pip",
                "install",
                "--offline",
                "--no-deps",
                "--reinstall",
                "--python",
                python(root),
                wheel,
            ]
        )
    elif any(saved.get(key) != value for key, value in receipt.items()):
        raise RuntimeError("Existing Linux KirOS differs; preserved")
    launcher = bundle_member(root, ".venv/bin/kiros")
    receipt["kiros_launcher_sha256"] = sha(launcher)
    if saved is not None and saved.get("kiros_launcher_sha256") != receipt["kiros_launcher_sha256"]:
        raise RuntimeError("Existing Linux KirOS launcher differs; preserved")
    kiros_smoke(root)
    return receipt


def adopt_release(args):
    """Use a runtime already prepared by install.sh. Do not download or rebuild it."""
    supplied = args.release_root.expanduser()
    if supplied.is_symlink():
        raise RuntimeError("Symlink release root refused")
    root = supplied.resolve()
    runtime = python(root)
    if not runtime.is_file():
        raise RuntimeError("Prepared release runtime is missing")
    pin_path = root / ".kirabridge-source"
    if not pin_path.is_file() or pin_path.is_symlink():
        raise RuntimeError("Release source pin missing")
    ref = pin_path.read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}", ref):
        raise RuntimeError("Invalid release source pin")
    version = (
        run(
            [str(runtime), "-I", "-c", "import kirabridge;print(kirabridge.__version__)"],
            capture=True,
        )
        .decode()
        .strip()
    )
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version):
        raise RuntimeError("Unsupported release version")
    manifest = {
        "version": version,
        "commit": ref,
        "source_commit": ref,
        "role": "linux-server",
        "service": "systemd-user",
        "desktop_gui": "unavailable",
        "gui_parity": False,
    }
    manifest_path = root / "release.json"
    saved = None
    if manifest_path.is_symlink():
        raise RuntimeError("Symlink release manifest refused")
    if manifest_path.exists():
        saved = json.loads(manifest_path.read_text())
        if (
            not isinstance(saved, dict)
            or saved.get("commit") != ref
            or saved.get("version") != version
            or ("source_commit" in saved and saved["source_commit"] != ref)
        ):
            raise RuntimeError("Existing release identity differs; preserved")
    expected = getattr(args, "linux_kiros", None)
    uv = getattr(args, "linux_uv", None)
    # A later install --release-root can reuse a prepared release without uv.
    # A legacy source without the Family manifest may still have no KirOS.
    bundle = Path(__file__).resolve().parents[1]
    declared = bundle / "release.json"
    if (
        expected
        or uv
        or os.path.lexists(root / "src/kirabridge/release-versions.json")
        or (
            declared.is_file()
            and json.loads(bundle_member(bundle, "release.json").read_text()).get("commit") == ref
            and (bundle / "payload/src/kirabridge/release-versions.json").is_file()
        )
        or (saved and "kiros" in saved)
    ):
        if not expected and not uv and saved:
            expected = saved.get("kiros")
        if not expected or (saved is None and not uv):
            raise RuntimeError("Missing Linux KirOS bootstrap or receipt")
        manifest.update(prepare_linux_kiros(root, bundle, manifest, saved, expected, uv))
    if saved is None:
        jwrite(manifest_path, manifest)
    return root


def prepare(args):
    if getattr(args, "release_root", None):
        return adopt_release(args)
    if getattr(args, "bundle", None):
        return prepare_bundle(args)
    ref = args.ref
    if not re.fullmatch("[a-f0-9]{40}", ref or ""):
        raise RuntimeError("--ref must be an exact 40-character Git commit SHA")
    actual = (
        run(["git", "-C", args.repo, "rev-parse", ref + "^{commit}"], capture=True).decode().strip()
    )
    if actual != ref:
        raise RuntimeError("Git commit mismatch")
    project = tomllib.loads(
        run(["git", "-C", args.repo, "show", ref + ":pyproject.toml"], capture=True).decode()
    )
    version = project["project"]["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version):
        raise RuntimeError("Unsupported release version")
    if (
        sys.platform == "darwin"
        and run(
            [
                "git",
                "-C",
                args.repo,
                "ls-tree",
                "--name-only",
                ref,
                "src/kirabridge/platform_adapters/macos/system_transport.py",
            ],
            capture=True,
        ).strip()
    ):
        raise RuntimeError(
            "This macOS revision requires its signed native runtime; "
            "use the release --bundle package"
        )
    releases = args.prefix / "releases"
    private_dir(releases)
    destination = releases / (version + "-" + ref[:12])
    if destination.exists():
        manifest = json.loads((destination / "release.json").read_text())
        if manifest["commit"] != ref or cli_version(destination) != version:
            raise RuntimeError("Existing release identity differs")
        report("ok", "Diese Version ist bereits vorbereitet", detail=f"{version} · {ref[:12]}")
        return destination
    stage = releases / (".preparing-" + uuid.uuid4().hex)
    private_dir(stage)
    source = stage / "source"
    source.mkdir(mode=0o700)
    report("phase", "Paket vorbereiten")
    report(
        "note",
        f"Version {version} aus Git-Commit {ref[:12]}",
        detail="Exakter Commit, die Arbeitskopie wird nicht kopiert",
    )
    archive = run(["git", "-C", args.repo, "archive", "--format=tar", ref], capture=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(source, filter="data")
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv is required; install it explicitly before running this installer")
    run(
        [
            uv,
            "sync",
            "--project",
            source,
            "--frozen",
            "--no-dev",
            "--no-editable",
            "--python",
            sys.executable,
            "--cache-dir",
            args.cache_dir,
        ]
    )
    if cli_version(stage) != version:
        raise RuntimeError("Installed package version differs from release")
    jwrite(
        stage / "release.json",
        {"version": version, "commit": ref, "lock_sha256": sha(source / "uv.lock")},
    )
    # venv Python entry points use absolute paths. Build in the final path instead
    # of renaming a venv; recreate once there with the same frozen lock.
    destination.mkdir(mode=0o700)
    shutil.move(str(source), str(destination / "source"))
    shutil.rmtree(destination / "source/.venv")
    run(
        [
            uv,
            "sync",
            "--project",
            destination / "source",
            "--frozen",
            "--no-dev",
            "--no-editable",
            "--python",
            sys.executable,
            "--cache-dir",
            args.cache_dir,
        ]
    )
    atomic(destination / "release.json", (stage / "release.json").read_bytes())
    shutil.rmtree(stage)
    report(
        "ok",
        f"Versionspaket {version} geprüft",
        detail="Bisherige Installation unverändert",
    )
    return destination


def bundled_wheel(bundle, manifest, name):
    """Validate a bundled wheel under its own package directory."""
    pin = manifest.get(name)
    if pin is None:
        return None, None
    wheel = pin.get("wheel") if isinstance(pin, dict) else None
    if (
        not isinstance(pin.get("commit") if isinstance(pin, dict) else None, str)
        or not re.fullmatch("[a-f0-9]{40}", pin["commit"])
        or not isinstance(wheel, str)
        or not re.fullmatch(rf"{name}/{name}-[A-Za-z0-9_.]+-py3-none-any\.whl", wheel)
        or wheel not in manifest["files"]
    ):
        label = {"kiros": "KirOS", "tollgate": "TollGate"}[name]
        raise RuntimeError(f"Invalid bundled {label} pin")
    return pin["commit"], bundle_member(bundle, wheel)


def bundled_kiros(bundle, manifest):
    return bundled_wheel(bundle, manifest, "kiros")


def kiros_smoke(release):
    """Offline check of the installed module: facade import and `kiros --version`, no key."""
    with tempfile.TemporaryDirectory(prefix="kiros-smoke-") as home:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"}
        }
        # Never read the user's KirOS config during the check.
        env.update(XDG_CONFIG_HOME=home, XDG_STATE_HOME=home)
        try:
            run([python(release), "-I", "-c", "import kirabridge.kiros_api"], capture=True, env=env)
            output = run(
                [python(release).parent / "kiros", "--version"], capture=True, timeout=60, env=env
            )
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(
                "KirOS-Prüfung fehlgeschlagen (kirabridge.kiros_api / kiros --version): "
                + _safe_failure_detail(error)
            ) from error
    if not output.strip():
        raise RuntimeError("KirOS-Prüfung fehlgeschlagen: kiros --version ohne Ausgabe")


def check_threaddesk_pdf(release):
    """Check the same interpreter as the bundled PDF worker without opening a document."""
    try:
        run([python(release), "-I", "-B", "-c", "from pypdf import PdfReader"], capture=True)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise RuntimeError("ThreadDesk-PDF-Prüfung fehlgeschlagen: pypdf.PdfReader") from error


TOLLGATE_FINGERPRINT = (
    "import sys,tollgate.agent_gate,tollgate.usage_ledger;from pathlib import Path;"
    "from kirabridge.configured_workflow import package_fingerprint as f;"
    "print(f(Path(sys.modules['tollgate'].__file__).parent))"
)


def tollgate_fingerprint(release):
    """Offline import of the gate and ledger; returns the installed package fingerprint."""
    with tempfile.TemporaryDirectory(prefix="tollgate-smoke-") as home:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "TOLLGATE_HOME", "GNOM_WS"}
        }
        env.update(HOME=home)  # never read the user's TollGate data during the check
        try:
            output = run([python(release), "-I", "-c", TOLLGATE_FINGERPRINT], capture=True, env=env)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(
                "TollGate-Prüfung fehlgeschlagen: " + _safe_failure_detail(error)
            ) from error
    fingerprint = output.decode().strip()
    if not re.fullmatch("[a-f0-9]{64}", fingerprint):
        raise RuntimeError("TollGate-Prüfung fehlgeschlagen: kein Paketfingerabdruck")
    return fingerprint


def cli_version(release):
    return (
        run(
            [python(release), "-c", "import kirabridge;print(kirabridge.__version__)"], capture=True
        )
        .decode()
        .strip()
    )


TD_KEYS = ("source_root", "command")


def threaddesk_library(args, bundle, manifest):
    """Place the checksum-pinned ThreadDesk library from the bundle in PREFIX/shared once."""
    pin = manifest.get("threaddesk")
    if pin is None:
        return None
    if not isinstance(pin, str) or not re.fullmatch("[a-f0-9]{40}", pin):
        raise RuntimeError("Invalid bundled ThreadDesk pin")
    members = {
        name.removeprefix("threaddesk/"): name
        for name in manifest["files"]
        if name.startswith("threaddesk/")
    }
    if "pyproject.toml" not in members or "src/threaddesk/__init__.py" not in members:
        raise RuntimeError("Bundled ThreadDesk library is incomplete")
    shared = args.prefix / "shared"
    private_dir(shared)
    target = shared / ("threaddesk-" + pin[:7])
    validate_destination(target)
    if target.exists():
        # Python may have added __pycache__; every other file must be the pinned bytes.
        present = {
            path.relative_to(target).as_posix()
            for path in target.rglob("*")
            if not path.is_dir() and "__pycache__" not in path.relative_to(target).parts
        }
        if present != set(members) or any(
            (target / rel).is_symlink() or sha(target / rel) != manifest["files"][name]
            for rel, name in members.items()
        ):
            raise RuntimeError("Existing ThreadDesk library differs from bundle; preserved")
        report("ok", "ThreadDesk-Bibliothek vorhanden", detail=short(target))
    else:
        stage = shared / (".threaddesk-" + uuid.uuid4().hex)
        try:
            for rel, name in members.items():
                out = stage / rel
                out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(bundle_member(bundle, name), out)
                if sha(out) != manifest["files"][name]:
                    raise RuntimeError("ThreadDesk library copy mismatch")
            stage.rename(target)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        report("ok", "ThreadDesk-Bibliothek bereitgestellt", detail=short(target))
    return {"commit": pin, "source_root": str(target / "src")}


def threaddesk_config(text, values):
    """Replace only [threaddesk] source_root/command; None if the config does not fit."""
    data = tomllib.loads(text)
    section = data.get("threaddesk")
    if (
        not isinstance(section, dict)
        or not isinstance(section.get("args"), list)
        or section["args"][:2] != ["-m", "threaddesk.ui.mcp_stdio"]
        or not all(isinstance(section.get(key), str) for key in values)
    ):
        return None
    lines, table, done = text.splitlines(keepends=True), None, set()
    for index, line in enumerate(lines):
        header = re.match(r"\s*\[([^\[\]]+)\]\s*(?:#.*)?$", line)
        if header:
            table = header[1].strip()
            continue
        match = re.match(
            r"(\s*(source_root|command)\s*=\s*)(\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*')", line
        )
        if table == "threaddesk" and match and match[2] in values:
            # Only the string value changes; a trailing comment stays.
            lines[index] = match[1] + json.dumps(values[match[2]]) + line[match.end() :]
            done.add(match[2])
    result = "".join(lines)
    # Proof that nothing else changed: same parsed config apart from these two values.
    if done != set(values) or tomllib.loads(result) != {
        **data,
        "threaddesk": {**section, **values},
    }:
        return None
    return result


def _family_registry_snapshot(release, config):
    """Use the verified release's actual registry locator and policy/path guards."""
    if sys.platform != "darwin":
        return None
    code = (
        "import json,sys;"
        "from kirabridge.family_windows import installer_registry_snapshot;"
        "print(json.dumps(installer_registry_snapshot(sys.argv[1])))"
    )
    return json.loads(
        run([python(release), "-I", "-B", "-c", code, config], capture=True, timeout=15)
    )


def _family_registry_location(release, config):
    # Older releases only issue proofs for already canonical registry paths.
    code = (
        "import json,sys;from kirabridge import family_windows as family;"
        "locate = getattr(family, 'installer_registry_location', None);"
        "print(json.dumps(locate(sys.argv[1]) if locate else "
        "{'path': str(family.registry_path()), 'alias': None}))"
    )
    return json.loads(
        run([python(release), "-I", "-B", "-c", code, config], capture=True, timeout=15)
    )


def _family_registry_bytes(path):
    validate_destination(path, private=True)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Noncanonical family registry")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size > 65536
        ):
            raise ValueError("Invalid owner family registry")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(before.st_size + 1)
        after = os.fstat(fd)
        current = path.lstat()
        if (
            (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)
            or len(raw) != before.st_size
            or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_ctime_ns)
            or before.st_mode != after.st_mode
            or before.st_uid != after.st_uid
        ):
            raise ValueError("Family registry changed while reading")
        return raw, (after.st_dev, after.st_ino)
    finally:
        os.close(fd)


def _family_refresh_warning():
    report(
        "warn",
        "Family-Fensterregistrierung nicht automatisch aktualisiert",
        detail="Unverändert; Eigentümer muss die Registrierung prüfen und erneut freigeben",
        hint="kirabridge --principal local family registration (disabled template)",
    )


def _family_policy_neutral(before, after):
    """Only the installer's exact two-value ThreadDesk rewrite is policy-neutral."""
    try:
        new_values = tomllib.loads(after.decode())["threaddesk"]
        expected = threaddesk_config(before.decode(), {key: new_values[key] for key in TD_KEYS})
        return expected is not None and expected.encode() == after
    except (ValueError, KeyError, TypeError):
        return False


def _family_rebind_plan(args, release, backup, before, after):
    if before == after:
        return None
    try:
        captured = _family_registry_snapshot(release, args.config)
        if captured is None:
            return None
        path = Path(captured["path"])
        raw, identity = _family_registry_bytes(path)
        prior_sha = hashlib.sha256(before).hexdigest()
        if (
            args.config.read_bytes() != before
            or captured["sha256"] != hashlib.sha256(raw).hexdigest()
            or captured["policy_sha256"] != prior_sha
        ):
            raise ValueError("Family registry or policy changed")
        value = json.loads(raw)
        if value["policy"]["sha256"] != prior_sha or value.get("enabled") is not True:
            raise ValueError("Family registry was not admitted")
        value["policy"]["sha256"] = hashlib.sha256(after).hexdigest()
        updated = (json.dumps(value, indent=2) + "\n").encode()
        # Save the exact private owner bytes before any write, even on a rollback.
        saved = backup / ("family-windows.before-" + captured["sha256"] + ".json")
        if saved.exists():
            if _family_registry_bytes(saved)[0] != raw:
                raise ValueError("Family registry backup mismatch")
        else:
            atomic(saved, raw, 0o600, exact_mode=True, no_replace=True)
        return path, raw, identity, updated, captured.get("alias")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        _family_refresh_warning()
        return None


def write_config(args, text, *, release=None, backup=None, expected_before=None):
    before = args.config.read_bytes()
    after = text.encode() if isinstance(text, str) else text
    if expected_before is not None and before != expected_before:
        raise RuntimeError("Configuration changed during preparation; no switch")
    if release is not None and backup is not None and not _family_policy_neutral(before, after):
        raise RuntimeError("Installer may only rewrite the two recorded ThreadDesk values")
    plan = (
        _family_rebind_plan(args, release, backup, before, after)
        if release is not None and backup is not None
        else None
    )

    def check_config(expected):
        if args.config.read_bytes() != expected:
            raise RuntimeError("Configuration changed during write; preserve and review")

    atomic(
        args.config,
        after,
        args.config.stat().st_mode & 0o777,
        exact_mode=True,
        before_replace=lambda: check_config(before),
    )
    if plan is not None:
        path, raw, identity, updated, alias = plan

        def check_binding():
            check_config(after)
            location = _family_registry_location(release, args.config)
            if location != {"path": str(path), "alias": alias} or _family_registry_bytes(path) != (
                raw,
                identity,
            ):
                raise ValueError("Family registry changed; preserve and review")

        try:
            atomic(path, updated, 0o600, exact_mode=True, before_replace=check_binding)
            if _family_registry_bytes(path)[0] != updated:
                raise ValueError("Family registry readback failed")
            check_config(after)
            report("ok", "Family-Fensterregistrierung aktualisiert", detail="Nur Policy-Prüfsumme")
        except (OSError, RuntimeError, ValueError, TypeError, subprocess.SubprocessError):
            # A registry race or interruption is not permission to repair an unknown
            # policy. Leave it untouched where possible; native admission still fails closed.
            _family_refresh_warning()


def restore_threaddesk_config(args, plan, *, release=None, backup=None):
    """Rollback: put back the two recorded values unless someone changed them since."""
    before = args.config.read_bytes()
    text = before.decode()
    section = tomllib.loads(text).get("threaddesk") or {}
    now = {key: section.get(key) for key in plan["previous"]}
    if now == plan["previous"]:
        return
    if now != plan["installed"]:
        report(
            "warn",
            "ThreadDesk-Konfiguration seit der Installation geändert",
            detail="source_root/command bleiben wie vorgefunden",
        )
        return
    restored = threaddesk_config(text, plan["previous"])
    if restored is None:
        raise RuntimeError("Cannot restore ThreadDesk configuration; recovery retained")
    write_config(args, restored, release=release, backup=backup, expected_before=before)


def ensure_macos_family_folder(release):
    """Prepare the runtime's Family folder without activating its data layout."""
    locator = (
        "import json\nfrom kirabridge.paths import tool_root\nprint(json.dumps(str(tool_root())))"
    )
    value = json.loads(
        run(
            [python(release), "-I", "-B", "-c", locator],
            capture=True,
            timeout=5,
        )
    )
    folder = Path(value) if isinstance(value, str) else Path()
    if not folder.is_absolute() or len(folder.parts) < 3 or ".." in folder.parts:
        raise RuntimeError("Cannot locate the KiraBridge Family directory")

    validate_destination(folder)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(folder.anchor, flags)
    try:
        for part in folder.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=directory)
            except FileNotFoundError:
                # Create missing path components only below an owned,
                # non-writable parent, using directory-relative no-follow opens.
                parent = os.fstat(directory)
                if parent.st_uid != os.getuid() or parent.st_mode & 0o022:
                    raise RuntimeError(
                        "Unsafe parent of the Family or KiraBridge directory"
                    ) from None
                try:
                    os.mkdir(part, mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        validate_destination(folder)
        if not os.path.samestat(os.fstat(directory), folder.stat(follow_symlinks=False)):
            raise RuntimeError("KiraBridge Family folder changed during installation")
    finally:
        os.close(directory)
    return folder


def set_family_folder_icon(folder, release, manifest):
    """Add the verified product icon when Finder has no custom folder icon."""
    member = "native/KiraBridge.app/Contents/Resources/KiraBridge.icns"
    expected = manifest.get("files", {}).get(member)
    if expected is None:
        return False
    validate_destination(folder)
    identity = folder.lstat()
    if not stat.S_ISDIR(identity.st_mode):
        raise RuntimeError("KiraBridge Family folder is not a directory")
    data = bundle_member(release, member).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("KiraBridge folder icon checksum mismatch")

    script = r"""
ObjC.import("Foundation");
ObjC.import("AppKit");
ObjC.bindFunction("getxattr", [
    "long", ["char *", "char *", "void *", "unsigned long", "unsigned int", "int"]
]);
ObjC.bindFunction("__error", ["int *", []]);

function hasFinderIcon(folder) {
    const buffer = $.NSMutableData.dataWithLength(32);
    const size = Number($.getxattr(folder, "com.apple.FinderInfo", buffer.mutableBytes, 32, 0, 1));
    // Darwin XATTR_NOFOLLOW is 1 and ENOATTR is 93. Other failures are unknown.
    if (size === -1 && Number($.__error()[0]) === 93) return false;
    if (size !== 32) throw Error("Cannot read Finder icon metadata");
    const bytes = buffer.mutableBytes;
    // FolderInfo.finderFlags (big endian) and Finder.h's kHasCustomIcon.
    return (((bytes[8] << 8) | bytes[9]) & 0x0400) !== 0;
}

function run(args) {
    const [folder, icon, device, inode] = args, manager = $.NSFileManager.defaultManager;
    function sameFolder() {
        const attrs = manager.attributesOfItemAtPathError(folder, null);
        return !attrs.isNil()
            && ObjC.unwrap(attrs.objectForKey($.NSFileType)) === "NSFileTypeDirectory"
            && ObjC.unwrap(attrs.objectForKey($.NSFileSystemNumber).stringValue) === device
            && ObjC.unwrap(attrs.objectForKey($.NSFileSystemFileNumber).stringValue) === inode;
    }
    const image = $.NSImage.alloc.initWithContentsOfFile(icon);
    if (image.isNil() || !image.isValid) throw Error("Invalid KiraBridge folder icon");
    if (!sameFolder()) throw Error("KiraBridge Family folder identity changed");
    const marker = manager.attributesOfItemAtPathError(folder + "/Icon\r", null);
    if (!marker.isNil() || hasFinderIcon(folder)) {
        return "preserved";
    }
    if (!$.NSWorkspace.sharedWorkspace.setIconForFileOptions(image, folder, 0)
        || !sameFolder() || !hasFinderIcon(folder)) {
        throw Error("KiraBridge Finder icon could not be verified");
    }
    return "set";
}
"""
    with tempfile.NamedTemporaryFile(suffix=".icns") as icon:
        icon.write(data)
        icon.flush()
        result = run(
            [
                "/usr/bin/osascript",
                "-l",
                "JavaScript",
                "-e",
                script,
                str(folder),
                icon.name,
                str(identity.st_dev),
                str(identity.st_ino),
            ],
            capture=True,
            timeout=8,
        ).strip()
    if result not in (b"set", b"preserved"):
        raise RuntimeError("Unrecognized KiraBridge Finder icon result")
    return result == b"set"


def fresh_config(args, release):
    if args.config.exists():
        # Never rewrite an existing policy, even if its permissions differ.
        return
    private_dir(args.config.parent)
    data = getattr(args, "fresh_data", args.prefix / "data")
    private_dir(data)
    credentials = args.config.parent / "credentials.json"
    if credentials.exists():
        raise RuntimeError("Credentials exist without config; refusing to overwrite")
    code = (
        "import json;from kirabridge.bridge_core.bridge import INPUTS;"
        "from kirabridge.operations import capability_for;"
        "print(json.dumps(sorted({capability_for(op) for op in INPUTS})))"
    )
    capabilities = json.loads(run([python(release), "-c", code], capture=True))
    capabilities += [
        "bridge.health",
        "task.read",
        "task.cancel",
        "agent.inspect",
        "message.send",
        "message.read",
        "message.ack",
        "session.inspect",
    ]
    import secrets

    tokens = {name: secrets.token_urlsafe(48) for name in ("local", "chatgpt")}
    text = (
        f"data_dir = {json.dumps(str(data))}\n"
        f"credentials_file = {json.dumps(str(credentials))}\n"
        'host = "127.0.0.1"\n' + f"port = {getattr(args, 'port', 8765)}\nallow_remote = false\n"
    )
    full = args.full_access
    workspace = getattr(args, "workspace", Path.home() / "workspace/KiraBridge").resolve()
    if not full:
        if workspace == Path("/"):
            raise RuntimeError("A scoped workspace cannot be the filesystem root")
        workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    roots = ["/"] if full else [str(workspace)]
    for name in tokens:
        text += (
            f'\n[principals.{name}]\napproval_mode = "{"automatic" if full else "manual"}"\n'
            + f'permission_level = "{"full" if full else "ask"}"\n'
            + ('automatic_operations = ["session.input"]\n' if full and name == "chatgpt" else "")
            + f"capabilities = {json.dumps(capabilities)}\n"
            f"roots = {json.dumps(roots)}\nread_roots = {json.dumps(roots)}\n"
            f"terminal_roots = {json.dumps(roots)}\n"
            f"allow_any_executable = {str(full).lower()}\nexecutables = []\nagents = []\n"
            f'token_env = "KIRABRIDGE_{name.upper()}_TOKEN"\n'
        )
    text += (
        "\n[terminal]\nsearch_path = "
        + json.dumps(
            [
                str(Path.home() / ".local/bin"),
                "/usr/local/bin",
                "/opt/homebrew/bin",
                "/usr/bin",
                "/bin",
                "/usr/sbin",
                "/sbin",
            ]
        )
        + "\nhome = "
        + json.dumps(str(Path.home()))
        + "\n"
    )
    jwrite(credentials, tokens)
    atomic(args.config, text)
    report(
        "ok",
        "Neue lokale Konfiguration erstellt",
        detail="Zugangsdaten werden nicht angezeigt · ChatGPT-Konto separat verbinden",
    )


def _systemctl(args, *command, timeout=20):
    return subprocess.run(
        ["systemctl", "--user", *command],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _systemd_fields(text):
    fields = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key] = value
    return fields


def systemd_argument(value):
    # This installer also runs under a system Python without KiraBridge installed.
    escaped = (
        str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    )
    return '"' + escaped + '"'


def systemd_unit(release, argv):
    # Reuse the shared renderer inside the verified target runtime.
    return run(
        [
            python(release),
            "-I",
            "-c",
            "import json,sys;from kirabridge.installation import render_linux_unit;"
            "print(render_linux_unit(json.loads(sys.argv[1])),end='')",
            json.dumps(argv),
        ],
        capture=True,
    )


def loaded(args):
    if args.service == "none":
        return False
    if args.service == "systemd-user":
        shown = _systemctl(
            args, "show", "-p", "FragmentPath", "-p", "ActiveState", "--", args.plist.name
        )
        if shown.returncode:
            return False
        fields = _systemd_fields(shown.stdout)
        fragment = fields.get("FragmentPath", "")
        if not fragment:
            return False
        if Path(fragment) != args.plist:
            raise RuntimeError("Loaded service comes from another unit; preserved")
        return fields.get("ActiveState") == "active"
    result = subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode:
        return False
    match = re.search(r"^\s*path = (.+)$", result.stdout, re.MULTILINE)
    if not match or Path(match.group(1).strip('"')) != args.plist:
        raise RuntimeError("Loaded service comes from another plist; preserved")
    return True


def stop_service(args):
    if args.service == "systemd-user":
        if loaded(args):
            result = _systemctl(args, "stop", "--", args.plist.name, timeout=20)
            if result.returncode:
                detail = result.stderr.strip() or result.stdout.strip()
                raise RuntimeError(
                    "systemctl stop failed; no sudo or linger change made: " + detail[:300]
                )
        return
    if loaded(args):
        run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture=True, timeout=20)
        # bootout can return while the old process is still draining connections; a
        # bootstrap now fails with "37: Operation already in progress" (shown as
        # "5: Input/output error"). Wait for the label to really disappear.
        deadline = time.monotonic() + 90
        while loaded(args):
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "launchd still lists the old service 90 seconds after bootout; "
                    "its process did not exit. Nothing switched."
                )
            time.sleep(1)


def start_service(args):
    if args.service == "systemd-user":
        if not args.plist.exists():
            return
        reloaded = _systemctl(args, "daemon-reload", timeout=20)
        if reloaded.returncode:
            raise RuntimeError("systemctl daemon-reload failed; no sudo or linger change made")
        result = _systemctl(args, "enable", "--now", "--", args.plist.name, timeout=20)
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(
                "systemctl enable failed; no sudo or linger change made: " + detail[:300]
            )
        return
    if args.service != "none" and args.plist.exists():
        command = ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(args.plist)]
        # Bootstrap exit code 5 is a generic Input/output error (EIO), not
        # proof of pending removal. Delayed teardown after bootout is one
        # possible cause. Retry only code 5 within a fixed bound, then fail
        # through activate()'s existing rollback path; other errors fail immediately.
        # Production HTTP long-polls can outlive the old four-second retry
        # window. Keep both elapsed time and command count bounded; do not change
        # the operator's launchd exit/KeepAlive options or require root.
        deadline = time.monotonic() + 30
        last_detail = ""
        for attempt in range(30):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    "launchctl bootstrap did not settle within 30 seconds"
                    + (f" (last error: {last_detail[:300]})" if last_detail else "")
                )
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=min(20, remaining), check=False
            )
            if completed.returncode == 0:
                return
            last_detail = completed.stderr.strip() or completed.stdout.strip()
            if completed.returncode != 5 or attempt == 29:
                detail = completed.stderr.strip() or completed.stdout.strip()
                raise RuntimeError(
                    f"launchctl bootstrap failed ({completed.returncode}): {detail[:500]}"
                )
            time.sleep(min(1, max(0, deadline - time.monotonic())))


def restart_service(args):
    """Reload the user unit and restart it. Does not use sudo or linger."""
    if args.service != "systemd-user":
        stop_service(args)
        start_service(args)
        return
    if not args.plist.exists():
        return
    reloaded = _systemctl(args, "daemon-reload", timeout=20)
    if reloaded.returncode:
        raise RuntimeError("systemctl daemon-reload failed; no sudo or linger change made")
    result = _systemctl(args, "restart", "--", args.plist.name, timeout=20)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(
            "systemctl restart failed; no sudo or linger change made: " + detail[:300]
        )


AUX_PREFIX = "com.kirabridge."
TUNNEL_LABEL = "com.kirabridge.chatgpt"
TUNNEL_PROFILE = Path("tunnel/kirabridge.yaml")


def read_tunnel_profile(path):
    """Read an owner-only regular profile without following a symlink."""
    validate_destination(path, private=True)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        mode = stat.S_IMODE(info.st_mode)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or mode & 0o077:
            raise ValueError("Unsafe ChatGPT tunnel profile")
        data = stream.read(1_048_577)
    if len(data) > 1_048_576:
        raise ValueError("Oversized ChatGPT tunnel profile")
    return data, mode


def parse_tunnel_profile(data):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate ChatGPT tunnel profile key")
        return result

    def invalid_constant(_):
        raise ValueError("Invalid ChatGPT tunnel profile value")

    profile = json.loads(data, object_pairs_hook=unique, parse_constant=invalid_constant)
    mcp = profile.get("mcp") if isinstance(profile, dict) else None
    routes = mcp.get("commands") if isinstance(mcp, dict) else None
    if not isinstance(routes, list):
        raise ValueError("Unsupported ChatGPT tunnel profile")
    return profile, routes


def _tunnel_release_references(config):
    """Opaque or unreadable profiles defer release cleanup, never activation."""
    if config is None:
        return []
    try:
        data, _ = read_tunnel_profile(config.parent / TUNNEL_PROFILE)
        profile, routes = parse_tunnel_profile(data)
        references = [json.dumps(profile, ensure_ascii=False)]
        for route in routes:
            if not isinstance(route, dict) or not isinstance(route.get("command"), str):
                return None
            command = route["command"]
            if "$" in command or "`" in command:
                return None  # The shell could resolve a release path only at runtime.
            references.extend(shlex.split(command))
        return references
    except FileNotFoundError:
        return []
    except (OSError, RuntimeError, ValueError, RecursionError):
        return None


def _desktop_chatgpt_owned(active):
    return any(
        row.get("name") == "chatgpt" and row.get("changed") is True
        for row in (active.get("desktop") or {}).get("services", [])
    )


def _launchctl(*argv, timeout=20):
    return subprocess.run(
        ["launchctl", *argv], capture_output=True, text=True, timeout=timeout, check=False
    )


def _aux_loaded_from(label):
    """Plist path launchd loaded *label* from, or None when it is not loaded."""
    result = _launchctl("print", f"gui/{os.getuid()}/{label}", timeout=10)
    if result.returncode:
        return None
    match = re.search(r"^\s*path = (.+)$", result.stdout, re.MULTILINE)
    return Path(match.group(1).strip('"')) if match else Path("<unknown>")


def _loaded_launchd_matches(label, path, definition):
    result = _launchctl("print", f"gui/{os.getuid()}/{label}", timeout=10)
    if result.returncode != 0:
        return False
    recorded = re.search(r"(?m)^\s*path = (.+)$", result.stdout)
    program = re.search(r"(?m)^\s*program = (.+)$", result.stdout)
    arguments = re.search(r"(?ms)^\s*arguments = \{\n(.*?)^\s*\}", result.stdout)
    actual = (
        [line.strip() for line in arguments[1].splitlines() if line.strip()] if arguments else []
    )
    expected = definition.get("ProgramArguments", [])
    return (
        bool(recorded)
        and Path(recorded[1].strip('"')) == path
        and bool(program)
        and expected
        and program[1].strip() == expected[0]
        and actual == expected
    )


def _require_loaded_launchd_definition(label, path, definitions):
    if not any(_loaded_launchd_matches(label, path, definition) for definition in definitions):
        raise RuntimeError(f"launchd-Bindung hat sich geändert: {label}")


def _aux_bootstrap(path):
    deadline = time.monotonic() + 30
    while True:
        done = _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
        if done.returncode == 0:
            return
        if done.returncode != 5 or time.monotonic() > deadline:
            detail = (done.stderr or done.stdout or "").strip()
            raise RuntimeError(f"bootstrap {done.returncode}: {detail[:200]}")
        time.sleep(1)


def _aux_strings(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_aux_strings(item, change) for item in value]
    if isinstance(value, dict):
        return {key: _aux_strings(item, change) for key, item in value.items()}
    return value


def _aux_texts(value):
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [text for item in items for text in _aux_texts(item)]


def _canonicalize_localdata_references(args, text):
    """Rewrite only fixed legacy aliases whose exact targets are verified."""
    text = canonicalize_config_references(args, text)
    legacy_runtime = str(Path.home() / ".local/share/kirabridge")
    pattern = re.compile(re.escape(legacy_runtime) + r"(?P<tail>/[^\s\"']*)?")

    def replace_runtime(match):
        old = legacy_runtime + (match.group("tail") or "")
        new = legacy_runtime_path(args, old)
        if new is None:
            raise RuntimeError("Legacy runtime reference target differs; preserved")
        return new

    return pattern.sub(replace_runtime, text)


def _localdata_config_reference(args, value):
    """Normalize only a verified canonical config path or its fixed legacy alias."""
    value = str(value)
    canonical = Path.home() / "KiraBridge/LocalData/config"
    alias = Path.home() / ".config/kirabridge"
    candidate = Path(value)
    try:
        relative = candidate.relative_to(alias)
        mapped = legacy_config_path(args, str(candidate))
        return mapped if relative.parts and mapped is not None else None
    except ValueError:
        pass
    try:
        relative = candidate.relative_to(canonical)
        if not relative.parts:
            return None
        mapped = legacy_config_path(args, str(alias / relative))
        return mapped if mapped == value else None
    except ValueError:
        return None


def _localdata_runtime_reference(args, value):
    """Normalize only an existing same-file path under the fixed runtime roots."""
    value = str(value)
    canonical = Path.home() / "KiraBridge/LocalData/runtime"
    alias = Path.home() / ".local/share/kirabridge"
    candidate = Path(value)
    try:
        relative = candidate.relative_to(alias)
        return legacy_runtime_path(args, str(candidate)) if relative.parts else None
    except ValueError:
        pass
    try:
        relative = candidate.relative_to(canonical)
        if not relative.parts:
            return None
        mapped = legacy_runtime_path(args, str(alias / relative))
        return mapped if mapped == value else None
    except ValueError:
        return None


def _verified_chat_events_sender_digest(args, release):
    """Bind staged and installed sender bytes to the validated input package."""
    bundle = Path(args.bundle)
    bundle_manifest = json.loads((bundle / "release.json").read_text())
    candidate_manifest = json.loads((release / "release.json").read_text())
    if any(
        candidate_manifest.get(key) != bundle_manifest.get(key)
        for key in ("version", "commit", "source_commit")
    ):
        raise RuntimeError("Staged chat events release differs from the verified package")
    member = "integrations/chat-events/serve.py"
    package_member = bundle_member(bundle, "payload/" + member)
    digest = bundle_manifest.get("files", {}).get("payload/" + member)
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise RuntimeError("Verified package does not pin the chat events sender")
    if sha(package_member) != digest or sha(bundle_member(release, "source/" + member)) != digest:
        raise RuntimeError("Staged chat events sender differs from the verified package")
    return digest


def _aux_release_source(args, record, candidate_sender_digest):
    """Return a manifest-identified chat-events sender in current/previous release."""
    if not isinstance(record, dict):
        raise RuntimeError("Auxiliary release record is invalid")
    version, commit = record.get("version"), record.get("commit")
    if (
        not isinstance(version, str)
        or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version)
        or not isinstance(commit, str)
        or not re.fullmatch(r"[a-f0-9]{40}", commit)
        or record.get("source_commit") != commit
        or not config_argument_matches(args, record.get("config", ""))
    ):
        raise RuntimeError("Auxiliary release identity differs")
    release = args.prefix / "releases" / f"{version}-{commit[:12]}"
    if _localdata_runtime_reference(args, record.get("release", "")) != str(release):
        raise RuntimeError("Auxiliary release path differs")
    if record.get("prefix"):
        if _localdata_runtime_reference(args, record["prefix"]) != str(args.prefix):
            raise RuntimeError("Current auxiliary prefix differs")
    release_info = release.lstat()
    if (
        stat.S_ISLNK(release_info.st_mode)
        or not stat.S_ISDIR(release_info.st_mode)
        or release_info.st_uid != os.getuid()
        or release_info.st_mode & 0o077
    ):
        raise RuntimeError("Auxiliary release directory is unsafe")
    manifest_path = release / "release.json"
    manifest_info = manifest_path.lstat()
    if (
        not stat.S_ISREG(manifest_info.st_mode)
        or manifest_info.st_uid != os.getuid()
        or manifest_info.st_mode & 0o022
    ):
        raise RuntimeError("Auxiliary release manifest is unsafe")
    manifest = json.loads(manifest_path.read_text())
    files, modes = manifest.get("files"), manifest.get("file_modes")
    if (
        manifest.get("version") != version
        or manifest.get("commit") != commit
        or manifest.get("source_commit") != commit
        or not isinstance(files, dict)
        or not isinstance(modes, dict)
        or set(modes) != set(files)
    ):
        raise RuntimeError("Auxiliary release manifest identity differs")
    if "files" in record or "file_modes" in record:
        if record.get("files") != files or record.get("file_modes") != modes:
            raise RuntimeError("Auxiliary release record differs from its manifest")
    # Release manifests identify the source commit and shipped native files;
    # the Python sender is not one of their hashed entries. Bind it to that
    # exact commit-derived release directory and require a safe regular file.
    sender = bundle_member(release, "source/integrations/chat-events/serve.py")
    sender_info = sender.stat()
    sender_digest = sha(sender)
    pinned_digest = record.get("chat_events_sender_sha256")
    if (
        sender_info.st_uid != os.getuid()
        or sender_info.st_mode & 0o022
        or (
            pinned_digest is not None
            and (
                not isinstance(pinned_digest, str)
                or not re.fullmatch(r"[a-f0-9]{64}", pinned_digest)
                or sender_digest != pinned_digest
            )
        )
        or (pinned_digest is None and sender_digest != candidate_sender_digest)
    ):
        raise RuntimeError("Chat events sender is unsafe")
    return str(sender)


def _managed_chat_events_senders(args, candidate_sender_digest):
    current_path = args.prefix / "current.json"
    info = current_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("Current auxiliary record is unsafe")
    record = json.loads(current_path.read_text())
    senders = {_aux_release_source(args, record, candidate_sender_digest)}
    previous = record.get("previous")
    if previous is not None:
        if not isinstance(previous, dict):
            raise RuntimeError("Previous auxiliary release record is invalid")
        previous_sender = _aux_release_source(args, previous, candidate_sender_digest)
        senders.add(previous_sender)
        # Each local desktop update repeats its Core record. Follow only
        # complete preserved pairs, verifying every manifest and sender pin.
        desktop, core = record, previous
        while (
            desktop.get("desktop_local_only") is True
            and desktop.get("preserve_aux_services") is True
            and core.get("preserve_aux_services") is True
            and not core.get("desktop_local_only")
            and desktop["commit"] == core["commit"]
            and desktop.get("chat_events_sender_sha256") == candidate_sender_digest
            and core.get("chat_events_sender_sha256") == candidate_sender_digest
        ):
            prior = core.get("previous")
            if (
                not isinstance(prior, dict)
                or prior.get("chat_events_sender_sha256") != candidate_sender_digest
            ):
                break
            senders.add(_aux_release_source(args, prior, candidate_sender_digest))
            predecessor = prior.get("previous")
            if (
                not isinstance(predecessor, dict)
                or predecessor.get("preserve_aux_services") is not True
            ):
                break
            desktop, core = prior, predecessor
            if _aux_release_source(args, core, candidate_sender_digest) not in senders:
                break
    return senders


def _require_aux_state_path(path, *, directory):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISSOCK
    if (
        stat.S_ISLNK(info.st_mode)
        or not expected_type(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise RuntimeError("Chat events state path is unsafe")


def canonicalize_config_references(args, text):
    """Map only existing paths under the fixed config symlink to LocalData."""
    text = str(text)
    legacy_config = str(Path.home() / ".config/kirabridge")
    config_pattern = re.compile(re.escape(legacy_config) + r"(?P<tail>/[^\s\"']*)?")

    def replace_config(match):
        old = legacy_config + (match.group("tail") or "")
        new = legacy_config_path(args, old)
        if new is None:
            raise RuntimeError("Legacy config reference target differs; preserved")
        return new

    return config_pattern.sub(replace_config, text)


def preflight_localdata_aux_services(args, release):
    """Prove the two non-desktop macOS aux definitions before a canonical-path upgrade."""
    if sys.platform != "darwin":
        return None
    if not config_argument_matches(args, str(Path.home() / ".config/kirabridge/config.toml")):
        return None
    candidate_sender_digest = _verified_chat_events_sender_digest(args, release)
    agents = args.plist.parent
    for label in ("com.kirabridge.chat-events-http", "com.kirabridge.remote-relay"):
        path = agents / f"{label}.plist"
        if not path.exists():
            continue
        if path.is_symlink():
            raise RuntimeError(f"Auxiliary service symlink refused: {label}")
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise RuntimeError(f"Auxiliary service permissions are unsafe: {label}")
        try:
            definition = plistlib.loads(path.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException) as exc:
            raise RuntimeError(f"Auxiliary service definition unreadable: {label}") from exc
        if definition.get("Label") != label:
            raise RuntimeError(f"Auxiliary service label differs: {label}")
        args_list = definition.get("ProgramArguments")
        if (
            not isinstance(args_list, list)
            or not args_list
            or not all(isinstance(value, str) for value in args_list)
        ):
            raise RuntimeError(f"Auxiliary service arguments are invalid: {label}")
        if label == "com.kirabridge.remote-relay":
            expected_script = args.prefix.parent / "remote-relay/run.sh"
            if len(args_list) != 1 or _localdata_runtime_reference(args, args_list[0]) != str(
                expected_script
            ):
                raise RuntimeError("Remote relay command differs from the managed script")
            script_info = expected_script.lstat()
            if (
                not stat.S_ISREG(script_info.st_mode)
                or script_info.st_uid != os.getuid()
                or script_info.st_mode & 0o022
                or not os.access(expected_script, os.X_OK)
            ):
                raise RuntimeError("Remote relay script is unsafe")
        elif label == "com.kirabridge.chat-events-http":
            runtime = str(
                args.prefix.parent
                / "chat-events-http-runtime/integrations/chat-events/.venv/bin/python"
            )
            expected_state_dir = (
                Path(args.config).parent / "chat-events-prepared-20261019/event-state"
            )
            expected_socket = expected_state_dir / "mcp.sock"
            expected = [
                runtime,
                None,
                "--config",
                str(args.config),
                "--principal",
                "chatgpt",
                "--state",
                str(expected_state_dir),
                "--external-sender",
                "--http-unix-socket",
                str(expected_socket),
                "--allow-callback-host",
                "connectors.api.openai.com",
            ]
            if len(args_list) != len(expected):
                raise RuntimeError(
                    "Chat events HTTP command/state differs from the managed service"
                )
            if args_list[2] != "--config":
                raise RuntimeError(
                    "Chat events HTTP config argument differs from the managed service"
                )
            normalized = list(args_list)
            normalized[0] = _localdata_runtime_reference(args, args_list[0])
            normalized[1] = _localdata_runtime_reference(args, args_list[1])
            normalized[3] = _localdata_config_reference(args, args_list[3])
            normalized[7] = _localdata_config_reference(args, args_list[7])
            normalized[10] = _localdata_config_reference(args, args_list[10])
            allowed_senders = _managed_chat_events_senders(args, candidate_sender_digest)
            if (
                normalized[0] != runtime
                or normalized[1] not in allowed_senders
                or normalized[3:] != expected[3:]
            ):
                raise RuntimeError(
                    "Chat events HTTP command/state differs from the managed service"
                )
            _require_aux_state_path(expected_state_dir, directory=True)
            if expected_socket.exists() or expected_socket.is_symlink():
                _require_aux_state_path(expected_socket, directory=False)
        # Validate every concrete old path before the transaction can stop the bridge.
        for value in _aux_texts(definition):
            _canonicalize_localdata_references(args, value)
        loaded = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if loaded.returncode not in (0, 113):
            raise RuntimeError(f"Cannot inspect auxiliary service source: {label}")
        if loaded.returncode == 0:
            recorded = re.search(r"(?m)^\s*path = (.+)$", loaded.stdout)
            program = re.search(r"(?m)^\s*program = (.+)$", loaded.stdout)
            arguments = re.search(r"(?ms)^\s*arguments = \{\n(.*?)^\s*\}", loaded.stdout)
            actual = (
                [line.strip() for line in arguments[1].splitlines() if line.strip()]
                if arguments
                else []
            )
            if (
                not recorded
                or Path(recorded[1].strip('"')) != path
                or not program
                or program[1].strip() != args_list[0]
                or actual != args_list
            ):
                raise RuntimeError(
                    f"Loaded auxiliary service differs from its owned plist: {label}"
                )
    return candidate_sender_digest


def preflight_localdata_bridge_environment(args):
    """Return the proven canonical bridge environment overrides for this Mac layout."""
    canonical_config = Path.home() / "KiraBridge/LocalData/config/config.toml"
    canonical_prefix = Path.home() / "KiraBridge/LocalData/runtime/install"
    if (
        sys.platform != "darwin"
        or Path(args.config) != canonical_config
        or Path(args.prefix) != canonical_prefix
        or not config_argument_matches(args, str(Path.home() / ".config/kirabridge/config.toml"))
    ):
        return {}
    if not args.plist.is_file() or args.plist.is_symlink():
        raise RuntimeError("Bridge LaunchAgent is unavailable for environment preflight")
    definition = plistlib.loads(args.plist.read_bytes())
    if definition.get("Label") != LABEL:
        raise RuntimeError("Bridge LaunchAgent label differs; preserved")
    environment = definition.get("EnvironmentVariables", {})
    if not isinstance(environment, dict):
        raise RuntimeError("Bridge LaunchAgent environment is invalid; preserved")
    current = environment.get("KIRABRIDGE_CHAT_EVENTS_STATE")
    if current is None:
        return {}
    if not isinstance(current, str):
        raise RuntimeError("Chat events state environment is invalid; preserved")
    alias = Path.home() / ".config/kirabridge/chat-events-prepared-20261019/event-state"
    canonical = (
        Path.home() / "KiraBridge/LocalData/config/chat-events-prepared-20261019/event-state"
    )
    if current == str(alias):
        target = legacy_config_path(args, current)
    elif current == str(canonical):
        target = current
    else:
        raise RuntimeError("Chat events state path differs from the documented LocalData layout")
    path = Path(target) if target else None
    if path is None or path != canonical or path.is_symlink() or not path.is_dir():
        raise RuntimeError("Chat events state target is not the proven canonical directory")
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("Chat events state directory is not private; preserved")
    return {"KIRABRIDGE_CHAT_EVENTS_STATE": str(path)}


def apply_canonical_service_environment(definition, environment):
    """Apply only environment keys admitted by the LocalData preflight."""
    if not environment:
        return definition
    current = definition.setdefault("EnvironmentVariables", {})
    if not isinstance(current, dict):
        raise RuntimeError("Bridge LaunchAgent environment changed; preserved")
    current.update(environment)
    return definition


def _restart_owned_tunnel(agents):
    """kickstart the com.kirabridge.chatgpt tunnel so its live connect child uses
    the current runtime; fail-soft and only for the owned, correctly loaded plist.

    Returns a short German note on failure, else None. A probe/restart that raises
    (e.g. subprocess.TimeoutExpired) is reported, never propagated, so callers keep
    already collected data. Never touches a foreign or differently loaded tunnel.
    """
    tunnel = agents / f"{TUNNEL_LABEL}.plist"
    try:
        if not tunnel.exists() or _aux_loaded_from(TUNNEL_LABEL) != tunnel:
            return None
        done = _launchctl("kickstart", "-k", f"gui/{os.getuid()}/{TUNNEL_LABEL}")
    except Exception as error:
        return f"Neustart fehlgeschlagen: {error}"
    if done.returncode:
        return "Neustart fehlgeschlagen"
    return None


def sync_aux_services(args, release, backup, *, restart_tunnel=True, transaction=None):
    """Point auxiliary com.kirabridge.* launchd services at *release*; fail-soft.

    Returns (records, problems). Records describe rewritten plists for rollback;
    problems are short German notes. Never raises for a single service.
    """
    records, problems = [], []
    if args.service != "launchd" or LABEL != "com.kirabridge.bridge":
        return records, problems
    root = str(args.prefix / "releases")
    pattern = re.compile(re.escape(root) + r"/([^/\s\"']+)")
    token = re.compile(re.escape(root) + r"/[^\s\"'=:]+")
    agents = args.plist.parent
    for path in sorted(agents.glob(AUX_PREFIX + "*.plist")):
        label = path.name[: -len(".plist")]
        if path == args.plist or label in {LABEL, TUNNEL_LABEL}:
            continue
        try:
            original = path.read_bytes()
            original_data = plistlib.loads(original)
            data = original_data
            if label in {"com.kirabridge.chat-events-http", "com.kirabridge.remote-relay"}:
                data = _aux_strings(
                    original_data, lambda s: _canonicalize_localdata_references(args, s)
                )
                if data.get("Label") != label:
                    problems.append((label, "unverändert, unerwartetes Label"))
                    continue
            texts = _aux_texts(data)
            found = {name for text in texts for name in pattern.findall(text)}
            references_changed = data != original_data
            if not found and not references_changed:
                continue
            if found == {release.name} and not references_changed:
                continue
            updated = _aux_strings(data, lambda s: pattern.sub(root + "/" + release.name, s))
            missing = {
                p
                for text in _aux_texts(updated)
                for p in token.findall(text)
                if not Path(p).exists()
            }
            if missing:
                problems.append(
                    (label, "unverändert, fehlt im neuen Release: " + short(Path(min(missing))))
                )
                continue
            source = _aux_loaded_from(label)
            if source is not None and source != path:
                problems.append((label, "unverändert, läuft aus anderer plist"))
                continue
            name = "aux." + path.name
            mode = path.stat().st_mode & 0o777
            updated_bytes = plistlib.dumps(updated)
            atomic(backup / name, original, mode, exact_mode=True)
            installed_name = name + ".installed.plist"
            atomic(backup / installed_name, updated_bytes, mode, exact_mode=True)
            rollback_name = None
            rollback_sha = hashlib.sha256(original).hexdigest()
            if data != original_data:
                rollback_name = name + ".rollback.plist"
                rollback_bytes = plistlib.dumps(data)
                atomic(backup / rollback_name, rollback_bytes, mode, exact_mode=True)
                rollback_sha = hashlib.sha256(rollback_bytes).hexdigest()
            record = {
                "plist": str(path),
                "backup": name,
                "installed_backup": installed_name,
                "rollback_backup": rollback_name,
                "installed_sha256": hashlib.sha256(updated_bytes).hexdigest(),
                "original_sha256": hashlib.sha256(original).hexdigest(),
                "rollback_sha256": rollback_sha,
                "was_loaded": source == path,
            }
            if transaction is not None:
                # Checkpoint rollback data before replacing the live definition.
                # current.json is the authoritative active transaction used by
                # rollback(); a crash between writes still leaves recovery data.
                transaction.setdefault("aux_services", []).append(record)
                jwrite(args.prefix / "current.json", transaction)
                jwrite(backup / "transaction.json", transaction)
            atomic(path, updated_bytes, mode, exact_mode=True)
            try:
                if source is not None:
                    _launchctl("bootout", f"gui/{os.getuid()}/{label}")
                    _aux_bootstrap(path)
            except Exception as error:
                rollback_file = backup / (rollback_name or name)
                rollback_bytes = rollback_file.read_bytes()
                source_after_failure = _aux_loaded_from(label)
                if source_after_failure is not None and source_after_failure != path:
                    atomic(path, rollback_bytes, mode, exact_mode=True)
                    problems.append((label, "neue Plist nicht geladen; fremde Bindung erhalten"))
                    continue
                if source_after_failure == path and not any(
                    _loaded_launchd_matches(label, path, candidate_definition)
                    for candidate_definition in (original_data, updated)
                ):
                    atomic(path, rollback_bytes, mode, exact_mode=True)
                    problems.append(
                        (label, "laufende Definition änderte sich; Wiederherstellung vertagt")
                    )
                    continue
                if source_after_failure == path:
                    _launchctl("bootout", f"gui/{os.getuid()}/{label}")
                atomic(path, rollback_bytes, mode, exact_mode=True)
                try:
                    if source is not None:
                        _aux_bootstrap(path)
                    record["restore_complete"] = True
                    if transaction is not None:
                        jwrite(args.prefix / "current.json", transaction)
                        jwrite(backup / "transaction.json", transaction)
                except Exception as restore_error:
                    problems.append(
                        (label, f"alte Definition liegt bereit; Start offen: {restore_error}")
                    )
                    continue
                problems.append(
                    (
                        label,
                        "Neustart fehlgeschlagen; geprüfte alte Definition "
                        f"wiederhergestellt: {error}",
                    )
                )
                continue
            records.append({**record, "installed_sha256": sha(path)})
        except Exception as error:
            problems.append((label, f"nicht angepasst: {error}"))
    # Restart the owned tunnel last; fail-soft so the already collected records
    # are still returned and persisted by activate() for the rollback path.
    if restart_tunnel:
        note = _restart_owned_tunnel(agents)
        if note:
            problems.append((TUNNEL_LABEL, note))
    return records, problems


def _persist_aux_recovery(active, transaction_path):
    if transaction_path is None:
        return
    jwrite(transaction_path, active)
    backup = active.get("backup")
    if backup:
        jwrite(Path(backup) / "transaction.json", active)


def restore_aux_services(active, transaction_path=None):
    """Rollback: restore auxiliary plists recorded by sync_aux_services; fail-soft."""
    backup = Path(active["backup"])
    complete = True
    for record in active.get("aux_services", []):
        path = Path(record["plist"])
        label = path.name[: -len(".plist")]
        try:
            if record.get("restore_complete"):
                continue
            current_sha = sha(path) if path.exists() else None
            original_sha = record.get("original_sha256")
            rollback_sha = record.get("rollback_sha256", original_sha)
            if current_sha != record["installed_sha256"] and (
                not original_sha or current_sha not in {original_sha, rollback_sha}
            ):
                report("warn", f"{label} seit Umschaltung geändert; nicht zurückgesetzt")
                complete = False
                continue

            # Inspect the loaded identity against the exact on-disk definition
            # before replacing it. A crash after replacement is recoverable from
            # rollback_sha256 and the saved canonical rollback plist.
            source = _aux_loaded_from(label)
            if source is not None and source != path:
                report(
                    "warn", f"{label} läuft inzwischen aus fremder plist; Bindung nicht verändert"
                )
                if current_sha != rollback_sha:
                    rollback_file = backup / (record.get("rollback_backup") or record["backup"])
                    rollback_data = rollback_file.read_bytes()
                    if hashlib.sha256(rollback_data).hexdigest() != rollback_sha:
                        raise RuntimeError("gesicherte Rollback-Plist stimmt nicht")
                    atomic(
                        path,
                        rollback_data,
                        rollback_file.stat().st_mode & 0o777,
                        exact_mode=True,
                    )
                record["restore_complete"] = True
                _persist_aux_recovery(active, transaction_path)
                complete = False
                continue
            if source == path and record.get("rollback_backup"):
                definitions = [plistlib.loads(path.read_bytes())]
                for saved_name, expected_sha in (
                    (record.get("installed_backup"), record.get("installed_sha256")),
                    (record.get("backup"), original_sha),
                    (record.get("rollback_backup"), rollback_sha),
                ):
                    if not saved_name:
                        continue
                    saved_bytes = (backup / saved_name).read_bytes()
                    if hashlib.sha256(saved_bytes).hexdigest() != expected_sha:
                        raise RuntimeError("gesicherte LaunchAgent-Definition stimmt nicht")
                    definitions.append(plistlib.loads(saved_bytes))
                _require_loaded_launchd_definition(label, path, definitions)

            if current_sha != rollback_sha:
                rollback_file = backup / (record.get("rollback_backup") or record["backup"])
                rollback_data = rollback_file.read_bytes()
                if hashlib.sha256(rollback_data).hexdigest() != rollback_sha:
                    raise RuntimeError("gesicherte Rollback-Plist stimmt nicht")
                atomic(path, rollback_data, rollback_file.stat().st_mode & 0o777, exact_mode=True)

            was_loaded = record.get("was_loaded")
            # Persist both the target load state and an in-progress marker before
            # launchctl changes. If bootstrap fails after bootout, a later rollback
            # must still know to reload the service even though it is now unloaded.
            if "restore_reload" not in record:
                record["restore_reload"] = was_loaded is True or source == path
            record["restore_pending"] = True
            _persist_aux_recovery(active, transaction_path)
            if record["restore_reload"]:
                if source == path:
                    _launchctl("bootout", f"gui/{os.getuid()}/{label}")
                # Also repairs a crash after bootout, when source is None.
                _aux_bootstrap(path)
            record["restore_complete"] = True
            record.pop("restore_pending", None)
            record.pop("restore_reload", None)
            _persist_aux_recovery(active, transaction_path)
        except Exception as error:
            report("warn", f"{label} nicht zurückgesetzt", detail=str(error)[:200])
            complete = False
    return complete


SOURCE_FIELDS = ("source_package_path", "source_tree_sha256", "source_file_count")


def source_tree_identity(package):
    """Fingerprint one already-resolved package tree without importing it."""
    package = Path(package).resolve(strict=True)
    manifest = {str(p.relative_to(package)): sha(p) for p in sorted(package.rglob("*.py"))}
    if not manifest:
        raise RuntimeError("Target runtime source is unavailable")
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        "source_package_path": str(package),
        "source_tree_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        "source_file_count": len(manifest),
    }


def release_source(release):
    # Version strings can be shared by distinct builds. Resolve the installed
    # package with the target venv, ignoring the caller's PYTHONPATH/user site.
    package = Path(
        json.loads(
            run(
                [
                    python(release),
                    "-I",
                    "-c",
                    "import json,pathlib,kirabridge; "
                    "print(json.dumps(str(pathlib.Path(kirabridge.__file__).resolve().parent)))",
                ],
                capture=True,
                timeout=8,
            )
        )
    ).resolve(strict=True)
    allowed = [release_venv(release)]
    for extra in ("src/kirabridge", "source/src/kirabridge"):
        candidate = release / extra
        if candidate.is_dir() and not candidate.is_symlink():
            allowed.append(candidate.resolve(strict=True))
    if not any(package == base or package.is_relative_to(base) for base in allowed):
        raise RuntimeError("Target runtime imports a package outside its release")
    return source_tree_identity(package)


READINESS_SECONDS = 180
LOG_TAIL_LINES = 12
LOG_TAIL_CHARS = 1200


def service_log_tail(args):
    """Last service log lines, so a failed readiness check names its cause."""
    paths = []
    plist = getattr(args, "plist", None)
    if plist is not None and Path(plist).is_file():
        try:
            settings = plistlib.loads(Path(plist).read_bytes())
        except Exception:  # noqa: BLE001 - unreadable plist is not a readiness cause
            settings = {}
        for key in ("StandardErrorPath", "StandardOutPath"):
            if isinstance(settings.get(key), str):
                paths.append(Path(settings[key]))
    prefix = getattr(args, "prefix", None)
    if prefix is not None:
        paths.extend(
            [
                Path(prefix) / "logs/service.stderr.log",
                Path(prefix) / "logs/service.stdout.log",
            ]
        )
    seen = set()
    parts = []
    for path in paths:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            lines = resolved.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]
        except OSError:
            continue
        text = "\n".join(line.strip() for line in lines if line.strip())
        if text:
            parts.append(f"{resolved.name}: {text}")
    detail = "\n".join(parts)
    return detail[-LOG_TAIL_CHARS:] if detail else ""


def wait_health(args, release, version, *, expected_source=None, seconds=None):
    expected = release_source(release) if expected_source is None else expected_source
    if (
        not isinstance(expected.get("source_package_path"), str)
        or not Path(expected["source_package_path"]).is_absolute()
        or not isinstance(expected.get("source_tree_sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", expected.get("source_tree_sha256", ""))
        or type(expected.get("source_file_count")) is not int
        or expected["source_file_count"] <= 0
    ):
        raise RuntimeError("Expected daemon source identity is unavailable")
    window = READINESS_SECONDS if seconds is None else seconds
    deadline = time.monotonic() + window
    last = "no status response observed"
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            # Public CLI status also probes the agent inventory. Daemon readiness
            # depends on the authenticated health response, independent of CLI discovery.
            health = cli(release, args.config, "service", "status", timeout=min(8, remaining))
            if (
                health.get("version") == version
                and health.get("dispatcher_active")
                and health.get("runtime", {}).get("config_sha256") == sha(args.config)
                and all(
                    health.get("runtime", {}).get(key) == expected[key] for key in SOURCE_FIELDS
                )
            ):
                return health
            last = (
                f"status reported version={health.get('version')!r} "
                f"dispatcher_active={health.get('dispatcher_active')!r}"
            )
        except (RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            last = f"{type(exc).__name__}: {exc}"[:300]
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.5, remaining))
    logs = service_log_tail(args)
    message = f"New daemon readiness not proven within {window:g} seconds ({last})"
    raise RuntimeError(message + (f"\nService log:\n{logs}" if logs else ""))


def validate_service_owner(args):
    if args.service == "none" or not args.plist.exists():
        return
    if args.service == "systemd-user":
        text = args.plist.read_text()
        if (
            systemd_argument(args.config) not in text
            or '"serve"' not in text
            or "kirabridge" not in text
        ):
            raise RuntimeError(
                "Existing service is not the expected KiraBridge config; left untouched"
            )
        return
    previous = plistlib.loads(args.plist.read_bytes())
    argv = previous.get("ProgramArguments", [])
    alias_config = (
        len(argv) > 0
        and any(value == str(Path.home() / ".config/kirabridge/config.toml") for value in argv)
        and config_argument_matches(args, str(Path.home() / ".config/kirabridge/config.toml"))
    )
    if (
        previous.get("Label") != LABEL
        or (str(args.config) not in argv and not alias_config)
        or "serve" not in argv
        or "kirabridge.cli" not in argv
    ):
        raise RuntimeError("Existing service is not the expected KiraBridge config; left untouched")
    if alias_config:
        _validate_legacy_service_identity(args, previous, argv)


def config_argument_matches(args, value):
    """Accept only the canonical config path or its one documented Mac alias."""
    value = str(value)
    if value == str(args.config):
        return True
    canonical = Path.home() / "KiraBridge/LocalData/config/config.toml"
    alias = Path.home() / ".config/kirabridge/config.toml"
    if sys.platform != "darwin" or Path(args.config) != canonical or value != str(alias):
        return False
    alias_dir = alias.parent
    try:
        if (
            not canonical.is_absolute()
            or canonical.is_symlink()
            or not canonical.is_file()
            or canonical.stat().st_uid != os.getuid()
            or canonical.stat().st_mode & 0o077
            or not alias_dir.is_symlink()
            or alias_dir.resolve(strict=True) != canonical.parent.resolve(strict=True)
            or alias.is_symlink()
            or not alias.is_file()
            or alias.stat().st_uid != os.getuid()
            or alias.stat().st_mode & 0o077
            or not os.path.samefile(alias, canonical)
        ):
            return False
    except OSError:
        return False
    return True


def config_directory_argument_matches(args, value):
    """Accept only the canonical config directory or its exact legacy alias."""
    value = str(value)
    canonical = Path.home() / "KiraBridge/LocalData/config"
    expected_tunnel = Path(args.config).parent / "tunnel"
    if value == str(expected_tunnel):
        return expected_tunnel.is_dir() and not expected_tunnel.is_symlink()
    if sys.platform != "darwin" or Path(args.config) != canonical / "config.toml":
        return False
    mapped = legacy_config_path(args, value)
    target = Path(value) if value == str(canonical) else Path(mapped) if mapped else None
    if target is not None:
        try:
            info = target.stat()
            return (
                target.is_dir()
                and not target.is_symlink()
                and info.st_uid == os.getuid()
                and not info.st_mode & 0o077
            )
        except OSError:
            return False
    return False


def legacy_config_path(args, value):
    """Map an existing path below the fixed config alias to its canonical peer."""
    value = str(value)
    canonical_root = Path.home() / "KiraBridge/LocalData/config"
    alias_root = Path.home() / ".config/kirabridge"
    if sys.platform != "darwin" or Path(args.config) != canonical_root / "config.toml":
        return None
    try:
        if (
            canonical_root.is_symlink()
            or not alias_root.is_symlink()
            or alias_root.resolve(strict=True) != canonical_root.resolve(strict=True)
        ):
            return None
        root_info = canonical_root.stat()
        if root_info.st_uid != os.getuid() or root_info.st_mode & 0o077:
            return None
        candidate = Path(value)
        relative = candidate.relative_to(alias_root)
        if ".." in relative.parts or relative.is_absolute():
            return None
        target = canonical_root / relative
        if (
            candidate.is_symlink()
            or target.is_symlink()
            or not candidate.exists()
            or not target.exists()
            or not os.path.samefile(candidate, target)
        ):
            return None
        target_info = target.stat()
        if target_info.st_uid != os.getuid() or target_info.st_mode & 0o022:
            return None
        for parent in target.parents:
            if parent == canonical_root:
                break
            if parent.is_symlink():
                return None
        return str(target)
    except (OSError, ValueError):
        return None


def legacy_runtime_path(args, value):
    """Map one existing path beneath the fixed legacy alias to LocalData/runtime."""
    value = str(value)
    canonical_root = Path.home() / "KiraBridge/LocalData/runtime"
    alias_root = Path.home() / ".local/share/kirabridge"
    if sys.platform != "darwin" or Path(args.prefix) != canonical_root / "install":
        return None
    try:
        if (
            canonical_root.is_symlink()
            or not alias_root.is_symlink()
            or alias_root.resolve(strict=True) != canonical_root.resolve(strict=True)
        ):
            return None
        root_info = canonical_root.stat()
        if root_info.st_uid != os.getuid() or root_info.st_mode & 0o077:
            return None
        candidate = Path(value)
        relative = candidate.relative_to(alias_root)
        if ".." in relative.parts or relative.is_absolute():
            return None
        target = canonical_root / relative
        if not candidate.exists() or not target.exists():
            return None
        python_link = relative.parts[-3:] == (".venv", "bin", "python") and (
            _trusted_runtime_python_link(args, alias_root, canonical_root, relative)
        )
        if (candidate.is_symlink() or target.is_symlink()) and not python_link:
            return None
        resolved_candidate = candidate.resolve(strict=True)
        resolved_target = target.resolve(strict=True)
        resolved_root = canonical_root.resolve(strict=True)
        for parent in target.parents:
            if parent == canonical_root:
                break
            if parent.is_symlink():
                return None
        if (
            resolved_candidate != resolved_target
            or not os.path.samefile(candidate, target)
            or target.stat().st_uid != os.getuid()
            or target.stat().st_mode & 0o022
            or (
                not resolved_target.is_relative_to(resolved_root)
                and not (python_link and target.is_symlink())
            )
        ):
            return None
        return str(target)
    except (OSError, ValueError):
        return None


def _trusted_runtime_python_link(args, alias_root, canonical_root, relative):
    """Allow only the pinned current release or MCP sender venv Python link."""
    current_release_python = False
    current = args.prefix / "current.json"
    try:
        record = json.loads(current.read_text())
        version, commit = record.get("version"), record.get("commit")
        expected = (
            alias_root
            / "install/releases"
            / f"{version}-{str(commit)[:12]}"
            / "source/.venv/bin/python"
        )
        current_release_python = (
            isinstance(version, str)
            and isinstance(commit, str)
            and bool(re.fullmatch(r"[a-f0-9]{40}", commit))
            and record.get("source_commit") == commit
            and Path(record.get("release", "")) == expected.parents[3]
            and relative
            == Path("install/releases") / expected.parents[3].name / "source/.venv/bin/python"
        )
    except (OSError, ValueError, TypeError):
        pass
    if current_release_python:
        return True
    expected_mcp = Path("chat-events-http-runtime/integrations/chat-events/.venv/bin/python")
    if relative != expected_mcp:
        return False
    venv = canonical_root / expected_mcp.parent.parent
    runner = canonical_root / expected_mcp
    try:
        package_dirs = list(venv.glob("lib/python*/site-packages/mcp-*.dist-info"))
        if len(package_dirs) != 1 or package_dirs[0].name != "mcp-2.3.0.dist-info":
            return False
        metadata = (package_dirs[0] / "METADATA").read_text().splitlines()
        config = (venv / "pyvenv.cfg").read_text().splitlines()
        return (
            runner.is_symlink()
            and runner.exists()
            and os.access(runner, os.X_OK)
            and {"Name: mcp", "Version: 2.3.0"}.issubset(metadata)
            and "include-system-site-packages = false" in config
        )
    except (OSError, UnicodeError):
        return False


def _validate_legacy_service_identity(args, definition, argv):
    """Prove the old alias-backed service is the exact current managed release."""
    current = args.prefix / "current.json"
    if current.is_symlink() or not current.is_file():
        raise RuntimeError("Legacy service has no safe current installation record; preserved")
    try:
        record = json.loads(current.read_text())
        version, commit = record["version"], record["commit"]
        if (
            not isinstance(version, str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version)
            or not isinstance(commit, str)
            or not re.fullmatch(r"[a-f0-9]{40}", commit)
            or record.get("source_commit") != commit
            or record.get("config") != str(Path.home() / ".config/kirabridge/config.toml")
            or record.get("launcher") != str(args.launcher)
            or record.get("plist") != str(args.plist)
            or record.get("release") is None
        ):
            raise ValueError("record identity")
        release = args.prefix / "releases" / f"{version}-{commit[:12]}"
        expected_legacy_release = (
            Path.home() / ".local/share/kirabridge/install/releases" / f"{version}-{commit[:12]}"
        )
        if Path(record["release"]) != expected_legacy_release or Path(record["release"]).resolve(
            strict=True
        ) != release.resolve(strict=True):
            raise ValueError("release path")
        manifest_path = release / "release.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise ValueError("release manifest")
        manifest = json.loads(manifest_path.read_text())
        files, modes = manifest.get("files"), manifest.get("file_modes")
        if (
            manifest.get("version") != version
            or manifest.get("commit") != commit
            or manifest.get("source_commit") != commit
            or not isinstance(files, dict)
            or not files
            or not isinstance(modes, dict)
            or set(modes) != set(files)
            or record.get("files") != files
            or record.get("file_modes") != modes
        ):
            raise ValueError("manifest identity")
        for name, digest in files.items():
            member = bundle_member(release, name)
            if (
                member.is_symlink()
                or sha(member) != digest
                or stat.S_IMODE(member.stat().st_mode) != modes[name]
            ):
                raise ValueError("release file")
        backup = Path(record["backup"])
        journal = backup / "transaction.json"
        legacy_backup = Path.home() / ".local/share/kirabridge/install/backups" / backup.name
        canonical_backup = args.prefix / "backups" / backup.name
        if (
            backup != legacy_backup
            or backup.resolve(strict=True) != canonical_backup.resolve(strict=True)
            or journal.is_symlink()
            or not journal.is_file()
        ):
            raise ValueError("transaction path")
        transaction = json.loads(journal.read_text())
        if any(
            transaction.get(key) != value
            for key, value in {
                "release": str(record["release"]),
                "backup": str(backup),
                "version": version,
                "commit": commit,
                "source_commit": commit,
                "files": files,
                "file_modes": modes,
                "config": record["config"],
                "launcher": record["launcher"],
                "plist": record["plist"],
                "installed_wrapper_sha256": record["installed_wrapper_sha256"],
                "installed_plist_sha256": record["installed_plist_sha256"],
            }.items()
        ):
            raise ValueError("transaction identity")
        for path in (current, manifest_path, journal, backup):
            info = path.lstat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("record ownership or mode")
        expected = service_argv(Path(record["release"]), Path(record["config"]))
        if argv != expected or definition.get("Label") != LABEL:
            raise ValueError("service arguments")
        if record.get("installed_plist_sha256") != sha(args.plist):
            raise ValueError("service checksum")
        if record.get("installed_wrapper_sha256") != sha(args.launcher):
            raise ValueError("launcher checksum")
        expected_launcher = launcher_script(Path(record["release"]), Path(record["config"]))
        if args.launcher.read_text() != expected_launcher:
            raise ValueError("launcher content")
        loaded = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if loaded.returncode not in (0, 113):
            raise ValueError("launchd source query")
        if loaded.returncode == 0:
            recorded = re.search(r"(?m)^\s*path = (.+)$", loaded.stdout)
            program = re.search(r"(?m)^\s*program = (.+)$", loaded.stdout)
            arguments = re.search(r"(?ms)^\s*arguments = \{\n(.*?)^\s*\}", loaded.stdout)
            actual = (
                [line.strip() for line in arguments[1].splitlines() if line.strip()]
                if arguments
                else []
            )
            if (
                not recorded
                or Path(recorded[1].strip('"')) != args.plist
                or not program
                or program[1].strip() != expected[0]
                or actual != expected
            ):
                raise ValueError("loaded service source")
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as exc:
        raise RuntimeError("Legacy service identity could not be proven; left untouched") from exc


def snapshot_file(path, backup, name):
    if path.is_symlink():
        raise RuntimeError(f"Symlink file refused: {path}")
    if path.exists():
        atomic(
            backup / name,
            path.read_bytes(),
            path.stat().st_mode & 0o777,
            exact_mode=name.endswith(".before.plist"),
        )
        return True
    return False


def validate_destination(path, *, private=False):
    # Validate without chmod/chown. Standard macOS /var aliases are resolved by callers.
    if path.is_symlink():
        raise RuntimeError(f"Symlink destination refused: {path}")
    if path.exists():
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & (0o077 if private else 0o022):
            raise RuntimeError(f"Unsafe ownership/permissions, left unchanged: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise RuntimeError(f"Symlink parent refused: {parent}")
        if not parent.exists():
            continue
        info = parent.stat()
        if info.st_uid not in (0, os.getuid()) or (
            info.st_mode & 0o022 and not info.st_mode & 0o1000
        ):
            raise RuntimeError(f"Unsafe parent directory: {parent}")


def validate_launcher_owner(args):
    if args.launcher.is_symlink():
        raise RuntimeError("Symlink launcher refused")
    if not args.launcher.exists():
        return
    current = args.prefix / "current.json"
    if current.exists():
        recorded = json.loads(current.read_text()).get("installed_wrapper_sha256")
        if recorded and sha(args.launcher) == recorded:
            return
    # Recognize only the established plain KiraBridge launcher, never arbitrary shell code.
    text = ""
    try:
        text = args.launcher.read_text()
        tokens = shlex.split(text.split("\n", 1)[1])
    except (ValueError, IndexError, UnicodeError):
        tokens = []
    valid = (
        text.startswith("#!/bin/sh\n")
        and len(text.splitlines()) == 2
        and len(tokens) == 7
        and tokens[:1] == ["exec"]
        and tokens[2:5] == ["-m", "kirabridge.cli", "--config"]
        and tokens[5:6] == [str(args.config)]
        and tokens[6:] == ["$@"]
    )
    if not valid:
        raise RuntimeError("Unrecognized existing launcher preserved; manual migration required")


def kiros_launcher_text(release):
    return "#!/bin/sh\nexec " + shlex.quote(str(python(release).parent / "kiros")) + ' "$@"\n'


def kiros_generation(info):
    # Publishing with link/rename may change ctime. The write timestamp is stable.
    return [info.st_dev, info.st_ino, info.st_mtime_ns]


def kiros_launcher_identity(path, release):
    """Identify only the exact regular shim for a recorded KiraBridge release."""
    expected = kiros_launcher_text(release).encode()

    def identity(info):
        return (
            kiros_generation(info),
            info.st_uid,
            info.st_mode,
            info.st_size,
            info.st_ctime_ns,
        )

    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_size != len(expected)
        ):
            return None
        saved = identity(info)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if identity(os.fstat(stream.fileno())) != saved:
                return None
            if stream.read(len(expected) + 1) == expected and identity(path.lstat()) == saved:
                return saved
    except OSError:
        pass
    return None


def require_kiros_launcher(path, release, identity):
    if kiros_launcher_identity(path, release) != identity:
        raise FileExistsError(path)


def recorded_kiros_launcher(path, release, record):
    identity = kiros_launcher_identity(path, release)
    planned = record.get("planned")
    if identity and identity[0] == planned and record.get("observed") in (None, planned):
        return identity
    return None


def _private_kiros_record(path):
    raw, _ = _family_registry_bytes(path)

    def unique_pairs(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate KirOS migration evidence")
            value[key] = item
        return value

    return json.loads(raw, object_pairs_hook=unique_pairs)


def _managed_kiros_release(args, record):
    """Prove a historical manifest within the canonical managed release tree."""
    try:
        version, commit, pin = record["version"], record["commit"], record["kiros"]
        if (
            not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version)
            or not re.fullmatch(r"[a-f0-9]{40}", commit)
            or not re.fullmatch(r"[a-f0-9]{40}", pin)
        ):
            return None
        recorded = Path(record["release"])
        target = args.prefix / "releases" / f"{version}-{commit[:12]}"
        if recorded != target and legacy_runtime_path(args, str(recorded)) != str(target):
            return None
        if not target.is_dir() or target.resolve(strict=True) != target:
            return None
        validate_destination(target, private=True)
        manifest = _private_kiros_record(target / "release.json")
        if any(manifest.get(key) != record[key] for key in ("version", "commit", "kiros")):
            return None
        executable = python(recorded).parent / "kiros"
        expected = python(target).parent / "kiros"
        if executable != expected and legacy_runtime_path(args, str(executable)) != str(expected):
            return None
        if expected.is_symlink() or not expected.is_file() or not os.access(expected, os.X_OK):
            return None
        validate_destination(expected)
        return recorded, target
    except (OSError, RuntimeError, TypeError, ValueError, KeyError):
        return None


def _recorded_kiros_release_spelling(args, record):
    """Allow a canonicalized shim spelling only for the exact recorded release."""
    recorded = Path(record["release"])
    override = record.get("kiros_launcher_release")
    if override is None or override == str(recorded):
        return recorded
    if args is None:
        return None
    verified = _managed_kiros_release(args, record)
    return verified[1] if verified and override == str(verified[1]) else None


def _kiros_historical_records(args, path, old):
    """Bound the walk to genuine generation-recorded managed ancestors."""
    seen = set()
    for _ in range(64):
        if not isinstance(old, dict) or id(old) in seen:
            return
        seen.add(id(old))
        proof = old.get("kiros_write")
        if (
            old.get("kiros_launcher") == str(path)
            and "had_kiros" in old
            and old.get("had_kiros") not in {"preserved", "unsupported"}
            and isinstance(proof, dict)
            and isinstance(proof.get("observed"), list)
            and len(proof["observed"]) == 3
            and all(type(value) is int and value >= 0 for value in proof["observed"])
            and proof.get("planned") == proof["observed"]
        ):
            candidate = _managed_kiros_release(args, old)
            if candidate is not None:
                spelling = _recorded_kiros_release_spelling(args, old)
                if spelling is not None:
                    yield old, spelling
        old = old.get("previous")


def historical_kiros_ownership(args, path, old):
    """Adopt only the exact old generation or an explicit private owner repair receipt.

    Byte-equal copies alone do not prove ownership. The latter case additionally
    ties the archived prior shim to generation-recorded installer ancestry and
    the current shim to the owner's recorded *new* filesystem generation.
    """
    if not isinstance(old, dict):
        return None
    active_release = _managed_kiros_release(args, old)
    # The current active release must already have the canonical spelling.
    # An old shim may use the proven compatibility alias, not the rollback target.
    if active_release is None or active_release[0] != active_release[1]:
        return None
    records = list(_kiros_historical_records(args, path, old))
    for record, prior in records:
        identity = recorded_kiros_launcher(path, prior, record["kiros_write"])
        if identity:
            return prior, identity, {"kind": "historical-lineage", "source": str(prior)}

    # Verified explicit owner handoff: the active release has been repaired,
    # but current.json deliberately has not yet been changed.
    target = active_release[1]
    current = kiros_launcher_identity(path, target)
    if not current:
        return None
    current_sha = hashlib.sha256(kiros_launcher_text(target).encode()).hexdigest()
    backups = args.prefix / "backups"
    if not backups.is_dir() or backups.is_symlink():
        return None
    for folder in sorted(backups.glob("kiros-launcher-repair-*"), reverse=True)[:64]:
        try:
            validate_destination(folder, private=True)
            if (
                folder.resolve(strict=True) != folder
                or not folder.is_dir()
                or stat.S_IMODE(folder.stat().st_mode) != 0o700
            ):
                continue
            migration = _private_kiros_record(folder / "migration.json")
            generation = _private_kiros_record(folder / "generation.json")
            if (
                set(migration)
                != {
                    "source",
                    "target_release",
                    "before_sha256",
                    "after_sha256",
                    "current_record_untouched",
                }
                or set(generation)
                != {
                    "after_generation",
                    "after_sha256",
                    "target_release",
                    "launcher",
                }
                or migration["current_record_untouched"] is not True
                or migration["target_release"] != str(target)
                or generation["target_release"] != str(target)
                or migration["after_sha256"] != current_sha
                or generation["after_sha256"] != current_sha
                or generation["launcher"] != str(path)
                or generation["after_generation"] != current[0]
                or any(type(value) is not int for value in generation["after_generation"])
            ):
                continue
            for record, prior in records:
                number = record["version"].removeprefix("0.8.0rc")
                if (
                    migration["source"] == f"RC{number} historical exact managed launcher"
                    and migration["before_sha256"]
                    == hashlib.sha256(kiros_launcher_text(prior).encode()).hexdigest()
                    and kiros_launcher_identity(folder / "kiros.before", prior)
                ):
                    return (
                        target,
                        current,
                        {
                            "kind": "owner-repair",
                            "source": str(prior),
                            "receipt": str(folder),
                        },
                    )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            continue
    return None


def publish_kiros_launcher(path, release, record, persist, *, replace_guard=None):
    def plan(info):
        record["planned"] = kiros_generation(info)
        record["observed"] = None
        persist()

    try:
        atomic(
            path,
            kiros_launcher_text(release),
            0o700,
            exact_mode=True,
            before_replace=replace_guard,
            no_replace=replace_guard is None,
            before_publish=plan,
        )
    except FileExistsError:
        return False
    if not recorded_kiros_launcher(path, release, record):
        return False
    record["observed"] = record["planned"]
    persist()
    return True


def restore_kiros_backup(path, release, previous, backup, owned):
    """Restore a legacy backup or remove a shim whose ownership was established."""

    def unchanged():
        require_kiros_launcher(path, release, owned)

    try:
        if previous == "file":
            saved = backup / "kiros.before"
            atomic(
                path,
                saved.read_bytes(),
                stat.S_IMODE(saved.stat().st_mode),
                exact_mode=True,
                before_replace=unchanged if owned else None,
                no_replace=not owned,
            )
        elif previous == "symlink":
            target = (backup / "kiros.before.symlink").read_text()
            if owned:
                unchanged()
                path.unlink(missing_ok=True)
            path.symlink_to(target)
        elif owned:
            unchanged()
            path.unlink(missing_ok=True)
    except FileExistsError:
        # A separate command appeared before the mutation was admitted.
        return


def restore_kiros_launcher(active, backup, persist, *, args=None):
    path, previous = Path(active["kiros_launcher"]), active.get("had_kiros")
    if previous in {"preserved", "unsupported"}:
        return
    release = _recorded_kiros_release_spelling(args, active)
    if release is None:
        raise RuntimeError("Managed KirOS release spelling cannot be confirmed; recovery preserved")
    if "kiros_write" not in active:
        # Old installer journals had no generation. Preserve their recorded recovery.
        present = os.path.lexists(path)
        owned = kiros_launcher_identity(path, release) if present else None
        if owned or not present:
            restore_kiros_backup(path, release, previous, backup, owned)
        return

    owned = recorded_kiros_launcher(path, release, active["kiros_write"])
    if previous == "managed":

        def unchanged():
            require_kiros_launcher(path, release, owned)

        earlier = active["previous"]
        earlier_release = Path(earlier["release"])
        adopted = active.get("kiros_migration") or active.get("kiros_lineage_adopted")
        if adopted:
            if not earlier.get("kiros"):
                # The earlier release has no CLI: remove only our confirmed shim.
                if owned:
                    restore_kiros_backup(path, release, None, backup, owned)
                return
            verified = _managed_kiros_release(args, earlier) if args is not None else None
            if verified is None:
                raise RuntimeError(
                    "Previous managed KirOS release cannot be confirmed; recovery preserved"
                )
            earlier_release = verified[1]
        recovery = active.setdefault("kiros_restore", {"planned": None, "observed": None})
        # A retry may find the previous shim already published by this rollback.
        if not recorded_kiros_launcher(path, earlier_release, recovery):
            if not owned or not publish_kiros_launcher(
                path, earlier_release, recovery, persist, replace_guard=unchanged
            ):
                return
        recovery["observed"] = recovery["planned"]
        earlier["kiros_write"] = dict(recovery)
        if adopted:
            # Keep canonical ownership on subsequent rollback steps as well,
            # without changing the historical release/service path itself.
            earlier["kiros_launcher"] = str(path)
            earlier["kiros_launcher_release"] = str(earlier_release)
            earlier["kiros_lineage_adopted"] = True
            if earlier.get("had_kiros") in {"preserved", "unsupported"}:
                earlier["had_kiros"] = "managed"
        persist()
    elif owned:
        restore_kiros_backup(path, release, previous, backup, owned)


def _db_schema(path):
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def _release_db_schema(release):
    target = run(
        [
            python(release),
            "-c",
            "from kirabridge.task_manager.store import SCHEMA_VERSION; print(SCHEMA_VERSION)",
        ],
        capture=True,
        timeout=10,
    )
    text = target.decode() if isinstance(target, bytes) else str(target)
    return int(text.strip().splitlines()[-1])


def db_backup_needed(dbpath, release):
    """Back the database up only when the target release changes its schema_version.

    Rollback preserves the live database. Unknown on either side means: back up.
    """
    try:
        return _release_db_schema(release) != _db_schema(dbpath)
    except Exception:  # noqa: BLE001 - fail safe: unknown schema -> keep the backup
        return True


def require_diagnostic_compatibility(db, release):
    """The schema 2 runtime cannot read the archived audit chain in schema 3."""
    if db is None or db.execute("PRAGMA user_version").fetchone()[0] != 3:
        return
    if release is not None:
        try:
            if _release_db_schema(release) >= 3:
                return
        except (OSError, RuntimeError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
    raise RuntimeError(
        "DIAGNOSTIC ARCHIVE COMPATIBILITY: keep the live database and select a runtime "
        "that supports audit archive schema 3. No service switch."
    )


def require_queue_compatibility(config, release):
    """Old runtimes ignore delivery holds: never resume their worker on such a store."""
    path = state_file(config)
    if release is None or not path.exists():
        return
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='queue_holds' AND type='table'"
        ).fetchone()
        held = exists and db.execute("SELECT 1 FROM queue_holds LIMIT 1").fetchone()
    if not held:
        return
    try:
        run(
            [python(release), "-c", "from kirabridge.queue_management import QueueManager"],
            capture=True,
            timeout=10,
        )
    except (RuntimeError, subprocess.TimeoutExpired):
        raise RuntimeError(
            "QUEUE COMPATIBILITY: target runtime ignores delivery withdrawals. "
            "No service switch; preserve queue/audit and use a queue-aware runtime. "
            "Never delete holds or restore a database backup to force rollback."
        ) from None


def desktop_module(args):
    path = Path(__file__).with_name("desktop.py")
    if path.is_symlink():
        raise RuntimeError("Desktop installer symlink refused")
    manifest = json.loads((args.bundle / "release.json").read_text())
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest.get("files", {}).get("installer/desktop.py"):
        raise RuntimeError("Desktop installer checksum mismatch")
    module = types.ModuleType("_kirabridge_desktop_installer")
    exec(compile(data, str(path), "exec"), module.__dict__)
    return module


def launcher_script(release, config):
    return (
        "#!/bin/sh\nexec "
        + shlex.quote(str(python(release)))
        + " -m kirabridge.cli --config "
        + shlex.quote(str(config))
        + ' "$@"\n'
    )


def service_argv(release, config):
    return [
        str(python(release)),
        *["-m", "kirabridge.cli", "--config", str(config)],
        *["serve", "--transport", "http"],
    ]


def pinned_service_environment(environment):
    """Keep a release service from importing code through ambient Python overrides."""
    if not isinstance(environment, dict):
        return environment
    return {key: value for key, value in environment.items() if key not in PYTHON_SERVICE_OVERRIDES}


def running_release_health(args, release, version):
    """Health of a loaded bridge already serving exactly *release*, else None.

    Launcher and service definition must already be the ones this release would
    write, so a desktop-only update leaves the bridge running untouched.
    """
    if args.service != "launchd":
        return None
    try:
        definition = plistlib.loads(args.plist.read_bytes())
        if (
            definition.get("ProgramArguments") != service_argv(release, args.config)
            or args.launcher.read_text() != launcher_script(release, args.config)
            or not loaded(args)
        ):
            return None
        return wait_health(args, release, version, seconds=60)
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.TimeoutExpired,
        plistlib.InvalidFileException,
    ):
        return None


def _auxiliary_runtime_matches(args, old, release, manifest, previous_health):
    """Prove the installed payload and dependencies retained by auxiliary services."""
    bundle = json.loads(bundle_member(args.bundle, "release.json").read_text())
    if (
        any(bundle[key] != manifest[key] for key in ("commit", "version"))
        or any(
            old.get(key) != manifest.get(key)
            for key in ("version", "lock_sha256", "threaddesk", "kiros", "tollgate")
        )
        or "payload/uv.lock" not in bundle["files"]
    ):
        return False
    expected_source = release_source(release)
    if any(
        previous_health["runtime"].get(key) != expected_source[key]
        for key in ("source_tree_sha256", "source_file_count")
    ):
        return False
    previous_release = Path(old["release"])
    for member, expected_hash in bundle["files"].items():
        if not member.startswith("payload/"):
            continue
        path = "source/" + member.removeprefix("payload/")
        if any(
            sha(bundle_member(root, path)) != expected_hash for root in (previous_release, release)
        ):
            return False
    return True


def activate(args, release):
    english = getattr(args, "language", "de") == "en"
    preserve_aux = getattr(args, "preserve_aux_services", False)
    local_desktop = preserve_aux and getattr(args, "desktop", False)
    if preserve_aux and (
        not getattr(args, "bundle", None)
        or args.service != "launchd"
        or LABEL != "com.kirabridge.bridge"
    ):
        raise RuntimeError("Preserving auxiliary services requires the standard macOS bundle")
    require_visible_terminal(args)
    validate_service_owner(args)
    validate_launcher_owner(args)
    if not preserve_aux:
        fresh_config(args, release)
        validate_service_owner(args)
    config_before = args.config.read_bytes()
    config = settings(args.config)
    credentials = Path(config["credentials_file"]) if config.get("credentials_file") else None
    credential_hash = sha(credentials) if credentials else None
    current = args.prefix / "current.json"
    old = json.loads(current.read_text()) if current.exists() else None
    manifest = json.loads((release / "release.json").read_text())
    if local_desktop and (
        not old or old["release"] != str(release) or old.get("commit") != manifest["commit"]
    ):
        raise RuntimeError("Local desktop update requires the same installed release")
    preserved_health = None
    if preserve_aux and not local_desktop:
        if old:
            preserved_health = running_release_health(args, Path(old["release"]), old["version"])
        if preserved_health is None:
            raise RuntimeError(
                "Preserving auxiliary services requires the verified running release"
            )
        if not _auxiliary_runtime_matches(args, old, release, manifest, preserved_health):
            raise RuntimeError("Cannot preserve auxiliary services across runtime changes")
    chat_events_sender_digest = (
        old.get("chat_events_sender_sha256")
        if local_desktop
        else preflight_localdata_aux_services(args, release)
    )
    canonical_service_environment = (
        old.get("canonical_service_environment")
        if local_desktop
        else preflight_localdata_bridge_environment(args)
    )
    same_release = old and old["release"] == str(release)
    repair_needed = (
        same_release
        and manifest.get("kiros")
        and not getattr(args, "bridge_only", False)
        and old.get("had_kiros") == "preserved"
        and historical_kiros_ownership(args, args.launcher.with_name("kiros"), old)
    )
    if same_release and not getattr(args, "desktop", False) and not repair_needed:
        if args.service != "none":
            if not loaded(args):
                start_service(args)
            wait_health(args, release, manifest["version"])
        report_summary(
            f"KiraBridge {manifest['version']} is already running"
            if english
            else f"KiraBridge {manifest['version']} ist bereits aktiv",
            [
                ("Source" if english else "Quellstand", manifest["commit"][:12]),
                ("Status", "Active and verified" if english else "Aktiviert und geprüft"),
            ],
        )
        return
    backup = args.prefix / "backups" / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
    private_dir(backup)
    had_wrapper = snapshot_file(args.launcher, backup, "launcher.before")
    kiros_path = args.launcher.with_name("kiros") if manifest.get("kiros") else None
    if getattr(args, "bridge_only", False):
        kiros_path = None
    had_kiros = None
    prior_kiros_release = None
    prior_kiros_identity = None
    kiros_migration = None
    if kiros_path and os.path.lexists(kiros_path):
        had_kiros = "preserved"
        if (
            old
            and old.get("kiros")
            and old.get("kiros_launcher") == str(kiros_path)
            and "had_kiros" in old
            and old["had_kiros"] not in {"preserved", "unsupported"}
        ):
            prior_kiros_release = _recorded_kiros_release_spelling(args, old)
            if prior_kiros_release is None:
                prior_kiros_identity = None
            elif "kiros_write" in old:
                record = old["kiros_write"]
                if record.get("observed") is not None:
                    prior_kiros_identity = recorded_kiros_launcher(
                        kiros_path, prior_kiros_release, record
                    )
            else:
                prior_kiros_identity = kiros_launcher_identity(kiros_path, prior_kiros_release)
            if prior_kiros_identity is not None:
                had_kiros = "managed"
        if had_kiros == "preserved":
            proven = historical_kiros_ownership(args, kiros_path, old)
            if proven is not None:
                prior_kiros_release, prior_kiros_identity, kiros_migration = proven
                # Preserve the exact prior shim privately before touching the global path.
                require_kiros_launcher(kiros_path, prior_kiros_release, prior_kiros_identity)
                atomic(
                    backup / "kiros.before",
                    kiros_launcher_text(prior_kiros_release),
                    0o700,
                    exact_mode=True,
                    no_replace=True,
                )
                had_kiros = "managed"
    had_plist = (
        snapshot_file(args.plist, backup, "service.before.plist")
        if args.service != "none"
        else False
    )
    atomic(backup / "config.before.toml", config_before)
    if credentials:
        snapshot_file(credentials, backup, "credentials.before.json")
    was_loaded = loaded(args)
    if preserved_health is not None and not was_loaded:
        raise RuntimeError("Previously verified Core stopped before the update; preserved")
    systemd_enabled_before = None
    if args.service == "systemd-user":
        systemd_enabled_before = _systemctl(
            args, "is-enabled", "--", args.plist.name
        ).stdout.strip()
        if systemd_enabled_before not in {
            "",
            "enabled",
            "enabled-runtime",
            "disabled",
            "static",
            "indirect",
            "not-found",
        }:
            raise RuntimeError("Unsupported existing user-unit enablement; preserved")
    config_after, threaddesk_plan = config_before, None
    library = manifest.get("threaddesk")
    if library:
        values = {"source_root": library["source_root"], "command": str(python(release))}
        updated = threaddesk_config(config_before.decode(), values)
        if updated is None:
            report(
                "note",
                "ThreadDesk-Konfiguration nicht umgestellt",
                detail="Kein passender [threaddesk]-Abschnitt; bleibt unverändert",
            )
        elif updated.encode() != config_before:
            section = tomllib.loads(config_before.decode())["threaddesk"]
            threaddesk_plan = {
                "previous": {key: section[key] for key in TD_KEYS},
                "installed": values,
            }
            config_after = updated.encode()
    # Same release, desktop update only: a bridge already healthy on this release
    # keeps running; only the desktop app and its companion services switch.
    previous_health = None
    if old and old["release"] == str(release) and getattr(args, "desktop", False):
        if threaddesk_plan is None and (
            not kiros_path
            or had_kiros == "preserved"
            or (
                had_kiros == "managed"
                and not kiros_migration
                and isinstance(old.get("kiros_write"), dict)
            )
        ):
            previous_health = running_release_health(args, release, manifest["version"])
    desktop_only = previous_health is not None
    if local_desktop and not desktop_only:
        raise RuntimeError("Local desktop update requires a verified healthy running release")
    if desktop_only:
        report("ok", "Dienst läuft bereits auf diesem Release", detail="Kein Neustart nötig")
    elif args.service != "none":
        if was_loaded:
            previous_health = preserved_health or wait_previous_health(release, args.config)
        else:
            try:
                previous_health = cli(release, args.config, "service", "status", timeout=8)
            except (RuntimeError, subprocess.TimeoutExpired, ValueError):
                previous_health = None
        if previous_health and not was_loaded:
            raise RuntimeError("Backend runs outside expected launchd service; no switch")
    before = {
        **manifest,
        "previous": old,
        "release": str(release),
        "backup": str(backup),
        "had_wrapper": had_wrapper,
        "had_plist": had_plist,
        "was_loaded": was_loaded,
        "systemd_enabled_before": systemd_enabled_before,
        "previous_version": (previous_health or {}).get("version"),
        "previous_source": {
            key: (previous_health or {}).get("runtime", {}).get(key) for key in SOURCE_FIELDS
        },
        "config": str(args.config),
        "prefix": str(args.prefix),
        **(
            {"chat_events_sender_sha256": chat_events_sender_digest}
            if chat_events_sender_digest
            else {}
        ),
        "canonical_path_migration": (
            str(args.config) == str(Path.home() / "KiraBridge/LocalData/config/config.toml")
            and str(args.prefix) == str(Path.home() / "KiraBridge/LocalData/runtime/install")
            and config_argument_matches(args, str(Path.home() / ".config/kirabridge/config.toml"))
        ),
        "canonical_service_environment": canonical_service_environment,
        "launcher": str(args.launcher),
        "plist": str(args.plist),
        "service": args.service,
        **({"preserve_aux_services": True} if preserve_aux else {}),
        **({"desktop_local_only": True} if local_desktop else {}),
        **({"threaddesk_config": threaddesk_plan} if threaddesk_plan else {}),
        **({"kiros_migration": kiros_migration} if kiros_migration else {}),
        **(
            {"kiros_lineage_adopted": True}
            if had_kiros == "managed" and old and old.get("kiros_lineage_adopted")
            else {}
        ),
        **(
            {
                "kiros_launcher": str(kiros_path),
                "had_kiros": had_kiros,
                # Desktop-only keeps the recorded, still verified kiros launcher.
                "kiros_write": (
                    dict(old["kiros_write"])
                    if desktop_only and had_kiros == "managed" and not kiros_migration
                    else {"planned": None, "observed": None}
                ),
            }
            if kiros_path
            else {}
        ),
    }
    jwrite(backup / "transaction.json", before)
    if getattr(args, "desktop", False):
        before["desktop"] = desktop_module(args).snapshot(
            types.SimpleNamespace(**globals()),
            args,
            release,
            old,
            backup,
            desktop_only=desktop_only,
            local_only=local_desktop,
        )
        jwrite(backup / "transaction.json", before)
    report("phase", "Sichern und umschalten")
    report(
        "ok",
        "Rückweg gesichert",
        detail=f"{short(backup)} · Konfiguration und Zugangsdaten bleiben erhalten",
    )
    try:
        if desktop_only:
            if args.config.read_bytes() != config_before or (
                credentials and sha(credentials) != credential_hash
            ):
                raise RuntimeError(
                    "Configuration/credentials changed during preparation; no switch"
                )
            require_visible_terminal(args)
            # Bridge, launcher and service definition stay as they are.
            before["installed_wrapper_sha256"] = sha(args.launcher)
            before["installed_plist_sha256"] = sha(args.plist)
            jwrite(current, before)
        else:
            with idle_guard(args.config) as guarded_db:
                require_queue_compatibility(args.config, release)
                dbpath = state_file(args.config)
                require_diagnostic_compatibility(guarded_db, release)
                if dbpath.exists() and db_backup_needed(dbpath, release):
                    with (
                        contextlib.closing(
                            sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)
                        ) as reader,
                        contextlib.closing(
                            sqlite3.connect(backup / "bridge.before.sqlite3")
                        ) as writer,
                    ):
                        reader.backup(writer)
                if args.config.read_bytes() != config_before or (
                    credentials and sha(credentials) != credential_hash
                ):
                    raise RuntimeError(
                        "Configuration/credentials changed during preparation; no switch"
                    )
                require_visible_terminal(args)
                if (before.get("desktop") or {}).get("app"):
                    desktop_module(args).require_app_exchange(backup)
                jwrite(current, before)  # Durable recovery record before any switch.
                stop_service(args)
                atomic(args.launcher, launcher_script(release, args.config), 0o700)
                if kiros_path and had_kiros != "preserved":

                    def unchanged_kiros():
                        require_kiros_launcher(
                            kiros_path, prior_kiros_release, prior_kiros_identity
                        )
                        if kiros_migration and historical_kiros_ownership(
                            args, kiros_path, old
                        ) != (prior_kiros_release, prior_kiros_identity, kiros_migration):
                            raise FileExistsError(kiros_path)

                    def persist_kiros():
                        jwrite(current, before)
                        jwrite(backup / "transaction.json", before)

                    if not publish_kiros_launcher(
                        kiros_path,
                        release,
                        before["kiros_write"],
                        persist_kiros,
                        replace_guard=unchanged_kiros if prior_kiros_identity else None,
                    ):
                        had_kiros = before["had_kiros"] = "preserved"
                        persist_kiros()
                if had_kiros == "preserved":
                    report("note", "Globaler kiros-Pfad unverändert", detail=short(kiros_path))
                if args.service == "systemd-user":
                    atomic(args.plist, systemd_unit(release, service_argv(release, args.config)))
                elif args.service != "none":
                    plist = (
                        plistlib.loads((backup / "service.before.plist").read_bytes())
                        if had_plist
                        else {
                            "Label": LABEL,
                            "ProcessType": "Standard",
                            "RunAtLoad": True,
                            "KeepAlive": {"SuccessfulExit": False},
                            "ThrottleInterval": 3,
                            "Umask": 0o077,
                            "EnvironmentVariables": {"HOME": str(Path.home()), "PATH": os.defpath},
                        }
                    )
                    # Interactive HTTP callers cannot wait for idle desktop I/O.
                    if plist.get("ProcessType") == "Background":
                        plist["ProcessType"] = "Standard"
                    if "EnvironmentVariables" in plist:
                        plist["EnvironmentVariables"] = pinned_service_environment(
                            plist["EnvironmentVariables"]
                        )
                    if before.get("canonical_service_environment"):
                        plist = apply_canonical_service_environment(
                            plist, before["canonical_service_environment"]
                        )
                    plist["ProgramArguments"] = service_argv(release, args.config)
                    logs = args.prefix / "logs"
                    private_dir(logs)
                    plist.setdefault("StandardOutPath", str(logs / "service.stdout.log"))
                    plist.setdefault("StandardErrorPath", str(logs / "service.stderr.log"))
                    atomic(args.plist, plistlib.dumps(plist))
                if threaddesk_plan:
                    # Bundled library and this release's Python; only these two values change.
                    write_config(
                        args,
                        config_after,
                        release=release,
                        backup=backup,
                        expected_before=config_before,
                    )
                before["installed_wrapper_sha256"] = sha(args.launcher)
                if args.service != "none":
                    before["installed_plist_sha256"] = sha(args.plist)
                jwrite(current, before)
            # Shutdown may need SQLite writes. Do not wait for launchd to replace a
            # stopping process while our idle guard still holds its writer reservation.
            start_service(args)
            if args.service != "none":
                health = wait_health(args, release, manifest["version"])
                report(
                    "ok",
                    "Dienst läuft",
                    detail=f"Version {health['version']} · PID {health['runtime']['pid']}",
                )
        if before.get("desktop"):
            desktop_module(args).activate(
                types.SimpleNamespace(**globals()), args, release, before, current
            )
            report(
                "ok",
                "Desktop-App und Freigabekonsole aktualisiert"
                if local_desktop
                else "Desktop-App, Konsole und Dienste aktualisiert",
            )
    except Exception as activation_error:
        if current.exists() and json.loads(current.read_text()).get("backup") == str(backup):
            report(
                "warn",
                "Umschaltung fehlgeschlagen",
                detail="Der Rückweg wird unter erneuter Leerlaufprüfung versucht",
            )
            try:
                if desktop_only:
                    # The bridge was never touched: put back only the desktop
                    # parts, then the unchanged previous record.
                    desktop_module(args).restore(
                        types.SimpleNamespace(**globals()), before, current
                    )
                    jwrite(current, old)
                else:
                    rollback(args, _compensating=True)
            except Exception as rollback_error:
                detail = (
                    f"Aktivierung fehlgeschlagen ({_safe_failure_detail(activation_error)}); "
                    "automatischer Rückweg fehlgeschlagen "
                    f"({_safe_failure_detail(rollback_error)}); "
                    "Transaktionsjournal für Fortsetzung erhalten"
                )
                report("fail", "Automatischer Rückweg fehlgeschlagen", detail=detail)
                raise RuntimeError(detail) from rollback_error
        raise
    assert args.config.read_bytes() == config_after, "Configuration changed"
    assert not credentials or sha(credentials) == credential_hash, "Credentials changed"
    if args.service != "none" and not local_desktop:
        final_check(args, release)
    # Only after the new release is active and verified; never fails the upgrade.
    aux_records, aux_problems = [], []
    if not preserve_aux:
        aux_records, aux_problems = sync_aux_services(
            args,
            release,
            backup,
            restart_tunnel=not _desktop_chatgpt_owned(before),
            transaction=before,
        )
    for label, problem in aux_problems:
        report("warn", f"Zusatzdienst {label.removeprefix(AUX_PREFIX)}", detail=problem)
    if not preserve_aux:
        with contextlib.suppress(Exception):  # housekeeping never fails an upgrade
            prune_install_history(args, json.loads(current.read_text()))
    if before.get("desktop") and not local_desktop:
        try:
            folder = ensure_macos_family_folder(release)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            report(
                "note",
                "Family-Ordner konnte nicht angelegt werden",
                detail=_safe_failure_detail(error),
            )
        else:
            report("ok", "KiraBridge-Ordner im Familienverzeichnis", detail=short(folder))
            try:
                if set_family_folder_icon(folder, release, manifest):
                    report("ok", "KiraBridge-Finder-Icon gesetzt")
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                report(
                    "note",
                    "Finder-Ordnericon konnte nicht bestätigt werden",
                    detail=_safe_failure_detail(error),
                )
    kiros_command = python(release).parent / "kiros" if had_kiros == "preserved" else kiros_path
    report_summary(
        f"KiraBridge {manifest['version']} is installed"
        if english
        else f"KiraBridge {manifest['version']} ist installiert",
        [
            ("Source" if english else "Quellstand", manifest["commit"][:12]),
            ("Kept", "Settings, credentials and permissions")
            if english
            else ("Erhalten", "Konfiguration, Zugangsdaten und Rechte"),
            *(
                [("ThreadDesk", Path(threaddesk_plan["installed"]["source_root"]).parent.name)]
                if threaddesk_plan
                else []
            ),
            *(
                [("KirOS", f"{short(kiros_command)} · {manifest['kiros'][:12]}")]
                if kiros_path
                else []
            ),
            *(
                [
                    ("Other services", f"{len(aux_records)} updated")
                    if english
                    else ("Zusatzdienste", f"{len(aux_records)} umgestellt")
                ]
                if aux_records
                else []
            ),
            *(
                [
                    (
                        "Services pending" if english else "Zusatzdienste offen",
                        ", ".join(label for label, _ in aux_problems),
                    )
                ]
                if aux_problems
                else []
            ),
            ("Backup" if english else "Rückweg", short(backup)),
        ],
    )


KEEP_BACKUPS = 5
KEEP_RELEASES_EXTRA = 1


def _record_release(record):
    value = (record or {}).get("release")
    return Path(value) if value else None


def prune_install_history(args, current_record):
    """Bound future growth after a verified install; never touches data or running releases."""
    removed = {"backups": 0, "releases": 0}
    keep_backup = Path(current_record["backup"]) if current_record.get("backup") else None
    backups = args.prefix / "backups"
    if backups.is_dir() and not backups.is_symlink():
        found = sorted(
            (
                p
                for p in backups.iterdir()
                if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", p.name)
                and p.is_dir()
                and not p.is_symlink()
            ),
            key=lambda p: p.name,
            reverse=True,
        )
        keep = [p for p in found if p == keep_backup]
        keep += [p for p in found if p != keep_backup][: max(KEEP_BACKUPS - len(keep), 0)]
        for path in found:
            if path not in keep:
                shutil.rmtree(path, ignore_errors=True)
                removed["backups"] += 1
    releases = args.prefix / "releases"
    if releases.is_dir() and not releases.is_symlink():
        config = getattr(args, "config", None)
        tunnel_references = _tunnel_release_references(config)
        if tunnel_references is None:
            return removed
        protected = {
            _record_release(current_record),
            _record_release(current_record.get("previous")),
        }
        for row in (current_record.get("desktop") or {}).get("services", []):
            migration = row.get("tunnel_profile")
            if migration:
                protected.add(Path(migration["rollback_release"]))
        # Anything a service definition or launcher still points at is in use.
        references = [args.launcher, args.plist]
        references += (
            sorted(args.plist.parent.glob(f"{AUX_PREFIX}*")) if args.plist.parent.is_dir() else []
        )
        text = ""
        for ref in references:
            with contextlib.suppress(OSError):
                text += ref.read_text(errors="ignore")
        found = sorted(
            (
                p
                for p in releases.iterdir()
                if not p.name.startswith(".") and p.is_dir() and not p.is_symlink()
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        desktop_helpers = None
        kiros_shim = args.launcher.with_name("kiros")
        for path in found:
            # Even a preserved shim must not have its exact referenced runtime
            # pruned. Ownership/adoption still requires the separate generation proof.
            if kiros_launcher_identity(kiros_shim, path):
                protected.add(path)
            if sys.platform == "darwin":
                try:
                    relative = path.relative_to(Path.home() / "KiraBridge/LocalData/runtime")
                    alias = Path.home() / ".local/share/kirabridge" / relative
                    if legacy_runtime_path(args, str(alias)) == str(
                        path
                    ) and kiros_launcher_identity(kiros_shim, alias):
                        protected.add(path)
                except (OSError, ValueError):
                    pass
            if kiros_shim.is_symlink():
                try:
                    if kiros_shim.resolve(strict=True).is_relative_to(path):
                        protected.add(path)
                except (OSError, RuntimeError):
                    pass
            kirOS_app = path / "native/KirOS.app"
            if not kirOS_app.exists() and not kirOS_app.is_symlink():
                continue
            if kirOS_app.is_symlink() or not kirOS_app.is_dir():
                protected.add(path)
                continue
            if desktop_helpers is None:
                desktop_helpers = desktop_module(args)
            if desktop_helpers.app_processes(kirOS_app, "KirOS"):
                protected.add(path)
        used = {
            p
            for p in found
            if p in protected
            or str(p) in text
            or any(str(p) in ref or p.name + "/" in ref for ref in tunnel_references)
        }
        spare = [p for p in found if p not in used][:KEEP_RELEASES_EXTRA]
        unused = [p for p in found if p not in used and p not in spare]
        if unused and _tunnel_release_references(config) != tunnel_references:
            return removed
        for path in unused:
            shutil.rmtree(path, ignore_errors=True)
            removed["releases"] += 1
    return removed


def rollback(args, *, _compensating=False):
    # Recovery restores only the already recorded old definitions. Loss of UI
    # after a failed switch must not prevent this guarded compensation.
    if not _compensating:
        require_visible_terminal(args)
    report("phase", "Vorherige Version wiederherstellen")
    current = args.prefix / "current.json"
    if not current.exists():
        raise RuntimeError("No activated version/recovery record")
    active = json.loads(current.read_text())
    if (
        sys.platform == "darwin"
        and active.get("desktop")
        and (active["desktop"].get("app") != str(SYSTEM_APPLICATIONS / "KiraBridge.app"))
    ):
        raise RuntimeError("Legacy user-local app rollback requires explicit canonical migration")
    core_already_restored = active.get("rollback_core_restored", False)
    for key in ("config", "launcher", "plist", "service"):
        if key == "config" and config_argument_matches(args, active[key]):
            continue
        if str(getattr(args, key)) != active[key]:
            raise RuntimeError("Rollback arguments differ from activation; no switch")
    validate_service_owner(args)
    backup = Path(active["backup"])
    for path, key in [
        (args.launcher, "installed_wrapper_sha256"),
        (args.plist, "installed_plist_sha256"),
    ]:
        expected_key = "restored_" + key if active.get("rollback_core_restored") else key
        if expected_key in active and (
            (sha(path) if path.exists() else None) != active[expected_key]
        ):
            raise RuntimeError(
                "Installed definition changed since activation; preserve and review first"
            )
    if active.get("desktop_local_only") is True:
        previous = active.get("previous") or {}
        desktop = active.get("desktop") or {}
        services = desktop.get("services", [])
        approval_label = "com.kirabridge.approvals"
        approval_path = Path.home() / "Library/LaunchAgents" / f"{approval_label}.plist"
        if (
            previous.get("release") != active["release"]
            or previous.get("commit") != active["commit"]
            or active.get("preserve_aux_services") is not True
            or desktop.get("app") != str(SYSTEM_APPLICATIONS / "KiraBridge.app")
            or [(row["name"], row["label"], row["path"]) for row in services]
            != [("approvals", approval_label, str(approval_path))]
            or active.get("aux_services")
        ):
            raise RuntimeError("Local desktop rollback scope differs from recorded activation")
        if not running_release_health(args, Path(active["release"]), active["version"]):
            raise RuntimeError("Local desktop rollback requires the verified running release")
        if not _compensating:
            require_visible_terminal(args)
        desktop_module(args).restore(types.SimpleNamespace(**globals()), active, current)
        jwrite(current, previous)
        report("ok", "Vorherige Desktop-App und Freigabekonsole wiederhergestellt")
        return
    # Earlier failed attempts may already have rolled back to the release below them.
    restored_identity = active.get("previous")
    while (
        restored_identity
        and restored_identity.get("rollback_core_restored")
        and restored_identity.get("previous")
    ):
        restored_identity = restored_identity["previous"]
    # Under load the bridge may hold its writer lock for a while; keep retrying.
    with idle_guard(args.config, retry_seconds=LOCK_RETRY_SECONDS) as guarded_db:
        if active["was_loaded"] or active["had_wrapper"] or active["had_plist"]:
            require_diagnostic_compatibility(guarded_db, _record_release(restored_identity))
        require_queue_compatibility(args.config, _record_release(active.get("previous")))
        if not _compensating:
            require_visible_terminal(args)
        if not active.get("rollback_core_restored"):
            desktop = active.get("desktop") or {}
            if desktop.get("app_mutating") or "kiros_expected" in desktop:
                desktop_module(args).require_app_exchange(backup)
            stop_service(args)
            if args.service == "systemd-user" and not active["had_plist"]:
                result = _systemctl(args, "disable", "--", args.plist.name)
                if result.returncode:
                    raise RuntimeError("Cannot disable owned new user unit; recovery retained")
            if active.get("kiros_launcher"):

                def persist_kiros():
                    jwrite(current, active)
                    jwrite(backup / "transaction.json", active)

                restore_kiros_launcher(active, backup, persist_kiros, args=args)
            for path, flag, name in [
                (args.launcher, "had_wrapper", "launcher.before"),
                (args.plist, "had_plist", "service.before.plist"),
            ]:
                if path == args.plist and args.service == "none":
                    continue
                if active[flag]:
                    saved = backup / name
                    saved_bytes = saved.read_bytes()
                    if active.get("canonical_path_migration"):
                        if path == args.launcher:
                            saved_bytes = canonicalize_config_references(
                                args, saved_bytes.decode()
                            ).encode()
                        elif path == args.plist and args.service == "launchd":
                            definition = plistlib.loads(saved_bytes)
                            definition = _aux_strings(
                                definition,
                                lambda value: canonicalize_config_references(args, value),
                            )
                            saved_bytes = plistlib.dumps(definition)
                    atomic(
                        path,
                        saved_bytes,
                        saved.stat().st_mode & 0o777,
                        exact_mode=path == args.plist,
                    )
                else:
                    path.unlink(missing_ok=True)
            if active.get("threaddesk_config"):
                restore_threaddesk_config(
                    args,
                    active["threaddesk_config"],
                    release=Path(active["release"]),
                    backup=backup,
                )
            active["rollback_core_restored"] = True
            active["restored_installed_wrapper_sha256"] = (
                sha(args.launcher) if args.launcher.exists() else None
            )
            active["restored_installed_plist_sha256"] = (
                sha(args.plist) if args.plist.exists() else None
            )
            jwrite(current, active)
            jwrite(backup / "transaction.json", active)
    if args.service == "systemd-user":
        if _systemctl(args, "daemon-reload").returncode:
            raise RuntimeError("Cannot reload user manager after rollback; recovery retained")
    if active["was_loaded"] and (not core_already_restored or not loaded(args)):
        start_service(args)
    if args.service == "systemd-user" and active["had_plist"]:
        previous_enablement = active.get("systemd_enabled_before")
        if previous_enablement in {"disabled", "static", "indirect", "enabled-runtime"}:
            if _systemctl(args, "disable", "--", args.plist.name).returncode:
                raise RuntimeError("Cannot restore prior disabled user unit; recovery retained")
            if (
                previous_enablement == "enabled-runtime"
                and _systemctl(args, "enable", "--runtime", "--", args.plist.name).returncode
            ):
                raise RuntimeError("Cannot restore prior runtime enablement; recovery retained")
    # The readiness/aux-restore work below can fail two ways: gracefully
    # (aux_services_restored / tunnel_restarted come back False) or by
    # raising (wait_health's TimeoutExpired/RuntimeError, a desktop restore
    # error, ...). Either way the core (launcher + plist, and thus the
    # running service) is already restored above, so the identity
    # correction further down must run regardless of which of the two
    # happened. Capture a raised exception instead of letting it skip the
    # correction, and re-raise it only after current.json has been fixed up.
    aux_services_restored = True
    tunnel_restarted = True
    readiness_error = None
    try:
        if not active.get("preserve_aux_services"):
            aux_services_restored = restore_aux_services(active, current)
        # Legacy transactions have no desktop service row, so restart the tunnel here.
        # A changed desktop ChatGPT row owns its own stop/reload during restore().
        if (
            args.service == "launchd"
            and LABEL == "com.kirabridge.bridge"
            and not active.get("preserve_aux_services")
            and not _desktop_chatgpt_owned(active)
        ):
            note = _restart_owned_tunnel(args.plist.parent)
            if note:
                tunnel_restarted = False
                report("warn", f"Zusatzdienst {TUNNEL_LABEL.removeprefix(AUX_PREFIX)}", detail=note)
        if active.get("desktop"):
            desktop_module(args).restore(types.SimpleNamespace(**globals()), active, current)
        if active["was_loaded"] and active.get("previous_version"):
            # Check readiness against the release the core files were really
            # redirected to (possibly several "previous" links down), not
            # necessarily the immediate one, which may itself be a failed
            # target that never actually ran.
            restored_release = restored_identity.get("release") if restored_identity else None
            if restored_release:
                wait_health(
                    args,
                    Path(restored_release),
                    restored_identity.get("version", active["previous_version"]),
                )
            else:
                # An existing manually installed service may have no versioned
                # release record. Its authenticated pre-switch source is the target.
                wait_health(
                    args,
                    Path(active["release"]),
                    active["previous_version"],
                    expected_source=active.get("previous_source", {}),
                )
    except Exception as exc:  # noqa: BLE001 - re-raised below, after the fix-up
        readiness_error = exc
        aux_services_restored = False
        tunnel_restarted = False
    # Keep the complete active recovery record (backup path, aux_services
    # bookkeeping, etc.) until every affected component is restored; a later
    # rollback retry needs it. But the identity fields below describe which
    # release is actually active, and the core (launcher + plist, and thus the
    # running service) is already restored at this point regardless of aux
    # service state. Leaving them at the failed target release here made
    # current.json report a version that was never running, while the real
    # (previous) version stayed in service underneath it.
    if not aux_services_restored or not tunnel_restarted:
        if restored_identity:
            for key in (
                "version",
                "commit",
                "source_commit",
                "lock_sha256",
                "native_app_required",
                "native_app",
                "native_apps_required",
                "native_apps",
                "files",
                "file_modes",
                "threaddesk",
                "kiros",
                "release",
            ):
                if key in restored_identity:
                    active[key] = restored_identity[key]
                else:
                    active.pop(key, None)
            jwrite(current, active)
            jwrite(backup / "transaction.json", active)
        report(
            "warn",
            "Zusatzdienste noch nicht vollständig zurückgesetzt",
            detail="Der Rückweg bleibt für eine spätere Wiederherstellung gespeichert",
        )
    elif restored_identity:
        if active.get("canonical_path_migration"):
            restored_identity = dict(restored_identity)
            restored_identity["config"] = str(args.config)
            restored_identity["canonical_path_migration"] = True
            restored_identity["installed_wrapper_sha256"] = (
                sha(args.launcher) if args.launcher.exists() else None
            )
            restored_identity["installed_plist_sha256"] = (
                sha(args.plist) if args.plist.exists() else None
            )
        jwrite(current, restored_identity)
    else:
        current.unlink()
    if readiness_error is not None:
        raise RuntimeError(
            "Launcher und Hauptdienst wiederhergestellt. "
            "Der Rückweg ist gespeichert. "
            f"Fehler bei der Wiederherstellung: {_safe_failure_detail(readiness_error)}"
        ) from readiness_error
    english = getattr(args, "language", "de") == "en"
    report_summary(
        "Previous version restored" if english else "Vorherige Version wiederhergestellt",
        [
            ("Restored", "Launcher and service"),
            ("Kept", "Settings, credentials and new results"),
        ]
        if english
        else [
            ("Wiederhergestellt", "Launcher und Dienst"),
            ("Erhalten", "Konfiguration, Zugangsdaten und neue Ergebnisdaten"),
        ],
        success=False,
    )


def status(args):
    current = args.prefix / "current.json"
    if not current.exists():
        print(json.dumps({"installed_by_versioned_installer": False}), flush=True)
        return
    active = json.loads(current.read_text())
    result = {k: active[k] for k in ("version", "commit", "release")}
    result["config_sha256"] = sha(args.config)
    result["service_managed"] = args.service != "none"
    if args.service != "none":
        result["daemon"] = cli(Path(active["release"]), args.config, "status")
    print(json.dumps(result, indent=2), flush=True)


def _profile_alias(path, home):
    # Only the two documented LocalData aliases. Never follow arbitrary links.
    if sys.platform == "darwin":
        for relative, name in (
            (".config/kirabridge", "config"),
            (".local/share/kirabridge", "runtime"),
        ):
            alias = home / relative
            target = home / "KiraBridge/LocalData" / name
            if path.is_relative_to(alias) and alias.is_symlink():
                validate_destination(alias.parent)
                validate_destination(target, private=True)
                if alias.lstat().st_uid != os.getuid() or alias.resolve(strict=True) != target:
                    raise RuntimeError("Unexpected KiraBridge profile alias")
                return target / path.relative_to(alias)
    return path


def _profile_files(config, home):
    fields = settings(config)
    result = []
    for key in ("data_dir", "credentials_file"):
        value = fields.get(key)
        if not value and key == "credentials_file":
            result.append(None)
            continue
        path = Path(value).expanduser()
        if not path.is_absolute() or ".." in path.parts:
            raise RuntimeError("Invalid profile path")
        result.append(_profile_alias(path, home))
    return tuple(result)


def resolve_profile(args):
    """Read-only. Resolve omitted arguments once, then recheck under the install lock."""
    home = Path.home()
    legacy = home / ".config/kirabridge"
    storage = home / ".local/share/kirabridge"
    base = (
        home / "Library/Application Support"
        if sys.platform == "darwin"
        else Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    )
    override = os.environ.get("KIRABRIDGE_FAMILY_HOME")
    family = (
        Path(override).expanduser().absolute() if override else base / "KiraBridge Family"
    ) / "KiraBridge"
    manifest = family / "tool.json"
    default_launcher = home / ".local/bin/kirabridge"
    custom = (
        args.config
        and args.prefix
        and args.launcher
        and (
            args.test_label
            or (
                args.config.parent
                not in (legacy, family / "config", home / "KiraBridge/LocalData/config")
                and args.launcher != default_launcher
            )
        )
    )
    default_prefix = storage / "install"
    known_data = set()
    if custom:
        candidates = {args.prefix}
    else:
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "kirabridge"
        xdg_storage = base / "kirabridge" if sys.platform.startswith("linux") else storage
        active = False
        if os.path.lexists(manifest):
            validate_destination(manifest)
            active = json.loads(manifest.read_text()).get("layout_state") == "active"
        use_family = active or not (
            override
            or any(
                os.path.lexists(p)
                for p in (
                    manifest,
                    xdg_config / "config.toml",
                    xdg_storage / "install/current.json",
                    legacy,
                    storage,
                    home / ".local/state/kirabridge",
                    home / "KiraBridge/LocalData/config/config.toml",
                    home / "KiraBridge/LocalData/runtime/install/current.json",
                )
            )
        )
        config_root = family / "config" if use_family else legacy
        if use_family:
            default_prefix = family / "program"
        elif os.path.lexists(xdg_config / "config.toml"):
            config_root = xdg_config
        args.config = args.config or config_root / "config.toml"
        configs = {
            xdg_config,
            legacy,
            family / "config",
            args.config.parent,
            home / "KiraBridge/LocalData/config",
        }
        existing = {
            _profile_alias(c / "config.toml", home)
            for c in configs
            if os.path.lexists(c / "config.toml")
        }
        if existing - {_profile_alias(args.config, home)}:
            raise RuntimeError("Conflicting KiraBridge configurations, no automatic migration")
        candidates = {
            xdg_storage / "install",
            storage / "install",
            legacy / "install",
            args.config.parent / "install",
            family / "program",
            home / "KiraBridge/LocalData/runtime/install",
        }
        if args.prefix:
            candidates.add(args.prefix)
        known_data = {storage, family / "data", home / "KiraBridge/LocalData/runtime"}
        known_data.update(p / "data" for p in candidates)
        if use_family and args.config == family / "config/config.toml":
            args.fresh_data = family / "data"
    found = {_profile_alias(p, home) for p in candidates if os.path.lexists(p / "current.json")}
    if len(found) > 1:
        raise RuntimeError("Conflicting KiraBridge installation records")
    if args.prefix is None:
        args.prefix = next(iter(found), default_prefix)
    args.prefix = _profile_alias(args.prefix, home)
    args.config = _profile_alias(args.config, home)
    if found - {args.prefix}:
        raise RuntimeError("Requested prefix conflicts with existing installation")
    record = None
    if found:
        receipt = args.prefix / "current.json"
        validate_destination(args.prefix, private=True)
        validate_destination(receipt, private=True)
        if not receipt.is_file():
            raise RuntimeError("Missing installation record")
        record = json.loads(receipt.read_text())
    if args.launcher is None:
        local_launcher = args.config.parent / "bin/kirabridge"
        args.launcher = (
            local_launcher
            if record and record["launcher"] == str(local_launcher)
            else default_launcher
        )
    for path in (args.prefix, args.config, args.launcher, args.plist):
        if not path.is_absolute() or ".." in path.parts:
            raise RuntimeError("Invalid installation path")
        validate_destination(path, private=path in (args.config, args.prefix))
    validate_destination(args.config.parent, private=True)
    if record is not None:
        for key in ("prefix", "config", "launcher", "plist", "service"):
            saved = record[key]
            if key in ("prefix", "config"):
                saved = str(_profile_alias(Path(saved), home))
            if str(getattr(args, key)) != saved:
                raise RuntimeError("Installation profile mismatch: " + key)
        for path, key in (
            (args.launcher, "installed_wrapper_sha256"),
            (args.plist, "installed_plist_sha256"),
        ):
            # Neither status nor standalone preparation runs the installed wrapper.
            # Keep profile strict: the Linux bootstrap uses it before writing.
            if key == "installed_wrapper_sha256" and getattr(args, "action", None) in (
                "status",
                "prepare",
            ):
                continue
            if record.get("rollback_core_restored"):
                key = "restored_" + key
            if key in record and (sha(path) if path.is_file() else None) != record[key]:
                raise RuntimeError(
                    "Installed definition changed, review before activating an update"
                )
        before = _profile_alias(Path(record["backup"]), home) / "config.before.toml"
        if not before.is_relative_to(args.prefix / "backups") or ".." in before.parts:
            raise RuntimeError("Backup is outside installation profile")
        validate_destination(before, private=True)
        if not args.config.is_file() or _profile_files(before, home) != _profile_files(
            args.config, home
        ):
            raise RuntimeError("Missing or redirected installation profile")
    if args.config.exists() and not args.config.is_file():
        raise RuntimeError("Configuration is not a regular file")
    if args.config.is_file():
        data, credentials = _profile_files(args.config, home)
        validate_destination(data, private=True)
        if not data.is_dir():
            raise RuntimeError("Missing data directory")
        db = data / "bridge.sqlite3"
        for path in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm"), credentials):
            if path:
                validate_destination(path, private=True)
        if (credentials and not credentials.is_file()) or (
            found and not db.is_file() and args.service != "none"
        ):
            raise RuntimeError("Incomplete installation profile")
    else:
        data = getattr(args, "fresh_data", args.prefix / "data")
        validate_destination(data, private=True)
        if any(os.path.lexists(root / "bridge.sqlite3") for root in known_data):
            raise RuntimeError("Unbound database without configuration")
        if any(
            os.path.lexists(p)
            for p in (
                args.config.parent / "credentials.json",
                data / "bridge.sqlite3",
                args.launcher,
                args.plist,
            )
        ):
            raise RuntimeError("Existing profile artifacts without configuration")


def _main():
    global LABEL, ERROR_LANGUAGE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "install", "status", "rollback", "profile"])
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--ref")
    parser.add_argument("--language", choices=("de", "en"), default="de")
    parser.add_argument("--motion", choices=("auto", "full", "reduced"), default="auto")
    parser.add_argument("--bundle", type=Path, help="Verified extracted release bundle")
    parser.add_argument(
        "--release-root",
        type=Path,
        help="Already prepared Linux source runtime; skips download and uv sync",
    )
    parser.add_argument("--linux-kiros", help="Exact KirOS commit from the Linux bootstrap")
    parser.add_argument("--linux-uv", type=Path, help="Verified uv used by the Linux bootstrap")
    parser.add_argument("--workspace", type=Path, default=Path.home() / "workspace/KiraBridge")
    parser.add_argument("--port", type=int, default=8765, help="Fresh config only; loopback port")
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--launcher", type=Path)
    parser.add_argument("--plist", type=Path)
    parser.add_argument(
        "--service",
        choices=["launchd", "systemd-user", "none"],
        default="launchd"
        if sys.platform == "darwin"
        else "systemd-user"
        if sys.platform.startswith("linux") and shutil.which("systemctl")
        else "none",
    )
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument(
        "--full-access",
        action="store_true",
        help="Explicit operator grant for fresh config only; never modifies an existing policy",
    )
    parser.add_argument(
        "--test-label", help="Isolated launchd test label; com.kirabridge.test.* only"
    )
    parser.add_argument(
        "--require-visible-terminal",
        action="store_true",
        help="Require a fresh confirmed visible macOS Terminal window before activation",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Upgrade the matched desktop app, console and linked ChatGPT service transactionally",
    )
    parser.add_argument(
        "--preserve-aux-services",
        action="store_true",
        help="Keep auxiliary services running during a runtime-compatible Core update "
        "or a same-release desktop and approval-console update",
    )
    parser.add_argument(
        "--system-applications",
        action="store_true",
        help="Compatibility flag: every desktop installation now uses /Applications",
    )
    parser.add_argument(
        "--bridge-only",
        action="store_true",
        help="Install KiraBridge without replacing the KirOS app or global launcher",
    )
    args = parser.parse_args()
    if args.bridge_only and not args.desktop:
        parser.error("--bridge-only requires --desktop")
    if args.system_applications and not args.desktop:
        parser.error("--system-applications requires --desktop")
    if args.desktop:
        args.system_applications = True
    ERROR_LANGUAGE = args.language
    if args.linux_kiros is not None or args.linux_uv is not None:
        if (
            not args.release_root
            or args.bundle
            or not args.linux_uv
            or not re.fullmatch("[a-f0-9]{40}", args.linux_kiros or "")
            or args.action not in {"prepare", "install"}
        ):
            parser.error("Linux KirOS requires a pinned bootstrap and a prepared release root")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.service == "systemd-user" and args.require_visible_terminal:
        parser.error("Linux server installation does not use a macOS Terminal window")
    if args.plist is None:
        args.plist = (
            Path.home() / ".config/systemd/user/kirabridge.service"
            if args.service == "systemd-user"
            else Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
        )
    if args.desktop and (sys.platform != "darwin" or not args.bundle or args.test_label):
        parser.error("--desktop requires a native macOS bundle and the standard user service")
    if args.desktop and args.action == "install" and not args.require_visible_terminal:
        parser.error("--desktop installation requires --require-visible-terminal")
    if args.preserve_aux_services and (
        args.action != "install"
        or args.service != "launchd"
        or sys.platform != "darwin"
        or not args.bundle
        or args.test_label
    ):
        parser.error("--preserve-aux-services requires install with the standard macOS bundle")
    if args.test_label:
        if not re.fullmatch(r"com\.kirabridge\.test\.[a-z0-9-]{8,64}", args.test_label):
            parser.error("Invalid isolated test label")
        required = ("--prefix", "--config", "--launcher", "--plist", "--cache-dir", "--workspace")
        if not all(flag in sys.argv for flag in required):
            parser.error("--test-label requires explicit isolated paths for all destinations")
        LABEL = args.test_label
    if os.getuid() == 0 or os.geteuid() == 0:
        parser.error("Run as your normal user without sudo")
    if args.require_visible_terminal:
        if args.action not in {"install", "rollback"}:
            parser.error("Visible-terminal verification applies to install or rollback")
        require_visible_terminal(args)
    for name in ("repo", "prefix", "config", "launcher", "plist", "cache_dir", "release_root"):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, value.expanduser().absolute())
    if sys.version_info < (3, 11):
        parser.error("Python 3.11+ is required")

    def interrupted(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    os.umask(0o077)
    if args.action == "prepare" and args.linux_kiros:
        # install.sh holds the release lock. Preparation must not touch the live prefix.
        adopt_release(args)
        return
    resolve_profile(args)
    if args.cache_dir is None:
        args.cache_dir = (
            args.prefix / "cache"
            if sys.platform.startswith("linux")
            else Path.home() / ".cache/kirabridge-installer"
        )
    validate_destination(args.cache_dir)
    if args.action == "profile":
        target = args.prefix
        if args.ref:
            if not re.fullmatch("[a-f0-9]{40}", args.ref):
                parser.error("Expected a complete source commit")
            target = args.prefix / "packages" / args.ref
            current = args.prefix / "current.json"
            if current.exists():
                record = json.loads(current.read_text())
                if record["commit"] == args.ref:
                    target = Path(record["release"])
                    if not (target / "release.json").is_file():
                        raise RuntimeError("Incomplete active runtime")
            validate_destination(target)
        print(target)
        return

    if args.action != "status":
        begin_presentation(
            args.bundle or Path(__file__).resolve().parents[1],
            language=args.language,
            motion=args.motion,
        )
        report_heading(args)
    for path in (args.config, args.launcher, args.plist, args.prefix, args.cache_dir):
        validate_destination(path, private=path == args.config)
    private_dir(args.prefix)
    fd = os.open(args.prefix / "install.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        resolve_profile(args)
        if args.action in ("prepare", "install"):
            release = prepare(args)
            if args.action == "install":
                activate(args, release)
        elif args.action == "rollback":
            rollback(args)
        else:
            status(args)
        if PRESENTER is not None:
            # Do not begin a late frame and immediately discard its tail on exit.
            # Real completion is already reported by activate/rollback/prepare.
            PRESENTER.cancel()
            prefix = getattr(PRESENTER, "output_prefix", "")
            if prefix:
                written = sys.stderr.write(prefix)
                if written is not None and written != len(prefix):
                    raise BlockingIOError("Final terminal cleanup not fully accepted")
                sys.stderr.flush()
                PRESENTER.acknowledge_output_prefix()
    finally:
        os.close(fd)


def close_presentation():
    global PRESENTER, OUTPUT_TARGET
    presenter, target = PRESENTER, OUTPUT_TARGET
    PRESENTER, OUTPUT_TARGET = None, None
    try:
        if presenter is not None:
            presenter.cancel()
    finally:
        if target is not None:
            target.close()


def main():
    try:
        _main()
        return 0
    except KeyboardInterrupt:
        presentation_error(
            "Cancelled. Check the current version before trying again."
            if ERROR_LANGUAGE == "en"
            else "ABGEBROCHEN. Prüfe vor einem neuen Versuch die aktive Version."
        )
        return 130
    except Exception as exc:
        presentation_error(f"ERROR: {exc}" if ERROR_LANGUAGE == "en" else f"FEHLER: {exc}")
        return 1
    finally:
        close_presentation()


if __name__ == "__main__":
    sys.exit(main())
