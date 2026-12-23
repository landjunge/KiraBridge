"""Synthetic kernel snapshots only. No process enumeration or delivery of signals."""

import signal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kirabridge import platform_adapters as platform
from kirabridge import process_lifecycle as lifecycle
from kirabridge.bridge_core.models import UncertainExecution
from kirabridge.platform_adapters import darwin_census as native


@pytest.fixture
def kernel(monkeypatch):
    # PID 11 is the caller. The unrelated entries precede both owned groups.
    routes = {pid: (30, 31) for pid in range(100, 388)}
    routes.update({11: (10, 11), 22: (20, 21), 23: (20, 21), 24: (20, 24)})
    details = {pid: (501, routes[pid][1], "live", pid * 1000) for pid in (11, 22, 23, 24)}

    def identity(pid):
        if pid not in details:
            raise PermissionError
        return details[pid]

    system = SimpleNamespace(
        getpid=lambda: 11,
        geteuid=lambda: 501,
        getpgrp=lambda: 11,
        getsid=lambda pid: routes[pid][0] if pid else 10,
        getpgid=lambda pid: routes[pid][1],
        killpg=Mock(),
    )
    monkeypatch.setattr(platform, "os", system)
    monkeypatch.setattr(native, "os", system)
    monkeypatch.setattr(platform, "_DARWIN_CENSUS", True)
    monkeypatch.setattr(native, "darwin_pids", lambda: list(routes))
    read = Mock(side_effect=identity)
    monkeypatch.setattr(native, "darwin_census_identity", read)
    return SimpleNamespace(
        routes=routes,
        details=details,
        read=read,
        system=system,
        args=(SimpleNamespace(pid=20, returncode=0), platform._OwnedSession(20, 501)),
    )


def test_details_required_only_for_caller_and_all_related_members(kernel):
    rows = platform._session_members(*kernel.args)
    assert [r.pid for r in rows] == [22, 23, 24]
    assert [call.args[0] for call in kernel.read.call_args_list] == [11, 22, 23, 24]


@pytest.mark.parametrize(
    "fault",
    [
        "foreign_sid",
        "foreign_uid",
        "missing_caller",
        "zombie_caller",
        "caller_group",
        "leader_reuse",
        "denied",
        "routing_denied",
        "duplicate",
        "deadline",
        "protected",
        "group_limit",
        "member_limit",
        "changing_group",
    ],
)
async def test_uncertain_inventory_never_signals(kernel, monkeypatch, fault):
    k = kernel
    if fault == "foreign_sid":
        k.routes[100] = (30, 21)
        k.details[100] = (501, 21, "live", 100000)
    elif fault == "foreign_uid":
        k.details[23] = (502, 21, "Z", 23000)
    elif fault == "missing_caller":
        del k.routes[11]
    elif fault == "zombie_caller":
        k.details[11] = (501, 11, "Z", 11000)
    elif fault == "caller_group":
        k.routes[22] = (20, 11)
        k.details[22] = (501, 11, "live", 22000)
    elif fault == "leader_reuse":
        k.routes[20] = (20, 20)
        k.details[20] = (501, 20, "live", 20000)
    elif fault == "denied":
        del k.details[23]
    elif fault == "routing_denied":
        k.system.getpgid = Mock(side_effect=PermissionError)
    elif fault == "duplicate":
        monkeypatch.setattr(native, "darwin_pids", lambda: [*k.routes, 22])
    elif fault == "deadline":
        monkeypatch.setattr(native, "monotonic", Mock(side_effect=[0, 3]))
    elif fault == "protected":
        k.routes[24] = (20, 1)
        k.details[24] = (501, 1, "Z", 24000)
    elif fault == "group_limit":
        k.routes.update({pid: (20, pid) for pid in range(500, 629)})
    elif fault == "member_limit":
        k.routes.update({pid: (20, 21) for pid in range(500, 4597)})
    elif fault == "changing_group":
        k.details[22] = (501, 25, "live", 22000)
    with pytest.raises(UncertainExecution) as exc:
        await platform._signal_owned_session(*k.args, signal.SIGTERM)
    assert exc.value.code == "process_cleanup_unknown"
    diag = exc.value.cleanup_diagnostic
    assert diag["stage"] == "pre_term"
    if fault == "foreign_sid":
        assert diag["ownership_conflicts"]["sample"][0]["pid"] == 100
    if fault in ("group_limit", "member_limit"):
        assert diag["reason"] == "Owned session exceeds cleanup budget"
    k.system.killpg.assert_not_called()


@pytest.mark.parametrize(
    "change", [(501, 21, "live", 999), (502, 21, "live", 22000), PermissionError()]
)
async def test_pre_signal_rechecks_birth_and_uid(kernel, change):
    k = kernel
    k.read.side_effect = [*k.details.values(), change]
    with pytest.raises(UncertainExecution) as exc:
        await platform._signal_owned_session(*k.args, signal.SIGKILL)
    assert exc.value.code == "process_cleanup_unknown"
    k.system.killpg.assert_not_called()


async def test_zombie_cannot_anchor_a_group(kernel):
    kernel.details[24] = (501, 24, "Z", 24000)
    await platform._signal_owned_session(*kernel.args, signal.SIGTERM)
    kernel.system.killpg.assert_called_once_with(21, signal.SIGTERM)


@pytest.mark.parametrize("count", [-1, 0, 100001, 100002])
def test_pid_listing_rejects_failure_or_saturation(monkeypatch, count):
    lib = Mock()
    lib.proc_listallpids.return_value = count
    monkeypatch.setattr(lifecycle, "_darwin_libs", lambda: (lib, None))
    with pytest.raises(ValueError):
        lifecycle.darwin_pids()


@pytest.mark.parametrize(
    "fault", ["short", "wrong_pid", "missing_birth", "unknown_state", "zombie"]
)
def test_bsd_info_validation(monkeypatch, fault):
    def fill(pid, flavor, arg, ptr, size):
        info = ptr._obj
        info.pbi_pid = pid + int(fault == "wrong_pid")
        info.pbi_start_tvsec = int(fault != "missing_birth")
        info.pbi_status = 0 if fault == "unknown_state" else 5
        info.pbi_pgid = 21
        info.pbi_uid = 501
        return size - int(fault == "short")

    monkeypatch.setattr(
        lifecycle, "_darwin_libs", lambda: (SimpleNamespace(proc_pidinfo=fill), None)
    )
    if fault == "zombie":
        assert lifecycle.darwin_census_identity(22) == (501, 21, "Z", 1000000)
    else:
        with pytest.raises(ValueError):
            lifecycle.darwin_census_identity(22)


async def test_stalled_read_keeps_configured_deadline_and_stage(kernel, monkeypatch):
    import asyncio

    async def stalled_read(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio, "to_thread", stalled_read)
    kernel.args[0]._kirabridge_census_timeout = 0.01
    with pytest.raises(UncertainExecution) as exc:
        await platform._owned_session_groups(*kernel.args, "post_kill_verify")
    assert exc.value.code == "process_cleanup_unknown"
    assert exc.value.cleanup_diagnostic["stage"] == "post_kill_verify"
    assert exc.value.cleanup_diagnostic["cause_type"] == "TimeoutError"
    kernel.system.killpg.assert_not_called()


async def test_native_second_empty_check_requires_caller_again(kernel, monkeypatch):
    from unittest.mock import AsyncMock

    kernel.args[0].wait = AsyncMock(return_value=0)
    monkeypatch.setattr(native, "darwin_pids", Mock(side_effect=[[0, 11, 100], [100]]))
    with pytest.raises(UncertainExecution) as exc:
        await platform._stop_owned_session(*kernel.args, 1)
    assert exc.value.cleanup_diagnostic["stage"] == "post_kill_verify"
    assert exc.value.cleanup_diagnostic["reason"] == "Process census lacks its live caller anchor"
    kernel.system.killpg.assert_not_called()


async def test_pipe_eof_before_census_still_verifies_owned_session(monkeypatch):
    from unittest.mock import AsyncMock

    child = SimpleNamespace(
        _transport=Mock(),
        stdin=Mock(wait_closed=AsyncMock()),
        stdout=None,
        stderr=None,
        returncode=None,
    )

    async def exit_after_eof():
        child.stdin.close.assert_called_once()
        child.returncode = 0

    async def verify(proc):
        assert proc.returncode == 0
        raise UncertainExecution("process_cleanup_unknown", "Unverified descendant")

    child.wait = exit_after_eof
    monkeypatch.setattr(platform, "_DARWIN_CENSUS", True)
    monkeypatch.setattr(platform, "stop_process", verify)
    with pytest.raises(UncertainExecution, match="Unverified descendant"):
        await platform.reap_process(child)
