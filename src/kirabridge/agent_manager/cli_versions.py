"""Read-only CLI version discovery for configured and well-known agent tools."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
from pathlib import Path

VERSION = re.compile(r"(?<![0-9])v?(\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9.-]+)?)(?![0-9])")

# Canonical command names are intentionally separate from configured agent IDs:
# one installation may back several profiles, while a CLI may be installed but
# not yet configured as a worker.
CLI_COMMANDS = {
    "aider": ("aider",),
    "claude": ("claude",),
    "codex": ("codex",),
    "copilot": ("copilot", "gh-copilot"),
    "cursor": ("cursor",),
    "gemini": ("gemini",),
    "opencode": ("opencode",),
    "qwen": ("qwen", "qwen-code"),
    "grok": ("grok",),
    "kiros": ("kiros",),
}
NON_CLI_ADAPTERS = frozenset(
    {"grok_api", "groq_api", "openrouter_api", "opencode_http", "opencode_http_v2"}
)

KIND_CLI = {
    "codex": "codex",
    "grok_acp": "grok",
    "grok_api": "grok",
    "grok_structured": "grok",
    "qwen_acp": "qwen",
    "claude_code": "claude",
    "claude_acp": "claude",
    "opencode": "opencode",
    "opencode_acp": "opencode",
    "opencode_http": "opencode",
    "opencode_http_v2": "opencode",
    "gemini_cli": "gemini",
    "copilot_cli": "copilot",
    "kiros": "kiros",
}


def command_name(value: str) -> str:
    name = Path(value).name.lower()
    if name.endswith((".exe", ".cmd", ".bat")):
        return name.rsplit(".", 1)[0]
    return name


def cli_for_command(value: str) -> str | None:
    name = command_name(value)
    return next((cli for cli, aliases in CLI_COMMANDS.items() if name in aliases), None)


def cli_for_profile(agent_id: str, profile) -> str:
    """Group a known CLI by family and retain the configured identity for custom tools."""
    return KIND_CLI.get(profile.kind) or cli_for_command(profile.executable or "") or agent_id


def profiles_for_executable(executable, agents):
    """Match configured profiles by the resolved executable, including aliases."""
    launch = Path(executable).resolve()
    return [
        name
        for name, profile in agents.items()
        if profile.executable and Path(profile.executable).resolve() == launch
    ]


def _version_text(output: bytes) -> str | None:
    text = output.decode("utf-8", errors="replace")[:4096]
    match = VERSION.search(text)
    return match.group(1) if match else None


async def _probe(executable: str) -> dict:
    path = Path(executable)
    if not path.is_file() or not os.access(path, os.X_OK):
        return {"status": "not_runnable", "version": None}
    try:
        process = await asyncio.create_subprocess_exec(
            str(path),
            "--version",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={"PATH": os.environ.get("PATH", os.defpath), "HOME": str(Path.home())},
        )
    except OSError:
        return {"status": "probe_failed", "version": None, "reason": "spawn_failed"}
    try:
        output = await asyncio.wait_for(process.stdout.read(4097), timeout=3)
        try:
            await asyncio.wait_for(process.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return {"status": "probe_timeout", "version": _version_text(output)}
    except asyncio.CancelledError:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
        raise
    except OSError as exc:
        if process.returncode is None:
            process.kill()
            await process.wait()
        failure = {"status": "probe_failed", "version": None}
        if isinstance(exc, asyncio.TimeoutError):
            failure["reason"] = "output_timeout"
        return failure
    version = _version_text(output[:4096])
    return {
        "status": "observed" if process.returncode == 0 and version else "version_unknown",
        "version": version,
    }


def compatibility(kind: str | None, version: str | None, *, cli: str | None = None) -> dict:
    if not version:
        return {"status": "unknown", "reason": "version_not_observed"}
    # A CLI version is an observation only and never a compatibility verdict;
    # adapters check concrete capabilities at runtime instead.
    if kind is None:
        return {"status": "unknown", "reason": "agent_adapter_not_configured"}
    return {"status": "unknown", "reason": "version_policy_not_declared_for_adapter"}


def _signature(executable: str) -> tuple | None:
    """Path, mtime and size: a probe result stays valid while these are unchanged."""
    try:
        stat = Path(executable).stat()
    except OSError:
        return None
    return (executable, stat.st_mtime_ns, stat.st_size)


async def inventory(
    configs: dict,
    allowed: list[str],
    running_process_names: set[str],
    *,
    cache: dict | None = None,
    cache_max_age: float | None = None,
    force: bool = False,
    sequential: bool = False,
    process_catalog_complete: bool = True,
) -> list[dict]:
    """Observe every configured/PATH executable without invoking a shell."""
    configured_profiles = {}
    pending_by_key: dict[tuple[str, str], tuple[str, str, str, dict, int]] = {}
    for agent_id, config in configs.items():
        if agent_id not in allowed or config.kind in NON_CLI_ADAPTERS or not config.executable:
            continue
        path = Path(config.executable).expanduser()
        canonical = cli_for_profile(agent_id, config)
        try:
            executable = str(path.resolve(strict=True))
        except (OSError, RuntimeError):
            continue
        profile = {
            "agent_id": agent_id,
            "kind": config.kind,
            "configured_model": getattr(config, "model", None),
        }
        configured_profiles.setdefault((canonical, executable), []).append(profile)
        _remember_candidate(pending_by_key, canonical, path.name, executable, profile, -1)

    search_path = os.environ.get("PATH", os.defpath).split(os.pathsep)
    for canonical, aliases in CLI_COMMANDS.items():
        for path_index, directory in enumerate(search_path):
            if not directory:
                continue
            for alias_index, alias in enumerate(aliases):
                # A single-directory search keeps alternate installations visible.
                # Qualify the path on Windows so its current directory is excluded.
                candidate = shutil.which(str(Path(directory).absolute() / alias), path=directory)
                if candidate is None:
                    continue
                try:
                    resolved = str(Path(candidate).resolve(strict=True))
                except (OSError, RuntimeError):
                    continue
                search_order = path_index * len(aliases) + alias_index
                _remember_candidate(pending_by_key, canonical, alias, resolved, {}, search_order)

    pending = sorted(
        pending_by_key.values(),
        key=lambda item: (item[0], item[4], item[2]),
    )

    async def probe_version(executable):
        if cache is None:
            return await _probe(executable)
        signature = _signature(executable)
        hit = cache.get(executable)
        if (
            not force
            and hit is not None
            and signature is not None
            and hit[0] == signature
            and (cache_max_age is None or time.monotonic() - hit[2] < cache_max_age)
        ):
            return hit[1]
        probe = await _probe(executable)
        # A failed check or an executable changing during the read cannot refresh the cache.
        if (
            signature is not None
            and probe["status"] == "observed"
            and _signature(executable) == signature
        ):
            cache[executable] = (signature, probe, time.monotonic())
        elif cache.get(executable) is hit:
            cache.pop(executable, None)
        return probe

    executables = dict.fromkeys(executable for _, _, executable, _, _ in pending)
    if sequential:
        versions = [await probe_version(executable) for executable in executables]
    else:
        versions = await asyncio.gather(*(probe_version(executable) for executable in executables))
    probes = dict(zip(executables, versions, strict=True))
    candidates = []
    for canonical, _alias, executable, profile, search_order in pending:
        probe = probes[executable]
        profiles = sorted(
            configured_profiles.get((canonical, executable), ()), key=lambda item: item["agent_id"]
        )
        physical = Path(executable).is_file() and os.access(executable, os.X_OK)
        candidates.append(
            {
                "cli": canonical,
                "agent_id": profile.get("agent_id"),
                "adapter": profile.get("kind"),
                "executable": executable,
                "search_order": search_order,
                "version": probe["version"],
                "probe_status": probe["status"],
                **({"probe_reason": probe["reason"]} if "reason" in probe else {}),
                "executable_runnable": physical,
                "profiles": profiles,
                "running": None,
                "compatibility": compatibility(
                    profile.get("kind"), probe["version"], cli=canonical
                ),
            }
        )
    observe_processes(candidates, running_process_names, process_catalog_complete)
    return candidates


def observe_processes(rows, running_process_names, catalog_complete):
    # The terminal catalog provides process names, not executable paths.
    families = {cli_for_command(name) for name in running_process_names}
    for row in rows:
        row["cli_process_observed"] = (
            True if row["cli"] in families else (False if catalog_complete else None)
        )


def _remember_candidate(pending, canonical, alias, executable, profile, search_order):
    key = (canonical, executable)
    previous = pending.get(key)
    if previous is None:
        pending[key] = (canonical, alias, executable, profile, search_order)
        return
    _canonical, old_alias, _executable, old_profile, old_order = previous
    preferred_profile = old_profile or profile
    pending[key] = (
        canonical,
        old_alias if old_order <= search_order else alias,
        executable,
        preferred_profile,
        min(old_order, search_order),
    )
