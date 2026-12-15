"""Index local Logic metadata without loading third-party audio units."""

import json
import plistlib
from pathlib import Path


def inventory():
    rows = []
    root = Path("/Applications/Logic Pro.app/Contents/Resources/Plug-In Settings")
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        order = folder / "CSParameterOrder.plist"
        params = (
            plistlib.loads(order.read_bytes()).get("ControlSurfaceParameterOrder", [])
            if order.exists()
            else []
        )
        rows.append(
            dict(
                name=folder.name,
                source="Logic preset folder",
                parameters=[s for s in params if isinstance(s, str)],
                presets=sum(1 for _ in folder.rglob("*.pst")),
            )
        )
    for base in (Path("/Library"), Path.home() / "Library"):
        for bundle in sorted((base / "Audio/Plug-Ins/Components").glob("*.component")):
            try:
                info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
            except (OSError, plistlib.InvalidFileException):
                info = {}
            rows.append(
                dict(
                    name=bundle.stem,
                    source="Component bundle",
                    parameters=[],
                    version=str(info.get("CFBundleShortVersionString", "")),
                    components=[
                        str(c.get("name", ""))
                        for c in info.get("AudioComponents", [])
                        if isinstance(c, dict)
                    ],
                )
            )
    return {
        "plugins": rows,
        "scope": "Preset folders and component files only. Availability untested.",
    }


if __name__ == "__main__":
    print(json.dumps(inventory(), ensure_ascii=False, indent=2))
