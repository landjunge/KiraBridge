"""Permissioned Logic project generation."""

from __future__ import annotations

from pydantic import Field

from kirabridge.bridge_core.models import Input


class LogicProjectGenerateInput(Input):
    """One generator run: Kira's concrete plan in, a NEW .logicx out."""

    plan: dict = Field(description="kira.logicgen.plan v1 object")
    out: str = Field(min_length=2, max_length=1024, pattern=r"^/.*\.logicx$")
    dry_run: bool = False
    seed: str | None = Field(default=None, max_length=1024, pattern=r"^/.*\.logicx$")


def _logic_read_scope(bridge, principal):
    from kirabridge.filesystem_manager import PathScope
    from kirabridge.permissions import state_exclusions

    bridge.security.authorize(principal, "file.read")
    policy = bridge.security.principal(principal, "file.read")
    return PathScope(
        policy.roots + policy.read_roots, excluded=state_exclusions(bridge.config, policy)
    )


def _logic_midi_reader(bridge, principal):
    from kirabridge.logicgen.scoped_io import read_midi

    def load(path: str) -> bytes:
        return read_midi(_logic_read_scope(bridge, principal), path)

    return load


def preview_logic_project(bridge, principal, plan):
    from kirabridge.logicgen import api

    return api.preview_plan(plan, midi_reader=_logic_midi_reader(bridge, principal))


async def execute_logic_project_generate(bridge, task, args, scope, running):
    """Generate in private storage and publish through the caller's write directory."""
    import asyncio
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.logicgen import api, scoped_io

    def generate():
        principal = task["principal"]
        midi_reader = _logic_midi_reader(bridge, principal)
        with scope.parent(args.out) as (parent, name):
            try:
                os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise BridgeError("already_exists", "Logic project target already exists")
            with TemporaryDirectory(prefix="kirabridge-logicgen-") as directory:
                dest = Path(directory) / "generated.logicx"
                seed = None
                if args.seed is not None:
                    seed = Path(directory) / "seed.logicx"
                    scoped_io.snapshot_seed(
                        _logic_read_scope(bridge, principal), args.seed, seed, parent
                    )
                report = api.generate(
                    args.plan,
                    str(dest),
                    str(seed) if seed else None,
                    args.dry_run,
                    midi_reader=midi_reader,
                )
                if report["ok"] and not args.dry_run:
                    scoped_io.publish_bundle(dest, parent, name)
                report["out"] = args.out
                report["seed"] = args.seed
                detail = report.get("writer_report")
                if detail:
                    detail["out"] = args.out
                    detail["seed"] = args.seed
                    if detail.get("read_back"):
                        detail["read_back"]["project"] = args.out
                return report

    scope.split(args.out)
    await running(
        {"evidence_type": "logic_project_generate", "out": args.out, "dry_run": args.dry_run}
    )
    return await asyncio.to_thread(generate)
