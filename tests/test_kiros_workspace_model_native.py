"""Run the production workspace serializer in a detached test profile."""

import json
import platform
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


def checked(args, timeout=10):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    assert result.returncode == 0, result.stderr + result.stdout
    return result.stdout.strip()


@pytest.fixture(scope="module")
def model_binary(tmp_path_factory):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("Native workspace fixture requires macOS Swift")
    root = Path(__file__).resolve().parents[1]
    binary = tmp_path_factory.mktemp("kiros-model") / "fixture"
    checked(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            str(root / "integrations/desktop/KirOSWorkspaceModel.swift"),
            str(root / "tests/fixtures/kiros_workspace/Model.swift"),
            "-o",
            str(binary),
        ],
        timeout=60,
    )
    return binary


def test_teams_layout_and_selection_survive_reload(model_binary, tmp_path):
    saved = tmp_path / "isolated-config" / "kiros-workspace.json"
    checked([model_binary, "roundtrip", saved])
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    lock = saved.with_name(f".{saved.name}.lock")
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    assert set(saved.parent.iterdir()) == {saved, lock}
    data = json.loads(saved.read_text())
    assert data["version"] == 1
    team = data["workspace"]["teams"][0]
    assert team["name"] == "Entwicklung"
    assert team["layout"]["mode"] == "free"
    assert set(team["layout"]["panes"][0]) == {
        "id",
        "memberID",
        "frame",
        "horizontalWeight",
        "verticalWeight",
    }


def test_invalid_edits_preserve_current_workspace(model_binary, tmp_path):
    checked([model_binary, "reject-invalid", tmp_path / "workspace.json"])


@pytest.mark.parametrize("data", [b"{", b'{"version":2,"workspace":{"teams":[]}}'])
def test_bad_or_newer_file_is_preserved(model_binary, tmp_path, data):
    saved = tmp_path / "workspace.json"
    saved.write_bytes(data)
    saved.chmod(0o600)
    checked([model_binary, "preserve-file", saved])
    assert saved.read_bytes() == data


def test_workspace_refuses_link_without_modifying_target(model_binary, tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_bytes(b'{"version":1,"workspace":{"teams":[]}}')
    before = target.read_bytes()
    saved = tmp_path / "workspace.json"
    saved.symlink_to(target)
    checked([model_binary, "preserve-file", saved])
    assert saved.is_symlink() and target.read_bytes() == before


def test_stale_writer_preserves_the_newer_snapshot(model_binary, tmp_path):
    checked([model_binary, "stale-writers", tmp_path / "workspace.json"])


def test_independent_processes_cannot_commit_against_the_same_snapshot(model_binary, tmp_path):
    saved = tmp_path / "workspace.json"
    with ThreadPoolExecutor(max_workers=2) as pool:
        writers = [
            pool.submit(checked, [model_binary, "competing-writer", saved, author])
            for author in ("first", "second")
        ]
        outcome = sorted(writer.result() for writer in writers)
    assert outcome in (["saved first", "stale second"], ["saved second", "stale first"])
    assert [team["name"] for team in json.loads(saved.read_text())["workspace"]["teams"]] == [
        outcome[0].split()[1]
    ]


def test_five_access_assignments_are_atomic_and_compatible(model_binary, tmp_path):
    saved = tmp_path / "workspace.json"
    checked([model_binary, "access-assignments", saved])
    members = json.loads(saved.read_text())["workspace"]["teams"][0]["members"]
    assert [member["accessReference"] for member in members] == [
        {"providerID": "openrouter", "accessID": access} for access in ["a", "a", "b", "b", "a"]
    ]


def test_python_workspace_edit_preserves_native_access_assignments(model_binary, tmp_path):
    host = pytest.importorskip("kiros.host")
    saved = tmp_path / "workspace.json"
    checked([model_binary, "access-assignments", saved])
    with host.edit(saved) as workspace:
        workspace["teams"][0]["name"] = "Read and saved via KirOS"
    checked([model_binary, "verify-access-assignments", saved])


def test_server_worker_and_job_status_keep_host_and_task_binding(model_binary, tmp_path):
    saved = tmp_path / "workspace.json"
    checked([model_binary, "server-jobs", saved])
    team = json.loads(saved.read_text())["workspace"]["teams"][0]
    local, remote = team["members"]
    assert "executionHost" not in local
    assert remote["executionHost"] == "server"
    assert "family-" not in saved.read_text()
