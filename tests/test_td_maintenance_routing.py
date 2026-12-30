"""Install only in an empty disposable home and verify the standalone package."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def test_standalone_participant(tmp_path):
    root = Path(__file__).resolve().parents[1]
    command = tmp_path / "KiraBridge/.venv/bin/python"
    command.parent.mkdir(parents=True)
    command.touch()
    (tmp_path / ".local/share/kirabridge/install/shared/threaddesk-22fda1d/src").mkdir(parents=True)
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    result = subprocess.check_output(
        [sys.executable, "-B", str(root / "scripts/install_cli_routing.py")],
        cwd=tmp_path,
        env=env,
        text=True,
    )
    receipt = json.loads(result)
    name = "src/kirabridge/threaddesk_maintenance.py"
    release = Path(receipt["release"])
    assert receipt["sha256"][name] == hashlib.sha256((release / name).read_bytes()).hexdigest()
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "from kirabridge.threaddesk_maintenance import participant\n"
            "with participant(): pass",
        ],
        cwd=tmp_path,
        env={**env, "PYTHONPATH": str(release / "src")},
        check=True,
    )
