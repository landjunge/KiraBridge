"""Private onedir runtime. Native issue entrypoint clears the environment before exec."""

import json
import os
import re
import stat
import sys
from pathlib import Path

TARGET = "/Library/PrivilegedHelperTools/com.kirabridge.issuer/runtime/operator"


def access_check():
    # The upstream helper launches sys.executable -I -S -c after dropping privileges.
    # A frozen binary is not an interpreter. Never evaluate the fourth argument.
    writable, readable = json.load(sys.stdin)
    return int(
        any(os.access(p, os.W_OK) for p in writable) or any(os.access(p, os.R_OK) for p in readable)
    )


def run():
    args = sys.argv[1:]
    if os.geteuid() and args[:3] == ["-I", "-S", "-c"] and len(args) == 4:
        return access_check()
    audit = os.geteuid() and args == ["--offline-import-check"]
    if not audit and not (
        os.geteuid() == 0
        and sys.executable == TARGET
        and len(args) == 3
        and args[:2] == ["issue", "kiros"]
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", args[2])
        and stat.S_ISFIFO(os.fstat(1).st_mode)
    ):
        return 64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from protected_executor.cap1 import CapabilityClaims

    from kirabridge.agent_manager.issuer_operator import operator_main
    from kirabridge.agent_manager.worker_issuer import worker_scope
    from kirabridge.bridge_core.config import Config, is_vault_reference

    if audit:
        root = Path(sys._MEIPASS).resolve()
        if not all(Path(p).resolve().is_relative_to(root) for p in sys.path):
            return 65
        if not all((Ed25519PrivateKey, CapabilityClaims, Config, worker_scope, is_vault_reference)):
            return 66
        print("offline imports OK")
    else:
        operator_main()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:
        if os.geteuid() and sys.argv[1:] == ["--offline-import-check"]:
            raise
        sys.exit(77)
