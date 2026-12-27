"""Run with python3 tests/return_channel_browser_probe.py. Synthetic data, no server or login."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ASSETS = Path(__file__).resolve().parents[1] / "src/kirabridge/console_assets"
ORIGIN = "https://console.invalid"
CHANNEL = "/api/control/return-channel"
PAIR = "pair_" + "1" * 32
TARGETS = ["sub_" + digit * 64 for digit in "ab"]


def exercise(browser, platform, shell):
    snapshot = {"platform": platform, "state": "idle"}
    actions = []
    errors = []

    def fixture(route):
        request = route.request
        url = urlsplit(request.url)
        if url.netloc != "console.invalid":
            return route.abort()
        if url.path == CHANNEL:
            if request.method == "POST":
                data = request.post_data_json
                actions.append(data)
                if data["action"] == "connect":
                    snapshot.update(state="pairing", pairing_id=PAIR, targets=[])
                elif data["action"] == "probe":
                    snapshot.update(state="awaiting_receipt", target=data["target"], targets=[])
                elif data["action"] == "confirm":
                    if data["code"] != "01234567":
                        return route.fulfill(status=409, json={"error": "invalid_code"})
                    snapshot.update(state="connected", wake_capable=True)
                elif data["action"] == "disconnect":
                    snapshot.clear()
                    snapshot.update(platform=platform, state="idle")
            return route.fulfill(json=snapshot)
        if url.path.startswith("/api/"):
            return route.fulfill(status=503, json={"error": "fixture_unavailable"})
        asset = ASSETS / (url.path.lstrip("/") or "center.html")
        if asset.parent == ASSETS and asset.is_file():
            if asset.suffix in {".js", ".mjs"}:
                return route.fulfill(path=asset, content_type="application/javascript")
            return route.fulfill(path=asset)
        return route.abort()

    context = browser.new_context(locale="de-DE", service_workers="block")
    try:
        context.route("**/*", fixture)
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(ORIGIN + "/" + shell)
        panel = page.locator("#return-controls")
        status = page.locator("#return-status")
        connect = panel.get_by_role("button", name="Weckruf einrichten")
        cards = page.locator("#voice-cards .voice-card")
        expect(cards).to_have_count(3)
        expect(cards.nth(0)).to_contain_text("ChatGPT · Browser")
        expect(cards.nth(1)).to_contain_text("ChatGPT · Desktop-App")
        web = cards.nth(0).locator("a")
        expect(web).to_have_attribute("href", "https://chatgpt.com/")
        if shell:
            expect(cards.nth(1).locator("a")).to_have_attribute("href", "chatgpt://")
            assert not web.get_attribute("target")
        else:
            expect(web).to_have_attribute("target", "_blank")
            expect(cards.nth(1).locator("a")).to_have_count(0)
        cards.nth(1).get_by_role("button", name="Rückkanal prüfen").click()
        expect(page.locator("#return-guide")).to_be_visible()
        assert not actions
        connect.click()
        prompt = panel.get_by_role("textbox", name="Nachricht für den Zielchat")
        expect(prompt).to_have_value(re.compile(r"kirabridge\.kira\.completion.*" + PAIR))
        expect(prompt).not_to_be_editable()
        expect(panel).to_contain_text("events/subscribe")
        if output := os.environ.get("KB_RETURN_PROBE_OUTPUT"):
            page.locator("#overview-home .family-section").first.screenshot(
                path=Path(output) / f"{platform}.png"
            )
        snapshot.update(
            targets=TARGETS, target_kinds=dict(zip(TARGETS, ["probe", "wake"], strict=True))
        )
        check = page.locator("#return-check")
        check.click()
        expect(prompt).to_have_count(0)
        select = panel.locator("select")
        consent = panel.get_by_role("checkbox")
        send = panel.get_by_role("button", name="Empfangsprobe senden")
        expect(consent).to_be_disabled()
        expect(send).to_be_disabled()
        select.select_option(TARGETS[0])
        expect(panel).to_contain_text("Kein Dauerabo")
        consent.check()
        select.select_option(TARGETS[1])
        expect(consent).not_to_be_checked()
        expect(send).to_be_disabled()
        consent.check()
        send.click()
        expect(status).to_contain_text("Warte auf die Empfangsquittung")
        code = panel.get_by_role("textbox")
        expect(code).to_have_count(0)
        snapshot.update(state="awaiting_code")
        code.fill("12345678")
        confirm = panel.get_by_role("button", name="Empfang bestätigen")
        confirm.click()
        expect(page.locator("#return-error")).to_be_visible()
        expect(status).to_contain_text("Code aus dem Zielchat")
        code.fill("01234567")
        confirm.click()
        expect(status).to_contain_text("Empfang für diesen Zielchat bestätigt")
        expect(panel).to_contain_text("Dauerabo aktiv")
        snapshot.update(state="offline", reason="sender_pulse_missing")
        page.reload()
        expect(status).to_contain_text("Verbindung unterbrochen")
        expect(status).to_contain_text("chat-events")
        snapshot.update(state="connected", wake_capable=True)
        expect(status).to_contain_text("Empfang für diesen Zielchat bestätigt", timeout=10000)
        expect(status).to_contain_text(TARGETS[1][-10:])
        snapshot.update(state="probe_confirmed", wake_capable=False)
        page.reload()
        expect(status).to_contain_text("Kein Dauerabo")
        forget = panel.get_by_role("button", name="Lokale Kopplung lösen")
        forget.click()
        panel.get_by_role("button", name="Abbrechen").click()
        assert len(actions) == 4
        forget.click()
        panel.get_by_role("button", name="Lösen bestätigen").click()
        expect(connect).to_be_visible()
        binding = {"pairing_id": PAIR, "target": TARGETS[1]}
        assert actions == [
            {"action": "connect"},
            {"action": "probe", **binding, "consent": True},
            {"action": "confirm", **binding, "code": "12345678"},
            {"action": "confirm", **binding, "code": "01234567"},
            {"action": "disconnect", "pairing_id": PAIR},
        ], actions
        assert not errors, errors
        print(platform, "synthetic return channel OK")
    finally:
        context.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            exercise(chrome, "macos", "?shell=native")
            exercise(chrome, "debian", "")
        finally:
            chrome.close()
