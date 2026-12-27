"""Companion builds preserve installed apps and identify the compiled source."""

import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest


def test_native_showbox_tabs_have_translations():
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"
    showbox = (desktop / "FamilyShowbox.swift").read_text()
    shell = (desktop / "FamilyShell.swift").read_text()
    localization = (desktop / "FamilyViewSupport.swift").read_text()
    tab_keys = re.findall(r'"(showbox\.\w+)"', showbox)
    regular_keys = re.findall(r'regularTitleKey: "([\w.]+)"', shell)
    assert len(tab_keys) == 2 and len(regular_keys) == 2
    for key in (*tab_keys, *regular_keys):
        assert f'"{key}": (' in localization


def test_family_window_keeps_build4_layout_with_magnet_and_version_under_wordmark():
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"
    app = (desktop / "main.swift").read_text()
    shell = (desktop / "FamilyShell.swift").read_text()
    layout = (desktop / "FamilyComponents.swift").read_text()
    css = (desktop.parents[1] / "src/kirabridge/console_assets/family-console.css").read_text()
    width = re.search(r"static let sidePanelWidth: CGFloat = (\d+)", layout)
    assert width and f"--side-panel-width: {width[1]}px;" in css
    for side in ("left", "right"):
        assert f"--{side}-panel-width: var(--side-panel-width);" in css
    # Build 4 startup size: both 292-point side panels fit next to the 670-point center.
    assert "let bothPanelsWidth = 2 * panelWidth + mainMin + 2 * divider" in layout
    window = app.split("func makeMainWindow(", 1)[1].split("\n    func applyFamilyLanguage", 1)[0]
    assert "FamilyLayout.startupSize(requested: frame.size, available: available," in window
    # KiraBridge leads the Magnet group on open instead of adopting a smaller peer frame.
    assert "hasPeers: FamilyHostProduct.isKirOS\n" in window
    assert window.index("startupSize(") < window.index("FamilyWindowMagnet(window:")
    toolbar = (desktop / "FamilyWindowToolbar.swift").read_text()
    assert "familyToolbar.install(window)" in window
    # Center only the magnet. Keep both sidebar controls together.
    assert 'toolbar.centeredItemIdentifier = .init("toolbar.magnet")' in toolbar
    assert "window.titleVisibility = .hidden" in toolbar
    magnet_item = toolbar.split('case "toolbar.magnet":', 1)[1].split("case ", 1)[0]
    assert "item.view = button" in magnet_item
    assert "toolbar.version" not in app and "releaseTitle(" not in app
    assert '.init("toolbar.sidebar"), .init("toolbar.inspector")' in toolbar
    center = (desktop / "FamilyCenter.swift").read_text()
    assert "[.team, .terminals, .permissions]" in center
    assert "showsTeamMenuInCenter = visible\n" in shell
    identity = (desktop / "FamilyHeaderIdentity.swift").read_text()
    assert "wordmark.frame.maxY + 1" in identity
    assert "FamilyHeaderIdentity(title:" in shell
    assert "FamilyHostProduct.version" in shell
    # The ThreadDesk name button opens its work area in the Family window.
    assert "onFocusProduct" not in app + shell
    assert 'if appId == "threaddesk", showThreadDeskFamily() { return }' in app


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
        "appcards": "",
        "appleapps": "",
        "permissions": "",
        "settings": "",
    }
    for view, section in views.items():
        attribute = "go" if view in ("settings", "doctor") else "view"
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
            "DesktopConsoleBootstrap.swift",
            "FamilyShell.swift",
            "FamilyHeaderIdentity.swift",
            "FamilyHeaderNotice.swift",
            "FamilyProductStatus.swift",
            "FamilyServiceControls.swift",
            "FamilyProductNavigation.swift",
            "FamilyWindowToolbar.swift",
            "FamilyActionBar.swift",
            "FamilyStatusBar.swift",
            "FamilyVersionLabel.swift",
            "FamilySyncActivity.swift",
            "FamilyIconInstaller.swift",
            "FamilyViewSupport.swift",
            "ProtocolExport.swift",
            "FamilyCollectionBar.swift",
            "FamilyTerminal.swift",
            "KirOSTerminalSocket.swift",
            "FamilyAccount.swift",
            "FamilyInstalledKirOS.swift",
            "FamilyKirOSLaunchAuthority.swift",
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
            "KirOSResultsView.swift",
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
            "FamilyConfiguration.swift",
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
    (root / "assets/dock/KirOS-dock.icns").write_bytes(b"padded-dock")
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
    # Installed Build 4 must not look newer than this companion.
    assert int(info["CFBundleVersion"]) >= 5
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
    assert (kiros / "Contents/Resources/KirOS.icns").read_bytes() == b"padded-dock"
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


def test_tauri_review_requires_exact_thin_executable_bytes(tmp_path, builder):
    binary = tmp_path / "KiraBridge"
    header = bytearray(32)
    header[:4] = b"\xcf\xfa\xed\xfe"
    header[12:16] = (2).to_bytes(4, "little")
    binary.write_bytes(header)
    known_hash = hashlib.sha256(header).hexdigest()
    assert builder._read_review_executable(binary, known_hash) == header
    with pytest.raises(RuntimeError, match="checksum differs"):
        builder._read_review_executable(binary, "0" * 64)
    binary.write_bytes(b"not a mach-o executable".ljust(32))
    with pytest.raises(RuntimeError, match="thin 64-bit Mach-O"):
        builder._read_review_executable(binary, hashlib.sha256(binary.read_bytes()).hexdigest())
    symlink = tmp_path / "symlink"
    symlink.symlink_to(binary)
    with pytest.raises(OSError):
        builder._read_review_executable(symlink, known_hash)


def test_tauri_review_binds_every_linked_swift_source(builder):
    root = Path(builder.__file__).resolve().parents[1]
    tauri = root / "integrations/desktop/tauri"
    swift_list = (tauri / "build.rs").read_text().split("const SWIFT:", 1)[1].split(";", 1)[0]
    sources = re.findall(r'"([^"]+\.swift)"', swift_list)
    assert "TauriSystemWorker.swift" in sources
    assert "FamilyTauriProtocolWindow.swift" in sources
    assert {(tauri / source).resolve().relative_to(root).as_posix() for source in sources} <= set(
        builder.TAURI_PRODUCT_INPUTS
    )


@pytest.mark.parametrize(
    "missing",
    [
        None,
        "protocol_close",
        "protocol_open",
        "is_review_bundle",
        "run_system_worker",
        "permits_installed_app",
    ],
)
def test_tauri_review_requires_protocol_and_worker_exports(tmp_path, builder, monkeypatch, missing):
    exports = builder.TAURI_NATIVE_SYMBOLS | {
        "_kirabridge_tauri_protocol_close",
        "_kirabridge_tauri_protocol_open",
        "_kirabridge_tauri_is_review_bundle",
        "_kirabridge_tauri_permits_installed_app",
        "_kirabridge_tauri_run_system_worker",
    }
    if missing:
        exports = exports - {f"_kirabridge_tauri_{missing}"}

    def product_tool(argv, **kwargs):
        if argv[1] == "lipo":
            return "x86_64\n"
        if argv[1] == "vtool":
            return "  platform MACOS\n     minos 12.0\n"
        assert argv[1:3] == ["nm", "-gU"]
        return "\n".join(f"0000000100012345 T {symbol}" for symbol in sorted(exports))

    monkeypatch.setattr(builder.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(builder.subprocess, "check_output", product_tool)
    binary = tmp_path / "KiraBridge"
    if missing:
        with pytest.raises(RuntimeError, match="lacks the native product host"):
            builder._verify_review_executable(binary)
    else:
        builder._verify_review_executable(binary)


def test_tauri_review_rejects_nonprivate_destination(tmp_path, builder):
    tmp_path.chmod(0o755)
    with pytest.raises(RuntimeError, match="mode 0700"):
        builder.build_tauri_review(
            tmp_path / "KiraBridge.app", tmp_path / "binary", "a" * 40, "b" * 64
        )
    assert not (tmp_path / "KiraBridge.app").exists()


@pytest.mark.parametrize("review", [True, False])
def test_linked_tauri_bundle_preserves_the_release_role_boundary(
    tmp_path, builder, monkeypatch, review
):
    source = "a" * 40
    version = "0.8.0rc84"
    monkeypatch.setattr(builder.sys, "platform", "darwin")
    monkeypatch.setattr(builder, "_release_source", lambda root: (source, version, "0.8.0"))
    monkeypatch.setattr(builder, "_read_review_executable", lambda *args: b"linked executable")
    monkeypatch.setattr(builder, "_verify_review_executable", lambda _: None)
    monkeypatch.setattr(
        builder, "_build_pty_child", lambda pty, child, clang: child.write_bytes(b"pty")
    )
    monkeypatch.setattr(builder, "_sign", lambda _: None)
    monkeypatch.setattr(builder.subprocess, "run", lambda *args, **kwargs: None)

    def git_tool(argv, **kwargs):
        assert argv[0] == "git"
        return "b" * 40 if argv[-1].endswith("^{tree}") else source

    monkeypatch.setattr(builder.subprocess, "check_output", git_tool)
    tmp_path.chmod(0o700)
    bundle = tmp_path / "KiraBridge.app"
    build = builder.build_tauri_review if review else builder.build_tauri_release_candidate
    assert build(bundle, tmp_path / "linked", source, "c" * 64) == str(bundle)
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    assert info["KiraBridgeSourceCommit"] == source
    assert info["KiraBridgeVersion"] == version
    protocols = (
        "KiraBridgeSystemProtocol",
        "KiraBridgeFamilyWindowProtocol",
        "KiraBridgeKeyboardProtocol",
        "KiraBridgeMouseProtocol",
    )
    if review:
        assert info["KiraBridgeTauriReviewBundle"] is True
        assert all(field not in info for field in protocols)
    else:
        assert "KiraBridgeTauriReviewBundle" not in info
        assert all(type(info[field]) is int and info[field] == 1 for field in protocols)


def test_tauri_release_candidate_rejects_a_different_linked_commit(tmp_path, builder, monkeypatch):
    monkeypatch.setattr(builder.sys, "platform", "darwin")
    monkeypatch.setattr(builder, "_release_source", lambda root: ("a" * 40, "0.8.0rc84", "0.8.0"))
    monkeypatch.setattr(builder.subprocess, "check_output", lambda *args, **kwargs: "b" * 40)
    tmp_path.chmod(0o700)
    bundle = tmp_path / "KiraBridge.app"
    with pytest.raises(RuntimeError, match="exact release commit"):
        builder.build_tauri_release_candidate(bundle, tmp_path / "linked", "b" * 40, "c" * 64)
    assert not bundle.exists()


def test_builder_requires_explicit_staging_destination(builder, monkeypatch, tmp_path):
    monkeypatch.setattr(builder.Path, "home", lambda: tmp_path)

    def unexpected(*args, **kwargs):
        pytest.fail("A visible app destination must never reach build tools")

    monkeypatch.setattr(builder.subprocess, "check_output", unexpected)
    monkeypatch.setattr(builder.subprocess, "run", unexpected)
    with pytest.raises(RuntimeError, match="explicit private staging"):
        builder.build()
    for path in (tmp_path / "Applications/KiraBridge.app", Path("/Applications/KiraBridge.app")):
        with pytest.raises(RuntimeError, match="only the installer"):
            builder.build(path)
    assert not (tmp_path / "Applications").exists()


def test_family_origin_is_distribution_only(builder, monkeypatch):
    monkeypatch.delenv("KB_FAMILY_PORTAL_ORIGIN", raising=False)
    assert builder._family_endpoint() == {}
    monkeypatch.setenv("KB_FAMILY_PORTAL_ORIGIN", "https://family.invalid")
    assert builder._family_endpoint() == {"FamilyPortalOrigin": "https://family.invalid"}
    for invalid in ("http://family.invalid", "https://family.invalid/path", "https://x@y"):
        monkeypatch.setenv("KB_FAMILY_PORTAL_ORIGIN", invalid)
        with pytest.raises(ValueError):
            builder._family_endpoint()
