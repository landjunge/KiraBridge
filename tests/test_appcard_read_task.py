"""A card read submitted as a task finishes instead of failing with state_conflict."""

from conftest import request, submit


async def test_card_search_submitted_as_a_task_completes(bridge):
    value = request("appcard.find", {"query": "", "limit": 1}, task_id="card-find")
    submit(bridge, value)
    task = bridge.store.claim("synthetic-worker", 30)
    bridge.tasks.owner = "synthetic-worker"
    await bridge.tasks._execute(task)

    done = bridge.store.get("card-find")
    assert (done["state"], done["error"]) == ("completed", None)
    assert done["started"] is not None
