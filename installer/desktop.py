"""Optional desktop transaction; called only by the manifest-verified installer."""

import hashlib
import json
import os
import plistlib
import re
import shlex
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

SENDER = "integrations/chat-events/serve.py"
SENDER_MEMBER = "source/" + SENDER
TUNNEL_BACKUP = "chatgpt-profile"
SERVICE_UNLOAD_TIMEOUT_SECONDS = 10.0
SERVICE_UNLOAD_POLL_SECONDS = 0.1
APPROVALS_PORT = 8766


def release_argv(api, args, release, name, argv=None):
    """Service command pinned to this release venv; chat-events keeps its own options."""
    runtime = str(api.python(release))
    if name == "chat-events":
        return [runtime, str(release / "source" / SENDER), *argv[2:]]
    command = {"approvals": ["approval-server"], "grok-app": ["grok-connector", "serve"]}
    return [runtime, "-m", "kirabridge.cli", "--config", str(args.config), *command[name]]


def _run_readiness_probe(api, argv, *, label, timeout):
    """Run a read-only authenticated readiness check with a safe, named failure."""
    try:
        api.run(argv, capture=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{label} readiness timed out") from None
    except (OSError, RuntimeError):
        raise RuntimeError(f"{label} readiness probe failed") from None


def _approval_config_accepted(api, interpreter, config):
    # Parse with the same model and import the console entry point without
    # starting a server, opening the state store or creating credentials.
    try:
        api.run(
            [
                interpreter,
                "-I",
                "-B",
                "-c",
                "import sys; from kirabridge.bridge_core.config import load_config; "
                "from kirabridge.console_runtime import serve_console; "
                "load_config(sys.argv[1])",
                str(config),
            ],
            capture=True,
            timeout=10,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return False
    return True


def _wait_approval_console(api, path, definition):
    deadline = time.monotonic() + 35
    while (remaining := deadline - time.monotonic()) > 0:
        generation = _approval_listener_generation(path, definition)
        if generation is not None:
            break
        time.sleep(min(0.2, remaining))
    else:
        raise RuntimeError("Approval console listener did not become ready")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("Approval console listener did not become ready")
    argv = definition["ProgramArguments"]
    _run_readiness_probe(
        api,
        [
            argv[0],
            "-I",
            "-B",
            "-c",
            "from kirabridge.console_runtime import probe; "
            "from kirabridge.local_runtime import private_json; "
            "import pathlib,httpx,sys,time; "
            "key=private_json(pathlib.Path(sys.argv[1]).with_name('console-credentials.json'))"
            "['token']; deadline=time.monotonic()+30\n"
            "with httpx.Client(trust_env=False,timeout=2) as c:\n"
            " while probe(c,key) is None:\n"
            "  if time.monotonic()>=deadline: raise RuntimeError('Console readiness timeout')\n"
            "  time.sleep(.2)\n",
            argv[4],
        ],
        label="approval console",
        timeout=remaining,
    )
    if _approval_listener_generation(path, definition) != generation:
        raise RuntimeError("Approval console listener identity changed during signed readiness")


def _installed_sender_release(prefix, sender):
    releases = prefix / "releases"
    if not sender.is_absolute() or not sender.is_relative_to(releases):
        return None
    relative = sender.relative_to(releases)
    if relative.parts[1:] == Path(SENDER_MEMBER).parts and re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?-[a-f0-9]{12}", relative.parts[0]
    ):
        return releases / relative.parts[0]
    return None


def _paired_mcp2_runner(runner):
    if (
        not runner.is_absolute()
        or runner.parts[-5:] != ("integrations", "chat-events", ".venv", "bin", "python")
        or not runner.is_file()
        or not os.access(runner, os.X_OK)
    ):
        return False
    venv = runner.parent.parent
    try:
        packages = list(venv.glob("lib/python*/site-packages/mcp-*.dist-info"))
        if len(packages) != 1 or packages[0].name != "mcp-2.3.0.dist-info":
            return False
        metadata = (packages[0] / "METADATA").read_text().splitlines()
        configuration = (venv / "pyvenv.cfg").read_text().splitlines()
        return {"Name: mcp", "Version: 2.3.0"}.issubset(metadata) and (
            "include-system-site-packages = false" in configuration
        )
    except (OSError, UnicodeError):
        return False


def _tunnel_command(api, args, routes):
    main = [row for row in routes if isinstance(row, dict) and row.get("channel") == "main"]
    if len(main) != 1 or not isinstance(main[0].get("command"), str):
        return None
    command = main[0]["command"]
    if any(ord(char) < 32 for char in command):
        return None
    argv = shlex.split(command)
    if (
        len(argv) < 9
        or shlex.join(argv) != command
        or argv[2] != "--config"
        or not api.config_argument_matches(args, argv[3])
        or argv[4:7] != ["--principal", "chatgpt", "--state"]
        or not Path(argv[7]).is_absolute()
        or argv[-1] != "--external-sender"
    ):
        return None
    callbacks = argv[8:-1]
    if len(callbacks) % 2 or any(
        flag != "--allow-callback-host" or not re.fullmatch(r"[a-z0-9.-]+", host)
        for flag, host in zip(callbacks[::2], callbacks[1::2], strict=True)
    ):
        return None
    canonical_state = api.legacy_config_path(args, argv[7])
    if str(args.config) == str(Path.home() / "KiraBridge/LocalData/config/config.toml"):
        if canonical_state is None:
            return None
        argv[3] = str(args.config)
        argv[7] = canonical_state
    sender_path = Path(argv[1])
    normalized_sender = api.legacy_runtime_path(args, str(sender_path))
    if normalized_sender is not None:
        argv[1] = normalized_sender
    normalized_runner = api.legacy_runtime_path(args, argv[0])
    if normalized_runner is not None:
        argv[0] = normalized_runner
    original_release = _installed_sender_release(args.prefix, Path(argv[1]))
    if original_release is None or not _paired_mcp2_runner(Path(argv[0])):
        return None
    return main[0], argv, original_release


def _tunnel_sender(api, release):
    api.validate_destination(release, private=True)
    sender = api.bundle_member(release, SENDER_MEMBER)
    return sender, api.sha(sender)


def _snapshot_tunnel_profile(api, args, release, old, backup):
    path = args.config.parent / api.TUNNEL_PROFILE
    try:
        original, mode = api.read_tunnel_profile(path)
        profile, routes = api.parse_tunnel_profile(original)
        command = _tunnel_command(api, args, routes)
    except (OSError, RuntimeError, ValueError, RecursionError):
        return None  # A non-generated or unsafe profile is an operator-owned definition.
    if command is None:
        return None
    row, argv, original_release = command
    candidate = release / SENDER_MEMBER
    if argv[1] == str(candidate):
        return None
    manifest = json.loads((args.bundle / "release.json").read_text())
    sender, digest = _tunnel_sender(api, release)
    if digest != manifest["files"].get("payload/" + SENDER):
        raise RuntimeError("ChatGPT tunnel sender differs from the verified release package")

    def with_sender(new_sender):
        row["command"] = shlex.join([argv[0], str(new_sender), *argv[2:]])
        return (json.dumps(profile, indent=2) + "\n").encode()

    replacement = with_sender(sender)
    recovery, recovery_release, recovery_digest = replacement, release, digest
    candidate_fallback = True
    prior_release = Path(old["release"]) if old and old.get("release") else None
    for prior in (original_release, prior_release):
        if prior is None or _installed_sender_release(args.prefix, prior / SENDER_MEMBER) != prior:
            continue
        try:
            prior_sender, recovery_digest = _tunnel_sender(api, prior)
        except (OSError, RuntimeError):
            continue
        recovery = original if prior == original_release else with_sender(prior_sender)
        recovery_release = prior
        candidate_fallback = False
        break
    for suffix, data in (("before", original), ("candidate", replacement), ("rollback", recovery)):
        api.atomic(backup / f"{TUNNEL_BACKUP}.{suffix}", data)
    return {
        "path": str(path),
        "mode": mode,
        "before_sha256": hashlib.sha256(original).hexdigest(),
        "candidate_sha256": hashlib.sha256(replacement).hexdigest(),
        "rollback_sha256": hashlib.sha256(recovery).hexdigest(),
        "sender_sha256": digest,
        "rollback_release": str(recovery_release),
        "rollback_sender_sha256": recovery_digest,
        "rollback_candidate_fallback": candidate_fallback,
    }


def _tunnel_profile_digest(api, migration):
    data, mode = api.read_tunnel_profile(Path(migration["path"]))
    if mode != migration["mode"]:
        raise RuntimeError("ChatGPT tunnel profile mode changed; preserved")
    return hashlib.sha256(data).hexdigest()


def _saved_tunnel_profile(api, migration, backup, suffix):
    data, _ = api.read_tunnel_profile(backup / f"{TUNNEL_BACKUP}.{suffix}")
    if hashlib.sha256(data).hexdigest() != migration[f"{suffix}_sha256"]:
        raise RuntimeError("ChatGPT tunnel profile backup changed; recovery preserved")
    return data


def _replace_tunnel_profile(api, migration, data, expected, error):
    def unchanged():
        if _tunnel_profile_digest(api, migration) != expected:
            raise RuntimeError(error)

    api.atomic(
        Path(migration["path"]), data, migration["mode"], exact_mode=True, before_replace=unchanged
    )


def _apply_tunnel_profile(api, release, migration, backup, current, active):
    _, digest = _tunnel_sender(api, release)
    if digest != migration["sender_sha256"]:
        raise RuntimeError("ChatGPT tunnel sender changed during installation")
    data = _saved_tunnel_profile(api, migration, backup, "candidate")
    migration["installing"] = True
    save(api, current, active)
    _replace_tunnel_profile(
        api,
        migration,
        data,
        migration["before_sha256"],
        "ChatGPT tunnel profile changed during installation; preserved",
    )


def _restore_tunnel_profile(api, migration, backup, *, restored=False, write=False):
    if not migration or not migration.get("installing"):
        return
    current = _tunnel_profile_digest(api, migration)
    pending = current != migration["rollback_sha256"]
    if pending and (
        restored or current not in (migration["before_sha256"], migration["candidate_sha256"])
    ):
        raise RuntimeError("ChatGPT tunnel profile changed after activation; preserved")
    _, digest = _tunnel_sender(api, Path(migration["rollback_release"]))
    if digest != migration["rollback_sender_sha256"]:
        raise RuntimeError("ChatGPT tunnel rollback sender changed; recovery preserved")
    if pending:
        data = _saved_tunnel_profile(api, migration, backup, "rollback")
        if write:
            _replace_tunnel_profile(
                api,
                migration,
                data,
                current,
                "ChatGPT tunnel profile changed during rollback; preserved",
            )


def _private_record_path(path, *, directory):
    """Require an owner-private, non-symlink path before trusting release records."""
    path = Path(path)
    if path.is_symlink() or not path.exists():
        return False
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        return False
    if directory and not stat.S_ISDIR(info.st_mode):
        return False
    if not directory and not stat.S_ISREG(info.st_mode):
        return False
    for parent in path.parents:
        if parent.is_symlink():
            return False
    return True


def _verified_previous_approvals(api, args, previous, expected_source):
    """Return a prior plist interpreter path only with static source/record proof."""
    if not isinstance(previous, dict) or not isinstance(expected_source, dict):
        return None
    try:
        version = previous.get("version")
        commit = previous.get("commit")
        source_commit = previous.get("source_commit")
        if (
            not isinstance(version, str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version)
            or not isinstance(commit, str)
            or not re.fullmatch(r"[a-f0-9]{40}", commit)
            or source_commit != commit
        ):
            return None

        prefix = Path(args.prefix).resolve(strict=True)
        release = prefix / "releases" / f"{version}-{commit[:12]}"
        recorded_release = previous.get("release")
        normalized_release = recorded_release
        if recorded_release != str(release):
            if not isinstance(recorded_release, str):
                return None
            normalized_release = api.legacy_runtime_path(args, recorded_release)
        if normalized_release != str(release):
            return None
        if not _private_record_path(prefix, directory=True):
            return None
        if not _private_record_path(prefix / "releases", directory=True):
            return None
        if not _private_record_path(release, directory=True):
            return None

        manifest_path = release / "release.json"
        if not _private_record_path(manifest_path, directory=False):
            return None
        manifest = json.loads(manifest_path.read_text())
        files = manifest.get("files")
        modes = manifest.get("file_modes")
        if (
            manifest.get("version") != version
            or manifest.get("commit") != commit
            or manifest.get("source_commit") != source_commit
            or not isinstance(files, dict)
            or not files
            or not isinstance(modes, dict)
            or set(modes) != set(files)
            or previous.get("files") != files
            or previous.get("file_modes") != modes
            or any(
                not isinstance(name, str)
                or not isinstance(checksum, str)
                or not re.fullmatch(r"[a-f0-9]{64}", checksum)
                or type(modes[name]) is not int
                or not 0 <= modes[name] <= 0o777
                for name, checksum in files.items()
            )
        ):
            return None
        for name, checksum in files.items():
            member = api.bundle_member(release, name)
            if api.sha(member) != checksum or stat.S_IMODE(member.stat().st_mode) != modes[name]:
                return None

        recorded_backup = previous.get("backup")
        if not isinstance(recorded_backup, str):
            return None
        backup = Path(recorded_backup)
        if backup.parent != prefix / "backups":
            normalized_backup = api.legacy_runtime_path(args, recorded_backup)
            if normalized_backup is None:
                return None
            backup = Path(normalized_backup)
        if (
            backup.parent != prefix / "backups"
            or not _private_record_path(prefix / "backups", directory=True)
            or not _private_record_path(backup, directory=True)
        ):
            return None
        transaction_path = backup / "transaction.json"
        if not _private_record_path(transaction_path, directory=False):
            return None
        transaction = json.loads(transaction_path.read_text())
        if any(
            transaction.get(key) != value
            for key, value in {
                # The transaction journal must retain the exact original path
                # strings recorded beside it. The paths above were separately
                # proven to resolve to this canonical release and backup.
                "release": recorded_release,
                "backup": recorded_backup,
                "version": version,
                "commit": commit,
                "source_commit": source_commit,
                "files": files,
                "file_modes": modes,
            }.items()
        ):
            return None

        runtime = Path(api.python(release))
        venv = Path(api.release_venv(release))
        venv_config = venv / "pyvenv.cfg"
        if (
            runtime != release / "source/.venv/bin/python"
            or not runtime.is_symlink()
            or venv.is_symlink()
            or release not in venv.parents
            or not runtime.is_file()
            or not _private_record_path(runtime.parent, directory=True)
            or venv_config.is_symlink()
            or not venv_config.is_file()
        ):
            return None

        venv_metadata = {}
        for line in venv_config.read_text().splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                venv_metadata[key.strip()] = value.strip()
        version = venv_metadata.get("version_info", "")
        if (
            venv_metadata.get("implementation") != "CPython"
            or venv_metadata.get("include-system-site-packages") != "false"
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
            or not venv_metadata.get("home")
        ):
            return None
        base_home = Path(venv_metadata["home"]).resolve(strict=True)
        base_python = runtime.resolve(strict=True)
        if (
            not base_home.is_dir()
            or base_home.parent not in base_python.parents
            or not stat.S_ISREG(base_python.stat().st_mode)
            or not base_python.stat().st_mode & 0o111
            or not re.fullmatch(
                r"python" + re.escape(".".join(version.split(".")[:2])), base_python.name
            )
        ):
            return None

        package_value = expected_source.get("source_package_path")
        expected_hash = expected_source.get("source_tree_sha256")
        expected_count = expected_source.get("source_file_count")
        if (
            not isinstance(package_value, str)
            or not Path(package_value).is_absolute()
            or not isinstance(expected_hash, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected_hash)
            or type(expected_count) is not int
            or expected_count <= 0
        ):
            return None
        package = Path(package_value)
        if package.resolve(strict=True) != package or venv not in package.parents:
            return None
        if any(path.is_symlink() for path in package.rglob("*")):
            return None
        observed_source = api.source_tree_identity(package)
        if any(observed_source.get(key) != expected_source.get(key) for key in api.SOURCE_FIELDS):
            return None
        return runtime
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
        return None


def _verified_previous_chain(api, args, old, runtime):
    """Walk every recorded earlier release until one proves the plist interpreter.

    A same-release reinstall records the same release again as ``previous``, so
    the release the console plist really points at can sit several links down.
    """
    record = old
    seen = set()
    while isinstance(record, dict):
        previous = record.get("previous")
        if not isinstance(previous, dict):
            return None
        key = (str(previous.get("release")), str(previous.get("backup")))
        if id(previous) in seen or key in seen:
            return None  # Loop guard: never revisit a recorded link.
        seen.update({id(previous), key})
        verified = _verified_previous_approvals(api, args, previous, record.get("previous_source"))
        if verified is not None:
            if str(verified) == runtime:
                return verified
            # An older desktop plist can pin the legacy alias to a previous
            # release's venv Python. The generic runtime mapper intentionally
            # accepts only the current release's Python symlink; after the
            # release/manifest/journal/source checks above, allow this one exact
            # prior-release executable alias when it resolves to that venv leaf.
            try:
                expected_alias_runtime = (
                    Path.home()
                    / ".local/share/kirabridge/install/releases"
                    / f"{previous['version']}-{previous['commit'][:12]}"
                    / "source/.venv/bin/python"
                )
                canonical_prefix = Path.home() / "KiraBridge/LocalData/runtime/install"
                if (
                    sys.platform == "darwin"
                    and Path(args.prefix) == canonical_prefix
                    and Path(runtime) == expected_alias_runtime
                    # Multiple venvs can point at the same base interpreter.
                    and api.legacy_runtime_path(args, str(expected_alias_runtime.parent))
                    == str(verified.parent)
                    and expected_alias_runtime.resolve(strict=True) == verified.resolve(strict=True)
                ):
                    return Path(runtime)
            except (OSError, KeyError, TypeError, ValueError):
                pass
        record = previous
    return None


def files(root):
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise RuntimeError("Desktop app symlink refused")
        if path.is_file():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return result


def _inspect_job(label, *, path=None, definition=None, timeout=10):
    target = f"gui/{os.getuid()}/{label}"
    result = subprocess.run(
        ["/bin/launchctl", "print", target], capture_output=True, text=True, timeout=timeout
    )
    if result.returncode not in (0, 113):
        raise RuntimeError("Cannot inspect desktop service: " + label)
    if result.returncode == 0 and path is not None:
        recorded = re.search(r"(?m)^\s*path = (.+)$", result.stdout)
        program = re.search(r"(?m)^\s*program = (.+)$", result.stdout)
        arguments = re.search(r"(?ms)^\s*arguments = \{\n(.*?)^\s*\}", result.stdout)
        expected = (definition or {}).get("ProgramArguments", [])
        mismatches = []
        if not recorded or Path(recorded[1].strip('"')) != path:
            mismatches.append("path")
        if not expected:
            mismatches.append("expected_arguments")
        if not program or not expected or program[1].strip() != expected[0]:
            mismatches.append("program")
        if (
            not arguments
            or [line.strip() for line in arguments[1].splitlines() if line.strip()] != expected
        ):
            mismatches.append("arguments")
        if mismatches:
            fields = ",".join(mismatches)
            raise RuntimeError(
                "Loaded desktop service differs from expected definition; preserved "
                f"(label={label}, mismatches={fields})"
            )
    return result.stdout if result.returncode == 0 else None


def job(api, label, *, path=None, definition=None, timeout=10):
    return _inspect_job(label, path=path, definition=definition, timeout=timeout) is not None


def _approval_listener_generation(path, definition):
    loaded = _inspect_job("com.kirabridge.approvals", path=path, definition=definition, timeout=3)
    pid_match = re.search(r"(?m)^\s*pid = ([1-9][0-9]*)$", loaded or "")
    if not pid_match:
        return None
    pid = pid_match[1]
    listeners = subprocess.run(
        [
            "/usr/sbin/lsof",
            "-nP",
            f"-i4TCP:{APPROVALS_PORT}",
            "-sTCP:LISTEN",
            "-Fpn",
        ],
        capture_output=True,
        text=True,
        timeout=3,
    )
    if listeners.returncode == 1 and not (listeners.stdout.strip() or listeners.stderr.strip()):
        return None
    if listeners.returncode:
        raise RuntimeError("Cannot inspect approval console listener")
    endpoint = f"127.0.0.1:{APPROVALS_PORT}"
    wildcard = f"*:{APPROVALS_PORT}"
    owner = None
    observed = set()
    for line in listeners.stdout.splitlines():
        if line.startswith("p"):
            owner = line[1:]
        elif line in {f"n{endpoint}", f"n{wildcard}"}:
            observed.add((owner, line[1:]))
    if not observed:
        return None
    if observed != {(pid, endpoint)}:
        raise RuntimeError("IPv4 approval console listener does not match the loaded job")
    process = subprocess.run(
        ["/bin/ps", "-p", pid, "-o", "uid=,lstart="],
        capture_output=True,
        text=True,
        timeout=3,
    )
    if process.returncode == 1:
        return None  # The job can be between launches.
    birth = process.stdout.split(maxsplit=1)
    if process.returncode or len(birth) != 2 or birth[0] != str(os.getuid()):
        raise RuntimeError("Cannot verify the approval console process identity")
    return pid, birth[1].strip()


def wait_unloaded(api, label, *, path, definition):
    deadline = time.monotonic() + SERVICE_UNLOAD_TIMEOUT_SECONDS
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(
                f"Desktop service remained loaded after bootout; preserved (label={label})"
            )
        if not job(
            api,
            label,
            path=path,
            definition=definition,
            timeout=min(10, remaining),
        ):
            return
        time.sleep(min(SERVICE_UNLOAD_POLL_SECONDS, remaining))


def stop(api, label, *, path=None, definition=None):
    if job(api, label, path=path, definition=definition):
        api.run(
            ["/bin/launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture=True, timeout=30
        )
        if path is not None:
            wait_unloaded(api, label, path=path, definition=definition)


def service_disabled(label):
    """True when launchd has this label disabled (launchctl disable).

    Bootstrapping a disabled label fails with 119 "Service is disabled", which launchctl
    prints as "5: Input/output error"; the retry loop then burns its whole window and the
    upgrade is rolled back although the operator deliberately switched the service off.
    """
    try:
        out = subprocess.run(
            ["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return re.search(r'"' + re.escape(label) + r'"\s*=>\s*(?:disabled|true)\b', out) is not None


def start(api, path):
    # Reuse the existing bounded bootstrap/EIO settling contract.
    from types import SimpleNamespace

    api.start_service(SimpleNamespace(service="launchd", plist=path))


def app_processes(app, executable="KiraBridge"):
    """Bind executable plus OS process birth observation, not PID alone."""
    output = subprocess.check_output(["/bin/ps", "-axo", "pid=,lstart=,comm="], text=True)
    if not isinstance(executable, str) or Path(executable).name != executable:
        raise RuntimeError("Unsafe desktop app executable")
    executable = str(app / "Contents/MacOS" / executable)
    result = []
    for line in output.splitlines():
        parts = line.strip().split(None, 6)
        if len(parts) == 7 and parts[6] == executable:
            result.append({"pid": int(parts[0]), "started": " ".join(parts[1:6])})
    return result


def verified_existing_app_commit(app, identifier="de.netzwerkpunkt.kirabridge"):
    """Return the recorded source commit for a valid, signed KiraBridge app."""
    info = app / "Contents/Info.plist"
    if app.is_symlink() or info.is_symlink() or not info.is_file():
        return None
    try:
        metadata = plistlib.loads(info.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    commit = metadata.get("KiraBridgeSourceCommit")
    if (
        metadata.get("CFBundleIdentifier") != identifier
        or not isinstance(commit, str)
        or not re.fullmatch(r"[a-f0-9]{40}", commit)
    ):
        return None
    verified = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)],
        capture_output=True,
        timeout=30,
    )
    return commit if verified.returncode == 0 else None


def stop_app(app):
    for process in app_processes(app):
        pid = process["pid"]
        if process not in app_processes(app):
            raise RuntimeError("Desktop app process identity changed")
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process not in app_processes(app):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Desktop app did not close; no replacement")


def start_app(api, app):
    api.run(["/usr/bin/open", str(app)], capture=True, timeout=15)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        observed = app_processes(app)
        if observed:
            return observed
        time.sleep(0.2)
    raise RuntimeError("Desktop application startup not observed")


SYSTEM_APPLICATIONS = Path("/Applications")


def require_app_exchange(backup=None):
    if not os.access(SYSTEM_APPLICATIONS, os.W_OK | os.X_OK):
        raise RuntimeError("Cannot replace apps in /Applications as this user; preserved")
    if backup is not None and SYSTEM_APPLICATIONS.lstat().st_dev != backup.lstat().st_dev:
        raise RuntimeError("App backup and /Applications require the same filesystem")


def system_app_files(path):
    # The standard Applications directory belongs to root and is admin-writable.
    # Retain strict ownership, canonical paths and signing for the actual app.
    if path not in (SYSTEM_APPLICATIONS / "KiraBridge.app", SYSTEM_APPLICATIONS / "KirOS.app"):
        raise RuntimeError("Unexpected system application destination")
    parent = path.parent.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != 0
        or parent.st_mode & 0o002
        or (parent.st_mode & 0o020 and parent.st_gid != 80)
    ):
        raise RuntimeError("Unsafe Applications directory")
    require_app_exchange()
    if path.is_symlink():
        raise RuntimeError("Symlink application refused")
    if not path.exists():
        return None
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise RuntimeError("Unsafe existing application")
    return files(path)


def _existing_tunnel_config(api, args, profile_dir):
    """Validate the installed spelling before activation migrates it to LocalData."""
    config = Path(profile_dir).parent / "config.toml"
    if (
        str(config.parent / "tunnel") != profile_dir
        or not api.config_directory_argument_matches(args, profile_dir)
        or not api.config_argument_matches(args, str(config))
    ):
        raise RuntimeError("Existing ChatGPT tunnel service differs; preserved")
    return config


def snapshot(api, args, release, old, backup, *, desktop_only=False, local_only=False):
    home = Path.home()
    if args.service != "launchd" or api.LABEL != "com.kirabridge.bridge":
        raise RuntimeError("Desktop installation requires the standard macOS user service")
    manifest = json.loads((release / "release.json").read_text())
    if not manifest.get("native_app_required"):
        raise RuntimeError("Desktop installation requires the exact native app package")
    # Do not silently install alongside old user-local bundles, even if inactive.
    # The owner may archive reviewed copies; this installer never deletes them.
    for name in ("KiraBridge.app", "KirOS.app"):
        legacy = home / "Applications" / name
        if legacy != SYSTEM_APPLICATIONS / name and os.path.lexists(legacy):
            raise RuntimeError(
                f"Legacy user-local {name} preserved; review and archive the inactive copy "
                "before installing in /Applications"
            )
    app = SYSTEM_APPLICATIONS / "KiraBridge.app"
    app_before = system_app_files(app)
    replace_peer = not getattr(args, "bridge_only", False)
    if replace_peer:
        peer = SYSTEM_APPLICATIONS / "KirOS.app"
        peer_before = system_app_files(peer)
        if app_processes(peer, "KirOS"):
            raise RuntimeError("Close active KirOS before replacing its application")
        if peer_before is not None and not verified_existing_app_commit(
            peer, "de.netzwerkpunkt.kiros"
        ):
            raise RuntimeError("Existing KirOS differs; preserved")
    app_before_commit = None
    app_before_drift = False
    if app_before is not None:
        expected = {
            k.removeprefix("native/KiraBridge.app/"): v
            for k, v in (old or {}).get("files", {}).items()
            if k.startswith("native/KiraBridge.app/")
        }
        if not expected or app_before != expected:
            app_before_commit = verified_existing_app_commit(app)
            if app_before_commit is None:
                raise RuntimeError(
                    "Existing desktop app differs from recorded installation; preserved"
                )
            app_before_drift = True
    state = {
        "app": str(app),
        "app_before": app_before,
        "app_before_source_commit": app_before_commit,
        "app_before_manifest_drift": app_before_drift,
        "app_was_running": bool(app_processes(app)),
        "services": [],
    }
    if replace_peer:
        state["kiros_before"] = peer_before
    names = ("approvals",) if local_only else ("approvals", "chatgpt", "grok-app", "chat-events")
    for name in names:
        label = "com.kirabridge." + name
        path = home / "Library/LaunchAgents" / (label + ".plist")
        api.validate_destination(path)
        exists = path.exists()
        if name != "approvals" and not exists:
            continue  # Never create an account/profile or optional service during an upgrade.
        definition = plistlib.loads(path.read_bytes()) if exists else None
        migration = None
        if definition:
            argv = definition.get("ProgramArguments")
            if definition.get("Label") != label:
                raise RuntimeError("Unexpected desktop service label; preserved")
            if name == "approvals":
                allowed = {str(api.python(release))}
                if old:
                    allowed.add(str(api.python(Path(old["release"]))))
                expected_argv = release_argv(api, args, release, name)
                environment = definition.get("EnvironmentVariables")
                valid_arguments = (
                    isinstance(argv, list)
                    and len(argv) == len(expected_argv)
                    and argv[1:4] == expected_argv[1:4]
                    and api.config_argument_matches(args, argv[4])
                    and argv[5:] == expected_argv[5:]
                    and "Program" not in definition
                    and api.pinned_service_environment(environment) == environment
                )
                if not valid_arguments:
                    raise RuntimeError("Existing console service differs; preserved")
                if argv[0] not in allowed and old:
                    previous_runtime = _verified_previous_chain(api, args, old, argv[0])
                    if previous_runtime is not None:
                        allowed.add(str(previous_runtime))
                if argv[0] not in allowed:
                    raise RuntimeError("Existing console service differs; preserved")
            elif name != "chatgpt":
                # Older setups ran these from a development checkout; any absolute
                # interpreter is moved to the release venv, the command must match.
                if (
                    not isinstance(argv, list)
                    or len(argv) < 2
                    or not all(isinstance(value, str) for value in argv)
                    or not argv[0].startswith("/")
                    or (
                        name == "grok-app"
                        and (
                            len(argv) != len(release_argv(api, args, release, name))
                            or argv[1:4] != release_argv(api, args, release, name)[1:4]
                            or not api.config_argument_matches(args, argv[4])
                            or argv[5:] != release_argv(api, args, release, name)[5:]
                        )
                    )
                    or (
                        name == "chat-events"
                        and (
                            Path(argv[1]).parts[-3:] != Path(SENDER).parts
                            or argv[2] != "--config"
                            or not api.config_argument_matches(args, argv[3])
                            or "--sender-only" not in argv
                        )
                    )
                ):
                    raise RuntimeError(f"Existing {name} service differs; preserved")
                if name == "chat-events" and not (release / "source" / SENDER).is_file():
                    raise RuntimeError("Release lacks the completion sender; preserved")
            else:
                if name == "chatgpt":
                    if (
                        not isinstance(argv, list)
                        or len(argv) != 6
                        or argv[1:3] != ["run", "--profile-dir"]
                        or not isinstance(argv[3], str)
                        or argv[4:] != ["--profile", "kirabridge"]
                    ):
                        raise RuntimeError("Existing ChatGPT tunnel service differs; preserved")
                api.run(
                    [
                        api.python(release),
                        "-c",
                        "from kirabridge.chatgpt_service import ensure_chatgpt_service; "
                        "from kirabridge.setup_dependencies import local_client; "
                        "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
                        "b=local_client(p); "
                        "assert b, 'Existing ChatGPT tunnel client missing'; "
                        "ensure_chatgpt_service(pathlib.Path(sys.argv[2]), b, dry_run=True)",
                        str(args.config),
                        str(_existing_tunnel_config(api, args, argv[3])),
                    ],
                    capture=True,
                    timeout=15,
                )
                migration = _snapshot_tunnel_profile(api, args, release, old, backup)
        was_loaded = job(api, label, path=path, definition=definition)
        if was_loaded and not exists:
            raise RuntimeError("Loaded desktop service has no expected definition; preserved")
        compatible_console_fallback = False
        if name == "approvals":
            console_argv = release_argv(api, args, release, name)
            if not _approval_config_accepted(api, console_argv[0], args.config):
                raise RuntimeError(
                    "Release approval runtime cannot load the configuration; preserved"
                )
        if exists:
            api.snapshot_file(path, backup, name + ".before.plist")
        rollback_backup = None
        rollback_sha = None
        if definition:
            canonical_rollback = api._aux_strings(
                definition,
                lambda value: api.canonicalize_config_references(args, value),
            )
            if name == "approvals":
                rollback_argv = canonical_rollback["ProgramArguments"]
                if rollback_argv != console_argv and not _approval_config_accepted(
                    api, rollback_argv[0], rollback_argv[4]
                ):
                    # The verified active Core survives a same-release desktop retry.
                    # Do not publish a fallback to an unactivated candidate release.
                    if not (
                        desktop_only
                        and old
                        and old["release"] == str(release)
                        and Path(args.config) == home / "KiraBridge/LocalData/config/config.toml"
                    ):
                        raise RuntimeError(
                            "Previous approval runtime cannot load the configuration; "
                            "no compatible rollback target, existing console preserved"
                        )
                    canonical_rollback["ProgramArguments"] = console_argv
                    if "WorkingDirectory" in canonical_rollback:
                        canonical_rollback["WorkingDirectory"] = str(release / "source")
                    compatible_console_fallback = True
            if canonical_rollback != definition:
                rollback_backup = name + ".rollback.plist"
                rollback_bytes = plistlib.dumps(canonical_rollback)
                api.atomic(
                    backup / rollback_backup,
                    rollback_bytes,
                    path.stat().st_mode & 0o777,
                    exact_mode=True,
                )
                rollback_sha = hashlib.sha256(rollback_bytes).hexdigest()
        state["services"].append(
            {
                "name": name,
                "label": label,
                "path": str(path),
                "existed": exists,
                "before_sha256": api.sha(path) if exists else None,
                "was_loaded": was_loaded,
                "changed": False,
                "rollback_backup": rollback_backup,
                "rollback_sha256": rollback_sha,
                **({"compatible_console_fallback": True} if compatible_console_fallback else {}),
                **({"tunnel_profile": migration} if migration else {}),
            }
        )
    return state


def save(api, current, active):
    api.jwrite(Path(active["backup"]) / "transaction.json", active)
    api.jwrite(current, active)


def _saved_service_rollback(backup, row):
    saved = backup / (row.get("rollback_backup") or (row["name"] + ".before.plist"))
    data = saved.read_bytes()
    if hashlib.sha256(data).hexdigest() != (row.get("rollback_sha256") or row["before_sha256"]):
        raise RuntimeError("Desktop service rollback backup changed; recovery preserved")
    return saved, data


def _verify_console_rollback(api, definition):
    argv = definition["ProgramArguments"]
    if not _approval_config_accepted(api, argv[0], argv[4]):
        raise RuntimeError("Approval rollback runtime can no longer load the configuration")


def _stage_app(api, app):
    """Only fresh app directories become public. Keep the staging parents private."""

    def failed(error):
        raise error

    if app.is_symlink() or not app.is_dir():
        raise RuntimeError("Unsafe staged app")
    for _, dirs, names, fd in os.fwalk(app, topdown=False, onerror=failed):
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise RuntimeError("Unsafe staged app directory")
        for name in dirs + names:
            entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if entry.st_uid != os.getuid() or not (
                stat.S_ISDIR(entry.st_mode) or (stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1)
            ):
                raise RuntimeError("Unsafe staged app member")
        os.fchmod(fd, 0o755)
        if stat.S_IMODE(os.fstat(fd).st_mode) != 0o755:
            raise RuntimeError("Staged app directory mode mismatch")
    api.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], capture=True)


def activate(api, args, release, active, current):
    state = active["desktop"]
    backup = Path(active["backup"])
    app = Path(state["app"])
    if app != SYSTEM_APPLICATIONS / "KiraBridge.app":
        raise RuntimeError("Desktop application destination is not canonical")
    for name in ("KiraBridge.app", "KirOS.app"):
        legacy = Path.home() / "Applications" / name
        if legacy != SYSTEM_APPLICATIONS / name and os.path.lexists(legacy):
            raise RuntimeError("Legacy user-local app appeared; preserved")
    if system_app_files(app) != state["app_before"]:
        raise RuntimeError("Desktop app changed during installation; preserved")
    for row in state["services"]:
        path = Path(row["path"])
        if (api.sha(path) if path.exists() else None) != row["before_sha256"]:
            raise RuntimeError("Desktop service changed during installation; preserved")
        if row.get("compatible_console_fallback"):
            _, saved_bytes = _saved_service_rollback(backup, row)
            _verify_console_rollback(api, plistlib.loads(saved_bytes))
        migration = row.get("tunnel_profile")
        if migration and _tunnel_profile_digest(api, migration) != migration["before_sha256"]:
            raise RuntimeError("ChatGPT tunnel profile changed during preparation; preserved")
    # Stage and verify before stopping anything. copy_native rechecks every byte.
    staged = backup / "app-stage"
    staged.mkdir(mode=0o700)
    api.copy_native(release, staged, active)
    source = staged / "native/KiraBridge.app"
    _stage_app(api, source)
    if "kiros_before" in state:
        peer = SYSTEM_APPLICATIONS / "KirOS.app"
        candidate = staged / "native/KirOS.app"
        _stage_app(api, candidate)
        if (
            system_app_files(peer) != state["kiros_before"]
            or app_processes(peer, "KirOS")
            or system_app_files(app) != state["app_before"]
        ):
            raise RuntimeError("System apps changed; preserved")
        state["kiros_expected"] = files(candidate)
        save(api, current, active)
        if peer.exists():
            peer.rename(backup / "kiros.before.app")
        candidate.rename(peer)
    state["app_expected"] = files(source)
    if system_app_files(app) != state["app_before"]:
        raise RuntimeError("Desktop app changed during staging; preserved")
    state["app_stopping"] = True
    save(api, current, active)
    stop_app(app)
    app.parent.mkdir(parents=True, exist_ok=True)
    state["app_mutating"] = True
    save(api, current, active)
    if app.exists():
        app.rename(backup / "desktop.before.app")
    source.rename(app)
    state["app_installed"] = files(app)
    save(api, current, active)
    for row in state["services"]:
        path = Path(row["path"])
        api.validate_destination(path)
        if (api.sha(path) if path.exists() else None) != row["before_sha256"]:
            raise RuntimeError("Desktop service changed during installation; preserved")
        row["changed"] = True
        save(api, current, active)
        current_definition = plistlib.loads(path.read_bytes()) if path.exists() else None
        require_app_exchange(backup)
        stop(api, row["label"], path=path, definition=current_definition)
        if row.get("compatible_console_fallback"):
            _, approved_bytes = _saved_service_rollback(backup, row)
            api.atomic(path, approved_bytes)
        elif row["name"] != "chatgpt":
            definition = (
                plistlib.loads((backup / (row["name"] + ".before.plist")).read_bytes())
                if row["existed"]
                else {
                    "Label": row["label"],
                    "RunAtLoad": True,
                    "KeepAlive": {"SuccessfulExit": False},
                    "ThrottleInterval": 3,
                    "Umask": 0o077,
                    "ProcessType": "Background",
                    "EnvironmentVariables": {
                        "HOME": str(Path.home()),
                        "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                    },
                }
            )
            definition["ProgramArguments"] = release_argv(
                api, args, release, row["name"], definition.get("ProgramArguments")
            )
            if "WorkingDirectory" in definition:
                definition["WorkingDirectory"] = str(release / "source")
            api.atomic(path, plistlib.dumps(definition))
        else:
            definition = plistlib.loads(path.read_bytes())
            old_argv = definition.get("ProgramArguments", [])
            if (
                isinstance(old_argv, list)
                and len(old_argv) == 6
                and old_argv[1:3] == ["run", "--profile-dir"]
                and api.config_directory_argument_matches(args, old_argv[3])
                and old_argv[4:] == ["--profile", "kirabridge"]
            ):
                definition["ProgramArguments"] = [
                    *old_argv[:3],
                    str(Path(args.config).parent / "tunnel"),
                    *old_argv[4:],
                ]
                api.atomic(path, plistlib.dumps(definition))
            api.run(
                [
                    api.python(release),
                    "-c",
                    "from kirabridge.chatgpt_service import ensure_chatgpt_service; "
                    "import pathlib,sys; "
                    "ensure_chatgpt_service(pathlib.Path(sys.argv[1]), sys.argv[2])",
                    str(args.config),
                    definition["ProgramArguments"][0],
                ],
                capture=True,
                timeout=15,
            )
        row["installed_sha256"] = api.sha(path)
        if migration := row.get("tunnel_profile"):
            _apply_tunnel_profile(api, release, migration, backup, current, active)
        # Keep the operator's state: a service that was not running before the upgrade
        # (or that launchd has disabled) is updated on disk but not started.
        if (row["was_loaded"] or not row["existed"]) and not service_disabled(row["label"]):
            save(api, current, active)
            start(api, path)
        else:
            row["not_started"] = "disabled" if service_disabled(row["label"]) else "was_not_loaded"
            save(api, current, active)
    # Authenticated console probe; does not print a login ticket or open a browser.
    approval_row = next(row for row in state["services"] if row["name"] == "approvals")
    approval_path = Path(approval_row["path"])
    approval_bytes = approval_path.read_bytes()
    if hashlib.sha256(approval_bytes).hexdigest() != approval_row["installed_sha256"]:
        raise RuntimeError("Approval console definition changed before signed readiness")
    _wait_approval_console(api, approval_path, plistlib.loads(approval_bytes))
    if any(row["name"] == "chatgpt" and not row.get("not_started") for row in state["services"]):
        _run_readiness_probe(
            api,
            [
                api.python(release),
                "-c",
                "from kirabridge.chatgpt_setup import wait_for_tunnel_readiness; "
                "from kirabridge.setup_dependencies import local_client; "
                "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
                "b=local_client(p); wait_for_tunnel_readiness(b,p,timeout=75)\n",
                str(args.config),
            ],
            label="ChatGPT tunnel",
            timeout=95,
        )
    state["app_started"] = start_app(api, app)
    save(api, current, active)


def restore(api, active, current=None):
    state = active.get("desktop")
    if not state:
        return
    backup = Path(active["backup"])
    for row in reversed(state["services"]):
        if not row["changed"]:
            continue
        path = Path(row["path"])
        expected = (
            row.get("rollback_sha256") or row["before_sha256"]
            if row.get("restored")
            else row.get("installed_sha256", row["before_sha256"])
        )
        actual = api.sha(path) if path.exists() else None
        published_before_checkpoint = (
            row.get("compatible_console_fallback")
            and not row.get("restored")
            and "installed_sha256" not in row
            and actual == row["rollback_sha256"]
        )
        if actual != expected and not published_before_checkpoint:
            raise RuntimeError("Desktop service changed after activation; recovery preserved")
        definition = plistlib.loads(path.read_bytes()) if path.exists() else None
        saved = None
        saved_bytes = None
        if row["existed"] and not row.get("restored"):
            saved, saved_bytes = _saved_service_rollback(backup, row)
        console_already_compatible = False
        if row.get("compatible_console_fallback"):
            rollback = plistlib.loads(saved_bytes) if saved_bytes is not None else definition
            _verify_console_rollback(api, rollback)
            console_already_compatible = definition == rollback
        migration = row.get("tunnel_profile")
        _restore_tunnel_profile(api, migration, backup, restored=row.get("restored", False))
        if not row.get("restored"):
            if not console_already_compatible:
                if state.get("app_mutating") or "kiros_expected" in state:
                    require_app_exchange(backup)
                stop(api, row["label"], path=path, definition=definition)
            _restore_tunnel_profile(api, migration, backup, write=True)
            if saved is not None:
                api.atomic(path, saved_bytes, saved.stat().st_mode & 0o777, exact_mode=True)
            else:
                path.unlink(missing_ok=True)
            row["restored"] = True
            if current is not None:
                save(api, current, active)
        if row["was_loaded"] and not job(
            api,
            row["label"],
            path=path,
            definition=(plistlib.loads(path.read_bytes()) if path.exists() else None),
        ):
            start(api, path)
        if row.get("compatible_console_fallback") and row["was_loaded"]:
            _wait_approval_console(api, path, rollback)
        if migration and migration.get("installing") and migration["rollback_candidate_fallback"]:
            api.report(
                "warn",
                "ChatGPT-Tunnel",
                detail="Kein vorhandener vorheriger Sender; Paketsender bleibt eingebunden. "
                "Tunnelbereitschaft nach Rückweg ist nicht geprüft.",
            )
    if "kiros_expected" in state:
        peer = SYSTEM_APPLICATIONS / "KirOS.app"
        prior = backup / "kiros.before.app"
        observed = system_app_files(peer)
        if prior.exists() or observed != state["kiros_before"]:
            if (prior.exists() and files(prior) != state["kiros_before"]) or (
                not prior.exists() and state["kiros_before"] is not None
            ):
                raise RuntimeError("KirOS backup changed; preserved")
            if observed is not None:
                if observed != state["kiros_expected"] or app_processes(peer, "KirOS"):
                    raise RuntimeError("KirOS changed or running; preserved")
                peer.rename(backup / "kiros.failed.app")
            if prior.exists():
                prior.rename(peer)
    if state.get("app_mutating"):
        app = Path(state["app"])
        previous = backup / "desktop.before.app"
        observed = files(app) if app.exists() else None
        before = state.get("app_before")
        # An interruption just after the intent checkpoint can precede the
        # first rename. The untouched old app is already the desired state.
        if not previous.exists() and observed == before:
            if state.get("app_was_running") and not app_processes(app):
                start_app(api, app)
            return
        if before is not None and not previous.exists():
            raise RuntimeError("Desktop app backup missing; recovery preserved")
        if previous.exists() and files(previous) != before:
            raise RuntimeError("Desktop app backup changed; recovery preserved")
        if app.exists():
            if observed != state.get("app_installed", state.get("app_expected")):
                raise RuntimeError("Desktop app changed after activation; recovery preserved")
            stop_app(app)
            app.rename(backup / "desktop.failed.app")
        if previous.exists():
            previous.rename(app)
        elif before is not None:
            raise RuntimeError("Desktop app backup missing; recovery preserved")
        if state.get("app_was_running"):
            start_app(api, app)
    elif state.get("app_stopping") and state.get("app_was_running"):
        app = Path(state["app"])
        if not app_processes(app):
            start_app(api, app)
