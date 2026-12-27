"""Authenticated HTTP presentation for the local operator application."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from pathlib import Path

from pydantic import ValidationError
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from kirabridge.agent_manager.cli_versions import NON_CLI_ADAPTERS, cli_for_profile
from kirabridge.bridge_core.models import BridgeError
from kirabridge.operations_service import configure_access as configure_access
from kirabridge.operations_service import replace_section as replace_section
from kirabridge.operator_control import visible_launch_block, visible_launch_choices
from kirabridge.permissions import level_for
from kirabridge.session_manager import SessionFocus
from kirabridge.task_observation import ACTIVE_STATES
from kirabridge.worker_cards import WorkerInventory

ASSETS = Path(__file__).with_name("console_assets")


def tool_grants(profile) -> dict:
    """The provider tools, operations and folders configured for one agent profile."""
    grants = {}
    for kind, names in (
        ("tools", ("qwen_mcp_tools", "openrouter_mcp_tools")),
        ("operations", ("qwen_mcp_operations", "openrouter_mcp_operations")),
        ("read_roots", ("qwen_mcp_read_roots", "openrouter_mcp_read_roots")),
    ):
        values = [v for name in names for v in getattr(profile, name, None) or []]
        if values:
            grants[kind] = values
    return grants


class ControlCenter:
    def __init__(self, service, authenticate):
        self.service, self.authenticate = service, authenticate
        self.worker_inventory = WorkerInventory()
        self.seen_surfaces = set()
        self._inventory_read = None
        self.routes = [
            Route("/protocol", self.protocol_page),
            Route("/api/control/status", self.status),
            Route("/api/cli", self.agent_cards),
            Route("/api/cli/wake", self.agent_wake, methods=["POST"]),
            Route("/api/apple-apps", self.apple_apps),
            Route("/api/app-cards", self.app_cards),
            Route("/api/app-cards/find", self.app_cards_find),
            Route("/api/website-cards", self.website_cards),
            Route("/api/app-cards/icons", self.app_cards_icons),
            Route("/api/app-cards/describe", self.app_cards_describe),
            Route("/api/app-cards/preflight", self.app_cards_preflight, methods=["POST"]),
            Route("/api/app-cards/import", self.app_cards_import, methods=["POST"]),
            Route("/api/app-cards/run", self.app_cards_run, methods=["POST"]),
            Route("/api/control/action", self.action, methods=["POST"]),
            Route("/api/control/doctor", self.doctor, methods=["GET", "POST"]),
            Route("/api/control/permissions", self.permissions, methods=["POST"]),
            Route("/api/control/protocol", self.protocol),
            Route("/api/control/connections", self.connections),
            Route("/api/control/return-channel", self.return_channel, methods=["GET", "POST"]),
            Route("/api/control/terminals", self.terminals),
            Route("/api/control/workers", self.workers),
            Route("/api/control/workers/focus", self.worker_focus, methods=["POST"]),
            Route("/api/control/terminal/read", self.terminal_read, methods=["POST"]),
            Route("/api/control/terminal/input", self.terminal_input, methods=["POST"]),
            Route(
                "/api/control/terminal/input/{action_id}",
                self.terminal_input_status,
                methods=["GET"],
            ),
            Route("/api/control/consent/{request_id}", self.consent, methods=["POST"]),
        ]

    async def status(self, request):
        self.authenticate(request)
        surface = (
            "desktop" if "KiraBridgeDesktop" in request.headers.get("user-agent", "") else "browser"
        )
        if surface not in self.seen_surfaces:
            self.seen_surfaces.add(surface)
            self.service.record_surface(surface)
        if request.query_params.get("view") == "header":
            return JSONResponse(await self.service.header_status())
        return JSONResponse(await self.service.snapshot())

    async def apple_apps(self, request):
        self.authenticate(request)
        from kirabridge.app_controls.apple_catalog import overview

        snapshot = await asyncio.to_thread(overview)
        return JSONResponse(snapshot)

    async def app_cards(self, request):
        from kirabridge.appcards.runtime import catalog

        self.authenticate(request)
        return JSONResponse(await asyncio.to_thread(catalog))

    async def app_cards_icons(self, request):
        from kirabridge.appcards import icons, runtime

        self.authenticate(request)
        return JSONResponse({"icons": await asyncio.to_thread(icons.icons, runtime.store())})

    async def card_read(self, request, operation):
        """The same answers MCP clients get from `appcard.find` and `appcard.describe`."""
        from kirabridge.appcards import queries, runtime, search

        self.authenticate(request)
        try:
            args = queries.INPUTS[operation].model_validate(dict(request.query_params))
        except ValidationError:
            raise BridgeError("invalid_request", "Ungültige Suchanfrage") from None
        result = await queries.run(operation, args, None)
        if operation == "appcard.find":
            result.update(await asyncio.to_thread(search.state, runtime.store()))
        return JSONResponse(result)

    async def app_cards_find(self, request):
        return await self.card_read(request, "appcard.find")

    async def website_cards(self, request):
        from kirabridge.browser import finding

        self.authenticate(request)
        query = request.query_params.get("query", "")[:500]
        return JSONResponse({"websites": await asyncio.to_thread(finding.menu, query)})

    async def app_cards_describe(self, request):
        return await self.card_read(request, "appcard.describe")

    async def app_cards_preflight(self, request):
        # Through the daemon, so the roots of the principal that would run it apply.
        self.authenticate(request)
        value = await self.body(request)
        try:
            reply = await self.service.rpc(
                "read_query", {"query": {"operation": "appcard.preflight", "arguments": value}}
            )
        except BridgeError as exc:
            if exc.code != "approval_required":
                raise
            message = "Prüfen braucht bei deiner Freigabestufe eine Genehmigung. "
            reply = {"error": {"code": exc.code, "message": message + "Ausführen fragt wie immer."}}
        return JSONResponse(reply)

    async def app_cards_import(self, request):
        from kirabridge.appcards import library, package, runtime, schema

        self.authenticate(request)
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > package.MAX_TOTAL:
                raise BridgeError("payload_limit", "Card package is too large")
        try:
            item = await asyncio.to_thread(library.add, runtime.store(), bytes(data))
        except schema.CardError as exc:
            raise BridgeError("invalid_request", str(exc)) from None
        return JSONResponse({"id": item["card"]["id"], "imported": item["imported"]})

    async def app_cards_run(self, request):
        self.authenticate(request)
        value = await self.body(request)
        request_id = value.pop("request_id", None)
        if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            raise BridgeError("invalid_request", "Eine Vorgangskennung fehlt")
        task_id = "appcard-" + request_id
        task = await self.service.rpc(
            "action_request",
            {
                "request": {
                    "task_id": task_id,
                    "idempotency_key": task_id,
                    "operation": "appcard.run",
                    "arguments": value,
                }
            },
        )
        if task.get("state") in ACTIVE_STATES:
            observation = await self.service.rpc(
                "read_query",
                {"query": {"operation": "task.observe", "task_id": task_id, "wait_seconds": 5}},
            )
            task = observation["task"]
        return JSONResponse(
            {
                "task_id": task_id,
                "state": task.get("state"),
                "result": task.get("result"),
                "error": (task.get("error") or {}).get("code"),
            }
        )

    async def terminals(self, request):
        self.authenticate(request)
        return JSONResponse(await self.service.rpc("session_catalog"))

    async def workers(self, request):
        self.authenticate(request)
        return await self.worker_inventory.response(self.service)

    async def worker_focus(self, request):
        self.authenticate(request)
        try:
            target = SessionFocus.model_validate(await self.body(request))
        except ValidationError:
            raise BridgeError("invalid_request", "Ungültige Worker-Auswahl") from None
        if (
            not target.generation
            or target.agent_pid is None
            or not target.pane_id.startswith("terminal:")
        ):
            raise BridgeError("invalid_request", "Ein genauer Terminal-Worker fehlt")
        # Core checks the exact TTY and generation before dispatch under
        # the session lock, even if dispatch was delayed after the click.
        task_id = "worker-focus-" + secrets.token_hex(16)
        task = await self.service.rpc(
            "action_request",
            {
                "request": {
                    "task_id": task_id,
                    "idempotency_key": task_id,
                    "operation": "session.focus",
                    "arguments": target.model_dump(exclude_none=True),
                }
            },
        )
        if task.get("state") in ACTIVE_STATES:
            observation = await self.service.rpc(
                "read_query",
                {"query": {"operation": "task.observe", "task_id": task_id, "wait_seconds": 5}},
            )
            task = observation["task"]
        result = task.get("result") or {}
        focused = (
            task.get("id") == task_id
            and task.get("operation") == "session.focus"
            and task.get("state") == "completed"
            and result.get("pane_id") == target.pane_id
            and result.get("expected_pid") == target.expected_pid
            and result.get("focused") is True
        )
        return JSONResponse({"focused": focused})

    async def _read_cli_inventory(self):
        try:
            inventory = await self.service.rpc("agent_inventory", {})
            cli_rows = inventory.get("cli_inventory")
            if isinstance(cli_rows, list):
                return cli_rows, None
            return [], "inventory_unavailable"
        except BridgeError as exc:
            return [], exc.code
        finally:
            self._inventory_read = None

    async def _cli_inventory(self):
        # The web console and native sidebar can ask for the same live read on load.
        if self._inventory_read is None:
            self._inventory_read = asyncio.create_task(self._read_cli_inventory())
        return await asyncio.shield(self._inventory_read)

    async def agent_wake(self, request):
        from kirabridge.kira_wake import set_agent_preference

        self.authenticate(request)
        value = await self.body(request)
        if (
            set(value) != {"agent_id", "enabled"}
            or not isinstance(value["agent_id"], str)
            or not isinstance(value["enabled"], bool)
        ):
            raise BridgeError("invalid_request", "Ungültige Weckoption")
        config = self.service.config()
        agent_id = value["agent_id"]
        if agent_id not in config.agents:
            raise BridgeError("invalid_request", "Unbekanntes Profil")
        saved = await asyncio.to_thread(set_agent_preference, config, agent_id, value["enabled"])
        return JSONResponse({"agent_id": agent_id, "enabled": saved.get(agent_id, False)})

    async def agent_cards(self, request):
        from kirabridge.kira_wake import agent_preferences

        self.authenticate(request)
        snapshot, (cli_rows, inventory_error) = await asyncio.gather(
            self.service.snapshot(fresh=request.query_params.get("fresh") == "1"),
            self._cli_inventory(),
        )
        config = self.service.config()
        services = {row["id"]: row for row in snapshot.get("services", [])}
        cards = {}
        agents = {}
        first_installations = {}
        for row in cli_rows:
            if row.get("executable_runnable") is not True:
                continue
            cli = row["cli"]
            first_installations.setdefault(cli, row)
            card = cards.setdefault(
                cli, {"cli": cli, "profiles": [], "installations": [], "fallback": None}
            )
            card["installations"].append(
                {"executable": row["executable"], "version": row.get("version"), "runnable": True}
            )
            card["cli_process_observed"] = row.get("cli_process_observed")
            associated_ids = [item["agent_id"] for item in row.get("profiles", [])]
            if row.get("agent_id"):
                associated_ids.append(row["agent_id"])
            for agent_id in associated_ids:
                if agent_id in agents:
                    continue
                profile = config.agents.get(agent_id)
                if (
                    profile is None
                    or profile.kind in NON_CLI_ADAPTERS
                    or cli_for_profile(agent_id, profile) != cli
                    or not profile.executable
                    or not os.path.isabs(profile.executable)
                    or os.path.realpath(profile.executable) != row["executable"]
                ):
                    continue
                service = services.get(agent_id, {})
                launch_block = visible_launch_block(agent_id, profile, config.agents)
                agents[agent_id] = self.cli_card_agent(
                    cli,
                    agent_id,
                    row,
                    profile,
                    service,
                    launch_block=launch_block,
                    agents=config.agents,
                )
                card["profiles"].append(agent_id)

        for cli, card in cards.items():
            if card["profiles"]:
                card["fallback"] = max(
                    card["profiles"],
                    key=lambda agent_id: (
                        bool(agents[agent_id]["launch_choices"]),
                        bool(agents[agent_id]["launch_block"]),
                    ),
                )
                continue
            agent_id = "inventory-" + cli
            while agent_id in config.agents or agent_id in agents:
                agent_id += "-"
            agents[agent_id] = self.cli_card_agent(cli, agent_id, first_installations[cli])
            card["fallback"] = agent_id

        preferences = await asyncio.to_thread(agent_preferences, config)
        for key, agent in agents.items():
            agent["wake_kira_on_completion"] = preferences.get(key, False)
            agent["worker_principals"] = sorted(
                name for name, worker in config.team.workers.items() if worker.agent == key
            )
            agent["tool_grants"] = tool_grants(config.agents.get(key))
        return JSONResponse(
            {
                "agents": list(agents.values()),
                "cli_cards": list(cards.values()),
                # Effective policy per account. Token names and secrets stay out.
                "access": {
                    name: {
                        "level": level_for(policy),
                        "capabilities": sorted(policy.capabilities),
                        "roots": policy.roots,
                        "read_roots": policy.read_roots,
                    }
                    for name, policy in config.principals.items()
                },
                "cli_inventory_available": inventory_error is None,
                "inventory_error": inventory_error,
                "observed_at": snapshot.get("observed_at"),
                "permission_level": config.principals.get("local").permission_level
                if config.principals.get("local")
                else "unknown",
            }
        )

    @staticmethod
    def cli_card_agent(
        cli, agent_id, row, profile=None, service=None, *, launch_block=None, agents=None
    ):
        service = service or {}
        retired = cli == "grok"
        return {
            "id": agent_id,
            "cli": cli,
            "name": {
                "codex": "Codex",
                "claude": "Claude",
                "qwen": "Qwen",
                "grok": "Grok Build (CLI)",
                "opencode": "OpenCode",
                "kiros": "KirOS",
            }.get(cli, cli.replace("-", " ").capitalize()),
            "configured": profile is not None,
            "installed": True,
            "active": bool(service.get("active")) and not retired,
            "retired": retired,
            "state": "retired" if retired else service.get("state", "unconfigured"),
            "detail": service.get("detail", "Nicht konfiguriert"),
            "kind": getattr(profile, "kind", None),
            "model": getattr(profile, "model", None),
            "effort": getattr(profile, "qwen_reasoning_effort", None)
            if cli == "qwen"
            else (getattr(profile, "grok_reasoning_effort", None) if cli == "grok" else None),
            "sandbox_mode": getattr(profile, "sandbox_mode", None),
            "version": row.get("version"),
            "executable": row["executable"],
            "probe_status": row.get("probe_status", "not_observed"),
            "compatibility": row.get("compatibility", {"status": "unknown"}),
            "launch_choices": visible_launch_choices(agent_id, profile, agents)
            if profile is not None and not launch_block
            else {},
            "launch_block": launch_block,
        }

    async def terminal_read(self, request):
        self.authenticate(request)
        value = await self.body(request)
        if not isinstance(value.get("pane_id"), str) or type(value.get("expected_pid")) is not int:
            raise BridgeError("invalid_request", "Bitte eine aktuelle Sitzung wählen")
        return JSONResponse(
            await self.service.rpc(
                "session_read",
                {
                    "pane_id": value["pane_id"],
                    "expected_pid": value["expected_pid"],
                },
            )
        )

    async def body(self, request):
        from kirabridge.approval_console import limited_body

        try:
            value = json.loads(await limited_body(request))
        except (ValueError, UnicodeDecodeError):
            raise BridgeError("invalid_request", "Die Eingabe ist ungültig") from None
        if not isinstance(value, dict):
            raise BridgeError("invalid_request", "Die Eingabe ist ungültig")
        return value

    async def protocol_page(self, request):
        return HTMLResponse((ASSETS / "protocol.html").read_text())

    async def protocol(self, request):
        self.authenticate(request)
        try:
            after = max(0, int(request.query_params.get("after", "0")))
            before = max(0, int(request.query_params.get("before", "0")))
        except ValueError:
            raise BridgeError("invalid_request", "Ungültige Protokollposition") from None
        return JSONResponse(self.service.queries.protocol(after, before))

    async def terminal_input(self, request):
        self.authenticate(request)
        return JSONResponse(await self.service.terminal_input(await self.body(request)))

    async def terminal_input_status(self, request):
        self.authenticate(request)
        task = await self.service.terminal_input_status(request.path_params["action_id"])
        return JSONResponse({"task": task})

    async def action(self, request):
        self.authenticate(request)
        return JSONResponse(await self.service.action(await self.body(request)))

    async def permissions(self, request):
        self.authenticate(request)
        return JSONResponse(await self.service.permissions(await self.body(request)))

    async def doctor(self, request):
        self.authenticate(request)
        return JSONResponse(await self.service.doctor(repair=request.method == "POST"))

    async def return_channel(self, request):
        from kirabridge.return_channel import control

        self.authenticate(request)
        data = await self.body(request) if request.method == "POST" else None
        return JSONResponse(await asyncio.to_thread(control, self.service.config(), data))

    async def connections(self, request):
        self.authenticate(request)
        return JSONResponse(self.service.connections())

    async def consent(self, request):
        self.authenticate(request)
        value = await self.body(request)
        if type(value.get("allow")) is not bool:
            raise BridgeError("invalid_request", "Eine Entscheidung fehlt")
        return JSONResponse(
            self.service.connectors.decide(request.path_params["request_id"], value["allow"])
        )
