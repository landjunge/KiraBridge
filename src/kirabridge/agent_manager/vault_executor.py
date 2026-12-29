"""One accepted free text task, one owner review, read-only settlement polling."""

import asyncio
import hashlib
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

from kirabridge.agent_manager.worker_issuer import WORKER_MODELS, worker_scope
from kirabridge.bridge_core.models import BridgeError, canonical, digest
from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS

ISSUER = Path("/Library/PrivilegedHelperTools/com.kirabridge.issuer/issue")
CORE = Path("/Applications/4AllPass.app/Contents/MacOS/fourallpass-core")


def require(ok):
    if not ok:
        raise ValueError("Protected worker binding unavailable")


async def pipe(argv, payload, timeout):
    data = canonical(payload).encode()
    require(len(data) <= 65536)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd="/",
        env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )
    try:
        async with asyncio.timeout(timeout):
            proc.stdin.write(data)
            proc.stdin.close()
            raw = await proc.stdout.readexactly(65537)
            raise ValueError
    except asyncio.IncompleteReadError as eof:
        raw = eof.partial
        require(await asyncio.wait_for(proc.wait(), 2) == 0)
        value = json.loads(raw)
        require(type(value) is dict)
        return value
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def issue(task_id):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", task_id))
    # No content or key material in argv. Only the installed operator reads admission.
    command = f"{ISSUER} issue kiros {task_id} | /bin/cat"
    script = (
        "const app=Application.currentApplication(); app.includeStandardAdditions=true;"
        f"app.doShellScript({json.dumps(command)},"
        f'{{administratorPrivileges:true,withPrompt:"KiraBridge: KirOS {task_id}"}})'
    )
    return await pipe(["/usr/bin/osascript", "-l", "JavaScript", "-e", script], {}, 25)


def provider_hash(body, model):
    return digest(
        dict(
            model=model,
            messages=body["messages"],
            max_tokens=128,
            provider=dict(allow_fallbacks=False, max_price=dict(prompt=0, completion=0, request=0)),
        )
    )


def scope_of(grant):
    return {
        key: getattr(grant, key)
        for key in ("project_id", "workflow_id", "actor_id", "account_id", "consumer_id")
    }


class VaultExecutor:
    def __init__(self, config):
        self.config = config

    def available(self, *, grant, model):
        if (
            sys.platform != "darwin"
            or model not in OPENROUTER_FREE_MODELS
            or not model.endswith(":free")
        ):
            return False
        try:
            from uuid import UUID

            lane = self.config.workflow_control.openrouter_workers[UUID(grant.actor_id)]
            if worker_scope(self.config, lane.profile, model) != scope_of(grant):
                return False
            for path in (ISSUER, *ISSUER.parents):
                info = path.lstat()
                if info.st_uid or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                    return False
            return (
                ISSUER.is_file()
                and os.access(ISSUER, os.X_OK)
                and CORE.is_file()
                and os.access(CORE, os.X_OK)
            )
        except (OSError, ValueError, KeyError, BridgeError):
            return False

    async def prepare(self, task, body, turn, grant):
        model = task["args"]["model"]
        prompt = task["args"]["prompt"]
        require(
            task["principal"] == "kiros"
            and task["state"] == "accepted"
            and turn == 0
            and task["receipt"] == task["evidence"]["receipt_id"]
            and task["receipt"]
            and model in OPENROUTER_FREE_MODELS
            and model in WORKER_MODELS
            and prompt.strip()
            and len(prompt.encode()) <= 4096
        )
        expected = dict(
            models=[model],
            messages=[dict(role="user", content=prompt)],
            max_tokens=128,
            stream=False,
            usage=dict(include=True),
            provider=dict(allow_fallbacks=False, max_price=dict(prompt=0, completion=0)),
        )
        require(digest(body) == digest(expected))
        packet = await issue(task["id"])
        req = packet["request"]
        require(
            set(packet) == {"request", "claims", "signature"}
            and req
            == dict(
                issuer=req["issuer"],
                audience="4allpass-local-openrouter-worker",
                principal="kiros",
                task_id=task["id"],
                attempt_id=task["receipt"],
                task_request_sha256=task["request_sha256"],
                grant_ref=task["receipt"],
                operation="agent.execute",
                agent=task["args"]["agent"],
                provider="openrouter",
                model=model,
                prompt=prompt,
                max_input_bytes=4096,
                max_output_tokens=128,
                worker_scope=scope_of(grant),
            )
        )
        require(time.time() < packet["claims"]["expires_at"] <= task["accepted"] + 30)
        return packet

    async def send(
        self,
        *,
        prepared,
        grant,
        task_id,
        principal,
        session_id,
        model,
        body,
        turn,
        attempt_id,
        request_hash,
    ):
        req = prepared["request"]
        require(
            session_id
            and req["principal"] == principal == "kiros"
            and req["task_id"] == task_id
            and req["worker_scope"] == scope_of(grant)
            and req["model"] == model
            and req["attempt_id"] == attempt_id
            and turn == 0
            and digest(body) == request_hash
            and time.time() < prepared["claims"]["expires_at"]
        )
        rid = hashlib.sha256(
            json.dumps(prepared, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
                "ascii"
            )
        ).hexdigest()[:32]
        query = dict(request_id=rid, task_id=task_id, attempt_id=attempt_id)
        expected = provider_hash(body, model)
        ack = await pipe([CORE, "--kirabridge-worker-submit"], prepared, 15)
        require(
            ack
            == dict(
                state="awaiting_owner_review",
                request_id=rid,
                expires=prepared["claims"]["expires_at"],
            )
        )
        async with asyncio.timeout(150):
            while True:
                result = await pipe([CORE, "--kirabridge-worker-status"], query, 15)
                if result["state"] == "settled":
                    break
                require(result["state"] in {"awaiting_owner_review", "outcome_unconfirmed"})
                await asyncio.sleep(1)
        for key, value in {
            **query,
            "model": model,
            "request_hash": expected,
            "project_id": grant.project_id,
            "workflow_id": grant.workflow_id,
            "actor_id": grant.actor_id,
            "account_id": grant.account_id,
        }.items():
            require(result[key] == value)
        answer = result["answer"]
        require(
            type(result["cost_microusd"]) is int
            and result["cost_microusd"] == 0
            and re.fullmatch(r"gen-[A-Za-z0-9-]{1,96}", result["generation"])
            and isinstance(answer, str)
            and answer.strip()
            and len(answer.encode()) <= 4096
        )
        return canonical(
            dict(
                id=result["generation"],
                model=model,
                usage=dict(cost=0),
                choices=[
                    dict(finish_reason="stop", message=dict(role="assistant", content=answer))
                ],
            )
        ).encode()
