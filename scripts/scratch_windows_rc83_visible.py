"""One exact product UI/data-isolated Windows visible check on an ephemeral runner."""

import argparse
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

import kirabridge
from kirabridge.platform_adapters.windows.keyboard import (
    KeyStroke,
    Win32KeyboardAPI,
    WindowsKeyboard,
)
from kirabridge.windows_setup_ui import STEPS, WindowsSetupApp


def active_session():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    kernel.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    session = wintypes.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or not session.value:
        raise RuntimeError("session_zero_or_unknown")
    buffer, size = ctypes.c_void_p(), wintypes.DWORD()
    wts.WTSQuerySessionInformationW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    if not wts.WTSQuerySessionInformationW(
        None, session.value, 8, ctypes.byref(buffer), ctypes.byref(size)
    ):
        raise RuntimeError("active_session_unverified")
    try:
        if (
            size.value < ctypes.sizeof(ctypes.c_int)
            or ctypes.cast(buffer, ctypes.POINTER(ctypes.c_int)).contents.value != 0
        ):
            raise RuntimeError("current_session_is_not_active")
    finally:
        wts.WTSFreeMemory(buffer)
    api = Win32KeyboardAPI()
    api.validate_desktop()
    api.user.GetProcessWindowStation.restype = wintypes.HANDLE
    if api._desktop_name(api.user.GetProcessWindowStation()).lower() != "winsta0":
        raise RuntimeError("interactive_window_station_missing")
    desktop = api.user.GetThreadDesktop(api.kernel.GetCurrentThreadId())
    if api._desktop_name(desktop).lower() != "default":
        raise RuntimeError("default_input_desktop_missing")
    return session.value


class OfflineController:
    def __getattr__(self, _name):
        raise AssertionError("Setup controller actions are outside this fixture")


def setup_view():
    import tkinter as tk

    root = tk.Tk()
    try:
        app = WindowsSetupApp(root, OfflineController())
        root.update_idletasks()
        root.update()
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        hwnd = user.GetAncestor(root.winfo_id(), 2)
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        assert hwnd and user.IsWindowVisible(hwnd) and owner.value == os.getpid()
        assert root.title() == "KiraBridge einrichten"
        assert not app.consent_value.get()
        assert len(app.pages) == len(app.nav) == len(STEPS)
        assert not app.tunnel_id.get() and not app.runtime_key.get()
        return {"owned_visible_window": True, "pages": len(STEPS), "default_consent": False}
    finally:
        root.destroy()


def owned_keyboard(receipt):
    from accept_windows_keyboard import Receiver

    receiver = Receiver()
    findings = {}

    def send():
        try:
            if not receiver.ready.wait(5):
                raise RuntimeError("fixture_window_missing")
            keyboard = WindowsKeyboard()
            active_session()
            target = keyboard.inspect_foreground()
            if target.hwnd != receiver.hwnd or target.pid != os.getpid():
                raise RuntimeError("fixture_not_foreground")
            receipt["input_attempted"] = True
            result = keyboard.send(target, [KeyStroke(unicode="k")])
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if receiver.text() == "k" and len(receiver.events) >= 2:
                    break
                time.sleep(0.01)
            with receiver.lock:
                observed = [e for e in receiver.events if e["tag"] == result["event_tag"]]
            assert receiver.text() == "k" and [e["kind"] for e in observed] == ["down", "up"]
            findings["result"] = {
                "owned_hwnd_target": True,
                "text_match": True,
                "tagged_key_events": 2,
            }
        except Exception as exc:
            findings["error"] = exc
        finally:
            if receiver.hwnd:
                receiver.user.PostMessageW(receiver.hwnd, 0x8002, 0, 0)

    worker = threading.Thread(target=send, daemon=True)
    worker.start()
    receiver.run()
    worker.join(timeout=5)
    assert not worker.is_alive() and not receiver.error
    if "error" in findings:
        raise findings["error"]
    return findings["result"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    receipt = {"passed": False, "input_attempted": False, "phase": "interactive_session"}
    try:
        receipt["session_id"] = active_session()
        if args.preflight:
            receipt["phase"] = "interactive_session_verified"
            return
        root = Path(os.environ["LOCALAPPDATA"]) / "KiraBridge" / "releases"
        assert Path(kirabridge.__file__).resolve().is_relative_to(root.resolve())
        receipt["phase"] = "setup"
        receipt["setup"] = setup_view()
        receipt["phase"] = "keyboard"
        receipt["keyboard"] = owned_keyboard(receipt)
        receipt["phase"] = "complete"
        receipt["passed"] = True
    except Exception as exc:
        receipt["error_class"] = type(exc).__name__
        receipt["error_code"] = getattr(exc, "code", None)
        if isinstance(exc, RuntimeError) and str(exc).replace("_", "").isalpha():
            receipt["reason"] = str(exc)
        raise SystemExit(1) from None
    finally:
        args.receipt.write_text(json.dumps(receipt, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
