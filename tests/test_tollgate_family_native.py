"""Exercise the native TollGate route and, with an approved bundle, its isolated host."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from kirabridge import family_windows as family
from kirabridge.bridge_core.config import load_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("TollGate Family host requires macOS Swift and WebKit")
    stage = tmp_path_factory.mktemp("tollgate-host")
    desktop = ROOT / "integrations/desktop"
    runtime = stage / "KiraBridgeRuntime.swift"
    marker = 'if CommandLine.arguments == [CommandLine.arguments[0], "--system-operation"]'
    runtime.write_text((desktop / "main.swift").read_text().split(marker, 1)[0])
    binary = stage / "fixture"
    pty = desktop / "pty"
    pty_object = stage / "FamilyOwnedPTY.o"
    subprocess.run(
        [
            "xcrun",
            "clang",
            "-arch",
            platform.machine(),
            "-mmacosx-version-min=12.0",
            "-c",
            str(pty / "FamilyOwnedPTY.c"),
            "-o",
            str(pty_object),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    result = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-whole-module-optimization",
            "-swift-version",
            "5",
            "-D",
            "FAMILY_WINDOW_BROKER",
            "-parse-as-library",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            "-import-objc-header",
            str(pty / "FamilyOwnedPTY.h"),
            str(runtime),
            str(pty_object),
            *(str(path) for path in sorted(desktop.glob("*.swift")) if path.name != "main.swift"),
            str(ROOT / "tests/fixtures/tollgate_family/Host.swift"),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return binary


def invoke(host, mode, home, frame=None):
    return subprocess.run(
        [str(host), mode, str(home)],
        input=None if frame is None else json.dumps(frame) + "\n",
        capture_output=True,
        text=True,
        timeout=90,
        start_new_session=True,
        env={
            "HOME": str(home),
            "CFFIXED_USER_HOME": str(home),
            "PATH": "/usr/bin:/bin",
        },
    )


@pytest.mark.parametrize(
    "field,value,allowed",
    [
        ("origin", "http://127.0.0.1:32123", True),
        ("origin", "http://localhost:32123", False),
        ("origin", "http://127.0.0.1:32123/", False),
        ("origin", "http://user@127.0.0.1:32123", False),
        ("helper_pid", 223, False),
        ("challenge", "different", False),
        ("backend_pid", True, False),
        ("backend_pid", 222, False),
    ],
)
def test_receipt_binds_exact_origin_and_process(host, tmp_path, field, value, allowed):
    receipt = {
        "schema": "tollgate.family-backend.v1",
        "challenge": "fixture",
        "helper_pid": 222,
        "status": "ready",
        "origin": "http://127.0.0.1:32123",
        "backend_pid": 224,
        "backend_nonce": "9D3F0F67-1C8E-4DDF-BAE7-531DDE22EB7A",
    }
    receipt[field] = value
    assert (invoke(host, "receipt", tmp_path, receipt).returncode == 0) is allowed


def test_missing_registry_cannot_start(host, tmp_path):
    outcome = invoke(host, "verify", tmp_path)
    assert outcome.returncode == 1 and outcome.stderr.strip() == "family_file_unavailable"


def test_synthetic_views_keep_form_values_and_header(host, tmp_path):
    result = invoke(host, "retained", tmp_path)
    assert result.returncode == 0 and result.stdout.strip() == "two_retained_synthetic_views", (
        result.stderr
    )


def test_startup_messages_distinguish_owner_and_configuration_failures(host, tmp_path):
    result = invoke(host, "startup-messages", tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "TollGate is already running. Use that instance.",
        "Could not check for a running TollGate instance. Try again.",
        "Could not check for a running TollGate instance. Try again.",
        "TollGate is not configured for this view.",
        "Switch outcome unknown.",
        "TollGate läuft bereits. Nutze diese Instanz.",
        "TollGate-Instanz ungeklärt. Erneut versuchen.",
        "TollGate-Instanz ungeklärt. Erneut versuchen.",
        "TollGate ist für diese Ansicht nicht freigegeben.",
        "Ausgang des Wechsels unklar.",
    ]


def test_legacy_owner_outside_registry_is_detected(host, tmp_path):
    # Running a renamed local sleep fixture creates an old-style kernel process
    # identity without registering, launching, or stopping a product.
    executable = tmp_path / "TollGateLegacy"
    shutil.copyfile("/bin/sleep", executable)
    executable.chmod(0o700)
    process = subprocess.Popen([str(executable), "30"])
    try:
        result = invoke(host, "owner-check", tmp_path)
        assert result.returncode == 1 and result.stderr.strip() == "family_tollgate_in_use"
        assert process.poll() is None
    finally:
        process.terminate()
        process.wait(timeout=5)


@pytest.fixture
def canonical_home():
    # Foundation shortens existing /private/var and /private/tmp paths.
    # Use an unaliased scratch root outside the pilot's real-account home.
    with tempfile.TemporaryDirectory(prefix="tollgate-family-", dir="/Users/Shared") as scratch:
        yield Path(scratch)


def write_registry(home, bundle):
    policy = home / "policy.toml"
    applications = home / "apps"
    applications.mkdir()
    policy.write_text(
        "data_dir = " + json.dumps(str(home / "never-created")) + "\n"
        '[principals.local]\npermission_level="full"\n'
        "roots=" + json.dumps([str(bundle.parent)]) + "\n"
        'capabilities=["windows.focus","accessibility.set","apps.launch"]\n'
    )
    policy.chmod(0o600)
    registry = {
        "schema": family.SCHEMA,
        "enabled": True,
        "policy": family.policy_snapshot(load_config(str(policy)), "local"),
        "apps": {
            product: {
                "path": str(bundle if product == "tollgate" else applications / f"{product}.app"),
                "bundle_id": bundle_id,
            }
            for product, (_, bundle_id) in family.PRODUCTS.items()
        },
    }
    registry_file = home / ".config/kirabridge/family-windows.json"
    registry_file.parent.mkdir(parents=True, mode=0o700)
    registry_file.write_text(json.dumps(registry))
    registry_file.chmod(0o600)
    return registry_file


def test_native_registry_accepts_canonical_paths_and_rejects_a_symlink(host, canonical_home):
    bundle = canonical_home / "TollGate.app"
    bundle.mkdir()
    registry = write_registry(canonical_home, bundle)
    accepted = invoke(host, "registry-only", canonical_home)
    assert accepted.returncode == 0 and accepted.stdout.strip() == "registry_accepted"

    destination = registry.with_name("family-original.json")
    registry.rename(destination)
    registry.symlink_to(destination.name)
    refused = invoke(host, "registry-only", canonical_home)
    assert refused.returncode == 1 and refused.stderr.strip() == "family_path_alias"


@pytest.mark.skipif(
    not os.environ.get("TOLLGATE_FAMILY_TEST_BUNDLE"),
    reason="Needs a verified Intel TollGate bundle",
)
def test_approved_bundle_reuses_both_views_and_releases_data(host, canonical_home):
    home = canonical_home
    original = Path(os.environ["TOLLGATE_FAMILY_TEST_BUNDLE"]).resolve(strict=True)
    bundle = home / "TollGate.app"
    shutil.copytree(original, bundle, symlinks=True)
    approved_sha = os.environ["TOLLGATE_FAMILY_TEST_BINARY_SHA256"]
    executable = bundle / "Contents/MacOS/TollGateHost"
    assert hashlib.sha256(executable.read_bytes()).hexdigest() == approved_sha
    registry_file = write_registry(home, bundle)
    pin = registry_file.with_name("family-tollgate.json")
    assert invoke(host, "requested", home).stdout.strip() == "false"
    data = home / ".tollgate"
    data.mkdir(mode=0o700)
    (data / "User").mkdir(mode=0o700)
    cli = home / ".local/bin/kirabridge"
    cli.parent.mkdir(parents=True, mode=0o700)
    cli.write_text(
        f"#!{sys.executable}\n"
        f"import sys\nsys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from kirabridge.cli import main\nmain()\n"
    )
    cli.chmod(0o700)
    missing = invoke(host, "verify", home)
    assert missing.returncode == 1 and missing.stderr.strip() == "family_file_unavailable"
    pin.write_text(
        json.dumps({"schema": "kirabridge.tollgate-embedding.pilot.v1", "binary_sha256": "0" * 64})
    )
    pin.chmod(0o600)
    assert invoke(host, "requested", home).stdout.strip() == "true"
    wrong = invoke(host, "verify", home)
    assert wrong.returncode == 1 and wrong.stderr.strip() == "family_tollgate_pin_changed"
    assert not list((data / "User").iterdir())
    pin.write_text(
        json.dumps(
            {"schema": "kirabridge.tollgate-embedding.pilot.v1", "binary_sha256": approved_sha}
        )
    )
    correct = invoke(host, "verify", home)
    assert correct.returncode == 0 and correct.stdout.strip() == "sealed", correct.stderr
    failure = invoke(host, "dashboard-failure", home)
    assert (
        failure.returncode == 0 and failure.stdout.strip() == "dashboard_failure_closed_lifetime"
    ), failure.stderr
    result = invoke(host, "views", home)
    if result.returncode == 1 and result.stderr.strip() == "family_tollgate_in_use":
        assert not list((data / "User").iterdir())
        pytest.skip("Current foreign TollGate owner refused; positive signed-bundle start held")
    assert result.returncode == 0, result.stderr
    assert (
        result.stdout.strip() == "two_retained_views same_helper separate_store in_use eof_cleanup"
    )
    assert not (home / "never-created").exists()
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
