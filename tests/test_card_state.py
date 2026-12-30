"""Evidence belongs to one route, version and package. Never probe a real device here."""

import os
from pathlib import Path

import pytest
from test_appcards import card, tool_card

from kirabridge.appcards import (
    advice,
    card_state,
    library,
    package,
    runtime,
    schema,
    search,
    status,
)
from kirabridge.browser import finding, site_selection


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda _: pytest.fail("unexpected device probe"))


@pytest.mark.parametrize(
    ("raw", "grade"),
    [
        ("tested_once", "tested_once"),
        ("reported", "reported"),
        ("unverified", "described"),
        ("native_verified", "verified"),
        ("approved", "verified"),
        ("carried", "recheck"),
        ("recheck", "recheck"),
        ("incompatible", "recheck"),
        ("unknown", "unknown"),
        ("blocked", "unknown"),
    ],
)
def test_current_grade_is_for_selected_route_only(tmp_path, monkeypatch, raw, grade):
    subject = card()
    library.add(tmp_path, package.build(subject))
    # The helper is deliberately unavailable, regardless of earlier test outcomes.
    monkeypatch.setattr(runtime, "adapter_modules", lambda: None)
    ranked = {"get.file.name": [{"route": "jxa", "status": raw, "runs": 1}]}
    app = {"version": "1", "build": "2"}
    monkeypatch.setattr(runtime, "ranked", lambda _: (app, ranked))
    de = search.find(tmp_path, "Dateiname")["results"][0]
    en = search.find(tmp_path, "file name", language="en")["results"][0]
    detail = search.describe(tmp_path, subject["id"], "get.file.name")
    state = de["card_state"]
    assert state == en["card_state"] == detail["card_state"]
    assert state["level"] == grade and state["scope"] == "device"
    assert state["card_version"] == 1 and state["app_version"] == "1" and state["build"] == "2"
    assert state["available"] is False and state["permission_status"] == "not_checked"
    assert state["experience"] is None
    assert state["routes"][0]["status"] == raw and state["selected_route"] == "jxa"
    if "advice" in detail:
        assert state["binding"] == detail["advice"]["binding"]
    # Never cache live route status or experience in the package snapshot.
    state["routes"].clear()
    state["experience"] = {"attempts": 17}
    ranked["get.file.name"][0]["status"] = "recheck"
    app["build"] = "3"
    updated = search.find(tmp_path, "Dateiname")["results"][0]["card_state"]
    assert updated["level"] == "recheck" and updated["build"] == "3"
    assert updated["experience"] is None and updated["routes"][0]["status"] == "recheck"


def test_only_selected_runner_and_bound_claims_count():
    subject = card()
    action = subject["actions"][0]
    action["routes"].insert(0, {"kind": "visual", "id": "overlay"})
    snapshot = card_state.package_state({"card": subject}, {"action": action}, {})
    ranked = [{"route": "overlay", "status": "approved"}, {"route": "jxa", "status": "unverified"}]
    details = {
        "available": True,
        "status": "unverified",
        "selected_route": "jxa",
        "permission_status": "not_checked",
    }
    state = card_state.desktop(snapshot, details, {}, ranked)
    assert state["level"] == "described"
    assert [r["status"] for r in state["routes"]] == ["approved", "unverified"]
    details.update(selected_route=None, available=False, status="unknown")
    assert card_state.desktop(snapshot, details, {}, ranked)["level"] == "missing"


def receipt(subject, **changes):
    action = subject["actions"][0]
    return {
        "format": "kb-receipt/1",
        "mode": "native",
        "host": {"version": "1", "build": "2", "arch": "x86_64", "locale": "de"},
        "digest": schema.action_digest(subject, action, action["routes"][0]),
        "path": "runner-code",
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
        "runs": 5,
        "passed": 5,
        "variants": 3,
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "level"),
    [
        ({}, "reported"),
        ({"runs": 1, "passed": 1, "variants": 1}, "tested_once"),
        ({"carried": {"reason": "old code"}}, "recheck"),
        ({"runs": True, "passed": True}, "recheck"),
        ({"passed": 4}, "recheck"),
        ({"variants": 0}, "recheck"),
        ({"path": None}, "recheck"),
        ({"route": "wrong"}, "described"),
        ({"action": "wrong"}, "described"),
        ({"mode": "simulation"}, "described"),
        ({"digest": "a" * 64}, "described"),
        ({"host": {"build": "other", "arch": "x86_64", "locale": "de"}}, "described"),
    ],
)
def test_catalog_only_claims_are_historical(tmp_path, changes, level):
    subject = tool_card()
    library.add(tmp_path, package.build(subject, [receipt(subject, **changes)]))
    hit = search.find(tmp_path, "copy-file", catalog_only=True)["results"][0]
    state = hit["card_state"]
    assert state["level"] == level and state["scope"] == "package"
    assert state["available"] is state["selected_route"] is hit["route_proven"] is None
    assert state["routes"][0]["status"] == hit["status"] == "not_probed"
    assert "runner-code" not in repr(state)
    assert (
        "card_state"
        not in search.exact_find(tmp_path, "copy-file", catalog_only=True)["results"][0]
    )


def test_no_contract_no_fingerprint_and_contradictions_are_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(advice, "implementation", lambda: None)
    subject = tool_card()
    subject["compat"]["builds"].append({"version": "2", "build": "3"})
    newer = {"version": "2", "build": "3", "arch": "x86_64", "locale": "de"}
    library.add(
        tmp_path, package.build(subject, [receipt(subject), receipt(subject, host=newer, passed=0)])
    )
    state = search.find(tmp_path, "copy-file", catalog_only=True)["results"][0]["card_state"]
    assert state["level"] == "recheck"
    assert state["binding"] is None and state["gaps"] == ["contract.unavailable"]
    assert [(r["version"], r["status"]) for r in state["routes"][0]["package"]] == [
        ("1", "reported"),
        ("2", "recheck"),
    ]


@pytest.mark.parametrize(
    ("stage", "level"),
    [
        ("live", "reported"),
        ("chatgpt", "reported"),
        ("uebungsseite", "reported"),
        ("entwurf", "described"),
        ("unknown", "unknown"),
    ],
)
def test_web_report_is_for_export_not_current_page(stage, level):
    for query in ("GitHub Status", "Is GitHub down?"):
        hit = {**finding.find(query)[0], "geprueft": stage}
        assert "card_state" not in site_selection.function_result(hit)
        selected = site_selection.function_result(hit, request=query)
        state = selected["card_state"]
        assert state["scope"] == "function_export" and state["level"] == level
        assert state["available"] is state["experience"] is None
        assert state["permission_status"] == "not_checked"
        if "advice" in selected:
            assert state["binding"] == selected["advice"]["binding"]
            assert state.get("gaps", []) == selected["advice"]["contract"]["gaps"]
        assert card_state.website(selected, {})["level"] == "missing"


def test_web_gaps_come_from_the_bound_contract():
    if not advice.implementation():
        pytest.skip("needs offline Atlas checkout")
    hit = next(f for f in finding.functions() if f["id"] == "github.oeffnen")
    selected = site_selection.function_result(hit, request="Open GitHub")
    state = selected["card_state"]
    assert "surface.binding_not_exported" in state["gaps"]
    assert state["evidence"] == "uebungsseite"
    assert state["binding"] == advice.implementation().website(hit)["binding"]


def test_lazy_binding_for_real_windows_receipts(tmp_path, monkeypatch):
    if not os.environ.get("ATLAS") or not advice.implementation():
        pytest.skip("needs offline Atlas checkout")
    monkeypatch.setattr(runtime, "host_platform", lambda: "windows")
    library.add_source(tmp_path, Path(os.environ["ATLAS"]) / "dist" / "windows")
    original = advice.implementation().desktop
    calls = []

    def observe(item, doc):
        calls.append(doc["action"]["id"])
        return original(item, doc)

    monkeypatch.setattr(advice.implementation(), "desktop", observe)
    for term in ("Rechner minus", "Calculator subtract"):
        hit = search.find(tmp_path, term, catalog_only=True, limit=1)["results"][0]
        state = hit["card_state"]
        assert state["binding"] and state["level"] == "reported"
        assert state["routes"][0]["package"][0]["runs"] == 5
    assert calls == ["math.subtract"]
