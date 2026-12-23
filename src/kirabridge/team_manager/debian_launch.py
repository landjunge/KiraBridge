"""Read the existing Debian KirOS supervisor for a session-targeted TeamWork item."""

from pathlib import Path

from kirabridge.agent_manager.full_access import bridge_server
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.kiros_workspace import MODEL, cli_arguments, executable_for
from kirabridge.process_lifecycle import process_generation, same_generation
from kirabridge.return_channel import system
from kirabridge.session_identity import credential_path


def applies(worker, profile):
    return (
        worker.execution_scope == "separate_managed_session"
        and profile.model is not None
        and system() == "debian"
    )


def _running_arguments(pid):
    with Path(f"/proc/{pid}/cmdline").open("rb") as handle:
        raw = handle.read(65537)
    if len(raw) > 65536 or not raw.endswith(b"\0"):
        return []
    return raw[:-1].decode("utf-8").split("\0")


def _supervised_record(session):
    from kiros import host_session
    from kiros.errors import KirosError

    try:
        records = [
            row for row in host_session.read_registry(private=True) if row.get("id") == session
        ]
        if len(records) != 1:
            return None
        (record,) = records
        if record.get("owner") != "python" or record.get("state") != "running":
            return None
        pid = record.get("pid")
        first = process_generation(pid)
        if not first or not first["tdev"] or first["ppid"] <= 1:
            return None
        status = host_session.client_request(
            session,
            {"action": "status"},
            max_response_bytes=32768,
            timeout=0.5,
            owner_pid=first["ppid"],
        )
        arguments = _running_arguments(pid)
        second = process_generation(pid)
        if not same_generation(first, second) or first["ppid"] != second["ppid"]:
            return None
        checked = (
            "id",
            "bridge_session",
            "owner",
            "state",
            "pid",
            "generation",
            "team_id",
            "member_id",
            "cli",
            "origin",
            "command",
            "cwd",
        )
        if any(record.get(field) != status.get(field) for field in checked):
            return None
        return record, [first[field] for field in ("boot", "pid", "birth")], arguments
    except (OSError, KirosError, AttributeError, KeyError, TypeError, UnicodeError):
        return None


def seal(config, work, session, worker, profile):
    """Seal confirmed start settings without exposing argv, credential paths or terminal output."""
    cli = work["assignee"]
    observed = None
    if worker.cwd and profile.bridge_tools and MODEL.fullmatch(profile.model or ""):
        try:
            observed = _supervised_record(session)
        except ImportError:
            pass
    if not observed:
        raise BridgeError("team_worker_denied", "No confirmed Debian KirOS launch for this worker")
    record, generation, arguments = observed
    origin = record.get("origin")
    if not isinstance(origin, dict):
        raise BridgeError("team_worker_denied", "Debian KirOS launch has no origin proof")
    _, executable = executable_for(cli, config, None)
    connector = bridge_server(config._source_path, cli)
    credential = str(credential_path(config.data_dir, session))
    expected = [str(executable), *cli_arguments(cli, profile.model, credential, connector)]
    try:
        cwd = str(Path(worker.cwd).resolve(strict=True))
    except (OSError, RuntimeError) as error:
        raise BridgeError(
            "team_worker_denied", "The Debian worker directory is unavailable"
        ) from error
    if (
        record.get("bridge_session") != session
        or record.get("cli") != cli
        or origin.get("source") != "launch"
        or origin.get("bridge_team_id") != work["team_id"]
        or not record.get("team_id")
        or record["team_id"] != origin.get("team_id")
        or not record.get("member_id")
        or record["member_id"] != origin.get("member_id")
        or not record.get("generation")
        or record["generation"] != origin.get("generation")
        or record.get("command") != expected
        or arguments[-(len(expected) - 1) :] != expected[1:]
        or arguments.count("--model") != 1
        or any(arg.startswith("--model=") for arg in arguments)
        or record.get("cwd") != cwd
    ):
        raise BridgeError(
            "team_worker_denied", "Debian KirOS launch does not match the fixed worker profile"
        )
    return digest(["debian-kiros-launch-v1", generation, origin, record["cwd"], expected])
