"""Install one locally reviewed payload or retire that same installation. No pairing or launch."""

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

BASE = "/Library/PrivilegedHelperTools"
TARGET = "com.kirabridge.issuer"


def command(archive, digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Require the independently reviewed SHA-256")
    # All privileged instructions are literals passed by value, never a path to a script.
    plan = f"""set -eu
umask 077
cd /
base={BASE}
target="$base/{TARGET}"
test ! -L "$base"
test "$(/usr/bin/stat -f '%u:%Lp' "$base")" = 0:755
test "$(/usr/bin/stat -f '%u:%Lp' /Library)" = 0:755
lock="$base/.kirabridge.issuer.lock"
/bin/mkdir "$lock"
trap '/bin/rmdir "$lock"' EXIT
"""
    if archive is None:
        plan += f"""test ! -L "$target"
test "$(/usr/bin/stat -f '%u:%Lp' "$target")" = 0:755
test "$(/bin/cat "$target/.bundle-sha256")" = {digest}
safe=$(/usr/bin/mktemp -d "$base/.kirabridge.retired.XXXXXXXX")
/bin/mv "$target" "$safe/payload"
"""
    else:
        archive = archive.resolve(strict=True)
        if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected local package")
        plan += f"""test ! -e "$target"
test ! -L "$target"
safe=$(/usr/bin/mktemp -d "$base/.kirabridge.install.XXXXXXXX")
/usr/bin/install -m 0600 {shlex.quote(str(archive))} "$safe/package"
cd "$safe"
hash=$(/usr/bin/openssl dgst -sha256 -r package)
test "${{hash%% *}}" = {digest}
/usr/bin/tar --no-same-owner -xf package
test -x payload/issue
test -x payload/runtime/operator
/usr/bin/codesign --verify --strict payload/issue
/usr/bin/codesign --verify --strict payload/runtime/operator
/usr/bin/codesign --verify --strict payload/runtime/_internal/Python.framework
/usr/sbin/chown -Rh root:wheel payload
/bin/chmod -RN payload
/bin/chmod -R a+rX,go-w payload
echo {digest} > payload/.bundle-sha256
/bin/rm package
/bin/mv payload "$target"
cd /
/bin/rmdir "$safe"
"""
    return (
        "/usr/bin/env -i PATH=/usr/bin:/bin HOME=/var/root OPENSSL_CONF=/dev/null /bin/sh -c "
        + shlex.quote(plan)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install", type=Path)
    action.add_argument("--retire", action="store_true")
    parser.add_argument("--sha256", required=True)
    prompt = parser.add_mutually_exclusive_group()
    prompt.add_argument(
        "--approve", action="store_true", help="Request interactive macOS authorization"
    )
    prompt.add_argument(
        "--approve-terminal", action="store_true", help="Request approval from a visible TTY"
    )
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("Use a non-root macOS account")
    plan = command(args.install, args.sha256)
    if args.approve_terminal:
        if not (sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()):
            parser.error("Approval requires the operator's terminal")
        subprocess.run(
            ["/usr/bin/sudo", "-k", "--", *shlex.split(plan)],
            check=True,
            cwd="/",
            env={"PATH": "/usr/bin:/bin"},
        )
        return
    if not args.approve:
        print(plan)
        return
    script = (
        "const app = Application.currentApplication(); app.includeStandardAdditions = true; "
        f"app.doShellScript({json.dumps(plan)}, {{administratorPrivileges: true}})"
    )
    subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", script],
        check=True,
        env={"PATH": "/usr/bin:/bin"},
        cwd="/",
    )


if __name__ == "__main__":
    main()
