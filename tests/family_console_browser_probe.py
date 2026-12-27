"""Running browser acceptance for the KiraBridge family console P1 preview.

The local Bridge and all agent/version data are synthetic and isolated. The role
change uses this fixture's team. No CLI, host service or user DB is touched.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright, expect

import kirabridge.approval_console as console
from kirabridge.agent_manager.cli_versions import inventory
from kirabridge.approval_console import ApprovalConsole, signed_token
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import (
    AgentConfig,
    Config,
    PrincipalConfig,
    TeamConfig,
    TeamWorkerConfig,
)
from kirabridge.bridge_core.models import BridgeError
from kirabridge.operator_application import operator_application
from kirabridge.team_manager.models import TeamCreate, TeamMessageSend

ROOT = Path(__file__).resolve().parents[1]
KEY = "family-console-browser-probe-" + "x" * 48
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
OUTPUT = Path(
    os.environ.get("KB_CONSOLE_PROBE_OUTPUT", ROOT / "docs/evidence/family-console-p1-20261126")
)


async def run():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kb-family-console-", dir="/private/tmp") as temporary:
        root = Path(temporary)
        (root / "state").mkdir()
        (root / "state").chmod(0o700)
        capabilities = [
            "bridge.health",
            "session.open",
            "team.read",
            "team.manage",
            "team.write",
            "agent.execute",
        ]
        linked_qwen = "linked_qwen"
        principals = {
            name: PrincipalConfig(
                approval_mode="automatic",
                permission_level="full" if name == "local" else "medium",
                capabilities=capabilities.copy(),
                roots=[str(root)],
            )
            for name in ("local", "codex", "claude", "qwen", linked_qwen)
        }

        def stub(name, version="1.0.0", *, runnable=True):
            path = root / name
            path.write_text(f"#!/bin/sh\nprintf '{version}\\n'\n")
            path.chmod(0o700 if runnable else 0o600)
            return str(path)

        claude = stub("claude", "2.1.332")
        opencode = stub("opencode")
        stub("aider")
        long_model = "opencode/model-preview-01234567"
        config = Config(
            data_dir=str(root / "state"),
            principals=principals,
            agents={
                "codex": AgentConfig(kind="codex", executable=stub("codex"), model="gpt-5-codex"),
                "claude": AgentConfig(kind="claude_code", executable=claude, model="sonnet"),
                "claude_review": AgentConfig(
                    kind="claude_acp", executable=stub("claude-agent-acp"), model="opus"
                ),
                "qwen": AgentConfig(
                    kind="qwen_acp", executable=stub("qwen", "0.28.0"), model="qwen3.8-flash"
                ),
                "opencode_missing": AgentConfig(kind="opencode", executable=str(root / "vanished")),
                "opencode_preview": AgentConfig(
                    kind="opencode", executable=opencode, model=long_model
                ),
                "gemini": AgentConfig(kind="gemini_cli", executable=stub("gemini", runnable=False)),
                "remote": AgentConfig(kind="openrouter_api", executable=stub("remote-wrapper")),
            },
            team=TeamConfig(
                enabled=True,
                workers={
                    name: TeamWorkerConfig(
                        agent="qwen" if name == linked_qwen else name, cwd=str(root)
                    )
                    for name in principals
                },
            ),
        )
        bridge = Bridge(config)
        bridge.teams.create(
            "local",
            TeamCreate(
                team_id="kirabridge-team",
                name="KiraBridge visual fixture",
                members={"local": "coordinator", "codex": "worker"},
                coordinator="local",
                idempotency_key="family-console-fixture",
            ),
        )
        message = bridge.teams.send(
            "local",
            TeamMessageSend(
                team_id="kirabridge-team",
                recipient="codex",
                body="fixture message body",
                kind="result",
                idempotency_key="property-communication-fixture",
            ),
        )
        linked_team = "linked-team-fixture"
        bridge.teams.create(
            "local",
            TeamCreate(
                team_id=linked_team,
                name="Linked Family team",
                members={"local": "coordinator", linked_qwen: "worker"},
                coordinator="local",
                idempotency_key="linked-team-visual-fixture",
            ),
        )
        linked_message = bridge.teams.send(
            "local",
            TeamMessageSend(
                team_id=linked_team,
                recipient=linked_qwen,
                body="linked fixture message body",
                kind="result",
                idempotency_key="linked-team-communication-fixture",
            ),
        )
        shared_profile_team = "shared-profile-fixture"
        bridge.teams.create(
            "local",
            TeamCreate(
                team_id=shared_profile_team,
                name="Two members with one CLI profile",
                members={"local": "coordinator", "qwen": "worker", linked_qwen: "worker"},
                coordinator="local",
                idempotency_key="shared-profile-visual-fixture",
            ),
        )
        application = operator_application(bridge)
        control = application.control
        now = time.time()
        health = {
            "dispatcher_active": True,
            "runtime": {"version": "0.8.0rc81", "source_commit": "fixture-only"},
            "terminal_access": {"policy_authorized": True},
        }
        services = [
            {
                "id": "bridge",
                "name": "KiraBridge",
                "active": True,
                "state": "active",
                "detail": "Aktiv",
            },
            {
                "id": "codex",
                "name": "Codex",
                "active": False,
                "state": "inactive",
                "installed": True,
                "detail": "Inaktiv",
            },
            {
                "id": "claude",
                "name": "Claude",
                "active": False,
                "state": "inactive",
                "installed": True,
                "detail": "Inaktiv",
            },
            {
                "id": "claude_review",
                "name": "Claude review",
                "active": False,
                "state": "inactive",
                "installed": True,
                "detail": "Inaktiv",
            },
            {
                "id": "qwen",
                "name": "Qwen",
                "active": False,
                "state": "inactive",
                "installed": True,
                "detail": "Inaktiv",
            },
            {
                "id": "opencode_preview",
                "name": "OpenCode",
                "active": False,
                "state": "inactive",
                "installed": True,
                "detail": "Inaktiv",
            },
            {
                "id": "console",
                "name": "Konsole",
                "active": True,
                "state": "active",
                "detail": "Aktiv",
            },
        ]

        async def snapshot(*, fresh=False):
            return {
                "observed_at": now,
                "services": services,
                "bridge": health,
                "release": {"version": "0.8.0rc81", "source_commit": "fixture-only"},
                "maintenance": None,
                "permission_levels": {"local": "medium", "chatgpt": "medium"},
                "permission_choices": {
                    "full": "Voll erlaubt",
                    "medium": "Mittel",
                    "ask": "Nur mit Erlaubnis",
                },
                "permission_details": {
                    "chatgpt": {"label": "Mittel"},
                    "local": {"label": "Mittel"},
                },
                "settings_loaded": True,
                "permissions_consistent": True,
                "level": "medium",
                "pending": [],
                "busy": False,
                "peers_connected": True,
            }

        launched = []
        selected_launches = []

        async def rpc(tool, arguments=None, **kwargs):
            if tool == "agent_inventory":
                with patch.dict(os.environ, {"PATH": str(root)}):
                    rows = await inventory(config.agents, list(config.agents), set())
                return {"cli_inventory": rows}
            if tool == "session_open":
                launched.append(arguments["argv"])
                return {"state": "unknown"}
            if tool == "task_request":
                request = arguments["request"]
                assert request["operation"] == "session.open"
                selected_launches.append(request["arguments"])
                return {"state": "unknown"}
            if tool == "bridge_health":
                return health
            raise BridgeError("fixture_read_only", "This visual probe does not perform actions")

        async def no_processes():
            return []

        async def no_host_command(*args, **kwargs):
            return 1, "Isolated fixture", ""

        control.snapshot = snapshot
        control.rpc = rpc
        control.processes = no_processes
        control.command = no_host_command
        control.connections = lambda: {
            "grok": {"enabled": True, "pending": []},
            "checks": [{"principal": "chatgpt", "device": "browser", "mode": "text"}],
            "chatgpt_url": "https://chatgpt.com",
            "grok_url": "https://grok.com",
        }
        app = ApprovalConsole(application, KEY)
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        console.PORT, console.ORIGIN = port, url
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", access_log=False, lifespan="off")
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(150):
                if server.started:
                    break
                await asyncio.sleep(0.02)
            assert server.started
            async with async_playwright() as play:
                browser = await play.chromium.launch(executable_path=str(CHROME), headless=True)
                page = await browser.new_page(
                    viewport={"width": 1728, "height": 1240}, device_scale_factor=1
                )
                errors, posts = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on(
                    "request",
                    lambda request: posts.append(request.url) if request.method == "POST" else None,
                )
                await page.add_init_script(
                    "localStorage.setItem('kirabridge.session', %s)"
                    % json.dumps(signed_token(KEY, "session"))
                )
                release_observations = asyncio.Event()

                async def hold_observation(route):
                    await release_observations.wait()
                    await route.continue_()

                coordinator_route = "**/api/team/kirabridge-team/coordinator"
                connections_route = "**/api/control/connections"
                await page.route(coordinator_route, hold_observation)
                await page.route(connections_route, hold_observation)
                try:
                    await page.goto(url, wait_until="domcontentloaded")
                    try:
                        await expect(page.locator(".cli-card")).to_have_count(5)
                    except AssertionError as error:
                        raise AssertionError(
                            f"{errors=} cli={await page.locator('#cli-status').text_content()} "
                            f"sidebar={await page.locator('#agent-sidebar').inner_text()}"
                        ) from error
                    await expect(page.locator("#bridge-indicator")).to_have_text("KiraBridge läuft")
                    await expect(page.locator("#coordinator-summary")).to_contain_text(
                        "Teamstatus wird geladen"
                    )
                finally:
                    release_observations.set()
                await page.unroute(coordinator_route, hold_observation)
                await page.unroute(connections_route, hold_observation)
                await page.wait_for_load_state("networkidle")
                await expect(page.locator(".voice-card")).to_have_count(3)
                try:
                    await expect(page.locator(".cli-card")).to_have_count(5)
                except AssertionError as error:
                    raise AssertionError(
                        f"{errors=} status={await page.locator('#cli-status').text_content()}"
                    ) from error
                assert await page.locator(".np-appbar-button").count() == 5
                # The activity log belongs to Status.
                await expect(page.locator("#status #protocol-open")).to_be_attached()
                await expect(page.locator(".main-panel>.tabs")).to_be_visible()
                assert (
                    "Koordinator: local" in await page.locator("#coordinator-summary").inner_text()
                )
                assert (
                    await page.locator('.cli-card .coordinator[aria-pressed="true"]').count() == 0
                )
                codex = page.locator('.cli-card[data-agent="codex"]')
                claude = page.locator('.cli-card[data-agent="claude"]')
                qwen = page.locator('.cli-card[data-agent="qwen"]')
                await expect(codex.locator(".coordinator")).to_be_enabled()
                await expect(claude.locator(".coordinator")).to_be_disabled()
                await expect(qwen.locator(".coordinator")).to_be_disabled()
                await expect(page.locator("#cli-mode-note")).to_contain_text("Hausmeister")
                await expect(codex.locator(".worker-role")).to_have_text("Worker-Eigenschaften")
                await expect(qwen.locator(".worker-role")).to_have_text("Eigenschaften")
                await expect(codex.locator(".coordinator")).to_have_text(
                    "Als Koordinator festlegen"
                )
                await expect(codex.locator(".cli-controls")).to_contain_text("Nächster Start")
                await expect(codex.locator(".worker-role")).to_have_attribute("data-active", "true")
                await expect(qwen.locator(".worker-role")).to_have_attribute("data-active", "false")
                await codex.locator(".worker-role").click()
                await expect(page.get_by_role("tab", name="Berechtigungen")).to_have_attribute(
                    "aria-selected", "true"
                )
                await page.get_by_role("tab", name="Berechtigungen").press("Escape")
                await expect(codex.locator(".agent-details-trigger")).to_be_focused()
                await expect(page.locator(".voice-card").first).to_contain_text(
                    "Textzugriff bestätigt · Sprache ungeprüft"
                )
                await expect(page.locator('.cli-card[data-agent="aider"] .play')).to_be_disabled()
                await expect(page.locator('.cli-card[data-agent="gemini"]')).to_have_count(0)
                await expect(page.locator('.cli-card[data-agent="remote"]')).to_have_count(0)
                await expect(
                    claude.get_by_role("combobox", name="Ausführungsprofil").locator("option")
                ).to_have_text(["claude", "claude_review"])
                await expect(qwen.locator('.cli-controls [aria-label="Denkstufe"]')).to_have_count(
                    0
                )
                await expect(qwen.locator(".play")).to_be_enabled()
                await expect(
                    qwen.get_by_role("combobox", name="Startmodell").locator("option")
                ).to_have_text(["qwen3.8-flash", "CLI-Standard"])
                await expect(
                    qwen.get_by_role("combobox", name="Rechte").locator("option")
                ).to_have_text(["Gemäß CLI und Profil", "Plan-Modus"])
                assert await page.locator('.cli-card[data-agent="codex"] .play').is_enabled()
                await codex.locator('.cli-controls [aria-label="Denkstufe"]').select_option("low")
                await page.locator("#agents-reload").click()
                await expect(codex.locator('.cli-controls [aria-label="Denkstufe"]')).to_have_value(
                    "low"
                )
                codex_properties = codex.get_by_role("button", name="Eigenschaften: Codex")
                await codex_properties.press("Enter")
                properties = page.locator("#inline-agent-details")
                await expect(properties).to_be_visible()
                await expect(page.locator("#overview-home")).to_be_hidden()
                await expect(page.locator("#inline-agent-heading")).to_be_focused()
                await expect(page.locator("#details-panel")).to_contain_text("gpt-5-codex")
                tabs = properties.get_by_role("tab")
                await expect(tabs).to_have_text(
                    ["Übersicht", "Konfiguration", "Sitzungen", "Kommunikation", "Berechtigungen"]
                )
                await expect(properties.get_by_role("tabpanel")).to_contain_text("Kompatibilität")
                await tabs.first.press("ArrowRight")
                await expect(tabs.nth(1)).to_be_focused()
                configuration = properties.get_by_role("tabpanel", name="Konfiguration")
                await expect(configuration).to_contain_text("gpt-5-codex")
                await expect(configuration.get_by_role("combobox", name="Denkstufe")).to_have_value(
                    "low"
                )
                await tabs.nth(2).click()
                await expect(properties.get_by_role("tabpanel")).to_contain_text(
                    "keine Teamsitzung ermittelt"
                )
                await tabs.nth(3).click()
                communication = properties.get_by_role("tabpanel", name="Kommunikation")
                await expect(communication).to_contain_text(
                    f"Eingang #{message['seq']} · Unbestätigt"
                )
                await expect(communication).not_to_contain_text("fixture message body")
                await tabs.nth(3).press("End")
                await expect(tabs.last).to_be_focused()
                await expect(properties.get_by_role("tabpanel")).to_contain_text("CLI-Sandbox")
                await properties.get_by_role("button", name="KiraBridge-Rechte öffnen").click()
                await expect(page.locator("#permissions")).to_be_visible()
                await page.locator('[data-view="overview"]').click()
                await expect(tabs.last).to_have_attribute("aria-selected", "true")
                await page.locator('[data-go="settings"]:visible').first.click()
                assert await page.locator("#settings").is_visible()
                assert "Darstellung" in await page.locator("#settings").inner_text()
                await page.locator('[data-theme-choice="light"]').click()
                assert await page.locator("html").get_attribute("data-theme") == "light"
                assert (
                    await page.locator("body").evaluate("e=>getComputedStyle(e).backgroundColor")
                    == "rgb(237, 240, 244)"
                )
                await page.locator('[data-theme-choice="dark"]').click()
                assert await page.locator("html").get_attribute("data-theme") == "dark"
                await page.locator('#settings [data-go="overview"]').click()
                await expect(tabs.last).to_have_attribute("aria-selected", "true")
                await properties.get_by_role("button", name="Zurück zur Übersicht").click()
                await expect(codex_properties).to_be_focused()
                assert await page.locator("[data-resize]").count() == 0
                assert await page.locator("#agent-sidebar .cli-card").count() > 0
                assert await page.locator("#agent-sidebar .process-card").count() == 0
                await page.locator('.kb-header-actions [data-panel-toggle="left"]').click()
                assert "left-collapsed" in (
                    await page.locator("#family-workspace").get_attribute("class")
                )
                await page.locator('.kb-header-actions [data-panel-toggle="left"]').click()
                await page.locator('.kb-header-actions [data-panel-toggle="right"]').click()
                assert "right-collapsed" in (
                    await page.locator("#family-workspace").get_attribute("class")
                )
                await page.locator('.kb-header-actions [data-panel-toggle="right"]').click()
                await page.wait_for_timeout(100)
                geometry = await page.locator("#family-workspace").evaluate(
                    """e => {
                      const box = (selector) => e.querySelector(selector).getBoundingClientRect();
                      const w = e.getBoundingClientRect();
                      return {
                        viewport: [innerWidth, innerHeight], workspace: [w.width, w.height],
                        left: box('#agent-sidebar').width, center: box('.main-panel').width,
                        right: box('#details-panel').width,
                        bodyBg: getComputedStyle(document.body).backgroundColor,
                        rounding: getComputedStyle(e.querySelector('.cli-card')).borderRadius
                      };
                    }"""
                )
                assert geometry["left"] == geometry["right"] == 292 and geometry["center"] >= 670, (
                    geometry
                )
                assert geometry["bodyBg"] == "rgb(18, 19, 22)" and geometry["rounding"] == "0px", (
                    geometry
                )
                assert await page.locator("footer #notice").count() == 1
                assert await page.locator("#doctor .process-card").count() > 0
                assert (
                    await page.locator('.cli-card[data-agent="codex"] .play').evaluate(
                        "e=>getComputedStyle(e).backgroundColor"
                    )
                    != "rgb(237, 240, 244)"
                )
                assert await codex.locator(".play").evaluate(
                    """button => {
                        const text = document.createRange();
                        text.selectNodeContents(button);
                        return text.getClientRects().length === 1;
                    }"""
                )
                await expect(page.locator("#header-version")).to_have_text("v0.8.0rc81")
                for width in (1440, 820):
                    await page.set_viewport_size({"width": width, "height": 818})
                    mark = await page.locator(".kb-wordmark").bounding_box()
                    version = await page.locator("#header-version").bounding_box()
                    assert mark and version and abs(mark["x"] - version["x"]) <= 1
                    assert 0 <= version["y"] - mark["y"] - mark["height"] <= 2
                    await page.locator(".kb-product-header").screenshot(
                        path=str(OUTPUT / f"header-{width}.png")
                    )
                await page.set_viewport_size({"width": 1728, "height": 1240})
                screenshot = OUTPUT / "kirabridge-console-p1-1728x1240.png"
                await page.screenshot(path=str(screenshot), full_page=False)
                team_request = asyncio.Event()
                team_response = asyncio.Event()

                async def unavailable_team(route):
                    team_request.set()
                    await team_response.wait()
                    await route.fulfill(status=503, json={"error": "fixture_unavailable"})

                await page.route("**/api/team/kirabridge-team/coordinator", unavailable_team)
                await page.locator("#agents-reload").click()
                await asyncio.wait_for(team_request.wait(), timeout=5)
                role_disabled_during_reload = await codex.locator(".coordinator").is_disabled()
                team_response.set()
                await expect(page.locator("#coordinator-summary")).to_have_text(
                    "Teamstatus nicht verfügbar"
                )
                assert role_disabled_during_reload
                await expect(codex.locator(".coordinator")).to_be_disabled()
                await expect(codex.locator(".play")).to_be_enabled()
                await page.unroute("**/api/team/kirabridge-team/coordinator", unavailable_team)
                await page.locator("#agents-reload").click()
                await expect(codex.locator(".coordinator")).to_be_enabled()
                await codex.locator(".coordinator").click()
                await expect(page.locator("#coordinator-summary")).to_have_text(
                    "Koordinator: codex"
                )
                await expect(codex.locator(".coordinator")).to_have_attribute(
                    "aria-pressed", "true"
                )
                await expect(codex.locator(".worker-role")).to_have_attribute(
                    "data-active", "false"
                )

                async def unavailable(route):
                    await route.fulfill(status=503, json={"error": "fixture_unavailable"})

                await page.route("**/api/control/connections", unavailable)
                await page.locator("#refresh").click()
                await expect(page.locator("#voice-retry")).to_be_visible()
                await expect(page.locator("#bridge-indicator")).to_have_text("KiraBridge läuft")
                await page.unroute("**/api/control/connections", unavailable)
                await page.locator("#voice-retry").click()
                await expect(page.locator("#voice-retry")).to_be_hidden()

                await expect(codex.locator(".play")).to_be_enabled()
                await page.route("**/api/control/status", unavailable)
                await page.locator("#refresh").click()
                await expect(page.locator("#bridge-indicator")).to_have_text(
                    "Dienststatus nicht verfügbar"
                )
                await expect(codex.locator(".play")).to_be_disabled()
                await expect(codex.get_by_role("combobox", name="Startmodell")).to_be_disabled()
                await page.unroute("**/api/control/status", unavailable)

                service = next(item for item in services if item["id"] == "codex")
                service.update(active=True, state="active", detail="Aktiv")
                await page.locator("#refresh").click()
                await expect(codex.locator(".agent-state")).to_have_text("Sitzung aktiv")
                await codex_properties.click()
                await expect(properties.get_by_role("tabpanel")).to_contain_text("Sitzung aktiv")
                await tabs.nth(2).click()
                await expect(
                    properties.get_by_role("button", name="Terminals öffnen")
                ).to_be_visible()
                await tabs.nth(2).press("Escape")

                await page.route("**/api/control/status", unavailable)
                await page.locator("#refresh").click()
                await expect(page.locator("#bridge-indicator")).to_have_text(
                    "Dienststatus nicht verfügbar"
                )
                await expect(codex.locator(".agent-state")).to_have_text("Zuvor beobachtet")
                await expect(page.locator("#observed-at")).to_contain_text("Zuletzt beobachtet")
                await expect(codex.locator(".play")).to_be_disabled()
                await page.unroute("**/api/control/status", unavailable)
                await page.locator("#refresh").click()
                await expect(codex.locator(".agent-state")).to_have_text("Sitzung aktiv")
                await expect(codex.locator(".play")).to_be_hidden()
                await codex.locator(".show-terminals").click()
                await expect(page.locator("#terminals")).to_be_visible()
                await page.locator('[data-view="overview"]').click()
                services.remove(service)
                await page.locator("#refresh").click()
                await expect(page.locator("#bridge-indicator")).to_have_text("KiraBridge läuft")
                await expect(codex.locator(".agent-state")).to_have_text("Status nicht bestätigt")
                await expect(codex.locator(".play")).to_be_disabled()
                await expect(codex.locator(".coordinator")).to_have_attribute(
                    "aria-pressed", "true"
                )
                service.update(active=False, state="inactive", detail="Inaktiv")
                services.append(service)
                await page.locator("#agents-reload").click()
                await expect(codex.locator(".play")).to_be_enabled()

                async def unavailable_inventory(route):
                    await route.fulfill(json={"agents": [], "cli_inventory_available": False})

                for failure in (unavailable, unavailable_inventory):
                    await page.route("**/api/cli*", failure)
                    await page.locator("#agents-reload").click()
                    await expect(page.locator("#cli-status")).to_contain_text(
                        "Zuletzt beobachtete Karten"
                    )
                    await expect(page.locator(".cli-card")).to_have_count(5)
                    await expect(codex.locator(".agent-state")).to_have_text("Zuvor beobachtet")
                    await expect(codex.locator(".play")).to_be_disabled()
                    await page.unroute("**/api/cli*", failure)
                    await page.locator("#agents-reload").click()
                    await expect(codex.locator(".play")).to_be_enabled()
                    await expect(page.locator("#cli-status")).to_be_hidden()

                async def observed_doctor(route):
                    await route.fulfill(
                        json={
                            "checks": [
                                {
                                    "id": "test",
                                    "status": "attention",
                                    "name": "Fixture",
                                    "message": "Ein Testdienst ist inaktiv.",
                                }
                            ],
                            "repair_available": True,
                        }
                    )

                doctor_route = "**/api/control/doctor"
                await page.route(doctor_route, observed_doctor)
                await page.locator('nav [data-view="status"]').click()
                await page.locator('#status [data-go="doctor"]').click()
                await expect(page.locator("#doctor-repair")).to_be_enabled()
                await page.route(doctor_route, unavailable)
                await page.locator("#doctor-check").click()
                await expect(page.locator("#doctor-summary")).to_contain_text(
                    "Zuletzt bestätigte Ergebnisse"
                )
                await expect(page.locator("#doctor-checks")).to_contain_text(
                    "Ein Testdienst ist inaktiv."
                )
                await expect(page.locator("#doctor-repair")).to_be_disabled()
                await page.unroute(doctor_route, unavailable)
                await page.locator("#doctor-check").click()
                await expect(page.locator("#doctor-repair")).to_be_enabled()
                await page.unroute(doctor_route, observed_doctor)
                await page.locator('[data-view="overview"]').click()

                launches = []

                async def observe_launch(route):
                    launches.append(route.request.post_data_json)
                    await route.continue_()

                await codex.get_by_role("combobox", name="Startmodell").select_option("cli-default")
                await page.route("**/api/control/action", observe_launch)
                await codex.locator(".play").evaluate("button=>{button.click();button.click();}")
                await expect(page.locator("#notice")).to_contain_text("Start unklar")
                await expect(codex.locator(".play")).to_be_disabled()
                assert len(launches) == 1 and launches[0]["launch_options"]["effort"] == "low"
                assert launched == [
                    [config.agents["codex"].executable, "-c", 'model_reasoning_effort="low"']
                ]
                await page.unroute("**/api/control/action", observe_launch)

                compact = await browser.new_page(viewport={"width": 592, "height": 780})
                compact.on("pageerror", lambda error: errors.append(str(error)))
                await compact.add_init_script(
                    "localStorage.setItem('kirabridge.session', %s);"
                    "localStorage.setItem('kirabridge.locale','en');"
                    % json.dumps(signed_token(KEY, "session"))
                )
                await compact.add_init_script(
                    """window.workspaceEvents=[];window.webkit={messageHandlers:{workspace:{
                      postMessage(event){
                        window.workspaceEvents.push(event);
                        queueMicrotask(()=>{
                          if(event.type==='selection'){
                            window.kbSetWorkspaceAgent(event.id,false,true);
                          }
                          if(event.type==='view') window.kbShowWorkspace(event.view,'',true);
                        });
                      }
                    }}};"""
                )
                await compact.goto(url + "/?shell=native&lang=de", wait_until="networkidle")
                await expect(compact.locator("html")).to_have_attribute("lang", "de")
                await expect(compact.locator("#coordinator-summary")).to_contain_text(
                    "Teamstatus wird geladen"
                )
                await compact.evaluate("window.kbSetWorkspaceTeam(null,false)")
                await expect(compact.locator("#coordinator-summary")).to_have_text(
                    "Einzelmodus · kein Team gewählt"
                )
                for chrome in (".kb-product-header", ".main-panel>.tabs", "#footer-state"):
                    await expect(compact.locator(chrome)).to_be_hidden()
                assert await compact.locator(".main-panel").evaluate(
                    "e=>getComputedStyle(e).borderWidth==='0px' && e.scrollHeight===e.clientHeight"
                )
                await expect(compact.locator("#header-version")).to_be_hidden()
                await expect(compact.locator(".cli-card")).to_have_count(5)
                await expect(compact.locator(".cli-card .coordinator:visible")).to_have_count(0)
                await expect(compact.locator(".cli-card .worker-role:visible")).to_have_count(5)
                assert await compact.locator(".cli-card").evaluate_all(
                    "cards=>cards.every(c=>c.scrollWidth<=c.clientWidth)"
                )
                assert await compact.locator("body").evaluate("e=>e.scrollWidth===innerWidth")
                await compact.screenshot(path=str(OUTPUT / "kirabridge-native-compact-de.png"))
                qwen_details = compact.locator(
                    '.cli-card[data-agent="qwen"] .agent-details-trigger'
                )
                await qwen_details.click()
                assert await compact.evaluate(
                    "window.workspaceEvents.some(e=>e.type==='selection'&&e.id==='qwen')"
                )
                await expect(compact.locator("#inline-agent-details")).to_be_visible()
                await expect(compact.locator("#inline-agent-heading")).to_be_focused()
                await compact.get_by_role("tab", name="Konfiguration").click()
                await expect(compact.get_by_role("tabpanel")).to_contain_text("qwen3.8-flash")
                assert await compact.get_by_role("tab", name="Konfiguration").evaluate(
                    "tab => getComputedStyle(tab).borderBottomWidth === '2px'"
                )
                await compact.screenshot(
                    path=str(OUTPUT / "kirabridge-native-compact-details-de.png")
                )
                # Selection originating in a card stays in the central properties view.
                await compact.evaluate("window.kbSetWorkspaceAgent('qwen',true,false)")
                await expect(compact.locator("#inline-agent-details")).to_be_visible()
                # A different native sidebar selection belongs to the visible inspector.
                await compact.evaluate("window.kbSetWorkspaceAgent('codex',true,false)")
                await expect(compact.locator("#inline-agent-details")).to_be_hidden()
                # A sidebar selection with no inspector opens the central properties.
                await compact.evaluate("window.kbSetWorkspaceAgent('qwen',false,true)")
                await expect(compact.locator("#inline-agent-details")).to_be_visible()
                await compact.evaluate("window.kbSetLanguage('en')")
                await expect(compact.locator("html")).to_have_attribute("lang", "en")
                await compact.get_by_role("tab", name="Configuration").click()
                await expect(compact.get_by_role("tabpanel")).to_contain_text("Configured model")
                await compact.get_by_role("tab", name="Configuration").press("Escape")
                await expect(qwen_details).to_be_focused()

                previous_request_started = asyncio.Event()
                resume_previous_request = asyncio.Event()

                async def hold_previous_team(route):
                    previous_request_started.set()
                    await resume_previous_request.wait()
                    await route.continue_()

                previous_team_route = "**/api/team/kirabridge-team/coordinator"
                await compact.route(previous_team_route, hold_previous_team)
                await compact.evaluate("window.kbSetWorkspaceTeam('kirabridge-team',true)")
                await asyncio.wait_for(previous_request_started.wait(), 5)
                await compact.evaluate("(id)=>window.kbSetWorkspaceTeam(id,true)", linked_team)
                linked_worker = compact.locator('.cli-card[data-agent="qwen"] .worker-role')
                await expect(linked_worker).to_have_attribute("data-active", "true")
                async with compact.expect_response(previous_team_route) as delayed_response:
                    resume_previous_request.set()
                await (await delayed_response.value).finished()
                await compact.evaluate(
                    "()=>new Promise(resolve=>requestAnimationFrame("
                    "()=>requestAnimationFrame(resolve)))"
                )
                await compact.unroute(previous_team_route, hold_previous_team)
                await expect(compact.locator("#coordinator-summary")).to_have_text(
                    "Coordinator: local"
                )
                await expect(linked_worker).to_have_attribute("data-active", "true")
                await expect(
                    compact.locator('.cli-card[data-agent="codex"] .coordinator')
                ).to_be_disabled()
                await qwen_details.click()
                await compact.get_by_role("tab", name="Communication").click()
                linked_communication = compact.get_by_role("tabpanel", name="Communication")
                await expect(linked_communication).to_contain_text(
                    f"Received #{linked_message['seq']} · Unacknowledged"
                )
                await expect(linked_communication).not_to_contain_text(
                    "linked fixture message body"
                )

                await linked_communication.press("Escape")
                qwen_coordinator = compact.locator('.cli-card[data-agent="qwen"] .coordinator')
                async with compact.expect_request(f"**/api/team/{linked_team}/roles") as handoff:
                    await qwen_coordinator.click()
                assert (await handoff.value).post_data_json["member"] == linked_qwen
                await expect(qwen_coordinator).to_have_attribute("aria-pressed", "true")
                await expect(compact.locator("#coordinator-summary")).to_have_text(
                    f"Coordinator: {linked_qwen}"
                )

                await compact.evaluate(
                    "(id)=>window.kbSetWorkspaceTeam(id,true)", shared_profile_team
                )
                await expect(qwen_coordinator).to_be_disabled()
                await expect(qwen_coordinator).to_have_attribute(
                    "title",
                    "Several team members use this profile. Select the member in the team view.",
                )
                await expect(linked_worker).to_have_attribute("data-active", "false")
                await qwen_details.click()
                await compact.get_by_role("tab", name="Communication").click()
                await expect(linked_communication).to_contain_text(
                    "Several team members use this profile."
                )
                await expect(linked_communication).not_to_contain_text(
                    f"Received #{linked_message['seq']}"
                )

                await compact.evaluate("window.kbSetWorkspaceTeam(null,true)")
                await expect(linked_communication).to_contain_text(
                    "This KirOS team is not linked to a KiraBridge team."
                )
                await expect(linked_worker).to_have_attribute("data-active", "false")
                await compact.evaluate("window.kbSetWorkspaceTeam('unreadable-fixture-team',true)")
                await expect(linked_communication).to_contain_text("Team status unavailable")
                await expect(
                    compact.locator('.cli-card[data-agent="qwen"] .coordinator')
                ).to_be_disabled()
                await linked_communication.press("Escape")
                await compact.evaluate("window.kbSetWorkspaceTeam(null,false)")
                await expect(compact.locator("#coordinator-summary")).to_have_text(
                    "Solo mode · no team selected"
                )

                for name in ("overview", "terminals", "agents", "keyboard", "doctor", "settings"):
                    assert await compact.evaluate(
                        "(name)=>window.kbShowWorkspace(name,'',false)", name
                    )
                    await expect(compact.locator(f"#{name}")).to_be_visible()
                assert not await compact.evaluate("window.kbShowWorkspace('arbitrary','',false)")
                assert await compact.evaluate("window.kbShowWorkspace('permissions','',true)")
                await expect(compact.locator("#permissions")).to_contain_text("Full access")
                await compact.screenshot(path=str(OUTPUT / "kirabridge-native-compact-en.png"))

                await compact.set_viewport_size({"width": 820, "height": 522})
                assert await compact.evaluate("window.kbShowWorkspace('overview','',false)")
                await compact.locator("#agents-reload").click()
                await expect(compact.locator(".cli-card")).to_have_count(5)
                assert await compact.locator("#overview").evaluate(
                    "e=>e.scrollWidth===e.clientWidth && e.scrollHeight>e.clientHeight"
                )
                open_code = compact.locator('.cli-card[data-agent-id="opencode_preview"]')
                model = open_code.get_by_role("combobox", name="Launch model")
                await expect(model.locator("option")).to_have_text([long_model, "CLI default"])
                await model.select_option("cli-default")
                await compact.locator("#agents-reload").click()
                await expect(compact.locator("#cli-cards")).to_have_attribute("aria-busy", "false")
                await expect(model).to_have_value("cli-default")
                start = open_code.locator(".play")
                await start.scroll_into_view_if_needed()
                await expect(start).to_be_in_viewport()
                await expect(start).to_be_enabled()
                await compact.screenshot(path=str(OUTPUT / "kirabridge-native-820-en.png"))

                claude_compact = compact.locator('.cli-card[data-agent="claude"]')
                await claude_compact.get_by_role(
                    "combobox", name="Execution profile"
                ).select_option("claude_review")
                await expect(claude_compact).to_have_attribute("data-agent-id", "claude_review")
                await expect(claude_compact.locator(".play")).to_be_disabled()
                await expect(
                    claude_compact.get_by_role("combobox", name="Launch model")
                ).to_have_count(0)
                await expect(claude_compact).to_contain_text(
                    "This profile has no supported visible launch"
                )
                await claude_compact.get_by_role(
                    "combobox", name="Execution profile"
                ).select_option("claude")
                await expect(
                    claude_compact.get_by_role("combobox", name="Launch model").locator("option")
                ).to_have_text(["sonnet", "CLI default"])
                await claude_compact.get_by_role("combobox", name="Reasoning effort").select_option(
                    "high"
                )
                await claude_compact.get_by_role("combobox", name="Permissions").select_option(
                    "plan"
                )
                await claude_compact.locator(".play").click()
                await expect(compact.locator("#notice")).to_contain_text("Launch unconfirmed")
                assert launched[-1] == [
                    config.agents["claude"].executable,
                    "--model",
                    "sonnet",
                    "--effort",
                    "high",
                    "--permission-mode",
                    "plan",
                ]
                assert len(launched) == 2

                config.agents.update(
                    copilot=AgentConfig(kind="copilot_cli", executable=stub("copilot")),
                    gemini=AgentConfig(kind="gemini_cli", executable=stub("gemini")),
                    grok=AgentConfig(kind="grok_acp", executable=stub("grok"), model="fixture"),
                )
                services.extend(
                    {"id": family, "active": False, "state": "inactive", "installed": True}
                    for family in ("copilot", "gemini")
                )
                await compact.locator("#agents-reload").click()
                await expect(compact.locator("#cli-cards")).to_have_attribute("aria-busy", "false")
                expected_cards = {
                    "aider",
                    "claude",
                    "codex",
                    "copilot",
                    "gemini",
                    "grok",
                    "opencode",
                    "qwen",
                }
                assert (
                    set(
                        await compact.locator(".cli-card").evaluate_all(
                            "cards => cards.map(card => card.dataset.agent)"
                        )
                    )
                    == expected_cards
                )
                for family in ("copilot", "gemini"):
                    card = compact.locator(f'.cli-card[data-agent="{family}"]')
                    await expect(card).to_contain_text("Launch model follows CLI default")
                    await expect(card.get_by_role("combobox", name="Launch model")).to_have_count(0)
                    await expect(card.locator(".play")).to_be_enabled()
                grok = compact.locator('.cli-card[data-agent="grok"]')
                await expect(grok.locator(".play")).to_be_disabled()
                await expect(grok.locator(".agent-state")).to_have_text("Retired")
                await expect(grok).to_contain_text("This agent has been retired.")
                await expect(
                    compact.locator('.cli-card[data-agent="aider"] .play')
                ).to_be_disabled()

                config.agents["opencode_acp"] = AgentConfig(
                    kind="opencode_acp", executable=opencode, model=long_model
                )

                await compact.locator("#agents-reload").click()
                await expect(compact.locator("#cli-cards")).to_have_attribute("aria-busy", "false")
                await expect(open_code.locator(".play")).to_be_enabled()
                await expect(open_code.get_by_role("combobox", name="Launch model")).to_have_value(
                    "cli-default"
                )
                await open_code.locator(".play").click()
                await expect(compact.locator("#notice")).to_contain_text("Launch unconfirmed")
                assert len(selected_launches) == 1
                selected = selected_launches[0]
                assert selected["launch_profile"]["id"] == "opencode_preview"
                assert selected["launch_profile"]["executable"] == opencode
                assert selected["argv"] == [opencode]

                assert len(launched) == 2

                assert (
                    len(posts) == 2 and posts[0].endswith("/roles") and posts[1].endswith("/action")
                ), posts
                assert not errors, errors
                await browser.close()
            return {
                "status": "passed",
                "screenshot": str(screenshot),
                "window": "1728x1240",
                "native_compact": "592x780",
                "native_overview": "820x522",
                "synthetic_data": True,
                "no_cli_started": True,
                "geometry": geometry,
            }
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, timeout=15)
            bridge.store.close()
            listener.close()


if __name__ == "__main__":
    result = asyncio.run(run())
    print(json.dumps(result, ensure_ascii=False, indent=2))
