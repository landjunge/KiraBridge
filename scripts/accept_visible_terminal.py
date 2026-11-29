"""Real Intel/arm macOS acceptance restricted to windows this test opens itself."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import re
import shlex
import uuid
from pathlib import Path

import kirabridge
from kirabridge.bridge_core.bridge import INPUTS, Bridge
from kirabridge.bridge_core.config import Config, PrincipalConfig
from kirabridge.bridge_core.models import TaskRequest
from kirabridge.discovery import live
from kirabridge.platform_adapters.macos.system_identity import installed_source_commit
from kirabridge.platform_adapters.macos.terminal_window import (
    TerminalWindowProof,
    detach_focus_observation,
    logical_windows,
)

PILOT_SCHEMA = "kirabridge.visible-terminal-pilot.v1"


def require_pilot(condition, message):
    if not condition:
        raise RuntimeError(message)


def pilot_task_failure(task):
    error = task.get("error") or {}
    observations = task.get("evidence") or {}
    provider = observations.get("provider_error") or {}
    if not error and not provider:
        return {}
    values = {"code": error.get("code"), "cause_code": provider.get("cause_code")}
    failure = {
        key: value
        for key, value in values.items()
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", value)
    }
    if detach := detach_focus_observation(provider.get("window_observation")):
        failure["detach_focus"] = detach
    submission = provider.get("command_submission")
    if submission in ("not_requested", "confirmed", "unknown"):
        failure["command_submission"] = submission
    for key in ("terminal_input_attempted", "automatic_retry"):
        if type(observations.get(key)) is bool:
            failure[key] = observations[key]
    if failure.get("cause_code") == "KeyError":
        message = provider.get("cause_message")
        field = re.fullmatch(r"'([a-z_]{1,80})'", message) if isinstance(message, str) else None
        if field:
            failure["cause_field"] = field[1]
    return failure


async def pilot_inventory(transport, *, owner=None):
    logical = logical_windows(await transport.window_inventory())
    observer = TerminalWindowProof(transport, transport.system_transport, "local")
    await observer.application()
    visible_ids = []
    if observer.app is not None:
        require_pilot(
            owner is None or (observer.app["pid"], observer.app["started_at"]) == owner,
            "Terminal owner generation changed during independent observation",
        )
        cg = await observer.page(
            "windows.list",
            {
                "owner_pid": observer.app["pid"],
                "expected_start": f"{observer.app['started_at']:.6f}",
                "include_titles": False,
                "include_ax": False,
                "limit": 100,
            },
            "windows",
        )
        visible_ids = sorted(row["window_id"] for row in cg["windows"] if row["layer"] == 0)
    else:
        require_pilot(not logical, "Terminal application and window inventory disagree")
    return {"logical_windows": logical, "onscreen_cg_ids": visible_ids}


async def pilot_visible_readback(transport, opened, row, marker, command_tty):
    pane = row["pane_id"]
    surface = await transport.native(
        transport.created_tab_guard(opened, require_tag=True)
        + transport.native_focus_check(pane)
        + """
        checkFocus();
        const bounds=targetWindow.bounds();
        JSON.stringify({window_id:targetWindow.id(), tty:tab.tty(),
         owner_pid:Application('System Events').processes.byName('Terminal').unixId(),
         title:targetWindow.name(),
         bounds:{x:bounds.x,y:bounds.y,width:bounds.width,height:bounds.height}});
        """
    )
    physical = await transport.prove_existing_target(row, surface, principal="local")
    screen = await transport.read(pane)
    confirmed = await transport.native(
        transport.created_tab_guard(opened, require_tag=True)
        + transport.native_focus_check(pane)
        + transport.native_window_surface_guard(physical)
        + transport.native_screen_guard(screen)
        + "\ncheckFocus(); JSON.stringify({confirmed:true});"
    )
    require_pilot(
        confirmed.get("confirmed") is True, "Independent screen binding was not confirmed"
    )
    return {
        "window_id": physical["terminal_window_id"],
        "cg_window_id": physical["cg_window_id"],
        "owner_pid": physical["owner_pid"],
        "owner_start": f"{physical['application_start']:.6f}",
        "tty": physical["tty"],
        "command_tty": command_tty,
        "frontmost": True,
        "on_screen": True,
        "marker": marker,
        "marker_lines": screen.splitlines().count(marker),
        "screen_sha256": hashlib.sha256(screen.encode()).hexdigest(),
    }


async def pilot_cleanup(bridge, opened, row, identity, workspace, evidence):
    transport = bridge.sessions.terminal_app
    pane, pid = row["pane_id"], row["expected_pid"]
    live = await bridge.sessions.selected("local", pane, pid)
    require_pilot(
        await bridge.visible_terminal.suitable("local", live)
        and await transport.process_working_directory(pid, expected_identity=identity)
        == str(workspace),
        "Owned shell no longer confirmed idle in its private workspace; preserved",
    )
    screen = await transport.read(pane)
    closed = await transport.native(
        transport.created_tab_guard(opened, require_tag=True)
        + "\n{"
        + transport.native_identity_guard({pid: identity})
        + "\n}"
        + transport.native_screen_guard(screen)
        + """
        if(tab.busy()) throw Error('Owned shell remains busy; preserve');
        const windowId=targetWindow.id(), tty=tab.tty();
        targetWindow.close(); JSON.stringify({close_sent:true,window_id:windowId,tty:tty});
        """,
        mutation=True,
    )
    cleanup = evidence["cleanup"] = {"request": closed, "tested_shell_pid": pid}
    require_pilot(
        closed == {"close_sent": True, "window_id": opened["window_id"], "tty": opened["tty"]},
        "Owned-window close receipt is unconfirmed",
    )
    async with asyncio.timeout(10):
        while True:  # noqa: ASYNC110 -- bounded independent close/readback
            after = await pilot_inventory(
                transport,
                owner=(opened["app_pid"], opened["physical_window"]["app"]["started_at"]),
            )
            shell_gone = pid not in await transport.process_ids()
            cleanup.update(after=after, shell_pid_absent=shell_gone)
            if (
                shell_gone
                and opened["physical_window"]["cg_window_id"] not in after["onscreen_cg_ids"]
                and all(
                    window != opened["window_id"] and opened["tty"] not in ttys
                    for window, ttys in after["logical_windows"]
                )
            ):
                return
            await asyncio.sleep(0.2)


async def accept_pilot(root, expected_package_root, expected_source_commit):
    package = Path(kirabridge.__file__).resolve()
    require_pilot(platform.system() == "Darwin", "Actual macOS required")
    require_pilot(
        package.is_relative_to(expected_package_root.resolve())
        and installed_source_commit(package) == expected_source_commit,
        "Imported package does not match the approved installed release",
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    workspace = root / "workspace"
    workspace.mkdir(mode=0o700)
    run_id = uuid.uuid4().hex
    marker = "KB_VISIBLE_PILOT_" + run_id
    task_id = "visible-pilot-" + run_id
    tty_file = workspace / "command-tty.txt"
    evidence = {
        "schema": PILOT_SCHEMA,
        "scope": "isolated",
        "source_commit": expected_source_commit,
        "version": kirabridge.__version__,
        "os": "darwin",
        "os_version": platform.mac_ver()[0],
        "architecture": platform.machine(),
        "run_id": run_id,
        "status": "incomplete",
        "open_calls": 0,
        "stage": "preflight",
    }

    def checkpoint():
        target = root / "evidence.json"
        pending = root / ".evidence.tmp"
        pending.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        pending.replace(target)

    checkpoint()
    bridge = Bridge(
        Config(
            data_dir=str(root / "state"),
            principals={
                "local": PrincipalConfig(
                    capabilities=[
                        "terminal.execute",
                        "session.open",
                        "session.inspect",
                        "session.input",
                        "task.read",
                    ],
                    roots=[str(workspace)],
                    terminal_roots=[str(workspace)],
                    executables=["/bin/zsh"],
                    approval_mode="automatic",
                )
            },
        )
    )
    transport = bridge.sessions.terminal_app
    original_catalog, original_open, original_ended = (
        transport.catalog,
        transport.open,
        transport.ended_windows,
    )
    opened = owned = identity = None

    async def open_once(command, **options):
        nonlocal opened
        evidence["stage"] = "native_open"
        evidence["open_calls"] += 1
        checkpoint()
        require_pilot(evidence["open_calls"] == 1, "Pilot permits one native open attempt")
        prior_callback = options.get("on_created")

        async def observed_creation(receipt):
            evidence["native_open_return"] = {
                key: receipt.get(key)
                for key in ("opened", "window_id", "tty", "app_pid", "creation_bound")
            }
            checkpoint()
            if prior_callback is not None:
                await prior_callback(receipt)

        options["on_created"] = observed_creation
        result = await original_open(command, **options)
        require_pilot(
            result.get("separate_window") is True
            and result.get("tagged") is True
            and all(
                window != result["window_id"] and result["tty"] not in ttys
                for window, ttys in evidence["before"]["logical_windows"]
            )
            and result["physical_window"]["cg_window_id"]
            not in evidence["before"]["onscreen_cg_ids"],
            "New standalone native window identity was not proven",
        )
        opened = result
        evidence["native_open_verified"] = {
            "window_id": result["window_id"],
            "tty": result["tty"],
            "cg_window_id": result["physical_window"]["cg_window_id"],
        }
        checkpoint()
        return result

    async def catalog_owned():
        nonlocal owned, identity
        if opened is None:
            return []
        matches = [row for row in await original_catalog() if row["tty"] == opened["tty"]]
        if not matches:
            return []
        require_pilot(
            len(matches) == 1
            and matches[0]["window_id"] == opened["window_id"]
            and matches[0]["tab_count"] == 1
            and not matches[0]["identity_ambiguous"]
            and matches[0]["process_owner_verified"] is True,
            "Pilot window or TTY is ambiguous",
        )
        row = matches[0]
        require_pilot(
            row.get("controlled_shell") is True, "Native controlled-shell tag was not observed"
        )
        if owned is None:
            identity = await transport.process_identity(row["expected_pid"], detailed=True)
            owned = row
            evidence["window"] = {
                "pane_id": row["pane_id"],
                "tty": row["tty"],
                "window_id": row["window_id"],
                "shell_pid": row["expected_pid"],
                "owner_pid": opened["app_pid"],
                "tab_count": 1,
                "separate": True,
                "cg_window_id": opened["physical_window"]["cg_window_id"],
                "owner_start": f"{opened['physical_window']['app']['started_at']:.6f}",
            }
            checkpoint()
        require_pilot(owned["expected_pid"] == row["expected_pid"], "Pilot shell PID changed")
        return [row]

    async def owned_ended_windows(window_ids):
        if opened and opened["window_id"] in window_ids:
            return await original_ended([opened["window_id"]])
        return set()

    transport.catalog, transport.open, transport.ended_windows = (
        catalog_owned,
        open_once,
        owned_ended_windows,
    )
    try:
        async with bridge:
            settled = False
            try:
                before = evidence["before"] = await pilot_inventory(transport)
                require_pilot(
                    not before["logical_windows"] or before["onscreen_cg_ids"],
                    "Existing Terminal windows are outside the observable desktop",
                )
                argv = [
                    "/bin/zsh",
                    "-f",
                    "-c",
                    'set -e; /usr/bin/tty > "$1"; /usr/bin/printf "\\n%s\\n" "$2"',
                    "visible-pilot",
                    str(tty_file),
                    marker,
                ]
                request = TaskRequest(
                    task_id=task_id,
                    idempotency_key=task_id,
                    operation="terminal.visible",
                    arguments={
                        "cwd": str(workspace),
                        "argv": argv,
                        "timeout": 25,
                        "create_if_needed": True,
                    },
                )
                evidence["stage"] = "task_dispatch"
                bridge.prepare("local", request)
                task = await bridge.tasks.wait("local", task_id, 45)
                settled = task["state"] in {"completed", "failed", "cancelled", "blocked"}
                result = task.get("result") or {}
                evidence["exit"] = {
                    key: result.get(key)
                    for key in (
                        "pane_id",
                        "expected_pid",
                        "tty",
                        "exit_code",
                        "execution_route",
                        "success",
                    )
                }
                evidence["exit"].update(
                    state=task["state"],
                    task_id=task["id"],
                    operation=task["operation"],
                    target_route=result.get("terminal_target", {}).get("route"),
                )
                if failure := pilot_task_failure(task):
                    evidence["task_failure"] = failure
                checkpoint()
                require_pilot(
                    task["state"] == "completed"
                    and result.get("exit_code") == 0
                    and result.get("success") is True
                    and opened
                    and owned
                    and result.get("terminal_target", {}).get("route")
                    == "new_controlled_visible_shell"
                    and (result.get("pane_id"), result.get("expected_pid"), result.get("tty"))
                    == (owned["pane_id"], owned["expected_pid"], owned["tty"]),
                    "Exact isolated visible command completion unproven",
                )
                evidence["stage"] = "visible_readback"
                observed = await pilot_visible_readback(
                    transport, opened, owned, marker, tty_file.read_text().removesuffix("\n")
                )
                evidence["readback"] = observed
                require_pilot(
                    observed["marker_lines"] == 1
                    and observed["tty"] == observed["command_tty"] == owned["tty"]
                    and observed["cg_window_id"] == opened["physical_window"]["cg_window_id"],
                    "Independent Terminal screen, window or command TTY evidence differs",
                )
                checkpoint()
                # Leave the observed result available for the on-site operator to see.
                await asyncio.sleep(5)
            finally:
                if opened and owned and identity:
                    if settled:
                        await pilot_cleanup(bridge, opened, owned, identity, workspace, evidence)
                    else:
                        evidence["cleanup"] = {"preserved": "task_outcome_unconfirmed"}
        evidence["status"] = "complete"
        evidence["stage"] = "complete"
    except Exception as exc:
        evidence["error"] = {
            "type": type(exc).__name__,
            "code": getattr(exc, "code", None) or evidence.get("task_failure", {}).get("code"),
        }
        raise
    finally:
        checkpoint()
    print(root / "evidence.json")


async def accept(root, expected_package_root=None):
    package_path = Path(kirabridge.__file__).resolve()
    if expected_package_root is not None:
        assert package_path.is_relative_to(expected_package_root.resolve())
    if platform.system() != "Darwin":
        raise RuntimeError("Actual macOS required")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    workspace = root / "workspace"
    workspace.mkdir()
    config = Config(
        data_dir=str(root / "state"),
        concurrency=2,
        principals={
            "chatgpt": PrincipalConfig(
                capabilities=[
                    *INPUTS,
                    "session.inspect",
                    "bridge.health",
                    "task.read",
                    "task.cancel",
                    "agent.inspect",
                ],
                roots=[str(workspace)],
                terminal_roots=[str(workspace)],
                allow_any_executable=True,
                approval_mode="automatic",
                permission_level="full",
            )
        },
    )
    bridge = Bridge(config)
    transport = bridge.sessions.terminal_app
    original_catalog, original_open = transport.catalog, transport.open
    owned = set()
    evidence = {
        "platform": platform.platform(),
        "package": str(package_path),
        "version": kirabridge.__version__,
        "scope": "only freshly test-owned Terminal.app windows",
        "production_modified": False,
        "checks": [],
    }

    async def catalog():
        return [row for row in await original_catalog() if row["tty"] in owned]

    async def opened(command):
        result = await original_open(command)
        owned.add(result["tty"])
        return result

    # Filtering narrows the real observation, never fabricates a handle or idle proof.
    transport.catalog, transport.open = catalog, opened

    async def submit(identifier, argv, **extra):
        task = TaskRequest(
            task_id=identifier,
            idempotency_key=identifier,
            operation="terminal.visible",
            arguments={"cwd": str(workspace), "argv": argv, "timeout": 30, **extra},
        )
        bridge.prepare("chatgpt", task)
        return task

    async def finished(task):
        result = await bridge.tasks.wait("chatgpt", task.task_id, 40)
        if result["state"] != "completed":
            raise RuntimeError(
                json.dumps(
                    {
                        "id": result["id"],
                        "state": result["state"],
                        "error": result.get("error"),
                        "result": result.get("result"),
                    }
                )
            )
        return result["result"]

    original_execute = bridge.visible_terminal.execute

    async def traced_execute(*args, **kwargs):
        try:
            return await original_execute(*args, **kwargs)
        except Exception as exc:
            evidence["last_execution_error"] = {
                "code": getattr(exc, "code", "unknown"),
                "message": str(exc),
            }
            raise

    bridge.visible_terminal.execute = traced_execute
    try:
        async with bridge:
            first = await submit(
                "visible-first",
                [
                    "/bin/zsh",
                    "-f",
                    "-c",
                    "/usr/bin/tty > "
                    + shlex.quote(str(workspace / "tty-proof"))
                    + "; /usr/bin/printf VISIBLE_FIRST_OK",
                ],
            )
            result = await finished(first)
            assert (workspace / "tty-proof").read_text().strip() == result["tty"]
            evidence["checks"].append(
                "opens separate real visible window; command inherits its exact TTY"
            )
            first_handle = (result["pane_id"], result["expected_pid"])
            # Observe prompt redraw after the exit receipt before asserting reuse.
            async with asyncio.timeout(15):
                while True:  # noqa: ASYNC110 -- bounded real UI observation
                    current = await bridge.sessions.selected("chatgpt", *first_handle)
                    if await bridge.visible_terminal.suitable("chatgpt", current):
                        break
                    text = await transport.read(current["pane_id"])
                    evidence["last_owned_shell_probe"] = {
                        "busy": current["busy"],
                        "process_names": [p["name"] for p in current["processes"]],
                        "tail": repr(text[-180:]),
                        "controls": sorted({ord(c) for c in text if ord(c) < 32 and c != "\n"}),
                    }
                    await asyncio.sleep(0.1)
            second = await submit("visible-second", ["/usr/bin/printf", "VISIBLE_SECOND_OK"])
            again = await finished(second)
            assert (again["pane_id"], again["expected_pid"]) == first_handle
            evidence["checks"].append(
                "reuses confirmed existing idle shell; no stale saved binding"
            )
            before = (await live(bridge, "chatgpt"))["revision"]
            # A long, harmless command in our own window must remain uninterrupted.
            busy = await submit("visible-busy", ["/bin/sleep", "12"])
            async with asyncio.timeout(10):
                while not any(row["busy"] for row in await catalog()):  # noqa: ASYNC110 -- bounded real UI observation
                    await asyncio.sleep(0.05)
            concurrent = await submit(
                "visible-concurrent", ["/usr/bin/printf", "SEPARATE_WINDOW_OK"]
            )
            separate = await finished(concurrent)
            assert separate["pane_id"] != first_handle[0]
            assert len(owned) == 2
            evidence["checks"].append("busy running window preserved; separate visible window used")
            await finished(busy)
            after = (await live(bridge, "chatgpt"))["revision"]
            assert after != before
            evidence["checks"].append(
                "fresh discovery revision changes with actual visible sessions"
            )
            stale = await submit(
                "visible-stale",
                ["/usr/bin/printf", "MUST_NOT_RUN"],
                pane_id=first_handle[0],
                expected_pid=first_handle[1] + 100000,
            )
            rejected = await bridge.tasks.wait("chatgpt", stale.task_id, 10)
            assert rejected["state"] == "failed"
            evidence["checks"].append("stale PID rejected before input; no alternate fallback")
            evidence["version"] = bridge.runtime["version"]
            evidence["passed"] = True
    except Exception as exc:
        evidence["error"] = str(exc)
        raise
    finally:
        evidence["test_window_ttys"] = sorted(owned)
        for row in await catalog() if owned else []:
            try:
                await transport.native(
                    transport.native_target(row["pane_id"])
                    + "\nif(tab.busy()) throw Error('Test still busy; preserve');"
                    + "\nif(wins[0].tabs().length!==1) throw Error('Other tabs; preserve');"
                    + "\nwins[0].close(); JSON.stringify({closed:true});",
                    mutation=True,
                )
            except Exception:
                evidence.setdefault("cleanup_preserved", []).append(row["pane_id"])
        (root / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--expected-package-root", type=Path)
    parser.add_argument(
        "--pilot", action="store_true", help="One exact isolated visible Terminal workflow"
    )
    parser.add_argument(
        "--expected-source-commit", help="Full approved installed source commit for --pilot"
    )
    opts = parser.parse_args()
    if opts.pilot:
        if not opts.expected_package_root or not re.fullmatch(
            r"[a-f0-9]{40}", opts.expected_source_commit or ""
        ):
            parser.error(
                "--pilot requires --expected-package-root and a full --expected-source-commit"
            )
        asyncio.run(
            accept_pilot(
                opts.root.resolve(), opts.expected_package_root, opts.expected_source_commit
            )
        )
    else:
        if opts.expected_source_commit:
            parser.error("--expected-source-commit requires --pilot")
        asyncio.run(accept(opts.root.resolve(), opts.expected_package_root))
