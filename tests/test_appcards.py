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


def tool_card():
    return {
        "format": "kb-appcard/2",
        "id": "macos.cp",
        "version": 2,
        "platform": "macos",
        "app": {"id": "com.apple.cp", "name": "cp"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "copy-file",
                "capability": "file.copy",
                "effect": "write",
                "on_existing": "fail",
                "title": "Copy",
                "params": {
                    "source": {"type": "input_file", "kind": "file"},
                    "target": {"type": "output_file", "kind": "file"},
                },
                "routes": [
                    {"id": "cli", "kind": "cli", "tool": "cp", "args": ["{source}", "{target}"]}
                ],
            }
        ],
    }


def test_version_2_receipts_are_bound_to_the_running_code_and_varied_cases():
    subject = tool_card()
    schema.validate(subject)
    action = subject["actions"][0]
    route = action["routes"][0]
    host = {
        "platform": "macos",
        "app_id": "com.apple.cp",
        "arch": "x86_64",
        "locale": "de",
        "version": "1",
        "build": "2",
        "adapter": None,
        "path": {"cli": "runner-code"},
    }
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "digest": schema.action_digest(subject, action, route),
        "host": {"build": "2", "arch": "x86_64", "locale": "de"},
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
        "path": "runner-code",
        "variants": 3,
        "runs": 5,
        "passed": 5,
    }

    def state(**changes):
        return status.route_status(subject, action, route, [{**receipt, **changes}], host)

    assert state() == "reported"
    assert state(path="other-code") == "unverified"
    assert state(variants=2) == "tested_once"
    assert state(runs=1, passed=1, variants=1) == "tested_once"
    assert state(runs=1, passed=0, variants=1) == "unverified"
    assert state(runs=1, passed=1, variants=0) == "unverified"
    once = {**receipt, "runs": 1, "passed": 1, "variants": 1}
    assert status.route_status(subject, action, route, [once], host, trusted=True) == "tested_once"
    assert status.rank(subject, action, [once], host)[0]["runs"] == 1
    # Changing what an action promises voids its receipt.
    action["on_existing"] = "replace"
    assert state() == "unverified"
    with pytest.raises(schema.CardError):
        subject["actions"][0]["routes"][0]["args"] = ["-X", "{source}", "{target}"]
        schema.validate(subject)


def test_new_versions_are_taken_over_from_a_source_folder(tmp_path):
    root, source = tmp_path / "store", tmp_path / "dist" / "macos"
    source.mkdir(parents=True)
    (source / "a-1.kbcard").write_bytes(package.build(card()))
    library.add_source(root, source)
    assert library.sync(root) == []
    (source / "a-2.kbcard").write_bytes(package.build(card(version=2)))
    (source / "bad-3.kbcard").write_bytes(package.build(card(version=3)))
    (source / "SHA256SUMS").write_text(f"{'0' * 64}  bad-3.kbcard\n")
    problems = library.sync(root)
    assert [c["card"]["version"] for c in library.cards(root, "macos")] == [2]
    assert problems == ["bad-3.kbcard: does not match SHA256SUMS"]


def test_carried_evidence_is_never_shown_as_freshly_tested():
    subject = tool_card()
    action = subject["actions"][0]
    route = action["routes"][0]
    host = {
        "platform": "macos",
        "app_id": "com.apple.cp",
        "arch": "x86_64",
        "locale": "de",
        "version": "1",
        "build": "2",
        "path": {"cli": "new-code"},
    }
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "digest": schema.action_digest(subject, action, route),
        "host": {"build": "2", "arch": "x86_64", "locale": "de"},
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
        "path": "old-code",
        "variants": 3,
        "runs": 5,
        "passed": 5,
    }

    def state(carried, **trust):
        value = [{**receipt, "carried": carried}]
        return status.route_status(subject, action, route, value, host, **trust)

    moved = {"path": "new-code", "reason": "unchanged"}
    assert state(moved) == state(moved, trusted=True) == "carried"
    assert state({"path": "new-code"}) == state({"path": "x", "reason": "r"}) == "unverified"
    assert status.ORDER.index("unverified") < status.ORDER.index("carried")
    assert (
        status.ORDER.index("carried")
        < status.ORDER.index("tested_once")
        < status.ORDER.index("reported")
    )


@pytest.mark.parametrize("recorded", ["five-files", "library-value"])
def test_version_2_apple_receipts_may_name_the_library_either_way(recorded):
    receipt = {"adapter": {"sha256": recorded}, "path": "app-translation"}
    subject, route = {"format": schema.FORMAT_2}, {"kind": "apple_event"}
    host = {"adapter": ("five-files", "library-value"), "path": {"apple_event": "app-translation"}}
    assert status.code_matches(receipt, subject, route, host, False)
    assert not status.code_matches(
        receipt, subject, route, {**host, "adapter": ("other", None)}, False
    )
    assert not status.code_matches(
        receipt, subject, route, {**host, "path": {"apple_event": "other"}}, False
    )
    assert not status.code_matches(receipt, subject, route, {"adapter": host["adapter"]}, False)
    carried = {**receipt, "carried": {"path": "other", "reason": "unchanged"}}
    changed = {**host, "path": {"apple_event": "other"}}
    assert status.code_matches(carried, subject, route, changed, True)
    assert not status.code_matches(carried, subject, route, changed, False)


def test_added_evidence_replaces_the_stored_package_but_never_the_card(tmp_path):
    run = {"format": "kb-receipt/1", "action": "get.file.name"}
    carried = {**run, "carried": {"utc": "2026-12-24", "reason": "unchanged"}}
    old = package.build(card(), [run])
    newer = package.build(card(), [carried])
    assert library.add(tmp_path, old)["imported"] is True
    assert library.add(tmp_path, newer)["imported"] is True
    # An older copy in another source folder changes nothing and is no conflict.
    assert library.add(tmp_path, old)["imported"] is False
    assert library.add(tmp_path, package.build(card()))["imported"] is False
    with pytest.raises(schema.CardError):
        library.add(tmp_path, package.build(card(title="x"), [carried]))
    stored = next(library.cards(tmp_path, "macos"))
    assert stored["receipts"] == [carried]
