"""PhotoKit adapter routes: strict validation, bound evidence, no retry. No photo is touched."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from kirabridge.appcards import execute, package, runtime, schema, search, status
from kirabridge.bridge_core.models import UncertainExecution


def card():
    return {
        "format": "kb-appcard/2",
        "id": "macos.test.photos",
        "version": 1,
        "platform": "macos",
        "app": {"id": "test.photos", "name": "Photos"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "delete-assets",
                "capability": "photo.delete",
                "effect": "destructive",
                "title": "Delete",
                "params": {"ids": {"type": "app_object"}},
                "routes": [
                    {
                        "id": "photokit",
                        "kind": "adapter",
                        "adapter": "macos.photos",
                        "operation": "delete_assets",
                        "params": {"ids": "{ids}"},
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize(
    "change",
    [
        {"operation": "request_access"},
        {"adapter": "macos.files"},
        {"params": {"ids": "ABC/L0/001"}},
        {"params": {"ids": "{other}"}},
        {"params": {"ids": "{ids}", "all": "{ids}"}},
        {"params": {}},
        {"params": {"ids": []}},
        {"script": "x"},
    ],
)
def test_adapter_routes_are_validated_strictly(change):
    bad = card()
    bad["actions"][0]["routes"][0].update(change)
    with pytest.raises(schema.CardError):
        schema.validate(bad)


def test_declared_effect_cannot_hide_the_operation():
    schema.validate(card())
    bad = card()
    bad["actions"][0]["effect"] = "read"
    with pytest.raises(schema.CardError):
        schema.validate(bad)


def test_evidence_counts_only_for_the_installed_adapter_and_atlas_code():
    data = card()
    action = data["actions"][0]
    route = action["routes"][0]
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "digest": schema.action_digest(data, action, route),
        "host": {"build": "2", "arch": "x86_64", "locale": "de"},
        "adapter": {"sha256": "library"},
        "path": "atlas",
        "cases": {name: "pass" for name in status.REQUIRED},
        "variants": 1,
        "runs": 1,
        "passed": 1,
    }
    host = {
        "platform": "macos",
        "app_id": "test.photos",
        "version": "1",
        "build": "2",
        "arch": "x86_64",
        "locale": "de",
        "adapters": {"macos.photos": "library"},
        "path": {"adapter": "atlas"},
    }

    def state(**changes):
        return status.route_status(data, action, route, [receipt], {**host, **changes})

    assert state() == "tested_once"
    assert state(adapters={"macos.photos": "newer"}) == "unverified"
    assert state(adapters={}) == "unverified"
    assert state(path={}) == "unverified"


class Uncertain(Exception):
    pass


class Blocked(Exception):
    pass


def photokit(outcome):
    def run(route, values, helper=None):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return SimpleNamespace(run=run, Uncertain=Uncertain, Blocked=Blocked)


def test_a_declined_dialog_stays_unknown_and_details_stay_local():
    plan = {"route": {}, "values": {}, "helper": None}
    with pytest.raises(UncertainExecution):
        execute.run_adapter({**plan, "photokit": photokit(Uncertain("declined_by_user: x"))})
    refused = photokit({"accepted": False, "value": None, "error": "target_missing: private"})
    assert execute.run_adapter({**plan, "photokit": refused}) == {
        "success": False,
        "error": "target_missing",
        "outcome": "rejected",
    }


def test_availability_names_what_is_missing(monkeypatch):
    action = card()["actions"][0]
    monkeypatch.setattr(runtime, "photos", lambda: ("helper_missing", None, None))
    assert search.available({"bundle": "x"}, action) == (False, "helper_missing")
    monkeypatch.setattr(runtime, "photos", lambda: (None, object(), None))
    assert search.available({"bundle": "x"}, action) == (True, None)


@pytest.mark.skipif(
    not os.environ.get("KIRABRIDGE_ATLAS_DIST"),
    reason="needs a dist/macos folder of the separate App Atlas project",
)
def test_real_photokit_package_is_accepted():
    path = Path(os.environ["KIRABRIDGE_ATLAS_DIST"]) / "macos.com.apple.photos.photokit-1.kbcard"
    actions = package.read(path)["card"]["actions"]
    assert len(actions) == 12
    assert {r["kind"] for a in actions for r in a["routes"]} == {"adapter"}


def test_system_tool_evidence_is_bound_to_its_own_tool():
    data = card()
    action = data["actions"][0]
    action["routes"] = [{"id": "cli", "kind": "cli", "tool": "grep", "args": ["-e"]}]
    route = action["routes"][0]
    receipt = {"path": "grep-code"}
    host = {"path": {"cli": {"grep": "grep-code", "cp": "cp-code"}}}
    assert status.code_matches(receipt, data, route, host, False)
    host["path"]["cli"]["grep"] = "newer"
    assert not status.code_matches(receipt, data, route, host, False)
