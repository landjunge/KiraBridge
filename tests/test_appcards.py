import io
import zipfile

import pytest

from kirabridge.appcards import library, package, schema, status


def card(version=1, title="Read"):
    return {
        "format": "kb-appcard/1",
        "id": "macos.test.app",
        "version": version,
        "platform": "macos",
        "app": {"id": "test.app", "name": "Test"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "get.file.name",
                "title": title,
                "effect": "read",
                "params": {},
                "routes": [
                    {
                        "id": "jxa",
                        "kind": "apple_event",
                        "command": "get",
                        "class": "file",
                        "property": "name",
                    }
                ],
            }
        ],
    }


def test_import_is_idempotent_and_versions_are_immutable(tmp_path):
    data = package.build(card())
    assert library.add(tmp_path, data)["imported"] is True
    assert library.add(tmp_path, data)["imported"] is False
    with pytest.raises(schema.CardError):
        library.add(tmp_path, package.build(card(title="Changed")))
    library.add(tmp_path, package.build(card(version=10)))
    library.add(tmp_path, package.build(card(version=9)))
    assert [c["card"]["version"] for c in library.cards(tmp_path, "macos")] == [10]


def test_rejected_packages_leave_nothing_behind(tmp_path):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("../escape.py", "x")
    for data in (out.getvalue(), b"not a zip"):
        with pytest.raises(schema.CardError):
            library.add(tmp_path, data)
    assert list(tmp_path.iterdir()) == []


def test_direct_import_is_never_trusted():
    subject = card()
    action = subject["actions"][0]
    route = action["routes"][0]
    host = {
        "platform": "macos",
        "app_id": "test.app",
        "arch": "x86_64",
        "locale": "de",
        "version": "1",
        "build": "2",
        "adapter": "a",
    }
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "host": host,
        "adapter": {"sha256": "a"},
        "digest": schema.action_digest(subject, action, route),
        "runs": 5,
        "passed": 5,
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
    }
    assert status.rank(subject, action, [receipt], host)[0]["status"] == "reported"
    without_adapter = {**host, "adapter": None}
    assert status.rank(subject, action, [receipt], without_adapter)[0]["status"] == "unverified"
