import asyncio

import pytest
from pydantic import ValidationError
from websockets.asyncio.server import serve

from kirabridge.hardware.ui24r_workflows import WORKFLOW_OPERATIONS, read_workflows

OPERATIONS = {operation.id: operation for operation in WORKFLOW_OPERATIONS}


class MixerFixture:
    def __init__(self):
        self.frames: list[tuple[int, str]] = []
        self.connection_count = 0
        self.ignore_effects = False
        self.invalid_multitrack_session = False
        self.recording_notice = None
        self.pending_record_flush = False
        self.seek_switches_track = False
        self.create_activates_show = False
        self.ignore_active_label_update = False
        self.external_rename_on_connection = None
        self.external_select_on_connection = None
        self.withhold_reply = set()
        self.recall_values: dict[tuple[str, ...], dict] = {}
        self.identity = {"model": "ui24", "firmware": "3.3.8293-ui24"}
        self.state = {
            "var.currentShow": "Fixture",
            "var.currentSnapshot": "Start",
            "var.currentCue": "",
            "var.present": 1,
            "var.isRecording": 0,
            "var.recBusy": 0,
            "var.currentState": 0,
            "var.currentTrack": "Song",
            "var.currentPlaylist": "Set",
            "var.currentLength": 120,
            "var.currentTrackPos": 0.125,
            "var.mtk.present": 1,
            "var.mtk.rec.currentState": 0,
            "var.mtk.rec.busy": 0,
            "var.mtk.currentState": 0,
            "var.mtk.session": "First",
            "var.mtk.playsession": "",
            "var.mtk.currentLength": 90,
            "var.mtk.currentTrackPos": 0.25,
            "var.mtk.soundcheck": 0,
            "i.0.mtkrec": 0,
            "i.0.mix": 0.25,
            "i.0.mute": 0,
        }
        self.lists = {
            "SHOWLIST": ("Fixture", "Other"),
            "SNAPSHOTLIST^Fixture": ("Start", "End"),
            "SNAPSHOTLIST^Other": ("Start",),
            "CUELIST^Fixture": (),
            "CUELIST^Other": (),
            "MEDIA_GET_PLISTS": ("Set",),
            "MEDIA_GET_PLIST_TRACKS^Set": ("Song", "Another song"),
            "MTK_GET_SESSIONS": ("First", "Second"),
            "MTK_GET_FILES": ("01 Kick.wav",),
        }

    async def serve(self, socket):
        self.connection_count += 1
        session = self.connection_count
        if session == self.external_rename_on_connection:
            self.lists["SHOWLIST"] = tuple(
                "External" if name == "New" else name for name in self.lists["SHOWLIST"]
            )
        if session == self.external_select_on_connection:
            self.state["var.currentShow"] = "Other"
        entries = {**self.identity, **self.state}
        wire = [
            f"{'SETS' if isinstance(value, str) else 'SETD'}^{key}^{value}"
            for key, value in entries.items()
        ]
        await socket.send("3:::" + "\n".join(wire))
        async for message in socket:
            self.frames.append((session, message))
            assert message.startswith("3:::")
            body = message[4:]
            if body == "ALIVE" or body in self.withhold_reply:
                continue
            if body in self.lists:
                await self._reply_list(socket, body)
            elif body == "MTK_PLAY" and self.invalid_multitrack_session:
                await socket.send("3:::MSG^Session folder is corrupt or incomplete")
            elif body in ("RECTOGGLE", "MTK_REC_TOGGLE") and self.recording_notice:
                await socket.send(f"3:::MSG^{self.recording_notice}")
            elif self.ignore_effects:
                # The writer sees an echo but a new session still reads the old value.
                await socket.send(message)
            else:
                self._apply(body)

    async def _reply_list(self, socket, body):
        reply = {
            "MEDIA_GET_PLISTS": "PLISTS",
            "MEDIA_GET_PLIST_TRACKS^Set": "PLIST_TRACKS^Set",
        }.get(body, body)
        messages = [f"{reply}^{'^'.join(self.lists[body])}"]
        if body == "SNAPSHOTLIST^Fixture":
            messages.insert(0, "SNAPSHOTLIST^Other^Wrong parent")
        await socket.send("3:::" + "\n".join(messages))

    def _apply(self, body):
        command, *args = body.split("^")
        if command in ("LOADSHOW", "LOADSNAPSHOT", "LOADCUE"):
            key = {
                "LOADSHOW": "var.currentShow",
                "LOADSNAPSHOT": "var.currentSnapshot",
                "LOADCUE": "var.currentCue",
            }[command]
            self.state[key] = args[-1]
            self.state.update(self.recall_values.get((command, *args), {}))
        elif command == "CREATESHOW":
            name = args[0]
            self.lists["SHOWLIST"] += (name,)
            self.lists[f"SNAPSHOTLIST^{name}"] = ("* Init *",)
            self.lists[f"CUELIST^{name}"] = ()
            if self.create_activates_show:
                self.state["var.currentShow"] = name
        elif command == "DELETESHOW":
            name = args[0]
            self.lists["SHOWLIST"] = tuple(show for show in self.lists["SHOWLIST"] if show != name)
            del self.lists[f"SNAPSHOTLIST^{name}"]
            del self.lists[f"CUELIST^{name}"]
        elif command == "RENAMESHOW":
            previous, new = args
            self.lists["SHOWLIST"] = tuple(
                new if show == previous else show for show in self.lists["SHOWLIST"]
            )
            for kind in ("SNAPSHOTLIST", "CUELIST"):
                self.lists[f"{kind}^{new}"] = self.lists.pop(f"{kind}^{previous}")
        elif command in ("RENAMESNAPSHOT", "RENAMECUE"):
            show, previous, destination_show, new = args
            assert show == destination_show
            listing = f"{command[6:]}LIST^{show}"
            self.lists[listing] = tuple(
                new if item == previous else item for item in self.lists[listing]
            )
        elif command == "SETS" and args[0] in ("var.currentShow", "var.currentSnapshot"):
            if not self.ignore_active_label_update:
                self.state[args[0]] = args[1]
        elif command in ("SAVECUE", "SAVESNAPSHOT"):
            show, name = args
            listing = f"{command[4:]}LIST^{show}"
            self.lists[listing] = tuple(dict.fromkeys((*self.lists[listing], name)))
        elif command in ("DELETESNAPSHOT", "DELETECUE"):
            show, name = args
            listing = f"{command[6:]}LIST^{show}"
            self.lists[listing] = tuple(item for item in self.lists[listing] if item != name)
        elif command in ("RECTOGGLE", "MTK_REC_TOGGLE"):
            key = "var.isRecording" if command == "RECTOGGLE" else "var.mtk.rec.currentState"
            self.state[key] = 1 - self.state[key]
            if command == "MTK_REC_TOGGLE" and self.pending_record_flush and self.state[key] == 0:
                self.state["var.mtk.rec.busy"] = 1
        elif command == "MTK_SELECT":
            self.state["var.mtk.session"] = args[0]
        elif command == "MEDIA_SWITCH_TRACK":
            self.state["var.currentPlaylist"], self.state["var.currentTrack"] = args
        elif command in ("MTK_JUMP_TO", "MEDIA_JUMP_TO"):
            key = "var.mtk.currentTrackPos" if command == "MTK_JUMP_TO" else "var.currentTrackPos"
            self.state[key] = float(args[0])
            if self.seek_switches_track:
                self.state["var.currentTrack"] = "Another song"
        elif command in ("MTK_PLAY", "MTK_PAUSE", "MTK_STOP"):
            self.state["var.mtk.currentState"] = {"MTK_PLAY": 2, "MTK_PAUSE": 1, "MTK_STOP": 0}[
                command
            ]
            if command == "MTK_PLAY":
                self.state["var.mtk.playsession"] = self.state["var.mtk.session"]
        elif command == "SETD":
            self.state[args[0]] = int(args[1])
        else:
            pytest.fail(f"Unexpected simulated mixer frame {body!r}")


@pytest.fixture
async def mixer():
    backend = MixerFixture()
    async with serve(backend.serve, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        yield backend, f"127.0.0.1:{port}"


async def perform(target, operation, **options):
    return await OPERATIONS[operation].write(target, {"timeout": 0.1, **options})


async def test_read_fresh_per_client_lists_and_distinguish_empty(mixer):
    backend, target = mixer
    result = await read_workflows(target, 0.5, include_lists=True)
    assert result.status == "ready"
    assert result.data["shows"]["current_snapshot"] == "Start"
    assert result.data["lists"]["snapshots"] == ["Start", "End"]
    assert result.data["lists"]["cues"] == []
    assert result.data["lists"]["tracks"] == ["Song", "Another song"]
    assert result.data["lists"]["files"] == ["01 Kick.wav"]
    assert all(session == 1 for session, _ in backend.frames)


async def test_read_missing_list_is_not_empty(mixer):
    backend, target = mixer
    backend.withhold_reply.add("CUELIST^Fixture")
    result = await read_workflows(target, 0.1, include_lists=True)
    assert result.status == "waiting_for_state"
    assert result.data["lists"]["cues"] is None
    assert result.data["lists"]["snapshots"] == ["Start", "End"]


async def test_snapshot_recall_requires_membership_and_independent_active_selection(mixer):
    backend, target = mixer
    result = await perform(target, "mixer.snapshot.recall", show="Fixture", name="End")
    assert result.status == "confirmed"
    assert result.data["verification"] == "active_selection"
    assert result.data["observed"]["var.currentSnapshot"] == "End"
    assert backend.connection_count == 2
    assert backend.frames == [(1, "3:::SNAPSHOTLIST^Fixture"), (1, "3:::LOADSNAPSHOT^Fixture^End")]


@pytest.mark.parametrize(
    "name,show,reason",
    [
        ("Wrong parent", "Fixture", "name_not_listed"),
        ("Start", "Other", "show_not_active"),
    ],
)
async def test_snapshot_recall_rejects_missing_or_inactive_show_target(mixer, name, show, reason):
    backend, target = mixer
    result = await perform(target, "mixer.snapshot.recall", show=show, name=name)
    assert result.status == "not_sent"
    assert result.data["reason"] == reason
    assert backend.frames == [(1, f"3:::SNAPSHOTLIST^{show}")]


async def test_already_selected_snapshot_name_does_not_confirm_recall_contents(mixer):
    backend, target = mixer
    result = await perform(target, "mixer.snapshot.recall", show="Fixture", name="Start")
    assert result.status == "unknown"
    assert result.data["reason"] == "selection_already_active_before_recall"
    assert backend.frames.count((1, "3:::LOADSNAPSHOT^Fixture^Start")) == 1


async def test_same_name_recall_can_confirm_an_independently_observed_input_change(mixer):
    backend, target = mixer
    backend.recall_values[("LOADSNAPSHOT", "Fixture", "Start")] = {"i.0.mix": 0.375, "i.0.mute": 1}
    result = await perform(
        target,
        "mixer.snapshot.recall",
        show="Fixture",
        name="Start",
        verify=[{"channel": 1, "fader_normalized": 0.375, "mute": True}],
    )
    assert result.status == "confirmed"
    assert result.data["verification"] == "selection_with_input_values"
    assert result.data["observed"]["i.0.mix"] == 0.375
    assert result.data["observed"]["i.0.mute"] == 1
    assert backend.frames.count((1, "3:::LOADSNAPSHOT^Fixture^Start")) == 1


async def test_changed_selection_does_not_confirm_wrong_recalled_input(mixer):
    backend, target = mixer
    result = await perform(
        target,
        "mixer.snapshot.recall",
        show="Fixture",
        name="End",
        verify=[{"channel": 1, "fader_normalized": 0.375}],
    )
    assert result.status == "unknown"
    assert result.data["reason"] == "readback_mismatch"
    assert result.data["observed"]["var.currentSnapshot"] == "End"
    assert result.data["observed"]["i.0.mix"] == 0.25
    assert backend.frames.count((1, "3:::LOADSNAPSHOT^Fixture^End")) == 1


@pytest.mark.parametrize(
    "verify",
    [
        [{"channel": 1}],
        [{"channel": 1, "gain": 0.2}],
        [{"channel": 1, "mute": True}, {"channel": 1, "pan": 0.5}],
    ],
)
async def test_recall_expectations_require_unique_inputs_and_supported_fields(mixer, verify):
    backend, target = mixer
    with pytest.raises(ValidationError):
        await perform(target, "mixer.snapshot.recall", show="Fixture", name="End", verify=verify)
    assert backend.connection_count == 0


async def test_create_and_update_use_distinct_membership_postconditions(mixer):
    backend, target = mixer
    result = await perform(target, "mixer.cue.create", show="Fixture", name="New")
    assert result.status == "confirmed"
    assert result.data["verification"] == "listed_after_save"
    assert backend.frames == [
        (1, "3:::CUELIST^Fixture"),
        (1, "3:::SAVECUE^Fixture^New"),
        (2, "3:::CUELIST^Fixture"),
    ]

    existing = await perform(target, "mixer.cue.create", show="Fixture", name="New")
    assert existing.status == "not_sent"
    assert existing.data["reason"] == "name_already_exists"

    update = await perform(target, "mixer.cue.update", show="Fixture", name="New")
    assert update.status == "unknown"
    assert update.data["reason"] == "content_readback_unavailable"
    assert [frame for _, frame in backend.frames].count("3:::SAVECUE^Fixture^New") == 2


async def test_create_load_switch_back_and_delete_disposable_show(mixer):
    backend, target = mixer
    created = await perform(target, "mixer.show.create", show="Disposable")
    assert created.status == "confirmed"
    assert created.data["active_show_after"] == "Fixture"
    assert created.data["verification"] == "listed_after_create"
    assert [frame for _, frame in backend.frames] == [
        "3:::SHOWLIST",
        "3:::CREATESHOW^Disposable",
        "3:::SHOWLIST",
    ]
    assert (await perform(target, "mixer.show.load", show="Disposable")).status == "confirmed"
    blocked = await perform(target, "mixer.show.delete", show="Disposable")
    assert blocked.status == "not_sent"
    assert blocked.data["reason"] == "show_active"
    assert (await perform(target, "mixer.show.load", show="Fixture")).status == "confirmed"
    removed = await perform(target, "mixer.show.delete", show="Disposable")
    assert removed.status == "confirmed"
    assert removed.data["verification"] == "absent_after_delete"
    assert removed.data["active_show_after"] == "Fixture"
    assert [frame for _, frame in backend.frames].count("3:::DELETESHOW^Disposable") == 1


async def test_delete_show_does_not_cascade_into_saved_children(mixer):
    backend, target = mixer
    result = await perform(target, "mixer.show.delete", show="Other")
    assert result.status == "not_sent"
    assert result.data["reason"] == "show_has_saved_items"
    assert [frame for _, frame in backend.frames] == ["3:::SHOWLIST", "3:::SNAPSHOTLIST^Other"]


async def test_create_reports_an_unexpected_active_show_change(mixer):
    backend, target = mixer
    backend.create_activates_show = True
    result = await perform(target, "mixer.show.create", show="Disposable")
    assert result.status == "unknown"
    assert result.data["reason"] == "active_show_changed"
    assert result.data["listed"] is True
    assert result.data["active_show_after"] == "Disposable"
    assert [frame for _, frame in backend.frames] == [
        "3:::SHOWLIST",
        "3:::CREATESHOW^Disposable",
        "3:::SHOWLIST",
    ]


async def test_show_conflict_and_factory_show_are_refused_without_mutation(mixer):
    backend, target = mixer
    backend.lists["SHOWLIST"] += ("Default",)
    conflict = await perform(target, "mixer.show.create", show="Other")
    assert conflict.status == "not_sent"
    assert conflict.data["reason"] == "name_already_exists"
    factory = await perform(target, "mixer.show.delete", show="Default")
    assert factory.status == "not_sent"
    assert factory.data["reason"] == "factory_show"
    assert [frame for _, frame in backend.frames] == ["3:::SHOWLIST"] * 2


@pytest.mark.parametrize(
    "kind,options,listing,command,active_key,active_after",
    [
        (
            "show",
            {"show": "Other"},
            "SHOWLIST",
            "RENAMESHOW^Other^New",
            "var.currentShow",
            "Fixture",
        ),
        (
            "snapshot",
            {"show": "Fixture", "name": "Start"},
            "SNAPSHOTLIST^Fixture",
            "RENAMESNAPSHOT^Fixture^Start^Fixture^New",
            "var.currentSnapshot",
            "New",
        ),
        (
            "cue",
            {"show": "Other", "name": "Start"},
            "CUELIST^Other",
            "RENAMECUE^Other^Start^Other^New",
            "var.currentCue",
            "Start",
        ),
    ],
)
async def test_rename_checks_current_list_and_reads_back_using_a_new_connection(
    mixer, kind, options, listing, command, active_key, active_after
):
    backend, target = mixer
    backend.lists["CUELIST^Other"] = ("Start",)
    backend.state["var.currentCue"] = "Start"
    result = await perform(target, f"mixer.{kind}.rename", **options, new_name="New")
    assert result.status == "confirmed"
    assert result.data["verification"] == "renamed_in_list"
    assert result.data["old_name_listed"] is False
    assert result.data["new_name_listed"] is True
    assert result.data["active_selection_after"][active_key] == active_after
    expected_frames = [(1, f"3:::{listing}"), (1, f"3:::{command}"), (2, f"3:::{listing}")]
    if kind == "snapshot":
        expected_frames.extend(
            [(3, f"3:::{listing}"), (3, "3:::SETS^var.currentSnapshot^New"), (4, f"3:::{listing}")]
        )
        assert result.data["selection_update"]["status"] == "confirmed"
    assert backend.frames == expected_frames


async def test_rename_does_not_send_when_a_different_item_already_has_the_name(mixer):
    backend, target = mixer
    taken = await perform(
        target, "mixer.snapshot.rename", show="Fixture", name="Start", new_name="End"
    )
    assert taken.status == "not_sent"
    assert taken.data["reason"] == "name_already_exists"
    same = await perform(
        target, "mixer.snapshot.rename", show="Fixture", name="Start", new_name="Start"
    )
    assert same.status == "already_set"
    assert backend.frames == [(1, "3:::SNAPSHOTLIST^Fixture"), (2, "3:::SNAPSHOTLIST^Fixture")]


async def test_active_show_rename_uses_the_firmware_trimmed_name_in_both_stages(mixer):
    backend, target = mixer
    result = await perform(target, "mixer.show.rename", show="Fixture", new_name=" New ")
    assert result.status == "confirmed"
    assert result.data["new_name"] == "New"
    assert result.data["active_selection_after"]["var.currentShow"] == "New"
    assert backend.frames == [
        (1, "3:::SHOWLIST"),
        (1, "3:::RENAMESHOW^Fixture^New"),
        (2, "3:::SHOWLIST"),
        (3, "3:::SHOWLIST"),
        (3, "3:::SETS^var.currentShow^New"),
        (4, "3:::SHOWLIST"),
    ]


@pytest.mark.parametrize("connection,attempted", [(3, False), (4, True)])
async def test_active_show_rename_compares_the_list_during_the_label_update(
    mixer, connection, attempted
):
    backend, target = mixer
    backend.external_rename_on_connection = connection
    result = await perform(target, "mixer.show.rename", show="Fixture", new_name="New")
    assert result.status == "unknown"
    assert result.data["reason"] == "active_selection_update_unconfirmed"
    assert result.data["new_name_listed"] is False
    assert result.data["selection_update"]["reason"] == "rename_listing_changed"
    assert result.data["selection_update"]["attempted"] is attempted
    assert ((3, "3:::SETS^var.currentShow^New") in backend.frames) is attempted


async def test_active_show_rename_returns_the_newer_selection_if_another_client_switches(mixer):
    backend, target = mixer
    backend.external_select_on_connection = 3
    result = await perform(target, "mixer.show.rename", show="Fixture", new_name="New")
    assert result.status == "unknown"
    assert result.data["active_selection_after"]["var.currentShow"] == "Other"
    assert result.data["selection_update"]["reason"] == "active_selection_changed"
    assert result.data["selection_update"]["attempted"] is False


@pytest.mark.parametrize(
    "ignored,reason",
    [(True, "rename_listing_mismatch"), (False, "active_selection_update_unconfirmed")],
)
async def test_rename_reports_uncertain_effects_without_sending_again(mixer, ignored, reason):
    backend, target = mixer
    backend.ignore_effects = ignored
    backend.ignore_active_label_update = True
    result = await perform(target, "mixer.show.rename", show="Fixture", new_name="New")
    assert result.status == "unknown"
    assert result.data["reason"] == reason
    assert backend.frames.count((1, "3:::RENAMESHOW^Fixture^New")) == 1
    assert len([frame for _, frame in backend.frames if frame.startswith("3:::SETS^")]) == int(
        not ignored
    )


async def test_active_cue_rename_exposes_stale_active_name_without_recalling_it(mixer):
    backend, target = mixer
    backend.lists["CUELIST^Fixture"] = ("Before",)
    backend.state["var.currentCue"] = "Before"
    result = await perform(
        target, "mixer.cue.rename", show="Fixture", name="Before", new_name="After"
    )
    assert result.status == "unknown"
    assert result.data["reason"] == "active_cue_label_still_old"
    assert result.data["verification"] == "renamed_in_list"
    assert result.data["active_selection_after"]["var.currentCue"] == "Before"
    assert backend.frames == [
        (1, "3:::CUELIST^Fixture"),
        (1, "3:::RENAMECUE^Fixture^Before^Fixture^After"),
        (2, "3:::CUELIST^Fixture"),
    ]


@pytest.mark.parametrize(
    "kind,listing,active_key",
    [
        ("snapshot", "SNAPSHOTLIST^Fixture", "var.currentSnapshot"),
        ("cue", "CUELIST^Fixture", "var.currentCue"),
    ],
)
async def test_delete_item_guards_active_selection_and_checks_fresh_absence(
    mixer,
    kind,
    listing,
    active_key,
):
    backend, target = mixer
    backend.lists[listing] = ("Current", "Remove")
    backend.state[active_key] = "Current"
    blocked = await perform(target, f"mixer.{kind}.delete", show="Fixture", name="Current")
    assert blocked.status == "not_sent"
    assert blocked.data["reason"] == "item_active"
    removed = await perform(target, f"mixer.{kind}.delete", show="Fixture", name="Remove")
    assert removed.status == "confirmed"
    assert removed.data["verification"] == "absent_after_delete"
    assert removed.data["active_selection_after"][active_key] == "Current"
    assert backend.lists[listing] == ("Current",)
    command = f"3:::DELETE{kind.upper()}^Fixture^Remove"
    assert backend.frames == [
        (1, f"3:::{listing}"),
        (2, f"3:::{listing}"),
        (2, command),
        (3, f"3:::{listing}"),
    ]


async def test_delete_missing_effect_is_unknown_without_repeating_the_command(mixer):
    backend, target = mixer
    backend.ignore_effects = True
    result = await perform(target, "mixer.snapshot.delete", show="Fixture", name="End")
    assert result.status == "unknown"
    assert result.data["reason"] == "item_still_listed"
    assert backend.frames.count((1, "3:::DELETESNAPSHOT^Fixture^End")) == 1


@pytest.mark.parametrize(
    "operation,command,field",
    [
        ("mixer.recorder.stereo.set", "RECTOGGLE", "var.isRecording"),
        ("mixer.recorder.multitrack.set", "MTK_REC_TOGGLE", "var.mtk.rec.currentState"),
    ],
)
async def test_record_sends_one_toggle_for_each_confirmed_change(mixer, operation, command, field):
    backend, target = mixer
    started = await perform(target, operation, active=True, expected_active=False)
    assert started.status == "confirmed"
    assert started.data["verification"] == "recorder_state"
    assert started.data["observed"][field] == 1

    noop = await perform(target, operation, active=True)
    assert noop.status == "already_set"

    stopped = await perform(target, operation, active=False, expected_active=True)
    assert stopped.status == "confirmed"
    assert stopped.data["observed"][field] == 0
    assert [frame for _, frame in backend.frames] == [f"3:::{command}"] * 2


@pytest.mark.parametrize(
    "mode,command,message,reason",
    [
        ("stereo", "RECTOGGLE", "$REC_ERRCREATE", "device_reported_recording_error"),
        ("multitrack", "MTK_REC_TOGGLE", "$REC_ERRNOSELECT", "device_reported_recording_error"),
        ("multitrack", "MTK_REC_TOGGLE", "$REC_ERRSESSNAME", "readback_mismatch"),
    ],
)
async def test_recorder_exposes_known_firmware_errors_without_repeating_toggle(
    mixer, mode, command, message, reason
):
    backend, target = mixer
    backend.recording_notice = message
    observation = await perform(target, f"mixer.recorder.{mode}.set", active=True)
    assert observation.status == "unknown"
    assert observation.data["reason"] == reason
    assert observation.data.get("device_notice") == (
        message if reason == "device_reported_recording_error" else None
    )
    assert backend.connection_count == 2
    assert backend.frames == [(1, f"3:::{command}")]


async def test_stereo_idle_busy_flag_without_media_is_not_a_pending_write(mixer):
    backend, target = mixer
    backend.state["var.present"] = 0
    backend.state["var.recBusy"] = 1
    stopped = await perform(target, "mixer.recorder.stereo.set", active=False)
    assert stopped.status == "already_set"
    assert stopped.data["media_present"] is False
    assert backend.frames == []


async def test_lost_record_readback_never_repeats_a_toggle(mixer):
    backend, target = mixer
    backend.ignore_effects = True
    result = await perform(target, "mixer.recorder.multitrack.set", active=True)
    assert result.status == "unknown"
    assert result.data["reason"] == "readback_mismatch"
    assert backend.connection_count == 2
    assert backend.frames == [(1, "3:::MTK_REC_TOGGLE")]


async def test_multitrack_reports_pending_flush_separately_from_stop(mixer):
    backend, target = mixer
    backend.state["var.mtk.rec.currentState"] = 1
    backend.pending_record_flush = True
    stop = await perform(target, "mixer.recorder.multitrack.set", active=False)
    pending = await perform(target, "mixer.recorder.multitrack.set", active=False)
    assert stop.status == pending.status == "unknown"
    assert stop.data["reason"] == pending.data["reason"] == "recording_flush_pending"
    assert stop.data["observed"]["var.mtk.rec.currentState"] == 0
    assert [frame for _, frame in backend.frames] == ["3:::MTK_REC_TOGGLE"]


@pytest.mark.parametrize(
    "key,value,reason",
    [
        ("var.mtk.present", 0, "media_not_present"),
        ("var.mtk.rec.busy", 2, "recorder_busy"),
        ("var.mtk.currentState", 1, "multitrack_player_not_stopped"),
        ("var.mtk.rec.currentState", 3, "invalid_recording_state"),
    ],
)
async def test_multitrack_toggle_requires_fresh_idle_media_and_record_state(
    mixer, key, value, reason
):
    backend, target = mixer
    backend.state[key] = value
    result = await perform(target, "mixer.recorder.multitrack.set", active=True)
    assert result.status == "not_sent"
    assert result.data["reason"] == reason
    assert backend.frames == []


async def test_multitrack_player_checks_selected_session_and_does_not_toggle_play(mixer):
    backend, target = mixer
    selected = await perform(target, "mixer.player.multitrack.session.select", session="Second")
    assert selected.status == "confirmed"
    playing = await perform(target, "mixer.player.multitrack.set", state="playing")
    assert playing.status == "confirmed"
    assert playing.data["observed"]["var.mtk.playsession"] == "Second"
    same = await perform(target, "mixer.player.multitrack.set", state="playing")
    assert same.status == "already_set"
    paused = await perform(target, "mixer.player.multitrack.set", state="paused")
    assert paused.status == "confirmed"
    assert paused.data["observed"]["var.mtk.currentState"] == 1
    assert [frame for _, frame in backend.frames] == [
        "3:::MTK_GET_SESSIONS",
        "3:::MTK_SELECT^Second",
        "3:::MTK_PLAY",
        "3:::MTK_PAUSE",
    ]


async def test_soundcheck_and_arming_are_absolute_settings(mixer):
    backend, target = mixer
    soundcheck, arm = await asyncio.gather(
        perform(target, "mixer.soundcheck.set", active=True),
        perform(target, "mixer.recorder.multitrack.arm", active=True, source="input", channel=1),
    )
    assert soundcheck.status == arm.status == "confirmed"
    assert {frame for _, frame in backend.frames} == {
        "3:::SETD^var.mtk.soundcheck^1",
        "3:::SETD^i.0.mtkrec^1",
    }


async def test_multitrack_surfaces_firmware_rejection_without_resending_play(mixer):
    backend, target = mixer
    backend.invalid_multitrack_session = True
    result = await perform(target, "mixer.player.multitrack.set", state="playing")

    assert result.status == "unknown"
    assert result.data["reason"] == "device_reported_invalid_session"
    assert result.data["device_notice"] == "Session folder is corrupt or incomplete"
    assert result.data["observed"]["var.mtk.currentState"] == 0
    assert [frame for _, frame in backend.frames] == ["3:::MTK_PLAY"]


@pytest.mark.parametrize(
    "kind,state_key,paused,position_key,frame",
    [
        ("stereo", "var.currentState", 3, "var.currentTrackPos", "MEDIA_JUMP_TO"),
        ("multitrack", "var.mtk.currentState", 1, "var.mtk.currentTrackPos", "MTK_JUMP_TO"),
    ],
)
async def test_seek_confirms_same_paused_media_in_a_new_session(
    mixer, kind, state_key, paused, position_key, frame
):
    backend, target = mixer
    backend.state[state_key] = paused
    if kind == "multitrack":
        backend.state["var.mtk.playsession"] = "First"
    result = await perform(target, f"mixer.player.{kind}.seek", position=0.625)
    assert result.status == "confirmed"
    assert result.data["observed"][position_key] == 0.625
    assert backend.connection_count == 2
    assert backend.frames == [(1, f"3:::{frame}^0.625")]


async def test_seek_in_a_running_player_verifies_a_discontinuous_position_change(mixer):
    backend, target = mixer
    backend.state["var.mtk.currentState"] = 2
    backend.state["var.mtk.playsession"] = "First"
    result = await perform(target, "mixer.player.multitrack.seek", position=0.125)
    assert result.status == "confirmed"
    assert result.data["observed"]["var.mtk.playsession"] == "First"
    assert backend.frames == [(1, "3:::MTK_JUMP_TO^0.125")]


async def test_seek_reports_unknown_if_the_observed_track_changed(mixer):
    backend, target = mixer
    backend.seek_switches_track = True
    result = await perform(target, "mixer.player.stereo.seek", position=0.75)
    assert result.status == "unknown"
    assert result.data["reason"] == "readback_mismatch"
    assert result.data["observed"]["var.currentTrack"] == "Another song"
    assert backend.frames == [(1, "3:::MEDIA_JUMP_TO^0.75")]


async def test_seek_does_not_confirm_a_position_already_matching_running_playback(mixer):
    backend, target = mixer
    backend.state["var.currentState"] = 2
    backend.ignore_effects = True
    result = await perform(target, "mixer.player.stereo.seek", position=0.125)
    assert result.status == "unknown"
    assert result.data["observed"]["var.currentTrackPos"] == 0.125
    assert backend.frames == [(1, "3:::MEDIA_JUMP_TO^0.125")]


async def test_seek_omits_dispatch_without_a_loaded_session(mixer):
    backend, target = mixer
    backend.state["var.mtk.currentLength"] = 0
    result = await perform(target, "mixer.player.multitrack.seek", position=0.75)
    assert result.status == "not_sent"
    assert result.data["reason"] == "media_not_loaded"
    assert backend.frames == []


async def test_stereo_track_selection_requires_the_fresh_named_playlist_and_track(mixer):
    backend, target = mixer
    result = await perform(
        target, "mixer.player.stereo.track.select", playlist="Set", track="Another song"
    )
    assert result.status == "confirmed"
    assert result.data["observed"]["var.currentTrack"] == "Another song"
    missing = await perform(target, "mixer.player.stereo.track.select", playlist="Set", track="X")
    assert missing.status == "not_sent"
    assert missing.data["reason"] == "track_not_listed"
    assert [frame for _, frame in backend.frames if "SWITCH_TRACK" in frame] == [
        "3:::MEDIA_SWITCH_TRACK^Set^Another song"
    ]


async def test_multitrack_stop_does_not_send_when_recorder_is_busy(mixer):
    backend, target = mixer
    backend.state["var.mtk.currentState"] = 2
    backend.state["var.mtk.rec.busy"] = 2
    result = await perform(target, "mixer.player.multitrack.set", state="stopped")
    assert result.status == "not_sent"
    assert result.data["reason"] == "recorder_busy"
    assert backend.frames == []


async def test_line_track_arm_rejects_third_line_input_before_network_io(mixer):
    backend, target = mixer
    with pytest.raises(ValidationError):
        await perform(
            target, "mixer.recorder.multitrack.arm", active=True, source="line", channel=3
        )
    assert backend.connection_count == 0


@pytest.mark.parametrize("name", ["X^Y", "X\nY", "\x00", " "])
async def test_show_name_rejects_unrepresentable_frame_fields_before_transport(mixer, name):
    backend, target = mixer
    with pytest.raises(ValidationError):
        await perform(target, "mixer.show.load", show=name)
    assert backend.connection_count == 0
