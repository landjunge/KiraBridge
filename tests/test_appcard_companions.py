from types import SimpleNamespace

import pytest
from test_appcards import tool_card

from kirabridge.appcards import runtime, schema, search


def preview():
    card = tool_card()
    card.update(id="macos.com.apple.preview", app={"id": "com.apple.Preview", "name": "Preview"})
    card["actions"][0]["routes"][0].update(
        tool="atlas-pdf", args=["page-count", "{source}"], stdout="{target}"
    )
    return card


def test_companion_evidence_follows_app_version_without_apple_events(monkeypatch):
    subject = preview()
    schema.validate(subject)
    assert not runtime.tool_card(subject)
    assert runtime.tool_card(tool_card())
    app = {"bundle": "/mock/Preview.app", "build": "2", "version": "1"}
    monkeypatch.setattr(runtime, "installed", lambda bundle: app)
    monkeypatch.setattr(runtime, "language", lambda: "de")
    monkeypatch.setattr(runtime, "execution_fingerprint", lambda path: pytest.fail("Apple Events"))
    monkeypatch.setattr(runtime, "runner_fingerprint", lambda tool: "runner")
    assert runtime.ranked({"card": subject, "receipts": []})[0] == app


def test_companions_require_reviewed_commands_and_file_parameters():
    subject = preview()
    action = subject["actions"][0]
    route = action["routes"][0]
    route.update(tool="simctl", args=["list", "-j", "runtimes"])
    schema.validate(subject)
    route["args"] = ["list", "-j", "devices"]
    schema.validate(subject)
    for args in (["erase", "all"], ["boot", "booted"], ["list", "-j", "devices", "available"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)
    route.update(tool="cupsfilter", args=["{source}"])
    action["params"]["source"] = {"type": "text"}
    with pytest.raises(schema.CardError, match="expected file input"):
        schema.validate(subject)


def test_missing_or_non_executable_companion_is_not_available(tmp_path, monkeypatch):
    helper = tmp_path / "pdf.js"
    tools = {}
    monkeypatch.setattr(
        runtime, "atlas_modules", lambda: (SimpleNamespace(TOOLS={"macos": tools}), None)
    )
    action = preview()["actions"][0]
    assert search.available({}, action) == (False, "app_helper_missing")
    helper.touch()
    tools["atlas-pdf"] = str(helper)
    monkeypatch.setattr(runtime.os, "access", lambda *args: False)
    assert search.available({}, action) == (False, "app_helper_missing")
    monkeypatch.setattr(runtime.os, "access", lambda *args: True)
    assert search.available({}, action) == (True, None)
