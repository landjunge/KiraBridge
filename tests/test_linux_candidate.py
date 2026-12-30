"""Linux hosted dispatch, encrypted transfer and isolated source checks."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


def test_separate_platform_contract():
    text = (ROOT / ".github/workflows/release-candidate.yml").read_text()
    arm, linux = text.split("\n  linux-x64:\n")
    assert "inputs.target == 'arm64'" in arm
    assert "KB_ARM_CANDIDATE_SHA" in arm and "KB_LINUX_CANDIDATE_SHA" not in arm
    assert "ci_linux_release_smoke.sh" not in arm and "macos-15" not in linux
    for gate in [
        "github.event_name == 'workflow_dispatch'",
        "github.run_attempt == '1'",
        "github.ref == 'refs/heads/main'",
        "inputs.target == 'linux-x64'",
        "vars.KB_LINUX_CANDIDATE_SHA == github.sha",
        "github.repository == 'landjunge/KiraBridge'",
        "runs-on: ubuntu-24.04",
        "persist-credentials: false",
        "APPROVED_SHA: ${{ vars.KB_LINUX_CANDIDATE_SHA }}",
    ]:
        assert gate in linux
    assert "matrix." not in linux and "KB_ARM" not in linux
    gates = [
        "scripts/check_build_source.sh Linux x86_64",
        "./.github/actions/build-source",
        "uv sync --locked --dev",
        "--target linux-server",
        "sh scripts/ci_linux_release_smoke.sh dist/candidate",
        "sh scripts/ci_linux_release_smoke.sh dist/candidate debian",
        "openssl cms -encrypt -binary -aes-256-gcm",
        "actions/upload-artifact@",
    ]
    indices = [linux.index(gate) for gate in gates]
    assert indices == sorted(indices)
    smoke = linux.split("      - name: Smoke Linux")[1].split("      - name: Collect")[0]
    assert "continue-on-error" not in smoke and "if:" not in smoke
    assert "self-hosted" not in linux and "path: dist/candidate" not in linux
    assert linux.count("actions/upload-artifact@") == 1
    assert "path: ${{ runner.temp }}/candidate.cms" in linux
    assert "retention-days: 1" in linux


def test_container_isolation():
    script = (ROOT / "scripts/ci_linux_release_smoke.sh").read_text()
    for flag in (
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "assert os.getuid() != 0",
        "ubuntu:24.04@sha256:",
        "debian:13-slim@sha256:",
        "suffix=-debian13",
        "Unsupported smoke userspace",
    ):
        assert flag in script
    assert "docker.sock" not in script and "--privileged" not in script


@pytest.mark.skipif(os.name != "posix", reason="POSIX source gate")
def test_source_gate(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "--allow-empty",
        "-qm",
        "fixture",
    )
    sha = git("rev-parse", "HEAD")

    def check(approval=sha, head=sha, ref="refs/heads/main", arch=None):
        env = dict(
            os.environ,
            GITHUB_EVENT_NAME="workflow_dispatch",
            GITHUB_REF=ref,
            APPROVED_SHA=approval,
            GITHUB_SHA=head,
        )
        return subprocess.run(
            [
                "bash",
                ROOT / "scripts/check_build_source.sh",
                os.uname().sysname,
                arch or os.uname().machine,
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
        ).returncode

    assert not check()
    assert check(approval="") and check(approval=SHA) and check(head=SHA, approval=SHA)
    assert check(ref="refs/heads/other") and check(arch="wrong")
    (tmp_path / "dirty").touch()
    assert check()
