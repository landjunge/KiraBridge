"""Only console assets and operator presentation; no runtime or grants."""

import hashlib

import httpx

from kirabridge.approval_console import ORIGIN, PORT, ApprovalConsole
from kirabridge.operator_application import operator_application


async def test_shared_design_is_exact_local_asset_with_existing_security(bridge):
    app = ApprovalConsole(operator_application(bridge), "isolated-console-design-key-" + "x" * 48)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        index = await client.get("/")
        core = await client.get("/networkpunkt.css")
        assert '<link rel="stylesheet" href="/networkpunkt.css">' in index.text
        assert core.status_code == 200 and core.headers["content-type"].startswith("text/css")
        assert hashlib.sha256(core.content).hexdigest() == (
            "98371bd9edc96fb940a0e0de34933740fed1062b510aa516498fcb53e112591e"
        )
        assert "frame-ancestors 'none'" in core.headers["content-security-policy"]
        assert "unsafe-inline" not in core.headers["content-security-policy"]
        assert (await client.get("/api/tasks")).status_code == 401
        assert (await client.get("/../../bridge_core/config.py")).status_code == 404


async def test_showbox_routes_allow_only_the_required_public_origin(bridge):
    app = ApprovalConsole(operator_application(bridge), "isolated-showbox-route-key-" + "x" * 48)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        root = await client.get("/")
        root_policy = root.headers["content-security-policy"]
        assert f"frame-src 'self' http://localhost:{PORT}" in root_policy
        assert "connect-src 'self'" in root_policy
        assert "goodsrv.de" not in root_policy
        assert "raw.githubusercontent.com" not in root_policy
        panel = await client.get("/showbox-panel?app=kiros&seite=rechts")
        assert panel.status_code == 200
        assert "<main data-family-showbox-document>" in panel.text
        policy = panel.headers["content-security-policy"]
        assert "media-src 'self' blob:" in policy
        assert "https://raw.githubusercontent.com/landjunge/KirasShowbox/main/stories/" in policy
        assert "img-src 'self' blob:" in policy
        assert "connect-src 'self' https://v2202608211799501333.goodsrv.de/showbox/v1/" in policy
        assert f"frame-ancestors http://127.0.0.1:{PORT}" in policy
        alias_panel = await client.get(
            "/showbox-panel?app=kiros&seite=rechts",
            headers={"host": f"localhost:{PORT}"},
        )
        assert alias_panel.status_code == 200
        alias_denied = await client.get("/protocol.js", headers={"host": f"localhost:{PORT}"})
        assert alias_denied.status_code == 403
        for path in (
            "/center-showboxes.mjs",
            "/showbox-panel.mjs",
            "/family-story.mjs",
            "/showbox.mjs",
            "/showbox.css",
            "/family-showbox.css",
        ):
            response = await client.get(path)
            assert response.status_code == 200, path
        ordinary = await client.get("/protocol.js")
        assert ordinary.status_code == 200
        assert "goodsrv.de" not in ordinary.headers["content-security-policy"]
