"""Exercise the close script with a pending dialog and changing window inventory."""

import asyncio
import json
import shutil
import subprocess
import unittest

from kirabridge.bridge_core.models import UncertainExecution
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport


@unittest.skipUnless(shutil.which("node"), "Node is needed to execute the native JS fixture")
class TerminalCloseConfirmation(unittest.IsolatedAsyncioTestCase):
    async def close(self, mode):
        transport = TerminalAppTransport(asyncio.Lock())
        calls = []

        async def native(source, *, mutation=False):
            calls.append(mutation)
            setup = """
                const mode = MODE;
                let ids = mode === 'only' ? [101] : mode === 'missing_target' ? [202] : [101, 202];
                let beforeClose = false;
                let closed = false;
                let busyReads = 0;
                function bounds(id) {
                    if (mode === 'missing_bounds') return null;
                    if (mode === 'invalid_bounds') return {x: 0, y: 0, width: NaN, height: 600};
                    const shared = mode === 'shared_surface'
                        || (mode === 'shared_late' && beforeClose);
                    const x = mode === 'negative_origin' ? -900 : 0;
                    const width = mode === 'bounds_changed' && beforeClose ? 801 : 800;
                    return {x: id === 101 || shared ? x : x + 900, y: -600, width, height: 600};
                }
                function tabs(id) {
                    function tty() {
                        const number = id === 101 || mode === 'duplicate_tty' ? '001' : '002';
                        return '/dev/ttys' + number;
                    }
                    function busy() {
                        busyReads++;
                        beforeClose = true;
                        return mode === 'busy' || (mode === 'busy_late' && busyReads > 1);
                    }
                    if (id === 202 && mode === 'peer_tab_removed' && !closed)
                        return [{tty}, {tty: () => '/dev/ttys003'}];
                    return id === 101 && mode === 'multi_tab' ? [{tty}, {tty}] : [{tty, busy}];
                }
                function closeTarget() {
                    if (['busy', 'busy_late'].includes(mode))
                        throw Error('Unexpected close of busy tab');
                    if (mode === 'multi_tab')
                        throw Error('Unexpected close of multi-tab window');
                    if (['shared_surface', 'shared_late', 'missing_bounds', 'invalid_bounds',
                         'bounds_changed', 'duplicate_tty', 'by_id_changed_tty'].includes(mode))
                        throw Error('Unexpected close of unconfirmed surface');
                    if (['closed', 'negative_origin', 'peer_tab_removed', 'by_id_required',
                         'post_unreadable'].includes(mode))
                        ids = [202];
                    if (mode === 'foreign_removed') ids = [];
                    if (mode === 'reparented') ids = [202, 303];
                    closed = true;
                }
                const targetWindow = {
                    id: () => 101, bounds: () => bounds(101), tabs: () => tabs(101),
                    close: () => {
                        if (mode === 'by_id_required') throw Error('Inventory reference closed');
                        closeTarget();
                    },
                };
                const liveTarget = {...targetWindow, close: closeTarget};
                const otherWindow = {
                    id: () => 202, bounds: () => bounds(202), tabs: () => tabs(202)
                };
                const newWindow = {
                    id: () => 303, bounds: () => bounds(303),
                    tabs: () => [{tty: () => '/dev/ttys001'}],
                };
                function windows() {
                    if (closed && mode === 'post_unreadable') throw Error('read failed');
                    const members = new Map([[101, targetWindow], [202, otherWindow],
                                             [303, newWindow]]);
                    return ids.map(id => members.get(id));
                }
                windows.byId = id => {
                    if (id !== 101 || !ids.includes(id)) throw Error('Unexpected window binding');
                    return mode === 'by_id_changed_tty'
                        ? {...liveTarget, tabs: () => [{tty: () => '/dev/ttys999'}]} : liveTarget;
                };
                function Application() {
                    return {running: () => true, windows};
                }
                const delay = () => {};
            """.replace("MODE", json.dumps(mode))
            completed = await asyncio.to_thread(
                subprocess.run,
                ["node", "-e", "console.log(eval(" + json.dumps(setup + source) + "))"],
                text=True,
                capture_output=True,
                check=True,
                timeout=5,
            )
            return json.loads(completed.stdout)

        transport.native = native
        try:
            return await transport.close_tab("terminal:101:ttys001")
        finally:
            self.assertEqual(calls, [True], "A close request must never be replayed")

    async def test_absent_target_and_preserved_other_window_confirm_close(self):
        result = await self.close("closed")
        self.assertIs(result["closed"], True)
        self.assertEqual(result["remaining"], 1)

    async def test_pending_confirmation_dialog_does_not_report_success(self):
        with self.assertRaises(UncertainExecution) as raised:
            await self.close("pending")
        self.assertEqual(raised.exception.code, "session_close_unconfirmed")

    async def test_removing_another_window_does_not_report_success(self):
        with self.assertRaises(UncertainExecution) as raised:
            await self.close("foreign_removed")
        self.assertEqual(raised.exception.code, "session_close_unconfirmed")

    async def test_only_window_is_preserved(self):
        result = await self.close("only")
        self.assertEqual(result["value"]["error"]["code"], "terminal_window_required")
        self.assertIs(result["evidence"]["side_effect_possible"], False)

    async def test_multi_tab_window_is_refused_before_close_attempt(self):
        result = await self.close("multi_tab")
        self.assertEqual(result["value"]["error"]["code"], "terminal_window_unsupported")
        self.assertIs(result["evidence"]["side_effect_possible"], False)

    async def test_busy_tab_is_refused_before_terminal_dialog(self):
        for mode in ("busy", "busy_late"):
            with self.subTest(mode=mode):
                result = await self.close(mode)
                self.assertEqual(result["value"]["error"]["code"], "session_busy")
                self.assertIs(result["evidence"]["side_effect_possible"], False)

    async def test_shared_or_unconfirmed_surface_is_refused_before_close(self):
        ambiguous = "Refusing to close a shared or ambiguous Terminal surface"
        for mode, reason in (
            ("shared_surface", ambiguous),
            ("shared_late", ambiguous),
            ("missing_bounds", "Close surface bounds are unavailable"),
            ("invalid_bounds", "Close surface bounds are unavailable"),
            ("bounds_changed", "Close target bounds changed"),
            ("duplicate_tty", "Close target TTY binding changed"),
            ("by_id_changed_tty", "Close target TTY binding changed"),
            ("missing_target", "Close target window no longer exists"),
        ):
            with self.subTest(mode=mode):
                result = await self.close(mode)
                self.assertEqual(reason, result["value"]["error"]["message"])
                self.assertIs(result["evidence"]["side_effect_possible"], False)

    async def test_negative_monitor_coordinates_allow_standalone_close(self):
        result = await self.close("negative_origin")
        self.assertIs(result["closed"], True)
        self.assertEqual(result["remaining"], 1)

    async def test_another_window_cannot_lose_a_tab_and_confirm_close(self):
        with self.assertRaises(UncertainExecution) as raised:
            await self.close("peer_tab_removed")
        self.assertEqual(raised.exception.code, "session_close_unconfirmed")

    async def test_missing_post_close_inventory_is_unknown(self):
        with self.assertRaises(UncertainExecution) as raised:
            await self.close("post_unreadable")
        self.assertEqual(raised.exception.code, "session_close_unconfirmed")

    async def test_close_uses_native_id_specifier_not_inventory_reference(self):
        result = await self.close("by_id_required")
        self.assertIs(result["closed"], True)

    async def test_target_tty_in_new_window_is_unknown(self):
        with self.assertRaises(UncertainExecution) as raised:
            await self.close("reparented")
        self.assertEqual(raised.exception.code, "session_close_unconfirmed")
