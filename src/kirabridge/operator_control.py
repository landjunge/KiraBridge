"""Local operator application behavior, independent of HTTP, SQL and the Bridge object."""

from __future__ import annotations

import asyncio
import json
import os
import plistlib
import re
import secrets
import shlex
import sys
import time
from contextlib import nullcontext
from pathlib import Path

import kirabridge
from kirabridge import macos_login
from kirabridge.agent_manager.cli_versions import cli_for_command, profiles_for_executable
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.chatgpt_service import tunnel_ready
from kirabridge.operator_actions import action_identity
from kirabridge.permissions import (
    LEVELS,
    automatic_for,
    level_for,
    messaging_automatic,
    permission_summary,
)
from kirabridge.visible_binding import native_pane_matches

# Status polling reuses one ps/launchctl observation for this long; actions and
# fresh=True (explicit refresh) always observe again.
SNAPSHOT_TTL_SECONDS = 30
SERVICE_LABELS = {
    "bridge": "com.kirabridge.bridge",
    "grok_app": "com.kirabridge.grok-app",
    "chatgpt": "com.kirabridge.chatgpt",
    "events": "com.kirabridge.chat-events",
}
NAMES = {
    "bridge": "KiraBridge",
    "grok_app": "Grok Chat",
    "chatgpt": "Kira / ChatGPT · Verbindung",
    "events": "Antwortzustellung",
    "codex": "Codex · Terminal",
    "grok": "Grok Build (CLI)",
    "opencode": "OpenCode",
    "opencode_http": "OpenCode HTTP",
    "gemini": "Gemini",
    "claude": "Claude",
    "copilot": "Copilot",
    "kiros": "KirOS",
    "console": "Steuerfenster",
}
TUNNEL_DISCONNECTED = ("Läuft, aber nicht verbunden", "Running, but not connected")
INPUT_TERMINAL_STATES = {"completed", "failed", "cancelled", "unknown", "blocked", "rejected"}
# CLI family identity is also used for ACP inventory, so it cannot authorize
# interactive launch flags. Only these native profile kinds have that path.
VISIBLE_CLI_KINDS = {
    "claude_code": "claude",
    "codex": "codex",
    "copilot_cli": "copilot",
    "gemini_cli": "gemini",
    "opencode": "opencode",
    "kiros": "kiros",
}
VISIBLE_EFFORTS = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh"),
}


def visible_cli_kind(agent_id, profile):
    cli = VISIBLE_CLI_KINDS.get(profile.kind)
    executable = profile.executable or ""
    # The existing Qwen terminal profile uses the dual-mode Qwen Code CLI.
    # Its managed adapter explicitly adds --acp; the visible launch never does.
    if agent_id == "qwen" and profile.kind == "qwen_acp":
        return "qwen" if cli_for_command(executable) == "qwen" else None
    if not cli or Path(executable).name == "claude-agent-acp":
        return None
    detected_cli = cli_for_command(executable)
    return cli if detected_cli in (None, cli) else None


def kiros_session(words):
    """A running KirOS session: the interpreter runs .../bin/kiros with options only."""
    if len(words) < 2 or not words[1].endswith("/bin/kiros"):
        return False
    if not re.fullmatch(r"[Pp]ython[0-9.]*", Path(words[0]).name):
        return False
    rest = words[2:]
    return not rest or (rest[0].startswith("--") and "--version" not in rest)


def _codex_helper(words):
    # ChatGPT runs a long-lived codex -c key=value ... exec-server without a TTY.
    # Inspect the subcommand only. A user's prompt may also mention a server.
    index = 1
    while index < len(words):
        word = words[index]
        if word in ("-c", "--config", "--enable", "--disable"):
            index += 2
        elif word.startswith(("--config=", "--enable=", "--disable=")):
            index += 1
        else:
            return word in {"exec-server", "app-server", "daemon", "mcp-server"}
    return False


def _profile_processes(rows):
    result = []
    for process in rows:
        args = process["args"]
        try:
            words = shlex.split(args)
        except ValueError:
            words = []
        if process["comm"] == "codex" and words and Path(words[0]).name == "codex":
            if _codex_helper(words):
                continue
        elif "app-server" in args or " daemon " in args:
            continue
        result.append((process["pid"], process["comm"], words[:3], kiros_session(words)))
    return result


def kiros_engine(agents):
    """The OpenRouter agent KirOS turns run on: `openrouter` first, as in KirOS itself."""
    preferred = agents.get("openrouter")
    if preferred is not None and preferred.kind == "openrouter_api":
        return preferred
    return next((item for item in agents.values() if item.kind == "openrouter_api"), None)


def kiros_launch_choices(agents):
    """KirOS: a model from KiraBridge's reviewed list and file tools on or off."""
    from kirabridge.agent_manager import AgentManager

    engine = kiros_engine(agents or {})
    offered = AgentManager.openrouter_choices(engine) if engine else {}
    models = offered.get("selectable_models", [])
    return {
        "model": ["cli-default", *(item["id"] for item in models)],
        "effort": ["default"],
        "permission": ["policy", "tools"] if offered.get("tool_operations") else ["policy"],
        "tool_models": [item["id"] for item in models if item["tools"]],
    }


def visible_launch_choices(agent_id, profile, agents=None):
    cli = visible_cli_kind(agent_id, profile)
    if cli is None:
        return {}
    if cli == "kiros":
        return kiros_launch_choices(agents)
    return {
        "model": ["configured", "cli-default"] if profile.model else ["cli-default"],
        "effort": ["default", *VISIBLE_EFFORTS.get(cli, ())],
        "permission": ["policy", "plan"] if cli in {"claude", "codex", "qwen"} else ["policy"],
    }


def visible_launch_block(agent_id, profile, agents):
    cli = visible_cli_kind(agent_id, profile)
    if cli is None or not profile.executable:
        return None
    # These canonical profiles launch through env to supply their MCP config.
    wrapped = profile.bridge_tools and agent_id == cli and cli in {"gemini", "opencode"}
    executable = "/usr/bin/env" if wrapped else profile.executable
    if (wrapped or sys.platform != "darwin") and len(
        profiles_for_executable(executable, agents)
    ) > 1:
        return "visible_target_ambiguous"
    return None


def service_plist(label):
    return Path.home() / "Library/LaunchAgents" / (label + ".plist")


def doctor_check(identifier, status, name, message):
    return {
        "id": identifier,
        "status": status,
        "ok": status != "attention",
        "name": name[0],
        "name_en": name[1],
        "message": message[0],
        "message_en": message[1],
    }


def doctor_config_loaded(config, snapshot):
    core = snapshot["bridge"]
    return not core.get("error") and (
        core.get("runtime", {}).get("config_sha256") == config._source_sha256
    )


def release_identity():
    """Version and source commit of this console's own installed release, for display.

    A development checkout or an unreadable manifest reports no commit.
    """
    try:
        from kirabridge.platform_adapters.macos.system_identity import installed_source_commit

        commit = installed_source_commit(Path(kirabridge.__file__).parent)
    except Exception:
        commit = None
    return {"version": kirabridge.__version__, "source_commit": commit or None}


# Strong references: the event loop only keeps weak ones, so a fire-and-forget task
# without one can be garbage-collected before it runs.
_BACKGROUND_TASKS: set[asyncio.Task] = set()


class OperatorControl:
    def __init__(
        self,
        *,
        config,
        queries,
        daemon,
        platform,
        actions,
        maintenance,
        grant_window,
        audit,
        connectors,
    ):
        self.config, self.queries = config, queries
        self.daemon, self.platform, self.actions = daemon, platform, actions
        self.maintenance, self.grant_window = maintenance, grant_window
        self.audit, self.connectors = audit, connectors
        self.operations = None  # Set by the composition root before exposure.
        self.lock = asyncio.Lock()
        self.status_lock = asyncio.Lock()
        self._health_read = None
        self.cache = None
        self.cache_at = 0.0

    async def rpc(self, *args, **kwargs):
        return await self.daemon.call(*args, **kwargs)

    async def command(self, *args, **kwargs):
        return await self.platform.command(*args, **kwargs)

    async def processes(self):
        return await self.platform.processes()

    def record_surface(self, surface):
        self.audit.record("console.view", {"surface": surface})

    async def action(self, value):
        async with self.lock:

            async def dispatch(name, action, action_id):
                if "launch_options" not in value:
                    return await self.service_action(name, action, action_id)
                return await self.service_action(
                    name, action, action_id, launch_options=value["launch_options"]
                )

            result = await self.actions.execute(value, dispatch)
            self.cache = None
            return result

    def connections(self):
        return {
            "grok": self.connectors.summary(),
            "checks": self.queries.recent_connection_checks(),
            "chatgpt_url": "https://chatgpt.com",
            "grok_url": "https://grok.com",
        }

    def busy(self):
        return self.queries.busy()

    async def header_status(self):
        """Observe the native header without the process inventory or its cache."""
        health = await self._poll_health()
        bridge = {}
        if "error" in health:
            bridge["error"] = True
        elif isinstance(health.get("dispatcher_active"), bool):
            bridge["dispatcher_active"] = health["dispatcher_active"]
        return {
            "bridge": bridge,
            "maintenance": bool(self.maintenance()),
            "busy": self.busy(),
            "pending_count": self.queries.pending_count(),
        }

    async def snapshot(self, *, fresh=False):
        async with self.status_lock:
            return await self._snapshot(fresh=fresh)

    async def _snapshot(self, *, fresh=False):
        if not fresh and self.cache and time.monotonic() - self.cache_at < SNAPSHOT_TTL_SECONDS:
            return self.cache
        config = self.config()
        rows, health, *jobs = await asyncio.gather(
            self.processes(),
            self._observe_health() if fresh else self._poll_health(),
            *(
                self.command("/bin/launchctl", "print", f"gui/{os.getuid()}/{label}")
                for label in SERVICE_LABELS.values()
            ),
        )
        cards = []
        for name, (code, output, _) in zip(SERVICE_LABELS, jobs, strict=True):
            match = re.search(r"\bpid = (\d+)", output) if code == 0 else None
            pid = int(match[1]) if match else None
            if name == "chatgpt" and not pid:
                pid = next(
                    (
                        p["pid"]
                        for p in rows
                        if p["comm"] == "tunnel-client" and "--profile kirabridge" in p["args"]
                    ),
                    None,
                )
            if name == "bridge":
                pid = health.get("runtime", {}).get("pid") or pid
                active = bool(health.get("dispatcher_active")) or any(p["pid"] == pid for p in rows)
            else:
                active = any(p["pid"] == pid for p in rows) if pid else False
            cards.append(
                {
                    "id": name,
                    "name": NAMES[name],
                    "active": active,
                    "state": "warning"
                    if name == "bridge" and active and not health.get("dispatcher_active")
                    else "active"
                    if active
                    else "inactive",
                    "pid": pid,
                    "managed": bool(match),
                    "restart_available": bool(match) or (name == "chatgpt" and active),
                    "restart_label": "Neu verbinden"
                    if name in {"chatgpt", "grok_app"}
                    else "Neustart",
                    "detail": "Aktiv · Antwort fehlt"
                    if name == "bridge" and active and not health.get("dispatcher_active")
                    else "Aktiv"
                    if active
                    else "Inaktiv",
                }
            )
        # Decode each process once, outside the console event loop. This is
        # presentation only and never authorizes a launch or a terminal action.
        processes = await asyncio.to_thread(_profile_processes, rows)
        for name, executable in config.agents.items():
            paths = (
                {executable.executable, str(Path(executable.executable).resolve())}
                if executable and executable.executable
                else set()
            )
            kiros = bool(executable and executable.kind == "kiros")
            pids = [
                pid
                for pid, command, words, is_kiros in processes
                if command == name or (is_kiros if kiros else paths.intersection(words))
            ]
            available = bool(
                executable and executable.executable and Path(executable.executable).is_file()
            )
            cards.append(
                {
                    "id": name,
                    "name": NAMES.get(name, name),
                    "active": bool(pids),
                    "state": "active" if pids else "inactive",
                    "pids": pids,
                    "installed": available,
                    "restart_available": False,
                    "detail": "Aktiv" if pids else "Inaktiv" if available else "Nicht installiert",
                }
            )
        cards.append(
            {
                "id": "console",
                "name": NAMES["console"],
                "active": True,
                "state": "active",
                "pid": os.getpid(),
                "managed": True,
                "restart_available": True,
                "detail": "Aktiv",
            }
        )
        levels = {name: level_for(policy) for name, policy in config.principals.items()}
        pending = self.queries.pending()
        result = {
            "observed_at": time.time(),
            "services": cards,
            "bridge": health,
            "release": release_identity(),
            "maintenance": self.maintenance(),
            "permission_levels": levels,
            "permission_choices": LEVELS,
            "permission_details": {
                name: permission_summary(config, name) for name in config.principals
            },
            "settings_loaded": bool(config._source_sha256)
            and not health.get("error")
            and health.get("runtime", {}).get("config_sha256") == config._source_sha256,
            "permissions_consistent": len(set(levels.values())) == 1,
            "team_enabled": config.team.enabled,
            "level": levels.get("chatgpt", levels.get("local", "ask")),
            "pending": pending,
            "busy": self.busy(),
            "identities": [
                {"id": "chatgpt", "name": "Kira · ChatGPT", "url": "https://chatgpt.com"},
                {"id": "grok_app", "name": NAMES["grok_app"], "url": "https://grok.com"},
            ],
        }
        self.cache, self.cache_at = result, time.monotonic()
        return result

    async def _poll_health(self):
        # Share only an in-flight read. A closed view must not cancel other readers.
        if self._health_read is None or self._health_read.done():
            self._health_read = asyncio.create_task(self._observe_health())
        return await asyncio.shield(self._health_read)

    async def _observe_health(self):
        try:
            return await self.rpc("bridge_health", timeout=3)
        except Exception as exc:
            return {
                "dispatcher_active": False,
                "error": {"code": getattr(exc, "code", "unreachable"), "message": str(exc)},
            }

    async def terminal_input(self, value):
        identity = action_identity(value)
        arguments = {
            "pane_id": value.get("pane_id"),
            "expected_pid": value.get("expected_pid"),
            "text": value.get("text", ""),
            "submit": True,
        }
        for name in ("key", "expected_cursor", "expected_agent_pid"):
            if name in value:
                arguments[name] = value[name]
        try:
            result = await self.rpc(
                "action_request",
                {
                    "completion_target": "ui-input:" + identity,
                    "request": {
                        "task_id": "input-" + identity,
                        "idempotency_key": "input-" + identity,
                        "operation": "session.input",
                        "arguments": arguments,
                    },
                },
            )
        except BridgeError as exc:
            # There is no task to poll after a proven admission rejection.
            # A timeout or a missing task alone is never proof of non-delivery.
            report = getattr(exc, "diagnostic", None)
            if (
                isinstance(report, dict)
                and report.get("task_id") == "input-" + identity
                and report.get("operation") == "session.input"
                and report.get("error_code") == exc.code
                and report.get("state") == "not_submitted"
                and report.get("accepted") is False
                and report.get("started") is False
            ):
                return {
                    "id": report["task_id"],
                    "state": "not_submitted",
                    "error_code": exc.code,
                    "accepted": False,
                    "started": False,
                }
            raise
        return await self.terminal_input_status(
            identity, wait_seconds=5 if result.get("state") == "queued" else 0
        )

    async def terminal_input_status(self, identity, *, wait_seconds=0):
        """Read this UI intent and acknowledge only its processed completion.

        Status requests never enqueue or repeat input. Outcome and completion
        notice commit atomically; an absent notice after a terminal task can
        also mean it was already acknowledged or explicitly retired.
        """
        identity = action_identity({"action_id": identity})
        session = getattr(self.daemon, "session", None)
        async with session() if session else nullcontext(self.rpc) as invoke:
            return await self._input_status(invoke, identity, wait_seconds)

    @staticmethod
    async def _input_status(invoke, identity, wait_seconds):
        task_id, target = "input-" + identity, "ui-input:" + identity

        async def current():
            task = await invoke("task_get", {"task_id": task_id})
            if task.get("id") != task_id or task.get("operation") != "session.input":
                raise BridgeError("terminal_task_mismatch", "Terminalauftrag nicht zugeordnet")
            return task

        task = await current()
        processed = 0
        try:
            delivery = await invoke(
                "completion_receive",
                {
                    "target": target,
                    "source_id": task_id,
                    "limit": 20,
                    "wait_seconds": 0 if task["state"] in INPUT_TERMINAL_STATES else wait_seconds,
                },
            )
            notices = delivery.get("notices", [])
            for notice in notices:
                payload = notice.get("payload", {})
                if (
                    notice.get("target") != target
                    or payload.get("task_id") != task_id
                    or payload.get("source") != "task"
                ):
                    raise BridgeError(
                        "completion_scope_mismatch", "Rückmeldung gehört nicht zu dieser Eingabe"
                    )
                # A late notice may supersede an older unknown result. Read the
                # actual task immediately before acknowledging the observation.
                task = await current()
                if task["state"] not in INPUT_TERMINAL_STATES:
                    return {**task, "ui_completion": {"pending": True, "processed": processed}}
                await invoke(
                    "completion_ack",
                    {"notice_id": notice["id"], "receipt": notice["receipt"]},
                )
                processed += 1
            return {
                **task,
                "ui_completion": {"pending": len(notices) == 20, "processed": processed},
            }
        except BridgeError as exc:
            # Keep the original task identity/result. The next scoped status
            # read can reconcile a missing ACK reply; it never resends input.
            return {
                **task,
                "ui_completion": {
                    "pending": True,
                    "processed": processed,
                    "error": {"code": exc.code},
                },
            }

    async def reload_bridge(self):
        health = await self.operations.activate()
        return {
            **health,
            "state": "completed",
            "message": "Neustart und geladener Stand bestätigt.",
        }

    async def _bound_qwen_running(self, config):
        binding = config.visible_handoffs.bindings.get("qwen")
        if not binding or not binding.pane_id.startswith("terminal:"):
            return False
        try:
            catalog = await self.rpc("session_catalog")
        except BridgeError:
            return False
        if catalog.get("status") != "available" or "terminal_app" in catalog.get(
            "transport_errors", {}
        ):
            return False
        # The direct catalog matches native window/TTY identity to a fresh OS process snapshot.
        tty = "/dev/" + binding.pane_id.rsplit(":", 1)[-1]
        return any(
            row.get("transport") == "terminal_app"
            and row.get("pane_id") == binding.pane_id
            and row.get("tty") == tty
            and row.get("expected_pid") == binding.expected_pid
            and row.get("agent_candidate") == "qwen"
            and row.get("agent_pid") == binding.agent_pid
            and row.get("process_owner_verified") is True
            and row.get("configured_binding_current") is True
            and not row.get("identity_ambiguous")
            and native_pane_matches(row, binding.pane_id)
            for row in catalog.get("sessions", [])
        )

    async def service_action(
        self, name, action, action_id, *, launch_options=None, installed_only=False
    ):
        config = self.config()
        if (
            not isinstance(name, str)
            or not isinstance(action, str)
            or action not in {"start", "restart"}
        ):
            raise BridgeError("invalid_request", "Unbekannter Prozess oder unbekannte Aktion")
        if name == "grok_app" and action == "restart":
            health = await self.reload_bridge()
            return {
                "state": "reconnected",
                "runtime": health.get("runtime"),
                "gateway_preserved": True,
                "message": "Der Bridge-Zugriff ist neu verbunden. "
                "Adresse und Kontoverknüpfung bleiben erhalten.",
            }
        if name == "console" and action == "restart":

            async def restart_console():
                await asyncio.sleep(0.4)
                await self.command(
                    "/bin/launchctl",
                    "kickstart",
                    "-k",
                    f"gui/{os.getuid()}/com.kirabridge.approvals",
                )

            task = asyncio.create_task(restart_console())
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)
            return {"state": "starting", "message": "Das Steuerfenster wird neu verbunden."}
        if name in config.agents:
            snapshot = await self.snapshot(fresh=True)
            current = next(row for row in snapshot["services"] if row["id"] == name)
            if current["active"] or (
                name == "qwen" and action == "start" and await self._bound_qwen_running(config)
            ):
                return {
                    "state": "active",
                    "existing_session_preserved": True,
                    "message": "Die vorhandene Sitzung läuft weiter. Wähle sie unter Terminals.",
                }
            if action != "start":
                raise BridgeError(
                    "agent_window_missing",
                    "Kein vorhandenes Agentenfenster. "
                    "Ein neues Fenster erfordert deinen Startauftrag.",
                )
            profile = config.agents.get(name)
            if (
                not profile.executable
                or not Path(profile.executable).is_absolute()
                or not Path(profile.executable).is_file()
                or not os.access(profile.executable, os.X_OK)
            ):
                raise BridgeError("agent_missing", "Das Terminalprogramm ist nicht installiert")
            cwd = str(Path.home() / "workspace/KiraBridge")
            if not Path(cwd).is_dir():
                cwd = str(Path.home())
            from kirabridge.agent_manager.full_access import bridge_server

            argv = [profile.executable]
            if launch_options is None:
                launch_options = {}
            if not isinstance(launch_options, dict) or set(launch_options) - {
                "model",
                "effort",
                "permission",
            }:
                raise BridgeError("invalid_request", "Unbekannte Agentenvorgabe")
            choices = visible_launch_choices(name, profile, config.agents)
            if not choices:
                raise BridgeError(
                    "visible_launch_unsupported",
                    "Für dieses Profil ist kein sichtbarer Start hinterlegt",
                )
            block = visible_launch_block(name, profile, config.agents)
            if block:
                raise BridgeError(block, "Das Programm ist mehreren Profilen zugeordnet")
            cli = visible_cli_kind(name, profile)
            model_choice = launch_options.get("model", choices["model"][0])
            effort = launch_options.get("effort", "default")
            permission = launch_options.get("permission", "policy")
            if model_choice not in choices["model"]:
                raise BridgeError("invalid_request", "Das Modell ist keine freigegebene Auswahl")
            if effort not in choices["effort"]:
                raise BridgeError(
                    "invalid_request", "Diese Denkstufe wird für die CLI nicht angeboten"
                )
            if permission not in choices["permission"]:
                raise BridgeError("invalid_request", "Unbekannter Berechtigungsmodus")
            if cli == "kiros":
                engine = kiros_engine(config.agents)
                chosen = engine.model if model_choice == "cli-default" and engine else model_choice
                if permission == "tools" and chosen not in choices["tool_models"]:
                    raise BridgeError(
                        "invalid_request", "Dieses Modell kann keine Dateiwerkzeuge nutzen"
                    )
                worker = config.team.workers.get(name)
                if worker and worker.cwd and Path(worker.cwd).is_dir():
                    cwd = worker.cwd  # KirOS refuses its file tools in the home folder.
            # Every CLI KiraBridge starts speaks as its own session (e.g. claude#2), so a
            # reply reaches this window and never a sibling window of the same principal.
            window_task_id = "control-" + action_id
            session = None
            if (profile.bridge_tools or cli == "kiros") and name in config.principals:
                from kirabridge.session_identity import ENVIRONMENT

                session = await self.rpc(
                    "session_issue",
                    {"principal_name": name, "agent": name, "launch_task_id": window_task_id},
                )
                if session.get("error") or not isinstance(session.get("file"), str):
                    raise BridgeError(
                        "session_issue_failed", "Die CLI-Sitzung konnte nicht angelegt werden"
                    )
            if cli == "kiros" and session:
                argv += ["--session-file", session["file"]]
            if profile.bridge_tools:
                spec = bridge_server(config._source_path, name)
                if session:
                    spec["env"] = {ENVIRONMENT: session["file"]}
                servers = json.dumps({"mcpServers": {"kirabridge": spec}})
                full = config.principals["local"].permission_level == "full"
                if name == cli == "codex":
                    argv += [
                        "-c",
                        "mcp_servers.kirabridge.command=" + json.dumps(spec["command"]),
                        "-c",
                        "mcp_servers.kirabridge.args=" + json.dumps(spec["args"]),
                    ]
                    if session:
                        argv += [
                            "-c",
                            f"mcp_servers.kirabridge.env.{ENVIRONMENT}="
                            + json.dumps(session["file"]),
                        ]
                    if full and permission != "plan":
                        argv += ["--sandbox", "danger-full-access", "-c", 'approval_policy="never"']
                elif name == cli == "claude":
                    argv += ["--mcp-config", servers]
                    if full and permission != "plan":
                        argv += ["--permission-mode", "bypassPermissions"]
                elif name == cli == "copilot":
                    argv += ["--additional-mcp-config", servers]
                    if full:
                        argv += ["--allow-all"]
                elif name == cli == "gemini":
                    from kirabridge.chatgpt_setup import replace_private

                    settings = Path(config._source_path).parent / "gemini-terminal.json"
                    replace_private(settings, servers)
                    argv = [
                        "/usr/bin/env",
                        "GEMINI_CLI_SYSTEM_SETTINGS_PATH=" + str(settings),
                        *argv,
                    ]
                    if full:
                        argv += ["--approval-mode", "yolo"]
                elif name == cli == "opencode":
                    from kirabridge.agent_manager.full_access import opencode_settings

                    native = opencode_settings(profile, spec, full=full)
                    if model_choice == "cli-default":
                        native.pop("model", None)
                    environment = ["/usr/bin/env"]
                    if profile.base_url and profile.model:
                        environment += ["-u", profile.api_key_env]
                    argv = [*environment, "OPENCODE_CONFIG_CONTENT=" + json.dumps(native), *argv]
            if model_choice == "configured":
                argv += ["--model", profile.model]
            elif cli == "kiros" and model_choice != "cli-default":
                argv += ["--model", model_choice]
            if cli == "kiros" and permission == "tools":
                argv += ["--tools"]
            if effort != "default":
                if cli == "claude":
                    argv += ["--effort", effort]
                elif cli == "codex":
                    argv += ["-c", f'model_reasoning_effort="{effort}"']
            if permission == "plan":
                if cli == "claude":
                    argv += ["--permission-mode", "plan"]
                elif cli == "codex":
                    argv += ["--sandbox", "read-only"]
                elif cli == "qwen":
                    argv += ["--approval-mode", "plan"]
            from kirabridge.session_manager import CardLaunchProfile, SessionOpen

            launch_profile = None
            if (
                sys.platform == "darwin"
                and argv[0] == profile.executable
                and (len(profiles_for_executable(argv[0], config.agents)) > 1)
            ):
                launch_profile = CardLaunchProfile(
                    id=name,
                    executable=str(Path(argv[0]).resolve(strict=True)),
                    profile_sha256=digest(profile.model_dump(mode="json")),
                )
            window_args = SessionOpen(cwd=cwd, argv=argv, launch_profile=launch_profile)
            window_grant = self.grant_window("local", window_task_id, window_args)
            if launch_profile:
                return await self.rpc(
                    "task_request",
                    {
                        "request": {
                            "operation": "session.open",
                            "task_id": window_task_id,
                            "idempotency_key": window_task_id,
                            "arguments": window_args.model_copy(
                                update={"window_authorization": window_grant}
                            ).model_dump(),
                        }
                    },
                )
            return await self.rpc(
                "session_open",
                {
                    "cwd": cwd,
                    "task_id": window_task_id,
                    "idempotency_key": window_task_id,
                    "argv": argv,
                    "window_authorization": window_grant,
                },
            )
        if name not in SERVICE_LABELS or action not in {"start", "restart"}:
            raise BridgeError("invalid_request", "Unbekannter Prozess oder unbekannte Aktion")
        label = SERVICE_LABELS[name]
        target = f"gui/{os.getuid()}/{label}"
        path = service_plist(label)
        code, output, _ = await self.command("/bin/launchctl", "print", target)
        loaded = code == 0
        if name == "chatgpt" and not installed_only:
            from kirabridge.chatgpt_service import (
                ensure_chatgpt_service,
                restore_chatgpt_service,
            )
            from kirabridge.setup_dependencies import local_client

            unmanaged_active = False
            if not loaded:
                current = next(
                    row
                    for row in (await self.snapshot(fresh=True))["services"]
                    if row["id"] == name
                )
                unmanaged_active = bool(current["active"])
            binary = local_client(Path(config._source_path))
            profile = Path(config._source_path).parent / "tunnel/kirabridge.yaml"
            if not binary or not profile.is_file():
                raise BridgeError(
                    "connection_missing", "Die ChatGPT-Verbindung muss einmal verknüpft werden"
                )
            update = ensure_chatgpt_service(
                Path(config._source_path),
                binary,
                create=True,
                loaded_output=output if loaded else None,
            )
            if unmanaged_active:
                return {
                    "state": "active",
                    "existing_runtime_preserved": True,
                    "autostart_updated": update["changed"],
                    "message": "Die vorhandene ChatGPT-Verbindung ist aktiv.",
                }
            if (update["changed"] or update["reload_required"]) and loaded:
                code, _, _ = await self.command("/bin/launchctl", "bootout", target)
                if code:
                    restore_chatgpt_service(update)
                    raise BridgeError(
                        "service_start", "ChatGPT-Dienst konnte nicht neu geladen werden"
                    )

                async def bootstrap():
                    deadline = time.monotonic() + 30
                    for attempt in range(30):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return 5
                        try:
                            code, _, _ = await self.command(
                                "/bin/launchctl",
                                "bootstrap",
                                f"gui/{os.getuid()}",
                                str(path),
                                timeout=min(8, remaining),
                            )
                        except TimeoutError as exc:
                            # A timed-out launchctl command may have succeeded.
                            # Preserve the receipt/definition; never replay it.
                            raise BridgeError(
                                "service_start_unknown",
                                "ChatGPT-Dienststart unklar; Zustand lokal prüfen.",
                            ) from exc
                        if code != 5 or attempt == 29:
                            return code
                        await asyncio.sleep(min(1, max(0, deadline - time.monotonic())))
                    return 5

                code = await bootstrap()
                if code:
                    restore_chatgpt_service(update)
                    restored = await bootstrap()
                    raise BridgeError(
                        "service_start",
                        "ChatGPT-Start fehlgeschlagen; vorheriger Dienst "
                        + ("wiederhergestellt" if restored == 0 else "muss lokal gestartet werden"),
                    )
                return {
                    "state": "starting",
                    "autostart_updated": True,
                    "message": "ChatGPT-Verbindung mit automatischem Wiederanlauf gestartet.",
                }
        if name == "bridge" and action == "restart" and loaded:
            return await self.reload_bridge()
        if not path.is_file():
            raise BridgeError("service_missing", "Dieser Dienst ist noch nicht eingerichtet")
        try:
            definition = plistlib.loads(path.read_bytes())
        except (OSError, ValueError, TypeError, plistlib.InvalidFileException):
            raise BridgeError("service_conflict", "Ungültige Dienstdefinition") from None
        if not isinstance(definition, dict) or definition.get("Label") != label:
            raise BridgeError("service_conflict", "Die Dienstzuordnung stimmt nicht überein")
        if installed_only and loaded:
            loaded_path = re.search(r"(?m)^\s*path = (.+)$", output)
            if not loaded_path or loaded_path[1].strip() != str(path):
                raise BridgeError(
                    "service_conflict", "Geladener Dienst gehört zu einer anderen Datei"
                )
        if action == "restart" and loaded:
            argv = ["/bin/launchctl", "kickstart", "-k", target]
        elif loaded:
            argv = ["/bin/launchctl", "kickstart", target]
        else:
            argv = ["/bin/launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)]
        code, _, error = await self.command(*argv)
        if code:
            raise BridgeError("service_start", "Start fehlgeschlagen: " + error[:300])
        return {
            "state": "starting",
            "message": "Start angefordert; der tatsächliche Zustand wird geprüft.",
        }

    async def permissions(self, value):
        level = value.get("level")
        revocations = value.get("revoke_operations")
        if level not in LEVELS and not (level is None and revocations):
            raise BridgeError("invalid_request", "Wähle eine der drei Rechtestufen")
        async with self.lock:
            health = await self.operations.configure(level=level, revoke_operations=revocations)
            self.cache = None
            return {
                "level": level,
                "label": LEVELS[level] if level else "Dauerhafte Ausnahme widerrufen",
                "active": True,
                "runtime": health.get("runtime"),
                "activation_id": health.get("activation_id"),
            }

    async def _doctor_disabled_services(self):
        try:
            code, output, _ = await self.command(
                "/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"
            )
        except (OSError, TimeoutError):
            return None
        if code != 0 or "disabled services = {" not in output:
            return None
        return set(re.findall(r'"([^"]+)"\s*=>\s*(?:disabled|true)\b', output))

    async def _doctor_tunnel(self):
        source = self.config()._source_path
        return await asyncio.to_thread(tunnel_ready, Path(source)) if source else None

    def doctor_services(self, snapshot, disabled, login, tunnel=None):
        config = self.config()
        observed = disabled is not None
        disabled = disabled or set()
        checks, candidates = [], []
        for row in snapshot["services"]:
            identifier = row["id"]
            if identifier not in SERVICE_LABELS:
                continue
            label = SERVICE_LABELS[identifier]
            name = (
                row["name"],
                {
                    "bridge": "KiraBridge",
                    "grok_app": NAMES["grok_app"],
                    "chatgpt": "Kira / ChatGPT · Connection",
                    "events": "Response delivery",
                }[identifier],
            )
            installed = service_plist(label).is_file()
            configured = identifier != "grok_app" or config.grok_connector.enabled
            disconnected = identifier == "chatgpt" and row["active"] and tunnel is False
            if not configured:
                status, message = (
                    "inactive",
                    ("In KiraBridge deaktiviert", "Disabled in KiraBridge"),
                )
            elif label in disabled:
                status, message = "inactive", ("In macOS deaktiviert", "Disabled in macOS")
            elif login.get(label) == "requires_approval":
                current = ("Aktiv", "Running") if row["active"] else ("Inaktiv", "Stopped")
                if disconnected:
                    current = TUNNEL_DISCONNECTED
                status, message = (
                    "attention",
                    (
                        f"{current[0]} · Autostart braucht Freigabe. {macos_login.HINT} · {label}",
                        f"{current[1]} · Login requires approval. {macos_login.HINT_EN} · {label}",
                    ),
                )
            elif disconnected:
                status, message = "attention", TUNNEL_DISCONNECTED
            elif row["active"]:
                status, message = "ok", ("Aktiv", "Active")
                if identifier == "grok_app":
                    message = (
                        "Dienst aktiv. Verbindung nicht geprüft.",
                        "Service running. Connection untested.",
                    )
                elif identifier == "chatgpt":
                    message = (
                        ("Aktiv und verbunden", "Active and connected")
                        if tunnel
                        else (
                            "Dienst aktiv. Verbindung nicht geprüft.",
                            "Service running. Connection untested.",
                        )
                    )
                elif identifier == "bridge" and not snapshot["bridge"].get("dispatcher_active"):
                    status, message = (
                        "attention",
                        ("Core antwortet nicht", "Core is not responding"),
                    )
            elif not installed:
                status, message = "attention", ("Dienst nicht eingerichtet", "Service not set up")
            elif not observed:
                status, message = (
                    "attention",
                    ("Startfreigabe nicht prüfbar", "Service enablement could not be checked"),
                )
            else:
                status, message = "attention", ("Inaktiv", "Inactive")
                candidates.append(identifier)
            checks.append(doctor_check(identifier, status, name, message))
        for label, state in login.items():
            if state == "requires_approval" and label not in SERVICE_LABELS.values():
                checks.append(
                    doctor_check(
                        "login_" + label.rsplit(".", 1)[-1],
                        "attention",
                        (label, label),
                        (
                            f"Autostart braucht Freigabe. {macos_login.HINT}",
                            f"Login requires approval. {macos_login.HINT_EN}",
                        ),
                    )
                )
        unknown = [label for label, state in login.items() if state == "unknown"]
        if unknown:
            checks.append(
                doctor_check(
                    "login_unknown",
                    "attention",
                    ("Autostart nicht prüfbar", "Login status unavailable"),
                    (", ".join(unknown),) * 2,
                )
            )
        return checks, candidates

    @staticmethod
    def doctor_grok_build(snapshot):
        row = next((item for item in snapshot["services"] if item["id"] == "grok"), None)
        label = NAMES["grok"]
        if row is None:
            de, en = "Kein CLI-Profil eingerichtet.", "No CLI profile configured."
        else:
            de, en = (
                ("Programmdatei vorhanden.", "Executable file found.")
                if row["installed"]
                else ("Konfigurierte Programmdatei fehlt.", "Configured executable file missing.")
            )
            if row["active"]:
                de, en = de + " Prozess erkannt.", en + " Process detected."
            else:
                de, en = de + " Kein Prozess erkannt.", en + " No process detected."
        return doctor_check(
            "grok",
            "info",
            (label, label),
            (de + " Anmeldung ungeprüft.", en + " Sign-in untested."),
        )

    async def doctor_team(self, snapshot):
        from kirabridge.roles import TEAM_WRITERS
        from kirabridge.voice_channel import VOICE_PRINCIPALS

        config = self.config()
        name = "Teamnachrichten", "Team messages"
        if not config.team.enabled:
            return doctor_check(
                "team", "inactive", name, ("Teamfunktion deaktiviert", "Team feature disabled")
            )
        try:
            if not doctor_config_loaded(config, snapshot):
                raise BridgeError("settings_unconfirmed", "Active settings have not been verified")
            teams = (await self.rpc("team_list"))["teams"]
        except (BridgeError, KeyError):
            return doctor_check(
                "team",
                "attention",
                name,
                (
                    "Teamrechte konnten nicht geprüft werden",
                    "Team permissions could not be checked",
                ),
            )

        ready = execution_only = 0
        for team in teams:
            active = {
                principal
                for principal, member in team["members"].items()
                if member["active"] and member["role"] in TEAM_WRITERS
            }
            policies = {
                principal: config.principals[principal]
                for principal in active & config.team.workers.keys() & config.principals.keys()
            }
            workers = active - {team["owner"]}
            if workers and all(
                principal in policies
                and policies[principal].team_only_execution
                and "team.write" not in policies[principal].capabilities
                for principal in workers
            ):
                execution_only += 1
                continue
            participants = {
                principal: policy
                for principal, policy in policies.items()
                if {"team.read", "team.write"} <= set(policy.capabilities)
            }
            if (
                len(participants) >= 2
                and participants.keys() != VOICE_PRINCIPALS
                and any(automatic_for(policy, "team.write") for policy in participants.values())
            ):
                ready += 1
        if not teams:
            return doctor_check(
                "team",
                "inactive",
                name,
                ("Kein Team für diesen Zugang sichtbar", "No team visible to this account"),
            )
        messaging_teams = len(teams) - execution_only
        detail_de = (
            f"Sende- und Quittierungsweg in {ready} von {messaging_teams} Teams autorisiert."
        )
        detail_en = (
            f"A send and acknowledgement route is authorized in {ready} of {messaging_teams} teams."
        )
        if not messaging_teams:
            detail_de = "Sichtbare Teams dienen der Ausführung."
            detail_en = "Visible teams are for execution."
        elif execution_only == 1:
            detail_de += " Ein weiteres Team dient der Ausführung."
            detail_en += " One other team is for execution only."
        elif execution_only:
            detail_de += f" {execution_only} weitere Teams dienen der Ausführung."
            detail_en += f" {execution_only} other teams are for execution only."
        return doctor_check(
            "team",
            "info" if not messaging_teams else "ok" if ready == messaging_teams else "attention",
            name,
            (detail_de + " Zustellung nicht geprüft.", detail_en + " Delivery untested."),
        )

    def doctor_direct(self, snapshot):
        config = self.config()
        name = "Direktnachrichten", "Direct messages"
        if not doctor_config_loaded(config, snapshot):
            detail = (
                "Aktive Direktrechte nicht geprüft",
                "Active direct-message permissions unchecked",
            )
        else:
            routes = sum(
                sender in config.principals[recipient].message_peers
                and "message.read" in config.principals[recipient].capabilities
                for sender, policy in config.principals.items()
                if "message.send" in policy.capabilities and messaging_automatic(policy)
                for recipient in (set(policy.message_peers) & config.principals.keys()) - {sender}
            )
            noun_de = "Sender-Empfänger-Richtung" if routes == 1 else "Sender-Empfänger-Richtungen"
            noun_en = "direction" if routes == 1 else "directions"
            detail = (
                f"{routes} {noun_de} freigegeben. Zustellung nicht geprüft.",
                f"{routes} authorized sender-to-recipient {noun_en}. Delivery untested.",
            )
        return doctor_check("direct", "info", name, detail)

    async def _doctor_repair(self, login):
        snapshot = await self.snapshot(fresh=True)
        checks, candidates = self.doctor_services(
            snapshot, await self._doctor_disabled_services(), login
        )
        maintenance = self.maintenance()
        repaired = []
        if "bridge" in candidates:
            await self.service_action(
                "bridge", "start", "doctor-core-" + secrets.token_hex(6), installed_only=True
            )
            repaired.append(("KiraBridge – Start angefordert", "KiraBridge – start requested"))
            for _ in range(20):
                try:
                    await self.rpc("bridge_health", timeout=2)
                    break
                except BridgeError:
                    await asyncio.sleep(0.2)
            else:
                raise BridgeError("service_start_pending", "KiraBridge antwortet noch nicht")
        if self._doctor_can_recover(maintenance, snapshot, checks, candidates, login):
            if await self.operations.recover():
                repaired.append(
                    ("Vorherige Einstellungen wiederhergestellt", "Previous settings restored")
                )
        if repaired:
            snapshot = await self.snapshot(fresh=True)
            checks, candidates = self.doctor_services(
                snapshot, await self._doctor_disabled_services(), login
            )
        for item in checks:
            identifier = item["id"]
            if identifier == "bridge" or identifier not in candidates:
                continue
            try:
                await self.service_action(
                    identifier, "start", "doctor-" + secrets.token_hex(6), installed_only=True
                )
                repaired.append(
                    (f"{item['name']} – Start angefordert", f"{item['name_en']} – start requested")
                )
            except BridgeError as exc:
                repaired.append((f"{item['name']} – {exc}", f"{item['name_en']} – start failed"))
        return repaired

    @staticmethod
    def _doctor_can_recover(maintenance, snapshot, checks, candidates, login):
        if login.get(SERVICE_LABELS["bridge"]) == "requires_approval":
            return False
        return bool(maintenance) and (
            "bridge" in candidates
            or not snapshot["bridge"].get("error")
            and any(check["id"] == "bridge" and check["status"] != "inactive" for check in checks)
        )

    async def doctor_terminal(self):
        name = "Terminalzugriff", "Terminal access"
        try:
            catalog = await self.rpc("session_catalog")
        except BridgeError:
            return doctor_check(
                "terminal", "attention", name, ("Katalog nicht verfügbar", "Catalog unavailable")
            )

        transport_names = {"terminal_app": "Terminal.app", "linux": "Linux PTY", "tmux": "tmux"}
        observations = catalog.get("transport_observations") or {}
        source = next((key for key in transport_names if key in observations), None)
        observation = observations[source] if source else catalog
        status = observation.get("catalog_status")
        scope = (transport_names[source],) * 2 if source else ("Sitzungskatalog", "Session catalog")
        if status == "complete":
            count = sum(
                source is None
                or row.get("transport") == source
                or (source == "tmux" and str(row.get("pane_id", "")).startswith("%"))
                for row in catalog.get("sessions", [])
            )
            if not count:
                message = "Vollständig erfasst, keine Sitzungen", "Complete check, no sessions"
            elif count == 1:
                message = "Vollständig erfasst, eine Sitzung", "Complete check, one session"
            else:
                message = (
                    f"Vollständig erfasst, {count} Sitzungen",
                    f"Complete check, {count} sessions",
                )
        else:
            message = {
                "incomplete": ("Erfassung unvollständig", "Check incomplete"),
                "stale": ("Erfassung veraltet", "Check out of date"),
                "unavailable": ("Erfassung nicht verfügbar", "Check unavailable"),
            }.get(status, ("Status der Erfassung unbekannt", "Check status unknown"))
        return doctor_check(
            "terminal",
            "ok" if status == "complete" else "attention",
            name,
            tuple(f"{label} · {text}" for label, text in zip(scope, message, strict=True)),
        )

    async def _doctor_snapshot_and_team(self):
        snapshot = await self.snapshot(fresh=True)
        return snapshot, await self.doctor_team(snapshot)

    async def _doctor_settings(self):
        name = "Aktuelle Einstellungen", "Current settings"
        try:
            policy = await self.rpc("policy_inspect")
        except BridgeError as exc:
            return doctor_check(
                "settings", "attention", name, (str(exc), "Settings status unavailable")
            )
        fresh = not policy.get("source_files", {}).get("changed_on_disk", True) and not policy.get(
            "configuration_file", {}
        ).get("changed_on_disk", True)
        message = (
            ("Geladen", "Loaded")
            if fresh
            else ("Neustart der Bridge erforderlich", "Bridge restart required")
        )
        return doctor_check("settings", "ok" if fresh else "attention", name, message)

    async def doctor(self, *, repair=False):
        login = await asyncio.to_thread(macos_login.login_status)
        repaired = []
        if repair:
            async with self.lock:
                repaired = await self._doctor_repair(login)
        (snapshot, team), disabled, terminal, settings, tunnel = await asyncio.gather(
            self._doctor_snapshot_and_team(),
            self._doctor_disabled_services(),
            self.doctor_terminal(),
            self._doctor_settings(),
            self._doctor_tunnel(),
        )
        checks, candidates = self.doctor_services(snapshot, disabled, login, tunnel)
        checks.append(self.doctor_grok_build(snapshot))
        maintenance = self.maintenance()
        repair_available = bool(candidates) or self._doctor_can_recover(
            maintenance, snapshot, checks, candidates, login
        )
        if maintenance:
            detail = " · ".join(
                filter(None, (maintenance["id"], maintenance["state"], maintenance["error"]))
            )
            checks.append(
                doctor_check(
                    "activation",
                    "attention",
                    ("Konfigurationsaktivierung", "Configuration activation"),
                    (detail, detail),
                )
            )
        checks.extend([terminal, team, self.doctor_direct(snapshot), settings])
        return {
            "checks": checks,
            "repair_available": repair_available,
            "repaired": [action[0] for action in repaired],
            "repaired_en": [action[1] for action in repaired],
            "observed_at": time.time(),
            "all_ok": all(c["ok"] for c in checks),
        }
