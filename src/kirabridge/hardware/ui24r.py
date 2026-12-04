import asyncio
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from kirabridge.hardware.registry import (
    HardwareAdapter,
    HardwareObservation,
    HardwareWriteOperation,
)
from kirabridge.hardware.ui24r_mix import (
    MIX_OPERATIONS,
    InputChannel,
    ObservationTimeout,
    UnitValue,
    read_mix,
)
from kirabridge.hardware.ui24r_monitor import MONITOR_OPERATIONS, monitor_state_keys
from kirabridge.hardware.ui24r_processing import PROCESSING_OPERATIONS, processing_state_keys
from kirabridge.hardware.ui24r_protocol import (
    CONNECTION_ERRORS,
    StateWatch,
    connection,
    observe,
    observe_direct,
    websocket_uri,
)
from kirabridge.hardware.ui24r_routing import ROUTING_OPERATIONS, routing_state_keys
from kirabridge.hardware.ui24r_settings import SETTINGS_OPERATIONS, settings_state_keys
from kirabridge.hardware.ui24r_strips import STRIP_OPERATIONS, strip_state_keys
from kirabridge.hardware.ui24r_workflows import WORKFLOW_OPERATIONS, WireName, read_workflows

_ADDITIONAL_OPERATIONS = (
    *MIX_OPERATIONS,
    *ROUTING_OPERATIONS,
    *PROCESSING_OPERATIONS,
    *MONITOR_OPERATIONS,
    *SETTINGS_OPERATIONS,
    *STRIP_OPERATIONS,
    *WORKFLOW_OPERATIONS,
)
ReadSection = Literal["strips", "routing", "processing", "monitoring", "settings", "workflows"]


class ReadOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[InputChannel] = Field(
        default_factory=lambda: list(range(1, 25)), min_length=1, max_length=24
    )
    timeout: ObservationTimeout = 5.0
    mix_state: StrictBool = False
    meters: StrictBool = False
    sections: list[ReadSection] = Field(default_factory=list)
    workflow_lists: StrictBool = False
    workflow_show: WireName | None = None

    @model_validator(mode="after")
    def validate_workflow_options(self):
        if self.workflow_lists and "workflows" not in self.sections:
            raise ValueError("Select the workflows section to list items")
        if self.workflow_show is not None and not self.workflow_lists:
            raise ValueError("Set workflow_lists to list a particular show")
        return self


class SetMuteOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: InputChannel
    muted: StrictBool
    timeout: ObservationTimeout = 5.0


class SetFadersOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[InputChannel] = Field(min_length=1, max_length=24)
    level: UnitValue
    timeout: ObservationTimeout = 5.0


class _MixerState(StateWatch):
    def __init__(self, channels: tuple[int, ...], parameters: tuple[str, ...] = ("mix", "mute")):
        self.channels = channels
        self.channel_keys = {
            f"i.{channel - 1}.{parameter}": (channel, parameter)
            for channel in channels
            for parameter in parameters
        }
        super().__init__(self.channel_keys)

    @property
    def status(self) -> str:
        status = super().status
        if status == "ready" and len(self.channel_values) != len(self.keys):
            return "waiting_for_state"
        return status

    @property
    def channel_values(self) -> dict[tuple[int, str], float | int | bool]:
        values = {}
        for key, raw in self.values.items():
            if not isinstance(raw, (int, float)):
                continue
            parameter = self.channel_keys[key]
            if parameter[1] == "mute":
                if raw in (0, 1):
                    values[parameter] = bool(raw)
            elif parameter[1] == "stereoIndex":
                if raw in (-1, 0, 1):
                    values[parameter] = int(raw)
            elif 0 <= raw <= 1:
                values[parameter] = raw
        return values

    def result(self, reason: str) -> HardwareObservation:
        status = self.status if reason != "connection_error" else "disconnected"
        confirmed = status in ("waiting_for_state", "ready")
        values = self.channel_values if confirmed else {}
        data = {
            "end_reason": reason,
            "source": "websocket_inbound",
            "observed_identity": {
                "model": self.identity.get("model"),
                "firmware": self.identity.get("firmware"),
            },
            "channels": {
                str(channel): {
                    "fader_normalized": values.get((channel, "mix")),
                    "mute": values.get((channel, "mute")),
                }
                for channel in self.channels
            },
        }
        return HardwareObservation(status=status, data=data)


async def read(target: str, config: ReadOptions) -> HardwareObservation:
    channels = tuple(dict.fromkeys(config.channels))
    profiles = {}
    if "strips" in config.sections:
        profiles["strips"] = strip_state_keys(channels)
    if "routing" in config.sections:
        profiles["routing"] = routing_state_keys()
    if "processing" in config.sections:
        profiles["processing"] = processing_state_keys(channels)
    if "monitoring" in config.sections:
        profiles["monitoring"] = monitor_state_keys(channels)
    if "settings" in config.sections:
        profiles["settings"] = settings_state_keys()

    async def read_settings():
        if config.mix_state or config.meters or profiles:
            return await read_mix(
                target,
                channels,
                config.timeout,
                meters=config.meters,
                mix_state=config.mix_state,
                sections=profiles,
            )
        state = _MixerState(channels)
        reason = await observe_direct(websocket_uri(target), state, config.timeout)
        return state.result(reason)

    if "workflows" not in config.sections:
        return await read_settings()
    settings, workflows = await asyncio.gather(
        read_settings(),
        read_workflows(
            target,
            config.timeout,
            include_lists=config.workflow_lists,
            show=config.workflow_show,
        ),
    )
    status = settings.status if settings.status != "ready" else workflows.status
    if settings.status == workflows.status == "ready" and (
        settings.data["observed_identity"] != workflows.data["observed_identity"]
    ):
        return HardwareObservation(
            "unknown",
            {"reason": "identity_changed", "source": "websocket_inbound"},
        )
    return HardwareObservation(
        status,
        {**settings.data, "workflows": {**workflows.data, "status": workflows.status}},
    )


async def set_mute(target: str, config: SetMuteOptions) -> HardwareObservation:
    uri = websocket_uri(target)
    channel = config.channel
    initial = _MixerState((channel,), ("mute", "stereoIndex"))
    scope = {"channel": channel, "requested_muted": config.muted}
    write_attempted = False
    try:
        async with connection(uri, config.timeout) as socket:
            reason = await observe(socket, initial, config.timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**scope, "reason": reason})
            before = initial.channel_values
            if before[channel, "mute"] is config.muted:
                return HardwareObservation("already_set", {**scope, "muted": config.muted})
            if before[channel, "stereoIndex"] != -1:
                return HardwareObservation("not_sent", {**scope, "reason": "stereo_linked"})
            write_attempted = True
            frame = f"3:::SETD^i.{channel - 1}.mute^{int(config.muted)}"
            await asyncio.wait_for(socket.send(frame), timeout=config.timeout)
    except CONNECTION_ERRORS:
        if not write_attempted:
            return HardwareObservation("not_sent", {**scope, "reason": "connection_error"})

    # A new connection supplies independent state even if sending or closing was uncertain.
    readback = _MixerState((channel,), ("mute", "stereoIndex"))
    reason = await observe_direct(uri, readback, config.timeout)
    result = {**scope, "previous_muted": before[channel, "mute"]}
    if reason != "ready":
        return HardwareObservation("unknown", {**result, "reason": reason})
    if readback.identity != initial.identity:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    after = readback.channel_values
    if after[channel, "stereoIndex"] != -1:
        return HardwareObservation("unknown", {**result, "reason": "stereo_link_changed"})
    observed = after[channel, "mute"]
    if observed is not config.muted:
        return HardwareObservation(
            "unknown", {**result, "reason": "readback_mismatch", "muted": observed}
        )
    return HardwareObservation("confirmed", {**result, "muted": observed})


async def set_faders(target: str, config: SetFadersOptions) -> HardwareObservation:
    uri = websocket_uri(target)
    channels = tuple(dict.fromkeys(config.channels))
    initial = _MixerState(channels, ("mix", "stereoIndex"))
    scope = {"channels": list(channels), "requested_level": config.level}
    attempted: list[int] = []
    try:
        async with connection(uri, config.timeout) as socket:
            reason = await observe(socket, initial, config.timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**scope, "reason": reason})
            before = initial.channel_values
            changes = [channel for channel in channels if before[channel, "mix"] != config.level]
            if not changes:
                return HardwareObservation("already_set", scope)
            for channel in changes:
                stereo_index = before[channel, "stereoIndex"]
                if stereo_index != -1:
                    partner = channel + (1 if stereo_index == 0 else -1)
                    if partner not in channels:
                        return HardwareObservation(
                            "not_sent", {**scope, "reason": "stereo_partner_outside_selection"}
                        )
            async with asyncio.timeout(config.timeout):
                for channel in changes:
                    attempted.append(channel)
                    await socket.send(f"3:::SETD^i.{channel - 1}.mix^{config.level}")
    except CONNECTION_ERRORS:
        if not attempted:
            return HardwareObservation("not_sent", {**scope, "reason": "connection_error"})

    result = {**scope, "attempted_channels": attempted}
    readback = _MixerState(channels, ("mix",))
    reason = await observe_direct(uri, readback, config.timeout)
    if reason != "ready":
        return HardwareObservation("unknown", {**result, "reason": reason})
    if readback.identity != initial.identity:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    after = readback.channel_values
    values = {str(channel): after[channel, "mix"] for channel in channels}
    result = {**result, "observed_levels": values}
    if any(
        not math.isclose(value, config.level, rel_tol=0, abs_tol=1e-6) for value in values.values()
    ):
        return HardwareObservation("unknown", {**result, "reason": "readback_mismatch"})
    return HardwareObservation("confirmed", result)


ADAPTER = HardwareAdapter(
    id="soundcraft-ui24r",
    name="Soundcraft Ui24R",
    transport="websocket",
    capabilities=(
        "device.identity.read",
        "mixer.input.fader.read",
        "mixer.input.mute.read",
        "mixer.input.mute.set",
        "mixer.input.fader.set",
        "mixer.mix.read",
        "mixer.meters.read",
        "mixer.strips.read",
        "mixer.routing.read",
        "mixer.processing.read",
        "mixer.monitoring.read",
        "mixer.settings.read",
        "mixer.workflows.read",
        *(operation.id for operation in _ADDITIONAL_OPERATIONS),
    ),
    read_options=ReadOptions,
    reader=read,
    write_operations=(
        HardwareWriteOperation(
            id="mixer.input.mute.set",
            name="Set the mute of an unlinked input",
            options=SetMuteOptions,
            writer=set_mute,
        ),
        HardwareWriteOperation(
            id="mixer.input.fader.set",
            name="Set the fader level of selected inputs",
            options=SetFadersOptions,
            writer=set_faders,
        ),
        *_ADDITIONAL_OPERATIONS,
    ),
)
