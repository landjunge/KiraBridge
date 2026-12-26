"""The parts for Windows that can be judged anywhere: which window is meant, where the page lies,
and the file Chrome starts."""

from pathlib import Path

from kirabridge.browser.chrome.setup import batch
from kirabridge.browser.native import choose, own_browsers
from kirabridge.browser.surface import on_screen, place


def window(title, x=0, width=800):
    rect = {"x": x, "y": 0, "width": width, "height": 600}
    return {"title": title, "rect": rect, "class_name": "Chrome_WidgetWin_1"}


def test_a_window_is_taken_only_if_it_is_clear_which():
    a, b = window("Anzeige aufgeben - Google Chrome"), window("Post - Google Chrome")
    assert choose([a, b], "Anzeige  aufgeben") is a
    assert choose([a, b], "Bank") is None and choose([a, b], "") is None
    twin = window("Anzeige aufgeben - Google Chrome", x=1500)
    assert choose([a, twin], "Anzeige aufgeben") is None
    points = {"x": 1000, "y": 0, "breite": 533.3, "hoehe": 400}
    assert choose([a, twin], "Anzeige aufgeben", points, 1.5) is twin
    assert choose([a, a], "Anzeige aufgeben", {"x": 0, "y": 0, "breite": 800, "hoehe": 600}) is None


def test_only_the_browser_this_process_belongs_to():
    all_ = {
        1: (0, "explorer.exe"),
        10: (1, "chrome.exe"),  # the person's Chrome, which starts the host through cmd
        11: (10, "chrome.exe"),
        12: (10, "cmd.exe"),
        13: (12, "python.exe"),
        20: (1, "python.exe"),  # the service with a browser of its own
        21: (20, "node.exe"),
        22: (21, "chrome.exe"),
        23: (22, "chrome.exe"),
        30: (1, "chrome.exe"),
    }
    assert own_browsers(all_, 13) == {10}
    assert own_browsers(all_, 20) == {22}
    assert own_browsers(all_, 1) == {10, 22, 30} and own_browsers({5: (5, "a")}, 5) == set()


NATIVE = {
    "fenster": {"x": -8, "y": 0, "breite": 1516, "hoehe": 1008},
    "seite": {"x": 0, "y": 130, "breite": 1500, "hoehe": 870},
}
VIEW = {
    **{"breite": 800, "hoehe": 464, "dpr": 1.875, "zoom": 1.25, "scroll_x": 0, "scroll_y": 100},
    **{"zustand": "normal", "aktiv": True, "nativ": NATIVE},
}


def test_places_come_in_real_pixels_from_windows():
    screen = on_screen(VIEW)
    assert screen["sicher"] == "gemessen" and screen["einheit"] == "Bildschirmpixel"
    entry = {"id": "k", "kennung": "K1", "frei": True, "relativ": [0.1, 0.5, 0.2, 0.1]}
    # 160 points from the left, 232 + 23.2 - 100 from the top, 1.875 pixels each
    assert place(entry, VIEW, screen)["bildschirm"] == [300.0, 421.0]
    assert on_screen(VIEW, NATIVE["fenster"])["window_service"] == "stimmt überein"


def test_no_place_where_windows_is_not_sure():
    def sure(**changed):
        return on_screen({**VIEW, **changed})["sicher"]

    assert sure(nativ=None) == sure(nativ={**NATIVE, "seite": None}) == "unbekannt"
    assert sure(aktiv=False) == sure(zustand="minimized") == sure(breite=700) == "unbekannt"
    # A bar above the page is just coming: Windows and the page name different heights.
    assert sure(hoehe=VIEW["hoehe"] - 40) == "unbekannt"
    assert on_screen(VIEW, {"x": 90, "y": 0, "breite": 1516, "hoehe": 1008})["sicher"] == (
        "unbekannt"
    )


def test_a_page_named_where_the_tabs_are_is_reckoned_from_below():
    inside = {"x": 0, "y": 0, "breite": 1500, "hoehe": 1000}
    wrong = {**NATIVE, "innen": inside, "seite": {**NATIVE["seite"], "y": 0}}
    screen = on_screen({**VIEW, "nativ": wrong})
    assert (screen["sicher"], screen["y"]) == ("berechnet", 130)
    beside = {**wrong, "innen": {**inside, "breite": 1900}}  # something lies beside the page
    assert on_screen({**VIEW, "nativ": beside})["sicher"] == "unbekannt"
    assert on_screen({**VIEW, "nativ": {**NATIVE, "innen": inside}})["sicher"] == "gemessen"


def test_the_start_file_keeps_every_letter():
    made = batch(Path("a b"), ["C:/Zoë/python.exe", "--home", "C:/100% & mehr"], Path("log"))
    assert '"C:/Zoë/python.exe" "--home" "C:/100%% & mehr" 2>>"log"' in made
    lines = made.split("\r\n")
    assert lines[:2] == ["@echo off", "chcp 65001 >nul"] and "\n" not in "".join(lines)
