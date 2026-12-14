"""Run with Playwright against the local console assets and synthetic session observations."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ASSETS = Path(__file__).parents[1] / "src/kirabridge/console_assets"


def probe(browser, native):
    page = browser.new_page(viewport={"width": 670 if native else 360, "height": 900})
    workers = [
        dict(
            cli="codex",
            pane_id=f"terminal:10:ttys00{i}",
            expected_pid=20 + i,
            agent_pid=30 + i,
            state=state,
            assignment="<b>Test</b>" if i else None,
        )
        for i, state in enumerate(["ready", "working", "blocked", "done", "unknown"])
    ]
    snapshot = {"complete": True, "workers": workers + [workers[1]]}
    reads, posts = [], []

    def fixture(route):
        path = urlsplit(route.request.url).path
        if path == "/api/control/workers":
            reads.append(path)
            route.fulfill(json=snapshot, status=200 if snapshot else 503)
        elif path == "/api/control/workers/focus":
            posts.append(route.request.post_data_json)
            route.fulfill(json={"focused": len(posts) == 1})
        elif path in ["/", "/center.js", "/center.css", "/networkpunkt.css", "/family-console.css"]:
            route.fulfill(path=ASSETS / (path.lstrip("/") or "center.html"))
        else:
            route.fulfill(status=503, json={"error": "outside fixture"})

    page.route("**/*", fixture)
    page.goto("http://localhost/" + ("?shell=native" if native else ""))
    cards = page.locator("#worker-cards button")
    expect(cards).to_have_count(5)
    expect(cards.first).to_be_visible()
    expect(cards.locator(".worker-state")).to_have_text(
        ["Bereit", "Arbeitet", "Blockiert", "Fertig", "Unklar"]
    )
    expect(cards.nth(1)).to_contain_text("Auftrag: <b>Test</b>")
    assert cards.locator("b").count() == 0
    assert cards.evaluate_all(
        "cs => cs.every(c => c.scrollWidth <= c.clientWidth && c.scrollHeight <= c.clientHeight)"
    )
    lights = cards.locator(".worker-light")
    animations = "lights => lights.map(n => getComputedStyle(n).animationName)"
    assert lights.evaluate_all(animations) == ["none", "worker-pulse", "none", "none", "none"]
    page.emulate_media(reduced_motion="reduce")
    assert lights.evaluate_all(animations) == ["none"] * 5
    cards.nth(1).click()
    target = {key: workers[1][key] for key in ["pane_id", "expected_pid", "agent_pid", "cli"]}
    assert posts == [target]
    cards.first.press("Enter")
    expect(page.locator("#worker-error")).to_be_visible()
    page.evaluate("""() => {
        document.documentElement.lang = "en";
        window.dispatchEvent(new Event("np-kirabridge-language"));
    }""")
    expect(cards.first).to_contain_text("Ready")
    page.emulate_media(reduced_motion="no-preference")
    workers[1]["state"] = "ready"
    page.evaluate("loadWorkers()")
    expect(cards.nth(1)).to_contain_text("Ready")
    assert lights.evaluate_all(animations) == ["none"] * 5
    workers[1]["state"] = "working"
    page.evaluate("loadWorkers()")
    expect(cards.nth(1)).to_contain_text("Working")
    assert lights.evaluate_all(animations)[1] == "worker-pulse"
    snapshot["workers"] = []
    snapshot["complete"] = False
    # The normal polling tick must refresh the visible section without a manual reload.
    expect(cards.nth(1)).to_be_disabled(timeout=7000)
    expect(cards.nth(1)).to_contain_text("Unknown")
    assert lights.evaluate_all(animations) == ["none"] * 5
    snapshot["workers"] = workers
    snapshot["complete"] = True
    page.evaluate("loadWorkers()")
    expect(cards.nth(1)).to_be_enabled()
    page.evaluate("invalidateWorkers()")
    expect(cards.nth(1)).to_be_disabled()
    assert lights.evaluate_all(animations) == ["none"] * 5
    page.evaluate("showView('settings',true)")
    count = len(reads)
    page.evaluate("loadWorkers()")
    assert len(reads) == count
    snapshot["workers"] = workers[:1]
    page.evaluate("showView('overview',true)")
    expect(cards).to_have_count(1)
    snapshot.clear()
    page.evaluate("loadWorkers()")
    expect(cards.first).to_be_disabled()
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for native in (True, False):
            probe(browser, native)
        browser.close()
        print("Worker cards checked in native and browser layouts")
