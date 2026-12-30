"""What only Windows itself knows about a browser's windows: which one shows a page, where the
page lies in real pixels, and whether it truly came to the front.

Windows may refuse the keyboard focus to a program in the background. That is not worked around:
the window is then laid on top without the focus, and the answer says so."""

import ctypes
import os
import re
import sys
import time

from kirabridge.bridge_core.models import BridgeError, UncertainExecution

BROWSERS = {"chrome.exe", "chromium.exe", "msedge.exe", "brave.exe"}
FRAME, PAGE = "Chrome_WidgetWin_1", "Chrome_RenderWidgetHostHWND"
ACTIONS = {"minimiert": "minimize", "maximiert": "maximize", "normal": "restore"}


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:200]


def scaled(rect: dict) -> dict:
    return {
        "x": rect["x"],
        "y": rect["y"],
        "breite": rect["width"],
        "hoehe": rect["height"],
    }


def choose(windows: list[dict], title: str, around: dict | None = None, scale: float = 1):
    """The window whose title begins with that of the page. Two alike are told apart by the place
    the browser names; if that does not decide either, none is taken."""
    fits = [w for w in windows if title and flat(w["title"]).startswith(flat(title))]
    if len(fits) > 1 and around:
        keys = {"breite": "width", "hoehe": "height"}
        if scale == 1 or all("foreground" not in w for w in fits):
            keys.update(x="x", y="y")
        else:
            # At mixed DPI, scaling virtual-desktop origins selects the wrong twin.
            # Only a single foreground service target with matching size can qualify.
            fits = [w for w in fits if w.get("foreground") is True]
        fits = [
            w
            for w in fits
            if all(abs(around[k] * scale - w["rect"][n]) <= 4 for k, n in keys.items())
        ]
    return fits[0] if len(fits) == 1 else None


class Entry(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("usage", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("heap", ctypes.c_size_t),
        ("module", ctypes.c_uint32),
        ("threads", ctypes.c_uint32),
        ("parent", ctypes.c_uint32),
        ("priority", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
        ("name", ctypes.c_wchar * 260),
    ]


def processes() -> dict[int, tuple[int, str]]:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel, name).argtypes = [ctypes.c_void_p, ctypes.POINTER(Entry)]
    shot, entry, found = kernel.CreateToolhelp32Snapshot(2, 0), Entry(), {}
    entry.size = ctypes.sizeof(Entry)
    try:
        more = kernel.Process32FirstW(shot, ctypes.byref(entry))
        while more:
            found[entry.pid] = (entry.parent, entry.name.casefold())
            more = kernel.Process32NextW(shot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(shot)
    return found


def own_browsers(all_: dict[int, tuple[int, str]], me: int) -> set[int]:
    """The browser that started this process, or the ones this process started."""
    at, seen = me, set()
    while at in all_ and at not in seen:
        seen.add(at)
        at = all_[at][0]
        if at in all_ and all_[at][1] in BROWSERS:
            return {at}
    below, grew = {me}, True
    while grew:
        more = {p for p, (parent, _) in all_.items() if parent in below} - below
        grew, below = bool(more), below | more
    return {
        p
        for p in below
        if all_.get(p, (0, ""))[1] in BROWSERS and all_.get(all_[p][0], (0, ""))[1] not in BROWSERS
    }


class Native:
    def __init__(self):
        from kirabridge.platform_adapters.windows.windows import RECT, WindowsWindows

        self.service, self.rect = WindowsWindows(), RECT
        self.user = user = self.service.api.user
        pointer, text = ctypes.c_void_p, ctypes.c_wchar_p
        user.FindWindowExW.argtypes = [pointer, pointer, text, text]
        user.FindWindowExW.restype = pointer
        user.WindowFromPoint.restype = pointer

    def windows(self) -> list[dict]:
        mine = {str(p) for p in own_browsers(processes(), os.getpid())}
        return [
            w
            for w in self.service.list(limit=64)["windows"]
            if w["target"]["pid"] in mine and w["class_name"] == FRAME and w["title"]
        ]

    def find(self, title: str, around: dict | None = None, scale: float = 1) -> dict | None:
        return choose(self.windows(), title, around, scale)

    def _target(self, window: dict):
        from kirabridge.platform_adapters.windows.windows import WindowIdentity

        return WindowIdentity.from_wire(window["target"])

    def page(self, window: dict) -> dict | None:
        """The visible area of the page, in real pixels of the screen."""
        top, child, found = int(window["target"]["hwnd"]), None, []
        with self.service.api.physical_coordinates():
            while child := self.user.FindWindowExW(top, child, PAGE, None):
                rect = self.rect()
                if self.user.IsWindowVisible(child) and self.user.GetWindowRect(
                    child, ctypes.byref(rect)
                ):
                    size = (rect.right - rect.left, rect.bottom - rect.top)
                    found.append(
                        {"x": rect.left, "y": rect.top, "breite": size[0], "hoehe": size[1]}
                    )
        return max(found, key=lambda r: r["breite"] * r["hoehe"], default=None)

    def inside(self, window: dict) -> dict:
        """The window without its frame, in real pixels of the screen."""
        from ctypes import wintypes

        top, rect, corner = int(window["target"]["hwnd"]), self.rect(), wintypes.POINT(0, 0)
        with self.service.api.physical_coordinates():
            self.user.GetClientRect(ctypes.c_void_p(top), ctypes.byref(rect))
            self.user.ClientToScreen(ctypes.c_void_p(top), ctypes.byref(corner))
        return {"x": corner.x, "y": corner.y, "breite": rect.right, "hoehe": rect.bottom}

    def place(self, title: str, around: dict | None, scale: float) -> dict | None:
        """The window of this page and the page in it."""
        if not (window := self.find(title, around, scale)):
            return None
        return {
            "target": dict(window["target"]),
            "fenster": scaled(window["rect"]),
            "innen": self.inside(window),
            "seite": None if window["minimized"] else self.page(window),
            "zustand": self._state(window),
            "vorn": window["foreground"],
        }

    @staticmethod
    def _state(window: dict) -> str:
        return (
            "minimiert" if window["minimized"] else "maximiert" if window["maximized"] else "normal"
        )

    def _on_top(self, window: dict) -> bool:
        """Whether the middle of the window is really what the person sees there."""
        from ctypes import wintypes

        at = window["rect"]
        with self.service.api.physical_coordinates():
            point = wintypes.POINT(at["x"] + at["width"] // 2, at["y"] + at["height"] // 2)
            hit = self.user.WindowFromPoint(point)
            return bool(hit) and self.user.GetAncestor(hit, 2) == int(window["target"]["hwnd"])

    def lift(self, title: str, around: dict | None = None, seconds: float = 3) -> dict:
        """To the front. ``fokus``: it has the keyboard. ``sichtbar``: it lies on top."""
        end = time.monotonic() + seconds
        while not (window := self.find(title, around)):
            if time.monotonic() > end:
                return {"fokus": False, "sichtbar": False}
            time.sleep(0.1)
        target = self._target(window)
        if window["minimized"]:
            self._try(target, "restore")
        if not self.service.inspect(target)["foreground"]:
            self._try(target, "activate")
        end = time.monotonic() + 0.7
        while not (window := self.service.inspect(target))["foreground"]:
            if time.monotonic() > end:
                keep = 0x0001 | 0x0002 | 0x0010 | 0x0200  # no size, no move, no focus, no owner
                with self.service.api.physical_coordinates():
                    for level in (-1, -2):  # above everything, then no longer pinned there
                        self.user.SetWindowPos(target.hwnd, level, 0, 0, 0, 0, keep)
                time.sleep(0.1)
                break
            time.sleep(0.05)
        window = self.service.inspect(target)
        return {"fokus": window["foreground"], "sichtbar": self._on_top(window)}

    def _try(self, target, action, bounds=None) -> None:
        try:
            self.service.control(target, action, bounds=bounds)
        except UncertainExecution:
            pass  # what came of it is looked at afterwards, not assumed

    def set(self, title: str, action: str, place: dict | None) -> dict | None:
        """Another size, state or place, then what Windows says about it."""
        if not (window := self.find(title)):
            return None
        target = self._target(window)
        for _ in range(4):
            # From the taskbar a window first returns to what it was before, often maximized.
            if action not in ACTIONS or self._state(self.service.inspect(target)) == action:
                break
            self._try(target, ACTIONS[action])
            time.sleep(0.25)
        if place:
            names = {"x": "x", "y": "y", "breite": "width", "hoehe": "height"}
            now = self.service.inspect(target)["rect"]
            wanted = {n: int(place.get(k, now[n])) for k, n in names.items()}
            self._try(target, "move_resize", wanted)
        end, before = time.monotonic() + 3, None
        while time.monotonic() < end:
            after = self.service.inspect(target)
            if after == before:
                break
            before = after
            time.sleep(0.15)
        return {
            "fenster": scaled(after["rect"]),
            "zustand": self._state(after),
            "vorn": after["foreground"],
        }


def native() -> "Native | None":
    if sys.platform != "win32":
        return None
    try:
        return Native()
    except (BridgeError, OSError, AttributeError):
        return None


FAILURES = (BridgeError, UncertainExecution, OSError, ValueError)
