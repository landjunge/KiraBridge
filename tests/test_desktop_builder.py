"""Companion builds preserve installed apps and identify the compiled source."""

import hashlib
import importlib.util
import json
import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest


def test_native_navigation_opens_existing_console_destinations():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required to evaluate the desktop console navigation script")
    root = Path(__file__).resolve().parents[1]
    source = (root / "src/kirabridge/console_assets/center.js").read_text()
    html = (root / "src/kirabridge/console_assets/center.html").read_text()
    script = source.split("if(nativeConsole)window.kbShowWorkspace=", 1)[1].split(
        "\nasync function act", 1
    )[0]
    views = {
        "overview": "cli-cards",
        "agents": "",
        "terminals": "",
        "keyboard": "",
        "doctor": "",
        "permissions": "",
        "settings": "",
    }
    for view, section in views.items():
        attribute = "go" if view == "settings" else "view"
        assert f'data-{attribute}="{view}"' in html and f'id="{view}"' in html
        if section:
            assert f'id="{section}"' in html

    fixture = """
    const assert = require('node:assert/strict');
    for (const [view, section] of Object.entries(views)) {
        const actions = [];
        const heading = {setAttribute() {}, focus() {actions.push('focus');}};
        const anchor = {...heading, scrollIntoView() {actions.push('scroll');}};
        const properties = {
            ...heading,
            scrollIntoView() {actions.push('scroll-properties');},
            focus() {actions.push('focus-properties');},
        };
        const page = {hidden: true, querySelector: () => heading};
        const get = id => {
            if (id === view) return page;
            if (section && id === section) return anchor;
            if (id === 'inline-agent-details') return {hidden: false};
            if (id === 'inline-agent-heading') return properties;
            return null;
        };
        const show = (name, fromHost) => {
            if (name !== view || !fromHost) return false;
            page.hidden = false; actions.push('navigate'); return true;
        };
        const hook = new Function('$', 'showView', 'propertiesOpen', 'return ' + script);
        const navigate = hook(get, show, false);
        assert.equal(navigate('restart', '', true), false);
        assert.equal(navigate(view, 'arbitrary', true), false);
        assert.deepEqual(actions, []);
        assert.equal(navigate(view, section, true), true);
        assert.deepEqual(actions, section ? ['navigate','scroll','focus'] : ['navigate','focus']);
        if (view === 'overview') {
            actions.length = 0;
            assert.equal(hook(get, show, true)(view, section, true), true);
            assert.deepEqual(actions, ['navigate', 'scroll-properties', 'focus-properties']);
        }
    }
    """
    prelude = f"const script = {json.dumps(script)}, views = {json.dumps(views)};\n"
    subprocess.run([node, "-e", prelude + fixture], check=True, timeout=10)


@pytest.fixture
def builder(monkeypatch):
    source = Path(__file__).resolve().parents[1] / "scripts/build_desktop_app.py"
    spec = importlib.util.spec_from_file_location("kirabridge_desktop_builder_tests", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.sys, "platform", "darwin")
    return module


@pytest.mark.parametrize("symlink", [False, True])
def test_existing_app_never_reaches_build_tools(tmp_path, builder, monkeypatch, symlink):
    old = tmp_path / "old.app"
    old.mkdir()
    (old / "user-file").write_bytes(b"previous signed application")
    destination = tmp_path / "candidate.app" if symlink else old
    if symlink:
        destination.symlink_to(old, target_is_directory=True)

    def unexpected(*args, **kwargs):
        pytest.fail("Existing destination must be rejected before invoking build tools")

    monkeypatch.setattr(builder.subprocess, "check_output", unexpected)
    monkeypatch.setattr(builder.subprocess, "run", unexpected)
    with pytest.raises(RuntimeError, match="existing installations are preserved"):
        builder.build(destination)
    assert (old / "user-file").read_bytes() == b"previous signed application"


def test_dirty_checkout_rejected_before_creating_app(tmp_path, builder, monkeypatch):
    monkeypatch.setattr(builder.subprocess, "check_output", lambda *a, **kw: " M source.py\n")
    destination = tmp_path / "candidate.app"
    with pytest.raises(RuntimeError, match="Commit all source changes"):
        builder.build(destination)
    assert not destination.exists()


def test_companion_metadata_binds_release_and_source(tmp_path, builder, monkeypatch):
    root = tmp_path / "repository"
    (root / "scripts").mkdir(parents=True)
    (root / "integrations/desktop").mkdir(parents=True)
    sources = [
        root / "integrations/desktop" / name
        for name in (
            "main.swift",
            "FamilyShell.swift",
            "FamilyTerminal.swift",
            "FamilyInstalledKirOS.swift",
            "KirOSWorkspaceModel.swift",
            "KirOSWorkspace.swift",
            "FamilyComponents.swift",
            "FamilyWindowMagnet.swift",
            "FamilyData.swift",
            "ThreadDeskFamilyView.swift",
            "FamilySidebar.swift",
            "FamilyShowbox.swift",
            "FamilyCenter.swift",
            "FamilyInspector.swift",
            "FamilySwitchLogic.swift",
            "SystemBridge.swift",
            "SystemControl.swift",
            "SystemServices.swift",
            "SystemKeyboard.swift",
            "SystemShortcuts.swift",
            "SystemSpecialKeys.swift",
            "SystemMouse.swift",
            "FamilyWindowBroker.swift",
            "FamilyWindowNative.swift",
            "TollGateFamily.swift",
        )
    ]
    for source in sources:
        source.write_text("// isolated fixture: " + source.name + "\n")
    pty = root / "integrations/desktop/pty"
    (pty / "web").mkdir(parents=True)
    (pty / "web/index.html").write_text("<html>terminal fixture</html>")
    pty_sources = [
        pty / name for name in ("FamilyOwnedPTY.c", "FamilyOwnedPTY.h", "FamilyPTYChild.c")
    ]
    for source in pty_sources:
        source.write_text("// isolated fixture: " + source.name + "\n")
    icon_source = Path(__file__).resolve().parents[1] / "assets/dock/KiraBridge-dock.icns"
    icon_bytes = icon_source.read_bytes()
    assert hashlib.sha256(icon_bytes).hexdigest() == (
        "7b81891dca24c85ca2d27265e54e75d05f1495ae185662981eb2b97ad39dcaa0"
    )
    icon_fixture = root / "assets/dock/KiraBridge-dock.icns"
    icon_fixture.parent.mkdir(parents=True)
    icon_fixture.write_bytes(icon_bytes)
    # The reused family header resolves its product icons from the bundle, driven by the
    # pinned shared manifest; both must be bundled byte-identically.
    asset_source = Path(__file__).resolve().parents[1] / "src/kirabridge/console_assets"
    asset_bytes = {
        name: (asset_source / name).read_bytes() for name in builder.PRODUCT_HEADER_ASSETS
    }
    assert hashlib.sha256(
        b"".join(
            name.encode() + b"\0" + asset_bytes[name] for name in builder.PRODUCT_HEADER_ASSETS
        )
    ).hexdigest() == ("4747099b99bc396c2c21f214e6eaea22e9e7b76d94006e4f93dadd72d0414acd")
    asset_fixture = root / "src/kirabridge/console_assets"
    asset_fixture.mkdir(parents=True)
    for name, blob in asset_bytes.items():
        (asset_fixture / name).write_bytes(blob)
    (root / "pyproject.toml").write_text('[project]\nversion = "0.8.0rc18"\n')
    monkeypatch.setattr(builder, "__file__", str(root / "scripts/build_desktop_app.py"))
    commit = "1" * 40
    monkeypatch.setattr(
        builder.subprocess,
        "check_output",
        lambda args, **kw: "" if "status" in args else commit + "\n",
    )
    calls = []

    def compile_or_sign(argv, **kwargs):
        calls.append(argv)
        if "swiftc" in argv or "clang" in argv:
            Path(argv[-1]).write_bytes(b"compiled-fixture")
        elif argv[0] == "/usr/bin/sips":
            Path(argv[-1]).write_bytes(b"raster-fixture")
        elif argv[0] == "/usr/bin/codesign" and "--sign" in argv:
            target = Path(argv[-1])
            if target.suffix == ".app":
                signature = target / "Contents/_CodeSignature/CodeResources"
                signature.parent.mkdir(parents=True, exist_ok=True)
                signature.write_bytes(b"synthetic signature fixture")

    monkeypatch.setattr(builder.subprocess, "run", compile_or_sign)
    destination = tmp_path / "candidate.app"
    assert builder.build(destination) == str(destination)
    info = plistlib.loads((destination / "Contents/Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == "0.8.0"
    assert info["KiraBridgeVersion"] == "0.8.0rc18"
    assert info["KiraBridgeSourceCommit"] == commit
    assert info["CFBundleIconFile"] == "KiraBridge"
    assert (destination / "Contents/Resources/KiraBridge.icns").read_bytes() == icon_bytes
    assert (destination / "Contents/Resources/FamilyTerminal/index.html").read_bytes() == (
        pty / "web/index.html"
    ).read_bytes()
    for name, blob in asset_bytes.items():
        assert (destination / "Contents/Resources/ProductHeader" / name).read_bytes() == blob
    assert (
        info["KiraBridgeCompanionSourceSHA256"]
        == hashlib.sha256(
            b"".join(
                source.name.encode() + b"\0" + source.read_bytes()
                for source in [*sources, *pty_sources]
            )
        ).hexdigest()
    )
    assert info["KiraBridgeSystemProtocol"] == 1
    assert info["KiraBridgeKeyboardProtocol"] == 1
    assert info["KiraBridgeMouseProtocol"] == 1
    assert info["KiraBridgeFamilyWindowProtocol"] == 1
    child = destination / "Contents/MacOS/FamilyPTYChild"
    assert child.stat().st_mode & 0o777 == 0o755
    assert calls[0][-3:] == [str(pty / "FamilyPTYChild.c"), "-o", str(child)]
    assert calls[1][-4:-1] == ["-c", str(pty / "FamilyOwnedPTY.c"), "-o"]
    pty_object = calls[1][-1]
    assert calls[2][-(len(sources) + 3) :] == [
        *map(str, sources),
        pty_object,
        "-o",
        str(destination / "Contents/MacOS/KiraBridge"),
    ]
    kiros_png = destination / "Contents/Resources/ProductHeader/KirOS.png"
    assert kiros_png.read_bytes() == b"raster-fixture"
    assert calls[3] == [
        "/usr/bin/sips",
        "-s",
        "format",
        "png",
        "-z",
        "256",
        "256",
        str(root / "assets/readme/normalized/KirOS-small.svg"),
        "--out",
        str(kiros_png),
    ]
    assert calls[4] == ["/usr/bin/codesign", "--force", "--sign", "-", str(child)]
    assert calls[5] == ["/usr/bin/codesign", "--force", "--sign", "-", str(destination)]
    assert calls[6] == ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(destination)]

    kiros = tmp_path / "KirOS.app"
    previous_umask = os.umask(0o077)
    try:
        builder.build_kiros_bundle(kiros, destination)
    finally:
        os.umask(previous_umask)
    kiros_info = plistlib.loads((kiros / "Contents/Info.plist").read_bytes())
    assert kiros_info["CFBundleIdentifier"] == "de.netzwerkpunkt.kiros"
    assert kiros_info["CFBundleExecutable"] == "KirOS"
    assert kiros_info["CFBundleIconFile"] == "KirOS"
    assert kiros_info["KiraBridgeSourceCommit"] == commit
    assert "KiraBridgeSystemProtocol" not in kiros_info
    assert (kiros / "Contents/MacOS/KirOS").read_bytes() == b"compiled-fixture"
    assert (kiros / "Contents/Resources/KirOS.icns").read_bytes() == b"raster-fixture"
    for path in kiros.rglob("*"):
        if path.is_file():
            expected_mode = (
                0o755
                if path
                in {
                    kiros / "Contents/MacOS/KirOS",
                    kiros / "Contents/MacOS/FamilyPTYChild",
                }
                else 0o644
            )
            assert path.stat().st_mode & 0o777 == expected_mode
    with pytest.raises(FileExistsError):
        builder.build_kiros_bundle(kiros, destination)
