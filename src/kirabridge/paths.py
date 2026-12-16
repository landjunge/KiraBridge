"""Central path resolution for the KiraBridge Family directory architecture (v1).

New layout: <FAMILY>/KiraBridge/{program,data,config,state,backups,work}.
New profiles default to Family storage. For existing profiles until activation in
<FAMILY>/KiraBridge/tool.json, internal functions return the historical legacy
paths (~/.config/kirabridge, ~/.local/share/kirabridge, ~/.local/state/kirabridge,
~/Library/Logs). Work files always use the user documents directory.
Resolution never creates anything; only write_manifests() writes,
and only when a command asks for it.
"""

import json
import os
import sys
from pathlib import Path

from kirabridge.private_files import write_private

CONTRACT = "directory-architecture-v1"
FAMILY_DIR = "KiraBridge Family"
TOOL_KEY = "kirabridge"
TOOL_DIR = "KiraBridge"
SUBDIRS = ("program", "data", "config", "state", "backups", "work")


def family_root() -> Path:
    override = os.environ.get("KIRABRIDGE_FAMILY_HOME")
    if override:
        return Path(override).expanduser().absolute()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / FAMILY_DIR
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
        return Path(base) / FAMILY_DIR
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(base) / FAMILY_DIR


def tool_root() -> Path:
    return family_root() / TOOL_DIR


def layout_active() -> bool:
    """True only when tool.json exists and says layout_state == "active"."""
    try:
        manifest = json.loads((tool_root() / "tool.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("layout_state") == "active"


def _uses_family_storage() -> bool:
    if layout_active():
        return True
    # A pending migration, explicit migration root or old profile keeps the
    # entire legacy group together until explicitly activated.
    if os.environ.get("KIRABRIDGE_FAMILY_HOME"):
        return False
    home = Path.home()
    return not any(
        os.path.lexists(path)
        for path in (
            tool_root() / "tool.json",
            home / ".config/kirabridge",
            home / ".local/share/kirabridge",
            home / ".local/state/kirabridge",
        )
    )


def _pick(sub: str, legacy: Path) -> Path:
    return tool_root() / sub if _uses_family_storage() else legacy


def config_dir() -> Path:
    return _pick("config", Path.home() / ".config/kirabridge")


def data_dir() -> Path:
    return _pick("data", Path.home() / ".local/share/kirabridge")


def state_dir() -> Path:
    return _pick("state", Path.home() / ".local/state/kirabridge")


def program_dir() -> Path:
    return _pick("program", Path.home() / ".local/share/kirabridge/install")


def backups_dir() -> Path:
    return _pick("backups", Path.home() / ".local/share/kirabridge/backups")


def work_dir() -> Path:
    return application_work_dir(TOOL_DIR)


def application_work_dir(app_name: str) -> Path:
    """User-facing files for a Family app. Internal state uses a different root."""
    _validate_app(app_name)
    return documents_root() / FAMILY_DIR / app_name


def _validate_app(name: str) -> None:
    if not name or name in (".", "..") or any(c in name for c in "/\\:\0"):
        raise ValueError("Expected one Family app name")


def documents_root() -> Path:
    home = Path.home()
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value = os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0])
                if Path(value).is_absolute():
                    return Path(value)
        except (ImportError, OSError):
            pass
    elif sys.platform.startswith("linux"):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        try:
            for line in (config / "user-dirs.dirs").read_text(encoding="utf-8").splitlines():
                if line.startswith('XDG_DOCUMENTS_DIR="') and line.endswith('"'):
                    value = line.split('"')[1]
                    if value.startswith("$HOME/"):
                        value = str(home) + value[5:]
                    if Path(value).is_absolute() and Path(value) != home:
                        return Path(value)
        except (OSError, UnicodeError):
            pass
    return home / "Documents"


def application_data_dir(app_name: str) -> Path:
    """Internal state for a Family app."""
    _validate_app(app_name)
    return family_root() / app_name


def log_dir() -> Path:
    if _uses_family_storage():
        return tool_root() / "state/logs"
    return Path.home() / "Library/Logs" if sys.platform == "darwin" else state_dir()


def config_file() -> Path:
    return config_dir() / "config.toml"


def credentials_file() -> Path:
    return config_dir() / "credentials.json"


def relay_config_file() -> Path:
    return config_dir() / "remote-relay.json"


def family_windows_file() -> Path:
    return config_dir() / "family-windows.json"


def relay_log_file() -> Path:
    return log_dir() / "kirabridge-remote-relay.log"


def _replace_private(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)
    write_private(temporary, text)
    os.replace(temporary, path)


def describe() -> dict:
    """Read-only snapshot of the resolved paths."""
    return {
        "contract": CONTRACT,
        "family_root": str(family_root()),
        "layout_active": layout_active(),
        **{
            name: str(getattr(sys.modules[__name__], f"{name}_dir")())
            for name in ("program", "data", "config", "state", "backups", "work", "log")
        },
    }


def write_manifests(version: str) -> dict:
    """Write/refresh tool.json and family.json. Creates only <FAMILY>/KiraBridge.

    Keep existing migration state. Only initialize fresh profiles as active.
    """
    root = tool_root()
    root.mkdir(parents=True, exist_ok=True)
    tool_json = root / "tool.json"
    state = "active" if _uses_family_storage() else "prepared"
    try:
        old = json.loads(tool_json.read_text(encoding="utf-8"))
        if isinstance(old, dict) and old.get("layout_state") in {"prepared", "active"}:
            state = old["layout_state"]
    except (OSError, ValueError):
        pass
    tool = {
        "contract": CONTRACT,
        "key": TOOL_KEY,
        "dir": TOOL_DIR,
        "version": version,
        "layout_state": state,
        "subdirs": list(SUBDIRS),
    }
    _replace_private(tool_json, json.dumps(tool, indent=2) + "\n")
    registry = family_root() / "family.json"
    try:
        family = json.loads(registry.read_text(encoding="utf-8"))
        if not isinstance(family, dict):
            family = {}
    except (OSError, ValueError):
        family = {}
    tools = family.get("tools") if isinstance(family.get("tools"), dict) else {}
    tools[TOOL_KEY] = {"dir": TOOL_DIR, "manifest": f"{TOOL_DIR}/tool.json"}
    family.update({"contract": CONTRACT, "tools": tools})
    _replace_private(registry, json.dumps(family, indent=2) + "\n")
    return {"tool_json": str(tool_json), "family_json": str(registry), "layout_state": state}
