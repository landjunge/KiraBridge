import contextlib
import importlib.util
import json
import os
import plistlib
import socket
import struct
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def installer():
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("install_aux_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeLaunchctl:
    def __init__(self, agents):
        self.agents = agents
        self.calls = []
        self.loaded = set()
        self.fail_bootstrap = set()
        self.raise_for = set()
        self.crash_for = set()
        self.source_paths = {}

    def __call__(self, *argv, timeout=20):
        self.calls.append(argv)
        label = argv[-1].rsplit("/", 1)[-1].removesuffix(".plist")
        if (argv[0], label) in self.crash_for:
            self.crash_for.remove((argv[0], label))
            raise KeyboardInterrupt("simulated process interruption")
        if (argv[0], label) in self.raise_for:
            raise subprocess.TimeoutExpired(argv, timeout)
        code, out = 0, ""
        if argv[0] == "print":
            if label in self.loaded:
                loaded_path = self.source_paths.get(label, self.agents / (label + ".plist"))
                out = f"\tpath = {loaded_path}\n"
            else:
                code = 113
        elif argv[0] == "bootstrap" and label in self.fail_bootstrap:
            code = 1
        if argv[0] == "bootout" and code == 0:
            self.loaded.discard(label)
        elif argv[0] == "bootstrap" and code == 0:
            self.loaded.add(label)
        return subprocess.CompletedProcess(argv, code, out, "")


@pytest.fixture
def world(installer, tmp_path, monkeypatch):
    prefix = tmp_path / "install"
    old = prefix / "releases/0.8.0rc51-aaaaaaaaaaaa"
    new = prefix / "releases/0.8.0rc52-bbbbbbbbbbbb"
    for release in (old, new):
        (release / "source/.venv/bin").mkdir(parents=True)
        (release / "source/.venv/bin/python").write_text("")
        (release / "source/integrations/chat-events").mkdir(parents=True)
        (release / "source/integrations/chat-events/serve.py").write_text("")
    (old / "source/only-old.py").write_text("")
    agents = tmp_path / "LaunchAgents"
    agents.mkdir()
    py = str(old / "source/.venv/bin/python")

    def plist(label, argv):
        path = agents / f"{label}.plist"
        path.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": argv}))
        path.chmod(0o644)
        return path

    files = {
        "bridge": plist("com.kirabridge.bridge", [py, "-m", "kirabridge.cli"]),
        "approvals": plist("com.kirabridge.approvals", [py, "-m", "kirabridge.console"]),
        "chat": plist(
            "com.kirabridge.chat-events",
            [py, str(old / "source/integrations/chat-events/serve.py")],
        ),
        "grok": plist("com.kirabridge.grok-app", [py, str(old / "source/only-old.py")]),
        "chatgpt": plist("com.kirabridge.chatgpt", ["/bin/sh", str(tmp_path / "tunnel.sh")]),
    }
    fake = FakeLaunchctl(agents)
    fake.loaded = {p.stem for p in files.values()}
    monkeypatch.setattr(installer, "_launchctl", fake)
    monkeypatch.setattr(installer.time, "sleep", lambda _: None)
    backup = prefix / "backups/b1"
    backup.mkdir(parents=True)
    args = SimpleNamespace(service="launchd", prefix=prefix, plist=files["bridge"])
    return SimpleNamespace(
        args=args, new=new, old=old, files=files, fake=fake, backup=backup, agents=agents
    )


def argv(path):
    return plistlib.loads(path.read_bytes())["ProgramArguments"]


def test_sync_rewrites_backs_up_and_restarts(installer, world):
    before = {k: p.read_bytes() for k, p in world.files.items()}
    records, problems = installer.sync_aux_services(world.args, world.new, world.backup)
    assert argv(world.files["approvals"])[0] == str(world.new / "source/.venv/bin/python")
    assert argv(world.files["chat"])[1] == str(
        world.new / "source/integrations/chat-events/serve.py"
    )
    assert world.files["approvals"].stat().st_mode & 0o777 == 0o644
    assert (world.backup / "aux.com.kirabridge.approvals.plist").read_bytes() == before["approvals"]
    # Missing file in new release: untouched and reported.
    assert world.files["grok"].read_bytes() == before["grok"]
    assert [label for label, _ in problems] == ["com.kirabridge.grok-app"]
    # Bridge and unrelated tunnel plist untouched.
    assert world.files["bridge"].read_bytes() == before["bridge"]
    assert world.files["chatgpt"].read_bytes() == before["chatgpt"]
    assert {Path(r["plist"]).stem for r in records} == {
        "com.kirabridge.approvals",
        "com.kirabridge.chat-events",
    }
    ops = [c[:2] for c in world.fake.calls if c[0] != "print"]
    assert ops.count(("bootout", f"gui/{installer.os.getuid()}/com.kirabridge.approvals")) == 1
    assert sum(c[0] == "bootstrap" for c in world.fake.calls) == 2
    assert ("kickstart", "-k") in ops
    assert not any("com.kirabridge.bridge" in " ".join(c) for c in world.fake.calls)


def test_sync_is_idempotent(installer, world):
    installer.sync_aux_services(world.args, world.new, world.backup)
    after = {k: p.read_bytes() for k, p in world.files.items()}
    world.fake.calls.clear()
    records, _ = installer.sync_aux_services(
        world.args, world.new, world.backup, restart_tunnel=False
    )
    assert records == []
    assert {k: p.read_bytes() for k, p in world.files.items()} == after
    assert not [c for c in world.fake.calls if c[0] != "print"]


def test_core_only_sync_preserves_an_explicit_tunnel_service(installer, world):
    tunnel = world.files["chatgpt"]
    definition = plistlib.loads(tunnel.read_bytes())
    definition["ProgramArguments"].append(str(world.old / "source/only-old.py"))
    original = plistlib.dumps(definition)
    tunnel.write_bytes(original)
    records, problems = installer.sync_aux_services(world.args, world.new, world.backup)
    assert tunnel.read_bytes() == original
    assert all(record["plist"] != str(tunnel) for record in records)
    assert all(label != tunnel.stem for label, _ in problems)


def test_backup_preserves_aux_plist_mode(installer, world):
    world.files["approvals"].chmod(0o640)

    installer.sync_aux_services(world.args, world.new, world.backup, restart_tunnel=False)

    saved = world.backup / "aux.com.kirabridge.approvals.plist"
    assert saved.stat().st_mode & 0o777 == 0o640


def test_sync_persists_recovery_before_rewrite_and_recovers_interruption(
    installer, world, monkeypatch
):
    current = world.args.prefix / "current.json"
    transaction = {"backup": str(world.backup), "aux_services": []}
    installer.jwrite(current, transaction)
    original = {key: world.files[key].read_bytes() for key in ("approvals", "chat")}
    real_atomic = installer.atomic
    interrupted = False

    def interrupt_after_aux_replace(path, data, mode=0o600, *, exact_mode=False):
        nonlocal interrupted
        if Path(path) == world.files["approvals"] and not interrupted:
            checkpoint = json.loads(current.read_text())
            record = next(
                item
                for item in checkpoint["aux_services"]
                if item["plist"] == str(world.files["approvals"])
            )
            assert record["original_sha256"]
            assert record["installed_sha256"]
            interrupted = True
            real_atomic(path, data, mode, exact_mode=exact_mode)
            raise OSError("simulated interruption after atomic replacement")
        return real_atomic(path, data, mode, exact_mode=exact_mode)

    monkeypatch.setattr(installer, "atomic", interrupt_after_aux_replace)
    installer.sync_aux_services(world.args, world.new, world.backup, transaction=transaction)

    assert interrupted
    recovery = json.loads(current.read_text())
    installer.restore_aux_services(recovery)
    assert {key: world.files[key].read_bytes() for key in original} == original
    # A repeated recovery safely recognizes that the original definitions are back.
    installer.restore_aux_services(recovery)
    assert {key: world.files[key].read_bytes() for key in original} == original


def test_recovery_reloads_owned_service_interrupted_after_bootout(installer, world):
    current = world.args.prefix / "current.json"
    transaction = {"backup": str(world.backup), "aux_services": []}
    installer.jwrite(current, transaction)
    original = world.files["approvals"].read_bytes()
    world.fake.crash_for = {("bootstrap", "com.kirabridge.approvals")}

    with pytest.raises(KeyboardInterrupt, match="simulated process interruption"):
        installer.sync_aux_services(world.args, world.new, world.backup, transaction=transaction)

    assert world.files["approvals"].read_bytes() != original
    assert "com.kirabridge.approvals" not in world.fake.loaded
    recovery = json.loads(current.read_text())
    record = next(
        item for item in recovery["aux_services"] if item["plist"] == str(world.files["approvals"])
    )
    assert record["was_loaded"] is True

    installer.restore_aux_services(recovery, current)

    assert world.files["approvals"].read_bytes() == original
    assert "com.kirabridge.approvals" in world.fake.loaded
    bootstrap_count = sum(call[0] == "bootstrap" for call in world.fake.calls)
    installer.restore_aux_services(json.loads(current.read_text()), current)
    assert sum(call[0] == "bootstrap" for call in world.fake.calls) == bootstrap_count


def test_recovery_preserves_foreign_loaded_binding(installer, world, monkeypatch):
    current = world.args.prefix / "current.json"
    transaction = {"backup": str(world.backup), "aux_services": []}
    installer.jwrite(current, transaction)
    original = world.files["approvals"].read_bytes()
    installer.sync_aux_services(world.args, world.new, world.backup, transaction=transaction)
    recovery = json.loads(current.read_text())
    world.fake.source_paths["com.kirabridge.approvals"] = world.agents / "foreign.plist"
    world.fake.calls.clear()
    warnings = []
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: warnings.append(args))

    assert installer.restore_aux_services(recovery, current) is False

    assert world.files["approvals"].read_bytes() == original
    assert "com.kirabridge.approvals" in world.fake.loaded
    assert not any(
        call[0] in {"bootout", "bootstrap"} and "com.kirabridge.approvals" in " ".join(call)
        for call in world.fake.calls
    )
    assert any("fremder plist" in " ".join(map(str, warning)) for warning in warnings)


def test_recovery_reloads_owned_service_that_became_loaded(installer, world):
    current = world.args.prefix / "current.json"
    transaction = {"backup": str(world.backup), "aux_services": []}
    installer.jwrite(current, transaction)
    original = world.files["approvals"].read_bytes()
    world.fake.loaded.remove("com.kirabridge.approvals")

    installer.sync_aux_services(world.args, world.new, world.backup, transaction=transaction)

    recovery = json.loads(current.read_text())
    record = next(
        item for item in recovery["aux_services"] if item["plist"] == str(world.files["approvals"])
    )
    assert record["was_loaded"] is False
    world.fake.loaded.add("com.kirabridge.approvals")
    world.fake.calls.clear()

    assert installer.restore_aux_services(recovery, current) is True

    assert world.files["approvals"].read_bytes() == original
    assert "com.kirabridge.approvals" in world.fake.loaded
    assert [
        call[0]
        for call in world.fake.calls
        if call[0] in {"bootout", "bootstrap"} and "com.kirabridge.approvals" in call[-1]
    ] == ["bootout", "bootstrap"]


def test_recovery_retries_reload_after_bootstrap_failure(installer, world):
    current = world.args.prefix / "current.json"
    transaction = {"backup": str(world.backup), "aux_services": []}
    installer.jwrite(current, transaction)
    world.fake.loaded.remove("com.kirabridge.approvals")

    installer.sync_aux_services(world.args, world.new, world.backup, transaction=transaction)

    recovery = json.loads(current.read_text())
    record = next(
        item for item in recovery["aux_services"] if item["plist"] == str(world.files["approvals"])
    )
    world.fake.loaded.add("com.kirabridge.approvals")
    world.fake.fail_bootstrap = {"com.kirabridge.approvals"}

    assert installer.restore_aux_services(recovery, current) is False

    recovery = json.loads(current.read_text())
    record = next(
        item for item in recovery["aux_services"] if item["plist"] == str(world.files["approvals"])
    )
    assert record["restore_pending"] is True
    assert record["restore_reload"] is True
    assert "com.kirabridge.approvals" not in world.fake.loaded

    world.fake.fail_bootstrap.clear()
    assert installer.restore_aux_services(recovery, current) is True

    assert "com.kirabridge.approvals" in world.fake.loaded
    restored_record = next(
        item
        for item in json.loads(current.read_text())["aux_services"]
        if item["plist"] == str(world.files["approvals"])
    )
    assert restored_record["restore_complete"] is True
    assert "restore_pending" not in restored_record
    assert "restore_reload" not in restored_record


def test_one_failure_does_not_stop_others(installer, world):
    original = world.files["approvals"].read_bytes()
    world.fake.fail_bootstrap = {"com.kirabridge.approvals"}
    records, problems = installer.sync_aux_services(world.args, world.new, world.backup)
    assert world.files["approvals"].read_bytes() == original
    assert "com.kirabridge.approvals" in {label for label, _ in problems}
    assert [Path(r["plist"]).stem for r in records] == ["com.kirabridge.chat-events"]


@pytest.mark.parametrize("raising_action", ["print", "kickstart"])
def test_tunnel_raise_keeps_aux_records_and_returns_warning(installer, world, raising_action):
    world.fake.raise_for = {(raising_action, installer.TUNNEL_LABEL)}

    records, problems = installer.sync_aux_services(world.args, world.new, world.backup)

    assert {Path(record["plist"]).stem for record in records} == {
        "com.kirabridge.approvals",
        "com.kirabridge.chat-events",
    }
    assert any(
        label == installer.TUNNEL_LABEL and "Neustart fehlgeschlagen" in message
        for label, message in problems
    )


def test_rollback_restores_aux_plists(installer, world):
    before = world.files["chat"].read_bytes()
    records, _ = installer.sync_aux_services(world.args, world.new, world.backup)
    world.fake.calls.clear()
    installer.restore_aux_services({"backup": str(world.backup), "aux_services": records})
    assert world.files["chat"].read_bytes() == before
    assert sum(c[0] == "bootstrap" for c in world.fake.calls) == 2


def test_service_none_skips(installer, world):
    world.args.service = "none"
    before = world.files["approvals"].read_bytes()
    assert installer.sync_aux_services(world.args, world.new, world.backup) == ([], [])
    assert world.files["approvals"].read_bytes() == before
    assert world.fake.calls == []


@pytest.fixture
def gateway_world(installer, world, monkeypatch, tmp_path):
    world.args.config = tmp_path / "config.toml"
    world.args.config.write_text("unchanged")
    state = tmp_path / "event-state"
    state.mkdir(mode=0o700)
    endpoint = state / "mcp.sock"
    gateway = world.agents / "com.kirabridge.chat-events-http.plist"
    gateway.write_bytes(
        plistlib.dumps(
            {
                "Label": gateway.stem,
                "ProgramArguments": [
                    str(world.old / "source/.venv/bin/python"),
                    str(world.old / "source/integrations/chat-events/serve.py"),
                    "--config",
                    str(world.args.config),
                    "--principal",
                    "chatgpt",
                    "--state",
                    str(state),
                    "--external-sender",
                    "--http-unix-socket",
                    str(endpoint),
                ],
            }
        )
    )
    world.fake.loaded.add(gateway.stem)
    profile_dir = tmp_path / "tunnel"
    profile_dir.mkdir(mode=0o700)
    profile = profile_dir / "kirabridge.yaml"
    profile.touch(mode=0o600)
    tunnel = world.files["chatgpt"]
    tunnel.write_bytes(
        plistlib.dumps(
            {
                "Label": tunnel.stem,
                "ProgramArguments": [
                    "/fixture/tunnel-client",
                    "run",
                    "--profile-dir",
                    str(profile_dir),
                    "--profile",
                    "kirabridge",
                ],
            }
        )
    )

    def launchctl(*args, **kwargs):
        result = world.fake(*args, **kwargs)
        if args[0] == "print" and result.returncode == 0:
            label = args[-1].rsplit("/", 1)[-1]
            if label in {gateway.stem, tunnel.stem}:
                cmd = argv(world.agents / f"{label}.plist")
                result.stdout += f"program = {cmd[0]}\npid = 123\narguments = {{\n"
                result.stdout += "\n".join(cmd) + "\n}\n"
        return result

    clock = [0.0]
    monkeypatch.setattr(installer, "_launchctl", launchctl)
    monkeypatch.setattr(
        installer,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0], sleep=lambda t: clock.__setitem__(0, clock[0] + t)
        ),
    )
    return SimpleNamespace(
        world=world, gateway=gateway, profile=profile, endpoint=endpoint, clock=clock
    )


@pytest.mark.parametrize(
    "route",
    [
        "ready",
        "timeout",
        "wrong_socket",
        "invalid_port",
        "stdio",
        "stdio_stale_job",
        "stdio_profile_changed",
        "unknown",
        "changed_gateway",
    ],
)
def test_owned_tunnel_waits_for_matching_gateway_after_rotation(
    installer, gateway_world, monkeypatch, route
):
    case = gateway_world
    world = case.world
    endpoint = (
        case.endpoint.with_name("different.sock") if route == "wrong_socket" else case.endpoint
    )
    url = "http://127.0.0.1:99999/mcp" if route == "invalid_port" else "http://127.0.0.1/mcp"
    http = {"server_urls": [{"channel": "main", "url": url, "unix_socket": str(endpoint)}]}
    transport = (
        {"commands": [{"channel": "main", "command": "/fixture/stdio"}]}
        if route in {"stdio", "stdio_stale_job", "stdio_profile_changed"}
        else http
    )
    if route == "unknown":
        transport = {"commands": []}
    case.profile.write_text(json.dumps({"mcp": transport}))
    if route == "stdio_stale_job":
        loaded_job = installer._loaded_launchd_job

        def loaded(label, *args, **kwargs):
            return None if label == installer.TUNNEL_LABEL else loaded_job(label, *args, **kwargs)

        monkeypatch.setattr(installer, "_loaded_launchd_job", loaded)
    if route == "stdio_profile_changed":
        target = installer._tunnel_http_target

        def reconfigured(*args):
            proof = target(*args)
            case.profile.write_text(json.dumps({"mcp": http}))
            return proof

        monkeypatch.setattr(installer, "_tunnel_http_target", reconfigured)
    if route == "changed_gateway":
        launchctl = installer._launchctl

        def change_on_bootstrap(*args, **kwargs):
            result = launchctl(*args, **kwargs)
            if args[0] == "bootstrap" and args[-1] == str(case.gateway):
                settings = plistlib.loads(case.gateway.read_bytes())
                settings["KeepAlive"] = True
                case.gateway.write_bytes(plistlib.dumps(settings))
            return result

        monkeypatch.setattr(installer, "_launchctl", change_on_bootstrap)
    probes = []

    def probe(path, dial_path, pid, authority, timeout):
        assert path == case.endpoint and dial_path == str(case.endpoint)
        assert pid == 123 and authority == "127.0.0.1"
        assert 0 < timeout <= 0.5
        assert any(
            call[0] == "bootstrap" and call[-1] == str(case.gateway) for call in world.fake.calls
        )
        assert not any(call[0] == "kickstart" for call in world.fake.calls)
        probes.append(path)
        return route == "ready" and len(probes) == 2

    monkeypatch.setattr(installer, "_gateway_http_ready", probe)
    records, problems = installer.sync_aux_services(world.args, world.new, world.backup)
    assert any(record["plist"] == str(case.gateway) for record in records)
    kicked = any(call[0] == "kickstart" for call in world.fake.calls)
    assert kicked is (route in {"ready", "stdio"})
    assert any(label == installer.TUNNEL_LABEL for label, _ in problems) is (not kicked)
    if route == "timeout":
        assert probes and case.clock[0] >= 15
    elif route == "ready":
        assert len(probes) == 2
    else:
        assert not probes


def test_rollback_retries_tunnel_gate_without_reloading_restored_gateway(
    installer, gateway_world, monkeypatch, tmp_path
):
    case = gateway_world
    world = case.world
    case.profile.write_text(
        json.dumps(
            {
                "mcp": {
                    "server_urls": [
                        {
                            "channel": "main",
                            "url": "http://127.0.0.1/mcp",
                            "unix_socket": str(case.endpoint),
                        }
                    ]
                }
            }
        )
    )
    records, _ = installer.sync_aux_services(
        world.args, world.new, world.backup, restart_tunnel=False
    )
    args = world.args
    args.launcher = tmp_path / "kirabridge"
    args.launcher.write_bytes(b"new")
    (world.backup / "launcher.before").write_bytes(b"old")
    (world.backup / "service.before.plist").write_bytes(args.plist.read_bytes())
    current = args.prefix / "current.json"
    previous = {"release": str(world.old), "version": "0.8.0rc51"}
    installer.jwrite(
        current,
        {
            "version": "0.8.0rc52",
            "release": str(world.new),
            "backup": str(world.backup),
            "previous": previous,
            "config": str(args.config),
            "launcher": str(args.launcher),
            "plist": str(args.plist),
            "service": "launchd",
            "had_wrapper": True,
            "had_plist": True,
            "was_loaded": True,
            "aux_services": records,
        },
    )
    for name in (
        "require_visible_terminal",
        "validate_service_owner",
        "require_diagnostic_compatibility",
        "require_queue_compatibility",
        "start_service",
        "stop_service",
    ):
        monkeypatch.setattr(installer, name, lambda *args, **kw: None)
    monkeypatch.setattr(installer, "idle_guard", lambda *args, **kw: contextlib.nullcontext())
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "_gateway_http_ready", lambda *args: False)
    world.fake.calls.clear()
    installer.rollback(args)
    pending = json.loads(current.read_text())
    gateway = next(row for row in pending["aux_services"] if row["plist"] == str(case.gateway))
    assert gateway["restore_complete"] and gateway["gateway_restore_attempted"]
    assert not any(call[0] == "kickstart" for call in world.fake.calls)
    assert (
        sum(call[0] == "bootstrap" and call[-1] == str(case.gateway) for call in world.fake.calls)
        == 1
    )

    monkeypatch.setattr(installer, "_gateway_http_ready", lambda *args: True)
    world.fake.calls.clear()
    installer.rollback(args)
    assert not any(call[0] == "bootstrap" for call in world.fake.calls)
    assert sum(call[0] == "kickstart" for call in world.fake.calls) == 1
    assert json.loads(current.read_text()) == previous


def test_gateway_plist_reader_rejects_fifo(installer, tmp_path):
    endpoint = tmp_path / "gateway.plist"
    os.mkfifo(endpoint, 0o600)
    with pytest.raises(RuntimeError, match="Unsafe ChatGPT service file"):
        installer._read_gateway_plist(endpoint)


@pytest.mark.parametrize(
    ("peer_pid", "response", "ready"),
    [
        (123, b"HTTP/1.1 404 Not Found\r\n", True),
        (99, b"HTTP/1.1 404 Not Found\r\n", False),
        (123, b"HTTP/1.1 503 Unavailable\r\n", False),
        (123, b"HTTP/1.1 404 " + b"x" * 128, False),
    ],
)
def test_gateway_probe_checks_peer_on_the_http_connection(
    installer, monkeypatch, peer_pid, response, ready
):
    exact_requests = []

    class Peer:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def settimeout(self, seconds):
            assert 0 < seconds <= 0.5

        def connect(self, address):
            assert address == str(endpoint)

        def getsockopt(self, level, option, size):
            assert (level, option, size) == (0, 2, struct.calcsize("i"))
            return struct.pack("i", peer_pid)

        def sendall(self, request):
            exact_requests.append(request)

        def recv(self, size):
            return response[:size]

    with (
        tempfile.TemporaryDirectory(prefix="kb-gate-", dir="/tmp") as directory,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener,
    ):
        endpoint = Path(directory) / "mcp.sock"
        listener.bind(str(endpoint))
        endpoint.chmod(0o600)
        monkeypatch.setattr(
            installer,
            "socket",
            SimpleNamespace(
                AF_UNIX=socket.AF_UNIX, SOCK_STREAM=socket.SOCK_STREAM, socket=lambda *a: Peer()
            ),
        )
        assert (
            installer._gateway_http_ready(endpoint, str(endpoint), 123, "localhost", 0.5) is ready
        )
    if peer_pid == 123:
        assert exact_requests == [
            b"GET /.well-known/oauth-protected-resource HTTP/1.1\r\n"
            b"Host: localhost\r\nConnection: close\r\n\r\n"
        ]
    else:
        assert not exact_requests
