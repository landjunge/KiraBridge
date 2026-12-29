"""Offline installer transactions. No system service, real token or application."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import platform
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "profile_install", Path(__file__).parents[1] / "installer/install.py"
)
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


class ProfileBinding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(api, "run", return_value="[]"))
        self.enterContext(patch.object(api, "preflight_localdata_aux_services", return_value=None))
        self.enterContext(patch("secrets.token_urlsafe", return_value="fixture"))
        self.enterContext(patch.object(api, "sync_aux_services", return_value=([], [])))
        self.enterContext(patch.object(api, "_restart_owned_tunnel", return_value=None))

    def args(self):
        return SimpleNamespace(
            prefix=None,
            config=None,
            launcher=None,
            test_label=None,
            plist=self.home / "service",
            service="none",
            full_access=False,
            workspace=self.home / "workspace",
            desktop=False,
        )

    def install(self, letter, args=None):
        args = args or self.args()
        api.resolve_profile(args)
        api.private_dir(args.prefix)
        api.resolve_profile(args)
        release = args.prefix / "packages" / letter
        release.mkdir(parents=True, exist_ok=True)
        (release / "release.json").write_text(
            json.dumps({"version": "0.8.0", "commit": letter * 40})
        )
        api.activate(args, release)
        return args

    def test_fresh_repeat_update_rollback_update(self):
        args = self.install("a")
        self.assertEqual(args.prefix.parent.name, "KiraBridge")
        self.assertEqual(args.config.parent, args.prefix.parent / "config")
        db = api.state_file(args.config)
        self.assertEqual(db.parent, args.prefix.parent / "data")
        credentials = args.config.parent / "credentials.json"
        current = args.prefix / "current.json"
        first = current.read_bytes()
        original = args.config.read_bytes(), credentials.read_bytes()
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("pragma journal_mode=wal")
            conn.execute("create table retained(value)")
            conn.execute("insert into retained values(42)")
            conn.commit()
            inode = db.stat().st_ino
            self.install("a")
            self.assertEqual(current.read_bytes(), first)
            args = self.install("b")
            self.assertEqual(json.loads(current.read_bytes())["commit"], "b" * 40)
            api.resolve_profile(args)
            api.rollback(args)
            self.assertEqual(json.loads(current.read_bytes())["commit"], "a" * 40)
            self.assertIn("/packages/a/", args.launcher.read_text())
            self.install("b")
            self.assertIn("/packages/b/", args.launcher.read_text())
            self.assertEqual(original, (args.config.read_bytes(), credentials.read_bytes()))
            self.assertEqual(db.stat().st_ino, inode)
            self.assertEqual(conn.execute("select value from retained").fetchone(), (42,))
            self.assertEqual(list(self.home.rglob("bridge.sqlite3")), [db])

    def debian(self):
        root = self.home / ".config/kirabridge"
        args = self.args()
        args.config = root / "config.toml"
        args.prefix = root / "install"
        args.launcher = root / "bin/kirabridge"
        root.mkdir(parents=True)
        return self.install("a", args)

    def test_debian_existing_binding_and_conflicts(self):
        old = self.debian()
        args = self.args()
        api.resolve_profile(args)
        self.assertEqual(
            (args.prefix, args.config, args.launcher), (old.prefix, old.config, old.launcher)
        )
        other = self.home / ".local/share/kirabridge/install"
        args.prefix = other
        with self.assertRaises(RuntimeError):
            api.resolve_profile(args)
        self.assertFalse(other.exists())
        other.mkdir(parents=True)
        (other / "current.json").write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "Conflicting"):
            api.resolve_profile(self.args())

    def test_lost_config_and_redirected_state(self):
        args = self.debian()
        args.config.write_text(args.config.read_text().replace("/install/data", "/install/other"))
        with self.assertRaisesRegex(RuntimeError, "redirected"):
            api.resolve_profile(self.args())
        args.config.unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing"):
            api.resolve_profile(self.args())
        self.assertFalse(args.config.exists())

    def test_permission_and_owner_fail_closed(self):
        args = self.debian()
        credentials = args.config.parent / "credentials.json"
        credentials.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "Unsafe"):
            api.resolve_profile(self.args())
        self.assertEqual(credentials.stat().st_mode & 0o777, 0o644)
        credentials.chmod(0o600)
        with (
            patch.object(api.os, "getuid", return_value=os.getuid() + 1),
            self.assertRaisesRegex(RuntimeError, "Unsafe"),
        ):
            api.resolve_profile(self.args())

    def test_mac_aliases(self):
        with patch.object(api.sys, "platform", "darwin"):
            for name, old in (
                ("config", ".config/kirabridge"),
                ("runtime", ".local/share/kirabridge"),
            ):
                target = self.home / "KiraBridge/LocalData" / name
                target.mkdir(parents=True)
                alias = self.home / old
                alias.parent.mkdir(parents=True)
                alias.symlink_to(target)
            args = self.args()
            api.resolve_profile(args)
            self.assertEqual(args.prefix, target / "install")
            self.assertEqual(args.config, target.parent / "config/config.toml")
            alias.unlink()
            alias.symlink_to(target.parent)
            with self.assertRaises(RuntimeError):
                api.resolve_profile(self.args())

    def test_orphan_database_and_pending_family(self):
        database = self.home / ".local/share/kirabridge/bridge.sqlite3"
        database.parent.mkdir(parents=True)
        database.touch()
        with self.assertRaisesRegex(RuntimeError, "Unbound"):
            api.resolve_profile(self.args())
        self.assertFalse((database.parent / "install").exists())
        database.unlink()
        root = self.home / "Family"
        os.environ["KIRABRIDGE_FAMILY_HOME"] = str(root)
        tool = root / "KiraBridge"
        tool.mkdir(parents=True)
        manifest = tool / "tool.json"
        manifest.write_text('{"layout_state":"pending"}')
        args = self.args()
        api.resolve_profile(args)
        self.assertEqual(args.prefix, database.parent / "install")
        manifest.write_text('{"layout_state":"active"}')
        args = self.args()
        api.resolve_profile(args)
        self.assertEqual(args.prefix, tool / "program")

    def test_profile_command_is_read_only(self):
        old = self.debian()

        def profile(ref):
            output = io.StringIO()
            with (
                patch.object(
                    api.sys,
                    "argv",
                    [
                        "install.py",
                        "profile",
                        "--service",
                        "none",
                        "--plist",
                        str(old.plist),
                        "--ref",
                        ref,
                    ],
                ),
                contextlib.redirect_stdout(output),
            ):
                api._main()
            return Path(output.getvalue().strip())

        self.assertEqual(profile("a" * 40), old.prefix / "packages/a")
        candidate = profile("b" * 40)
        self.assertEqual(candidate, old.prefix / "packages" / ("b" * 40))
        self.assertFalse(candidate.exists())
        self.assertFalse((self.home / ".local").exists())

    @unittest.skipUnless(
        platform.system() == "Linux" and platform.machine() == "x86_64" and os.getuid() != 0,
        "Linux user bootstrap",
    )
    def test_shell_uses_real_preflight_before_staging(self):
        info = platform.freedesktop_os_release()
        if (info["ID"], info["VERSION_ID"]) not in {("debian", "13"), ("ubuntu", "24.04")}:
            self.skipTest("unsupported distribution")
        args = self.debian()
        root = Path(__file__).resolve().parents[1]
        bundle = self.home / "bundle"
        tools = self.home / "tools"
        tools.mkdir()
        (bundle / "installer").mkdir(parents=True)
        (bundle / "payload").mkdir()
        (bundle / "installer/install.py").write_bytes((root / "installer/install.py").read_bytes())
        (bundle / "installer/presentation.py").touch()
        uv = tools / "uv"
        uv.write_text("""#!/bin/sh
set -eu
if [ "$1" = --version ]; then echo "uv 0.11.6"; exit; fi
test "$1" = sync
echo "$3" >> "$HOME/trace"
mkdir -p "$3/.venv/bin"
cp "$HOME/tools/stub" "$3/.venv/bin/python3"
""")
        stub = tools / "stub"
        stub.write_text("""#!/bin/sh
set -eu
test "$3" = install
test "$4" = --release-root
test "$5" = "$(cat "$HOME/trace")"
touch "$5/release.json"
""")
        curl = tools / "curl"
        curl.write_text("#!/bin/sh\nexit 90\n")
        for tool in (uv, stub, curl):
            tool.chmod(0o700)
        script = bundle / "install.sh"
        script.write_text(
            (root / "scripts/release-install.sh")
            .read_text()
            .replace("@SOURCE@", "b" * 40)
            .replace("@PLATFORM@", "Linux-x86_64")
            .replace(
                "c9f7ca00a5e1c4f2a6dd96db91097bec5b76a53a483818e8ee746e9c7440547a",
                hashlib.sha256(uv.read_bytes()).hexdigest(),
            )
        )
        (bundle / "SHA256SUMS").write_text(
            hashlib.sha256(script.read_bytes()).hexdigest() + "  install.sh\n"
        )
        cmd = ["/bin/sh", str(script), "--yes", "--service", "none", "--unit", str(args.plist)]
        env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(self.home), "TMPDIR": str(self.home)}
        other = self.home / "wrong"
        result = subprocess.run(
            cmd + ["--prefix", str(other)], env=env, capture_output=True, timeout=10
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(other.exists())
        self.assertFalse((self.home / "trace").exists())
        for _ in range(2):
            subprocess.run(cmd, env=env, check=True, timeout=10, capture_output=True)
        self.assertEqual(
            (self.home / "trace").read_text().splitlines(),
            [str(args.prefix / "packages" / ("b" * 40))],
        )
        self.assertFalse((self.home / ".local").exists())

    def test_changed_launcher_is_preserved(self):
        old = self.debian()
        old.launcher.write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "Installed definition changed"):
            api.resolve_profile(self.args())
        self.assertEqual(old.launcher.read_text(), "changed")

    def test_historical_mac_backup_alias_and_containment(self):
        with (
            patch.object(api.sys, "platform", "darwin"),
            patch.object(api, "preflight_localdata_bridge_environment", return_value=None),
        ):
            target = self.home / "KiraBridge/LocalData/runtime"
            target.mkdir(parents=True)
            alias = self.home / ".local/share/kirabridge"
            alias.parent.mkdir(parents=True)
            alias.symlink_to(target)
            args = self.install("a")
            current = args.prefix / "current.json"
            record = json.loads(current.read_bytes())
            saved = Path(record["backup"])
            legacy = alias / saved.relative_to(target)
            record["backup"] = str(legacy)
            record["prefix"] = str(alias / "install")
            api.jwrite(current, record)
            original = current.read_bytes()
            api.resolve_profile(self.args())
            self.assertEqual(current.read_bytes(), original)
            link = saved.parent / "other"
            link.symlink_to(saved)
            for invalid in (
                legacy.parent / "other",
                legacy.parent / ".." / "backups" / saved.name,
                alias / "elsewhere" / saved.name,
            ):
                record["backup"] = str(invalid)
                api.jwrite(current, record)
                with self.assertRaises(RuntimeError):
                    api.resolve_profile(self.args())

    def test_wrapper_drift_cli_status_prepare_and_mutations(self):
        old = self.debian()
        old.launcher.write_text("changed")
        current = old.prefix / "current.json"
        original = current.read_bytes()
        candidate = self.home / "candidate"
        (candidate / ".venv/bin").mkdir(parents=True)
        (candidate / ".venv/bin/python").touch()
        (candidate / ".kirabridge-source").write_text("b" * 40)

        def invoke(action, *extra):
            out = io.StringIO()
            argv = ["install.py", action, "--service", "none", "--plist", str(old.plist), *extra]
            with (
                patch.object(api.sys, "argv", argv),
                patch.object(api.signal, "signal"),
                patch.object(api, "begin_presentation"),
                patch.object(api, "run", return_value=b"0.8.0"),
                contextlib.redirect_stdout(out),
            ):
                api._main()
            return out.getvalue()

        self.assertEqual(json.loads(invoke("status"))["commit"], "a" * 40)
        invoke("prepare", "--release-root", str(candidate))
        self.assertEqual(json.loads((candidate / "release.json").read_bytes())["commit"], "b" * 40)
        for action in ("install", "rollback", "profile"):
            with self.assertRaisesRegex(RuntimeError, "Installed definition changed"):
                invoke(action)
        self.assertEqual(old.launcher.read_text(), "changed")
        self.assertEqual(current.read_bytes(), original)
        changed = json.loads(original)
        changed["installed_plist_sha256"] = "0" * 64
        old.plist.write_text("changed service")
        api.jwrite(current, changed)
        for action in ("status", "prepare"):
            with self.assertRaisesRegex(RuntimeError, "Installed definition changed"):
                invoke(action)
        current.write_bytes(original)
        old.launcher.unlink()
        old.launcher.symlink_to(current)
        with self.assertRaisesRegex(RuntimeError, "Symlink"):
            invoke("status")
