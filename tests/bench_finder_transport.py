"""Loopback HTTP. Use pytest -s, FINDER_GROUP=1 or 20, FINDER_REPORT=<new file>."""

# ruff: noqa: F811
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from test_appcard_run import finder_card
from test_finder_transport import finder_http, getter, http_bridge  # noqa: F401

from kirabridge.appcards import advice, library, package, schema


async def test_loopback(finder_http, tmp_path, monkeypatch):
    send, bridge, target, calls = finder_http
    group = int(os.environ.get("FINDER_GROUP", "1"))
    assert group in (1, 20)

    # Force the optional experience binding path even without a paired Atlas.
    def desktop(item, doc):
        action = doc["action"]
        routes = {r["id"]: schema.action_digest(item["card"], action, r) for r in action["routes"]}
        return {"source": {"routes": routes}, "binding": "a" * 64}

    monkeypatch.setattr(advice, "implementation", lambda: SimpleNamespace(desktop=desktop))
    wheel = tmp_path / "bundled"
    wheel.mkdir()
    manifest = []
    for i in range(100):
        card = {**finder_card(), "id": f"macos.fixture{i}"}
        data = package.build(card)
        name = f"{card['id']}-1.kbcard"
        (wheel / name).write_bytes(data)
        manifest.append(f"{schema.digest(data)}  {name}\n")
    (wheel / "SHA256SUMS").write_text("".join(manifest))
    monkeypatch.setattr(library, "_BUNDLED", wheel)
    records = []
    for run in range(6):
        reads = [getter(20 * run + i, target) for i in range(20)]
        t = time.time_ns()
        for i in range(0, 20, group):
            part = reads[i : i + group]
            sent = time.time_ns()
            reply = await send(part)
            end = time.time_ns()
            results = reply.get("results", [reply])
            assert [r["id"] for r in results] == [r["task_id"] for r in part], str(reply)[:500]
            assert all(r["state"] == "completed" and r["result"]["success"] for r in results)
            for req, handoff in zip(part, send.handoffs[-len(part) :], strict=True):
                row = bridge.store.db.execute(
                    "select created,accepted,started,finished from tasks where id=?",
                    (req["task_id"],),
                ).fetchone()
                records.append(
                    dict(
                        run=run,
                        offset=len(records) % 20,
                        group=group,
                        start=t,
                        sent=sent,
                        ingress=send.ingress,
                        created=round(row[0] * 1e9),
                        accepted=round(row[1] * 1e9),
                        running=round(row[2] * 1e9),
                        handoff=handoff,
                        finished=round(row[3] * 1e9),
                        end=end,
                    )
                )
    assert len(calls) == 120
    assert all(
        r["sent"]
        <= r["ingress"]
        <= r["created"]
        <= r["accepted"]
        <= r["running"]
        <= r["handoff"]
        <= r["finished"]
        <= r["end"]
        for r in records
    )
    with Path(os.environ["FINDER_REPORT"]).open("x") as f:  # noqa: ASYNC230
        json.dump(records, f)
