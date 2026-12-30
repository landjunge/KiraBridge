"""The optional Atlas layer never supplies authorization, routes, or installed status."""

import json
import os
from pathlib import Path

import pytest

from kirabridge.appcards import advice, library, runtime, search
from kirabridge.browser import finding, site_selection


def test_bad_files_and_untrusted_origins(tmp_path):
    path = tmp_path / "evolution.json"
    for payload in ("[]", "not-json", '{"format":"old","changes":{"a":1}}'):
        path.write_text(payload)
        assert not advice.read(advice.stamp(tmp_path))
    assert not finding.find("GitHub.invalid Status")
    assert not finding.find("Status auf github.de")
    assert finding.find("docs.github.com status")[0]["id"] == "github.stand"
    assert finding.find("eBay Biettraining starten")[0]["id"] == "ebay.uebung"


def test_rejected_mask_cannot_reappear_through_advice(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    entry = next(r for r in finding.functions() if r["id"] == "nachrichten.lesen")
    bad = {
        **entry["masken"][0],
        "host": "foreign.test",
        "anker": ["private@example.invalid", "test"],
    }
    detail = site_selection.function_result({**entry, "masken": [bad]})
    assert "masken" not in detail
    assert "private@example.invalid" not in json.dumps(detail)
    if "advice" in detail:
        assert "surfaces" not in detail["advice"]["contract"]


def test_desktop_contract_lookup_binding_refresh_and_strict_dispatch(tmp_path, monkeypatch):
    atlas = os.environ.get("KIRABRIDGE_ATLAS_DIST")
    if not atlas or not advice.implementation():
        pytest.skip("integration requires the corresponding Atlas checkout")
    library.add_source(tmp_path, Path(atlas))
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda item: (None, {}))
    monkeypatch.setattr(search, "available", lambda *a: (False, "test"))
    cid, aid = "macos.com.apple.finder", "get.file.physical-size"
    detail = search.describe(tmp_path, cid, aid)
    advice_before = detail["advice"]
    assert advice_before["contract"]["result"]["unit"] in ("byte", "bytes", "B")
    query = "Plattenbelegung"
    before = search.exact_find(tmp_path, query, app=cid)
    delta = {
        "binding": advice_before["binding"],
        "terms": [query],
        "warnings": ["check_postcondition"],
    }
    path = tmp_path / "evolution.json"

    def update(**values):
        path.write_text(
            json.dumps(
                {
                    "format": "kb-discovery-delta/1",
                    "changes": {cid + "/" + aid: {**delta, **values}},
                }
            )
        )
        return search.find(tmp_path, query, app=cid, catalog_only=True)["results"]

    result = update()[0]
    assert result["action_id"] == aid
    assert result["review"] == ["check_postcondition"]
    result["review"].clear()
    reread = search.find(tmp_path, query, app=cid, catalog_only=True)["results"]
    assert reread[0]["review"] == ["check_postcondition"]
    assert search.describe(tmp_path, cid, aid)["advice"]["review"] == ["check_postcondition"]
    assert search.exact_find(tmp_path, query, app=cid) == before
    assert not update(binding="0" * 64)
    assert not update(terms=["unreviewed", query])
    assert update()
    path.unlink()
    assert not search.find(tmp_path, query, app=cid, catalog_only=True)["results"]
    assert search.describe(tmp_path, cid, aid) == detail


async def test_chatgpt_finds_and_describes_density_without_device_claim(
    tmp_path, monkeypatch, bridge, config
):
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    from kirabridge.mcp_gateway.server import create_server

    atlas = os.environ.get("KIRABRIDGE_ATLAS_DIST")
    if not atlas or not advice.implementation():
        pytest.skip("integration requires Atlas card coverage and search companions")
    folder = tmp_path / "catalog"
    library.add_source(folder, Path(atlas))
    monkeypatch.setattr(runtime, "store", lambda: folder)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda _: (None, {}))
    policy = config.principals["local"].model_copy(deep=True)
    policy.capabilities.append("accessibility.action")
    policy.permission_level = "medium"
    policy.client_type = "chatgpt"
    config.principals["chatgpt"] = policy
    cid = "macos.com.apple.imageevents"
    async with connect(create_server(bridge, principal="chatgpt")._mcp_server) as client:

        async def read(operation, **arguments):
            response = await client.call_tool(
                "read_query", {"query": {"operation": operation, "arguments": arguments}}
            )
            return response.structuredContent

        hits = await read("appcard.find", query="Pixeldichte in ppi", app=cid, catalog_only=True)
        first = hits["results"][0]
        assert first["action_id"] == "get.image.resolution" and first["available"] is None
        info = await read("appcard.describe", card_id=cid, action_id=first["action_id"])
        assert info["result"]["value_type"] == "number_pair"
        assert info["advice"]["contract"]["result"]["unit"] == "ppi"
        assert not info["available"] and not info["route_proven"]


def test_web_contract_binding_and_rejection(tmp_path, monkeypatch):
    if not advice.implementation():
        pytest.skip("requires installed Atlas refinement API")
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    entry = next(f for f in finding.functions() if f["id"] == "github.stand")
    detail = site_selection.function_result(entry)
    delta = {"binding": detail["advice"]["binding"], "terms": ["Betriebsstörung"], "warnings": []}
    (tmp_path / "evolution.json").write_text(
        json.dumps({"format": "kb-discovery-delta/1", "changes": {"github/github.stand": delta}})
    )
    assert finding.find("GitHub Betriebsstörung")[0]["id"] == "github.stand"
    assert site_selection.function_result(entry)["advice"]["discovery_terms"] == ["Betriebsstörung"]
    assert not site_selection.function_result({**entry, "ablauf": ["other"]})["advice"][
        "discovery_terms"
    ]
    assert not finding.find("Bitte keine Betriebsstörung bei GitHub melden")


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("Move a file from the recycle bin back to Documents", None),
        ("Send the file to the Recycle Bin", ("windows.explorer", "recycle")),
        ("Copy a picture to a new album", None),
        ("Open this address in a new tab https://example.test", None),
        ("Resize image to 800 by 600 pixels", ("windows.paint", "resize")),
        ("Crop and resize to 800 by 600 pixels", None),
        ("Wann wurde die Aufgabe abgehakt?", ("reminder", "completion date")),
        ("Wann war die erledigte Aufgabe fällig?", None),
        ('Replace all occurrences of "A" with "B" in the note text', ("macos.notes", "edit")),
        ("Open a file from the note in this folder", None),
        ("Replace the whole note body", ("macos.notes", "replace")),
        ("Replace all dates in the note text", None),
    ],
)
def test_distinguish_operands_and_conflicting_verbs(text, wanted):
    from kirabridge.appcards import task_language

    assert task_language.intent(search.tokens(text), text) == wanted


def test_inferred_operation_is_scoped_partial_and_cannot_override_effect(tmp_path, monkeypatch):
    folder = os.environ.get("KIRABRIDGE_ATLAS_DIST")
    if not folder:
        pytest.skip("integration requires the published archives")
    library.add_source(tmp_path, Path(folder).parent / "windows")
    monkeypatch.setattr(runtime, "host_platform", lambda: "windows")
    query = "Send this file to the Recycle Bin"

    def result(q, app="Microsoft.Windows.Explorer", **kwargs):
        return search.find(tmp_path, q, app=app, catalog_only=True, **kwargs)

    r = result(query)
    assert r["partial_match"] and r["results"][0]["effect"] == "destructive"
    assert not result(query, effect="read")["results"]
    assert not result("Do not " + query)["results"]
    assert not result(query, app="UnknownVendor")["results"]


def test_no_stale_catalog_after_in_place_update_or_new_version(tmp_path, monkeypatch):
    from test_appcard_run import finder_card

    from kirabridge.appcards import package

    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    card = finder_card()
    data = package.build(card)
    library.add(tmp_path, data)

    def lookup():
        return search.index(tmp_path)

    first = lookup()
    assert lookup() is first
    folder = tmp_path / "macos" / card["id"]
    file = folder / (str(card["version"]) + ".kbcard")
    stamp = file.stat()
    file.write_bytes(b"x" * len(data))
    os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert not lookup()
    file.write_bytes(data)
    assert lookup() and lookup() is not first
    new = {**card, "version": card["version"] + 1}
    library.add(tmp_path, package.build(new))
    assert lookup()[0][0]["card"]["version"] == new["version"]
    (folder / (str(new["version"]) + ".kbcard")).unlink()
    assert lookup()[0][0]["card"]["version"] == card["version"]


def test_linux_copy_schemas_agree_on_exact_arguments():
    if not os.environ.get("ATLAS"):
        pytest.skip("requires matching Atlas Linux candidates")
    from appatlas import competition
    from appatlas import schema as atlas_schema

    from kirabridge.appcards import schema

    host = {"platform": "linux", "version": "1", "build": "test", "arch": "x86_64", "locale": "de"}
    cards = list(competition.candidates("file.copy", host))
    assert len(cards) == 2
    for card in cards:
        validators = (atlas_schema.validate, schema.validate)
        for validate in validators:
            validate(card)
        card["actions"][0]["routes"][0]["args"].insert(0, "-f")
        for validate in validators:
            with pytest.raises(ValueError):
                validate(card)


@pytest.mark.parametrize("check", [None, "not_confirmed", "readback"])
async def test_mcp_action_response_keeps_ack_and_separates_safe_alert(monkeypatch, check):
    from unittest.mock import AsyncMock, Mock

    from kirabridge.appcards import execute

    route = {"id": "adapter", "kind": "adapter", "operation": "edit", "adapter": "macos.notes"}
    action = {"id": "edit", "effect": "write", "routes": [route], "params": {}}
    card = {"app": {"id": "com.apple.Notes"}, "platform": "macos", "actions": [action]}
    plan = {
        "card": card,
        "action": action,
        "card_id": "test",
        "action_id": "edit",
        "route": route,
        "kind": "adapter",
        "route_id": "adapter",
        "status": "unknown",
        "version": 1,
        "package_sha256": "a" * 64,
        "targets": {"note": "private title"},
    }
    run = Mock(return_value={"success": True, "verification": check, "value": "private body"})
    monkeypatch.setattr(execute, "prepare", lambda *_: plan)
    monkeypatch.setattr(execute, "run_adapter", run)
    response = await execute.execute_appcard(None, None, AsyncMock())
    run.assert_called_once_with(plan)
    assert response["success"] and response["verification"] == (check or "reply_only")
    assert response["result_state"] == ("checked" if check == "readback" else "unclear")
    if check == "readback":
        assert "atlas_alert" not in response
    else:
        assert response["result_confirmed"] is response["automatic_retry"] is False
        alert = response["atlas_alert"]
        assert alert["reason"] == (check or "reply_only")
        assert "private" not in json.dumps(alert)
        assert len(alert["attempt"]) == len(alert["subject"]) == 64
