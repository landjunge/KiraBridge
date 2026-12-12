"""Private service candidates must preserve the original main channel and credentials."""

import json
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("manager", ["systemd", "launchd", "duplicate"])
def test_candidate(tmp_path, manager):
    adapter = tmp_path / "repo" / "integrations/chat-events"
    python = adapter / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    script = adapter / "prepare.py"
    shutil.copyfile(
        Path(__file__).resolve().parents[1] / "integrations/chat-events/prepare.py", script
    )
    profile = tmp_path / "profile.json"
    main = {"channel": "main", "command": "kirabridge connect"}
    other = {"channel": "other", "command": "preserve"}
    commands = [main, main] if manager == "duplicate" else [other, main]
    original = json.dumps({"mcp": {"commands": commands}})
    profile.write_text(original)
    out = tmp_path / "private $USER %n"
    child = subprocess.run(
        [
            sys.executable,
            str(script),
            "--config",
            str(tmp_path / "config.toml"),
            "--output",
            str(out),
            "--tunnel-profile",
            str(profile),
            "--service-manager",
            "launchd" if manager == "launchd" else "systemd",
        ],
        capture_output=True,
    )
    assert profile.read_text() == original
    if manager == "duplicate":
        assert child.returncode != 0 and not out.exists()
        return
    assert child.returncode == 0
    report = json.loads((out / "preparation.json").read_text())
    assert report["activated"] is False and report["original_profile_unchanged"]
    assert out.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in out.iterdir())
    first, second = json.loads(Path(report["candidate_profile"]).read_text())["mcp"]["commands"]
    assert first == other and second["channel"] == "main"
    command = shlex.split(second["command"])
    assert command[:2] == [str(python), str(adapter / "serve.py")]
    assert command[-1] == "--external-sender"
    service = Path(report["candidate_service"])
    if manager == "systemd":
        unit = service.read_text()
        assert "[Install]" not in unit and "Restart=no" in unit and "UMask=0077" in unit
        assert "$USER %%n" in unit
        sender = shlex.split(unit.split("ExecStart=:", 1)[1].splitlines()[0].replace("%%", "%"))
    else:
        sender = plistlib.loads(service.read_bytes())["ProgramArguments"]
    assert sender == command[:-1] + ["--sender-only"]
