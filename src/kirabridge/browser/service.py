"""The process that owns the browser. KiraBridge and the command line talk to it through a private
socket, so the browser stays open between calls and a crash of it never touches KiraBridge."""

import argparse
import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from kirabridge import paths

from . import line

INTERPRETER = "KIRABRIDGE_BROWSER_PYTHON"


def folder() -> Path:
    return paths.data_dir() / "browser"


def starter(home: Path) -> Path:
    """What Chrome starts. That it is there tells that Chrome was set up."""
    return home / ("chrome-start.cmd" if line.WINDOWS else "chrome-start.sh")


def destination(home: Path, where: str) -> str:
    return where or ("chrome" if starter(home).exists() else "eigen")


async def serve(home: Path, *, base: str = "", headless: bool = False) -> None:
    from . import cards
    from .kleinanzeigen import Kleinanzeigen

    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    profile = Kleinanzeigen(base) if base else Kleinanzeigen()
    desk = cards.Desk(home, profile=profile, headless=headless)
    await offer(desk, line.address(home), asyncio.Event())


async def offer(desk, at, stop: asyncio.Event, *, lead: bool = True) -> None:
    """Answers cards on the socket until told to stop. ``lead``: this one watches the inbox."""
    from . import cards

    async def answer(reader, writer):
        with contextlib.suppress(OSError, asyncio.IncompleteReadError, ValueError):
            request = json.loads(await reader.readline())
            if request.get("karte") == "dienst.beenden":
                reply = {"ok": True, "beendet": True}
                stop.set()
            else:
                roots = request.get("ordner")

                def allowed(path):
                    from .store import Refused

                    real = Path(path).resolve()
                    if roots is not None and not any(real.is_relative_to(r) for r in roots):
                        raise Refused("pfad_nicht_erlaubt", f"Kein Zugriff auf {path}.")

                reply = await desk.run(
                    request["karte"], request.get("angaben"), allowed_path=allowed
                )
            writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
            if line.WINDOWS:  # until the caller has read it and hangs up
                await asyncio.wait_for(reader.read(), 5)
        writer.close()

    if line.WINDOWS:  # ends by "dienst.beenden", or with Chrome
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    else:
        for number in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(number, stop.set)
    other = None if lead else line.address(desk.folder)
    watching = asyncio.create_task(cards.watch(desk, other))
    try:
        async with line.offer(answer, at):
            await stop.wait()
    finally:
        watching.cancel()
        await desk.browser.stop()


async def _send(at, request: dict, seconds: float) -> dict:
    return json.loads(await line.ask(at, json.dumps(request).encode(), seconds))


def chrome_command() -> list[str]:
    if sys.platform == "darwin":
        return ["/usr/bin/open", "-a", "Google Chrome"]
    if not line.WINDOWS:
        return ["google-chrome"]
    import winreg

    # Where Windows itself looks when somebody starts "chrome".
    where = r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        with contextlib.suppress(OSError):
            return [winreg.QueryValue(root, where).strip('"')]
    return ["chrome.exe"]


async def _wake_chrome(at) -> bool:
    """Starts the installed Chrome as a click on its icon would; the extension then connects."""
    with contextlib.suppress(OSError):
        subprocess.Popen(  # noqa: ASYNC220 - Chrome belongs to the person and stays
            chrome_command(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        for _ in range(150):
            if line.offered(at):
                return True
            await asyncio.sleep(0.1)
    return False


async def _alive(at) -> bool:
    """A socket file may be left over from a service that ended badly; a pipe never is."""
    if line.WINDOWS:
        return True
    try:
        _, writer = await asyncio.open_unix_connection(str(at))
        writer.close()
        return True
    except OSError:
        return False


async def alone(card: str, params: dict | None, home: Path, seconds: float) -> dict:
    """A card that needs no browser runs right here, also while Chrome is closed."""
    from . import cards

    try:
        return await asyncio.wait_for(cards.Desk(home).run(card, params), seconds)
    except TimeoutError:
        return {
            "ok": False,
            "fehler": "unbestaetigt",
            "karte": card,
            "hinweis": "Keine Antwort in der Zeit. Erst nachsehen, nicht blind wiederholen.",
        }


async def call(
    card: str,
    params: dict | None = None,
    *,
    home: Path | None = None,
    roots: list | None = None,
    seconds: float = 120,
    options: tuple = (),
    where: str = "",
    principal: str | None = None,
) -> dict:
    """One card through the running service; starts it when there is none."""
    home = home or folder()
    from .cards import without_browser

    if without_browser(card):
        if card != "angebote.suchen" or principal is None:
            return await alone(card, params, home, seconds)
        from . import marketradar

        supplied = params or {}
        opt = str(supplied.get("marktradar", "")).strip().casefold()
        if opt not in ("", "ja"):
            return await alone(card, params, home, seconds)
        connection, unavailable = marketradar.configuration(home, principal)
        if connection:
            params = {**supplied, "marktradar": "ja"}
        result = await alone(card, params, home, seconds)
        if result.get("ok") is not True:
            return result
        result["market_radar"] = (
            await marketradar.complete(result, connection) if connection else {"state": unavailable}
        )
        status = result["market_radar"]["state"]
        if status == "imported":
            result["bewertung"] = (
                "MarketRadar hat die strukturierten LapStore-Angebote bewertet und den "
                "Import quittiert. Unbekannte Funktionen und fehlende Verkaufsbelege bleiben "
                "offen. preisvergleich vergleicht weiterhin nur diese Suchantwort."
            )
        elif status == "no_importable_rows":
            result["bewertung"] = "MarketRadar erreichbar, aber keine importierbare Angebotszeile. "
        else:
            result["bewertung"] = (
                "MarketRadar-Verbindung oder Import nicht bestätigt. Nur die Angebote dieser "
                "Antwort vergleichen; kein Marktwert und kein vollständiger Suchtreffer ableitbar."
            )
        return result
    where = destination(home, where)
    at = line.address(home, where)
    request = {"karte": card, "angaben": params or {}, "ordner": roots}
    if not line.offered(at) or not await _alive(at):
        if card == "dienst.beenden":
            return {"ok": True, "beendet": True, "hinweis": "Lief nicht."}
        if where == "chrome":
            if card != "browser.oeffnen" or not await _wake_chrome(at):
                return {
                    "ok": False,
                    "karte": card,
                    "fehler": "chrome_nicht_verbunden",
                    "hinweis": "Chrome ist zu oder die Erweiterung „Atlas-Schablone“ nicht "
                    "geladen. browser.oeffnen startet Chrome.",
                }
            return await _send(at, request, seconds)
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(home / "dienst.log", "ab") as log:  # noqa: ASYNC230 - one short local open
            process = subprocess.Popen(  # noqa: ASYNC220 - detached on purpose
                [
                    os.environ.get(INTERPRETER) or sys.executable,
                    "-m",
                    "kirabridge.browser.service",
                    "--home",
                    str(home),
                    *options,
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                # No window of its own, and it outlives the caller.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
            )
        for _ in range(100):
            if line.offered(at):
                break
            if process.poll() is not None:
                return {
                    "ok": False,
                    "fehler": "dienst_startet_nicht",
                    "hinweis": f"Einzelheiten in {home / 'dienst.log'}.",
                }
            await asyncio.sleep(0.1)
    try:
        return await _send(at, request, seconds)
    except TimeoutError:
        return {
            "ok": False,
            "fehler": "unbestaetigt",
            "karte": card,
            "hinweis": "Keine Antwort in der Zeit. Erst browser.stand ansehen, nicht wiederholen.",
        }
    except (OSError, ValueError):
        return {
            "ok": False,
            "fehler": "dienst_weg",
            "karte": card,
            "hinweis": "Verbindung zum Browser-Dienst abgebrochen. Erst nachsehen, dann neu.",
        }


def main() -> None:
    parser = argparse.ArgumentParser(prog="kirabridge.browser.service")
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--base", default="", help="another address of the site, for tests")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    asyncio.run(serve(args.home, base=args.base, headless=args.headless))


if __name__ == "__main__":
    main()
