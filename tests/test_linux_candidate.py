"""Offline dispatch, integrity and source gates. No network or runner required."""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest
from test_release_package_contract import script

candidate = script("plan_linux_candidate")
ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


def binding():
    run = dict(
        id=45,
        actor={"login": "fixture"},
        triggering_actor={"login": "fixture"},
        workflow_id=388408753,
        path=candidate.WORKFLOW,
        event="workflow_dispatch",
        head_branch="main",
        head_sha=SHA,
        run_attempt=1,
        status="in_progress",
        conclusion=None,
        repository={"full_name": candidate.REPO},
        head_repository={"full_name": candidate.REPO},
    )
    job = dict(
        id=77,
        run_id=45,
        run_attempt=1,
        head_sha=SHA,
        name="Linux x64 package and smoke",
        labels=["kirabridge-linux-smoke-45-1"],
        status="queued",
        conclusion=None,
        runner_id=None,
        runner_name=None,
    )
    return run, dict(
        total_count=2,
        jobs=[job, dict(job, id=78, status="completed", conclusion="skipped", name="package")],
    )


def test_one_job():
    run, page = binding()
    result = candidate.plan(SHA, SHA, "fixture", 45, run, page)
    assert result["job"] == 77 and result["name"] == "kb-linux-45-1"
    assert result["label"] == "kirabridge-linux-smoke-45-1"
    assert result["flags"] == ["--ephemeral", "--no-default-labels", "--disableupdate"]


@pytest.mark.parametrize(
    "changes",
    [
        {"head_sha": "b" * 40},
        {"head_branch": "other"},
        {"actor": {"login": "other"}},
        {"triggering_actor": {"login": "other"}},
        {"event": "pull_request"},
        {"repository": {"full_name": "another/repo"}},
        {"head_repository": {"full_name": "another/repo"}},
        {"run_attempt": 2},
        {"id": 99},
        {"workflow_id": 123},
        {"path": "other.yml"},
        {"status": "completed"},
    ],
)
def test_wrong_run(changes):
    run, page = binding()
    with pytest.raises(ValueError):
        candidate.plan(SHA, SHA, "fixture", 45, run | changes, page)


@pytest.mark.parametrize(
    "changes",
    [
        {"labels": ["kirabridge"]},
        {"labels": ["kirabridge-linux-smoke"]},
        {"labels": ["kirabridge-linux-smoke-45-1", "self-hosted"]},
        {"run_id": 42},
        {"run_attempt": 2},
        {"name": "ARM"},
        {"runner_id": 12},
        {"status": "in_progress"},
        {"head_sha": "0" * 40},
    ],
)
def test_wrong_job(changes):
    run, page = binding()
    page["jobs"][0].update(changes)
    with pytest.raises(ValueError):
        candidate.plan(SHA, SHA, "fixture", 45, run, page)


def test_ambiguous_or_drift():
    run, page = binding()
    for approved, main in [("0" * 40, "0" * 40), (SHA, "b" * 40), ("", SHA)]:
        with pytest.raises(ValueError):
            candidate.plan(approved, main, "fixture", 45, run, page)
    page["jobs"].append(dict(page["jobs"][0], id=99))
    for count in (2, 3):
        with pytest.raises(ValueError):
            candidate.plan(SHA, SHA, "fixture", 45, run, page | {"total_count": count})


def test_archive(tmp_path, monkeypatch):
    path = tmp_path / candidate.RUNNER
    path.write_bytes(b"fixture")
    monkeypatch.setattr(candidate, "DIGEST", hashlib.sha256(b"fixture").hexdigest())
    candidate.verify_archive(path)
    path.write_bytes(b"other")
    with pytest.raises(ValueError):
        candidate.verify_archive(path)


def test_separate_platform_contract():
    text = (ROOT / candidate.WORKFLOW).read_text()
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
        "runs-on: kirabridge-linux-smoke-${{ github.run_id }}-${{ github.run_attempt }}",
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
        "actions/upload-artifact@",
    ]
    indices = [linux.index(gate) for gate in gates]
    assert indices == sorted(indices)
    smoke = linux.split("      - name: Smoke Linux")[1].split("      - name:")[0]
    assert "continue-on-error" not in smoke and "if:" not in smoke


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
