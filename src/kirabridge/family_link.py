"""Private operator connection. The SSH identity is never a customer identity."""

import asyncio
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

from kirabridge.bridge_core.config import load_config
from kirabridge.family_peer import inspect_service, may_inspect
from kirabridge.permissions import decision


def endpoint(config):
    folder = Path(config.state_path) / "family-link"
    path = folder / "server.json"
    for item, kind in ((folder, stat.S_ISDIR), (path, stat.S_ISREG)):
        info = item.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not kind(info.st_mode):
            raise ValueError("private operator configuration required")
    data = json.loads(path.read_bytes())
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}", data["alias"]):
        raise ValueError("invalid SSH host")
    if not re.fullmatch(
        r"/home/[a-z_][a-z0-9_-]*/\.local/share/kirabridge/staged/[0-9a-f]{12}/release/\.venv/bin/python",
        data["python"],
    ):
        raise ValueError("invalid runtime")
    return data["alias"], data["python"]


async def remote(config, inventory=False):
    alias, python = endpoint(config)
    source = Path(__file__).with_name("family_peer.py").read_text()
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/ssh",
        "-T",
        "-S",
        "none",
        "-oBatchMode=yes",
        "-oConnectTimeout=5",
        "-oStrictHostKeyChecking=yes",
        "-oIdentitiesOnly=yes",
        "-oForwardAgent=no",
        "-oClearAllForwardings=yes",
        "-oPreferredAuthentications=publickey",
        "-oForwardX11=no",
        "-oUpdateHostKeys=no",
        alias,
        shlex.join([python, "-IB", "-c", source]),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(
            process.communicate({False: b"0", True: b"1", "agents": b"2"}[inventory]), 10
        )
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode or len(out) > 65536:
        raise ConnectionError
    return json.loads(out)


async def status(call):
    try:
        data = await asyncio.wait_for(call, 11)
        if data.get("state") in ("online", "agent_working") and re.fullmatch(
            r"[a-zA-Z0-9.+-]{1,48}", data["version"]
        ):
            return {"state": data["state"], "version": data["version"]}
    except FileNotFoundError:
        pass
    except Exception:
        return {"state": "offline", "version": ""}
    return {"state": "unknown", "version": ""}


async def models(config, host, cli):
    result = {"cli": cli, "status": "unavailable", "models": []}
    principal = config.principals["local"]
    if cli not in principal.agents or not decision(config, "local", "agent.execute")["authorized"]:
        return dict(result, reason="Lokal nicht freigegeben.")
    if host == "mac":
        from kirabridge.kiros_workspace import member_models

        return await member_models(cli, config, native_catalog=True)
    if host != "server":
        raise ValueError
    server = await remote(config, True)
    profiles = server["profiles"]
    denied = sorted(set(principal.agents) - set(profiles))
    result["difference"] = "Auf dem Server nicht verfügbar: " + (", ".join(denied) or "–")
    result["missing_capabilities"] = sorted(
        set(principal.capabilities) - set(server["capabilities"])
    )
    model = profiles.get(cli)
    if model and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:+-]{0,127}", model):
        return dict(result, status="available", models=[model])
    return dict(result, reason="Kein gemeinsames ausführbares Profil auf dem Server.")


async def run(config, args):
    match args:
        case ["housekeeper", "mac", thread_id] if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", thread_id):
            from kirabridge.housekeeper_audit import audit

            return await asyncio.to_thread(audit, thread_id, config=config)
        case ["accounts", "mac"]:
            from kirabridge.kiros_accounts import vault_choices

            return {"accounts": sorted(await asyncio.to_thread(vault_choices, config))}
        case ["account-add", "mac", source, name]:
            from kirabridge.kiros_accounts import setup

            return await asyncio.to_thread(setup, config, source, name)
        case ["agents", "server"]:
            if not may_inspect(config):
                raise PermissionError
            result = await remote(config, "agents")
            rows = []
            for item in result["agents"]:
                fields = [item[key] or "–" for key in ("team", "name", "cli", "model", "state")]
                if not all(
                    isinstance(s, str) and s.isprintable() and len(s) <= 128 for s in fields
                ):
                    raise ValueError
                rows.append(" · ".join(fields))
            return {"agents": rows}
        case ["status"]:
            local, server = await asyncio.gather(
                status(inspect_service(config)), status(remote(config))
            )
            return {"local": local, "server": server}
        case ["models", host, cli]:
            return await models(config, host, cli)
        case ["submit" | "latest", "server", *_]:
            return {
                "state": "failed",
                "error": (
                    "Serverauftrag gesperrt. Es fehlt ein isolierter Benutzerraum auf dem Server."
                ),
            }
        case _:
            return {"state": "failed", "error": "Kein freigegebener Auftragsweg."}


if __name__ == "__main__":
    try:
        print(json.dumps(asyncio.run(run(load_config(), sys.argv[1:]))))
    except Exception:
        print(
            json.dumps({"state": "unknown", "error": "Verbindung oder Profil nicht verifizierbar."})
        )
