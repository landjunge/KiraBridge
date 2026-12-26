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

from .. import service
from ..kleinanzeigen import Kleinanzeigen
from ..session import overlay_source
from ..store import Refused

NAME = "com.landjunge.kirabridge.atlas"
HOSTS = {
    "darwin": Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts",
    "linux": Path.home() / ".config/google-chrome/NativeMessagingHosts",
}


def extension_id(manifest: dict) -> str:
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    return "".join(chr(97 + int(c, 16)) for c in digest)


def set_up(home: Path | None = None, *, hosts: Path | None = None, base: str = "") -> dict:
    hosts = hosts or HOSTS.get(sys.platform)
    if not hosts:
        raise Refused("system", "Die Chrome-Schablone läuft bisher auf Mac und Linux.")
    home = home or service.folder()
    profile = Kleinanzeigen(base) if base else Kleinanzeigen()
    target = home / "chrome-erweiterung"
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for source in resources.files(__package__).joinpath("extension").iterdir():
        (target / source.name).write_bytes(source.read_bytes())
    manifest = json.loads((target / "manifest.json").read_text("utf-8"))
    # Chrome knows hosts, not ports, in this list; the script itself compares both.
    parts = urlsplit(profile.base)
    manifest["host_permissions"] = [f"{parts.scheme}://{parts.hostname}/*"]
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    site = {"base": profile.base, "name": "Kleinanzeigen", "host": profile.host}
    (target / "site.js").write_text(f"globalThis.SITE = {json.dumps(site)}\n", "utf-8")
    (target / "sheet.js").write_text(f"globalThis.__kiraSheet = {overlay_source()}", "utf-8")
    starter = home / "chrome-start.sh"
    source = Path(__file__).resolve().parents[3]
    python = os.environ.get(service.INTERPRETER) or sys.executable
    command = [python, "-m", __package__ + ".host", "--home", str(home)]
    command += ["--base", base] if base else []
    log = shlex.quote(str(home / "chrome-dienst.log"))
    starter.write_text(
        f"#!/bin/sh\nPYTHONPATH={shlex.quote(str(source))} exec {shlex.join(command)} 2>>{log}\n"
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
        )
    )
    return {
        "erweiterung": str(target),
        "eintrag": str(entry),
        "naechster_schritt": "In Chrome chrome://extensions öffnen, Entwicklermodus einschalten, "
        "„Entpackte Erweiterung laden“ und diesen Ordner wählen.",
    }


def is_set_up(home: Path) -> bool:
    return (home / "chrome-start.sh").exists()
