"""Versioned observations, never commands, permissions, coordinates or AX handles."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    bundle: str
    version: str
    build: str
    revision: int
    goal: str
    language: str
    menu: tuple[tuple[str, tuple[str, ...]], ...] = ()
    windows: tuple[str, ...] = ()
    tab: str = ""
    label: str = ""


def logic(language, settings, devices, label):
    return Profile(
        "com.apple.logic10",
        "12.2",
        "6644",
        1,
        "audio.ioBufferSize",
        language,
        (
            ("AXMenuBar", ()),
            ("AXMenuBarItem", ("Logic Pro",)),
            ("AXMenu", ()),
            ("AXMenuItem", settings),
            ("AXMenu", ()),
            ("AXMenuItem", ("Audio",)),
        ),
        settings + tuple(f"{name}: Audio" for name in settings),
        devices,
        label,
    )


LOGIC_DE = logic("de", ("Einstellungen",), "Geräte", "I/O-Puffergröße")
LOGIC_EN = logic("en", ("Settings", "Preferences"), "Devices", "I/O Buffer Size")
TEXTEDIT = Profile("com.apple.TextEdit", "1.20", "409", 1, "document.text", "neutral")

QUICKTIME = Profile("com.apple.QuickTimePlayerX", "10.5", "1216.2", 1, "media.duration", "auto")
SHORTCUTS = Profile("com.apple.shortcuts", "7.0", "3612.0.2.5", 1, "qr.create", "auto")
MAIL = Profile("com.apple.mail", "16.0", "3826.700.81.1.4", 1, "message.subject", "neutral")
MUSIC = Profile("com.apple.Music", "1.5.6", "1.5.6", 1, "audio.equalizer", "auto")
EQUALIZER = {"de": "Equalizer", "fr": "Égaliseur", "es": "Ecualizador", "en_GB": "Equaliser"}
CATALOG = {
    "mail": (MAIL,),
    "music": (MUSIC,),
    "logic": (LOGIC_DE, LOGIC_EN),
    "textedit": (TEXTEDIT,),
    "quicktime": (QUICKTIME,),
    "shortcuts": (SHORTCUTS,),
}
DURATION = {"de": "Dauer", "en": "Duration", "fr": "Durée", "es": "Duración"}
QR_NAMES = {"de": ("QR-Code erstellen",), "en": ("Make QR Code", "Create QR Code")}
