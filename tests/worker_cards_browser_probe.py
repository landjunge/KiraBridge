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
            generation=f"{i:064x}",
            state=state,
            assignment="<b>Test</b>" if i else None,
        )
        for i, state in enumerate(["ready", "working", "blocked", "done", "unknown"])
    ]
    snapshot = {"complete": True, "workers": workers + [workers[1]]}
    reads, posts, connections = [], [], []

    def fixture(route):
        path = urlsplit(route.request.url).path
        if path == "/api/control/connections":
            connections.append(path)
            route.fulfill(json={"checks": []})
        elif path == "/api/control/workers":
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
        ["Bereit", "Arbeitet", "Blockiert", "Fertig", "Zustand nicht erkannt"]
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
    target = {
        key: workers[1][key]
        for key in ["pane_id", "expected_pid", "agent_pid", "cli", "generation"]
    }
    page.wait_for_function("!workerFocusPending")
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
    cards.nth(1).focus()
    page.evaluate("""() => {
        window.originalWorker = document.activeElement;
        window.workerBlurs = 0;
        originalWorker.addEventListener("blur", () => workerBlurs++);
    }""")
    snapshot["workers"] = []
    snapshot["complete"] = False
    # Automatic sweeps leave an idle gap, rather than following every 4s tick.
    reads_before = len(reads)
    page.wait_for_timeout(4500)
    assert len(reads) == reads_before
    # The normal polling tick must still refresh without a manual reload.
    expect(cards.nth(1)).to_contain_text("Status unconfirmed", timeout=16000)
    assert page.evaluate("workerRetry") == 24000
    # A proven session stays reachable; the server checks its generation on the click.
    expect(cards.nth(1)).to_be_enabled()
    expect(cards.nth(1)).to_contain_text("Working")
    expect(cards.nth(1)).to_contain_text("<b>Test</b>")
    expect(cards.nth(1)).to_be_focused()
    cards.nth(1).press("Enter")
    page.wait_for_function("!workerFocusPending")
    assert len(posts) == 3
    expect(page.locator("#worker-error")).to_be_visible()
    assert lights.evaluate_all(animations) == ["none"] * 5
    snapshot["workers"] = workers
    snapshot["complete"] = True
    page.evaluate("loadWorkers()")
    expect(cards.nth(1)).to_be_enabled()
    snapshot["workers"] = [workers[0]]
    page.evaluate("loadWorkers()")
    expect(cards).to_have_count(5)
    expect(cards.first).to_be_enabled()
    expect(cards.nth(1)).to_contain_text("Status unconfirmed")
    snapshot["workers"] = [workers[0], dict(workers[1], state="unknown", assignment=None)]
    page.evaluate("loadWorkers()")
    # A proven session whose screen is unreadable says so and stays confirmed.
    expect(cards.nth(1)).to_contain_text("State not recognised")
    expect(cards.nth(1)).to_contain_text("Confirmed")
    expect(cards.nth(1)).to_contain_text("<b>Test</b>")
    snapshot["workers"] = workers
    page.evaluate("loadWorkers()")
    expect(cards.nth(1)).to_be_enabled()
    page.evaluate("invalidateWorkers()")
    expect(cards.nth(1)).to_contain_text("Status unconfirmed")
    assert lights.evaluate_all(animations) == ["none"] * 5
    page.evaluate("workerVisibilityChanged()")
    expect(cards.nth(1)).to_be_enabled()
    assert page.evaluate("originalWorker === document.activeElement && workerBlurs === 0")
    assert len(posts) == 3
    page.evaluate("showView('settings',true)")
    count = len(reads)
    connection_count = len(connections)
    page.evaluate("refresh()")
    assert len(connections) == connection_count
    page.evaluate("loadWorkers()")
    assert len(reads) == count
    snapshot["workers"] = workers[:1]
    snapshot["ended"] = [worker["agent_pid"] for worker in workers[1:]]
    page.evaluate("showView('overview',true)")
    expect(cards).to_have_count(1)
    snapshot.clear()
    page.evaluate("loadWorkers()")
    expect(cards.first).to_contain_text("Status unconfirmed")
    # Same numeric PID, different kernel birth: never inherit focus or assignment.
    page.evaluate("""() => {
        const first = {agent_pid: 999, expected_pid: 77, pane_id: "terminal:1:ttys009",
                       cli: "codex", state: "working", generation: "A", assignment: "old"};
        const show = item => { reconcileWorkers({workers:[item]}); renderWorkers(); };
        show(first);
        const card = workerCards.get(999).card;
        card.focus();
        show({...first, state:"unknown", generation:null, assignment:null});
        if(document.activeElement !== card || !card.textContent.includes("old") ||
           card.dataset.state !== "unknown") throw Error("unconfirmed generation");
        show({...first, state:"unknown", generation:"B", assignment:null});
        const replacement = workerCards.get(999).card;
        if(card.isConnected || document.activeElement === replacement ||
           replacement.textContent.includes("old")) throw Error("PID reuse");
    }""")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for native in (True, False):
            probe(browser, native)
        browser.close()
        print("Worker cards checked in native and browser layouts")
