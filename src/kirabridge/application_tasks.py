"""Permissioned task operations for Logic and ETC Eos app control."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from kirabridge.bridge_core.models import Input


class LogicControlInput(Input):
    command: Literal[
        "play",
        "stop",
        "cycle",
        "mute",
        "solo",
        "volume",
        "pan",
        "insert",
        "load_patch",
        "bypass",
        "parameter",
        "select_track",
    ]
    project: str = Field(min_length=1, max_length=512)
    track: str = Field(min_length=1, max_length=256)
    track_number: int | None = Field(default=None, ge=1, le=9999)
    request_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    value: bool | int | float | None = None
    editor: str = Field(default="", max_length=512)
    parameter: str = Field(default="", max_length=256)
    current: float | None = None
    category: str = Field(default="", max_length=128)
    effect: str = Field(default="", max_length=256)
    format_name: str = Field(default="", max_length=128)
    patch: str = Field(default="", max_length=256)


class LogicProjectGenerateInput(Input):
    """One generator run: Kira's concrete plan in, a NEW .logicx out."""

    plan: dict = Field(description="kira.logicgen.plan v1 object")
    out: str = Field(min_length=2, max_length=1024, pattern=r"^/.*\.logicx$")
    dry_run: bool = False
    seed: str | None = Field(default=None, max_length=1024, pattern=r"^/.*\.logicx$")


class EtcSelectChannelInput(Input):
    channel: int = Field(ge=1, le=99999)
    expected_show: str = Field(min_length=1, max_length=160)


class EtcRecordGroupInput(Input):
    channels: list[int] = Field(min_length=1, max_length=64)
    group: int = Field(ge=1, le=99999)
    expected_show: str = Field(min_length=1, max_length=160)

    @model_validator(mode="after")
    def unique_channels(self):
        if len(set(self.channels)) != len(self.channels):
            raise ValueError("channels must be unique")
        return self


class EtcSelectGroupInput(Input):
    group: int = Field(ge=1, le=99999)
    expected_show: str = Field(min_length=1, max_length=160)


class EtcPlayCueInput(Input):
    cue: int = Field(ge=1, le=99999)
    expected_show: str = Field(min_length=1, max_length=160)
    cue_list: int = Field(default=1, ge=1, le=999)
    allow_physical_output: bool = False


ETC_INPUTS = {
    "etc.select_channel": EtcSelectChannelInput,
    "etc.record_group": EtcRecordGroupInput,
    "etc.select_group": EtcSelectGroupInput,
    "etc.play_cue": EtcPlayCueInput,
}


async def execute_logic_control(bridge, task, args, running):
    """Run existing guarded Logic workflow as one idempotent permissioned task."""
    from kirabridge.desktop_input import DESKTOP_EFFECT_OPERATIONS
    from kirabridge.logic_control import Logic
    from kirabridge.platform_adapters.macos.system_models import SYSTEM_INPUTS

    principal = task["principal"]

    async def native_read(operation, arguments):
        reply = await bridge.native_queries.execute(
            principal, operation, arguments, max_bytes=524288
        )
        return reply["result"]

    async def submit(operation, arguments, step):
        model = SYSTEM_INPUTS[operation]
        checked = model.model_validate(arguments).model_dump(exclude_none=True)
        bridge.security.authorize(principal, operation, text=checked.get("text"))

        async def execute_native(turn=None):
            await running(
                {
                    "evidence_type": "logic_control_step",
                    "operation": operation,
                    "step": step,
                    "automatic_retry": False,
                }
            )
            if turn is not None:
                turn.mark_attempted()
            return await bridge.system_modules.execute(
                operation, checked, principal=principal, task_id=step
            )

        if operation in DESKTOP_EFFECT_OPERATIONS:
            async with bridge.desktop_input.transaction() as turn:
                return {"state": "completed", "result": await execute_native(turn)}
        return {"state": "completed", "result": await execute_native()}

    async with bridge.logic_lock:
        logic = Logic(
            native_read, submit, args.project, args.track, args.request_id, args.track_number
        )
        return {
            **await logic.run(
                args.command,
                args.value,
                args.category,
                args.effect,
                args.format_name,
                args.patch,
            ),
            "task_ids": logic.steps,
        }


async def execute_etc_control(bridge, task, operation, args, running):
    """Dispatch one allowlisted OSC action, preserving cue unknown outcomes."""
    from kirabridge import etc_control

    principal = task["principal"]
    bridge.security.authorize(principal, operation)
    await running({"evidence_type": "etc_osc_control", "operation": operation})
    attempted = False

    def mark_attempted():
        nonlocal attempted
        attempted = True

    try:
        if operation == "etc.select_channel":
            return await etc_control.select_channel(
                args.channel, args.expected_show, on_attempt=mark_attempted
            )
        if operation == "etc.record_group":
            return await etc_control.record_group(
                args.channels, args.group, args.expected_show, on_attempt=mark_attempted
            )
        if operation == "etc.select_group":
            return await etc_control.select_group(
                args.group, args.expected_show, on_attempt=mark_attempted
            )
        if operation == "etc.play_cue":
            return await etc_control.play_cue(
                args.cue,
                args.expected_show,
                args.cue_list,
                args.allow_physical_output,
                on_attempt=mark_attempted,
            )
        raise ValueError("unsupported ETC control operation")  # pragma: no cover
    finally:
        if attempted:
            await running(
                {
                    "evidence_type": "etc_osc_effect_attempted",
                    "operation": operation,
                    "effect_attempted": True,
                    "automatic_retry": False,
                }
            )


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
