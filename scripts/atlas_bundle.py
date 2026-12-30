"""Build the macOS service wheel with a read-only, commit-pinned Atlas snapshot."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

PINS = "src/kirabridge/appcards/bundle.json"
CARDS = "kirabridge/appcards/bundled"
ENGINE = "appatlas"
ADAPTERS = "kirabridge_app_adapters"
NOTICES = ("LICENSE", "THIRD_PARTY_NOTICES.md")


def archive(repo, commit, *paths):
    """Only regular files from the exact commit. No checkout or user's runtime data."""
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Expected a complete source pin")
    command = ["git", "--no-replace-objects", "-C", str(repo)]
    resolved = subprocess.check_output(
        [*command, "rev-parse", "--verify", commit + "^{commit}"], text=True
    ).strip()
    if resolved != commit:
        raise ValueError("Unexpected source commit")
    raw = subprocess.check_output([*command, "archive", "--format=tar", commit, *paths])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for member in tar:
            if member.isdir():
                continue
            path = Path(member.name)
            if (
                not member.isfile()
                or path.is_absolute()
                or ".." in path.parts
                or str(path) != member.name
                or member.name in files
            ):
                raise ValueError("Invalid source member")
            files[member.name] = tar.extractfile(member).read()
    return files


def verify_catalog(files, count):
    index = json.loads(files["search/index.json"])["entries"]
    expected = {"search/index.json", "SHA256SUMS"}
    sums = {}
    for item in index:
        name = item["package"]
        search = item["search"]
        if (
            not re.fullmatch(r"macos\.[\w.-]+\.kbcard", name)
            or name in sums
            or search != name.removesuffix(".kbcard") + ".json"
        ):
            raise ValueError("Invalid Atlas index entry")
        for path, digest in (
            (name, item["package_sha256"]),
            ("search/" + search, item["search_sha256"]),
        ):
            if hashlib.sha256(files[path]).hexdigest() != digest:
                raise ValueError(f"Atlas checksum mismatch: {path}")
            expected.add(path)
        sums[name] = item["package_sha256"]
    manifest = files["SHA256SUMS"].decode().splitlines()
    if (
        len(index) != count
        or len(manifest) != count
        or set(manifest) != {f"{digest}  {name}" for name, digest in sums.items()}
        or set(files) != expected
    ):
        raise ValueError("Atlas snapshot inventory mismatch")


def snapshot(pins, atlas_repo, adapters_repo):
    atlas = archive(atlas_repo, pins["atlas"], ENGINE, "dist/macos", "pyproject.toml", *NOTICES)
    project = tomllib.loads(atlas["pyproject.toml"].decode())["project"]
    expected = (
        "kirabridge-app-adapters @ git+https://github.com/landjunge/"
        "KiraBridge-App-Adapters-Public@" + pins["adapters"]
    )
    if expected not in project["optional-dependencies"]["apple"]:
        raise ValueError("Adapter commit differs from the Atlas Apple adapter pin")
    adapters = archive(adapters_repo, pins["adapters"], "src/" + ADAPTERS, *NOTICES)
    dist = {
        name.removeprefix("dist/macos/"): data
        for name, data in atlas.items()
        if name.startswith("dist/macos/")
    }
    verify_catalog(dist, pins["macos_packages"])
    data = {n: b for n, b in atlas.items() if n.startswith(ENGINE + "/")}
    data.update({n[4:]: b for n, b in adapters.items() if n.startswith("src/" + ADAPTERS + "/")})
    data.update({f"{CARDS}/macos/{n}": b for n, b in dist.items()})
    for key, source in (("atlas", atlas), ("adapters", adapters)):
        data.update({f"{CARDS}/{key}/{name}": source[name] for name in NOTICES})
    return data


def build_wheel(output, commit, epoch, atlas_repo, adapters_repo):
    """Use the project's normal wheel backend. External files never enter the checkout."""
    base = archive(".", commit, "src", "pyproject.toml", "LICENSE", "tools/eos-dmx/src")
    pins = json.loads(base[PINS])
    extra = snapshot(pins, atlas_repo, adapters_repo)
    with tempfile.TemporaryDirectory(prefix="atlas-wheel-") as temp:
        stage = Path(temp)
        for name, data in base.items():
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        for name, data in extra.items():
            dest = stage / "snapshot" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        pyproject = stage / "pyproject.toml"
        table = "[tool.hatch.build.targets.wheel.force-include]\n"
        source = pyproject.read_text()
        if source.count(table) != 1:
            raise ValueError("Expected the existing wheel inclusion table")
        additions = "".join(f'"snapshot/{p}" = "{p}"\n' for p in (ENGINE, ADAPTERS, CARDS))
        pyproject.write_text(source.replace(table, table + additions))
        subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(output.resolve()), str(stage)],
            check=True,
            env=dict(os.environ, SOURCE_DATE_EPOCH=epoch),
        )
    (wheel,) = output.glob("kirabridge-*.whl")
    with zipfile.ZipFile(wheel) as package:
        if len(set(package.namelist())) != len(package.namelist()):
            raise ValueError("Duplicate wheel members")
        for name, data in {**extra, PINS[4:]: base[PINS]}.items():
            if package.read(name) != data:
                raise ValueError(f"Wheel changed Atlas member: {name}")
    return pins
