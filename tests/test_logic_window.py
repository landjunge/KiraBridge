"""Re-checking a project must preserve worker guards only for element reads."""

import pytest

from kirabridge.logic_control import Logic
from kirabridge.native_queries import native_arguments


async def test_repeated_project_guard_validates_and_rejects_restarted_worker():
    worker = 42

    async def read(operation, args):
        native_arguments(operation, args, 524288)
        if operation == "apps.list":
            return {
                "applications": [{"bundle_id": "com.apple.logic10", "pid": 7, "started_at": 123.25}]
            }
        if "element_token" in args:
            assert args["helper_pid"] == 42
            return {"children": [], "eof": True}
        assert "helper_pid" not in args and "worker_generation" not in args
        return {
            "application": {"active": True},
            "helper_pid": worker,
            "worker_generation": "a" * 36,
            "children": [
                {
                    "role": "AXWindow",
                    "subrole": "AXStandardWindow",
                    "title": "Session.logicx - Spuren",
                    "element_token": "a" * 32,
                }
            ],
        }

    logic = Logic(read, None, None, None, None)
    await logic.check()
    await logic.check()
    worker += 1
    with pytest.raises(ValueError, match="helper changed"):
        await logic.check()
