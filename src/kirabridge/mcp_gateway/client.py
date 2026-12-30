from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx
from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.mcp_gateway.proxy_contract import is_order
from kirabridge.mcp_gateway.schema_validation import SchemaValidatorCache

# The SDK raises these (with an empty message) when the peer end of a stdio pipe is gone.
TRANSPORT_CLOSED = (ClosedResourceError, BrokenResourceError, EndOfStream)


def connection_closed_error():
    return McpError(
        types.ErrorData(code=types.CONNECTION_CLOSED, message="MCP peer connection closed")
    )


async def local_order_timeout(request: httpx.Request):
    # The SDK writes each POST on its own task, outside the caller context.
    # Change only this buffered JSON-RPC request, never the shared client.
    if request.method != "POST":
        return
    body = request.content
    if b"appcard_batch" not in body and b"finder_reads" not in body:
        return
    message = json.loads(body)
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return
    params = message.get("params")
    if isinstance(params, dict) and is_order(params.get("name"), params.get("arguments")):
        request.extensions["timeout"] = {**request.extensions["timeout"], "read": None}


class ObservedClientSession(ClientSession):
    def __init__(self, *args, notice, **kwargs):
        self.notice = notice
        self.output_validators = SchemaValidatorCache()
        super().__init__(*args, **kwargs)

    async def _validate_tool_result(self, name, result):
        """SDK 1.x validation with bounded content-bound schema compilation reuse."""
        from jsonschema import SchemaError, ValidationError
        from referencing.exceptions import Unresolvable

        if name not in self._tool_output_schemas:
            await self.list_tools()
        schema = self._tool_output_schemas.get(name)
        if schema is None:
            return
        if result.structuredContent is None:
            raise RuntimeError(
                f"Tool {name} has an output schema but did not return structured content"
            )
        try:
            self.output_validators.validate(result.structuredContent, schema)
        except ValidationError as error:
            raise RuntimeError(
                f"Invalid structured content returned by tool {name}: {error}"
            ) from error
        except (SchemaError, Unresolvable) as error:
            raise RuntimeError(f"Invalid schema for tool {name}: {error}") from error

    async def send_request(self, request, *args, **kwargs):
        initializing = isinstance(request.root, types.InitializeRequest)
        if initializing:
            self.notice("initialize.started")
        result = await super().send_request(request, *args, **kwargs)
        if initializing:
            self.notice("initialize.response")
        return result

    async def send_notification(self, notification, *args, **kwargs):
        result = await super().send_notification(notification, *args, **kwargs)
        if isinstance(notification.root, types.InitializedNotification):
            self.notice("initialized.sent", notification_receipt="unknown; queued to SDK stream")
        return result


@dataclass(frozen=True)
class Peer:
    """Trusted, explicitly configured endpoints. stdio programs are local execution authority."""

    id: str
    url: str | None = None
    command: str | None = None
    args: tuple[str, ...] = ()
    token: str | None = field(default=None, repr=False)
    ca_file: str | None = None
    env: dict[str, str] | None = field(default=None, repr=False)
    cwd: str | None = None
    certificate_sha256: str | None = None
    # "session-id:key" of the CLI session this client runs in (see session_identity).
    session: str | None = field(default=None, repr=False)


class MCPClientPool:
    """One dedicated owner coroutine per connection, preserving anyio cancel-scope ownership."""

    interface_version = "1"

    def __init__(
        self,
        max_connections: int = 8,
        call_timeout: float = 30,
        observer=None,
        *,
        local_order_proxy: bool = False,
        max_catalog_bytes: int = 8 * 1024 * 1024,
    ):
        if type(max_catalog_bytes) is not int or max_catalog_bytes < 2:
            raise ValueError("Catalog byte budget must be an integer of at least 2")
        self.max_connections, self.call_timeout = max_connections, call_timeout
        self.local_order_proxy = local_order_proxy
        self.max_catalog_bytes = max_catalog_bytes
        self.owners: dict[str, asyncio.Task] = {}
        self.sessions: dict[str, ClientSession] = {}
        self.stops: dict[str, asyncio.Event] = {}
        self.gate = asyncio.Semaphore(32)
        self.observer = observer
        self.connection_ids: dict[str, str] = {}
        self.previous_ids: dict[str, str] = {}
        self.observation_failures = 0
        self.phases: dict[str, str] = {}
        self.initializations = {}
        self.catalogs = {}
        self.catalog_locks = {}
        self.catalog_dirty = set()
        self.health_epochs = {}
        self._disconnects: dict[asyncio.Task, asyncio.Task] = {}
        self._active_calls: dict[tuple, int] = {}
        self._catalog_retirements: set[tuple] = set()
        self._catalog_observations: dict[str, tuple] = {}

    def _generation(self, peer_id):
        return (
            peer_id,
            id(self.sessions.get(peer_id)),
            id(self.owners.get(peer_id)),
            self.connection_ids.get(peer_id),
        )

    def catalog_recovery_pending(self, peer_id):
        return self._generation(peer_id) in self._catalog_retirements

    def cached_catalog(self, peer_id, *, max_age):
        """An internal short-lived view; explicit list_tools always contacts the peer."""
        observation = self._catalog_observations.get(peer_id)
        if (
            observation is None
            or peer_id not in self.sessions
            or peer_id in self.catalog_dirty
            or self.catalog_recovery_pending(peer_id)
        ):
            return None
        generation, epoch, tools, observed_at, snapshot = observation
        if (
            generation != self._generation(peer_id)
            or epoch != self.health_epochs.get(peer_id)
            or tools is not self.catalogs.get(peer_id)
            or time.monotonic() - observed_at >= max_age
        ):
            return None
        return deepcopy(snapshot)

    async def retire_catalog_connection(self, peer_id, *, generation=None):
        """Retire an unresponsive catalogue without interrupting in-flight tools.

        New dispatches are refused immediately. The last already dispatched call
        closes this exact generation; its outcome is never replayed.
        """
        current = self._generation(peer_id)
        if generation is not None and generation != current:
            # The pool may already have closed the timed-out generation. Never
            # retire a replacement installed while the manager backstop unwinds.
            return peer_id not in self.sessions
        generation = current
        self.catalog_dirty.add(peer_id)
        self._catalog_observations.pop(peer_id, None)
        self._catalog_retirements.add(generation)
        if self._active_calls.get(generation, 0):
            self.notice(peer_id, "catalog.retirement_deferred")
            return False
        try:
            await self.disconnect(peer_id)
        finally:
            self._catalog_retirements.discard(generation)
        return True

    def notice(self, peer_id, phase, **metadata):
        connection_id = metadata.get("connection_id", self.connection_ids.get(peer_id))
        if connection_id == self.connection_ids.get(peer_id):
            self.phases[peer_id] = phase
        if self.observer:
            try:
                self.observer(
                    "connection",
                    {
                        "connection_id": self.connection_ids.get(peer_id),
                        "phase": phase,
                        "peer_ref": digest(peer_id),
                        "observer": "own_mcp_client",
                        "external_tunnel": "unknown",
                        **metadata,
                    },
                    task_id=metadata.get("task_id"),
                )
            except Exception:
                self.observation_failures += 1

    def failure(self, peer_id, code, message, *, task_id=None, operation="mcp.connect"):
        exc = BridgeError(code, message)
        exc.diagnostic = {
            "schema": "1",
            "diagnostic_id": uuid.uuid4().hex,
            "task_id": task_id,
            "at": time.time(),
            "operation": operation
            if re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", operation)
            else "unknown",
            "error_code": code,
            "connection_id": self.connection_ids.get(peer_id),
            "phase": self.phases.get(peer_id, "unknown"),
            "accepted": "unknown",
            "started": "unknown",
            "completed": "unknown",
            "execution_runtime": "unknown",
            "observer_runtime": getattr(self.observer, "runtime", "unknown"),
            "external_tunnel_lifecycle": "unknown",
            "automatic_retry": False,
            "guidance": "Reinitialize/reconnect only the connection; read the original task ID. "
            "Never blindly repeat a write with an uncertain outcome.",
        }
        return exc

    async def connect(self, peer: Peer) -> None:
        if peer.id in self.owners or len(self.owners) >= self.max_connections:
            raise BridgeError(
                "connection_limit", "Duplicate peer identity or connection capacity reached"
            )
        if bool(peer.url) == bool(peer.command):
            raise BridgeError("peer_config", "Configure exactly one transport per peer")
        if peer.url:
            parsed = urlparse(peer.url)
            local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            if parsed.username or parsed.password or parsed.fragment or parsed.query:
                raise BridgeError(
                    "peer_config", "Credentials and parameters must not be in endpoint URLs"
                )
            if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
                raise BridgeError("insecure_peer", "Remote MCP peers require HTTPS")
        ready = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()
        self.stops[peer.id] = stop
        self.connection_ids[peer.id] = uuid.uuid4().hex
        self.notice(
            peer.id,
            "connect.started",
            transport="http" if peer.url else "stdio",
            previous_connection_id=self.previous_ids.get(peer.id),
        )

        async def owner():
            try:
                async with AsyncExitStack() as stack:
                    if peer.url:
                        import ssl

                        from kirabridge.tls_identity import pinned_context

                        verify = (
                            pinned_context(peer.ca_file, peer.certificate_sha256)
                            if peer.certificate_sha256
                            else ssl.create_default_context(cafile=peer.ca_file)
                            if peer.ca_file
                            else True
                        )

                        client = await stack.enter_async_context(
                            httpx.AsyncClient(
                                headers=(
                                    {"Authorization": f"Bearer {peer.token}"} if peer.token else {}
                                )
                                | ({"X-KiraBridge-Session": peer.session} if peer.session else {}),
                                timeout=httpx.Timeout(self.call_timeout, read=300),
                                event_hooks={"request": [local_order_timeout]}
                                if self.local_order_proxy
                                else None,
                                trust_env=False,
                                follow_redirects=False,
                                verify=verify,
                            )
                        )
                        read, write, _ = await stack.enter_async_context(
                            streamable_http_client(peer.url, http_client=client)
                        )
                    else:
                        read, write = await stack.enter_async_context(
                            stdio_client(
                                StdioServerParameters(
                                    command=peer.command,
                                    args=list(peer.args),
                                    env=peer.env or {},
                                    cwd=peer.cwd,
                                ),
                            )
                        )
                    self.notice(peer.id, "transport.context_opened")

                    async def notification(message):
                        if isinstance(message, types.ServerNotification) and isinstance(
                            message.root, types.ToolListChangedNotification
                        ):
                            self.catalog_dirty.add(peer.id)

                    session = await stack.enter_async_context(
                        ObservedClientSession(
                            read,
                            write,
                            notice=lambda phase, **meta: self.notice(peer.id, phase, **meta),
                            message_handler=notification,
                        )
                    )
                    async with asyncio.timeout(self.call_timeout):
                        initialized = await session.initialize()
                    self.sessions[peer.id] = session
                    self.initializations[peer.id] = initialized
                    self.catalog_locks[peer.id] = asyncio.Lock()
                    self.notice(peer.id, "connection.ready")
                    ready.set_result(None)
                    await stop.wait()
            except BaseException:
                self.notice(peer.id, "connection.interrupted", error_code="peer_connection")
                if not ready.done():
                    ready.set_exception(
                        self.failure(peer.id, "peer_connection", "MCP connection failed")
                    )
            finally:
                self.sessions.pop(peer.id, None)
                self.initializations.pop(peer.id, None)
                self.catalogs.pop(peer.id, None)
                self.catalog_locks.pop(peer.id, None)
                self.catalog_dirty.discard(peer.id)
                self.health_epochs.pop(peer.id, None)
                self._catalog_observations.pop(peer.id, None)
                self.notice(peer.id, "connection.closed")

        self.owners[peer.id] = asyncio.create_task(owner())
        try:
            async with asyncio.timeout(self.call_timeout):
                await ready
        except TimeoutError:
            failure = self.failure(peer.id, "peer_connection", "MCP initialization timed out")
            self.notice(peer.id, "connect.timed_out", error_code="peer_connection")
            await self.disconnect(peer.id)
            raise failure from None
        except BaseException:
            await self.disconnect(peer.id)
            raise

    async def list_tools(self, peer_id, *, deadline=None):
        """Fresh bounded pagination; catalogs never survive a connection generation.

        A peer that accepts the request but never answers is retired after existing
        tool calls finish; a closed pipe is disconnected immediately. Only the
        connection is rebuilt; no tool call is replayed.
        """
        session = self.sessions.get(peer_id)
        owner = self.owners.get(peer_id)
        if session is None:
            raise self.failure(peer_id, "peer_disconnected", "MCP peer is not connected")
        if self.catalog_recovery_pending(peer_id):
            raise self.failure(
                peer_id, "peer_recovering", "MCP catalogue recovery awaits in-flight tools"
            )
        progress = {"requested": False}
        try:
            async with asyncio.timeout_at(
                deadline
                if deadline is not None
                else asyncio.get_running_loop().time() + self.call_timeout
            ):
                return await self._read_catalog(peer_id, session, owner, progress)
        except TimeoutError:
            if (
                progress["requested"]
                and self.owners.get(peer_id) is owner
                and self.sessions.get(peer_id) is session
            ):
                self.notice(peer_id, "peer.unresponsive", error_code="peer_unresponsive")
                await self.retire_catalog_connection(peer_id)
            raise
        except TRANSPORT_CLOSED:
            if self.owners.get(peer_id) is owner:
                await self.disconnect(peer_id)
            raise connection_closed_error() from None

    async def _read_catalog(self, peer_id, session, owner, progress):
        async with self.catalog_locks.setdefault(peer_id, asyncio.Lock()):
            if self.sessions.get(peer_id) is not session:
                raise self.failure(peer_id, "peer_disconnected", "MCP connection changed")
            if self.catalog_recovery_pending(peer_id):
                raise self.failure(
                    peer_id, "peer_recovering", "MCP catalogue recovery awaits in-flight tools"
                )
            # Consume only invalidations preceding this refresh. A notification
            # arriving while a page is in flight still requires another refresh.
            self.catalog_dirty.discard(peer_id)
            tools, cursor, seen = [], None, set()
            catalog_bytes = 2  # Compact JSON array brackets; commas count below.
            try:
                for _ in range(8):
                    progress["requested"] = True
                    page = await session.list_tools(cursor=cursor)
                    if self.sessions.get(peer_id) is not session:
                        raise self.failure(peer_id, "peer_disconnected", "MCP connection changed")
                    if len(tools) + len(page.tools) > 512:
                        raise BridgeError(
                            "tool_catalog_invalid", "Ambiguous/oversized tool catalog"
                        )
                    for tool in page.tools:
                        try:
                            encoded = json.dumps(
                                # JSON mode normalizes NaN/Infinity to null;
                                # strict encoding must reject those values.
                                tool.model_dump(mode="python", by_alias=True, exclude_none=True),
                                ensure_ascii=False,
                                allow_nan=False,
                                separators=(",", ":"),
                            ).encode("utf-8")
                        except (TypeError, ValueError, UnicodeError):
                            raise BridgeError(
                                "tool_catalog_invalid", "Tool catalog is not valid JSON"
                            ) from None
                        catalog_bytes += len(encoded) + bool(tools)
                        if catalog_bytes > self.max_catalog_bytes:
                            raise BridgeError(
                                "tool_catalog_invalid", "Tool catalog exceeds byte budget"
                            )
                        tools.append(tool)
                    if len({t.name for t in tools}) != len(tools):
                        raise BridgeError("tool_catalog_invalid", "Ambiguous tool catalog")
                    cursor = page.nextCursor
                    if not cursor:
                        # Keep the internal observation isolated from callers mutating
                        # returned Tool models or nested JSON schemas.
                        self.catalogs[peer_id] = tools
                        self._catalog_observations[peer_id] = (
                            self._generation(peer_id),
                            self.health_epochs.get(peer_id),
                            tools,
                            time.monotonic(),
                            deepcopy(tools),
                        )
                        return tools
                    if cursor in seen:
                        raise BridgeError("tool_catalog_invalid", "Tool pagination cursor repeated")
                    seen.add(cursor)
                raise BridgeError("tool_catalog_invalid", "Tool pagination budget exceeded")
            except BaseException as exc:
                if self.sessions.get(peer_id) is session:
                    self.catalog_dirty.add(peer_id)
                if (
                    isinstance(exc, McpError)
                    and exc.error.code == types.CONNECTION_CLOSED
                    and owner is not None
                    and self.owners.get(peer_id) is owner
                ):
                    await self.disconnect(peer_id)
                raise

    def health_epoch(self, peer_id, result):
        """A successful passive observation; never include volatile counts or raw contents."""
        data = result.structuredContent
        if result.isError or not isinstance(data, dict) or data.get("error"):
            return None
        observed = data.get("discovery")
        if (
            data.get("dispatcher_active") is not True
            or not isinstance(data.get("version"), str)
            or not isinstance(observed, dict)
            or not isinstance(observed.get("instance_id"), str)
            or not isinstance(observed.get("revision"), str)
        ):
            return None
        return digest(
            [
                self.connection_ids.get(peer_id),
                data["version"],
                observed["instance_id"],
                observed["revision"],
            ]
        )

    async def call(
        self,
        peer_id: str,
        tool: str,
        arguments: dict,
        *,
        task_id: str | None = None,
        routine_health: bool = False,
        meta: dict[str, Any] | None = None,
    ):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.call_timeout
        request = arguments.get("request")
        task_id = (
            task_id
            or arguments.get("task_id")
            or (request.get("task_id") if isinstance(request, dict) else None)
        )
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", task_id):
            task_id = None
        session = self.sessions.get(peer_id)
        owner = self.owners.get(peer_id)
        connection_id = self.connection_ids.get(peer_id)
        if session is None:
            raise self.failure(
                peer_id,
                "peer_disconnected",
                "MCP peer is not connected",
                task_id=task_id,
                operation=tool,
            )
        # Internal health polling knows the result before emitting an observation.
        # Explicit reads and execution/receipt tools still trace dispatch immediately.
        health_tool = tool in {"bridge_health", "bridge_epoch"}
        quiet = routine_health and health_tool and arguments == {} and task_id is None
        if quiet:
            # A stopped HTTP owner can leave an outstanding passive SDK read
            # waiting for the full tool deadline. Match daemon_health's budget
            # without changing explicit reads, writes or a shorter pool timeout.
            deadline = min(deadline, loop.time() + 5)
        started = False
        call_phase = self.phases.get(peer_id, "unknown")

        def current_generation():
            return (
                self.sessions.get(peer_id) is session
                and self.owners.get(peer_id) is owner
                and self.connection_ids.get(peer_id) == connection_id
            )

        def notice_call(phase, **metadata):
            nonlocal call_phase
            call_phase = phase
            self.notice(peer_id, phase, connection_id=connection_id, **metadata)

        def fail_call(message):
            failure = self.failure(
                peer_id, "peer_unknown", message, task_id=task_id, operation=tool
            )
            failure.diagnostic.update(connection_id=connection_id, phase=call_phase)
            return failure

        def not_dispatched(
            code="peer_disconnected",
            message="MCP connection changed before this client dispatched the request",
        ):
            notice_call("call.not_dispatched", tool=tool, task_id=task_id)
            failure = self.failure(
                peer_id,
                code,
                message,
                task_id=task_id,
                operation=tool,
            )
            failure.diagnostic.update(
                connection_id=connection_id,
                phase=call_phase,
                accepted="no",
                started="no",
                completed="no",
                evidence_scope="this_client_request_dispatch",
                guidance="This client did not dispatch this request. This is not evidence "
                "about other requests or activity on the remote server. Refresh the "
                "connection and catalog before deciding on a new request; no automatic retry.",
            )
            return failure

        def observe_start(**metadata):
            nonlocal started
            if not started:
                notice_call("call.started", tool=tool, task_id=task_id, **metadata)
                started = True

        if self.catalog_recovery_pending(peer_id):
            raise not_dispatched("peer_recovering", "MCP catalogue recovery awaits in-flight tools")
        if peer_id in self.catalog_dirty:
            try:
                await self.list_tools(peer_id, deadline=deadline)
            except TimeoutError:
                raise not_dispatched(
                    "peer_timeout", "MCP catalog read timed out before tool dispatch"
                ) from None
            except McpError as exc:
                if exc.error.code == types.CONNECTION_CLOSED:
                    raise not_dispatched(
                        "peer_disconnected", "MCP catalog connection closed before tool dispatch"
                    ) from None
                raise
            except BridgeError as exc:
                if exc.code == "peer_recovering":
                    raise not_dispatched(exc.code, str(exc)) from None
                if exc.code == "peer_disconnected" and not current_generation():
                    raise not_dispatched() from None
                raise
        if not quiet:
            observe_start()
        # No automatic retries: a timed-out tool may have already executed remotely.
        predispatch_failure = None
        dispatched = False
        generation = (peer_id, id(session), id(owner), connection_id)
        try:
            async with asyncio.timeout_at(deadline) as timer, self.gate:
                if loop.time() >= deadline:
                    raise TimeoutError
                if not current_generation():
                    predispatch_failure = not_dispatched()
                    raise predispatch_failure
                if self.catalog_recovery_pending(peer_id):
                    predispatch_failure = not_dispatched(
                        "peer_recovering", "MCP catalogue recovery awaits in-flight tools"
                    )
                    raise predispatch_failure
                if self.local_order_proxy:
                    # Keep connection, catalogue and queue timeouts. Once dispatched,
                    # the HTTP transport and caller own the lifetime of a whole order.
                    if is_order(tool, arguments):
                        timer.reschedule(None)
                dispatched = True
                self._active_calls[generation] = self._active_calls.get(generation, 0) + 1
                if meta is None:
                    result = await session.call_tool(tool, arguments)
                else:
                    result = await session.call_tool(tool, arguments, meta=meta)
                epoch = self.health_epoch(peer_id, result) if health_tool else None
                observation = {}
                outcome = "response_received"
                if health_tool and current_generation():
                    had_epoch = peer_id in self.health_epochs
                    previous_epoch = self.health_epochs.get(peer_id)
                    if quiet and epoch is not None and previous_epoch == epoch:
                        self.phases[peer_id] = "call.returned"
                        return result
                    self.health_epochs[peer_id] = epoch
                    if quiet and epoch is not None:
                        if not had_epoch:
                            observation["routine_success"] = True
                        else:
                            outcome = (
                                "health_recovered" if previous_epoch is None else "epoch_changed"
                            )
                elif quiet and epoch is not None:
                    observation["routine_success"] = True
                if quiet:
                    observe_start(**observation)
                if result.isError:
                    observation["error_code"] = "mcp_tool_error"
                elif health_tool and epoch is None:
                    observation["error_code"] = "bridge_health_not_ready"
                notice_call(
                    "call.returned",
                    tool=tool,
                    task_id=task_id,
                    outcome=outcome,
                    **observation,
                )
                return result
        except TimeoutError:
            if not dispatched:
                raise not_dispatched(
                    "peer_timeout", "MCP request deadline elapsed before dispatch"
                ) from None
            if health_tool and current_generation():
                self.health_epochs[peer_id] = None
            observe_start()
            notice_call(
                "call.outcome_unknown",
                tool=tool,
                task_id=task_id,
                error_code="peer_unknown",
            )
            raise fail_call("Tool outcome unknown; do not retry blindly") from None
        except Exception as exc:
            if exc is predispatch_failure:
                raise
            if health_tool and current_generation():
                self.health_epochs[peer_id] = None
            observe_start()
            notice_call(
                "call.outcome_unknown",
                tool=tool,
                task_id=task_id,
                error_code="peer_unknown",
            )
            failure = fail_call("Tool outcome unknown; reconcile before retry")
            if (
                isinstance(exc, McpError)
                and exc.error.code == types.CONNECTION_CLOSED
                or isinstance(exc, TRANSPORT_CLOSED)
            ) and self.owners.get(peer_id) is owner:
                # SDK EOF does not end its owner's stop.wait(). Close only this
                # proven dead connection; never replay the uncertain tool call.
                await self.disconnect(peer_id)
            raise failure from None
        except asyncio.CancelledError:
            if health_tool and current_generation():
                self.health_epochs[peer_id] = None
            observe_start()
            notice_call("call.interrupted", tool=tool, task_id=task_id, error_code="peer_unknown")
            raise
        finally:
            if dispatched:
                remaining = self._active_calls[generation] - 1
                if remaining:
                    self._active_calls[generation] = remaining
                else:
                    self._active_calls.pop(generation, None)
                    if generation in self._catalog_retirements:
                        try:
                            if current_generation():
                                await self.disconnect(peer_id)
                        finally:
                            self._catalog_retirements.discard(generation)

    async def disconnect(self, peer_id: str) -> None:
        owner = self.owners.get(peer_id)
        if owner is None:
            return
        closing = self._disconnects.get(owner)
        if closing is None:

            async def close_owner():
                try:
                    if self.owners.get(peer_id) is not owner:
                        return
                    self.notice(peer_id, "disconnect.requested")
                    self.stops[peer_id].set()
                    try:
                        async with asyncio.timeout(5):
                            await asyncio.shield(asyncio.gather(owner, return_exceptions=True))
                    except TimeoutError:
                        owner.cancel()
                        await asyncio.gather(owner, return_exceptions=True)
                    self.owners.pop(peer_id, None)
                    self.stops.pop(peer_id, None)
                    self.previous_ids[peer_id] = self.connection_ids.pop(peer_id)
                    self.phases.pop(peer_id, None)
                    while len(self.previous_ids) > self.max_connections:
                        self.previous_ids.pop(next(iter(self.previous_ids)))
                finally:
                    self._disconnects.pop(owner, None)

            closing = self._disconnects[owner] = asyncio.create_task(close_owner())
        # Concurrent EOFs share one teardown. Cancelling an observer must not
        # abandon cleanup or let an old teardown remove a new connection.
        await asyncio.shield(closing)

    async def close(self) -> None:
        for peer_id in list(self.owners):
            await self.disconnect(peer_id)
        if self.observer:
            try:
                self.observer.close()
            except Exception:
                self.observation_failures += 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()
