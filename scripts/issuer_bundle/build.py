"""Offline-only. Invoke with a private CPython 3.11 containing PyInstaller and Bridge deps."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(work, allpass):
    if os.geteuid() == 0 or sys.platform != "darwin" or sys.version_info[:2] != (3, 11):
        raise SystemExit("Use unprivileged macOS Python 3.11")
    os.umask(0o077)
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chdir(work)
    inputs = work / "inputs"
    source = HERE.parents[1] / "src/kirabridge"
    # Stage only the issuer's import closure. In particular leave out CLI dispatch,
    # setup/pairing helpers and network adapter registration from agent_manager.
    modules = """
        __init__ release_versions private_files paths openrouter_models
        bridge_core.__init__ bridge_core.models bridge_core.config
        capability_routing.__init__ capability_routing.router
        model_router.__init__ model_router.credentials model_router.providers
        model_router.router model_router.failover roles workplan_visible
        workplan_claude workplan_qwen workplan_grok workplan_opencode_service
        cli_adapters.__init__ cli_adapters.contract cli_adapters._legacy_readiness
        file_transfer.__init__ file_transfer.models system_operations operations
        permissions task_manager.__init__ task_manager.store diagnostic_retention
        security_manager.__init__ agent_manager.issuer_operator agent_manager.worker_issuer
    """
    for module in modules.split():
        name = module.replace(".", "/") + ".py"
        dest = inputs / "kirabridge" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)
    (inputs / "kirabridge/agent_manager/__init__.py").touch()
    shutil.copyfile(source / "release-versions.json", inputs / "kirabridge/release-versions.json")
    cap = inputs / "protected_executor"
    cap.mkdir()
    for name in ("__init__.py", "contracts.py", "cap1.py"):
        shutil.copyfile(allpass / "protected_executor" / name, cap / name)
    shutil.copyfile(HERE / "entry.py", inputs / "entry.py")
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "PyInstaller",
            "--onedir",
            "--noupx",
            "--log-level=WARN",
            "--name",
            "operator",
            "--distpath",
            str(work / "dist"),
            "--paths",
            str(inputs),
            "--add-data",
            str(inputs / "kirabridge/release-versions.json") + ":kirabridge",
            *(
                arg
                for name in (
                    "numpy",
                    "PIL",
                    "pytest",
                    "setuptools",
                    "mcp",
                    "httpx",
                    "IPython",
                    "protected_executor.installed_issuer",
                )
                for arg in ("--exclude-module", name)
            ),
            str(inputs / "entry.py"),
        ],
        env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")},
        check=True,
    )
    package = work / "bundle"
    package.mkdir()
    (work / "dist/operator").rename(package / "runtime")
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--force",
            "--sign",
            "-",
            str(package / "runtime/_internal/Python.framework"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "/usr/bin/clang",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            str(HERE / "issue.c"),
            "-o",
            str(package / "issue"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--force",
            "--sign",
            "-",
            "--options",
            "runtime",
            str(package / "issue"),
        ],
        check=True,
    )
    subprocess.run([package / "runtime/operator", "--offline-import-check"], check=True, env={})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("allpass", type=Path)
    args = parser.parse_args()
    build(args.work.resolve(), args.allpass.resolve())
