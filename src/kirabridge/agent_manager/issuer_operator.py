"""Provision or operate the isolated local issuer. No daemon, arbitrary signing or key export."""

import argparse
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

from kirabridge.agent_manager.worker_issuer import (
    enrollment_fingerprint,
    issue_accepted_openrouter,
    public_enrollment,
)
from kirabridge.bridge_core.config import load_config


def _check(path, owners, *, directory=False, private=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not kind(info.st_mode)
        or info.st_uid not in owners
        or info.st_mode & (0o077 if private else 0o022)
        or (not directory and info.st_nlink != 1)
    ):
        raise PermissionError


def _parents(path, owners):
    if not path.is_absolute() or ".." in path.parts:
        raise PermissionError
    for parent in reversed(path.parents):
        _check(parent, owners, directory=True)


def _install_once(file, raw):
    # The operator setup lock protects create/read across concurrent launches.
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            os.link(temp, file)
        finally:
            temp.unlink()


def _identity(root, create=False):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    file = root / "identity.v1"
    if create and not file.exists():
        key = Ed25519PrivateKey.generate()
        _install_once(file, uuid.uuid4().bytes + key.private_bytes_raw())
    _check(file, {os.geteuid()}, private=True)
    with file.open("rb") as handle:
        raw = handle.read(49)
    if len(raw) != 48:
        raise ValueError
    return "kb-" + uuid.UUID(bytes=raw[:16]).hex, Ed25519PrivateKey.from_private_bytes(raw[16:])


def _worker_access(root, policy, dbpath, worker_uid):
    # Check the actual bound account's effective OS access, including extended ACLs.
    # No key, policy bytes or database contents enter the unprivileged process.
    import pwd

    worker = pwd.getpwuid(worker_uid)
    writable = {
        root,
        policy,
        dbpath,
        root / "identity.v1",
        root / "authority.json",
        *(Path(str(dbpath) + s) for s in ("-wal", "-shm", "-journal")),
    }
    for path in list(writable):
        writable.update(path.parents)
    probe = (
        "import json,os,sys; w,r=json.load(sys.stdin); "
        "sys.exit(int(any(os.access(p,os.W_OK) for p in w) or "
        "any(os.access(p,os.R_OK) for p in r)))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        input=json.dumps([[str(p) for p in writable], [str(root), str(dbpath)]]),
        text=True,
        cwd="/",
        env={},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        user=worker_uid,
        group=worker.pw_gid,
        extra_groups=os.getgrouplist(worker.pw_name, worker.pw_gid),
        timeout=5,
        check=False,
    )
    if result.returncode:
        raise PermissionError("worker can access an authority path")


def _authority(binding, issuer_root):
    admission_uid = binding["admission_uid"]
    if len({0, admission_uid, binding["worker_uid"]}) != 3:
        raise PermissionError("admission and worker require distinct non-root identities")
    policy = Path(binding["policy"])
    _parents(policy, {0, admission_uid})
    _check(policy, {0, admission_uid})
    config = load_config(str(policy))
    if not Path(config.data_dir).is_absolute():
        raise PermissionError("absolute admission database location required")
    dbpath = config.state_path / "bridge.sqlite3"
    _parents(dbpath, {0, admission_uid})
    _check(dbpath.parent, {admission_uid}, directory=True, private=True)
    _check(dbpath, {admission_uid}, private=True)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(dbpath) + suffix)
        try:
            _check(sidecar, {admission_uid}, private=True)
        except FileNotFoundError:
            pass
    _worker_access(issuer_root, policy, dbpath, binding["worker_uid"])
    return config, dbpath


def operator_main():
    import fcntl
    import pwd

    if os.geteuid() != 0:
        raise PermissionError
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("setup")
    setup.add_argument("--policy", type=Path, required=True)
    setup.add_argument("--admission-user", required=True)
    setup.add_argument("--worker-user", required=True)
    setup.add_argument("--pair-4allpass", action="store_true")
    sub.add_parser("public")
    issue = sub.add_parser("issue")
    issue.add_argument("principal")
    issue.add_argument("task_id")
    args = p.parse_args()
    root = Path("/private/etc" if sys.platform == "darwin" else "/etc") / "kirabridge-issuer"
    _parents(root, {0})
    if args.action == "setup":
        root.mkdir(mode=0o700, exist_ok=True)
    _check(root, {0}, private=True, directory=True)
    binding_path = root / "authority.json"
    with (root / "setup.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if args.action == "setup" else fcntl.LOCK_SH)
        if args.action == "setup":
            requested = {
                "policy": str(args.policy),
                "admission_uid": pwd.getpwnam(args.admission_user).pw_uid,
                "worker_uid": pwd.getpwnam(args.worker_user).pw_uid,
            }
            _authority(requested, root)
            if not binding_path.exists():
                _install_once(binding_path, json.dumps(requested).encode())
        _check(binding_path, {0}, private=True)
        binding = json.loads(binding_path.read_bytes())
        if args.action == "setup" and binding != requested:
            raise PermissionError("existing installation binding differs")
        install_id, key = _identity(root, create=args.action == "setup")
    if args.action in {"setup", "public"}:
        descriptor = public_enrollment(install_id, key.public_key())
        fingerprint = enrollment_fingerprint(descriptor)
        result = {"descriptor": descriptor, "fingerprint_sha256": fingerprint}
        if args.action == "setup" and args.pair_4allpass:
            from protected_executor.installed_issuer import enroll_local_installation

            enroll_local_installation(descriptor, fingerprint)
            result["paired_4allpass"] = True
        print(json.dumps(result))
        return

    if not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        raise PermissionError
    config, dbpath = _authority(binding, root)
    with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        packet = issue_accepted_openrouter(
            config, db, args.principal, args.task_id, None, install_id, key
        )
    print(json.dumps(packet, separators=(",", ":")))
