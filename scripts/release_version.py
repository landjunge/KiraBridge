#!/usr/bin/env python3
"""One version per deliverable state: check that all sources agree, or raise the RC.

    release_version.py check [--commit REV]   all version sources agree (and match REV)
    release_version.py bump                   next release candidate in all of them

Standard library only, so it runs on any build runner before dependencies exist.
"""

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "src/kirabridge/release-versions.json"
# file -> the one place in it that states KiraBridge's own version
PLACES = {
    MANIFEST: r'("version":\s*")([^"]+)(")',
    "pyproject.toml": r'(?m)^(version = ")([^"]+)(")',
    "uv.lock": r'(?m)^(name = "kirabridge"\nversion = ")([^"]+)(")',
}


def _loader():
    path = ROOT / "src/kirabridge/release_versions.py"
    spec = importlib.util.spec_from_file_location("_release_versions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stated(read) -> dict:
    """The version each source states; a source without exactly one fails."""
    result = {}
    for name, pattern in PLACES.items():
        # Git may check text out with CRLF on Windows; the content is what counts.
        found = re.findall(pattern, read(name).replace("\r\n", "\n"))
        if len(found) != 1:
            raise SystemExit(f"{name}: expected exactly one KiraBridge version")
        result[name] = found[0][1]
    return result


def check(root: Path = ROOT) -> dict:
    """Family pins of a tree whose version sources agree."""
    versions = stated(lambda name: (root / name).read_bytes().decode("utf-8"))
    pins = _loader().load_release_versions(root / MANIFEST)
    if set(versions.values()) != {pins["version"]}:
        raise SystemExit(
            "Version sources differ: " + ", ".join(f"{k}={v}" for k, v in versions.items())
        )
    return pins


def committed(read_blob, root: Path = ROOT) -> dict:
    """Like check, after proving the checkout holds what the commit holds."""
    for name in PLACES:
        if (root / name).read_bytes().replace(b"\r\n", b"\n") != read_blob(name):
            raise SystemExit(f"{name} differs from the commit")
    return check(root)


def bump(root: Path = ROOT) -> str:
    current = check(root)["version"]
    match = re.fullmatch(r"(\d+\.\d+\.\d+rc)(\d+)", current)
    if not match:
        raise SystemExit(f"{current} is not a release candidate")
    new = f"{match[1]}{int(match[2]) + 1}"
    for name, pattern in PLACES.items():
        path = root / name
        text = re.sub(pattern, lambda m: m[1] + new + m[3], path.read_bytes().decode("utf-8"))
        path.write_bytes(text.encode("utf-8"))
    return new


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "bump"))
    parser.add_argument("--commit")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "bump":
        if args.github_output:
            parser.error("--github-output requires check")
        print(bump())
        return

    def blob(name):
        return subprocess.check_output(["git", "-C", str(ROOT), "show", f"{args.commit}:{name}"])

    pins = committed(blob) if args.commit else check()
    print("Version", pins["version"])
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as output:
            for name in ("THREADDESK", "KIROS", "TOLLGATE"):
                print(f"{name.lower()}={pins[name]}", file=output)
    if args.commit:
        ids = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", args.commit, args.commit + "^{tree}"], text=True
        ).split()
        print("Source commit", ids[0], "tree", ids[1])


if __name__ == "__main__":
    sys.exit(main())
