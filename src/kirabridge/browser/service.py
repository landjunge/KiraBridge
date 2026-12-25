"""The process that owns the browser. KiraBridge and the command line talk to it through a private
socket, so the browser stays open between calls and a crash of it never touches KiraBridge."""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from kirabridge import paths

LIMIT = 8 * 1024 * 1024
INTERPRETER = "KIRABRIDGE_BROWSER_PYTHON"


def folder() -> Path:
    return paths.data_dir() / "browser"


def socket_path(home: Path, where: str = "eigen") -> Path:
    # A socket's path may hold about 100 characters; the data folder is often longer.
    name = hashlib.sha256(f"{os.getuid()}:{home}:{where}".encode()).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"kirabridge-browser-{name}.sock"


async def serve(home: Path, *, base: str = "", headless: bool = False) -> None:
    from . import cards
    from .kleinanzeigen import Kleinanzeigen

    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    profile = Kleinanzeigen(base) if base else Kleinanzeigen()
    desk = cards.Desk(home, profile=profile, headless=headless)
    await offer(desk, socket_path(home), asyncio.Event())


async def offer(desk, path: Path, stop: asyncio.Event, *, lead: bool = True) -> None:
    """Answers cards on the socket until told to stop. ``lead``: this one watches the inbox."""
    from . import cards

    async def answer(reader, writer):
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError, ValueError):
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
        writer.close()

    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    old = os.umask(0o177)
    try:
        server = await asyncio.start_unix_server(answer, str(path), limit=LIMIT)
    finally:
        os.umask(old)
    for number in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(number, stop.set)
    other = None if lead else socket_path(desk.folder)
    watching = asyncio.create_task(cards.watch(desk, other))
    try:
        async with server:
            await stop.wait()
    finally:
        watching.cancel()
        await desk.browser.stop()
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


async def _send(path: Path, request: dict, seconds: float) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(path), limit=LIMIT)
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), seconds)
        if not line:
            raise ConnectionResetError
        return json.loads(line)
    finally:
        writer.close()


async def _wake_chrome(path: Path) -> bool:
    """Starts the installed Chrome as a click on its icon would; the extension then connects."""
    command = (
        ["/usr/bin/open", "-a", "Google Chrome"] if sys.platform == "darwin" else ["google-chrome"]
    )
    with contextlib.suppress(OSError):
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: ASYNC220
        for _ in range(150):
            if path.exists():
                return True
            await asyncio.sleep(0.1)
    return False


async def call(
    card: str,
    params: dict | None = None,
    *,
    home: Path | None = None,
    roots: list | None = None,
    seconds: float = 120,
    options: tuple = (),
    where: str = "",
) -> dict:
    """One card through the running service; starts it when there is none."""
    if sys.platform == "win32":
        return {
            "ok": False,
            "fehler": "system",
            "hinweis": "Der KiraBridge-Browser läuft auf Mac und Linux.",
        }
    home = home or folder()
    where = where or ("chrome" if (home / "chrome-start.sh").exists() else "eigen")
    path = socket_path(home, where)
    request = {"karte": card, "angaben": params or {}, "ordner": roots}
    try:
        reader, writer = await asyncio.open_unix_connection(str(path))
        writer.close()
    except OSError:
        if card == "dienst.beenden":
            return {"ok": True, "beendet": True, "hinweis": "Lief nicht."}
        if where == "chrome":
            if card != "browser.oeffnen" or not await _wake_chrome(path):
                return {
                    "ok": False,
                    "karte": card,
                    "fehler": "chrome_nicht_verbunden",
                    "hinweis": "Chrome ist zu oder die Erweiterung „Atlas-Schablone“ nicht "
                    "geladen. browser.oeffnen startet Chrome.",
                }
            return await _send(path, request, seconds)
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
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
            )
        for _ in range(100):
            if path.exists():
                break
            if process.poll() is not None:
                return {
                    "ok": False,
                    "fehler": "dienst_startet_nicht",
                    "hinweis": f"Einzelheiten in {home / 'dienst.log'}.",
                }
            await asyncio.sleep(0.1)
    try:
        return await _send(path, request, seconds)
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
