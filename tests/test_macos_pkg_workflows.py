"""Static contracts for manual GitHub builds. No network, release builds or installs."""

import re
from pathlib import Path

import pytest

GITHUB = Path(__file__).parents[1] / ".github"
WORKFLOWS = GITHUB / "workflows"
ACTION = (GITHUB / "actions/macos-pkg/action.yml").read_text(encoding="utf-8")
PACKAGE = "dist/KiraBridge-macOS-AppleSilicon.pkg"


def macos(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    return text.split("\n  linux-x64:\n", 1)[0]


@pytest.mark.parametrize(
    "name,approval",
    [
        ("macos-arm-pkg.yml", "KB_ARM_PACKAGE_SHA"),
        ("macos-package.yml", "KB_ARM_ACCEPTANCE_SHA"),
        ("release-candidate.yml", "KB_ARM_CANDIDATE_SHA"),
    ],
)
def test_manual_arm_upload_only(name, approval):
    workflow = macos(name)
    triggers = workflow.split("\non:\n")[1].split("\npermissions:")[0]
    assert re.findall(r"^  ([\w-]+):", triggers, re.M) == ["workflow_dispatch"]
    for gate in (
        "github.event_name == 'workflow_dispatch'",
        "github.repository == 'landjunge/KiraBridge'",
        "github.ref == 'refs/heads/main'",
        "github.run_attempt == '1'",
        f"vars.{approval} == github.sha",
        "APPROVED_SHA: ${{ vars." + approval + " }}",
        "ref: ${{ github.sha }}",
        "persist-credentials: false",
        "contents: read",
    ):
        assert gate in workflow
    assert re.findall("runs-on: (.+)", workflow) == ["macos-15"]
    assert workflow.count("actions/upload-artifact@") == 1
    assert workflow.count("uses: ./.github/actions/macos-pkg") == 1
    assert (
        workflow.index("check_build_source.sh Darwin arm64")
        < workflow.index("uses: ./.github/actions/macos-pkg")
        < workflow.index("actions/upload-artifact@")
    )
    upload = workflow.split("actions/upload-artifact@")[1]
    assert "name: KiraBridge-macos-arm64-${{ github.sha }}" in upload
    assert "if-no-files-found: error" in upload
    files = upload.split("path: |\n")[1].split("          if-no-files-found:")[0]
    assert files.split() == [PACKAGE, PACKAGE + ".sha256"]
    for bad in ("contents: write", "gh release upload", "intel", ".dmg", "matrix:"):
        assert bad not in (workflow + ACTION).lower()
    for ref in re.findall(r"uses: ([^\s]+)", workflow + ACTION):
        assert ref.startswith("./") or re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", ref)


def test_pins_and_builder_order():
    for repo, folder in (
        ("ThreadDesk", "threaddesk"),
        ("KirOS", "kiros"),
        ("TollGate", "tollgate"),
        ("KiraBridge-App-Atlas", "atlas"),
        ("KiraBridge-App-Adapters-Public", "adapters"),
    ):
        assert f'fetch_pin {repo} "$RUNNER_TEMP/{folder}"' in ACTION
        assert f'--{folder}-repo "$RUNNER_TEMP/{folder}"' in ACTION
        if folder in ("atlas", "adapters"):
            assert f"jq -er '.{folder}'" in ACTION
        else:
            assert f"steps.family.outputs.{folder}" in ACTION
    assert "^[0-9a-f]{40}$" in ACTION
    assert 'test "$RUNNER_ARCH" = ARM64' in ACTION
    assert "github.com/landjunge/$repo.git" in ACTION
    assert "--bridge-only" not in ACTION
    gates = [
        "./.github/actions/build-source",
        "uv sync --locked --dev",
        "rev-parse --verify 'FETCH_HEAD^{commit}'",
        "src/kirabridge/appcards/bundle.json",
        "python3.11 scripts/build_release.py",
        "shasum -a 256 -c SHA256SUMS",
        "build_runtime dist/candidate",
        "build_runtime dist/rebuild",
        "diff dist/candidate/SHA256SUMS dist/rebuild/SHA256SUMS",
        "python3.11 scripts/build_installer_pkg.py",
        "--archive dist/candidate/KiraBridge-macos.tar.gz",
        "--out " + PACKAGE,
        "shasum -a 256 -c " + Path(PACKAGE).name + ".sha256",
    ]
    positions = [ACTION.index(gate) for gate in gates]
    assert positions == sorted(positions)


def test_preserve_smokes_and_remove_automatic_installer():
    candidate = macos("release-candidate.yml")
    assert "inputs.target == 'arm64'" in candidate
    assert candidate.index("scripts/release_smoke.py") < candidate.index("actions/upload-artifact@")
    acceptance = macos("macos-package.yml")
    for gate in (
        "reproduce: 'true'",
        "gh release download v0.8.0rc84",
        "shasum -a 256 -c -",
        "scripts/accept_macos_release.py",
        "--previous-commit",
        "scripts/run_e2e_perspectives.py",
    ):
        assert acceptance.index(gate) < acceptance.index("actions/upload-artifact@")
    assert not (WORKFLOWS / "native-macos-dmg.yml").exists()
    assert not (WORKFLOWS / "macos-build-main.yml").exists()
    assert "workflow_run" not in macos("readme-downloads.yml")
