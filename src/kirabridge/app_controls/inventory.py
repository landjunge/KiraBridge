"""Local Apple application inventory. Package metadata only, no running-app enumeration."""

import os
import plistlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError


@dataclass(frozen=True)
class Installed:
    bundle: str
    name: str
    version: str
    build: str
    path: Path


def locations():
    if sys.platform != "darwin":
        return
    for path in (
        "/System/Applications",
        "/Applications",
        str(Path.home() / "Applications"),
        "/System/Library/CoreServices/Applications",
        "/Library/Apple/System/Applications",
        "/Library/Developer/Applications",
    ):
        yield Path(path)
    yield Path("/System/Library/CoreServices")


def packages(root):
    # Don't descend into arbitrary bundles, web apps, aliases, simulator runtimes or user data.
    core = root == Path("/System/Library/CoreServices")
    for folder, dirs, _ in os.walk(root, followlinks=False):
        base = Path(folder)
        for name in sorted(dirs):
            if name.endswith(".app") and not name.startswith("."):
                app = base / name
                # Safari is a link from /Applications into the sealed system volume.
                if app.is_symlink():
                    try:
                        if not app.resolve(strict=True).is_relative_to("/System"):
                            continue
                    except (OSError, RuntimeError):
                        continue
                yield app
        dirs[:] = (
            []
            if core
            else [name for name in dirs if "." not in name and not (base / name).is_symlink()]
        )


def read_plist(path):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("metadata too large")
    with path.open("rb") as stream:
        return plistlib.load(stream)


def inspect_bundle(path):
    contents = path / "Contents"
    info = read_plist(contents / "Info.plist")
    bundle = info.get("CFBundleIdentifier", "")
    if (
        not re.fullmatch(r"com\.apple\.[A-Za-z0-9._-]+", bundle)
        or bundle.startswith("com.apple.Safari.WebApp.")
        or (
            info.get("CFBundlePackageType", "APPL") != "APPL"
            and (bundle, info["CFBundlePackageType"])
            not in {("com.apple.finder", "FNDR"), ("com.apple.Passwords", "XPC!")}
        )
    ):
        return None
    if str(path.parent) == "/System/Library/CoreServices" and (
        info.get("LSBackgroundOnly") or info.get("LSUIElement")
    ):
        return None
    name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem
    try:
        table = read_plist(contents / "Resources/InfoPlist.loctable").get("de", {})
        name = table.get("CFBundleDisplayName") or table.get("CFBundleName") or name
    except (OSError, ExpatError, ValueError, plistlib.InvalidFileException, AttributeError):
        pass
    return Installed(
        bundle,
        str(name)[:120],
        str(info.get("CFBundleShortVersionString", "")),
        str(info.get("CFBundleVersion", "")),
        path,
    )


def inventory(roots=None):
    seen = set()
    apps = []
    candidates = [
        app for root in (locations() if roots is None else roots) for app in packages(root)
    ]
    for path in candidates:
        try:
            canonical = path.resolve()
            if canonical in seen:
                continue
            seen.add(canonical)
            app = inspect_bundle(path)
            if app:
                apps.append(app)
                if app.bundle == "com.apple.dt.Xcode":
                    for folder in ("Applications", "Developer/Applications"):
                        candidates.extend(packages(path / "Contents" / folder))
        except (
            OSError,
            ExpatError,
            ValueError,
            TypeError,
            AttributeError,
            RuntimeError,
            plistlib.InvalidFileException,
        ):
            # One unreadable package cannot invalidate the remaining inventory.
            continue
    return sorted(apps, key=lambda a: (a.name.casefold(), a.bundle, str(a.path)))
