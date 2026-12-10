"""Headless Chromium and WebKit check of the console's real layout assets.

Run with Python Playwright and both engines installed. Every request is fulfilled
or aborted in the test context, including requests to the production loopback URL.
"""

import itertools
import json
import mimetypes
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src/kirabridge/console_assets"
ORIGIN = "http://127.0.0.1:8766"
KEY = "kirabridge.family-layout.v1"
NATIVE = (ROOT / "integrations/desktop/tauri/FamilyTauriProductShell.swift").read_text()
SCRIPT = NATIVE.split('private static let consoleLayoutScript = """', 1)[1].split('"""', 1)[0]
PRESENTATION = NATIVE.split('private static let presentationScript = """', 1)[1].split('"""', 1)[0]
PANEL_STATES = tuple(itertools.product((False, True), repeat=2))


def fixture(route):
    address = urlsplit(route.request.url)
    if address.scheme != "http" or address.netloc not in {"127.0.0.1:8766", "127.0.0.1:18766"}:
        route.abort()
        return
    names = {"/", "/other-document"}
    name = "center.html" if address.path in names else address.path.lstrip("/")
    asset = ASSETS / name
    if asset.parent == ASSETS and asset.is_file():
        mime = (
            "text/javascript" if asset.suffix in {".js", ".mjs"} else mimetypes.guess_type(name)[0]
        )
        route.fulfill(path=asset, content_type=mime)
    else:
        route.fulfill(status=404, content_type="application/json", body="{}")


def publish(frame, opened, compact):
    frame.evaluate(
        f"bits => {{ const [left, right, compact] = bits; {SCRIPT} }}", [*opened, compact]
    )


def check_layout(page, visible, compact):
    result = page.evaluate("""
      () => {
        const workspace = document.getElementById('family-workspace');
        const describe = el => {
          const box = el.getBoundingClientRect();
          return {shown: getComputedStyle(el).display !== 'none',
                  x: box.x, y: box.y, width: box.width};
        };
        return [describe(workspace), ...Array.from(workspace.children, describe)];
      }
    """)
    workspace, left, center, right = result
    assert (left["shown"], right["shown"]) == visible, result
    assert center["shown"] and center["width"] > 0, result
    assert (left["width"] > 0) == visible[0], result
    assert (right["width"] > 0) == visible[1], result
    front = left["width"] if visible[0] and not compact else 0
    back = right["width"] if visible[1] and not compact else 0
    assert abs(center["x"] - (workspace["x"] + front)) < 2, result
    assert abs(center["width"] - (workspace["width"] - front - back)) < 2, result
    for panel in (left, right):
        if panel["shown"]:
            assert (panel["y"] != center["y"]) == compact, result


def seed(page, collapsed):
    state = (
        dict(zip(("leftCollapsed", "rightCollapsed"), collapsed, strict=True))
        if collapsed is not None
        else None
    )
    page.evaluate(
        """([key, state]) => state === null
      ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(state))""",
        [KEY, state],
    )
    page.reload()
    return page.evaluate("key => localStorage.getItem(key)", KEY)


def check_tauri(page):
    assert page.locator("#family-showbox-settings").get_attribute("hidden") is not None
    cases = 0
    for outer in (1320, 1000):
        compact = outer <= 1180
        for saved in (None, *PANEL_STATES):
            stored = seed(page, saved)
            for opened in (
                (False, False),
                (True, False),
                (True, True),
                (False, True),
                (False, False),
            ):
                width = outer - min(256 * sum(opened), outer - 480)
                page.set_viewport_size({"width": width, "height": 900})
                publish(page, opened, compact)
                collapsed = saved if saved is not None else (compact, compact)
                visible = tuple(
                    not (hidden or replaced)
                    for hidden, replaced in zip(collapsed, opened, strict=True)
                )
                check_layout(page, visible, compact)
                for side, replaced, shown in zip(("left", "right"), opened, visible, strict=True):
                    for button in page.locator(f'button[data-panel-toggle="{side}"]').all():
                        assert button.is_disabled() == replaced
                        assert button.get_attribute("aria-expanded") == str(shown).lower()
                assert page.evaluate("key => localStorage.getItem(key)", KEY) == stored
                cases += 1
    seed(page, None)
    for viewport, compact in ((1064, False), (744, True), (1064, False)):
        page.set_viewport_size({"width": viewport, "height": 900})
        publish(page, (True, False), compact)
        check_layout(page, (False, not compact), compact)
        assert page.evaluate("key => localStorage.getItem(key)", KEY) is None
        cases += 1
    page.set_viewport_size({"width": 1064, "height": 900})
    seed(page, (False, False))
    publish(page, (True, False), False)
    page.locator('.kb-header-actions button[data-panel-toggle="right"]').click()
    check_layout(page, (False, False), False)
    assert json.loads(page.evaluate("key => localStorage.getItem(key)", KEY)) == {
        "leftCollapsed": False,
        "rightCollapsed": True,
    }
    publish(page, (False, False), False)
    check_layout(page, (True, False), False)
    return cases


def check_browser(page):
    cases = 0
    for width in (1440, 1050, 525):
        compact = width <= 1180
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(ORIGIN)
        assert page.locator("#family-showbox-settings").get_attribute("hidden") is None
        for saved in (None, *PANEL_STATES):
            seed(page, saved)
            visible = (
                tuple(not hidden for hidden in saved)
                if saved is not None
                else (not compact, not compact)
            )
            check_layout(page, visible, compact)
            cases += 1
    page.goto(f"{ORIGIN}/?shell=native")
    check_layout(page, (False, False), True)
    return cases


def check_binding(page):
    for elsewhere in ("http://127.0.0.1:18766/", f"{ORIGIN}/other-document"):
        page.goto(elsewhere)
        publish(page, (True, True), True)
        assert page.locator("html").get_attribute("data-native-family-layout") is None
    page.goto(ORIGIN)
    with page.expect_event(
        "framenavigated", predicate=lambda child: child.url.endswith("/?frame=1")
    ) as navigation:
        page.evaluate("""() => {
          const frame = document.createElement('iframe');
          frame.src = '/?frame=1';
          document.body.append(frame);
        }""")
    frame = navigation.value
    frame.wait_for_load_state()
    publish(frame, (True, True), True)
    assert frame.locator("html").get_attribute("data-native-family-layout") is None


if __name__ == "__main__":
    with sync_playwright() as playwright:
        for name in ("chromium", "webkit"):
            browser = getattr(playwright, name).launch(headless=True)
            try:
                with browser.new_context(service_workers="block") as native:
                    native.route("**/*", fixture)
                    native.add_init_script(
                        """
                      window.webkit = {messageHandlers: {
                        kbTauriFamilyPresentation: {postMessage() {}},
                        kbTauriFamilyDock: {postMessage() {}},
                      }};
                    """
                        + PRESENTATION
                    )
                    page = native.new_page()
                    page.goto(ORIGIN)
                    native_cases = check_tauri(page)
                    check_binding(page)
                with browser.new_context(service_workers="block") as standalone:
                    standalone.route("**/*", fixture)
                    browser_cases = check_browser(standalone.new_page())
                print(
                    json.dumps(
                        {
                            "engine": name,
                            "native_layout_cases": native_cases,
                            "browser_layout_cases": browser_cases,
                            "settings_restore": True,
                            "native_shell": True,
                            "main_frame_origin_and_path": True,
                        }
                    )
                )
            finally:
                browser.close()
