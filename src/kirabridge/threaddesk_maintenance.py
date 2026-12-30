"""Optional local ThreadDesk backup participant, independent of TD imports."""

import asyncio
import hashlib
import os
import stat
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

ENV = "THREADDESK_MAINTENANCE_DOMAIN"


def _verify(identity, path, info):
    if (
        identity != f"{info.st_dev}:{info.st_ino}:{path}"
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or not path.is_absolute()
        or path.resolve(strict=True) != path
    ):
        raise ValueError("Invalid ThreadDesk maintenance binding")


def peer_environment():
    """Only propagate the operator binding, never request parameters."""
    identity = os.environ.get(ENV)
    if identity is None:
        return {}
    path = Path(identity.split(":", 2)[-1])
    _verify(identity, path, path.lstat())
    return {ENV: identity}


@contextmanager
def _descriptor(identity):
    import fcntl

    path = Path(identity.split(":", 2)[2])
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        _verify(identity, path, os.fstat(fd))
        yield fd, fcntl, path
    finally:
        os.close(fd)


@contextmanager
def participant():
    identity = peer_environment().get(ENV)
    if identity is None:
        yield
        return
    with _descriptor(identity) as (fd, locks, path):
        locks.flock(fd, locks.LOCK_SH)
        _verify(identity, path, path.lstat())
        yield


@asynccontextmanager
async def startup():
    """Wait before starting the MCP transport and its initialization timer."""
    env = peer_environment()
    if not env:
        yield env
        return
    identity = env[ENV]
    with _descriptor(identity) as (fd, locks, path):
        while True:
            try:
                locks.flock(fd, locks.LOCK_SH | locks.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.025)
        _verify(identity, path, path.lstat())
        yield env


def verify_peer(pool):
    identity = peer_environment().get(ENV)
    if identity is None:
        return
    from kirabridge.bridge_core.models import BridgeError

    init = pool.initializations.get("threaddesk")
    extra = getattr(getattr(init, "capabilities", None), "experimental", None)
    proof = extra.get("threaddesk.maintenance.v1") if isinstance(extra, dict) else None
    if proof != {"domain": hashlib.sha256(identity.encode()).hexdigest()}:
        raise BridgeError(
            "threaddesk_maintenance_binding", "ThreadDesk maintenance binding mismatch"
        )
