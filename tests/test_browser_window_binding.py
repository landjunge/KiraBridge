"""Offline wire fixtures for schablone.karte. No browser, desktop, network or real window."""

from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from kirabridge.browser.kleinanzeigen import Kleinanzeigen
from kirabridge.browser.store import Refused
from kirabridge.browser.surface import Maps, controls, on_screen, place
from kirabridge.browser.surface_cards import map_load

MAC = {
    "window_id": 217,
    "owner_pid": 965,
    "owner_bundle_id": "com.google.Chrome",
    "owner_active": True,
    "application_start": "2026-03-01T10:00:00Z",
    "layer": 0,
    "on_screen": True,
    "revision": "sample",
    "title_available": False,
    "bounds": {"X": -1500, "Y": -200, "Width": 1250, "Height": 1090},
}
MAC_VIEW = {
    "breite": 1000,
    "hoehe": 800,
    "dpr": 2.5,
    "zoom": 1.25,
    "scroll_x": 20,
    "scroll_y": 100,
    "fenster": {"x": -1500, "y": -200, "breite": 1250, "hoehe": 1090},
    "bildschirm": {"id": "second", "x": -1920, "y": -300, "breite": 1920, "hoehe": 1200},
    "aktiv": True,
    "im_vordergrund": True,
    "titel": "Fixture",
    "zustand": "normal",
}
TARGET = {
    "hwnd": "123",
    "pid": "44",
    "process_created_100ns": "133700000000000001",
    "thread_id": "9",
}
WINDOWS = {
    "target": TARGET,
    "class_name": "Chrome_WidgetWin_1",
    "visible": True,
    "foreground": True,
    "minimized": False,
    "maximized": False,
    "title": "Fixture - Browser",
    "rect": {"x": -2000, "y": -300, "width": 1515, "height": 1008},
}
WIN_VIEW = {
    **MAC_VIEW,
    "breite": 800,
    "hoehe": 464,
    "dpr": 1.875,
    "scroll_x": 0,
    # Chrome's origin in DIPs on a secondary display must not be scaled globally.
    "fenster": {"x": -1410, "y": -220, "breite": 1010, "hoehe": 672},
    "nativ": {
        "fenster": {"x": -2000, "y": -300, "breite": 1515, "hoehe": 1008},
        "innen": {"x": -1992, "y": -300, "breite": 1500, "hoehe": 1000},
        "seite": {"x": -1992, "y": -170, "breite": 1500, "hoehe": 870},
        "target": TARGET,
        "vorn": True,
        "zustand": "normal",
    },
}
ENTRY = {"id": "feld.titel", "kennung": "F1", "relativ": [0.1, 0.25, 0.2, 0.05], "frei": True}


@pytest.mark.parametrize(
    "frame",
    [
        MAC,
        {"window": MAC},
        {"windows": [MAC], "truncated": False, "offset": 0, "total": 1},
        MAC_VIEW["fenster"],
        MAC["bounds"],
        {"x": -1500, "y": -200, "width": 1250, "height": 1090},
    ],
)
def test_points_and_zoom_after_scroll_and_for_fixed_controls(frame):
    screen = on_screen(MAC_VIEW, frame)
    assert screen["einheit"] == "Punkte" and screen["pixel"] == 2
    assert screen["window_service"] == "stimmt überein"
    assert place(ENTRY, MAC_VIEW, screen)["bildschirm"] == [-1275, 40]
    assert place(dict(ENTRY, fest=True), MAC_VIEW, screen)["bildschirm"] == [-1250, 165]


@pytest.mark.parametrize(
    "frame",
    [
        WINDOWS,
        {"windows": [WINDOWS], "truncated": False, "coordinate_space": "physical_screen_pixels"},
        WIN_VIEW["nativ"]["fenster"],
        WINDOWS["rect"],
    ],
)
def test_pixels_include_zoom_once_and_follow_the_native_page(frame):
    screen = on_screen(WIN_VIEW, frame)
    assert screen["einheit"] == "Bildschirmpixel" and screen["faktor"] == 1.875
    assert place(dict(ENTRY, relativ=[0.1, 0.5, 0.2, 0.1]), WIN_VIEW, screen)["bildschirm"] == [
        -1692,
        121,
    ]
    native = WIN_VIEW["nativ"]
    shifted = {**native, "seite": dict(native["seite"], y=-300)}
    adjusted = on_screen(dict(WIN_VIEW, nativ=shifted), frame)
    assert (adjusted["sicher"], adjusted["y"]) == ("berechnet", -170)


@pytest.mark.parametrize(
    ("view", "frame"),
    [
        (MAC_VIEW, {"windows": [MAC, dict(MAC, window_id=71)], "truncated": False}),
        (MAC_VIEW, {"windows": [MAC], "truncated": True}),
        (MAC_VIEW, {"windows": [MAC], "offset": 1, "truncated": False}),
        (MAC_VIEW, dict(MAC, layer=1)),
        (MAC_VIEW, dict(MAC, on_screen=False)),
        (MAC_VIEW, dict(MAC, title="Private title")),
        (dict(MAC_VIEW, owner_pid=12), MAC),
        (dict(MAC_VIEW, zoom=1), MAC),
        (dict(MAC_VIEW, im_vordergrund=False), MAC),
        (dict(MAC_VIEW, aktiv=False), MAC),
        (dict(MAC_VIEW, zustand="minimized"), MAC),
        (dict(MAC_VIEW, maus={"sx": 222, "sy": 0, "cx": 5, "cy": 42}), MAC),
        (MAC_VIEW, WINDOWS),
        (WIN_VIEW, MAC),
        (WIN_VIEW, dict(WINDOWS, target=dict(TARGET, pid="5"))),
        (WIN_VIEW, dict(WINDOWS, target=dict(TARGET, process_created_100ns="41"))),
        (WIN_VIEW, dict(WINDOWS, target=dict(TARGET, thread_id=9))),
        (WIN_VIEW, dict(WINDOWS, minimized=True)),
        (WIN_VIEW, dict(WINDOWS, visible=False)),
        (WIN_VIEW, dict(WINDOWS, foreground=False)),
        (WIN_VIEW, dict(WINDOWS, class_name="Other")),
        (WIN_VIEW, dict(WINDOWS, coordinate_space="points")),
        (WIN_VIEW, dict(WINDOWS, rect=dict(WINDOWS["rect"], x=-1500))),
        (dict(WIN_VIEW, zoom=1), WINDOWS),
        (dict(WIN_VIEW, dpr=1.5), WINDOWS),
        (dict(WIN_VIEW, nativ=dict(WIN_VIEW["nativ"], vorn=False)), WINDOWS),
        (
            dict(
                WIN_VIEW,
                nativ=dict(WIN_VIEW["nativ"], seite=dict(WIN_VIEW["nativ"]["seite"], x=-3000)),
            ),
            WINDOWS,
        ),
        (dict(WIN_VIEW, fenster=dict(WIN_VIEW["fenster"], hoehe=580)), WINDOWS),
    ],
)
def test_unconfirmed_frame_never_gives_away_origins_or_titles(view, frame):
    check = on_screen(view, frame)
    assert set(check) == {"sicher", "grund"} and check["sicher"] == "unbekannt"
    assert "Private" not in str(check) and "bildschirm" not in place(ENTRY, view, check)


@pytest.mark.parametrize(
    "change",
    [
        {"frei": False},
        {"bedienbar": False},
        {"teilweise": True},
        {"gesperrt": True},
        {"in_jeder_zeile": True},
        {"relativ": [0, 0.25, 0, 0.05]},
        {"relativ": [-0.5, 0.25, 0.1, 0.05]},
        {"relativ": [0.5, 2, 0.1, 0.05]},
    ],
)
def test_no_position_for_repeated_covered_empty_or_invisible_controls(change):
    assert "bildschirm" not in place(dict(ENTRY, **change), MAC_VIEW, on_screen(MAC_VIEW))


class Fixture:
    """Only methods needed for reading. A switch, input, launch or navigation fails the test."""

    where = "chrome"
    native = None

    def __init__(self, tmp_path):
        self.profile = Kleinanzeigen("https://fixture.invalid")
        self.maps = Maps(tmp_path, self.profile.host, "Fixture")
        self.browser = self.link = self
        self.tab = SimpleNamespace(id=32, number=2)
        self.row = {
            "kennung": "F1",
            "art": "feld",
            "name": "Titel",
            "gruppe": "",
            "html": "t",
            "x": 100,
            "y": 200,
            "breite": 200,
            "hoehe": 40,
            "fest": False,
            "in_zeile": False,
            "frei": True,
        }
        self.before = {
            "url": "https://fixture.invalid/form",
            "titel": "Fixture",
            "geburt": 301,
            "bereit": True,
            "elemente": [{"kennung": "F1", "im_bild": True, "bedienbar": True, "wert": "private"}],
        }
        self.tabs = [
            {"id": 32, "fenster": 85, "url": self.before["url"], "zustand": "an", "aktiv": True}
        ]
        self.after = deepcopy(self.before)
        self.geometry_reads = [deepcopy(MAC_VIEW), deepcopy(MAC_VIEW)]
        self.surface_reads = [[self.row], [self.row]]
        self.bindings = [self.tabs, self.tabs]
        self.learn()

    def learn(self):
        live = controls(
            self.surface_reads[0], MAC_VIEW, self.profile.meaning, self.profile.needs_release
        )
        self.maps.learn("form", live, MAC_VIEW)

    def number(self, tab):
        return tab.number

    def page(self):
        return self.tab

    async def ask(self, operation):
        assert operation == "tabs"
        return self.bindings.pop(0)

    async def view(self):
        return self.before

    async def look(self):
        return self.after

    async def geometry(self):
        return self.geometry_reads.pop(0)

    async def surface(self):
        return self.surface_reads.pop(0)


async def test_exact_tab_window_and_card_readback(tmp_path):
    desk = Fixture(tmp_path)
    desk.tabs.append(dict(desk.tabs[0], id=99))
    old = desk.maps.all()
    result = await map_load(desk, {"window": MAC}, "titel", reiter=2)
    assert result["passt"] and result["elemente"][0]["bildschirm"] == [-1275, 40]
    assert "private" not in str(result) and desk.maps.all() == old
    assert not desk.geometry_reads and not desk.bindings and not desk.surface_reads


async def test_old_sheet_with_only_viewport_flag_has_no_screen_point(tmp_path):
    desk = Fixture(tmp_path)
    for view in (desk.before, desk.after):
        del view["elemente"][0]["bedienbar"]
    result = await map_load(desk, MAC)
    (item,) = result["elemente"]
    assert "bildschirm" not in item and item["grund"] == "treffer_ungeprueft"


@pytest.mark.parametrize(
    "change",
    [
        "dpr",
        "scroll_x",
        "zoom",
        "fenster",
        "bildschirm",
        "row",
        "blocked",
        "tabs",
        "changed_code",
        "map",
    ],
)
async def test_unstable_or_ambiguous_snapshot_is_diagnostic_only(tmp_path, change):
    desk = Fixture(tmp_path)
    if change == "row":
        desk.surface_reads[1] = [dict(desk.row, x=201)]
    elif change == "blocked":
        for page in [desk.before, desk.after]:
            page["elemente"][0]["verdeckt"] = True
    elif change == "tabs":
        desk.tabs.append(dict(desk.tabs[0], id=99))
    elif change == "changed_code":
        desk.row["html"] = "elsewhere"
    elif change == "map":
        desk.row.update(name="Andere", html="unknown")
    else:
        second = desk.geometry_reads[1]
        second[change] = {} if change in ("fenster", "bildschirm") else 9
    result = await map_load(desk, MAC)
    assert set(result["abgleich"]) == {"sicher", "grund"}
    assert "bildschirm" not in result["elemente"][0]


@pytest.mark.parametrize(
    "change", ["wrong_tab", "different_window", "new_document", "card_tie", "profile"]
)
async def test_rejects_rebinding_and_ambiguous_or_foreign_cards(tmp_path, change):
    desk = Fixture(tmp_path)
    if change == "different_window":
        desk.bindings[1] = [dict(desk.tabs[0], fenster=98)]
    if change == "new_document":
        desk.after["geburt"] += 1
    if change == "card_tie":
        desk.maps.save(dict(desk.maps.all()[0], id="twin"))
    if change == "profile":
        known = desk.maps.all()[0]
        known["flaeche"]["id"] = "other.invalid"
        desk.maps.save(known)
    with pytest.raises(Refused):
        await map_load(desk, MAC, reiter=7 if change == "wrong_tab" else 2)


@pytest.mark.parametrize("change", [None, "covered", "identity", "reused"])
async def test_native_readback_and_topmost_window_at_point(tmp_path, change):
    desk = Fixture(tmp_path)
    desk.geometry_reads = [WIN_VIEW, WIN_VIEW]
    desk.row.update(x=80, y=232, breite=160, hoehe=46.4)
    replies = [WINDOWS, WINDOWS]
    frame = WINDOWS
    if change == "reused":
        frame = dict(WINDOWS, target=dict(TARGET, process_created_100ns="133700000000000002"))
        replies = [frame, frame]
    if change == "identity":
        replies[1] = dict(WINDOWS, target=dict(TARGET, hwnd="124"))

    async def find(operation, *args):
        assert operation == "find"
        return replies.pop(0)

    desk.of_system = find
    user = SimpleNamespace(
        WindowFromPoint=lambda p: 7, GetAncestor=lambda *_: 8 if change == "covered" else 123
    )
    api = SimpleNamespace(user=user, physical_coordinates=nullcontext)
    desk.native = SimpleNamespace(service=SimpleNamespace(api=api))
    result = await map_load(desk, frame, "titel")
    assert result["passt"] and "dpr" in result["darstellung_anders"]
    item = result["elemente"][0]
    if change:
        assert "bildschirm" not in item and result["abgleich"]["sicher"] == "unbekannt"
    else:
        assert item["bildschirm"] == [-1692, 121]


async def test_missing_native_windows_service_is_never_a_point_estimate(monkeypatch):
    from unittest.mock import AsyncMock

    from kirabridge.browser import session
    from kirabridge.browser.chrome import tab

    for module, browser in ((session, session.Browser), (tab, tab.ChromeTab)):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))
        desk = SimpleNamespace(
            native=None,
            call=AsyncMock(return_value=MAC_VIEW),
            frame=AsyncMock(return_value={}),
            _each=AsyncMock(return_value=[(None, dict(MAC_VIEW))]),
        )
        view = await browser.geometry(desk)
        assert view["nativ"] is None
        assert on_screen(view)["sicher"] == "unbekannt"


def test_window_service_display_agrees_with_browser_screen_and_backing_scale():
    bounds = {"x": -1920, "y": -300, "width": 1920, "height": 1200}
    screen = {"bounds": bounds, "backing_scale": 2}
    frame = {"window": MAC, "displays": [screen]}
    assert on_screen(MAC_VIEW, frame)["sicher"] == "berechnet"
    for bad in (
        [],
        None,
        [screen, screen],
        [dict(screen, backing_scale=1)],
        [dict(screen, bounds=dict(bounds, x=0))],
        [dict(screen, backing_scale=True)],
    ):
        assert on_screen(MAC_VIEW, dict(frame, displays=bad))["sicher"] == "unbekannt"


@pytest.mark.parametrize(
    "frame",
    [
        None,
        {"window": MAC, "windows": [MAC]},
        dict(MAC_VIEW["fenster"], x=True),
        dict(MAC_VIEW["fenster"], hoehe=0),
        dict(MAC_VIEW["fenster"], breite=float("nan")),
        dict(MAC_VIEW["fenster"], x=float("inf")),
        dict(MAC_VIEW["fenster"], bounds=MAC["bounds"]),
    ],
)
async def test_malformed_frame_rejected_before_browser_read(frame):
    with pytest.raises(Refused) as exc:
        await map_load(None, [] if frame is None else frame)
    assert exc.value.code == "angaben_falsch"


@pytest.mark.parametrize("layer,covered", [(3, True), (-1, False)])
async def test_window_service_layers_are_checked_at_each_point(tmp_path, layer, covered):
    desk = Fixture(tmp_path)
    panel = dict(
        MAC, window_id=991, layer=layer, bounds={"X": -1280, "Y": 35, "Width": 20, "Height": 20}
    )
    result = await map_load(desk, {"windows": [panel, MAC], "truncated": False})
    item = result["elemente"][0]
    assert ("bildschirm" not in item) == covered
    assert item["sichtbar"] != covered


@pytest.mark.parametrize("query", ["titel", ""])
async def test_names_or_codes_that_match_twice_never_pick_a_target(tmp_path, query):
    desk = Fixture(tmp_path)
    second = dict(desk.row, kennung="F2", html="t2", x=450)
    desk.surface_reads = [[desk.row, second], [desk.row, second]]
    for page in [desk.before, desk.after]:
        page["elemente"].append({"kennung": "F2", "im_bild": True})
    desk.learn()
    result = await map_load(desk, MAC, query)
    assert result["passt"] and len(result["elemente"]) == 2
    assert all("bildschirm" not in item for item in result["elemente"])


def test_resize_border_on_maximized_window_is_only_accepted_for_exact_client_size():
    client = WIN_VIEW["nativ"]["innen"]
    view = dict(
        WIN_VIEW,
        zustand="maximized",
        nativ=dict(WIN_VIEW["nativ"], zustand="maximiert"),
        fenster=dict(
            WIN_VIEW["fenster"], breite=client["breite"] / 1.5, hoehe=client["hoehe"] / 1.5
        ),
    )
    assert on_screen(view, dict(WINDOWS, maximized=True))["sicher"] == "gemessen"
    assert on_screen(view, WINDOWS)["sicher"] == "unbekannt"
    assert on_screen(dict(view, zoom=1), dict(WINDOWS, maximized=True))["sicher"] == "unbekannt"


def test_disambiguate_twins_without_scaling_virtual_desktop_origin():
    from kirabridge.browser.native import choose

    twin = deepcopy(WINDOWS)
    twin["rect"].update(x=-2115, y=-330)
    twin["foreground"] = False
    assert choose([twin, WINDOWS], "Fixture", WIN_VIEW["fenster"], 1.5) is WINDOWS
    twin["foreground"] = True
    assert choose([twin, WINDOWS], "Fixture", WIN_VIEW["fenster"], 1.5) is None


def test_reject_foreign_same_frame_and_stale_pointer_on_move():
    for row in (dict(MAC, owner_active=False), dict(MAC, owner_bundle_id="com.example.Other")):
        assert on_screen(MAC_VIEW, row)["sicher"] == "unbekannt"
    mouse = {"sx": -1375, "sy": 15, "cx": 100, "cy": 100, "window": MAC_VIEW["fenster"], "dpr": 2.5}
    assert on_screen(dict(MAC_VIEW, maus=mouse), MAC)["sicher"] == "gemessen"
    changed = dict(MAC_VIEW, maus=mouse, fenster=dict(MAC_VIEW["fenster"], y=-170))
    moved = dict(MAC, bounds=dict(MAC["bounds"], Y=-170))
    assert on_screen(changed, moved)["sicher"] == "unbekannt"
