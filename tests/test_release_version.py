"""Version sources agree and are raised together."""

import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "release_version", ROOT / "scripts/release_version.py"
)
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)


def tree(tmp_path):
    for name in tool.PLACES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def test_repository_states_one_version():
    assert tool.check()["version"]


def test_bump_raises_every_source_by_one(tmp_path):
    root = tree(tmp_path)
    old = tool.check(root)["version"]
    new = tool.bump(root)
    assert int(new.split("rc")[1]) == int(old.split("rc")[1]) + 1
    assert tool.check(root)["version"] == new


def test_a_source_left_behind_is_reported(tmp_path):
    root = tree(tmp_path)
    path = root / "pyproject.toml"
    path.write_text(path.read_text().replace(tool.check(root)["version"], "0.0.1rc1"))
    with pytest.raises(SystemExit, match="Version sources differ"):
        tool.check(root)


def test_checked_family_pins_are_exported_for_workflows(tmp_path):
    output = tmp_path / "github-output"
    tool.main(["check", "--github-output", str(output)])
    expected = tool.check()
    assert dict(line.split("=", 1) for line in output.read_text().splitlines()) == {
        name.lower(): expected[name] for name in ("THREADDESK", "KIROS", "TOLLGATE")
    }
