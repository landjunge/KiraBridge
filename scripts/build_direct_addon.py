"""Build or verify the portable KirOS + ThreadDesk worker add-on without activation."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from kirabridge.release_versions import load_release_versions  # noqa: E402

STAGE = "scripts/stage_direct.py"
REQUIRED = (
    "kiros/" + STAGE,
    "kiros/src/kiros/direct.py",
    "td/src/threaddesk/services/commands/worker.py",
)
GUIDE = """# KirOS and ThreadDesk direct worker add-on for macOS and Linux

Compare the archive SHA-256 with the trusted release checksum before extraction.
Extract into a new private directory at its final location. From its unpacked root,
verify all files with `shasum -a 256 -c SHA256SUMS` or `sha256sum -c SHA256SUMS`.

For an explicitly requested private setup, use the installed KiraBridge release's
own Python 3.11+ interpreter and an existing, owned ThreadDesk workspace.

    "$BRIDGE_PYTHON" -I -B kiros/scripts/stage_direct.py "$THREADDESK_WORKSPACE"
    ./env/bin/kiros --version
    ./env/bin/td --help

The commands create private launchers here. Keep this directory and the referenced
Bridge installation in place. No global command, application, credential or service
is replaced. The package does not configure SSH, grant access, or start a worker.
Live use needs an authorized KirOS principal and profile on the chosen host.
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def valid(name):
    path = PurePosixPath(name)
    return (
        not path.is_absolute()
        and ".." not in path.parts
        and path.as_posix() == name
        and name.isprintable()
        and "\\" not in name
    )


def sources(repo, pin, prefix):
    paths = ["src", "LICENSE", "pyproject.toml"]
    if prefix == "kiros":
        paths.append(STAGE)
    data = subprocess.check_output(["git", "-C", str(repo), "archive", "--format=tar", pin, *paths])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            if member.isdir():
                continue
            if not member.isfile() or not valid(member.name):
                raise ValueError(f"Invalid source member {member.name}")
            files[f"{prefix}/{member.name}"] = archive.extractfile(member).read()
    return files


def manifest(pins):
    return (
        json.dumps(
            {
                "schema": "kirabridge.direct-addon.v1",
                "version": pins["version"],
                "kiros": pins["KIROS"],
                "threaddesk": pins["THREADDESK"],
                "platforms": ["macOS", "Linux"],
            },
            indent=2,
        )
        + "\n"
    ).encode()


def checksums(files):
    return "".join(f"{sha(data)}  {name}\n" for name, data in sorted(files.items())).encode()


def verify(path, pins):
    digest = sha(path.read_bytes())
    if Path(str(path) + ".sha256").read_bytes() != f"{digest}  {path.name}\n".encode():
        raise ValueError("Archive checksum mismatch")
    files = {}
    seen = set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            name = member.name.removeprefix("direct/")
            if (
                not member.isfile()
                or not member.name.startswith("direct/")
                or not valid(name)
                or name.casefold() in seen
            ):
                raise ValueError("Invalid archive entry")
            seen.add(name.casefold())
            files[name] = archive.extractfile(member).read()
    sums = files.pop("SHA256SUMS", None)
    if files.get("release.json") != manifest(pins) or sums != checksums(files):
        raise ValueError("Add-on pins or content mismatch")
    for name in REQUIRED:
        if not files.get(name):
            raise ValueError(f"Missing worker component {name}")
        compile(files[name], name, "exec")
    return digest


def build(out, kiros, td, pins):
    files = {
        **sources(kiros, pins["KIROS"], "kiros"),
        **sources(td, pins["THREADDESK"], "td"),
        "release.json": manifest(pins),
        "README.md": GUIDE.encode(),
    }
    files["SHA256SUMS"] = checksums(files)
    out.mkdir(parents=True, exist_ok=True)
    name = f"KiraBridge-{pins['version']}-KirOS-ThreadDesk-direct.tar.gz"
    path = out / name
    with (
        path.open("wb") as stream,
        gzip.GzipFile(fileobj=stream, filename="", mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        for key, data in sorted(files.items()):
            item = tarfile.TarInfo("direct/" + key)
            item.size = len(data)
            item.mode = 0o600
            archive.addfile(item, io.BytesIO(data))
    Path(str(path) + ".sha256").write_text(f"{sha(path.read_bytes())}  {name}\n")
    verify(path, pins)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--verify", type=Path)
    parser.add_argument("--kiros-repo", type=Path, default=Path.home() / "KirOS")
    parser.add_argument("--threaddesk-repo", type=Path, default=Path.home() / "threaddesk")
    args = parser.parse_args()
    pins = load_release_versions()
    if args.verify:
        print(verify(args.verify, pins), args.verify)
    else:
        print(build(args.out, args.kiros_repo, args.threaddesk_repo, pins))


if __name__ == "__main__":
    main()
