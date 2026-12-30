"""Standalone interop test. Uses synthetic HOME and an explicit TD checkout."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kirabridge.bridge_core.config import ThreadDeskConfig
from kirabridge.threaddesk_maintenance import ENV, participant, peer_environment
from kirabridge.threaddesk_manager import ThreadDeskManager


class MaintenancePeer(unittest.TestCase):
    def test_bad_binding(self):
        with patch.dict(os.environ, {ENV: ""}):
            with self.assertRaises(ValueError):
                peer_environment()
            with self.assertRaises(ValueError), participant():
                self.fail()
        with patch.dict(os.environ):
            os.environ.pop(ENV, None)
            self.assertEqual(peer_environment(), {})

    @unittest.skipUnless(os.environ.get("TEST_TD_SRC"), "requires TD test source")
    def test_real_stdio(self):
        from threaddesk.storage.maintenance import binding, capture

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = root / "synthetic"
            work.mkdir(mode=0o700)
            gate = root / "gate"
            gate.mkdir(mode=0o700)
            domain = binding(gate)
            marker = root / "started"
            code = """
import os, sys
from pathlib import Path
from threaddesk.storage.maintenance import ENV
from threaddesk.ui.mcp_stdio import serve
assert os.environ[ENV] == sys.argv[1]
assert Path(os.environ["THREADDESK_HOME"]).resolve() == Path.cwd()
Path(sys.argv[2]).touch()
serve()
"""
            cfg = ThreadDeskConfig(
                enabled=True,
                command=os.environ["TEST_TD_PYTHON"],
                args=["-B", "-c", code, domain, str(marker)],
                source_root=os.environ["TEST_TD_SRC"],
                workspace=str(work),
            )

            async def check():
                manager = ThreadDeskManager(
                    SimpleNamespace(threaddesk=cfg, state_path=root / "state")
                )
                try:
                    with capture(domain):
                        job = asyncio.create_task(manager.connect())
                        await asyncio.sleep(0.12)
                        self.assertFalse(marker.exists())
                        self.assertFalse(job.done())
                        self.assertEqual(list(work.iterdir()), [])
                    self.assertTrue(await asyncio.wait_for(job, 15))
                    self.assertIn("thread_manage", manager.available_tools)
                    self.assertTrue(marker.exists())
                    self.assertFalse(await manager.connect())
                    from kirabridge.bridge_core.models import BridgeError

                    other = root / "other"
                    other.mkdir(mode=0o700)
                    with patch.dict(os.environ, {ENV: binding(other)}):
                        with self.assertRaises(BridgeError):
                            await manager.connect()
                    self.assertFalse(await manager.connect())
                    await manager.close()
                    marker.unlink()
                    self.assertTrue(await manager.connect())
                    self.assertTrue(marker.exists())
                finally:
                    await manager.close()

            with patch.dict(os.environ, {ENV: domain}):
                asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
