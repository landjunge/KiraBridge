from unittest.mock import Mock

import pytest

from kirabridge.appcards import logic_session as session


class Fault(Exception):
    pass


def fixture(operation):
    ax = Mock(LogicError=Fault)
    ax.project_window.return_value = ("Test.logicx", "window")
    ax.attr.return_value = True
    ax.transport.return_value = dict(dialogs=[], playing=False, recording=False)
    ax.blocking.return_value = []
    live = Mock(
        logic_live=ax, ADAPTER="macos.logic.live", OPERATIONS={operation: (True, ["project"])}
    )
    live.Uncertain = RuntimeError
    live.logic_routing._names.return_value = ["Bass"]
    live.logic_write._find_strip.return_value = "strip"
    route = dict(adapter=live.ADAPTER, operation=operation, params={"project": "{project}"})
    return live, route


def track(muted):
    return {"dialogs": [], "tracks": [dict(number=1, name="Bass", mute=muted)]}


@pytest.mark.parametrize("before, target, presses", [(False, 1, 1), (True, 1, 0), (True, 0, 1)])
def test_mute_reads_track_and_never_toggles_twice(before, target, presses):
    live, route = fixture("set_strip")
    live.logic_live.tracks.side_effect = [track(before), track(bool(target))]
    result = session.run(
        live, route, dict(project="Test", strip=1, name="Bass", control="mute", value=target)
    )
    assert result["accepted"]
    assert live.logic_write._press.call_count == presses


def test_reject_duplicate_and_unverified_target():
    live, route = fixture("set_strip")
    live.logic_routing._names.return_value = ["Bass", "Bass"]
    assert not session.run(
        live, route, dict(project="Test", strip=1, name="Bass", control="mute", value=1)
    )["accepted"]
    live.logic_write._press.assert_not_called()
    assert session._header([dict(number=27, name="Bass")], 2, "Bass") is None


def test_lost_readback_is_uncertain():
    live, route = fixture("set_strip")
    live.logic_live.tracks.side_effect = [track(False), Fault()]
    with pytest.raises(RuntimeError, match="check_logic_state"):
        session.run(
            live, route, dict(project="Test", strip=1, name="Bass", control="mute", value=1)
        )
    live.logic_write._press.assert_called_once()


def test_add_uses_display_number():
    after = [dict(number=1, name="Piano"), dict(number=27, name="Bass")]
    assert session._added(["Piano"], after) == after[1]
    assert session._added(["Piano"], after + after) is None


def test_delete_with_sparse_track_numbers():
    live, route = fixture("delete_track")
    tr = live.logic_tracks
    tr._headers.return_value = [(1, "Piano", "a"), (27, "Bass", "b")]
    tr._names.return_value = ["Piano"]
    live.logic_live.attr.side_effect = lambda item, key: item != "a"
    assert session.run(live, route, dict(project="Test", track=27, name="Bass"))["accepted"]
    tr._menu.assert_called_once()
    assert not session.run(live, route, dict(project="Test", track=2, name="Bass"))["accepted"]
    tr._menu.assert_called_once()


def test_cycle_moves_directly_and_stops_before_recording():
    live, route = fixture("set_playhead")
    tl = live.logic_timeline
    tl._bar.return_value = {"Zum linken Locator-Punkt gehen": True}
    tl._position.side_effect = [(2, 1), (1, 1)]
    params = dict(project="Test", bar=1, beat=1)
    assert session.run(live, route, params)["accepted"]
    live.logic_live.transport.return_value["recording"] = True
    assert not session.run(live, route, params)["accepted"]
    assert tl._step.call_count == 2


def test_add_reads_headers_without_second_menu_press():
    live, route = fixture("add_track")
    tr = live.logic_tracks
    tr._names.return_value = ["Piano"]
    tr._group.return_value = ["area"]
    tr._headers.side_effect = [[(1, "Piano", "a")], [(1, "Piano", "a"), (27, "Bass", "b")]]
    result = session.run(live, route, dict(project="Test"))
    assert result["value"]["track"] == dict(number=27, name="Bass")
    tr._menu.assert_called_once()


@pytest.mark.parametrize("op", ["create_marker", "delete_marker"])
def test_single_marker_list(op):
    from unittest.mock import MagicMock

    live, route = fixture(op)
    tl = live.logic_timeline
    tl._Markers = MagicMock()
    tl._marker_window.side_effect = [None, "marker window"]
    tl._position.return_value = (1, 1)
    item = [{"bar": 1}]
    before, after = ([], item) if op == "create_marker" else (item, [])
    listed = tl._Markers.return_value.__enter__.return_value
    listed.read.side_effect = [before, before, after]
    assert session.run(live, route, dict(project="Test", bar=1))["accepted"]
    tl._menu.assert_called_once()
    tl._Markers.assert_called_once()
    tl._Markers.return_value.__exit__.assert_called_once()
    tl._step.assert_not_called()


def test_preserve_existing_marker_window():
    live, route = fixture("delete_marker")
    assert not session.run(live, route, dict(project="Test", bar=1))["accepted"]
    live.logic_timeline._menu.assert_not_called()
