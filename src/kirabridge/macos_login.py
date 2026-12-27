"""Read macOS login eligibility separately from a job's current launchd state."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

# SMAppService.statusForLegacyPlist(at:) on macOS 13+. No registration or UI.
_QUERY = """
ObjC.import("ServiceManagement");
function run(paths) {
    return JSON.stringify(paths.map(function(path) {
        return Number($.SMAppService.statusForLegacyURL($.NSURL.fileURLWithPath(path)));
    }));
}
"""
LABELS = (
    "com.kirabridge.bridge",
    "com.kirabridge.approvals",
    "com.kirabridge.chatgpt",
    "com.kirabridge.chat-events",
    "com.kirabridge.chat-events-http",
    "com.kirabridge.grok-app",
    "com.kirabridge.remote-relay",
)
HINT = "Systemeinstellungen → Allgemein → Anmeldeobjekte → Im Hintergrund erlauben"
HINT_EN = "System Settings → General → Login Items → Allow in the Background"


def login_status(home: Path | None = None) -> dict[str, str]:
    if sys.platform != "darwin":
        return {}
    root = (home or Path.home()) / "Library/LaunchAgents"
    paths = {label: root / f"{label}.plist" for label in LABELS}
    paths = {label: path for label, path in paths.items() if path.is_file()}
    if not paths:
        return {}
    unknown = dict.fromkeys(paths, "unknown")
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", _QUERY, *map(str, paths.values())],
            capture_output=True,
            timeout=2,
            check=True,
        )
        values = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return unknown
    if not isinstance(values, list) or len(values) != len(paths):
        return unknown
    states = {1: "enabled", 2: "requires_approval"}
    return {
        label: states.get(value, "unknown") if type(value) is int else "unknown"
        for label, value in zip(paths, values, strict=True)
    }
