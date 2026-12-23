"""No-launch profiles. Only disposable fixtures and installed app resources are read."""

import asyncio
import json
import plistlib
import re
import tempfile
import wave
from pathlib import Path

from .mail import check_message, make_message, simulated_window
from .media import wav_duration
from .profiles import EQUALIZER, MAIL, MUSIC
from .resolver import Unresolved, normalize, one

APPLICATIONS = Path("/System/Applications")
TYPES = {
    MAIL: ("Mail.app", "com.apple.mail.email"),
    MUSIC: ("Music.app", "com.microsoft.waveform-audio"),
}

# Enumerate candidates for this one synthetic file. Never open it or return the
# other candidates to the caller. A supported handler need not be the default.
_HANDLER = r"""
import AppKit
import UniformTypeIdentifiers
struct Query: Decodable { let file, app, bundle, type: String }
let input = FileHandle.standardInput.readDataToEndOfFile()
let query = try JSONDecoder().decode(Query.self, from: input)
let file = URL(fileURLWithPath: query.file)
let target = URL(fileURLWithPath: query.app).resolvingSymlinksInPath()
let type = try file.resourceValues(forKeys: [.contentTypeKey]).contentType
guard type?.identifier == query.type else {exit(2)}
let apps = NSWorkspace.shared.urlsForApplications(toOpen: file).filter {
    $0.resolvingSymlinksInPath().path == target.path &&
    Bundle(url: $0)?.bundleIdentifier == query.bundle
}
guard apps.count == 1 else {exit(3)}
"""


async def check_handler(profile, file, app, content_type):
    data = json.dumps(dict(file=str(file), app=str(app), bundle=profile.bundle, type=content_type))
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/swift",
        "-e",
        _HANDLER,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(30):
            await proc.communicate(data.encode())
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise Unresolved(
            {2: "file_type_mismatch", 3: "handler_unconfirmed"}.get(
                proc.returncode, "workspace_unavailable"
            )
        )


def package(profile):
    name, content_type = TYPES[profile]
    app = APPLICATIONS / name
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    if info["CFBundleIdentifier"] != profile.bundle:
        raise Unresolved("bundle_mismatch")
    if not any(
        item.get("CFBundleTypeRole") in ("Viewer", "Editor")
        and content_type in item.get("LSItemContentTypes", [])
        for item in info.get("CFBundleDocumentTypes", [])
    ):
        raise Unresolved("type_undeclared")
    return app, content_type, info["CFBundleShortVersionString"], info["CFBundleVersion"]


def menu(resources, locale):
    if not re.fullmatch(r"[a-z]{2,3}(?:[_-][A-Za-z0-9]{2,8}){0,2}", locale):
        raise Unresolved("unsupported_locale")
    path = resources / (locale + ".lproj") / "MainMenu.strings"
    if not path.is_file():
        raise Unresolved("missing_locale")
    with path.open("rb") as stream:
        return plistlib.load(stream)


def equalizer(resources, locale):
    # Discover the common key from independently localized anchors on this build.
    # A missing translation is not permission to guess an English label.
    def key_for(table, label):
        return one(
            key
            for key, value in table.items()
            if key.endswith(".title") and normalize(value) == normalize(label)
        )

    keys = []
    for lang, label in EQUALIZER.items():
        try:
            table = menu(resources, lang)
        except Unresolved as exc:
            if str(exc) == "missing_locale":
                continue
            raise
        keys.append(key_for(table, label))
    if len(keys) < 2:
        raise Unresolved("insufficient_anchors")
    key = one(set(keys))
    target = menu(resources, locale)
    label = target.get(key)
    if not label or not normalize(label) or key_for(target, label) != key:
        raise Unresolved("unconfirmed_translation")
    return {"menu_key": key, "label": label, "locale": locale}


async def inspect_fixture(profile, locale=None):
    app, uti, release, build = package(profile)
    result = {
        "bundle": profile.bundle,
        "goal": profile.goal,
        "profile": profile.revision,
        "version": release,
        "build": build,
        "reference_build": (release, build) == (profile.version, profile.build),
        "live_ui": False,
        "content_type": uti,
    }
    with tempfile.TemporaryDirectory(prefix="kb-isolated-") as directory:
        if profile == MAIL:
            file = Path(directory) / "sample.eml"
            expected = make_message(file)
            result.update(
                status="adapter_checked",
                adapter=check_message(lambda: simulated_window(file), expected),
            )
        else:
            file = Path(directory) / "silence.wav"
            with wave.open(str(file), "wb") as stream:
                stream.setparams((1, 2, 8000, 0, "NONE", ""))
                stream.writeframes(bytes(3 * 8000 * 2))
            if wav_duration(file) != 3:
                raise Unresolved("fixture_changed")
            result.update(
                status="resources_checked",
                seconds=3,
                **equalizer(app / "Contents/Resources", locale if locale is not None else "de"),
            )
        await check_handler(profile, file, app, uti)
        if package(profile) != (app, uti, release, build):
            raise Unresolved("changed")
        return {**result, "registered_handler": True}
