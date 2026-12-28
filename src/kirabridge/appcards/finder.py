"""A file named without its path: the one file of that name inside the caller's folders.

Only for reading. Spotlight does not index everything, so "only one found" is not proof that
there is only one, and a change therefore still needs the full path.
"""

import subprocess
import sys
import unicodedata
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope

SHOWN = 8


def spotlight(name: str, root: str) -> list[str]:
    if sys.platform != "darwin":
        return []
    done = subprocess.run(
        ["/usr/bin/mdfind", "-0", "-onlyin", root, f'kMDItemFSName == "{name}"c'],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return [p for p in done.stdout.split("\0") if p]


def same_name(path: str, name: str) -> bool:
    def fold(text):
        return unicodedata.normalize("NFC", text).casefold()

    return fold(Path(path).name) == fold(name)


def by_name(action: dict, values: dict, scope: PathScope, allowed) -> dict:
    """``values`` with every bare file name replaced by its path. ``allowed(path)`` says
    whether the caller may use a path."""
    named = [
        n
        for n, spec in action["params"].items()
        if spec["type"] == "app_object"
        and isinstance(values.get(n), str)
        and values[n]
        and "/" not in values[n]
        and not values[n].startswith("kbref:")
    ]
    if not named:
        return values
    if action.get("effect") != "read":
        raise BridgeError("target_path_required", "Changing a file needs its absolute path")
    result = dict(values)
    for n in named:
        name = values[n]
        if any(c in name for c in '"\\*') or name in (".", ".."):
            raise BridgeError("target_path_required", "This name needs its absolute path")
        found = sorted(
            {
                p
                for root in scope.roots
                for p in spotlight(name, str(root))
                if same_name(p, name) and allowed(p)
            }
        )
        if not found:
            raise BridgeError("target_missing", "No file of this name was found; give its path")
        if len(found) > 1:
            more = f" (+{len(found) - SHOWN})" if len(found) > SHOWN else ""
            raise BridgeError("ambiguous_target", f"mehrdeutig: {', '.join(found[:SHOWN])}{more}")
        result[n] = found[0]
    return result
