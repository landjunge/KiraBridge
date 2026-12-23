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


async def test_window_sharing_overlay_and_real_dialog_are_distinguished():
    project = {
        "role": "AXWindow",
        "subrole": "AXStandardWindow",
        "title": "Session.logicx - Spuren",
        "element_token": "project",
    }
    overlay = {
        "role": "AXWindow",
        "subrole": "AXDialog",
        "title": "Window",
        "size": [52, 20],
        "focused": False,
        "element_token": "overlay",
    }
    root = [overlay, project]
    sharing = [{"role": "AXButton", "title": "WindowSharingSessionButton"}]

    async def read(operation, args):
        if operation == "apps.list":
            return {
                "applications": [{"bundle_id": "com.apple.logic10", "pid": 7, "started_at": 123.25}]
            }
        if "element_token" in args:
            return {"children": sharing if args["element_token"] == "overlay" else [], "eof": True}
        return {
            "application": {"active": True},
            "helper_pid": 42,
            "worker_generation": "g",
            "children": root,
            "eof": True,
        }

    logic = Logic(read, None, project["title"], None, None)
    await logic.check()
    root.append({**project, "title": "Other.logicx - Spuren"})
    with pytest.raises(ValueError, match="Other.logicx"):
        await logic.check()
    root.pop()
    sharing[0]["title"] = "Cancel"
    with pytest.raises(ValueError, match="dialog blocks control"):
        await logic.check()
