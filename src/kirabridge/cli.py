from __future__ import annotations

import argparse
import asyncio
import errno
import json
import logging
import os
import signal
import socket
import sys
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from kirabridge import __version__
from kirabridge import paths as central_paths
from kirabridge.audit_manager import verify
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import BridgeError, State, TaskRequest, UncertainExecution


def emit(value, *, stream=None):
    print(json.dumps(value, ensure_ascii=False, indent=2), file=stream or sys.stdout, flush=True)


def _integer_between(low, high):
    def parse(value):
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError("must be an integer") from None
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return number

    return parse


def _next_after(result, limit):
    work = result.get("work")
    if not isinstance(work, list) or len(work) != limit:
        return result
    sequences = [
        item["seq"] for item in work if isinstance(item, dict) and isinstance(item.get("seq"), int)
    ]
    if work and len(sequences) == len(work):
        result["next_after"] = max(sequences)
    return result


async def _latest_team_work(pool, team_id, count):
    """Page forward to the end and keep the newest assignments in ascending order."""
    after = 0
    kept = []
    while True:
        response = await pool.call(
            "daemon",
            "team_work_list",
            {"team_id": team_id, "after": after, "limit": 100},
        )
        page = response.structuredContent or {"error": {"code": "invalid_team_response"}}
        if page.get("error"):
            return page
        batch = page.get("work")
        if not isinstance(batch, list) or not batch:
            break
        kept.extend(batch)
        if len(kept) > count:
            del kept[:-count]
        if len(batch) < 100:
            break
        sequence = batch[-1].get("seq") if isinstance(batch[-1], dict) else None
        if not isinstance(sequence, int) or sequence <= after:
            break
        after = sequence
    cursor = kept[-1]["seq"] if kept and isinstance(kept[-1], dict) else after
    return {"work": kept, "next_cursor": cursor}


async def _onboard_call(config, principal, tool, arguments):
    from kirabridge.local_runtime import peer
    from kirabridge.mcp_gateway.client import MCPClientPool

    async with MCPClientPool(call_timeout=30) as pool:
        await pool.connect(peer(config, principal))
        response = await pool.call("daemon", tool, arguments)
        return response.structuredContent or {"error": {"code": "invalid_team_response"}}


async def _run_team_onboard(args, config):
    """One command: register (server), restart in an idle window, optional role, readback."""
    out = {"identity": args.identity, "phases": []}
    if args.dry_run:
        out["phases"].append(
            {
                "phase": "dry-run",
                "plan": ["team_onboard_register", "restart-if-needed", "team_set_role", "readback"],
            }
        )
        return out
    live_paths = config.credentials_file or str(central_paths.credentials_file())
    config_path = str(args.config or central_paths.config_file())
    registered = await _onboard_call(
        config,
        args.principal,
        "team_onboard_register",
        {
            "request": {
                "identity": args.identity,
                "config_path": config_path,
                "credentials_path": live_paths,
                "approval_mode": args.approval_mode,
                "capabilities": args.capability or [],
                "message_peers": args.peer or ["local"],
            }
        },
    )
    if registered.get("error"):
        registered["phase"] = "register"
        return {"identity": args.identity, "phases": [registered], "error": registered["error"]}
    out["phases"].append(
        {
            "phase": "register",
            **{
                k: registered.get(k)
                for k in ("registered", "token", "live", "needs_restart", "backups")
            },
        }
    )
    if args.no_restart:
        out["phases"].append({"phase": "restart", "state": "skipped_by_flag"})
        return out
    if registered.get("needs_restart"):
        busy = await _onboard_call(
            config,
            args.principal,
            "team_work_list",
            {"team_id": args.team_id, "after": 0, "limit": 100},
        )
        active = [
            w
            for w in (busy.get("work") or [])
            if w.get("state")
            in {"queued", "dispatching", "created", "accepted", "running", "processing_result"}
        ]
        if active:
            out["phases"].append(
                {"phase": "restart", "state": "skipped_busy", "active": len(active)}
            )
            return out
        proc = await asyncio.create_subprocess_exec(
            "launchctl",
            "kickstart",
            "-k",
            f"gui/{os.getuid()}/com.kirabridge.bridge",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        ready = False
        for _ in range(30):
            await asyncio.sleep(1)
            probe = await _onboard_call(config, args.principal, "team_list", {})
            if not probe.get("error"):
                ready = True
                break
        out["phases"].append(
            {"phase": "restart", "state": "confirmed" if ready else "health_timeout"}
        )
        if not ready:
            return out
    if args.coordinator or args.role:
        wanted = args.role or "coordinator"
        team = await _onboard_call(config, args.principal, "team_get", {"team_id": args.team_id})
        if team.get("error"):
            out["phases"].append({"phase": "role", **team})
            return out
        for attempt in (1, 2):
            role_result = await _onboard_call(
                config,
                args.principal,
                "team_set_role",
                {
                    "request": {
                        "team_id": args.team_id,
                        "member": args.identity,
                        "role": wanted,
                        "active": True,
                        "expected_revision": team["revision"],
                        "idempotency_key": (args.key or "cli-onboard-" + uuid.uuid4().hex)
                        + f"-role-{attempt}",
                    }
                },
            )
            if role_result.get("error", {}).get("code") == "team_revision_conflict":
                if attempt == 1:
                    team = await _onboard_call(
                        config, args.principal, "team_get", {"team_id": args.team_id}
                    )
                    continue
            out["phases"].append(
                {
                    "phase": "role",
                    **{
                        k: role_result.get(k)
                        for k in ("coordinator", "revision", "error")
                        if k in role_result
                    },
                }
            )
            break
    final = await _onboard_call(config, args.principal, "team_get", {"team_id": args.team_id})
    inbox = await _onboard_call(
        config, args.principal, "team_messages", {"team_id": args.team_id, "after": 0, "limit": 50}
    )
    unacked = sum(
        1
        for m in (inbox.get("messages") or [])
        if m.get("recipient") == args.identity and not m.get("acknowledged")
    )
    out["readback"] = {
        "owner": final.get("owner"),
        "coordinator": final.get("coordinator"),
        "revision": final.get("revision"),
        "identity_in_team": args.identity in (final.get("members") or {}),
        "unbestaetigte_inbox_seite1": unacked,
        "hinweis": "Inbox-Seite 1 von 50 Eintraegen",
    }
    return out


class _BridgeSignalHandling:
    """Keep Uvicorn's graceful stop inside Bridge's async context."""

    @contextmanager
    def capture_signals(self):
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        signals = [signal.SIGINT, signal.SIGTERM]
        sigbreak = getattr(signal, "SIGBREAK", None)
        if sigbreak is not None:
            signals.append(sigbreak)
        original_handlers = {}
        try:
            for signum in signals:
                original_handlers[signum] = signal.signal(signum, self._request_shutdown)
            yield
        finally:
            for signum, handler in original_handlers.items():
                signal.signal(signum, handler)

    def _request_shutdown(self, signum, _frame):
        if self.should_exit and signum == signal.SIGINT:
            self.force_exit = True
        else:
            self.should_exit = True


def _bind_http_listener(config):
    try:
        infos = socket.getaddrinfo(
            config.host,
            config.port,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise BridgeError("bind_failed", "Unable to bind the configured HTTP listener") from exc
    listeners = []
    seen = set()
    try:
        for family, socktype, proto, _canonname, sockaddr in infos:
            key = (family, sockaddr)
            if key in seen:
                continue
            seen.add(key)
            try:
                listener = socket.socket(family, socktype, proto)
            except OSError:
                continue
            listeners.append(listener)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6 and hasattr(socket, "IPPROTO_IPV6"):
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            try:
                listener.bind(sockaddr)
            except OSError as exc:
                if exc.errno == errno.EADDRNOTAVAIL:
                    listeners.pop()
                    listener.close()
                    continue
                raise
            listener.set_inheritable(True)
        if not listeners:
            raise OSError("could not bind the configured HTTP listener")
    except OSError as exc:
        for listener in listeners:
            listener.close()
        raise BridgeError("bind_failed", "Unable to bind the configured HTTP listener") from exc
    return listeners


async def _serve_http(config, principal):
    # Bind before Bridge starts its dispatcher, so a port conflict cannot claim queued work.
    listeners = _bind_http_listener(config)
    bridge = None
    entered = False
    try:
        bridge = Bridge(config)
        import uvicorn

        from kirabridge.mcp_gateway.http import create_http_app

        server_type = type("KiraBridgeUvicornServer", (_BridgeSignalHandling, uvicorn.Server), {})
        server = server_type(
            uvicorn.Config(
                create_http_app(bridge),
                host=config.host,
                port=config.port,
                ssl_certfile=config.tls_cert,
                ssl_keyfile=config.tls_key,
                access_log=False,
                log_level="critical",
                limit_concurrency=config.max_http_requests,
                timeout_keep_alive=5,
                # SIGTERM must not wait for open long-poll/tunnel connections forever:
                # a stuck stop blocks upgrades (launchd keeps the label for a long time).
                timeout_graceful_shutdown=10,
            )
        )
        async with bridge:
            entered = True
            if sys.platform == "darwin":
                from kirabridge.appcards import search

                search.prewarm()
            await server.serve(sockets=listeners)
    finally:
        for listener in listeners:
            listener.close()
        if bridge is not None and not entered:
            try:
                await bridge.system_modules.close()
            finally:
                try:
                    await bridge.threaddesk.close()
                finally:
                    bridge.store.close()


def parse_request(path: str) -> TaskRequest:
    if path == "-":
        source = sys.stdin.read(2097153)
    else:
        with open(path, encoding="utf-8") as file:
            source = file.read(2097153)
    if len(source.encode()) > 2097152:
        raise BridgeError("payload_limit", "Request file exceeds 2 MiB")
    return TaskRequest.model_validate_json(source)


async def execute(args) -> None:
    if args.command == "appcards":
        from kirabridge.appcards.cli import execute as execute_appcards

        result = execute_appcards(args)
        emit(result)
        if result.get("failed"):
            raise SystemExit(1)
        return
    if args.command == "browser":
        from kirabridge.browser.operation import from_command_line

        result = await from_command_line(args)
        emit(result)
        if not result.get("ok"):
            raise SystemExit(1)
        return
    if args.command == "hardware":
        from kirabridge.hardware.cli import execute as execute_hardware

        result = await execute_hardware(args)
        emit(result)
        if args.action == "read" and result["status"] != "ready":
            raise SystemExit(1)
        if args.action == "write" and result["status"] not in ("confirmed", "already_set"):
            raise SystemExit(3 if result["status"] == "unknown" else 1)
        return
    if args.command == "openrouter":
        from kirabridge.agent_manager.openrouter_credentials import (
            credential_status,
            import_from_hidden_tty,
        )

        if args.action == "credential-import":
            emit({"imported": import_from_hidden_tty()})
        else:
            emit({"present": credential_status()})
        return
    if args.command == "migrate-layout":
        from kirabridge import layout_migration

        if args.apply:
            raise SystemExit(layout_migration.APPLY_REFUSED)
        emit(layout_migration.report())
        return
    if args.command == "paths":
        out = central_paths.describe()
        if args.write_manifests:
            out["manifests"] = central_paths.write_manifests(__version__)
        emit(out)
        return
    if args.command == "family":
        from kirabridge.family_windows import execute_family, failure

        try:
            emit(await execute_family(args))
        except (BridgeError, ValidationError, OSError, ValueError, TimeoutError) as exc:
            emit(failure(exc, mutating=args.action == "switch"))
            unknown = args.action == "switch" and isinstance(exc, UncertainExecution)
            raise SystemExit(3 if unknown else 2) from None
        return
    if args.command == "install":
        from kirabridge.installation import guided_install
        from kirabridge.local_runtime import default_config

        config_path = Path(args.config).expanduser().absolute() if args.config else default_config()
        release_root = (
            Path(args.release_root).expanduser().absolute() if args.release_root else None
        )
        emit(
            await guided_install(
                config_path, release_root, language=args.language, check=args.check
            )
        )
        return
    if args.command == "terminals":
        from kirabridge.terminal_hygiene import report

        emit(await report(args.config, apply=args.apply))
        return
    if args.command == "setup":
        from kirabridge.local_runtime import setup

        emit(setup(args.workspace, Path(args.config) if args.config else None))
        return
    if args.command == "completion":
        from kirabridge.completion_handoff import (
            CompletionInput,
            claim_next,
            record_completion,
        )

        workspace = args.workspace
        if not workspace:
            config = load_config(args.config)
            workspace = config.threaddesk.workspace
        if not workspace:
            raise BridgeError("completion_workspace", "ThreadDesk workspace is not configured")
        if args.action == "record":
            record = CompletionInput(
                board_id=args.board,
                order_entry_id=args.order_entry,
                task_id=args.task_id,
                status=args.status,
                summary=args.summary,
                commit=args.sha,
                pr_url=args.pr_url,
                tests=args.tests,
                session_id=args.session_id,
                working_directory=args.working_directory,
                actor=args.actor,
            )
            emit(
                record_completion(
                    workspace,
                    record,
                    claim_next=not args.no_handoff,
                    dry_run=args.dry_run,
                )
            )
        else:
            emit(
                claim_next(
                    workspace,
                    args.board,
                    order_entry_id=args.order_entry,
                    session_id=args.session_id,
                    actor=args.actor,
                    newest=args.newest,
                    dry_run=args.dry_run,
                )
            )
        return
    if args.command == "init":
        destination = Path(args.destination).expanduser().absolute()
        workspace = Path(args.workspace).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise BridgeError("config_init", "Workspace must be a directory")
        # JSON strings are valid TOML basic strings for ordinary filesystem paths.
        content = (
            "data_dir = " + json.dumps(str(destination.parent / ".kirabridge-state")) + "\n"
            "[principals.local]\n"
            'capabilities = ["bridge.health", "task.read", "task.cancel", '
            '"file.list", "file.read", "clipboard.info"]\n'
            "roots = [" + json.dumps(str(workspace)) + "]\n"
            "executables = []\nagents = []\n"
        )
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            output.write(content)
        emit({"config": str(destination), "workspace": str(workspace)})
        return
    config = load_config(args.config)
    if args.command == "workplan-loop":
        from kirabridge.local_runtime import default_config, peer
        from kirabridge.mcp_gateway.client import MCPClientPool
        from kirabridge.workplan_claude import claude_hook_settings, relay_claude_hook
        from kirabridge.workplan_grok import grok_hook_settings, relay_grok_hook
        from kirabridge.workplan_qwen import qwen_hook_settings, relay_qwen_hook

        agent, action = args.action.split("-", 1)
        if agent == "opencode" and action == "prepare":
            from kirabridge.workplan_opencode_service import prepare

            emit(prepare(config, args.tui_config))
            return
        if action == "hook":
            relay = {"claude": relay_claude_hook, "grok": relay_grok_hook, "qwen": relay_qwen_hook}[
                agent
            ]
            await relay(config, sys.stdin.buffer.read(262145))
            return
        if action == "settings":
            settings = {
                "claude": claude_hook_settings,
                "grok": grok_hook_settings,
                "qwen": qwen_hook_settings,
            }[agent]
            configured = args.config or os.environ.get("KIRABRIDGE_CONFIG")
            path = Path(configured).expanduser().absolute() if configured else default_config()
            emit(settings(args.launcher, path))
            return
        async with MCPClientPool(call_timeout=10) as pool:
            await pool.connect(peer(config, "local"))
            if action == "status":
                result = await pool.call("daemon", "bridge_health", {})
                value = (result.structuredContent or {}).get("workplan_loop") or {
                    "error": {"code": "invalid_workplan_response"},
                }
            elif action == "binding":
                arguments = {"backend_pid": args.backend_pid} if agent == "opencode" else {}
                result = await pool.call("daemon", f"workplan_{agent}_binding", arguments)
                value = result.structuredContent or {"error": {"code": "invalid_workplan_response"}}
            else:
                result = await pool.call(
                    "daemon", f"workplan_{agent}_switch", {"enabled": action == "on"}
                )
                value = result.structuredContent or {"error": {"code": "invalid_workplan_response"}}
            emit(value)
            if result.isError or value.get("error"):
                raise SystemExit(1)
        return
    if args.command == "grok-connector":
        from kirabridge.grok_connector import effective_settings, state_dir
        from kirabridge.grok_connector.runtime import (
            connector_status,
            prepare,
            serve,
            start,
            stop,
        )
        from kirabridge.local_runtime import default_config

        config_path = Path(args.config).expanduser().absolute() if args.config else default_config()
        if args.action == "setup":
            emit(
                prepare(
                    config_path,
                    access=args.access,
                    cloudflared=args.cloudflared,
                    public_origin=args.public_origin,
                )
            )
        elif args.action == "start":
            emit(await start(config_path))
        elif args.action == "serve":
            try:
                await serve(config_path)
            except asyncio.CancelledError:
                pass
        elif args.action == "stop":
            emit(stop())
        elif args.action == "status":
            emit(connector_status(config))
        else:
            from kirabridge.grok_connector.auth_store import OAuthStore

            settings = effective_settings(config)
            if not settings.enabled:
                raise BridgeError("connector_disabled", "Start the local connector first")
            store = OAuthStore(
                state_dir(config) / "oauth.sqlite3",
                issuer=settings.public_origin,
                principal=settings.principal,
                redirect_hosts=settings.redirect_hosts,
            )
            try:
                if args.action == "approve":
                    store.decide(args.request_id, not args.deny)
                    emit({"id": args.request_id, "approved": not args.deny})
                else:
                    store.revoke_client(args.client_id)
                    emit({"revoked": True})
            finally:
                store.close()
        return
    if args.command == "team":
        from kirabridge.local_runtime import peer
        from kirabridge.mcp_gateway.client import MCPClientPool

        action = args.action
        if action == "coordinator":
            action, args.role, args.revision, args.disable = "role", "coordinator", None, False
            args.member = args.member or args.principal
        if action == "onboard":
            out = await _run_team_onboard(args, config)
            emit(out)
            if any(p.get("error") for p in out.get("phases", []) if isinstance(p, dict)) or out.get(
                "error"
            ):
                raise SystemExit(2)
            return
        tool = {
            "list": "team_list",
            "show": "team_get",
            "roles": "team_role_profiles",
            "create": "team_create",
            "role": "team_set_role",
            "send": "team_message_send",
            "assign": "team_work_create",
            "work": "team_work_get" if getattr(args, "work_id", None) else "team_work_list",
            "inbox": "team_messages",
            "claim": "team_work_claim",
            "progress": "team_work_progress",
            "complete": "team_work_complete",
            "reprocess": "team_work_reprocess",
            "events": "team_events",
            "session": "team_session_get",
            "session-clear": "team_session_clear",
        }[action]
        arguments = {} if action == "list" else {"team_id": args.team_id}
        if action == "roles":
            if args.product is not None:
                arguments["product"] = args.product
        elif action == "create":
            members = {name.strip(): "worker" for name in args.members.split(",") if name.strip()}
            arguments.update(
                name=args.name or args.team_id, members=members, coordinator=args.coordinator
            )
        elif action == "role":
            arguments.update(
                member=args.member,
                role=args.role,
                active=not args.disable,
                expected_revision=args.revision,
            )
        elif action == "send":
            arguments.update(
                recipient=args.recipient, body=args.text, kind=args.kind, reply_to=args.reply_to
            )
        elif action == "assign":
            if args.assignee_session is not None:
                arguments["assignee_session"] = args.assignee_session
            if args.notify_chatgpt:
                arguments["notify_chatgpt"] = True
            arguments.update(
                assignee=args.assignee, title=args.title, body=args.text, parent_id=args.parent
            )
        elif action in {"claim", "progress", "complete", "reprocess"}:
            arguments["work_id"] = args.work_id
            if action == "progress":
                arguments.update(
                    summary=args.summary, status="blocked" if args.blocked else "progress"
                )
            elif action == "complete":
                arguments.update(result=args.text, success=not args.failed)
            elif action == "reprocess":
                arguments.update(
                    core_task_id=args.core_task, expected_result_sha256=args.result_sha256
                )
        elif action in {"session", "session-clear"}:
            if args.member:
                arguments["member"] = args.member
        elif action == "work" and args.work_id:
            arguments["work_id"] = args.work_id
        elif action == "work" and args.latest is None:
            arguments["after"] = args.after
            arguments["limit"] = args.limit
            if args.compact:
                arguments["compact"] = True
        writes = action in {
            "create",
            "role",
            "send",
            "assign",
            "claim",
            "progress",
            "complete",
            "reprocess",
            "session-clear",
        }
        if writes:
            arguments["idempotency_key"] = args.key or "cli-" + uuid.uuid4().hex
            arguments = {"request": arguments}
        async with MCPClientPool(call_timeout=20) as pool:
            await pool.connect(peer(config, args.principal))
            if action == "role" and arguments["request"]["expected_revision"] is None:
                current = await pool.call("daemon", "team_get", {"team_id": args.team_id})
                current = current.structuredContent or {}
                revision = (current.get("team") or current).get("revision")
                if current.get("error") or type(revision) is not int:
                    emit(current if current.get("error") else {"error": {"code": "team_revision"}})
                    raise SystemExit(2)
                arguments["request"]["expected_revision"] = revision
            if action == "work" and args.latest is not None and not args.work_id:
                result = await _latest_team_work(pool, args.team_id, args.latest)
            else:
                response = await pool.call("daemon", tool, arguments)
                result = response.structuredContent or {"error": {"code": "invalid_team_response"}}
                if (
                    action == "work"
                    and not args.work_id
                    and not args.compact
                    and not result.get("error")
                ):
                    _next_after(result, args.limit)
        emit(result)
        if result.get("error"):
            raise SystemExit(2)
        return
    if args.command == "watch":
        from kirabridge.completion_client import CompletionClient
        from kirabridge.local_runtime import peer

        async with CompletionClient(peer(config, args.principal)) as client:
            await client.listen(
                args.target, lambda notice: emit(notice), once=args.once, timeout=args.timeout
            )
        return
    if args.command == "readiness":
        from kirabridge.local_runtime import connection_observer, peer
        from kirabridge.mcp_gateway.client import MCPClientPool
        from kirabridge.readiness import ReadinessInput, runtime_snapshot

        requirements = ReadinessInput(
            read_paths=args.read_path,
            executables=args.executable,
            operations=args.operation,
            workflow_id=args.workflow_id,
        )
        async with MCPClientPool(
            call_timeout=10, observer=connection_observer(config, args.principal)
        ) as pool:
            await pool.connect(peer(config, args.principal))
            response = await pool.call("daemon", "bridge_readiness", requirements.model_dump())
        result = response.structuredContent or {"error": {"code": "invalid_readiness"}}
        expected = runtime_snapshot(config)
        actual = result.get("runtime", {})
        matches = bool(actual) and all(
            actual.get(key) == expected[key]
            for key in [
                "config_path",
                "config_sha256",
                "effective_config_sha256",
                "source_tree_sha256",
            ]
        )
        result["service_matches_local_config_and_source"] = matches
        if not matches:
            from kirabridge.diagnostics import rejection_report, runtime_ref

            observer = connection_observer(config, args.principal)
            observer(
                "config.observed_drift",
                {
                    "previous_runtime": actual,
                    "outcome": "loaded_service_differs_from_local_snapshot",
                },
            )
            observer.close()
            result["requested_prerequisites_ready"] = False
            result["diagnostic"] = rejection_report(
                expected,
                "workflow.preflight",
                "loaded_service_drift",
                workflow_id=args.workflow_id,
            )
            result["diagnostic"]["loaded_service_runtime"] = runtime_ref(actual)
        emit(result)
        if (
            not matches
            or result.get("requested_prerequisites_ready") is False
            or result.get("error")
        ):
            raise SystemExit(1)
        return
    if args.command == "message":
        from kirabridge.local_runtime import connection_observer, peer
        from kirabridge.mcp_gateway.client import MCPClientPool
        from kirabridge.message_manager import MessageSend

        tool = {
            "send": "message_send",
            "receive": "message_receive",
            "ack": "message_ack",
            "get": "message_get",
            "release": "message_release",
            "conversation": "conversation_get",
            "status": "message_channel_status",
        }[args.action]
        payload = {}
        if args.action == "send":
            payload["message"] = MessageSend(
                recipient=args.recipient,
                conversation_id=args.conversation,
                idempotency_key=args.key,
                body=args.text,
                kind=args.kind,
                reply_to=args.reply_to,
                task_id=args.task_id,
                # Return messages belong to the requesting client, not a new turn.
                # None also preserves a historical message's pinned dispatch decision.
                dispatch=(
                    False
                    if args.inbox_only
                    else None
                    if args.kind in {"answer", "result"}
                    else True
                ),
                request_reply=False if args.no_reply else None,
            ).model_dump()
        elif args.action in {"get", "ack", "release"}:
            payload["message_id"] = args.message_id
            if args.action == "ack":
                payload["receipt"] = args.receipt
            if args.action == "release":
                payload["token"] = args.token
        elif args.action == "receive":
            payload = {"after": args.after, "limit": args.limit, "wait_seconds": args.wait}
        elif args.action == "conversation":
            payload["conversation_id"] = args.conversation
        async with MCPClientPool(
            call_timeout=30, observer=connection_observer(config, args.principal)
        ) as pool:
            await pool.connect(peer(config, args.principal))
            result = await pool.call("daemon", tool, payload)
            emit(result.structuredContent or {"error": {"code": "invalid_channel_response"}})
            if result.isError or (result.structuredContent or {}).get("error"):
                raise SystemExit(1)
        return
    if args.command in {"approvals", "approval-server"}:
        from kirabridge.console_runtime import open_console, serve_console
        from kirabridge.local_runtime import default_config

        config_path = Path(args.config).absolute() if args.config else default_config()
        if args.command == "approvals":
            emit(open_console(config_path))
        else:
            await serve_console(config, config_path)
        return
    if args.command == "chatgpt":
        from kirabridge.chatgpt_setup import wizard
        from kirabridge.local_runtime import default_config

        emit(
            wizard(
                config,
                Path(args.config).absolute() if args.config else default_config(),
                args.action,
                language=args.language,
            )
        )
        return
    if args.command in {"status", "service", "connect"}:
        from kirabridge.local_runtime import daemon_health, default_config, install_service

        if args.command == "connect":
            from kirabridge.mcp_gateway.proxy import connect_stdio

            task_policy = None
            if args.agent_task_policy:
                from kirabridge.mcp_gateway.agent_policy import AgentTaskPolicy

                task_policy = AgentTaskPolicy.load(args.agent_task_policy, args.principal)
                config.data_dir = str(
                    Path(args.agent_task_policy).resolve().parent / "connect-state"
                )
            await connect_stdio(config, args.principal, task_policy=task_policy)
        elif args.command == "service":
            if args.action == "install":
                emit(
                    install_service(
                        Path(args.config).absolute() if args.config else default_config()
                    )
                )
            else:
                emit(await daemon_health(config, args.principal))
        else:
            report = await daemon_health(config, args.principal)
            from kirabridge.local_runtime import peer
            from kirabridge.mcp_gateway.client import MCPClientPool

            try:
                async with MCPClientPool(call_timeout=10) as pool:
                    await pool.connect(peer(config, args.principal))
                    response = await pool.call("daemon", "agent_inventory", {})
                inventory = response.structuredContent or {}
                report["cli_inventory"] = (
                    {"status": "unavailable", "error": inventory["error"]}
                    if inventory.get("error")
                    else inventory.get("cli_inventory", [])
                )
            except BridgeError as exc:
                report["cli_inventory"] = {"status": "unavailable", "error": exc.code}
            except Exception as exc:
                report["cli_inventory"] = {
                    "status": "unavailable",
                    "error": type(exc).__name__,
                }
            emit(report)
        return
    if args.command == "serve" and args.transport == "http":
        from kirabridge.local_runtime import load_service_credentials

        load_service_credentials(config)
        config.validate_network()
        await _serve_http(config, args.principal)
        return
    bridge = Bridge(config)
    try:
        if args.command == "serve":
            from kirabridge.mcp_gateway.server import create_server

            async with bridge:
                await create_server(bridge, principal=args.principal).run_stdio_async()
            return
        if args.command == "grant":
            request = parse_request(args.request)
            bridge.validate(request)
            # Bind the reviewed request to a one-use token. Never expose this authority over MCP.
            token = bridge.security.grant(args.principal, request, args.ttl)
            print(token)
        elif args.command in {"run", "retry"}:
            request = parse_request(args.request)
            bridge.validate(request)
            await run_request(
                bridge,
                args.principal,
                request,
                args.wait,
                args.approve,
                args.original if args.command == "retry" else None,
            )
        elif args.command in {"ls", "read", "write", "exec", "ask", "clipboard"}:
            policy = config.principals.get(args.principal)
            if not policy or not policy.roots:
                raise BridgeError("workspace_missing", "Configure an allowed workspace first")
            root = policy.roots[0]
            if args.command in {"ls", "read", "write"}:
                path = str(Path(args.path or root).expanduser().absolute())
                operation = {"ls": "file.list", "read": "file.read", "write": "file.write"}[
                    args.command
                ]
                arguments = {"path": path}
                if args.command == "write":
                    arguments.update(text=args.text, overwrite=args.overwrite)
            elif args.command == "exec":
                argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
                operation, arguments = (
                    "terminal.execute",
                    {"argv": argv, "cwd": args.cwd or root, "timeout": args.timeout},
                )
            elif args.command == "ask":
                operation, arguments = (
                    "agent.execute",
                    {
                        "agent": args.agent,
                        "prompt": args.prompt,
                        "cwd": args.cwd or root,
                        "timeout": args.timeout,
                    },
                )
            else:
                operation = "clipboard." + args.action
                arguments = {"text": args.text} if args.action == "write" else {}
            identifier = "local-" + uuid.uuid4().hex
            request = TaskRequest(
                task_id=identifier,
                idempotency_key=identifier,
                operation=operation,
                arguments=arguments,
            )
            await run_request(bridge, args.principal, request, 3700, True)
        elif args.command == "pending":
            rows = bridge.store.db.execute(
                "SELECT id FROM tasks WHERE state='created' ORDER BY created LIMIT 100"
            )
            emit(
                {
                    "requests": [bridge.store.get(row[0]) for row in rows],
                    "approve_command": "kirabridge approve TASK_ID",
                }
            )
        elif args.command == "approve":
            approved = bridge.tasks.approve(args.task_id)
            emit(approved)
        elif args.command == "deny":
            task = bridge.store.get(args.task_id)
            if task["state"] not in {State.CREATED, State.QUEUED}:
                raise BridgeError("state_conflict", "Only pending or queued requests can be denied")
            bridge.store.transition(
                args.task_id,
                State.CANCELLED,
                {"source": "local_operator_rejection"},
                expected_states={State.CREATED, State.QUEUED},
            )
            emit(bridge.store.get(args.task_id))
        elif args.command == "enqueue":
            request = parse_request(args.request)
            emit(bridge.submit(args.principal, request, os.environ.get("KIRABRIDGE_APPROVAL", "")))
        elif args.command == "task":
            emit(bridge.task(args.principal, args.task_id))
        elif args.command == "tasks":
            emit(bridge.list_tasks(args.principal, args.after, args.limit, args.state))
        elif args.command == "overview":
            from kirabridge import live_overview, project_inventory

            limits = bridge.config.live_overview
            if args.mode == "show":
                projects = project_inventory.load_projects(bridge.config)[: limits.max_projects]
                snapshot = await project_inventory.collect(
                    projects, stale_seconds=limits.stale_seconds
                )
                emit(
                    {
                        "enabled": limits.enabled,
                        "title": limits.title,
                        "document": live_overview.render(
                            snapshot, limits={"max_projects": limits.max_projects}
                        ),
                        "projects": snapshot["projects"],
                        "unassigned_agents": snapshot["unassigned"],
                    }
                )
            else:
                emit(await live_overview.refresh(bridge, args.principal, force=args.force))
        elif args.command == "audit":
            if args.export:
                from kirabridge.diagnostics import export_audit

                emit(export_audit(bridge.store, Path(args.export), args.after, args.limit))
            else:
                emit(verify(bridge.store))
        elif args.command == "diagnose":
            from kirabridge.diagnostics import task_report

            emit(task_report(bridge, args.principal, args.task_id))
        elif args.command == "reconcile":
            # A local operator attests an inspected external result. Does not execute or retry.
            emit(bridge.tasks.reconcile(args.task_id, State(args.state), args.evidence))
        elif args.command == "doctor":
            from kirabridge.discovery import inventory as live_agent_inventory
            from kirabridge.platform_adapters import current_platform

            observed_agents = await live_agent_inventory(bridge, args.principal)
            agent_result = {"agents": observed_agents["agents"]}
            audit_result = verify(bridge.store)
            from kirabridge.local_runtime import default_config

            config_path = Path(args.config).expanduser() if args.config else default_config()
            launcher_path = Path.home() / ".local/bin/kirabridge"
            launcher_exists = launcher_path.is_file()
            repair_action = None
            if args.repair_launcher is not None:
                from kirabridge.doctor_repair import repair_launcher_permissions

                repair_action = repair_launcher_permissions(
                    args.repair_launcher, approve=args.approve_repair
                )
                if repair_action.get("status") == "repaired" and args.repair_receipt is not None:
                    from kirabridge.doctor_repair import save_repair_receipt

                    repair_action["receipt"] = save_repair_receipt(
                        args.repair_receipt, repair_action
                    )
            elif args.rollback_launcher is not None:
                from kirabridge.doctor_repair import rollback_launcher_permissions

                if args.repair_receipt is not None:
                    from kirabridge.doctor_repair import rollback_from_receipt

                    repair_action = rollback_from_receipt(
                        args.rollback_launcher, args.repair_receipt, approve=args.approve_repair
                    )
                else:
                    repair_action = rollback_launcher_permissions(
                        args.rollback_launcher,
                        expected_mode=args.expected_mode,
                        original_mode=args.previous_mode,
                        approve=args.approve_repair,
                    )
            host = current_platform()
            report = {
                "python": sys.version.split()[0],
                "platform": host.name,
                "database": "ok",
                "schema": 2,
                "audit": audit_result,
                "agents": agent_result,
                "cli_inventory": observed_agents["cli_inventory"],
                "chatgpt_integration": "unverified",
                "checks": {
                    "database": {"status": "OK", "detail": "Database opened"},
                    "audit": {"status": "OK" if audit_result.get("valid") else "ERROR"},
                    "config": {
                        "status": "OK" if config_path.is_file() else "WARN",
                        "detail": "Configuration path exists"
                        if config_path.is_file()
                        else "Configuration path missing",
                    },
                    "launcher": {
                        "status": "OK"
                        if launcher_exists and os.access(launcher_path, os.X_OK)
                        else "WARN",
                        "detail": "Launcher executable"
                        if launcher_exists and os.access(launcher_path, os.X_OK)
                        else "Launcher absent or not executable",
                    },
                    "runtime_version": {
                        "status": "UNKNOWN",
                        "detail": "Installed service version not attested by this local doctor",
                    },
                    "dispatcher": {"status": "UNKNOWN", "detail": "No live daemon probe performed"},
                    "agents": {
                        "status": "UNKNOWN",
                        "detail": "Inventory is not a live connection test",
                    },
                    "chatgpt_integration": {"status": "UNKNOWN", "detail": "Not verified"},
                },
                "repair": repair_action if repair_action is not None else "not_performed",
                "repair_plan": {
                    "mode": "preview_only",
                    "changes_applied": False,
                    "steps": [
                        "Review failing checks and identify the exact affected component",
                        "Create and verify an owner-only backup before any change",
                        "Require explicit approval for the exact repair action",
                        "Verify the result and preserve rollback information",
                    ],
                    "message": "No automatic repairs are implemented; --repair is a safe preview",
                }
                if args.repair
                else None,
            }
            if host.name == "linux":
                report["server"] = host.server_facts()
            human = sys.stdout.isatty() and not getattr(args, "json", False)
            if human or getattr(args, "live", False):
                from kirabridge import doctor_view

                report["live"] = await doctor_view.live_checks(
                    config,
                    args.principal,
                    config_path=config_path,
                    audit=audit_result,
                    agents=agent_result,
                )
            if human:
                from kirabridge import doctor_view, terminal_design
                from kirabridge.install_ui import SetupUI

                doctor_view.render(
                    report["live"], SetupUI("de", sys.stdout, design=terminal_design)
                )
            else:
                emit(report)
    finally:
        # __aexit__ also closes; sqlite close is idempotent.
        bridge.store.close()


async def run_request(bridge, principal, request, wait, approve, original=None):
    bridge.validate(request)
    approval = (
        bridge.security.grant(principal, request)
        if approve
        else os.environ.get("KIRABRIDGE_APPROVAL", "")
    )
    if original:
        bridge.tasks.retry(principal, original, request, approval)
    else:
        bridge.submit(principal, request, approval)
    owns_dispatcher = False
    try:
        await bridge.tasks.start()
        owns_dispatcher = True
    except BridgeError as exc:
        if exc.code != "already_running":
            raise
    try:
        final = await bridge.tasks.wait(principal, request.task_id, wait)
        if final["state"] in {State.FAILED, State.UNKNOWN, State.BLOCKED}:
            final = bridge.task(principal, request.task_id)
        emit(final)
    finally:
        if owns_dispatcher:
            await bridge.tasks.stop()
        await bridge.system_modules.close()
    if final["state"] != State.COMPLETED:
        raise SystemExit(3 if final["state"] == State.UNKNOWN else 2)


def main() -> None:
    parser = argparse.ArgumentParser(description="KiraBridge private desktop bridge")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--config", help="TOML policy file (or KIRABRIDGE_CONFIG)")
    parser.add_argument("--principal", default="local", help="Local CLI/stdio policy identity")
    parser.add_argument("--doctor", action="store_true", help="Run the existing doctor diagnostics")
    parser.add_argument(
        "--repair", action="store_true", help="Show a safe repair plan (no changes)"
    )
    parser.add_argument(
        "--repair-launcher", type=Path, help="Explicit launcher path for controlled repair"
    )
    parser.add_argument(
        "--approve-repair", action="store_true", help="Approve exact launcher permission repair"
    )
    parser.add_argument("--repair-receipt", type=Path, help="Owner-only repair receipt path")
    parser.add_argument(
        "--rollback-launcher", type=Path, help="Explicit launcher path for controlled rollback"
    )
    parser.add_argument(
        "--previous-mode", type=lambda x: int(x, 8), help="Recorded original mode, octal"
    )
    parser.add_argument(
        "--expected-mode", type=lambda x: int(x, 8), help="Mode expected after repair, octal"
    )
    # Not required: --doctor/--repair are a flag-based entry point without a subcommand;
    # the fallback below defaults a missing command to "status".
    sub = parser.add_subparsers(dest="command")
    from kirabridge.hardware.cli import configure_parser as configure_hardware_parser

    configure_hardware_parser(sub.add_parser("hardware", help="Use local hardware adapters"))
    paths_cmd = sub.add_parser(
        "paths", help="Show resolved directories (read-only; manifests only with the flag)"
    )
    paths_cmd.add_argument(
        "--write-manifests",
        action="store_true",
        help="Create <FAMILY>/KiraBridge with tool.json and family.json (layout stays inactive)",
    )
    migrate = sub.add_parser(
        "migrate-layout", help="Report legacy -> v1 directory layout (dry-run only, no writes)"
    )
    migrate.add_argument("--dry-run", action="store_true", help="Default; changes nothing")
    migrate.add_argument("--apply", action="store_true", help="Not released")
    family = sub.add_parser("family", help="Fixed native five-product window adapter; no Store")
    family_actions = family.add_subparsers(dest="action", required=True)
    family_registration = family_actions.add_parser(
        "registration", help="Print disabled registration; no writes"
    )
    family_registration.add_argument(
        "--app",
        action="append",
        metavar="PRODUCT=PATH",
        help="Select one exact installed bundle when a product has multiple copies",
    )
    family_path = family_actions.add_parser("path-check", help="Read-only native path scope check")
    family_path.add_argument("target")
    for action in ("switch", "inspect"):
        command = family_actions.add_parser(action)
        command.add_argument("target")
        command.add_argument("--source-pid", required=True)
        command.add_argument("--source-start")
    install = sub.add_parser("install", help="Guided local installation; --check changes nothing")
    install.add_argument("--check", action="store_true", help="Read-only prerequisite check")
    install.add_argument("--language", choices=["de", "en"], default="de")
    install.add_argument("--release-root", help="Optional existing release directory")
    setup = sub.add_parser("setup", help="Create private local policy, credentials and CLI command")
    setup.add_argument("--workspace", default=str(Path.home() / "workspace/KiraBridge"))
    sub.add_parser("status", help="Query the running local daemon")
    workplan = sub.add_parser("workplan-loop", help="Control the assigned visible Workplan")
    workplan_actions = workplan.add_subparsers(dest="action", required=True)
    workplan_actions.add_parser(
        "opencode-on", help="Watch the assigned OpenCode native event channel"
    )
    workplan_actions.add_parser("opencode-off", help="Stop observing the assigned OpenCode channel")
    workplan_actions.add_parser("opencode-status", help="Read registered Workplan availability")
    opencode_binding = workplan_actions.add_parser(
        "opencode-binding", help="Read native generation digests"
    )
    opencode_binding.add_argument("--backend-pid", type=int, required=True)
    opencode_prepare = workplan_actions.add_parser(
        "opencode-prepare", help="Create the assigned TUI plugin config and private scope file"
    )
    opencode_prepare.add_argument("--tui-config", type=Path, required=True)
    for agent in ("qwen", "claude", "grok"):
        workplan_actions.add_parser(f"{agent}-on", help=f"Enable the configured {agent} scope")
        workplan_actions.add_parser(
            f"{agent}-off", help=f"Disable {agent} and discard pending evidence"
        )
        workplan_actions.add_parser(
            f"{agent}-status", help="Read Workplan capability and runtime state"
        )
        workplan_actions.add_parser(
            f"{agent}-binding", help=f"Read the assigned native {agent} identity"
        )
        settings = workplan_actions.add_parser(
            f"{agent}-settings", help=f"Print a scoped {agent} hook fragment"
        )
        settings.add_argument("--launcher", required=True, type=Path)
        workplan_actions.add_parser(
            f"{agent}-hook", help=f"Relay one native {agent} hook from stdin"
        )
    appcards = sub.add_parser("appcards", help="Import and list App Atlas cards")
    appcards_actions = appcards.add_subparsers(dest="action", required=True)
    appcards_actions.add_parser(
        "import", help="Store .kbcard packages locally; grants no permissions"
    ).add_argument("packages", nargs="+")
    appcards_actions.add_parser(
        "github", help="Verify and activate the official App Atlas distribution"
    ).add_argument("--commit", help="Require this exact 40-character Atlas main SHA")
    appcards_actions.add_parser("list", help="Stored cards with computed status")
    appcards_actions.add_parser(
        "source", help="Take new card versions from a folder automatically; grants no permissions"
    ).add_argument("packages", nargs="*", metavar="folder")
    browser = sub.add_parser("browser", help="KiraBridge browser: run one card")
    browser.add_argument("card", nargs="?", default="karten", help="e.g. entwurf.liste")
    browser.add_argument(
        "--in", dest="browser", choices=("chrome", "eigen"), default="", help="which browser"
    )
    browser.add_argument("params", nargs="?", default="{}", help="JSON object, or @file, or -")
    openrouter = sub.add_parser("openrouter", help="Manage local OpenRouter credentials")
    openrouter_actions = openrouter.add_subparsers(dest="action", required=True)
    openrouter_actions.add_parser(
        "credential-import", help="Import a key using hidden macOS Keychain TTY input"
    )
    openrouter_actions.add_parser(
        "credential-status", help="Report only whether a local OpenRouter credential exists"
    )
    connector = sub.add_parser("grok-connector", help="Connect Grok Chat / Eve through OAuth MCP")
    connector_actions = connector.add_subparsers(dest="action", required=True)
    preparation = connector_actions.add_parser("setup")
    preparation.add_argument("--access", choices=["team", "same-as-chatgpt"], default="team")
    preparation.add_argument("--cloudflared", help="Existing official cloudflared binary")
    preparation.add_argument(
        "--public-origin", help="Existing stable HTTPS origin; no quick tunnel"
    )
    for action in ("start", "serve", "status", "stop"):
        connector_actions.add_parser(action)
    approval = connector_actions.add_parser("approve")
    approval.add_argument("request_id")
    approval.add_argument("--deny", action="store_true")
    connector_actions.add_parser("revoke").add_argument("client_id")
    team = sub.add_parser("team", help="Shared roles, addressed messages and delegated work")
    from kirabridge.roles import TEAM_ROLE_IDS, TEAM_WRITERS

    actions = team.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    role_profiles = actions.add_parser("roles", help="Read role profiles and your bindings")
    role_profiles.add_argument("team_id", nargs="?")
    role_profiles.add_argument("--product")
    for action in ("show", "events"):
        actions.add_parser(action).add_argument("team_id")
    actions.add_parser(
        "inbox", help="Your one inbox; give a team id for the team log"
    ).add_argument("team_id", nargs="?")
    for action in ("session", "session-clear"):
        command = actions.add_parser(action)
        command.add_argument("team_id")
        command.add_argument(
            "member",
            nargs="?",
            help="Member name; omit for the authenticated identity or use * to list all",
        )
    work = actions.add_parser("work")
    work.add_argument("team_id")
    view = work.add_mutually_exclusive_group()
    view.add_argument("--work-id")
    view.add_argument(
        "--compact", action="store_true", help="Active first, with latest worker status"
    )
    work.add_argument("--after", type=_integer_between(0, 2**63 - 1), default=0)
    work.add_argument("--limit", type=_integer_between(1, 100), default=50)
    view.add_argument("--latest", type=_integer_between(1, 100))
    create = actions.add_parser("create")
    create.add_argument("team_id")
    create.add_argument("--name")
    create.add_argument(
        "--members", required=True, help="Comma-separated operator-enabled identities"
    )
    create.add_argument(
        "--coordinator", help="Select a member or let the first eligible session take the role"
    )
    role = actions.add_parser("role")
    role.add_argument("team_id")
    role.add_argument("member")
    role.add_argument("role", choices=TEAM_ROLE_IDS)
    role.add_argument(
        "--revision",
        type=int,
        default=None,
        help="Expected team revision (default: the current one, read right before the change)",
    )
    role.add_argument("--disable", action="store_true")
    coordinator = actions.add_parser(
        "coordinator", help="Make a member the coordinator (reads the current revision itself)"
    )
    coordinator.add_argument("team_id")
    coordinator.add_argument("member", nargs="?", help="default: the calling identity")
    onboard = actions.add_parser("onboard")
    onboard.add_argument("team_id")
    onboard.add_argument("identity")
    onboard.add_argument("--coordinator", action="store_true")
    onboard.add_argument("--role", choices=[role for role in TEAM_ROLE_IDS if role in TEAM_WRITERS])
    onboard.add_argument("--approval-mode", choices=["automatic", "ask"], default="automatic")
    onboard.add_argument("--capability", action="append")
    onboard.add_argument("--peer", action="append")
    onboard.add_argument("--no-restart", action="store_true")
    onboard.add_argument("--dry-run", action="store_true")
    onboard.add_argument("--key")
    send = actions.add_parser("send")
    send.add_argument("team_id")
    send.add_argument("recipient")
    send.add_argument("text")
    send.add_argument(
        "--kind", choices=["question", "answer", "work", "result", "note"], default="question"
    )
    send.add_argument("--reply-to")
    assign = actions.add_parser("assign")
    assign.add_argument("team_id")
    assign.add_argument("assignee")
    assign.add_argument("text")
    assign.add_argument("--title", default="Teamauftrag")
    assign.add_argument("--parent")
    assign.add_argument("--assignee-session", help="Exact active Bridge session for manual work")
    assign.add_argument(
        "--notify-chatgpt", action="store_true", help="Require the exact chat binding before claim"
    )
    for action in ("claim", "progress", "complete"):
        command = actions.add_parser(action)
        command.add_argument("team_id")
        command.add_argument("work_id")
        if action == "progress":
            command.add_argument("summary", help="One line of up to 240 characters")
            command.add_argument(
                "--blocked", action="store_true", help="Report a temporary blocker"
            )
        if action == "complete":
            command.add_argument("text")
            command.add_argument("--failed", action="store_true")
    reprocess = actions.add_parser("reprocess")
    reprocess.add_argument("team_id")
    reprocess.add_argument("work_id")
    reprocess.add_argument("--core-task", required=True)
    reprocess.add_argument("--result-sha256", required=True)
    for command in (
        reprocess,
        create,
        role,
        coordinator,
        send,
        assign,
        actions.choices["claim"],
        actions.choices["progress"],
        actions.choices["complete"],
        actions.choices["session-clear"],
    ):
        command.add_argument(
            "--key", help="Reuse this key for exactly the same operation; never blindly repeat work"
        )
    readiness = sub.add_parser(
        "readiness", help="Check requested prerequisites on the loaded daemon"
    )
    readiness.add_argument("--read-path", action="append", default=[])
    readiness.add_argument("--executable", action="append", default=[])
    readiness.add_argument("--operation", action="append", default=[])
    readiness.add_argument("--workflow-id")
    connect = sub.add_parser("connect", help="Forward MCP stdio to the authenticated local daemon")
    connect.add_argument("--agent-task-policy", help="Owner-only task restriction file")
    message = sub.add_parser(
        "message",
        help="Deprecated: there is only the team channel (team send / team inbox / team ack)",
    )
    message_actions = message.add_subparsers(dest="action", required=True)
    send = message_actions.add_parser("send")
    send.add_argument("recipient")
    send.add_argument("text")
    send.add_argument("--conversation", required=True)
    send.add_argument("--key", required=True, help="Stable idempotency key for this exact message")
    send.add_argument(
        "--kind", choices=["question", "answer", "work", "result", "note"], default="question"
    )
    send.add_argument("--reply-to")
    send.add_argument("--task-id")
    send.add_argument(
        "--inbox-only",
        action="store_true",
        help="Legacy dispatch=false hint. No mailbox or later delivery",
    )
    send.add_argument("--no-reply", action="store_true")
    receive = message_actions.add_parser(
        "receive",
        help="Deprecated. No redelivery. Use message get ID or message conversation ID for history",
    )
    receive.add_argument("--after", type=int, default=0)
    receive.add_argument("--limit", type=int, default=20)
    receive.add_argument("--wait", type=float, default=0)
    get = message_actions.add_parser("get", help="Read one authorized record by ID without ACK")
    get.add_argument("message_id")
    release = message_actions.add_parser("release")
    release.add_argument("message_id")
    release.add_argument("--token", required=True, choices=["go-go-go"])
    ack = message_actions.add_parser("ack")
    ack.add_argument("message_id")
    ack.add_argument("--receipt", required=True)
    conversation = message_actions.add_parser("conversation")
    conversation.add_argument("conversation")
    message_actions.add_parser("status")
    sub.add_parser("approvals", help="Open the private local approval page in your browser")
    sub.add_parser("approval-server", help="Run the loopback-only local approval interface")
    chatgpt = sub.add_parser("chatgpt", help="Local account linking for a private ChatGPT tunnel")
    chatgpt.add_argument("action", choices=["setup", "status"])
    chatgpt.add_argument("--language", choices=["de", "en"], default="de")
    service = sub.add_parser("service")
    service.add_argument("action", choices=["install", "status"])
    sub.add_parser("pending", help="Review requests awaiting local approval")
    approve = sub.add_parser("approve", help="Approve exactly one previously reviewed pending task")
    approve.add_argument("task_id")
    deny = sub.add_parser("deny", help="Reject one pending or queued request without executing it")
    deny.add_argument("task_id")
    for name in ("ls", "read", "write"):
        command = sub.add_parser(name)
        command.add_argument("path", nargs="?" if name == "ls" else None)
        if name == "write":
            command.add_argument("text")
            command.add_argument("--overwrite", action="store_true")
    command = sub.add_parser("exec", help="Locally approve and execute an exact argv list")
    command.add_argument("--cwd")
    command.add_argument("--timeout", type=float, default=60)
    command.add_argument("argv", nargs=argparse.REMAINDER)
    command = sub.add_parser("ask", help="Run a configured agent turn")
    command.add_argument("agent")
    command.add_argument("prompt")
    command.add_argument("--cwd")
    command.add_argument("--timeout", type=float, default=120)
    command = sub.add_parser("clipboard")
    command.add_argument("action", choices=["info", "read", "write"])
    command.add_argument("text", nargs="?")
    serve = sub.add_parser("serve")
    serve.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    init = sub.add_parser("init")
    init.add_argument(
        "destination", help="New private TOML file; existing files are never replaced"
    )
    init.add_argument("--workspace", required=True, help="Existing allowed workspace directory")
    for name in ("grant", "run", "enqueue", "retry"):
        command = sub.add_parser(name)
        command.add_argument("request", help="Exact version-1 request JSON file, or - for stdin")
        if name == "grant":
            command.add_argument("--ttl", type=int, default=300)
        elif name in {"run", "retry"}:
            if name == "retry":
                command.add_argument(
                    "--original", required=True, help="Proven not-started failed task"
                )
            command.add_argument(
                "--approve", action="store_true", help="Explicitly approve this exact request"
            )
            command.add_argument("--wait", type=float, default=3700)
    completion = sub.add_parser(
        "completion",
        help="Record a task result in ThreadDesk and take the next released task",
    )
    completion_actions = completion.add_subparsers(dest="action", required=True)
    for action in ("record", "next"):
        command = completion_actions.add_parser(action)
        command.add_argument("--workspace", help="ThreadDesk workspace; defaults to config")
        command.add_argument("--board", required=True, help="Exact ThreadDesk board id")
        command.add_argument(
            "--order-entry",
            required=action == "record",
            help="Completed task entry id",
        )
        command.add_argument("--session-id", help="Existing task/session id to preserve")
        command.add_argument("--actor", default="KiraBridge completion hook")
        command.add_argument("--dry-run", action="store_true", help="Read and select only")
        if action == "record":
            command.add_argument("--task-id", required=True)
            command.add_argument(
                "--status", choices=["completed", "failed", "cancelled"], required=True
            )
            command.add_argument("--summary", required=True)
            command.add_argument("--sha", help="Exact commit SHA")
            command.add_argument("--pr-url", help="Pull request or review URL")
            command.add_argument("--tests", help="Targeted test evidence")
            command.add_argument("--working-directory")
            command.add_argument(
                "--no-handoff", action="store_true", help="Record only; take nothing"
            )
        else:
            command.add_argument(
                "--newest",
                action="store_true",
                help="Explicitly allow the newest task without an order entry",
            )
    watch = sub.add_parser("watch", help="Receive/print own completions automatically, then ack")
    watch.add_argument("--target", default="default", help="Stable requesting assistant/session ID")
    watch.add_argument("--once", action="store_true")
    watch.add_argument("--timeout", type=float, help="Optional total listener deadline in seconds")
    task = sub.add_parser("task")
    task.add_argument("task_id")
    tasks = sub.add_parser("tasks")
    tasks.add_argument("--after", type=int, default=0)
    tasks.add_argument("--limit", type=int, default=100)
    tasks.add_argument("--state", choices=[state.value for state in State])
    overview = sub.add_parser(
        "overview", help="Live-Projektübersicht sammeln, prüfen und publizieren"
    )
    overview.add_argument("mode", choices=["show", "refresh"], default="show", nargs="?")
    overview.add_argument("--force", action="store_true", help="Rewrite even when nothing changed")
    audit = sub.add_parser("audit")
    audit.add_argument("--export", help="New private bounded segment of the existing audit chain")
    audit.add_argument("--after", type=int, default=0)
    audit.add_argument("--limit", type=int, default=500)
    diagnose = sub.add_parser("diagnose", help="Compact own task diagnostic without raw arguments")
    diagnose.add_argument("task_id")
    doctor = sub.add_parser(
        "doctor",
        help="Check KiraBridge; a readable live view in a terminal, JSON otherwise",
    )
    doctor.add_argument(
        "--live",
        action="store_true",
        help="Include read-only live checks (daemon, services, ThreadDesk, relay) in the JSON",
    )
    doctor.add_argument("--json", action="store_true", help="Always print JSON, also in a terminal")
    terminals = sub.add_parser(
        "terminals",
        help="Find orphaned agents on closed Terminal tabs and stale bindings (dry run by default)",
    )
    terminals.add_argument(
        "--apply",
        action="store_true",
        help="SIGTERM orphaned agents and remove stale bindings (backups are written first)",
    )
    reconcile = sub.add_parser("reconcile")
    reconcile.add_argument("task_id")
    reconcile.add_argument("--state", choices=["completed", "failed", "cancelled"], required=True)
    reconcile.add_argument(
        "--evidence", required=True, help="Reviewed result reference; no credentials"
    )
    args = parser.parse_args()
    if args.repair and not (args.doctor or args.command == "doctor"):
        parser.error("--repair requires --doctor or the doctor subcommand")
    if args.repair_launcher is not None and not args.repair:
        parser.error("--repair-launcher requires --repair")
    if args.repair_receipt is not None and not args.repair:
        parser.error("--repair-receipt requires --repair")
    if args.rollback_launcher is not None:
        if not args.repair or args.repair_launcher is not None:
            parser.error("--rollback-launcher requires --repair without --repair-launcher")
        if args.repair_receipt is None and (
            args.previous_mode is None or args.expected_mode is None
        ):
            parser.error("--rollback-launcher requires --repair-receipt or both mode arguments")
        if args.repair_receipt is not None and (
            args.previous_mode is not None or args.expected_mode is not None
        ):
            parser.error("receipt-based rollback cannot be combined with mode arguments")
    if (
        args.previous_mode is not None or args.expected_mode is not None
    ) and args.rollback_launcher is None:
        parser.error("mode arguments require --rollback-launcher")
    if args.approve_repair and (
        not args.repair or (args.repair_launcher is None and args.rollback_launcher is None)
    ):
        parser.error("--approve-repair requires --repair and an exact launcher target")
    if args.doctor:
        if args.command is not None:
            parser.error("--doctor cannot be combined with a subcommand")
        args.command = "doctor"
    elif args.command is None:
        args.command = "status"
    logging.basicConfig(level=logging.CRITICAL, stream=sys.stderr)
    try:
        asyncio.run(execute(args))
    except (BridgeError, ValidationError, OSError, ValueError, TimeoutError) as exc:
        code = exc.code if isinstance(exc, BridgeError) else "invalid_request"
        output = {"error": {"code": code}}
        if hasattr(exc, "diagnostic"):
            output["diagnostic"] = exc.diagnostic
        emit(
            output,
            stream=sys.stderr
            if (
                args.command in {"serve", "connect"}
                or args.command == "workplan-loop"
                and args.action in {"qwen-hook", "claude-hook", "grok-hook"}
            )
            else sys.stdout,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
