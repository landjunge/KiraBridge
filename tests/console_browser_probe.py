"""Real Chrome console probe with isolated server and synthetic recorded tasks.

Uses existing compatible environments: KB_CONSOLE_TEST_PYTHON starts the fixture
server; this interpreter provides Playwright. No packages or services installed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
OUT = (
    ROOT
    / "dist/console-ui-checks"
    / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8])
)
OUT.mkdir(parents=True)


async def wait_message(page, fragment):
    await expect(page.locator("#notice")).to_contain_text(fragment)


async def task_value(context, url, session, identity):
    answer = await context.request.get(
        url + "/api/tasks/" + identity, headers={"Authorization": "Bearer " + session}
    )
    assert answer.status == 200
    return (await answer.json())["task"]


async def approve_from_other_client(context, url, session, identity):
    headers = {
        "Authorization": "Bearer " + session,
        "Origin": url,
        "Content-Type": "application/json",
    }
    details = await context.request.get(url + "/api/tasks/" + identity, headers=headers)
    payload = await details.json()
    answer = await context.request.post(
        url + "/api/tasks/" + identity + "/approve",
        headers=headers,
        data=json.dumps({"request_hash": payload["request_hash"]}),
    )
    assert answer.status == 200


async def run():
    executable = os.environ.get("KB_CONSOLE_TEST_PYTHON")
    if not executable or not Path(executable).is_file():
        raise RuntimeError("Set KB_CONSOLE_TEST_PYTHON to an existing KiraBridge interpreter.")
    with TemporaryDirectory(prefix="kirabridge-console-ui-") as temporary:
        root = Path(temporary).resolve()
        workspace = root / "workspace"
        server = await asyncio.create_subprocess_exec(
            executable,
            str(ROOT / "tests/console_fixture_server.py"),
            str(root),
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdout=subprocess.DEVNULL,
            stderr=(OUT / "fixture.log").open("w"),
        )
        for _ in range(600):
            if (root / "fixture.json").exists():
                break
            if server.returncode is not None:
                raise RuntimeError(
                    "Synthetic console fixture failed; inspect isolated fixture.log."
                )
            await asyncio.sleep(0.05)
        if not (root / "fixture.json").exists():
            server.terminate()
            await asyncio.wait_for(server.wait(), timeout=10)
            raise RuntimeError("Synthetic console fixture did not become ready.")
        fixture = json.loads((root / "fixture.json").read_text())
        url = fixture["url"]
        checks = []
        try:
            async with async_playwright() as play:
                browser = await play.chromium.launch(channel="chrome")
                errors = []
                posts = []
                session = None
                for theme in ("dark", "light"):
                    context = await browser.new_context(
                        color_scheme=theme,
                        reduced_motion="reduce",
                        locale="de-DE",
                        viewport={"width": 1180, "height": 900},
                    )
                    page = await context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))

                    # Keep real login, task listing, detail and decision endpoints. The
                    # surrounding dashboard must not probe host agents or other services.
                    async def isolate(route):
                        path = route.request.url
                        if not path.startswith(url + "/"):
                            return await route.abort()
                        endpoint = path[len(url) :].split("?")[0]
                        if endpoint == "/api/control/status":
                            return await route.fulfill(
                                json={
                                    "bridge": {"dispatcher_active": False},
                                    "settings_loaded": True,
                                    "permissions_consistent": False,
                                    "level": "full",
                                    "services": [],
                                    "team_enabled": False,
                                }
                            )
                        if endpoint.startswith("/api/") and not endpoint.startswith("/api/tasks"):
                            return await route.fulfill(status=503, json={"error": "isolated"})
                        return await route.continue_()

                    await page.route("**/*", isolate)
                    page.set_default_timeout(8000)
                    await page.goto(url)
                    rights = page.locator('[data-view="permissions"]')
                    await rights.click()
                    await expect(page.locator("#permission-detail")).to_contain_text(
                        "unterschiedliche Freigaben"
                    )
                    await expect(page.locator('input[name="permission"]:checked')).to_have_count(0)
                    await wait_message(page, "Nicht angemeldet")
                    cards = page.locator("#approvals .approval")
                    assert await cards.count() == 0
                    if session is None:
                        # Submit the launcher ticket through Chrome and run the real login.js.
                        await page.evaluate(
                            """ticket => {
                            const form=document.createElement("form");
                            form.method="post";form.action="/login";
                            const input=document.createElement("input");
                            input.name="ticket";input.value=ticket;form.append(input);
                            document.body.append(form);form.submit();
                        }""",
                            fixture["ticket"],
                        )
                        await page.wait_for_function(
                            "() => location.pathname==='/' && localStorage['kirabridge.session']"
                        )
                        session = await page.evaluate("localStorage.getItem('kirabridge.session')")
                        assert session and "synthetic-console-browser-key" not in session
                    else:
                        await page.evaluate(
                            "value => localStorage.setItem('kirabridge.session', value)", session
                        )
                        await page.reload()
                    if theme == "dark":
                        # Slow detail responses must survive the 4s polling interval.
                        async def slow_detail(route):
                            await asyncio.sleep(4.3)
                            await route.continue_()

                        await page.route("**/api/tasks/pending-approve", slow_detail)
                    await rights.click()
                    await expect(cards).to_have_count(4 if theme == "dark" else 0, timeout=11000)
                    if theme == "dark":
                        await page.unroute("**/api/tasks/pending-approve", slow_detail)
                        checks.append("slow approval detail survives periodic refresh")
                    headers = {"Authorization": "Bearer " + session}
                    listing = await context.request.get(url + "/api/tasks", headers=headers)
                    data = await listing.json()
                    assert len(data["tasks"]) == 10
                    assert data["approval_modes"] == {"local": "manual", "chatgpt": "automatic"}
                    assert (await task_value(context, url, session, "unknown-task"))[
                        "state"
                    ] == "unknown"
                    assert (await task_value(context, url, session, "completed-agent"))[
                        "state"
                    ] == "completed"
                    await page.locator('.kb-language [data-kb-language="en"]').click()
                    await expect(page.locator("html")).to_have_attribute("lang", "en")
                    await page.screenshot(path=str(OUT / (theme + "-en.png")))
                    if theme == "dark":
                        target = cards.filter(has_text="pending-approve.txt")
                        assert "<img" in await target.inner_text()
                        assert await cards.locator("img").count() == 0
                        assert not await page.evaluate("() => Boolean(window.__consoleInjected)")
                        entered, release = asyncio.Event(), asyncio.Event()

                        async def hold(route, _request=None, *, entered=entered, release=release):
                            posts.append(route.request.post_data_json)
                            entered.set()
                            await release.wait()
                            await route.continue_()

                        await page.route("**/api/tasks/pending-approve/*", hold)
                        approve = target.get_by_role("button", name="Approve", exact=True)
                        await approve.press("Enter")
                        await asyncio.wait_for(entered.wait(), 5)
                        try:
                            await expect(approve).to_be_disabled()
                            await expect(target.get_by_role("button", name="Deny")).to_be_disabled()
                        finally:
                            release.set()
                        await expect(cards).to_have_count(3)
                        assert len(posts) == 1 and set(posts[0]) == {"request_hash"}
                        assert (await task_value(context, url, session, "pending-approve"))[
                            "state"
                        ] == "queued"

                        # A rejected decision leaves the task pending and actionable.
                        async def reject(route):
                            await route.fulfill(status=409, json={"error": "review_conflict"})

                        await page.route("**/api/tasks/pending-deny/approve", reject, times=1)
                        denied = cards.filter(has_text="pending-deny.txt")
                        await denied.get_by_role("button", name="Approve").click()
                        await wait_message(page, "review_conflict")
                        await expect(denied.get_by_role("button", name="Deny")).to_be_enabled()
                        await denied.get_by_role("button", name="Deny").click()
                        await expect(cards).to_have_count(2)
                        assert (await task_value(context, url, session, "pending-deny"))[
                            "state"
                        ] == "cancelled"

                        async def race(route, _request=None, *, context=context, session=session):
                            await approve_from_other_client(context, url, session, "pending-stale")
                            await route.continue_()

                        await page.route("**/api/tasks/pending-stale/approve", race)
                        await (
                            cards.filter(has_text="pending-stale.txt")
                            .get_by_role("button", name="Approve")
                            .click()
                        )
                        await wait_message(page, "state changed")
                        posts.clear()

                        async def accepted_then_disconnected(route):
                            posts.append(route.request.post_data_json)
                            await route.fetch()
                            await route.abort()

                        await page.route(
                            "**/api/tasks/pending-lost/approve", accepted_then_disconnected
                        )
                        await (
                            cards.filter(has_text="pending-lost.txt")
                            .get_by_role("button", name="Approve")
                            .click()
                        )
                        await wait_message(page, "outcome is unknown")
                        await expect(cards).to_have_count(0)
                        async with page.expect_response(url + "/api/tasks"):
                            pass  # Next automatic read-only poll.
                        assert len(posts) == 1 and set(posts[0]) == {"request_hash"}
                        assert (await task_value(context, url, session, "pending-lost"))[
                            "state"
                        ] == "queued"
                        assert fixture["dispatcher_started"] is False and not list(
                            workspace.iterdir()
                        )
                        checks.extend(
                            [
                                "real synthetic approve/deny with exact request hash",
                                "in-flight approve and deny disabled",
                                "stale decision conflict",
                                "lost POST response never repeated",
                                "HTML arguments rendered as inert text",
                                "no dispatcher/agent/clipboard/file execution",
                            ]
                        )
                    await page.set_viewport_size({"width": 440, "height": 760})
                    await page.locator('.kb-language [data-kb-language="de"]').click()
                    await page.reload()
                    await rights.click()
                    await expect(page.locator("html")).to_have_attribute("lang", "de")
                    await expect(page.locator("#approvals")).to_contain_text(
                        "Keine offenen Freigaben"
                    )
                    await page.screenshot(path=str(OUT / (theme + "-small-de.png")))
                    checks.append(
                        theme
                        + ": authenticated DE/EN, approval modes and states via API, small view"
                    )
                    await context.close()
                assert not errors, errors
                version = browser.version
                await browser.close()
        finally:
            server.terminate()
            await asyncio.wait_for(server.wait(), timeout=10)
        return {
            "status": "passed",
            "browser": version,
            "checks": checks,
            "page_errors": errors,
            "scope": (
                "isolated console with synthetic recorded task-state fixtures; "
                "no real agent completion or live runtime acceptance"
            ),
            "assets": {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (ROOT / "src/kirabridge/console_assets").iterdir()
                if p.is_file()
            },
        }


if __name__ == "__main__":
    try:
        result = asyncio.run(run())
    except BaseException as error:
        result = {
            "status": "failed",
            "error_type": type(error).__name__,
            "error": str(error)[:1000],
        }
        (OUT / "checks.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps({**result, "evidence": str(OUT)}))
        raise
    else:
        (OUT / "checks.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps({**result, "evidence": str(OUT)}))
