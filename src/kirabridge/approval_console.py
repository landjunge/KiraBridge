"""Local operator surface. This application is never mounted on the MCP gateway."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from kirabridge import LOCAL_APPROVAL_URL
from kirabridge.bridge_core.models import BridgeError
from kirabridge.operator_application import OperatorApplication

PORT = 8766
ORIGIN = LOCAL_APPROVAL_URL.rstrip("/")
SESSION_AGE = 30 * 24 * 3600
ASSETS = Path(__file__).with_name("console_assets")
SHOWBOX_LOCAL_HOST_PATHS = frozenset(
    {
        "/showbox-panel",
        "/showbox-panel.mjs",
        "/showbox.mjs",
        "/showbox.css",
        "/family-showbox.css",
        "/showbox-family.mjs",
        "/family-story.mjs",
        "/showbox-family.css",
        "/showbox-demos.mjs",
        "/showbox-ablaeufe.mjs",
        "/showbox-drahtgitter.mjs",
        "/showbox-gefechte.mjs",
        "/family-news.json",
        "/hilfe-kirabridge.json",
        "/hilfe-kiros.json",
        "/favicon.ico",
    }
)


def signature(key: str, purpose: str, value: str) -> str:
    return hmac.new(key.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def signed_token(key: str, purpose: str, *, now: float | None = None) -> str:
    value = f"{int(time.time() if now is None else now)}.{secrets.token_hex(16)}"
    return value + "." + signature(key, purpose, value)


def valid_token(key: str, purpose: str, token: str, max_age: float) -> bool:
    if not re.fullmatch(r"[0-9]{1,16}\.[a-f0-9]{32}\.[a-f0-9]{64}", token):
        return False
    stamp, nonce, mac = token.split(".")
    age = time.time() - int(stamp)
    return -5 <= age <= max_age and hmac.compare_digest(
        mac, signature(key, purpose, stamp + "." + nonce)
    )


async def limited_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 4096:
            raise BridgeError("payload_limit", "Request exceeds limit")
    return bytes(body)


class ApprovalConsole:
    def __init__(self, application: OperatorApplication, key: str):
        if len(key) < 32:
            raise BridgeError("unsafe_credentials", "Console credential is too short")
        self.application, self.key = application, key
        self.instance = secrets.token_hex(16)
        self.used_tickets: dict[str, float] = {}
        self.app = Starlette(
            exception_handlers={BridgeError: self.error},
            routes=[
                Route("/health", self.health),
                Route("/login", self.login, methods=["POST"]),
                Route("/", self.index),
                Route("/app.js", self.asset),
                Route("/login.js", self.asset),
                Route("/style.css", self.asset),
                Route("/networkpunkt.css", self.asset),
                Route("/center.js", self.asset),
                Route("/center-showboxes.mjs", self.asset),
                Route("/showbox-active-help.mjs", self.asset),
                Route("/showbox.mjs", self.asset),
                Route("/showbox.css", self.asset),
                Route("/showbox-panel.mjs", self.asset),
                Route("/family-showbox.css", self.asset),
                Route("/showbox-family.mjs", self.asset),
                Route("/family-story.mjs", self.asset),
                Route("/showbox-family.css", self.asset),
                Route("/showbox-demos.mjs", self.asset),
                Route("/showbox-ablaeufe.mjs", self.asset),
                Route("/showbox-drahtgitter.mjs", self.asset),
                Route("/showbox-gefechte.mjs", self.asset),
                Route("/family-news.json", self.asset),
                Route("/hilfe-kirabridge.json", self.asset),
                Route("/hilfe-kiros.json", self.asset),
                Route("/showbox-panel", self.showbox_panel),
                Route("/coordinator.js", self.asset),
                Route("/keyboard.js", self.asset),
                Route("/center.css", self.asset),
                Route("/family-console.css", self.asset),
                Route("/networkpunkt-appbar.js", self.asset),
                Route("/networkpunkt-appbar-state.js", self.asset),
                Route("/networkpunkt-appbar-catalog.js", self.asset),
                Route("/networkpunkt-appbar.css", self.asset),
                Route("/networkpunkt-product-header.js", self.asset),
                Route("/networkpunkt-appbar-assets.json", self.asset),
                Route("/np-appbar-threaddesk-dark-256.png", self.asset),
                Route("/np-appbar-tollgate-dark-256.png", self.asset),
                Route("/np-appbar-agent-authority-dark-256.png", self.asset),
                Route("/np-appbar-4allpass-dark-256.png", self.asset),
                Route("/np-appbar-kirabridge-dark-256.png", self.asset),
                Route("/product-header.js", self.asset),
                Route("/product-header.css", self.asset),
                Route("/kirabridge-wordmark.svg", self.asset),
                Route("/kiros-product-icon.svg", self.asset),
                Route("/protocol.js", self.asset),
                Route("/api/tasks", self.tasks),
                Route("/api/tasks/{task_id}", self.task),
                Route("/api/tasks/{task_id}/{decision}", self.decide, methods=["POST"]),
                Route("/api/family/threaddesk/{resource}", self.threaddesk_family),
            ],
        )
        from kirabridge.team_console import TeamConsole

        self.team_console = TeamConsole(application.team, self.authenticate)
        self.app.routes.extend(self.team_console.routes)
        from kirabridge.grok_connector.console import GrokConnectorConsole

        self.grok_connector_console = GrokConnectorConsole(
            application.connectors, application.authorize_operator, self.authenticate
        )
        self.app.routes.extend(self.grok_connector_console.routes)
        from kirabridge.control_center import ControlCenter

        self.control_center = ControlCenter(application.control, self.authenticate)
        self.app.routes.extend(self.control_center.routes)
        from kirabridge.keyboard_console import KeyboardConsole

        self.keyboard_console = KeyboardConsole(
            application.control, application.task_decisions, self.authenticate
        )
        self.app.routes.extend(self.keyboard_console.routes)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        client = scope.get("client")
        host = headers.get(b"host")
        loopback_host = f"127.0.0.1:{PORT}".encode()
        panel_host = f"localhost:{PORT}".encode()
        local_host = host == loopback_host or (
            host == panel_host and scope["path"] in SHOWBOX_LOCAL_HOST_PATHS
        )
        if not local_host or not client or client[0] not in {"127.0.0.1", "::1"}:
            return await JSONResponse({"error": "local_access_only"}, status_code=403)(
                scope, receive, send
            )

        showbox_panel = scope["path"] == "/showbox-panel"
        console_root = scope["path"] == "/"
        local_media_sources = b"'self' blob:" if showbox_panel else b"'self'"
        connect_sources = b"'self'"
        if showbox_panel:
            connect_sources += b" https://v2202608211799501333.goodsrv.de/showbox/v1/ https://raw.githubusercontent.com/landjunge/KirasShowbox/main/stories/"
        frame_sources = (
            f"frame-src 'self' http://localhost:{PORT}; ".encode() if console_root else b""
        )
        frame_ancestors = (
            f"frame-ancestors http://127.0.0.1:{PORT}".encode()
            if showbox_panel
            else b"frame-ancestors 'none'"
        )

        async def secure_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-content-type-options", b"nosniff"),
                    (
                        b"content-security-policy",
                        b"default-src 'none'; script-src 'self'; style-src 'self'; "
                        b"img-src "
                        + local_media_sources
                        + b"; media-src "
                        + local_media_sources
                        + b"; connect-src "
                        + connect_sources
                        + b"; "
                        + frame_sources
                        + b"base-uri 'none'; form-action 'self'; "
                        + frame_ancestors,
                    ),
                ]
            await send(message)

        await self.app(scope, receive, secure_send)

    async def error(self, request: Request, exc: BridgeError):
        code = 404 if exc.code == "not_found" else 409
        if exc.code in {"unauthorized", "csrf"}:
            code = 401 if exc.code == "unauthorized" else 403
        if exc.code in {"invalid_request", "payload_limit"}:
            code = 400 if exc.code == "invalid_request" else 413
        return JSONResponse({"error": exc.code}, status_code=code)

    def authenticate(self, request: Request) -> None:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not valid_token(self.key, "session", token, SESSION_AGE):
            raise BridgeError("unauthorized", "Open the console from this Mac")
        if request.method == "POST" and request.headers.get("origin") != ORIGIN:
            raise BridgeError("csrf", "A local browser decision is required")

    async def threaddesk_family(self, request: Request):
        self.authenticate(request)
        pairs = request.query_params.multi_items()
        query = dict(pairs)
        if len(pairs) != len(query):
            raise BridgeError("invalid_request", "Workspace parameters must be unique")
        result = await self.application.threaddesk_family(request.path_params["resource"], query)
        return JSONResponse(result)

    async def health(self, request: Request):
        challenge = request.headers.get("x-kirabridge-challenge", "")
        if not re.fullmatch(r"[a-f0-9]{32}", challenge):
            raise BridgeError("invalid_request", "A health challenge is required")
        return JSONResponse(
            {
                "name": "KiraBridge approvals",
                "instance": self.instance,
                "proof": signature(self.key, "probe", challenge + "." + self.instance),
            }
        )

    async def login(self, request: Request):
        if request.headers.get("origin") not in {None, "null", ORIGIN}:
            raise BridgeError("csrf", "Use the local launcher")
        if request.headers.get("content-type", "").split(";")[0] != (
            "application/x-www-form-urlencoded"
        ):
            raise BridgeError("invalid_request", "Use the local launcher")
        try:
            fields = parse_qs((await limited_body(request)).decode("ascii"), max_num_fields=2)
            tokens = fields.get("ticket", [])
            ticket = tokens[0] if len(tokens) == 1 else ""
        except (UnicodeDecodeError, ValueError):
            raise BridgeError("invalid_request", "Invalid login request") from None
        if not valid_token(self.key, "login:" + self.instance, ticket, 120):
            raise BridgeError("unauthorized", "The local login link has expired")
        now = time.time()
        self.used_tickets = {k: t for k, t in self.used_tickets.items() if t > now - 125}
        if ticket in self.used_tickets or len(self.used_tickets) >= 256:
            raise BridgeError("unauthorized", "Open the local launcher again")
        self.used_tickets[ticket] = now
        session = signed_token(self.key, "session")
        self.application.audit.record(
            "console.login",
            {
                "surface": "desktop"
                if "KiraBridgeDesktop" in request.headers.get("user-agent", "")
                else "browser"
            },
        )
        return HTMLResponse(
            '<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="referrer" content="no-referrer"><title>KiraBridge öffnen</title>'
            '<body><p id="login" data-session="' + session + '">KiraBridge wird geöffnet …</p>'
            '<script src="/login.js" defer></script></body></html>'
        )

    async def index(self, request: Request):
        return HTMLResponse((ASSETS / "center.html").read_text())

    async def showbox_panel(self, request: Request):
        return HTMLResponse((ASSETS / "showbox-panel.html").read_text())

    async def asset(self, request: Request):
        name = request.url.path.removeprefix("/")
        media_types = {
            ".png": "image/png",
            ".json": "application/json",
            ".css": "text/css",
            ".svg": "image/svg+xml",
        }
        media_type = media_types.get(Path(name).suffix, "application/javascript")
        return Response((ASSETS / name).read_bytes(), media_type=media_type)

    async def tasks(self, request: Request):
        self.authenticate(request)
        return JSONResponse(self.application.task_decisions.listing())

    async def task(self, request: Request):
        self.authenticate(request)
        return JSONResponse(self.application.task_decisions.detail(request.path_params["task_id"]))

    async def decide(self, request: Request):
        self.authenticate(request)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise BridgeError("invalid_request", "A JSON decision is required")
        try:
            payload = json.loads(await limited_body(request))
        except ValueError:
            raise BridgeError("invalid_request", "Invalid decision") from None
        if (
            not isinstance(payload, dict)
            or set(payload) != {"request_hash"}
            or not isinstance(payload["request_hash"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", payload["request_hash"])
        ):
            raise BridgeError("invalid_request", "Review the complete request first")
        return JSONResponse(
            self.application.task_decisions.decide(
                request.path_params["task_id"],
                request.path_params["decision"],
                payload["request_hash"],
            )
        )
