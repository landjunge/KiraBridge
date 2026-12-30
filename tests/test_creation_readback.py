"""One write, independent confirmation and continuation, without live applications."""

import json
import os
from types import SimpleNamespace

import pytest

from kirabridge.appcards import execute, finder, optimal
from kirabridge.filesystem_manager import PathScope
from kirabridge.mcp_gateway import card_workflow as flow


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "ambiguous",
        "symlink",
        "hardlink",
        "excluded",
        "replaced",
        "content",
        "missing",
        "wrong_name",
    ],
)
def test_scoped_duplicate(tmp_path, fault):
    source = tmp_path / "a.txt"
    source.write_bytes(b"fixture")
    target = tmp_path / "a Kopie.txt"
    scope = PathScope([str(tmp_path)], excluded=[str(target)] if fault == "excluded" else [])
    verify = finder.duplicate_observer(str(source), scope)
    if fault == "symlink":
        target.symlink_to(source)
    elif fault == "hardlink":
        os.link(source, target)
    elif fault != "missing":
        target.write_bytes(b"changed" if fault == "content" else b"fixture")
    if fault == "ambiguous":
        (tmp_path / "other").write_bytes(b"fixture")
    if fault == "replaced":
        source.unlink()
        source.write_bytes(b"fixture")
    answer = {"name": "wrong" if fault == "wrong_name" else target.name}
    assert verify({"value": answer}) is (fault is None)


def action(name, cmd, cls, params, effect="write", prop=None):
    route = dict(kind="apple_event", command=cmd, **{"class": cls})
    if prop:
        route["property"] = prop
    return dict(
        id=name, effect=effect, params={k: {"type": v} for k, v in params.items()}, routes=[route]
    )


@pytest.mark.parametrize(
    "app,count,index,fault",
    [
        ("finder", 37, 22, None),
        ("finder", 37, 22, "mismatch"),
        ("Notes", 42, 4, None),
        ("Notes", 42, 4, "wrong_id"),
        ("Notes", 42, 4, "wrong_folder"),
        ("Notes", 42, 4, "wrong_body"),
        ("Notes", 42, 4, "ref_changed"),
        ("Notes", 42, 4, "denied"),
        ("Notes", 42, 4, "missing_reader"),
        ("Notes", 42, 4, "truncated"),
    ],
)
async def test_order_continues_only_after_readback(
    bridge, tmp_path, monkeypatch, app, count, index, fault
):
    source = tmp_path / "workspace" / "sample.txt"
    source.write_text("original")
    note = app == "Notes"
    obj = {"object": "app_object"}
    subject = (
        action("script.make.note", "make", "note", {"container": "app_object", "body": "text"})
        if note
        else action("script.duplicate", "duplicate", "file", obj)
    )
    cls = "note" if note else "file"
    readers = [
        action(f"get.{cls}.{prop}", "get", cls, obj, "read", prop)
        for prop in ("id", "container", "body", "name")
    ]
    if fault == "missing_reader":
        readers.pop(2)
    card = {"app": {"id": "com.apple." + app}, "actions": [subject, *readers]}
    package = "a" * 64
    monkeypatch.setattr(execute.runtime, "find", lambda _: {"card": card, "sha256": package})
    params = (
        {"body": "<div><h1>Test</h1></div>", "container": "F"} if note else {"object": str(source)}
    )
    steps = [
        dict(
            task_id=f"step{i}",
            idempotency_key=f"key{i}",
            action_id=subject["id"] if i == index else readers[-1]["id"],
            params=params if i == index else {"object": "N" if note else str(source)},
        )
        for i in range(count)
    ]
    order = flow.CardOrder(card_id="macos.com.apple." + app, package_sha256=package, steps=steps)
    writes = []
    calls = []
    reads = []

    def dispatch(plan):
        writes.append(plan["action"]["id"])
        if not note:
            source.with_name("copy.txt").write_text("mismatch" if fault else "original")
            return dict(success=True, value=None)
        return dict(
            success=True,
            value={"id": "N"},
            ref="kbref:"
            + json.dumps([{"class": "note", "id": "X" if fault == "ref_changed" else "N"}]),
        )

    def read(plan, op, values):
        assert op == "get" and values["object"] == "N"
        prop = values["property"]
        reads.append(prop)
        if fault == "denied":
            return None
        value = {
            "id": {"id": "X" if fault == "wrong_id" else "N"},
            "container": {"id": "X" if fault == "wrong_folder" else "F"},
            "body": '<div><b><span style="font-size: 24px">Test</span></b></div>\n'
            if fault != "wrong_body"
            else "PRIVATE",
        }[prop]
        return SimpleNamespace(
            status="ok", data={"value": value, "truncated": fault == "truncated"}
        )

    monkeypatch.setattr(execute, "dispatch", dispatch)
    monkeypatch.setattr(optimal, "one", read)
    monkeypatch.setattr(optimal, "resolve_targets", lambda _: None)
    policy = bridge.config.principals["local"]
    policy.capabilities.append("accessibility.action")
    policy.approval_mode = "automatic"
    plan = dict(
        action=subject,
        card=card,
        values=params,
        targets={},
        scope=PathScope([str(source.parent)]),
        route=subject["routes"][0],
        pathway=SimpleNamespace(stamps=lambda *_: {}),
        translate=lambda r, v: ("get", {**v, "property": r["property"]}),
    )

    async def submit(req, deadline):
        calls.append(req.task_id)
        if req.arguments["action_id"] == subject["id"]:
            result = execute.run_apple(plan)
            result["result_state"] = execute.result_state(plan, result, result.get("verification"))
        else:
            result = dict(success=True, result_state="returned")
        return {"state": "completed", "result": result}

    data = await flow.run(bridge, lambda: "local", order, submit)
    assert writes == [subject["id"]]
    assert len(calls) == (index + 1 if fault else count)
    assert data["stopped"] == (f"step{index}" if fault else None)
    assert data["uncertain"] == ([f"step{index}"] if fault else [])
    assert len(data["unsubmitted"]) == (count - index - 1 if fault else 0)
    if note and not fault:
        assert reads == ["id", "container", "body"]
    assert "PRIVATE" not in repr(data)
