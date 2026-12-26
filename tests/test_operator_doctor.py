import asyncio
import plistlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from kirabridge import operator_control
from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import BridgeError
from kirabridge.operator_application import operator_application
from kirabridge.operator_control import SERVICE_LABELS
from kirabridge.team_manager.models import TeamCreate

KEY = "doctor-test-" + "x" * 48
HEALTH = {"dispatcher_active": True, "runtime": {}}
CATALOG_TIME = "2026-11-30T10:00:00Z"


def catalog_observation(status):
    return {
        "catalog_status": status,
        "observed_at": CATALOG_TIME,
        "last_complete_at": CATALOG_TIME if status == "complete" else None,
    }


async def test_cold_doctor_overlaps_independent_checks(doctor, monkeypatch):
    control = doctor.control
    rpc, command, processes = control.rpc, control.command, control.processes
    started = set()
    ready = asyncio.Event()
    expected = {
        "ps",
        "print",
        "print-disabled",
        "bridge_health",
        "session_catalog",
        "policy_inspect",
    }

    async def observe(name):
        if name in expected:
            started.add(name)
            if started == expected:
                ready.set()
            await ready.wait()

    async def delayed_rpc(tool, *args, **kwargs):
        await observe(tool)
        return await rpc(tool, *args, **kwargs)

    async def delayed_command(executable, operation, *args):
        await observe(operation)
        return await command(executable, operation, *args)

    async def delayed_processes():
        await observe("ps")
        return await processes()

    monkeypatch.setattr(control, "rpc", delayed_rpc)
    monkeypatch.setattr(control, "command", delayed_command)
    monkeypatch.setattr(control, "processes", delayed_processes)
    async with asyncio.timeout(2):
        result = await control.doctor()
    assert result["all_ok"]
    assert doctor.starts == []


@pytest.fixture
def doctor(tmp_path, monkeypatch):
    monkeypatch.setattr(operator_control.macos_login, "login_status", lambda: {})
    path = tmp_path / "settings.toml"
    path.write_text(
        f'data_dir = "{tmp_path / "state"}"\n'
        '[grok_connector]\nenabled = true\npublic_origin = "https://grok.example"\n'
        '[principals.local]\napproval_mode = "automatic"\n'
        'capabilities = ["bridge.health", "team.read", "team.write", "team.manage", '
        '"message.send"]\n'
        'message_peers = ["codex"]\n'
        '[principals.codex]\ncapabilities = ["team.read", "team.write", "message.read"]\n'
        'message_peers = ["local"]\n'
        '[principals.validation]\ncapabilities = ["team.read"]\nteam_only_execution = true\n'
        "[team]\nenabled = true\n[team.workers.local]\n[team.workers.codex]\n"
        "[team.workers.validation]\n"
    )
    config = load_config(str(path))
    bridge = Bridge(config)
    state = SimpleNamespace(
        path=path,
        original=path.read_bytes(),
        bridge=bridge,
        calls=[],
        starts=[],
        launchd_available=True,
        loaded=set(SERVICE_LABELS) - {"grok_app"},
        disabled={"grok_app"},
        foreign=set(),
        maintenance=None,
        active_sha=config._source_sha256,
        catalog={
            "status": "available",
            **catalog_observation("complete"),
            "transport_observations": {"terminal_app": catalog_observation("complete")},
            "sessions": [],
        },
    )
    for identifier, members in (
        ("work-team", {"local": "coordinator", "codex": "worker"}),
        ("validation-team", {"local": "coordinator", "validation": "worker"}),
    ):
        bridge.teams.create(
            "local",
            TeamCreate(
                team_id=identifier,
                name=identifier,
                members=members,
                coordinator="local",
                idempotency_key=identifier,
            ),
        )
    paths = {
        identifier: tmp_path / (label + ".plist") for identifier, label in SERVICE_LABELS.items()
    }
    for identifier, label in SERVICE_LABELS.items():
        paths[identifier].write_bytes(plistlib.dumps({"Label": label}))
    monkeypatch.setattr(
        operator_control, "service_plist", lambda label: tmp_path / (label + ".plist")
    )

    async def command(executable, operation, *args):
        assert executable == "/bin/launchctl"
        if operation == "print-disabled":
            if not state.launchd_available:
                return 1, "", "unavailable"
            lines = [f'"{SERVICE_LABELS[key]}" => disabled' for key in state.disabled]
            return 0, "disabled services = {\n" + "\n".join(lines) + "\n}", ""
        label = args[-1].split("/")[-1].removesuffix(".plist")
        identifier = next(key for key, value in SERVICE_LABELS.items() if value == label)
        if operation == "print":
            if identifier not in state.loaded and identifier not in state.foreign:
                return 1, "", "not loaded"
            loaded_path = (
                "/unrelated.plist" if identifier in state.foreign else str(paths[identifier])
            )
            pid = (
                ""
                if identifier in state.foreign
                else f"\npid = {list(SERVICE_LABELS).index(identifier) + 100}"
            )
            return 0, "path = " + loaded_path + pid, ""
        assert operation == "bootstrap", (operation, args)
        assert identifier not in state.disabled
        state.loaded.add(identifier)
        state.starts.append(identifier)
        return 0, "", ""

    async def processes():
        return [
            {"pid": number, "comm": "service", "args": "fixture-service"}
            for number, identifier in enumerate(SERVICE_LABELS, 100)
            if identifier in state.loaded
        ]

    async def rpc(tool, *args, **kwargs):
        state.calls.append(tool)
        if tool == "bridge_health":
            if "bridge" not in state.loaded:
                raise BridgeError("unreachable", "Core offline")
            return {**HEALTH, "runtime": {"config_sha256": state.active_sha}}
        if tool == "team_list":
            return bridge.teams.list("local")
        if tool == "session_catalog":
            return state.catalog
        assert tool == "policy_inspect"
        return {
            "source_files": {"changed_on_disk": False},
            "configuration_file": {"changed_on_disk": False},
        }

    async def recover():
        assert "bridge" in state.loaded
        state.maintenance = None
        return {"recovery_id": "fixture-recovery"}

    application = operator_application(bridge)
    control = application.control
    control.command = command
    control.processes = processes
    control.rpc = rpc
    control.maintenance = lambda: state.maintenance
    control.operations.configure = AsyncMock(
        side_effect=AssertionError("Doctor must preserve ACLs")
    )
    control.operations.recover = AsyncMock(side_effect=recover)
    state.control, state.application, state.plists = control, application, paths
    yield state
    bridge.store.close()


def by_id(result):
    return {check["id"]: check for check in result["checks"]}


async def test_doctor_recognizes_team_and_directional_direct_routes_through_http(doctor):
    app = ApprovalConsole(doctor.application, KEY)
    headers = {"Authorization": "Bearer " + signed_token(KEY, "session"), "Origin": ORIGIN}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.get("/api/control/doctor")).status_code == 401
        result = (await client.get("/api/control/doctor", headers=headers)).json()
        assert result["all_ok"] and not result["repair_available"]
        rows = by_id(result)
        assert rows["terminal"]["message_en"] == "Terminal.app · Complete check, no sessions"
        assert rows["grok_app"]["status"] == "inactive"
        assert rows["grok_app"]["message_en"] == "Disabled in macOS"
        assert rows["team"]["status"] == "ok"
        assert "authorized in 1 of 1 teams" in rows["team"]["message_en"]
        assert "One other team is for execution only" in rows["team"]["message_en"]
        assert "Delivery untested" in rows["team"]["message_en"]
        assert rows["direct"]["status"] == "info"
        assert rows["direct"]["message_en"].startswith("1 authorized sender-to-recipient")
        assert (
            await client.post("/api/control/doctor", headers=headers, json={})
        ).status_code == 200
    assert doctor.starts == []
    assert doctor.path.read_bytes() == doctor.original
    assert not doctor.bridge.store.db.execute("SELECT 1 FROM team_messages").fetchone()
    assert not doctor.bridge.store.db.execute("SELECT 1 FROM messages").fetchone()
    doctor.control.operations.configure.assert_not_called()


@pytest.mark.parametrize(
    ("source", "overall", "state", "status", "message"),
    [
        (
            "terminal_app",
            "incomplete",
            "complete",
            "ok",
            "Terminal.app · Complete check, no sessions",
        ),
        (
            "terminal_app",
            "incomplete",
            "incomplete",
            "attention",
            "Terminal.app · Check incomplete",
        ),
        ("terminal_app", "incomplete", "stale", "attention", "Terminal.app · Check out of date"),
        (
            "terminal_app",
            "incomplete",
            "unavailable",
            "attention",
            "Terminal.app · Check unavailable",
        ),
        ("linux", "incomplete", "complete", "ok", "Linux PTY · Complete check, one session"),
        (None, "stale", None, "attention", "Session catalog · Check out of date"),
        (None, None, None, "attention", "Session catalog · Check status unknown"),
    ],
)
async def test_doctor_terminal_catalog_follows_explicit_source(
    doctor, source, overall, state, status, message
):
    observations = {source: catalog_observation(state)} if source else {}
    if source == "terminal_app" and state != "complete":
        observations["tmux"] = catalog_observation("complete")
    doctor.catalog = {
        "status": "available",
        **(catalog_observation(overall) if overall else {}),
        "transport_observations": observations,
        "transport_errors": {"tmux": {"code": "session_transport_unavailable"}}
        if source and state == "complete"
        else {},
        "sessions": [
            {"pane_id": "%1"},
            {"pane_id": "linux:345", "transport": "linux"},
            *(
                [{"pane_id": "terminal:44:ttys002", "transport": "terminal_app"}]
                if state == "incomplete"
                else []
            ),
        ],
    }
    result = await doctor.control.doctor()
    row = by_id(result)["terminal"]
    assert row["status"] == status and row["message_en"] == message
    assert row["ok"] == result["all_ok"] == (status == "ok")
    assert not result["repair_available"] and doctor.starts == []


@pytest.mark.parametrize("unavailable", ["missing", "foreign", "disabled", "unknown"])
async def test_doctor_does_not_start_an_ineligible_service(doctor, unavailable):
    doctor.loaded.remove("events")
    if unavailable == "missing":
        doctor.plists["events"].unlink()
    elif unavailable == "foreign":
        doctor.foreign.add("events")
    elif unavailable == "disabled":
        doctor.disabled.add("events")
    else:
        doctor.launchd_available = False
    result = await doctor.control.doctor(repair=True)
    assert doctor.starts == []
    assert doctor.path.read_bytes() == doctor.original
    status = by_id(result)["events"]["status"]
    assert status == ("inactive" if unavailable == "disabled" else "attention")


async def test_doctor_recovers_known_journal_and_starts_only_existing_enabled_jobs(doctor):
    doctor.loaded.difference_update({"bridge", "chatgpt"})
    doctor.maintenance = {"id": "known", "state": "failed_blocked", "error": None}
    plist = doctor.plists["chatgpt"].read_bytes()
    result = await doctor.control.doctor(repair=True)
    assert doctor.starts == ["bridge", "chatgpt"]
    doctor.control.operations.recover.assert_awaited_once()
    doctor.control.operations.configure.assert_not_called()
    assert doctor.path.read_bytes() == doctor.original
    assert doctor.plists["chatgpt"].read_bytes() == plist
    assert result["all_ok"] and not result["repair_available"]
    assert "Previous settings restored" in result["repaired_en"]


async def test_doctor_distinguishes_stale_policy_and_enabled_unavailable_grok(doctor):
    doctor.active_sha = "earlier-snapshot"
    doctor.disabled.clear()
    result = await doctor.control.doctor()
    assert result["repair_available"] and doctor.starts == []
    assert by_id(result)["team"]["status"] == "attention"
    assert by_id(result)["direct"]["message_en"] == "Active direct-message permissions unchecked"
    assert by_id(result)["grok_app"]["status"] == "attention"
    assert "team_list" not in doctor.calls


async def test_doctor_skips_grok_disabled_by_configuration(doctor):
    doctor.path.write_text(doctor.path.read_text().replace("enabled = true", "enabled = false", 1))
    doctor.disabled.clear()
    assert (
        by_id(await doctor.control.doctor(repair=True))["grok_app"]["message_en"]
        == "Disabled in KiraBridge"
    )
    assert doctor.starts == []


async def test_direct_route_needs_both_peer_entries_and_stays_optional(doctor):
    source = doctor.path.read_text()
    doctor.path.write_text(source.replace('message_peers = ["local"]', "message_peers = []"))
    doctor.active_sha = load_config(str(doctor.path))._source_sha256
    result = await doctor.control.doctor()
    assert result["all_ok"] and not result["repair_available"]
    assert by_id(result)["direct"]["message_en"].startswith("0 authorized sender-to-recipient")
    assert by_id(result)["team"]["status"] == "ok"


@pytest.mark.parametrize("executable_present,process_detected", [(True, False), (False, True)])
async def test_doctor_reports_grok_build_separately_from_grok_chat(
    doctor, executable_present, process_detected
):
    executable = doctor.path.with_name("grok-fixture")
    if executable_present:
        executable.touch()
    doctor.path.write_text(
        doctor.path.read_text()
        + f'\n[agents.grok]\nkind = "grok_acp"\nexecutable = "{executable}"\n'
    )
    doctor.active_sha = load_config(str(doctor.path))._source_sha256
    existing_processes = doctor.control.processes

    async def processes():
        rows = await existing_processes()
        if process_detected:
            rows.append({"pid": 310, "comm": "grok", "args": str(executable)})
        return rows

    doctor.control.processes = processes
    result = await doctor.control.doctor()
    rows = by_id(result)
    assert rows["grok_app"]["name"] == rows["grok_app"]["name_en"] == "Grok Chat"
    assert rows["grok_app"]["status"] == "inactive"
    assert rows["grok"]["name"] == rows["grok"]["name_en"] == "Grok Build (CLI)"
    assert rows["grok"]["status"] == "info"
    assert ("Programmdatei vorhanden" in rows["grok"]["message"]) is executable_present
    assert ("No process detected" in rows["grok"]["message_en"]) is not process_detected
    assert "Sign-in untested" in rows["grok"]["message_en"]
    assert result["all_ok"] and not result["repair_available"] and not doctor.starts

    snapshot = await doctor.control.snapshot()
    assert (
        next(row for row in snapshot["services"] if row["id"] == "grok")["active"]
        is process_detected
    )


@pytest.mark.parametrize("running", [True, False])
async def test_login_denied_even_when_launchd_enabled(doctor, monkeypatch, running):
    if not running:
        doctor.loaded.remove("bridge")
    doctor.loaded.remove("chatgpt")
    doctor.maintenance = {"id": "known", "state": "failed_blocked", "error": None}
    monkeypatch.setattr(
        operator_control.macos_login,
        "login_status",
        lambda: {
            SERVICE_LABELS["bridge"]: "requires_approval",
            SERVICE_LABELS["chatgpt"]: "requires_approval",
            "com.kirabridge.approvals": "requires_approval",
            "com.kirabridge.chat-events-http": "enabled",
        },
    )
    result = await doctor.control.doctor(repair=True)
    rows = by_id(result)
    assert rows["bridge"]["message_en"].startswith("Running" if running else "Stopped")
    for key in ("bridge", "chatgpt", "login_approvals"):
        assert rows[key]["status"] == "attention"
        assert "Anmeldeobjekte" in rows[key]["message"]
    assert not result["all_ok"] and not result["repair_available"]
    assert not doctor.starts
    doctor.control.operations.recover.assert_not_awaited()


@pytest.mark.parametrize("eventually_ready", [True, False])
async def test_doctor_confirms_dispatcher_before_followup(doctor, monkeypatch, eventually_ready):
    doctor.loaded.difference_update({"bridge", "chatgpt"})
    doctor.maintenance = {"id": "known", "state": "failed_blocked", "error": None}
    rpc = doctor.control.rpc
    probes = []
    replies = [
        {"dispatcher_active": False},
        {},
        {"dispatcher_active": "true"},
        {"dispatcher_active": True, "error": "failed"},
    ]

    async def cold_rpc(tool, *args, **kwargs):
        if tool == "bridge_health" and "bridge" in doctor.loaded and kwargs.get("timeout") == 2:
            assert doctor.starts == ["bridge"]
            doctor.control.operations.recover.assert_not_awaited()
            probes.append(tool)
            if len(probes) == 1:
                raise TimeoutError
            if replies:
                return replies.pop(0)
            if not eventually_ready:
                return {"dispatcher_active": False}
        return await rpc(tool, *args, **kwargs)

    monkeypatch.setattr(doctor.control, "rpc", cold_rpc)
    monkeypatch.setattr(operator_control.asyncio, "sleep", AsyncMock())
    if eventually_ready:
        result = await doctor.control.doctor(repair=True)
        assert len(probes) == 6
        assert "KiraBridge – dispatcher active" in result["repaired_en"]
        assert doctor.starts == ["bridge", "chatgpt"]
        doctor.control.operations.recover.assert_awaited_once()
    else:
        with pytest.raises(BridgeError, match="noch nicht bestätigt") as error:
            await doctor.control.doctor(repair=True)
        assert error.value.code == "service_start_pending"
        assert len(probes) == 20
        assert doctor.starts == ["bridge"]
        doctor.control.operations.recover.assert_not_awaited()
