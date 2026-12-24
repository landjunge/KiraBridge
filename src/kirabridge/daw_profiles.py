"""What is actually known per DAW about control routes.

A shared protocol is not evidence: speaking Mackie Control marks nothing as supported. Every
capability is `unverified` until a route was observed in that application, and only
`observed_once` or better lets a batch write. See docs/DAW-CONTROL.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UNVERIFIED = "unverified"
OBSERVED = "observed_once"  # seen once in the application itself
DISPLAY_ONLY = "display_only"  # only the surface display answered
PARTIAL = "observed_partially"  # a narrow case was seen; not enough to run it
NOT_IN_PROTOCOL = "not_in_protocol"  # the protocol has no message for it
STATUSES = (UNVERIFIED, OBSERVED, PARTIAL, DISPLAY_ONLY, NOT_IN_PROTOCOL)

# Over a control surface protocol. The live write modes make the DAW record automation
# while it plays; that is not the same as editing points.
SURFACE = ("track_names", "fader", "mute", "solo", "pan", "plugin_parameter", "sixteen_channels")
LIVE_AUTOMATION = ("automation_touch", "automation_latch", "automation_write")
# Without playback, at given time positions. Needs a route of its own (project file or the
# application's scripting interface).
POINTS = ("automation_points_read", "automation_points_create", "automation_points_edit")
PROJECT = ("track_list_complete", "stable_track_id")
CAPABILITIES = (*SURFACE, *LIVE_AUTOMATION, *POINTS, *PROJECT)


@dataclass(frozen=True)
class Profile:
    daw: str
    name: str
    protocol: str  # "mcu" or "hui"
    known: dict[str, str] = field(default_factory=dict)  # capability -> status
    mapping: dict[str, str] = field(default_factory=dict)  # only what was observed
    evidence: str = ""

    def status(self, capability: str) -> str:
        if capability not in CAPABILITIES:
            raise ValueError(f"unknown capability {capability!r}")
        if capability in self.known:
            return self.known[capability]
        # A point with a time position does not exist in either surface protocol; whether
        # the application offers another route is still unknown (see `direct`).
        return UNVERIFIED

    def surface_status(self, capability: str) -> str:
        return NOT_IN_PROTOCOL if capability in POINTS else self.status(capability)

    def row(self) -> dict[str, dict[str, str]]:
        return {
            capability: {"surface": self.surface_status(capability), "any": self.status(capability)}
            for capability in CAPABILITIES
        }


LOGIC = Profile(
    "logic",
    "Logic Pro",
    "mcu",
    known={
        "track_names": OBSERVED,
        "fader": OBSERVED,
        "mute": OBSERVED,
        "solo": OBSERVED,
        "pan": OBSERVED,
        "plugin_parameter": DISPLAY_ONLY,
        "sixteen_channels": OBSERVED,
        "track_list_complete": OBSERVED,  # from the project file, not over MCU
        # Menu and event list, not MCU: one point, volume and pan, edited in unit steps.
        "automation_points_read": PARTIAL,
        "automation_points_create": PARTIAL,
        "automation_points_edit": PARTIAL,
    },
    mapping={
        "identity": "surface position and shown label; hidden and collapsed tracks are absent",
        "labels": "six characters, abbreviated by the application, not reversible",
        "sixteen_channels": "bank offsets 0 and 8 set by hand in the control surface setup",
        "fader": "pitch bend echo, quantised",
        "automation_points": (
            "menu creates one point of the shown parameter (worked once), event list reads it "
            "and steps position and value by one; no second point, no plug-in parameter"
        ),
    },
    evidence="App Atlas kb-logicroutes/1, Logic Pro 12.2 (Intel), one run each; "
    "automation points: docs/logic-control 7258753",
)

PROFILES: dict[str, Profile] = {
    p.daw: p
    for p in (
        LOGIC,
        Profile("cubase", "Cubase", "mcu"),
        Profile("ableton_live", "Ableton Live", "mcu"),
        Profile("reaper", "REAPER", "mcu"),
        Profile("studio_one", "Studio One", "mcu"),
        Profile("bitwig", "Bitwig Studio", "mcu"),
        Profile("fl_studio", "FL Studio", "mcu"),
        Profile("pro_tools", "Pro Tools", "hui"),  # HUI profile: later
    )
}
