"""Puts the extension into a folder Chrome can load and tells Chrome which program it may start.
Chrome itself is not touched: loading the extension is the person's own step."""

import base64
import hashlib
import json
import os
import shlex
import sys
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from .. import line, service
from ..kleinanzeigen import Kleinanzeigen
from ..session import overlay_source
from ..store import Refused

NAME = "com.landjunge.kirabridge.atlas"
# On Windows Chrome looks into the registry of the person, not into a folder.
KEYS = (r"Software\Google\Chrome\NativeMessagingHosts",)
HOSTS = {
    "darwin": Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts",
    "linux": Path.home() / ".config/google-chrome/NativeMessagingHosts",
}


def extension_id(manifest: dict) -> str:
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    return "".join(chr(97 + int(c, 16)) for c in digest)


def batch(source: Path, command: list[str], log: Path) -> str:
    """The same for Windows. A percent sign would name a variable there, so it is doubled."""

    def quoted(text) -> str:
        return '"' + str(text).replace("%", "%%") + '"'

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        f'set "PYTHONPATH={str(source).replace("%", "%%")}"',
        'set "PYTHONUTF8=1"',
        f"{' '.join(map(quoted, command))} 2>>{quoted(log)}",
    ]
    return "\r\n".join(lines) + "\r\n"


def set_up(
    home: Path | None = None,
    *,
    hosts: Path | None = None,
    keys: tuple[str, ...] = KEYS,
    base: str = "",
) -> dict:
    home = home or service.folder()
    hosts = home if line.WINDOWS else hosts or HOSTS.get(sys.platform)
    if not hosts:
        raise Refused("system", "Die Chrome-Schablone läuft auf Mac, Windows und Linux.")
    profile = Kleinanzeigen(base) if base else Kleinanzeigen()
    target = home / "chrome-erweiterung"
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for source in resources.files(__package__).joinpath("extension").iterdir():
        (target / source.name).write_bytes(source.read_bytes())
    manifest = json.loads((target / "manifest.json").read_text("utf-8"))
    # Chrome knows hosts, not ports, in this list; the script itself compares both.
    parts = urlsplit(profile.base)
    manifest["host_permissions"] = [f"{parts.scheme}://{parts.hostname}/*"]
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8"
    )
    site = {"base": profile.base, "name": "Kleinanzeigen", "host": profile.host}
    (target / "site.js").write_text(f"globalThis.SITE = {json.dumps(site)}\n", "utf-8")
    (target / "sheet.js").write_text(f"globalThis.__kiraSheet = {overlay_source()}", "utf-8")
    starter = service.starter(home)
    source = Path(__file__).resolve().parents[3]
    python = os.environ.get(service.INTERPRETER) or sys.executable
    command = [python, "-m", __package__ + ".host", "--home", str(home)]
    command += ["--base", base] if base else []
    log = home / "chrome-dienst.log"
    if line.WINDOWS:
        starter.write_bytes(batch(source, command, log).encode())
    else:
        starter.write_text(
            f"#!/bin/sh\nPYTHONPATH={shlex.quote(str(source))} exec {shlex.join(command)} "
            f"2>>{shlex.quote(str(log))}\n",
            "utf-8",
        )
    starter.chmod(0o700)
    hosts.mkdir(parents=True, exist_ok=True)
    entry = hosts / f"{NAME}.json"
    entry.write_text(
        json.dumps(
            {
                "name": NAME,
                "description": "KiraBridge Atlas overlay",
                "path": str(starter),
                "type": "stdio",
                "allowed_origins": [f"chrome-extension://{extension_id(manifest)}/"],
            },
            indent=1,
        ),
        "utf-8",
    )
    if line.WINDOWS:
        import winreg

        for key in keys:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{key}\\{NAME}") as place:
                winreg.SetValueEx(place, "", 0, winreg.REG_SZ, str(entry))
    return {
        "erweiterung": str(target),
        "eintrag": str(entry),
        "naechster_schritt": "In Chrome chrome://extensions öffnen, Entwicklermodus einschalten, "
        "„Entpackte Erweiterung laden“ und diesen Ordner wählen.",
    }


def is_set_up(home: Path) -> bool:
    return service.starter(home).exists()
