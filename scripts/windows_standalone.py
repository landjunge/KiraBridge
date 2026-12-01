#!/usr/bin/env python3
"""Offline Windows package entry point, using only its bundled CPython."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PAYLOAD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PAYLOAD / "src"))
from kirabridge.configured_workflow import package_fingerprint  # noqa: E402
from kirabridge.windows_package import (  # noqa: E402
    PackageError,
    install,
    rollback,
    status,
    uninstall,
)
from kirabridge.windows_runtime import validate_bundled_runtime  # noqa: E402


def launcher(root: Path) -> None:
    current = status(root)["current"]
    release = root / "releases" / current["release"]
    # Desktop module KirOS ships inside the release; kiros.cmd follows the release.
    kiros = (release / "src" / "kiros" / "cli.py").is_file()
    for name, action in (("KiraBridge.cmd", ""), ("kiros.cmd", "kiros ")):
        target = root / name
        if target.is_symlink():
            raise PackageError("Refusing a linked launcher")
        if action and not kiros:
            target.unlink(missing_ok=True)
            continue
        # Exit from this parsed line: rollback can rewrite the batch file. CALL
        # expands the child's errorlevel after Python returns, without enabling
        # delayed expansion for literal application arguments containing '!'.
        # An inherited ERRORLEVEL variable shadows CMD's dynamic value; clear it
        # only inside this launcher's local environment, preserving the caller.
        command = (
            '@echo off\r\nsetlocal\r\nset "ERRORLEVEL="\r\n"%~dp0releases\\'
            + current["release"]
            + '\\runtime\\python.exe" -I -B "%~dp0releases\\'
            + current["release"]
            + '\\scripts\\windows_standalone.py" --root "%~dp0." '
            + action
            + "%* & call exit /b %%errorlevel%%\r\n"
        )
        temporary = root / (name + ".new")
        with temporary.open("x", encoding="utf-8", newline="") as stream:
            stream.write(command)
        os.replace(temporary, target)
    validate_bundled_runtime(release / "runtime")


# The KiraBridge entry keeps its historical form; KirOS returns its exit code.
ENTRIES = {
    "kirabridge.cli": "from kirabridge.cli import main;main()",
    "kiros.cli": "import kirabridge.kiros_api;from kiros.cli import main;sys.exit(main())",
    "tollgate.check": "import tollgate.agent_gate,tollgate.usage_ledger",
}


def application(release: Path, module: str, arguments: list[str], **kwargs) -> int:
    # Isolated mode ignores host PYTHONPATH; inject only the verified installed source.
    code = "import sys;sys.path.insert(0,sys.argv.pop(1));" + ENTRIES[module]
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.call(
        [str(release / "runtime" / "python.exe"), "-I", "-B", "-c", code, str(release / "src")]
        + arguments,
        **kwargs,
    )


def kiros_smoke(payload: Path) -> None:
    """Offline check before switching: facade import and `kiros --version`, no key."""
    if not (payload / "src" / "kiros" / "cli.py").is_file():
        return
    with tempfile.TemporaryDirectory(prefix="kiros-smoke-") as home:
        # Never read the user's KirOS config during the check.
        env = dict(os.environ, XDG_CONFIG_HOME=home, XDG_STATE_HOME=home)
        if application(payload, "kiros.cli", ["--version"], env=env) != 0:
            raise PackageError("KirOS check failed (kirabridge.kiros_api / kiros --version)")


def tollgate_smoke(payload: Path, provenance: dict) -> None:
    """Offline check before switching: bundled TollGate matches its pin and imports."""
    pin = provenance.get("tollgate")
    if not pin:
        return
    try:
        fingerprint = package_fingerprint(payload / "src" / "tollgate")
    except (OSError, ValueError):
        fingerprint = None
    if not isinstance(pin, dict) or fingerprint != pin.get("package_sha256"):
        raise PackageError("TollGate check failed (package differs from its pin)")
    with tempfile.TemporaryDirectory(prefix="tollgate-smoke-") as home:
        # Never read the user's TollGate data during the check.
        env = dict(os.environ, HOME=home, USERPROFILE=home, TOLLGATE_HOME=home)
        env.pop("GNOM_WS", None)
        if application(payload, "tollgate.check", [], env=env) != 0:
            raise PackageError("TollGate check failed (tollgate.agent_gate / usage_ledger)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "action",
        choices=("install", "update", "rollback", "uninstall", "status", "run", "kiros"),
    )
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    rest = args.arguments
    if args.action not in {"run", "kiros"} and rest:
        parser.error("Only run accepts application arguments")
    root = args.root.absolute()
    if args.action in {"install", "update"}:
        validate_bundled_runtime(PAYLOAD / "runtime")
        kiros_smoke(PAYLOAD)
        provenance = json.loads((PAYLOAD / "provenance.json").read_text(encoding="utf-8"))
        tollgate_smoke(PAYLOAD, provenance)
        result = install(
            root,
            PAYLOAD,
            version=provenance["version"],
            commit=provenance["commit"],
            update=args.action == "update",
        )
        launcher(root)
    elif args.action == "rollback":
        result = rollback(root)
        launcher(root)
    elif args.action == "uninstall":
        if root in PAYLOAD.parents:
            raise PackageError(
                "Uninstall from the extracted package: Manage.cmd --root <root> uninstall"
            )
        result = uninstall(root)
        (root / "KiraBridge.cmd").unlink(missing_ok=True)
        (root / "kiros.cmd").unlink(missing_ok=True)
    elif args.action == "status":
        result = status(root)
    else:
        current = status(root)["current"]
        if current is None:
            raise PackageError("No installed release")
        release = root / "releases" / current["release"]
        module = "kiros.cli" if args.action == "kiros" else "kirabridge.cli"
        return application(release, module, rest)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PackageError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from error
