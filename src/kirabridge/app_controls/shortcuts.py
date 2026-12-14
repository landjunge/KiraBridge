"""Local Shortcuts catalog and isolated challenge. Never open the encoded URL."""

import asyncio
import json
import re
import secrets
import tempfile
from pathlib import Path
from uuid import UUID

from .profiles import QR_NAMES, SHORTCUTS
from .qr import verify_qr
from .resolver import Unresolved, one, version

CLI = "/usr/bin/shortcuts"


def select_qr(lines):
    matches = []
    for line in lines:
        name, sep, suffix = line.rpartition(" (")
        if not sep or not suffix.endswith(")"):
            continue
        for language, names in QR_NAMES.items():
            if name in names:
                if not re.fullmatch(r"[a-fA-F0-9-]{36}", suffix[:-1]):
                    raise Unresolved("invalid_identifier")
                UUID(suffix[:-1])
                matches.append((suffix[:-1], name, language))
    return one(matches)


async def catalog():
    bundle, release, build = version({"app_path": "/System/Applications/Shortcuts.app"})
    if bundle != SHORTCUTS.bundle:
        raise Unresolved("changed")
    proc = await asyncio.create_subprocess_exec(
        CLI,
        "list",
        "--show-identifiers",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(15):
            data, _ = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise Unresolved("catalog_unavailable")
    identifier, name, lang = select_qr(data.decode().splitlines())
    return (
        identifier,
        name,
        {
            "bundle": bundle,
            "goal": SHORTCUTS.goal,
            "profile": SHORTCUTS.revision,
            "version": release,
            "build": build,
            "language": lang,
            "reference_build": (release, build) == (SHORTCUTS.version, SHORTCUTS.build),
        },
    )


async def launch(identifier, folder, challenge):
    source = folder / "challenge.txt"
    source.write_text(challenge, encoding="utf-8")
    return await asyncio.create_subprocess_exec(
        CLI,
        "run",
        identifier,
        "--input-path",
        str(source),
        "--output-path",
        str(folder / "result.png"),
        "--output-type",
        "public.png",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )


async def dialog(mode, **fields):
    helper = Path(__file__).with_name("ShortcutDialog.swift")
    child = await asyncio.create_subprocess_exec(
        "/usr/bin/swift",
        str(helper),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(30):
            output, _ = await child.communicate(json.dumps(dict(mode=mode, **fields)).encode())
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    if child.returncode:
        raise Unresolved("dialog_" + mode + "_unconfirmed")
    return output


async def preview(name, challenge, proc, allow_once):
    owner = (await dialog("choose", name=name)).decode().strip()
    if not owner or proc.returncode is not None:
        raise Unresolved("dialog_changed")
    await dialog("fill", owner=owner, name=name, challenge=challenge)
    frame = await dialog("capture", owner=owner)
    window, _, png = frame.partition(b"\n")
    if not window.isdigit() or proc.returncode is not None:
        raise Unresolved("preview_changed")
    proof = await verify_qr(png, challenge)
    await dialog("close", owner=owner, window=window.decode())
    if allow_once and proc.returncode is None:
        await dialog("once", owner=owner)
    return proof


async def run_qr(options):
    identifier, name, metadata = await catalog()
    if not options.run:
        return {**metadata, "status": "identified"}
    challenge = f"https://kb-{secrets.token_hex(10)}.invalid/"
    await dialog("preflight")
    if (identifier, name, metadata) != await catalog():
        raise Unresolved("changed")
    with tempfile.TemporaryDirectory(prefix="kb-shortcuts-") as directory:
        folder = Path(directory)
        proc = await launch(identifier, folder, challenge)
        result = {**metadata, "automatic_retry": False, "status": "output_unconfirmed"}
        try:
            async with asyncio.timeout(135):
                proof = await preview(name, challenge, proc, options.allow_once)
                result.update(proof, preview_verified=True, branch="website")
                await proc.wait()
        except Unresolved as exc:
            result["status"] = str(exc)
            return result
        except TimeoutError:
            result["status"] = "shortcut_timeout"
            return result
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        result["cli_exit"] = proc.returncode
        path = folder / "result.png"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return result
        result["png_verified"] = False
        if path.is_file():
            with path.open("rb") as stream:
                await verify_qr(stream.read(8388609), challenge)
            result["png_verified"] = True
        if proc.returncode == 0:
            result.update(status="verified", evidence="decoded_preview")
        return result
