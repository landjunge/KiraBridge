"""On a real Windows desktop: windows, focus and places, checked with Windows itself and never
with the answers of the cards. Another program stands for what the person is doing meanwhile."""

import asyncio
import contextlib
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("needs a Windows desktop", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).parent))
from test_browser_cards import AD, needs_browser
from test_chrome_overlay import SCALE, chrome, new_draft  # noqa: F401 - the fixture

from kirabridge.browser import line
from kirabridge.browser.native import FRAME
from kirabridge.platform_adapters.windows.windows import WindowsWindows

pytestmark = [
    needs_browser,
    pytest.mark.skipif("KIRABRIDGE_TEST_HEADED" not in os.environ, reason="needs visible windows"),
]
KEPT = os.environ.get("KIRABRIDGE_TEST_EVIDENCE")
OTHER = """
import os, sys, tkinter
root = tkinter.Tk(); root.title('Brief der Person'); root.geometry('700x500+60+60')
text = tkinter.Text(root, font=('Segoe UI', 16)); text.pack(fill='both', expand=True)
def keep(_=None):
    open(sys.argv[1], 'w', encoding='utf-8').write(text.get('1.0', 'end-1c'))
def rise():  # as if picked in the taskbar; the focus comes with the click on it
    if os.path.exists(sys.argv[1] + '.vor'):
        root.attributes('-topmost', True); root.update(); root.attributes('-topmost', False)
        os.remove(sys.argv[1] + '.vor')
    root.after(50, rise)
text.bind('<KeyRelease>', keep); root.after(200, lambda: (keep(), rise()))
root.mainloop()
"""


def note(name: str, **facts) -> None:
    if KEPT:
        with open(Path(KEPT, "beobachtet.jsonl"), "a", encoding="utf-8") as file:
            file.write(json.dumps({"was": name, **facts}, ensure_ascii=False) + "\n")


def picture(name: str) -> None:
    if not KEPT:
        return
    script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
        "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($i);"
        "$g.CopyFromScreen($b.Left,$b.Top,0,0,$i.Size);$i.Save($env:KB_FILE)"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "KB_FILE": str(Path(KEPT, f"{name}.png"))},
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=60,
        check=False,
    )


def windows(title: str = "", kind: str = "") -> list[dict]:
    return [
        w
        for w in WindowsWindows().list(limit=64)["windows"]
        if title in w["title"] and kind in w["class_name"]
    ]


def front() -> str:
    return next((w["title"] for w in windows() if w["foreground"]), "")


@contextlib.contextmanager
def real_pixels():
    with WindowsWindows().api.physical_coordinates():
        yield ctypes.windll.user32


def click(x: float, y: float) -> None:
    """The person's mouse, not an event made in the page."""
    with real_pixels() as user:
        user.SetCursorPos(round(x), round(y))
        time.sleep(0.15)
        user.mouse_event(2, 0, 0, 0, 0)
        time.sleep(0.05)
        user.mouse_event(4, 0, 0, 0, 0)


def type_letters(text: str) -> None:
    for letter in text.upper():
        ctypes.windll.user32.keybd_event(ord(letter), 0, 0, 0)
        ctypes.windll.user32.keybd_event(ord(letter), 0, 2, 0)
        time.sleep(0.03)


@pytest.fixture
async def letter(tmp_path):
    """Another program with its own window, in which the person is just writing."""
    kept = tmp_path / "brief.txt"
    process = subprocess.Popen([sys.executable, "-c", OTHER, str(kept)])  # noqa: ASYNC220
    for _ in range(100):
        if kept.exists() and windows("Brief der Person"):
            break
        await asyncio.sleep(0.1)
    (window,) = windows("Brief der Person")

    class Letter:
        def take(self):
            wish = Path(f"{kept}.vor")
            wish.touch()
            while wish.exists():
                time.sleep(0.05)
            at = window["rect"]
            click(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
            time.sleep(0.3)
            assert front() == "Brief der Person"

        def text(self):
            time.sleep(0.3)
            return kept.read_text("utf-8")

    yield Letter()
    process.kill()
    process.wait()


def of_browser() -> dict:
    (window,) = [w for w in windows("Anzeige", FRAME) if "KiraBridge" not in w["title"]]
    return window


async def ready(chrome):  # noqa: F811
    await chrome.page.evaluate("() => { document.title = 'Anzeige aufgeben' }")
    await chrome.cookies_away()
    await chrome.switch(True)
    await chrome.ok("browser.sehen")


async def test_the_work_leaves_the_persons_focus_alone(chrome, letter, tmp_path):  # noqa: F811
    await ready(chrome)
    seen, on = [], True

    async def watch():
        while on:
            seen.append(front())
            await asyncio.sleep(0.05)

    for state in ("normal", "minimiert"):
        set_ = await chrome.ok("browser.fenster", aktion=state)
        assert set_["erreicht"] and of_browser()["minimized"] == (state == "minimiert"), set_
        letter.take()
        seen.clear()
        on, watching = True, asyncio.create_task(watch())
        key = await new_draft(chrome, tmp_path, titel=f"Plattenspieler {state}")
        begun = time.monotonic()
        filling = asyncio.create_task(chrome.ok("anzeige.ausfuellen", entwurf=key))
        await asyncio.sleep(1)
        type_letters("abc")
        filled = await filling
        on = False
        await watching
        assert filled["offen"] == {} and set(filled["ausgefuellt"]) == {*AD, "fotos"}, filled
        assert await chrome.page.input_value("#t") == f"Plattenspieler {state}"
        assert set(seen) == {"Brief der Person"}, set(seen)
        took = round(time.monotonic() - begun, 1)
        note("Formular im Hintergrund", fenster=state, sekunden=took, blicke=len(seen))
        picture(f"hintergrund-{state}")
    assert letter.text() == "abcabc"


async def test_window_states_and_places_as_windows_sees_them(chrome):  # noqa: F811
    await ready(chrome)
    for state in ("maximiert", "minimiert", "normal", "minimiert", "maximiert", "normal"):
        reply = await chrome.ok("browser.fenster", aktion=state)
        real = of_browser()
        told = (real["minimized"], real["maximized"] and not real["minimized"])
        assert reply["erreicht"] and reply["zustand"] == state, reply
        assert told == (state == "minimiert", state == "maximiert")
    reply = await chrome.ok("browser.fenster", lage={"x": 20, "y": 10, "breite": 640, "hoehe": 440})
    assert reply["erreicht"], reply
    system = ctypes.windll.user32.GetDpiForWindow(int(of_browser()["target"]["hwnd"])) / 96
    scale = float(SCALE or system)
    real = of_browser()["rect"]
    wanted = {"x": 20, "y": 10, "width": 640, "height": 440}
    assert all(abs(real[k] - v * scale) <= 3 for k, v in wanted.items()), (real, scale)
    note("Fenster verschoben", windows=real, skalierung=scale)
    await chrome.refused("angaben_falsch", "browser.fenster", lage={"breite": 10})


async def test_to_the_front_is_told_as_it_is(chrome, letter):  # noqa: F811
    await ready(chrome)
    for state in ("normal", "minimiert"):
        await chrome.ok("browser.fenster", aktion=state)
        letter.take()
        reply = await chrome.ok("browser.fenster", aktion="vorn")
        await asyncio.sleep(0.3)
        real = of_browser()
        assert not real["minimized"] and reply["vorn"] == real["foreground"], (reply, front())
        assert reply["sichtbar"] and reply["erreicht"], reply
        assert reply["vorn"] or "Tastatur" in reply["hinweis"]
        note("Nach vorn", vorher=state, fokus=reply["vorn"], sichtbar=reply["sichtbar"])
        picture(f"vorn-aus-{state}")


async def test_a_release_is_seen_and_clicked_by_hand(chrome, letter):  # noqa: F811
    await ready(chrome)
    letter.take()
    asked = await chrome.ok("anzeigen.reservieren", anzeige="300001")
    page = await chrome.release_page()
    (window,) = windows("KiraBridge: Anzeige reservieren", FRAME)
    note("Freigabe", vorn=window["foreground"], hinweis=asked["hinweis"])
    assert "hinter anderen" not in asked["hinweis"]
    picture("freigabe")
    assert chrome.site.actions == []
    # The real mouse on the real button, at the place Windows gives.
    box = await page.evaluate(
        "() => { const r = document.querySelector('#ja').getBoundingClientRect();"
        " return [r.x + r.width / 2, r.y + r.height / 2, devicePixelRatio,"
        " innerHeight - r.bottom] }"
    )
    assert box[3] >= 0, box  # the buttons are in view without scrolling, on every screen
    user = ctypes.windll.user32
    user.FindWindowExW.restype = ctypes.c_void_p
    child = user.FindWindowExW(
        ctypes.c_void_p(int(window["target"]["hwnd"])), None, "Chrome_RenderWidgetHostHWND", None
    )
    from ctypes import wintypes

    rect = wintypes.RECT()
    with real_pixels():
        user.GetWindowRect(ctypes.c_void_p(child), ctypes.byref(rect))
    click(rect.left + box[0] * box[2], rect.top + box[1] * box[2])
    for _ in range(100):
        state = await chrome.card("freigabe.stand", freigabe=asked["freigabe"])
        if state["zustand"] not in ("wartet", "laeuft"):
            break
        await asyncio.sleep(0.15)
    assert state["ergebnis"]["zustand"] == "reserviert", state
    assert chrome.site.actions == [("reservieren", "300001")]


async def test_a_place_in_the_answer_is_where_the_control_is(chrome):  # noqa: F811
    await ready(chrome)
    await chrome.page.evaluate(
        "() => addEventListener('click', e => { window.hit = [e.isTrusted, e.target.id,"
        " e.clientX, e.clientY, innerWidth, innerHeight, scrollY] }, true)"
    )
    worker = chrome.context.service_workers[0]
    zoom = (
        "async z => { const t = (await chrome.tabs.query({})).find(t => t.title === 'Anzeige"
        " aufgeben'); await chrome.tabs.setZoom(t.id, z) }"
    )
    for state, factor in (("normal", 1), ("maximiert", 1), ("normal", 1.25)):
        await worker.evaluate(zoom, factor)
        await chrome.ok("browser.fenster", aktion=state)
        await chrome.ok("browser.fenster", aktion="vorn")
        await chrome.page.evaluate("() => scrollTo(0, 60)")
        await chrome.ok("schablone.erfassen")
        answer = await chrome.ok("schablone.karte", suche="titel")
        assert answer["abgleich"]["sicher"] in ("gemessen", "berechnet"), answer["abgleich"]
        frame = of_browser()["rect"]
        own = {"x": "x", "y": "y", "breite": "width", "hoehe": "height"}
        same = await chrome.ok(
            "schablone.karte", suche="titel", fenster={k: frame[n] for k, n in own.items()}
        )
        assert same["abgleich"]["window_service"] == "stimmt überein"
        (title,) = [e for e in answer["elemente"] if e["id"].startswith("feld.titel")]
        await chrome.page.evaluate("() => { window.hit = null }")
        click(*title["bildschirm"])
        await asyncio.sleep(0.3)
        hit = await chrome.page.evaluate("() => window.hit")
        if not hit or hit[:2] != [True, "t"]:
            picture("klick-daneben")
            note("Klick daneben", fenster=state, zoom=factor, getroffen=hit, **title)
            note("Lage dabei", vorher=answer["abgleich"], nachher=of_browser())
            pytest.fail(f"{state} {factor}: {hit} {title['bildschirm']} {title['seite']}")
        note(
            "Echter Klick auf „Titel“",
            fenster=state,
            zoom=factor,
            punkt=title["bildschirm"],
            lage=answer["abgleich"]["sicher"],
        )
        await asyncio.sleep(1.3)
    picture("klick-zoom-125")
    await chrome.ok("browser.fenster", aktion="minimiert")
    answer = await chrome.ok("schablone.karte", suche="titel")
    assert answer["abgleich"]["sicher"] == "unbekannt" and "bildschirm" not in answer["elemente"][0]


async def test_the_command_line_with_every_kind_of_letter(chrome):  # noqa: F811
    await ready(chrome)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    # The command line asks in the person's own folder: here the one of the test.
    code = (
        "import sys; from pathlib import Path; from kirabridge.browser import service;"
        "folder = Path(sys.argv.pop(1)); service.folder = lambda: folder;"
        "from kirabridge.cli import main; main()"
    )

    def run(card, params):
        done = subprocess.run(
            [sys.executable, "-c", code, str(chrome.home), "browser", "--in", "chrome", card, "-"],
            input=json.dumps(params, ensure_ascii=False).encode(),
            capture_output=True,
            env=env,
            timeout=90,
            check=False,
        )
        assert done.returncode == 0, (done.stdout, done.stderr)
        return json.loads(done.stdout.decode("utf-8"))

    title = "Größe 38 – Łódź „neu“ 😀"
    made = await asyncio.to_thread(run, "entwurf.anlegen", {"titel": title})
    read = await asyncio.to_thread(run, "entwurf.lesen", {"entwurf": made["entwurf"]})
    assert title in json.dumps(read, ensure_ascii=False)


def test_the_line_is_not_open_to_others():
    """Only its owner may write to the pipe, so nobody else can ask anything."""

    async def ask():
        async def answer(reader, writer):
            writer.write(await reader.readline())
            writer.close()

        at = line.address(Path("C:/kirabridge-test"), "eigen")
        assert not line.offered(at)
        async with line.offer(answer, at):
            assert line.offered(at)
            assert await line.ask(at, b"x" * 3_000_000, 20) == b"x" * 3_000_000 + b"\n"
            with pytest.raises(OSError):  # the name is taken: nobody can slip in beside it
                async with line.offer(answer, at):
                    pass
            script = (
                "$p=New-Object IO.Pipes.NamedPipeClientStream('.',$env:KB_PIPE,'InOut');"
                "$p.Connect(3000);$p.GetAccessControl().Access|ForEach-Object{"
                '"$($_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]))'
                '=$([int]$_.PipeAccessRights)"}'
            )
            done = await asyncio.to_thread(
                subprocess.run,
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                env={**os.environ, "KB_PIPE": at.removeprefix(line.PIPES)},
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            rights = dict(r.split("=") for r in done.stdout.split())
            note("Rechte an der Leitung", rechte=rights)
            assert rights, done.stderr
            for everyone in ("S-1-1-0", "S-1-5-7", "S-1-5-11", "S-1-5-32-545"):
                assert not int(rights.get(everyone, 0)) & 2  # FILE_WRITE_DATA

    asyncio.run(ask())
