"""Ui24R show, media and recorder operations over the mixer WebSocket."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import InputChannel, MixOptions, ObservationTimeout, UnitValue
from kirabridge.hardware.ui24r_protocol import (
    CONNECTION_ERRORS,
    StateWatch,
    WireValue,
    apply_settings,
    connection,
    observe,
    observe_direct,
    websocket_uri,
    wire_equal,
)

_CURRENT_SHOW = "var.currentShow"
_CURRENT_SNAPSHOT = "var.currentSnapshot"
_CURRENT_CUE = "var.currentCue"
_STEREO_PRESENT = "var.present"
_STEREO_RECORDING = "var.isRecording"
_STEREO_BUSY = "var.recBusy"
_STEREO_PLAYER = "var.currentState"
_STEREO_TRACK = "var.currentTrack"
_STEREO_PLAYLIST = "var.currentPlaylist"
_STEREO_LENGTH = "var.currentLength"
_STEREO_POSITION = "var.currentTrackPos"
_MTK_PRESENT = "var.mtk.present"
_MTK_RECORDING = "var.mtk.rec.currentState"
_MTK_BUSY = "var.mtk.rec.busy"
_MTK_PLAYER = "var.mtk.currentState"
_MTK_SESSION = "var.mtk.session"
_MTK_PLAYING = "var.mtk.playsession"
_MTK_LENGTH = "var.mtk.currentLength"
_MTK_POSITION = "var.mtk.currentTrackPos"
_SOUNDCHECK = "var.mtk.soundcheck"
_INVALID_SESSION = "Session folder is corrupt or incomplete"
_STEREO_RECORDING_ERRORS = frozenset(
    ("$REC_ERRCREATE", "$REC_ERRNOACCESS", "$REC_ERRNOSTICK", "$REC_ERRSEQ", "$REC_ERRWRITE")
)
_MULTITRACK_RECORDING_ERRORS = _STEREO_RECORDING_ERRORS | {
    "$REC_ERRDROPOUT",
    "$REC_ERRNOSELECT",
    "$REC_ERRPLAYING",
}
_FACTORY_SHOW = "Default"
_INITIAL_SNAPSHOT = "* Init *"


def _wire_name(value: str) -> str:
    if not value.strip() or any(ch == "^" or ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value):
        raise ValueError("Name must be nonempty and contain no framing or control characters")
    return value


WireName = Annotated[str, Field(strict=True), AfterValidator(_wire_name)]


class ShowOptions(MixOptions):
    show: WireName


class ShowItemOptions(ShowOptions):
    name: WireName


def _rename_destination(value: str) -> str:
    value = _wire_name(value).strip(" ")
    if value in (".", "..") or "/" in value or "\\" in value:
        raise ValueError("Use a name within the selected show or list")
    return value


RenameDestination = Annotated[str, Field(strict=True), AfterValidator(_rename_destination)]


class RenameShowOptions(ShowOptions):
    new_name: RenameDestination


class RenameShowItemOptions(ShowItemOptions):
    new_name: RenameDestination


class RecallInputExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: InputChannel
    fader_normalized: UnitValue | None = None
    mute: StrictBool | None = None
    pan: UnitValue | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if self.fader_normalized is None and self.mute is None and self.pan is None:
            raise ValueError("An input assertion needs a fader, mute or pan value")
        return self

    def expected_values(self) -> dict[str, WireValue]:
        fields = {"mix": self.fader_normalized, "mute": self.mute, "pan": self.pan}
        return {
            f"i.{self.channel - 1}.{field}": value
            for field, value in fields.items()
            if value is not None
        }


def _unique_inputs(expectations: list[RecallInputExpectation]) -> list[RecallInputExpectation]:
    if len({item.channel for item in expectations}) != len(expectations):
        raise ValueError("Each input may be asserted once")
    return expectations


RecallInputs = Annotated[
    list[RecallInputExpectation], Field(max_length=24), AfterValidator(_unique_inputs)
]


class RecallShowOptions(ShowOptions):
    verify: RecallInputs = Field(default_factory=list)


class RecallShowItemOptions(ShowItemOptions):
    verify: RecallInputs = Field(default_factory=list)


class RecordOptions(MixOptions):
    active: StrictBool
    expected_active: StrictBool | None = None
    timeout: ObservationTimeout = 20.0


class PlayerOptions(MixOptions):
    state: Literal["playing", "paused", "stopped"]


class SeekOptions(MixOptions):
    position: UnitValue


class SelectSessionOptions(MixOptions):
    session: WireName


class SelectStereoTrackOptions(MixOptions):
    playlist: WireName
    track: WireName


class SoundcheckOptions(MixOptions):
    active: StrictBool


class ArmTrackOptions(MixOptions):
    source: Literal["input", "line"]
    channel: Annotated[int, Field(strict=True, ge=1, le=20)]
    active: StrictBool

    @model_validator(mode="after")
    def validate_line_input(self):
        if self.source == "line" and self.channel > 2:
            raise ValueError("Line input must be 1 or 2")
        return self


@dataclass(frozen=True)
class _ListRequest:
    command: str
    reply: str
    parent: str | None = None

    @property
    def frame(self) -> str:
        suffix = "" if self.parent is None else f"^{self.parent}"
        return f"3:::{self.command}{suffix}"

    @property
    def reply_prefix(self) -> str:
        return f"{self.reply}^" if self.parent is None else f"{self.reply}^{self.parent}^"


_SHOW_LIST = _ListRequest("SHOWLIST", "SHOWLIST")
_PLAYLISTS = _ListRequest("MEDIA_GET_PLISTS", "PLISTS")
_SESSIONS = _ListRequest("MTK_GET_SESSIONS", "MTK_GET_SESSIONS")
_SESSION_FILES = _ListRequest("MTK_GET_FILES", "MTK_GET_FILES")


def _playlist_tracks(playlist: str) -> _ListRequest:
    return _ListRequest("MEDIA_GET_PLIST_TRACKS", "PLIST_TRACKS", playlist)


def _show_items(kind: Literal["snapshot", "cue"], show: str) -> _ListRequest:
    command = "SNAPSHOTLIST" if kind == "snapshot" else "CUELIST"
    return _ListRequest(command, command, show)


class _WorkflowWatch(StateWatch):
    def __init__(
        self,
        keys: Iterable[str] = (),
        optional: Iterable[str] = (),
        notices: frozenset[str] = frozenset(),
    ):
        self.required = frozenset(keys)
        super().__init__(self.required.union(optional))
        self.pending_list: _ListRequest | None = None
        self.list_entries: tuple[str, ...] | None = None
        self.notices = notices
        self.device_notice: str | None = None

    @property
    def status(self) -> str:
        status = super().status
        if status == "waiting_for_state" and self.required <= self.values.keys():
            return "ready"
        return status

    def receive(self, payload: str | bytes) -> None:
        identity = dict(self.identity)
        super().receive(payload)
        if any(self.identity.get(key) != value for key, value in identity.items()):
            self.list_entries = None
            self.pending_list = None
            self.device_notice = None
            if self.status == "unsupported_identity":
                return
        if not isinstance(payload, str) or not payload.startswith("3:::"):
            return
        lines = payload[4:].splitlines()
        for line in lines:
            if line.startswith("MSG^"):
                message = line[4:].partition("^")[0]
                if message in self.notices:
                    self.device_notice = message
                    break
        if self.pending_list is None or self.list_entries is not None:
            return
        prefix = self.pending_list.reply_prefix
        for line in lines:
            if line.startswith(prefix):
                self.list_entries = tuple(name for name in line[len(prefix) :].split("^") if name)
                return


async def _request_list(socket, watch: _WorkflowWatch, request: _ListRequest, timeout: float):
    watch.pending_list = request
    watch.list_entries = None
    try:
        await asyncio.wait_for(socket.send(request.frame), timeout)
        reason = await observe(socket, watch, timeout, lambda state: watch.list_entries is not None)
        return watch.list_entries if reason == "ready" else None, reason
    finally:
        watch.pending_list = None


_SHOW_KEYS = (_CURRENT_SHOW, _CURRENT_SNAPSHOT, _CURRENT_CUE)
_STEREO_FIELDS = {
    "present": _STEREO_PRESENT,
    "recording": _STEREO_RECORDING,
    "busy": _STEREO_BUSY,
    "player_state": _STEREO_PLAYER,
    "playlist": _STEREO_PLAYLIST,
    "track": _STEREO_TRACK,
    "track_length": _STEREO_LENGTH,
    "track_position": _STEREO_POSITION,
}
_MTK_FIELDS = {
    "present": _MTK_PRESENT,
    "recording": _MTK_RECORDING,
    "busy": _MTK_BUSY,
    "player_state": _MTK_PLAYER,
    "selected_session": _MTK_SESSION,
    "playing_session": _MTK_PLAYING,
    "recording_session": "var.mtk.rec.session",
    "recording_time": "var.mtk.rec.time",
    "track_length": _MTK_LENGTH,
    "track_position": _MTK_POSITION,
    "soundcheck": _SOUNDCHECK,
    "dropouts": "var.mtk.dropouts",
    "free_space": "var.mtk.freespace",
    "buffer_fill": "var.mtk.bufferfill",
}
_READ_KEYS = (
    *_SHOW_KEYS,
    _STEREO_PRESENT,
    _STEREO_RECORDING,
    _STEREO_BUSY,
    _STEREO_PLAYER,
    _MTK_PRESENT,
    _MTK_RECORDING,
    _MTK_BUSY,
    _MTK_PLAYER,
    _SOUNDCHECK,
)


async def read_workflows(
    target: str,
    timeout: float,
    *,
    include_lists: bool = False,
    show: str | None = None,
) -> HardwareObservation:
    """Read workflow state and, on request, the mixer’s per-client resource lists."""
    if show is not None:
        _wire_name(show)
    uri = websocket_uri(target)
    watch = _WorkflowWatch(_READ_KEYS, (*_STEREO_FIELDS.values(), *_MTK_FIELDS.values()))
    lists: dict = {}
    reason = "connection_error"
    try:
        async with connection(uri, timeout) as socket:
            reason = await observe(socket, watch, timeout)
            if reason == "ready" and include_lists:
                listed_show = show if show is not None else watch.values[_CURRENT_SHOW]
                reason = await _read_lists(socket, watch, timeout, listed_show, lists)
    except CONNECTION_ERRORS:
        reason = "connection_error"

    identity_known = watch.status in ("ready", "waiting_for_state")
    values = watch.values if identity_known else {}
    status = watch.status
    if reason == "connection_error":
        status = "disconnected"
    elif status == "ready" and reason != "ready":
        status = "waiting_for_state"
    return HardwareObservation(
        status,
        {
            "source": "websocket_inbound",
            "end_reason": reason,
            "observed_identity": watch.identity,
            "shows": {
                "current_show": values.get(_CURRENT_SHOW),
                "current_snapshot": values.get(_CURRENT_SNAPSHOT),
                "current_cue": values.get(_CURRENT_CUE),
            },
            "stereo": {label: values.get(key) for label, key in _STEREO_FIELDS.items()},
            "multitrack": {label: values.get(key) for label, key in _MTK_FIELDS.items()},
            **({"lists": lists} if include_lists else {}),
        },
    )


async def _read_lists(
    socket, watch: _WorkflowWatch, timeout: float, show: WireValue, output: dict
) -> str:
    output["show"] = show if isinstance(show, str) and show else None
    output.update(
        dict.fromkeys(("shows", "snapshots", "cues", "playlists", "sessions", "tracks", "files"))
    )
    root_requests = {"shows": _SHOW_LIST, "playlists": _PLAYLISTS, "sessions": _SESSIONS}
    try:
        async with asyncio.timeout(timeout):
            for label, request in root_requests.items():
                entries, reason = await _request_list(socket, watch, request, timeout)
                if entries is None:
                    return reason
                output[label] = list(entries)

            playlist = watch.values.get(_STEREO_PLAYLIST)
            session = watch.values.get(_MTK_SESSION)
            requests = []
            if isinstance(show, str) and show in output["shows"]:
                requests.extend(
                    (f"{kind}s", _show_items(kind, _wire_name(show)))
                    for kind in ("snapshot", "cue")
                )
            if isinstance(playlist, str) and playlist in output["playlists"]:
                output["playlist"] = playlist
                requests.append(("tracks", _playlist_tracks(_wire_name(playlist))))
            if isinstance(session, str) and session in output["sessions"]:
                output["session"] = session
                requests.append(("files", _SESSION_FILES))
            if show and show not in output["shows"]:
                return "show_not_listed"
            for label, request in requests:
                entries, reason = await _request_list(socket, watch, request, timeout)
                if entries is None:
                    return reason
                if request == _SESSION_FILES and watch.values.get(_MTK_SESSION) != session:
                    return "recording_session_changed"
                output[label] = list(entries)
    except TimeoutError:
        return "observation_timeout"
    except ValueError:
        return "unrepresentable_resource_name"
    return "ready"


@dataclass(frozen=True)
class _WritePlan:
    command: str
    expected: Mapping[str, WireValue]
    notice_field: str | None = None
    notices: frozenset[str] = frozenset()


async def _send_once(
    uri: str,
    timeout: float,
    keys: Iterable[str],
    prepare: Callable[..., Awaitable[_WritePlan | HardwareObservation]],
    result: dict,
) -> tuple[_WorkflowWatch, _WritePlan | HardwareObservation]:
    watch = _WorkflowWatch(keys)
    attempted = False
    try:
        async with connection(uri, timeout) as socket:
            reason = await observe(socket, watch, timeout)
            if reason != "ready":
                return watch, HardwareObservation("not_sent", {**result, "reason": reason})
            plan = await prepare(socket, watch)
            if isinstance(plan, HardwareObservation):
                return watch, plan
            result["previous"] = dict(watch.values)
            result["observed_identity"] = dict(watch.identity)
            result["attempted"] = attempted = True
            await asyncio.wait_for(socket.send(f"3:::{plan.command}"), timeout)
            field = plan.notice_field
            if field is not None:
                feedback = _WorkflowWatch(optional=(field,), notices=plan.notices)
                feedback.identity.update(watch.identity)
                await observe(
                    socket,
                    feedback,
                    min(0.8, timeout),
                    lambda state: (
                        state.identity != watch.identity
                        or feedback.device_notice is not None
                        or wire_equal(state.values.get(field), plan.expected[field])
                    ),
                )
                if feedback.identity == watch.identity and feedback.device_notice is not None:
                    result["device_notice"] = feedback.device_notice
    except CONNECTION_ERRORS:
        if not attempted:
            return watch, HardwareObservation("not_sent", {**result, "reason": "connection_error"})
    return watch, plan


async def _check_state(
    uri: str,
    timeout: float,
    initial: StateWatch,
    expected: Mapping[str, WireValue],
    result: dict,
    *,
    matches: Callable[[StateWatch], bool] | None = None,
) -> HardwareObservation:
    watch = StateWatch(expected)

    def expected_readback(state: StateWatch) -> bool:
        if matches is not None:
            return matches(state)
        return all(wire_equal(state.values.get(key), value) for key, value in expected.items())

    reason = await observe_direct(
        uri,
        watch,
        timeout,
        lambda state: state.identity != initial.identity or expected_readback(state),
    )
    data = {**result, "observed": watch.values}
    if len(watch.identity) == 2 and watch.identity != initial.identity:
        return HardwareObservation("unknown", {**data, "reason": "identity_changed"})
    if reason == "ready":
        return HardwareObservation("confirmed", data)
    if watch.status == "ready":
        reason = "readback_mismatch"
    return HardwareObservation("unknown", {**data, "reason": reason})


async def _read_independent_list(
    uri: str,
    timeout: float,
    initial: StateWatch,
    request: _ListRequest,
    keys: Iterable[str] = (),
) -> tuple[_WorkflowWatch, tuple[str, ...] | None, str]:
    watch = _WorkflowWatch(keys)
    try:
        async with connection(uri, timeout) as socket:
            reason = await observe(socket, watch, timeout)
            if len(watch.identity) == 2 and watch.identity != initial.identity:
                return watch, None, "identity_changed"
            if reason != "ready":
                return watch, None, reason
            entries, reason = await _request_list(socket, watch, request, timeout)
    except CONNECTION_ERRORS:
        return watch, None, "connection_error"
    if len(watch.identity) == 2 and watch.identity != initial.identity:
        return watch, None, "identity_changed"
    return watch, entries, reason


async def _change_show_listing(
    target: str, config: ShowOptions, *, create: bool
) -> HardwareObservation:
    uri = websocket_uri(target)
    result = {"show": config.show, "attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, _SHOW_LIST, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        current = watch.values[_CURRENT_SHOW]
        if not isinstance(current, str) or current not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "active_show_not_listed"})
        present = config.show in entries
        if create:
            if present:
                return HardwareObservation("not_sent", {**result, "reason": "name_already_exists"})
            return _WritePlan(f"CREATESHOW^{config.show}", {})
        if config.show == current:
            return HardwareObservation("not_sent", {**result, "reason": "show_active"})
        if config.show == _FACTORY_SHOW:
            return HardwareObservation("not_sent", {**result, "reason": "factory_show"})
        if not present:
            return HardwareObservation("not_sent", {**result, "reason": "name_not_listed"})
        for kind in ("snapshot", "cue"):
            items, reason = await _request_list(
                socket, watch, _show_items(kind, config.show), config.timeout
            )
            if items is None:
                return HardwareObservation("not_sent", {**result, "reason": reason})
            if any(kind != "snapshot" or item != _INITIAL_SNAPSHOT for item in items):
                return HardwareObservation("not_sent", {**result, "reason": "show_has_saved_items"})
            if watch.values[_CURRENT_SHOW] != current:
                return HardwareObservation("not_sent", {**result, "reason": "active_show_changed"})
        return _WritePlan(f"DELETESHOW^{config.show}", {})

    initial, plan = await _send_once(uri, config.timeout, (_CURRENT_SHOW,), prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    after, entries, reason = await _read_independent_list(
        uri,
        config.timeout,
        initial,
        _SHOW_LIST,
        (_CURRENT_SHOW,),
    )
    if entries is None:
        return HardwareObservation("unknown", {**result, "reason": reason})
    result["listed"] = config.show in entries
    result["active_show_after"] = after.values[_CURRENT_SHOW]
    if result["listed"] != create:
        return HardwareObservation("unknown", {**result, "reason": "show_listing_mismatch"})
    if result["active_show_after"] != initial.values[_CURRENT_SHOW]:
        return HardwareObservation("unknown", {**result, "reason": "active_show_changed"})
    result["verification"] = "listed_after_create" if create else "absent_after_delete"
    return HardwareObservation("confirmed", result)


async def create_show(target: str, config: ShowOptions) -> HardwareObservation:
    return await _change_show_listing(target, config, create=True)


async def delete_show(target: str, config: ShowOptions) -> HardwareObservation:
    return await _change_show_listing(target, config, create=False)


async def _recall(
    target: str,
    config: RecallShowOptions | RecallShowItemOptions,
    kind: Literal["show", "snapshot", "cue"],
    name: str,
) -> HardwareObservation:
    uri = websocket_uri(target)
    current_key = {"show": _CURRENT_SHOW, "snapshot": _CURRENT_SNAPSHOT, "cue": _CURRENT_CUE}[kind]
    request = _SHOW_LIST if kind == "show" else _show_items(kind, config.show)
    expected: dict[str, WireValue] = {_CURRENT_SHOW: config.show, current_key: name}
    for expectation in config.verify:
        expected.update(expectation.expected_values())
    result = {"show": config.show, "name": name, "kind": kind, "attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, request, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if kind != "show" and watch.values[_CURRENT_SHOW] != config.show:
            return HardwareObservation("not_sent", {**result, "reason": "show_not_active"})
        if name not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "name_not_listed"})
        command = (
            f"LOADSHOW^{name}" if kind == "show" else f"LOAD{kind.upper()}^{config.show}^{name}"
        )
        return _WritePlan(command, expected)

    initial, plan = await _send_once(uri, config.timeout, expected, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "selection_with_input_values" if config.verify else "active_selection"
    if config.verify:
        result["expected"] = plan.expected
    observation = await _check_state(uri, config.timeout, initial, plan.expected, result)
    if observation.status == "confirmed" and all(
        wire_equal(initial.values[key], value) for key, value in expected.items()
    ):
        return HardwareObservation(
            "unknown",
            {
                **observation.data,
                "reason": "selection_already_active_before_recall",
            },
        )
    return observation


async def load_show(target: str, config: RecallShowOptions) -> HardwareObservation:
    return await _recall(target, config, "show", config.show)


async def recall_snapshot(target: str, config: RecallShowItemOptions) -> HardwareObservation:
    return await _recall(target, config, "snapshot", config.name)


async def recall_cue(target: str, config: RecallShowItemOptions) -> HardwareObservation:
    return await _recall(target, config, "cue", config.name)


async def _save_item(
    target: str, config: ShowItemOptions, kind: Literal["snapshot", "cue"], *, update: bool
) -> HardwareObservation:
    uri = websocket_uri(target)
    request = _show_items(kind, config.show)
    result = {"show": config.show, "name": config.name, "kind": kind, "attempted": False}
    if kind == "snapshot" and config.name == _INITIAL_SNAPSHOT:
        return HardwareObservation("not_sent", {**result, "reason": "initial_snapshot"})

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, request, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if watch.values[_CURRENT_SHOW] != config.show:
            return HardwareObservation("not_sent", {**result, "reason": "show_not_active"})
        if (config.name in entries) != update:
            reason = "name_not_listed" if update else "name_already_exists"
            return HardwareObservation("not_sent", {**result, "reason": reason})
        return _WritePlan(f"SAVE{kind.upper()}^{config.show}^{config.name}", {})

    initial, plan = await _send_once(uri, config.timeout, (_CURRENT_SHOW,), prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan

    _, entries, reason = await _read_independent_list(uri, config.timeout, initial, request)
    if entries is None:
        return HardwareObservation("unknown", {**result, "reason": reason})
    if config.name not in entries:
        return HardwareObservation("unknown", {**result, "reason": "name_not_listed_after_save"})
    result["verification"] = "listed_after_save"
    if update:
        return HardwareObservation("unknown", {**result, "reason": "content_readback_unavailable"})
    return HardwareObservation("confirmed", result)


async def create_snapshot(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _save_item(target, config, "snapshot", update=False)


async def update_snapshot(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _save_item(target, config, "snapshot", update=True)


async def create_cue(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _save_item(target, config, "cue", update=False)


async def update_cue(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _save_item(target, config, "cue", update=True)


async def _delete_item(
    target: str,
    config: ShowItemOptions,
    kind: Literal["snapshot", "cue"],
) -> HardwareObservation:
    uri = websocket_uri(target)
    result = {"show": config.show, "name": config.name, "kind": kind, "attempted": False}
    if kind == "snapshot" and config.name == _INITIAL_SNAPSHOT:
        return HardwareObservation("not_sent", {**result, "reason": "initial_snapshot"})
    active_key = _CURRENT_SNAPSHOT if kind == "snapshot" else _CURRENT_CUE
    keys = (_CURRENT_SHOW, active_key)
    request = _show_items(kind, config.show)

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, request, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if watch.values[_CURRENT_SHOW] != config.show:
            return HardwareObservation("not_sent", {**result, "reason": "show_not_active"})
        selected = watch.values[active_key]
        if not isinstance(selected, str):
            return HardwareObservation("not_sent", {**result, "reason": "invalid_active_selection"})
        if selected == config.name:
            return HardwareObservation("not_sent", {**result, "reason": "item_active"})
        if config.name not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "name_not_listed"})
        return _WritePlan(f"DELETE{kind.upper()}^{config.show}^{config.name}", {})

    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    after, entries, reason = await _read_independent_list(
        uri, config.timeout, initial, request, keys
    )
    if entries is None:
        return HardwareObservation("unknown", {**result, "reason": reason})
    result["listed"] = config.name in entries
    result["active_selection_after"] = after.values
    if result["listed"]:
        return HardwareObservation("unknown", {**result, "reason": "item_still_listed"})
    if after.values != initial.values:
        return HardwareObservation("unknown", {**result, "reason": "active_selection_changed"})
    return HardwareObservation("confirmed", {**result, "verification": "absent_after_delete"})


async def delete_snapshot(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _delete_item(target, config, "snapshot")


async def delete_cue(target: str, config: ShowItemOptions) -> HardwareObservation:
    return await _delete_item(target, config, "cue")


async def _rename_listing(
    target: str,
    config: RenameShowOptions | RenameShowItemOptions,
    kind: Literal["show", "snapshot", "cue"],
) -> HardwareObservation:
    uri = websocket_uri(target)
    new_name = config.new_name
    if kind == "show":
        old_name = config.show
        request = _SHOW_LIST
        active_key = _CURRENT_SHOW
        reserved_name = None
        command = f"RENAMESHOW^{old_name}^{new_name}"
    else:
        assert isinstance(config, RenameShowItemOptions)
        old_name = config.name
        request = _show_items(kind, config.show)
        active_key = _CURRENT_SNAPSHOT if kind == "snapshot" else _CURRENT_CUE
        reserved_name = _INITIAL_SNAPSHOT
        command = f"RENAME{kind.upper()}^{config.show}^{old_name}^{config.show}^{new_name}"
    result = {
        "show": config.show,
        "kind": kind,
        "name": old_name,
        "new_name": new_name,
        "attempted": False,
    }
    if old_name != old_name.strip(" ") or config.show != config.show.strip(" "):
        return HardwareObservation("not_sent", {**result, "reason": "firmware_trims_source_name"})
    if reserved_name in (old_name, new_name):
        return HardwareObservation("not_sent", {**result, "reason": "reserved_name"})

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, request, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if old_name not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "name_not_listed"})
        if old_name == new_name:
            return HardwareObservation("already_set", result)
        if new_name in entries:
            return HardwareObservation("not_sent", {**result, "reason": "name_already_exists"})
        expected = dict(watch.values)
        if expected[_CURRENT_SHOW] == config.show and expected[active_key] == old_name:
            expected[active_key] = new_name
        return _WritePlan(command, expected)

    initial, plan = await _send_once(uri, config.timeout, _SHOW_KEYS, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    after, entries, reason = await _read_independent_list(
        uri, config.timeout, initial, request, _SHOW_KEYS
    )
    if entries is None:
        return HardwareObservation("unknown", {**result, "reason": reason})
    result["old_name_listed"] = old_name in entries
    result["new_name_listed"] = new_name in entries
    result["active_selection_after"] = after.values
    if result["old_name_listed"] or not result["new_name_listed"]:
        return HardwareObservation("unknown", {**result, "reason": "rename_listing_mismatch"})
    result["verification"] = "renamed_in_list"
    if after.values == initial.values and after.values != plan.expected and kind != "cue":
        return await _update_renamed_active_label(
            uri, config.timeout, initial, plan, request, active_key, result
        )
    if after.values != plan.expected:
        reason = (
            "active_cue_label_still_old"
            if kind == "cue" and after.values == initial.values
            else "active_selection_mismatch"
        )
        return HardwareObservation("unknown", {**result, "reason": reason})
    return HardwareObservation("confirmed", result)


async def _update_renamed_active_label(
    uri: str,
    timeout: float,
    initial: StateWatch,
    rename: _WritePlan,
    request: _ListRequest,
    active_key: str,
    result: dict,
) -> HardwareObservation:
    old_name, new_name = result["name"], result["new_name"]
    label = {"attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, request, timeout)
        if watch.identity != initial.identity:
            reason = "identity_changed"
        elif entries is not None:
            label["observed"] = dict(watch.values)
            result["old_name_listed"] = old_name in entries
            result["new_name_listed"] = new_name in entries
            if result["old_name_listed"] or not result["new_name_listed"]:
                reason = "rename_listing_changed"
            elif watch.values == rename.expected:
                return HardwareObservation("already_set", label)
            elif watch.values == initial.values:
                return _WritePlan(f"SETS^{active_key}^{new_name}", rename.expected)
            else:
                reason = "active_selection_changed"
        return HardwareObservation("not_sent", {**label, "reason": reason})

    _, dispatch = await _send_once(uri, timeout, _SHOW_KEYS, prepare, label)
    if isinstance(dispatch, HardwareObservation):
        label = {"status": dispatch.status, **dispatch.data}
    else:
        after, entries, reason = await _read_independent_list(
            uri, timeout, initial, request, _SHOW_KEYS
        )
        label["observed"] = after.values
        if entries is not None:
            result["old_name_listed"] = old_name in entries
            result["new_name_listed"] = new_name in entries
            if result["old_name_listed"] or not result["new_name_listed"]:
                reason = "rename_listing_changed"
            elif after.values == rename.expected:
                label["status"] = "confirmed"
            else:
                reason = "active_selection_mismatch"
        if "status" not in label:
            label.update(status="unknown", reason=reason)
    if label.get("reason") == "rename_listing_changed":
        result["verification"] = "rename_observed_before_listing_changed"
    result["selection_update"] = label
    result["active_selection_after"] = label.get("observed", result["active_selection_after"])
    if label["status"] in ("confirmed", "already_set"):
        return HardwareObservation("confirmed", result)
    return HardwareObservation(
        "unknown", {**result, "reason": "active_selection_update_unconfirmed"}
    )


async def rename_show(target: str, config: RenameShowOptions) -> HardwareObservation:
    return await _rename_listing(target, config, "show")


async def rename_snapshot(target: str, config: RenameShowItemOptions) -> HardwareObservation:
    return await _rename_listing(target, config, "snapshot")


async def rename_cue(target: str, config: RenameShowItemOptions) -> HardwareObservation:
    return await _rename_listing(target, config, "cue")


async def _set_recording(target: str, config: RecordOptions, *, multitrack: bool):
    uri = websocket_uri(target)
    busy, present, recording, command = (
        (_MTK_BUSY, _MTK_PRESENT, _MTK_RECORDING, "MTK_REC_TOGGLE")
        if multitrack
        else (_STEREO_BUSY, _STEREO_PRESENT, _STEREO_RECORDING, "RECTOGGLE")
    )
    keys = (busy, present, recording, *((_MTK_PLAYER,) if multitrack else ()))
    result = {"requested_active": config.active, "attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        baseline = watch.values[recording]
        if baseline not in (0, 1):
            return HardwareObservation("not_sent", {**result, "reason": "invalid_recording_state"})
        result["previous_active"] = bool(baseline)
        result["media_present"] = watch.values[present] == 1
        if config.expected_active is not None and baseline != config.expected_active:
            return HardwareObservation("not_sent", {**result, "reason": "recording_state_changed"})
        if baseline == config.active:
            if not config.active and watch.values[present] != 0 and watch.values[busy] != 0:
                return HardwareObservation(
                    "unknown", {**result, "reason": "recording_flush_pending"}
                )
            return HardwareObservation("already_set", result)
        if watch.values[present] != 1:
            return HardwareObservation("not_sent", {**result, "reason": "media_not_present"})
        if watch.values[busy] != 0:
            return HardwareObservation("not_sent", {**result, "reason": "recorder_busy"})
        if multitrack and watch.values[_MTK_PLAYER] != 0:
            return HardwareObservation(
                "not_sent", {**result, "reason": "multitrack_player_not_stopped"}
            )
        expected = {recording: config.active, present: 1}
        if not config.active:
            expected[busy] = 0
        notices = _MULTITRACK_RECORDING_ERRORS if multitrack else _STEREO_RECORDING_ERRORS
        return _WritePlan(command, expected, notice_field=recording, notices=notices)

    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "recorder_state"
    observation = await _check_state(uri, config.timeout, initial, plan.expected, result)
    values = observation.data.get("observed", {})
    if observation.data.get("reason") == "readback_mismatch" and "device_notice" in result:
        return HardwareObservation(
            "unknown", {**observation.data, "reason": "device_reported_recording_error"}
        )
    if (
        not config.active
        and observation.data.get("reason") == "readback_mismatch"
        and values.get(recording) == 0
        and values.get(present) == 1
        and values.get(busy) not in (0, None)
    ):
        return HardwareObservation(
            "unknown",
            {**observation.data, "reason": "recording_flush_pending"},
        )
    return observation


async def set_stereo_recording(target: str, config: RecordOptions) -> HardwareObservation:
    return await _set_recording(target, config, multitrack=False)


async def set_multitrack_recording(target: str, config: RecordOptions) -> HardwareObservation:
    return await _set_recording(target, config, multitrack=True)


async def _set_player(target: str, config: PlayerOptions, *, multitrack: bool):
    uri = websocket_uri(target)
    if multitrack:
        player, present, session, prefix, paused = _MTK_PLAYER, _MTK_PRESENT, _MTK_SESSION, "MTK", 1
    else:
        player, present, session, prefix, paused = (
            _STEREO_PLAYER,
            _STEREO_PRESENT,
            _STEREO_TRACK,
            "MEDIA",
            3,
        )
    action, wanted = {"playing": ("PLAY", 2), "paused": ("PAUSE", paused), "stopped": ("STOP", 0)}[
        config.state
    ]
    keys = [player, present]
    if multitrack:
        keys.extend((_MTK_RECORDING, _MTK_BUSY))
    if config.state == "playing":
        keys.append(session)
        if not multitrack:
            keys.append(_STEREO_PLAYLIST)
    result = {"requested_state": config.state, "attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        baseline = watch.values[player]
        if baseline not in (0, paused, 2):
            return HardwareObservation("not_sent", {**result, "reason": "unknown_player_state"})
        if baseline == wanted:
            return HardwareObservation("already_set", result)
        if watch.values[present] != 1:
            return HardwareObservation("not_sent", {**result, "reason": "media_not_present"})
        if config.state == "paused" and baseline != 2:
            return HardwareObservation("not_sent", {**result, "reason": "player_not_playing"})
        if multitrack and any(watch.values[key] != 0 for key in (_MTK_RECORDING, _MTK_BUSY)):
            return HardwareObservation("not_sent", {**result, "reason": "recorder_busy"})
        expected = {player: wanted, present: 1}
        if config.state == "playing":
            selected = watch.values[session]
            if not isinstance(selected, str) or not selected:
                return HardwareObservation("not_sent", {**result, "reason": "media_not_selected"})
            if multitrack:
                expected[_MTK_PLAYING] = selected
            else:
                expected[_STEREO_TRACK] = selected
                expected[_STEREO_PLAYLIST] = watch.values[_STEREO_PLAYLIST]
        if multitrack and config.state == "playing":
            return _WritePlan(
                f"{prefix}_{action}",
                expected,
                notice_field=player,
                notices=frozenset((_INVALID_SESSION,)),
            )
        return _WritePlan(f"{prefix}_{action}", expected)

    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "player_state"
    observation = await _check_state(uri, config.timeout, initial, plan.expected, result)
    if observation.status == "unknown" and "device_notice" in result:
        return HardwareObservation(
            "unknown",
            {**observation.data, "reason": "device_reported_invalid_session"},
        )
    return observation


async def set_stereo_player(target: str, config: PlayerOptions) -> HardwareObservation:
    return await _set_player(target, config, multitrack=False)


async def set_multitrack_player(target: str, config: PlayerOptions) -> HardwareObservation:
    return await _set_player(target, config, multitrack=True)


async def _seek_player(
    target: str, config: SeekOptions, *, multitrack: bool
) -> HardwareObservation:
    if multitrack:
        command = "MTK_JUMP_TO"
        present, player, length, position = _MTK_PRESENT, _MTK_PLAYER, _MTK_LENGTH, _MTK_POSITION
        identities = (_MTK_SESSION, _MTK_PLAYING)
        busy = (_MTK_RECORDING, _MTK_BUSY)
        paused = 1
    else:
        command = "MEDIA_JUMP_TO"
        present, player = _STEREO_PRESENT, _STEREO_PLAYER
        length, position = _STEREO_LENGTH, _STEREO_POSITION
        identities = (_STEREO_TRACK, _STEREO_PLAYLIST)
        busy = ()
        paused = 3
    uri = websocket_uri(target)
    loop = asyncio.get_running_loop()
    prepared_at = 0.0
    result = {"requested_position": config.position, "attempted": False}
    keys = (position, length, present, player, *identities, *busy)

    async def prepare(socket, watch: _WorkflowWatch):
        nonlocal prepared_at
        state = watch.values
        if state[present] != 1:
            return HardwareObservation("not_sent", {**result, "reason": "media_not_present"})
        if state[player] not in (0, 2, paused):
            return HardwareObservation("not_sent", {**result, "reason": "unknown_player_state"})
        if any(state[key] != 0 for key in busy):
            return HardwareObservation("not_sent", {**result, "reason": "recorder_busy"})
        duration, current = state[length], state[position]
        media_key = _MTK_PLAYING if multitrack and state[player] != 0 else identities[0]
        media_name = state[media_key]
        if (
            not isinstance(duration, (int, float))
            or duration <= 0
            or not isinstance(current, (int, float))
            or not 0 <= current <= 1
            or not isinstance(media_name, str)
            or not media_name
        ):
            return HardwareObservation("not_sent", {**result, "reason": "media_not_loaded"})
        if state[player] != 2 and wire_equal(current, config.position):
            return HardwareObservation("already_set", {**result, "observed": dict(state)})
        prepared_at = loop.time()
        return _WritePlan(f"{command}^{config.position}", {**state, position: config.position})

    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "track_position"
    if initial.values[player] != 2:
        return await _check_state(uri, config.timeout, initial, plan.expected, result)

    def matches(state: StateWatch) -> bool:
        if any(
            not wire_equal(state.values.get(key), value)
            for key, value in plan.expected.items()
            if key != position
        ):
            return False
        observed = state.values[position]
        if not isinstance(observed, (int, float)) or not 0 <= observed <= 1:
            return False
        advances = (loop.time() - prepared_at) / float(initial.values[length])
        target = config.position
        former = float(initial.values[position])
        # A running track advances between dispatch and readback. A position
        # that could also be ordinary playback does not prove a seek.
        return target - 1e-6 <= observed <= min(
            1.0, target + advances + 1e-6
        ) and not former - 1e-6 <= observed <= min(1.0, former + advances + 1e-6)

    return await _check_state(uri, config.timeout, initial, plan.expected, result, matches=matches)


async def seek_stereo_player(target: str, config: SeekOptions) -> HardwareObservation:
    return await _seek_player(target, config, multitrack=False)


async def seek_multitrack_player(target: str, config: SeekOptions) -> HardwareObservation:
    return await _seek_player(target, config, multitrack=True)


async def select_stereo_track(target: str, config: SelectStereoTrackOptions) -> HardwareObservation:
    uri = websocket_uri(target)
    expected = {_STEREO_PLAYLIST: config.playlist, _STEREO_TRACK: config.track}
    result = {
        "requested_playlist": config.playlist,
        "requested_track": config.track,
        "attempted": False,
    }

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, _PLAYLISTS, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if config.playlist not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "playlist_not_listed"})
        entries, reason = await _request_list(
            socket,
            watch,
            _playlist_tracks(config.playlist),
            config.timeout,
        )
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if config.track not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "track_not_listed"})
        if all(watch.values[key] == value for key, value in expected.items()):
            return HardwareObservation("already_set", result)
        if watch.values[_STEREO_PRESENT] != 1:
            return HardwareObservation("not_sent", {**result, "reason": "media_not_present"})
        if watch.values[_STEREO_PLAYER] not in (0, 3):
            return HardwareObservation(
                "not_sent", {**result, "reason": "stereo_player_active_or_unknown"}
            )
        return _WritePlan(f"MEDIA_SWITCH_TRACK^{config.playlist}^{config.track}", expected)

    keys = (*expected, _STEREO_PRESENT, _STEREO_PLAYER)
    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "selected_track"
    return await _check_state(uri, config.timeout, initial, plan.expected, result)


async def select_multitrack_session(
    target: str, config: SelectSessionOptions
) -> HardwareObservation:
    uri = websocket_uri(target)
    result = {"requested_session": config.session, "attempted": False}

    async def prepare(socket, watch: _WorkflowWatch):
        entries, reason = await _request_list(socket, watch, _SESSIONS, config.timeout)
        if entries is None:
            return HardwareObservation("not_sent", {**result, "reason": reason})
        if config.session not in entries:
            return HardwareObservation("not_sent", {**result, "reason": "name_not_listed"})
        if watch.values[_MTK_SESSION] == config.session:
            return HardwareObservation("already_set", result)
        if watch.values[_MTK_PRESENT] != 1:
            return HardwareObservation("not_sent", {**result, "reason": "media_not_present"})
        if any(watch.values[key] != 0 for key in (_MTK_PLAYER, _MTK_RECORDING, _MTK_BUSY)):
            return HardwareObservation(
                "not_sent", {**result, "reason": "multitrack_transport_active"}
            )
        return _WritePlan(f"MTK_SELECT^{config.session}", {_MTK_SESSION: config.session})

    keys = (_MTK_SESSION, _MTK_PRESENT, _MTK_PLAYER, _MTK_RECORDING, _MTK_BUSY)
    initial, plan = await _send_once(uri, config.timeout, keys, prepare, result)
    if isinstance(plan, HardwareObservation):
        return plan
    result["verification"] = "selected_session"
    return await _check_state(uri, config.timeout, initial, plan.expected, result)


async def set_soundcheck(target: str, config: SoundcheckOptions) -> HardwareObservation:
    requested = {_SOUNDCHECK: config.active}

    def plan(state: StateWatch):
        return requested if state.values[_SOUNDCHECK] in (0, 1) else "invalid_soundcheck_state"

    return await apply_settings(target, config.timeout, requested, plan=plan)


async def arm_track(target: str, config: ArmTrackOptions) -> HardwareObservation:
    stem = "i" if config.source == "input" else "l"
    key = f"{stem}.{config.channel - 1}.mtkrec"
    requested = {key: config.active}

    def plan(state: StateWatch):
        if state.values[key] not in (0, 1):
            return "invalid_track_arm_state"
        if any(state.values[key] != 0 for key in (_MTK_RECORDING, _MTK_BUSY)):
            return "recorder_busy"
        return requested

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=(_MTK_RECORDING, _MTK_BUSY),
        plan=plan,
    )


WORKFLOW_OPERATIONS = (
    HardwareWriteOperation(
        "mixer.show.create", "Create a show without loading it", ShowOptions, create_show
    ),
    HardwareWriteOperation("mixer.show.load", "Load a show", RecallShowOptions, load_show),
    HardwareWriteOperation("mixer.show.rename", "Rename a show", RenameShowOptions, rename_show),
    HardwareWriteOperation(
        "mixer.show.delete", "Delete an inactive empty show", ShowOptions, delete_show
    ),
    HardwareWriteOperation(
        "mixer.snapshot.recall", "Recall a snapshot", RecallShowItemOptions, recall_snapshot
    ),
    HardwareWriteOperation(
        "mixer.snapshot.create", "Create a snapshot", ShowItemOptions, create_snapshot
    ),
    HardwareWriteOperation(
        "mixer.snapshot.update", "Update a snapshot", ShowItemOptions, update_snapshot
    ),
    HardwareWriteOperation(
        "mixer.snapshot.rename", "Rename a snapshot", RenameShowItemOptions, rename_snapshot
    ),
    HardwareWriteOperation(
        "mixer.snapshot.delete", "Delete an inactive snapshot", ShowItemOptions, delete_snapshot
    ),
    HardwareWriteOperation("mixer.cue.recall", "Recall a cue", RecallShowItemOptions, recall_cue),
    HardwareWriteOperation("mixer.cue.create", "Create a cue", ShowItemOptions, create_cue),
    HardwareWriteOperation("mixer.cue.update", "Update a cue", ShowItemOptions, update_cue),
    HardwareWriteOperation("mixer.cue.rename", "Rename a cue", RenameShowItemOptions, rename_cue),
    HardwareWriteOperation(
        "mixer.cue.delete", "Delete an inactive cue", ShowItemOptions, delete_cue
    ),
    HardwareWriteOperation(
        "mixer.recorder.stereo.set",
        "Set stereo recording state",
        RecordOptions,
        set_stereo_recording,
    ),
    HardwareWriteOperation(
        "mixer.recorder.multitrack.set",
        "Set multitrack recording state",
        RecordOptions,
        set_multitrack_recording,
    ),
    HardwareWriteOperation(
        "mixer.recorder.multitrack.arm",
        "Set a physical input track’s record arm",
        ArmTrackOptions,
        arm_track,
    ),
    HardwareWriteOperation(
        "mixer.player.stereo.set", "Set stereo playback state", PlayerOptions, set_stereo_player
    ),
    HardwareWriteOperation(
        "mixer.player.stereo.track.select",
        "Select a stereo track",
        SelectStereoTrackOptions,
        select_stereo_track,
    ),
    HardwareWriteOperation(
        "mixer.player.stereo.seek", "Seek in stereo playback", SeekOptions, seek_stereo_player
    ),
    HardwareWriteOperation(
        "mixer.player.multitrack.set",
        "Set multitrack playback state",
        PlayerOptions,
        set_multitrack_player,
    ),
    HardwareWriteOperation(
        "mixer.player.multitrack.session.select",
        "Select a multitrack session",
        SelectSessionOptions,
        select_multitrack_session,
    ),
    HardwareWriteOperation(
        "mixer.player.multitrack.seek",
        "Seek in multitrack playback",
        SeekOptions,
        seek_multitrack_player,
    ),
    HardwareWriteOperation(
        "mixer.soundcheck.set", "Set soundcheck mode", SoundcheckOptions, set_soundcheck
    ),
)
