import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def visible(monkeypatch):
    path = Path(__file__).parents[1] / "installer/visible_terminal.py"
    spec = importlib.util.spec_from_file_location("visible_installer_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stream = SimpleNamespace(isatty=lambda: True, fileno=lambda: 7)
    module.sys = SimpleNamespace(platform="darwin", stdin=stream, stderr=stream)
    module.os = SimpleNamespace(
        ttyname=lambda _: "/dev/ttys010", getpid=lambda: 111, getuid=lambda: 501
    )
    identities = {
        111: ("111", "110", "501", "ttys010", "Mon", "Oct", "26", "16:00:00", "2026", "python"),
        110: ("110", "1", "501", "ttys010", "Mon", "Oct", "26", "15:00:00", "2026", "zsh"),
    }
    monkeypatch.setattr(module, "process_identity", identities.__getitem__)
    windows = [
        {
            "window_id": 700,
            "visible": True,
            "frontmost_window": True,
            "tabs": [{"tab_index": 0, "tty": "/dev/ttys010", "live": True, "selected": True}],
        }
    ]
    monkeypatch.setattr(module, "inventory", lambda: windows)
    return module, identities, windows


def test_visible_install_requires_same_fresh_window_tab_tty_and_processes(visible):
    module, _, _ = visible
    proof = module.confirm_visible_terminal()
    assert proof == {"window_id": 700, "tab_index": 0, "tty": "/dev/ttys010"}
    assert module.confirm_visible_terminal(proof) == proof


@pytest.mark.parametrize(
    "case",
    [
        "no_tty",
        "hidden",
        "background_window",
        "background_tab",
        "duplicate",
        "different_tty",
        "target_changed",
        "finished_only",
        "two_live_same_tty",
        "live_missing",
        "live_not_bool",
        "tabs_missing",
    ],
)
def test_visibility_uncertainty_never_permits_activation(visible, monkeypatch, case):
    module, _, windows = visible
    expected = None
    if case == "no_tty":
        monkeypatch.setattr(module.sys.stdin, "isatty", lambda: False)
    elif case == "hidden":
        windows[0]["visible"] = False
    elif case == "background_window":
        windows[0]["frontmost_window"] = False
    elif case == "background_tab":
        windows[0]["tabs"][0]["selected"] = False
    elif case == "duplicate":
        windows.append(dict(windows[0]))
    elif case == "different_tty":
        windows[0]["tabs"][0]["tty"] = "/dev/ttys011"
    elif case == "finished_only":
        windows[0]["tabs"][0]["live"] = False
    elif case == "two_live_same_tty":
        windows[0]["tabs"].append({**windows[0]["tabs"][0], "tab_index": 1})
    elif case == "live_missing":
        del windows[0]["tabs"][0]["live"]
    elif case == "live_not_bool":
        windows[0]["tabs"][0]["live"] = 1
    elif case == "tabs_missing":
        windows.append({"window_id": 701, "visible": True, "frontmost_window": False})
    else:
        expected = {"window_id": 701, "tab_index": 0, "tty": "/dev/ttys010"}
    with pytest.raises(module.VisibilityError):
        module.confirm_visible_terminal(expected)


def test_finished_windows_with_reused_tty_never_match(visible):
    # Live 30.11.2026: finished ".command" windows keep their old tty name, and macOS
    # reuses it. Only the live tab may match; stale tabs neither block nor substitute.
    module, _, windows = visible
    for window_id in (701, 702):
        windows.append(
            {
                "window_id": window_id,
                "visible": True,
                "frontmost_window": False,
                "tabs": [{"tab_index": 0, "tty": "/dev/ttys010", "live": False, "selected": True}],
            }
        )
    windows[0]["tabs"].insert(
        0, {"tab_index": 0, "tty": "/dev/ttys010", "live": False, "selected": False}
    )
    windows[0]["tabs"][1]["tab_index"] = 1
    assert module.confirm_visible_terminal() == {
        "window_id": 700,
        "tab_index": 1,
        "tty": "/dev/ttys010",
    }


def test_window_without_tabs_is_ignored_but_never_matches(visible):
    module, _, windows = visible
    windows.insert(0, {"window_id": 699, "visible": True, "frontmost_window": False, "tabs": []})
    assert module.confirm_visible_terminal()["window_id"] == 700
    del windows[1]
    with pytest.raises(module.VisibilityError, match="eindeutige"):
        module.confirm_visible_terminal()


def test_live_tab_in_background_is_rejected_even_if_stale_tab_is_in_front(visible):
    module, _, windows = visible
    windows[0]["frontmost_window"] = False
    windows.insert(
        0,
        {
            "window_id": 701,
            "visible": True,
            "frontmost_window": True,
            "tabs": [{"tab_index": 0, "tty": "/dev/ttys010", "live": False, "selected": True}],
        },
    )
    with pytest.raises(module.VisibilityError, match="nicht sichtbar"):
        module.confirm_visible_terminal()


def test_native_inventory_marks_live_tabs_and_tolerates_missing_tabs():
    path = Path(__file__).parents[1] / "installer/visible_terminal.py"
    source = path.read_text()
    assert "safe(()=>w.tabs(),[])" in source
    assert "live:live(t)" in source
    assert "t.processes().length>0" in source
    # A selected tab only counts when the window's selected tab itself is live.
    assert "sel&&live(sel)" in source


def test_pid_reuse_or_exec_during_inventory_is_rejected(visible):
    module, identities, windows = visible

    def changed():
        identities[110] = (*identities[110][:-1], "unconfirmed-process")
        return windows

    module.inventory = changed
    with pytest.raises(module.VisibilityError, match="geändert"):
        module.confirm_visible_terminal()


def test_normal_root_login_parent_is_only_an_ownership_boundary(visible):
    module, identities, _ = visible
    identities[110] = ("110", "109", *identities[110][2:])
    identities[109] = ("109", "99", "0", "ttys010", "Mon", "Oct", "26", "14:00:00", "2026", "login")
    assert module.confirm_visible_terminal()["window_id"] == 700


def test_foreign_installer_uid_is_never_accepted(visible):
    module, identities, _ = visible
    identities[111] = ("111", "110", "0", *identities[111][3:])
    with pytest.raises(module.VisibilityError, match="nicht an diese TTY"):
        module.confirm_visible_terminal()


def test_visibility_probe_transport_failure_is_not_absence(visible, monkeypatch):
    module, _, _ = visible

    def unavailable():
        raise OSError("synthetic failure")

    monkeypatch.setattr(module, "inventory", unavailable)
    with pytest.raises(module.VisibilityError, match="nicht nachgewiesen"):
        module.confirm_visible_terminal()


def test_native_inventory_rejects_background_and_malformed_responses(monkeypatch):
    path = Path(__file__).parents[1] / "installer/visible_terminal.py"
    spec = importlib.util.spec_from_file_location("visible_inventory_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout='{"frontmost":false,"windows":[]}', stderr=""
        ),
    )
    with pytest.raises(module.VisibilityError, match="nicht die vordere Anwendung"):
        module.inventory()
    for output in ('{"frontmost":false,"windows":[]}', "not json"):
        monkeypatch.setattr(
            module.subprocess,
            "run",
            lambda *a, _output=output, **kw: SimpleNamespace(
                returncode=0, stdout=_output, stderr=""
            ),
        )
        with pytest.raises(module.VisibilityError):
            module.inventory()


def test_installer_refuses_missing_verifier_hash_before_import(tmp_path):
    import json

    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("visible_hook_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "release.json").write_text(json.dumps({"files": {}}))
    with pytest.raises(RuntimeError, match="checksum"):
        module.require_visible_terminal(
            SimpleNamespace(require_visible_terminal=True, bundle=tmp_path)
        )


def test_headless_test_mode_never_invokes_native_verifier(monkeypatch):
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("headless_visible_hook_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def forbidden(*a, **kw):
        pytest.fail("Headless test/status must not load native visibility code")

    monkeypatch.setattr(module, "Path", forbidden)
    module.require_visible_terminal(SimpleNamespace(require_visible_terminal=False))


def test_internal_recovery_preserves_owner_guard_after_visibility_lost(tmp_path, monkeypatch):
    import json

    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("recovery_visible_hook_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = SimpleNamespace(
        prefix=tmp_path,
        config=tmp_path / "config",
        launcher=tmp_path / "launcher",
        plist=tmp_path / "plist",
        service="launchd",
    )
    (tmp_path / "current.json").write_text(
        json.dumps(
            {key: str(getattr(args, key)) for key in ("config", "launcher", "plist", "service")}
        )
    )

    def lost(*a):
        raise RuntimeError("visibility lost")

    def owner(*a):
        raise RuntimeError("owner guard retained")

    monkeypatch.setattr(module, "require_visible_terminal", lost)
    monkeypatch.setattr(module, "validate_service_owner", owner)
    with pytest.raises(RuntimeError, match="visibility lost"):
        module.rollback(args)
    with pytest.raises(RuntimeError, match="owner guard retained"):
        module.rollback(args, _compensating=True)


def test_verifier_executes_only_the_bytes_already_hashed(tmp_path, monkeypatch):
    import hashlib
    import json

    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("verified_bytes_visible_hook_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    verifier = tmp_path / "visible_terminal.py"
    verified = b'def confirm_visible_terminal(expected): return {"verified": True}\n'
    verifier.write_bytes(verified)
    (tmp_path / "release.json").write_text(
        json.dumps(
            {"files": {"installer/visible_terminal.py": hashlib.sha256(verified).hexdigest()}}
        )
    )
    monkeypatch.setattr(module, "__file__", str(tmp_path / "install.py"))
    original = module.hashlib.sha256

    def replace_after_read(data):
        verifier.write_text('raise RuntimeError("unverified replacement executed")')
        return original(data)

    monkeypatch.setattr(module.hashlib, "sha256", replace_after_read)
    args = SimpleNamespace(require_visible_terminal=True, bundle=tmp_path)
    module.require_visible_terminal(args)
    assert args.visible_terminal_proof == {"verified": True}
