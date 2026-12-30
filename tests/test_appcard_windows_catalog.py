"""Catalog-only Windows imports. All fixtures are local; no shell, UIA or live actions."""

import os
from pathlib import Path

import pytest

from kirabridge.appcards import library, package, runtime, schema, windows_catalog


def calculator():
    return {
        "format": "kb-appcard/2",
        "id": "windows.microsoft.windowscalculator",
        "version": 1,
        "platform": "windows",
        "app": {"id": "Microsoft.WindowsCalculator", "name": "Windows Calculator"},
        "compat": {
            "builds": [{"version": "11.2607.0.0", "build": "26300.10251"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "math.add",
                "title": "Zwei Zahlen addieren",
                "capability": "math.add",
                "effect": "write",
                "params": {"a": {"type": "text"}, "b": {"type": "text"}},
                "routes": [
                    {
                        "id": "uia",
                        "kind": "adapter",
                        "adapter": "windows.calculator",
                        "operation": "add",
                        "params": {"a": "{a}", "b": "{b}"},
                    }
                ],
            }
        ],
    }


def test_catalog_is_scoped_and_window_metadata_is_version_bound(tmp_path):
    card = calculator()
    library.add(tmp_path, package.build(card))
    assert not list(library.cards(tmp_path, "macos"))
    assert not list(library.cards(tmp_path, "linux"))
    (item,) = library.cards(tmp_path, "windows")
    assert item["card"] == card
    (action,) = card["actions"]
    info = windows_catalog.surface(card, action)
    assert info == {
        "kind": "uia",
        "state": "standard",
        "anchors": [
            "Header",
            "plusButton",
            "equalButton",
            "CalculatorResults",
            "CalculatorExpression",
        ],
    }
    assert runtime.adapter_runner("windows.calculator")[0] == "adapter_unknown"
    assert "windows.calculator" not in schema.ADAPTER_OPS
    card["compat"]["builds"][0]["build"] = "changed"
    assert windows_catalog.surface(card, action) is None


@pytest.mark.parametrize(
    ("card_update", "action_update", "route_update"),
    [
        ({"platform": "macos"}, {}, {}),
        ({"platform": "linux"}, {}, {}),
        ({"format": "kb-appcard/1"}, {}, {}),
        ({"id": "windows.other"}, {}, {}),
        ({"app": {"id": "Microsoft.Paint", "name": "Paint"}}, {}, {}),
        ({}, {"id": "math.subtract"}, {}),
        ({}, {"effect": "read"}, {}),
        ({}, {"capability": "math.square"}, {}),
        ({}, {"params": {"a": {"type": "integer"}, "b": {"type": "text"}}}, {}),
        ({}, {}, {"adapter": "windows.paint"}),
        ({}, {}, {"id": "other"}),
        ({}, {}, {"operation": "subtract"}),
        ({}, {}, {"params": {"a": "{b}", "b": "{a}"}}),
        ({}, {}, {"params": {"a": "{a}", "b": "constant"}}),
        ({}, {}, {"script": "unexpected"}),
    ],
)
def test_wrong_profile_or_route_never_imports(card_update, action_update, route_update):
    card = calculator()
    card.update(card_update)
    action = card["actions"][0]
    action.update(action_update)
    action["routes"][0].update(route_update)
    with pytest.raises(schema.CardError):
        package.build(card)
    assert windows_catalog.surface(card, action) is None


def test_file_action_keeps_no_overwrite_and_file_kind():
    card = calculator()
    card.update(id="windows.microsoft.paint", app={"id": "Microsoft.Paint", "name": "Paint"})
    action = card["actions"][0]
    action.update(
        id="image.convert",
        capability="image.convert",
        title="Bild umwandeln",
        on_existing="fail",
        params={
            "source": {"kind": "file", "type": "input_file"},
            "target": {"kind": "file", "type": "output_file"},
        },
    )
    action["routes"][0].update(
        adapter="windows.paint",
        operation="convert",
        params={"source": "{source}", "target": "{target}"},
    )
    assert schema.validate(card)
    assert windows_catalog.surface(card, action) is None
    action["on_existing"] = "replace"
    with pytest.raises(schema.CardError):
        schema.validate(card)
    action["on_existing"] = "fail"
    action["params"]["target"]["kind"] = "directory"
    with pytest.raises(schema.CardError):
        schema.validate(card)


@pytest.mark.skipif(not os.environ.get("ATLAS"), reason="requires App Atlas source checkout")
def test_real_windows_atlas_archives():
    dist = Path(os.environ["ATLAS"]) / "dist/windows"
    cards = [package.read(path)["card"] for path in dist.glob("*.kbcard")]
    assert {c["id"] for c in cards} == windows_catalog.CARD_IDS.keys()
    assert sum(len(c["actions"]) for c in cards) == 23
    surfaces = {
        a["id"]: s for c in cards for a in c["actions"] if (s := windows_catalog.surface(c, a))
    }
    assert len(surfaces) == 9
    assert "Speichern" in surfaces["file.write_text"]["anchors"]
    assert "Speichern" not in surfaces["file.read_text"]["anchors"]
    assert "squareRootButton" in surfaces["math.square_root"]["anchors"]
