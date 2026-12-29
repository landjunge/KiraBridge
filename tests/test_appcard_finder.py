"""A file named without its path."""

import pytest
from test_appcard_run import finder_card

from kirabridge.appcards import execute, finder
from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope


def read_action():
    return {**finder_card()["actions"][0], "effect": "read"}


def lookup(tmp_path, monkeypatch, hits, value="Bericht.txt", action=None):
    monkeypatch.setattr(finder, "spotlight", lambda name, root: hits)
    scope = PathScope([str(tmp_path)])
    return finder.by_name(
        action or read_action(),
        {"object": value},
        scope,
        lambda p: execute.allowed_path(p, scope),
    )


def test_one_file_of_that_name_becomes_its_path(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / "bericht.txt").write_text("x")
    hits = [str(root / "bericht.txt"), str(root / "Bericht.txt.bak"), "/etc/Bericht.txt"]
    assert lookup(root, monkeypatch, hits) == {"object": str(root / "bericht.txt")}


@pytest.mark.parametrize("count,code", [(0, "target_missing"), (2, "ambiguous_target")])
def test_none_or_several_are_reported(tmp_path, monkeypatch, count, code):
    root = tmp_path.resolve()
    hits = []
    for number in range(count):
        (root / str(number)).mkdir()
        (root / str(number) / "Bericht.txt").write_text("x")
        hits.append(str(root / str(number) / "Bericht.txt"))
    with pytest.raises(BridgeError) as error:
        lookup(root, monkeypatch, hits)
    assert error.value.code == code


def test_a_change_needs_the_full_path_and_paths_pass_unchanged(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    with pytest.raises(BridgeError) as error:
        lookup(root, monkeypatch, [], action=finder_card()["actions"][0])
    assert error.value.code == "target_path_required"
    with pytest.raises(BridgeError):
        lookup(root, monkeypatch, [], value='a" || "b')
    assert lookup(root, monkeypatch, [], value="/a/b") == {"object": "/a/b"}


def test_given_parameters_narrow_the_actions_to_choose_from():
    from kirabridge.appcards import optimal

    cards = [
        {
            "card": {
                "actions": [
                    {"id": "create", "params": {"text": {}}},
                    {"id": "create_in", "params": {"folder": {}, "text": {}}},
                ]
            }
        }
    ]
    ids = [
        a["id"] for a in optimal.fitting(cards, {"folder": "x", "text": "y"})[0]["card"]["actions"]
    ]
    assert ids == ["create_in"]
    assert optimal.fitting(cards, {"unknown": 1}) == cards


def test_a_rejected_call_says_what_to_send_instead(monkeypatch):
    import asyncio

    def refuse(args, scope):
        raise BridgeError("invalid_arguments", "Parameters required: text")

    async def running(evidence):
        assert evidence["evidence_type"] == "appcard_rejected"

    monkeypatch.setattr(execute, "prepare", refuse)
    monkeypatch.setattr(execute.optimal, "offered", lambda app: {"create": ["text"]})
    args = execute.AppCardRunInput(app="Notes", intent="create note")
    result = asyncio.run(execute.execute_appcard(args, PathScope(["/"]), running))
    assert result["success"] is False and result["message"] == "Parameters required: text"
    assert result["offered"] == {"create": ["text"]}


def test_other_names_for_the_same_input_are_understood(monkeypatch):
    from kirabridge.appcards import optimal

    offers = {"create": ["text"], "rename": ["note", "title"], "find": ["query"]}
    monkeypatch.setattr(optimal, "offered", lambda app: offers)
    assert optimal.spelled("Notes", {"title": "a", "body": "b"}) == {"text": "a\nb"}
    assert optimal.spelled("Notes", {"note": "a", "new_title": "b"}) == {"note": "a", "title": "b"}
    assert optimal.placed({"params": {"note": {}}}, {"title": "a"}) == {"note": "a"}
    assert optimal.placed({"params": {"query": {}}}, {"text": "a"}) == {"query": "a"}
    kept = {"note": "a", "title": "b"}
    assert optimal.placed({"params": {"note": {}, "title": {}}}, kept) == kept
    monkeypatch.setattr(optimal, "offered", lambda app: {})
    assert optimal.spelled("Finder", {"content": "x"}) == {"content": "x"}


def test_a_passage_can_be_named_in_other_words(monkeypatch):
    from kirabridge.appcards import optimal

    offers = {"edit": ["formatting", "new", "note", "old"], "replace": ["note", "text"]}
    monkeypatch.setattr(optimal, "offered", lambda app: offers)
    edit = {"note": "a", "old": "b", "new": "c"}
    for old, new in (("old_text", "new_text"), ("find", "replace"), ("search", "replacement")):
        assert optimal.spelled("Notes", {"note": "a", old: "b", new: "c"}) == edit
    assert optimal.spelled("Notes", {"note": "a", "new_text": "c"}) == {"note": "a", "text": "c"}


def test_an_intent_never_becomes_another_action_that_fits_the_parameters(monkeypatch):
    from types import SimpleNamespace

    from kirabridge.appcards import optimal

    class Stop(Exception):
        choices, blocker = [], "none"

    routes = [{"adapter": "macos.notes"}]
    edit = {"id": "edit", "params": {"note": {}, "old": {}, "new": {}}, "routes": routes}
    append = {"id": "append", "params": {"note": {}, "text": {}}, "routes": routes}
    item = {"card": {"id": "notes", "actions": [append, edit]}}

    def find_action(cards, intent):
        for card in cards:
            for action in card["card"]["actions"]:
                if action["id"] == intent:
                    return card, action
        raise Stop

    pathway = SimpleNamespace(
        Stop=Stop, find_app=lambda items, app: [item], find_action=find_action
    )
    monkeypatch.setattr(optimal.runtime, "atlas_pathway", lambda: pathway)
    monkeypatch.setattr(optimal.search, "index", lambda root: [])
    monkeypatch.setattr(optimal, "best_match", lambda cards, intent: ("notes", "append"))
    assert optimal.identify("Notes", "edit", ["note", "text"]) == ("notes", "edit")
    # Said in unknown words, parameters that only one action takes are clear.
    assert optimal.identify("Notes", "zurechtrücken", ["note", "old", "new"]) == ("notes", "edit")


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_verify_rename_tracks_original_identity(tmp_path, kind):
    old = tmp_path / "old"
    old.mkdir() if kind == "folder" else old.touch()
    check = finder.observe_change(
        f"set.{kind}.name", {"object": str(old), "value": "new"}, lambda p: True
    )
    assert not check()
    old.rename(tmp_path / "new")
    assert check()
    old.touch()
    assert not check()


def test_folder_creation_only_observes_new_allowed_directory(tmp_path):
    def observe(name, allowed=True):
        return finder.observe_change(
            "script.make.folder", {"container": str(tmp_path), "name": name}, lambda p: allowed
        )

    for name in ("..", ".", "../outside", "a/b", "/absolute", "a:b"):
        assert observe(name) is None
    assert observe("new", False) is None
    check = observe("new")
    assert not check()
    (tmp_path / "new").mkdir()
    assert check()
    assert observe("new") is None
    link = observe("link")
    (tmp_path / "link").symlink_to(tmp_path / "new")
    assert not link()


def test_file_extension_and_move_preserve_identity(tmp_path):
    source = tmp_path / "A.txt"
    source.touch()
    check = finder.observe_change(
        "set.file.name-extension", {"object": str(source), "value": "md"}, lambda p: True
    )
    source = source.rename(source.with_suffix(".md"))
    assert check()
    dest = tmp_path / "B"
    dest.mkdir()
    moved = finder.observe_change(
        "script.move", {"object": str(source), "container": str(dest)}, lambda p: True
    )
    source.rename(dest / source.name)
    assert moved()


def test_folder_creation_is_checked_after_a_single_dispatch(tmp_path, monkeypatch):
    from types import SimpleNamespace

    calls = []
    plan = {
        "card": {"app": {"id": "com.apple.finder"}},
        "action": {"id": "script.make.folder", "params": {}},
        "values": {"container": str(tmp_path), "name": "Ziel"},
        "pathway": SimpleNamespace(stamps=lambda *args: {}),
        "targets": {},
        "finder_allowed": lambda path: execute.allowed_path(path, PathScope([str(tmp_path)])),
    }
    plan["action"]["params"] = {
        "container": {"type": "app_object"},
        "name": {"type": "text"},
    }

    def dispatch(p):
        calls.append(p)
        (tmp_path / "Ziel").mkdir()
        return {"success": True, "value": {"stable": False}}

    monkeypatch.setattr(execute, "dispatch", dispatch)
    monkeypatch.setattr(execute.optimal, "resolve_targets", lambda plan: None)
    result = execute.run_apple(plan)
    assert result["verification"] == "readback"
    assert calls == [plan]


@pytest.mark.parametrize(
    "kind", ["alias", "disk-item", "file-package", "property-list-file", "xml-file"]
)
def test_system_events_rename_reads_back_original_once(tmp_path, monkeypatch, kind):
    from types import SimpleNamespace

    source = tmp_path / "source"
    source.touch()
    plan = {
        "card": {"app": {"id": "com.apple.systemevents"}},
        "action": {
            "id": f"set.{kind}.name",
            "params": {"object": {"type": "app_object"}, "value": {"type": "text"}},
        },
        "values": {"object": str(source), "value": "neu"},
        "pathway": SimpleNamespace(stamps=lambda *args: {}),
        "targets": {},
        "finder_allowed": lambda path: execute.allowed_path(path, PathScope([str(tmp_path)])),
    }
    calls = []

    def dispatch(p):
        calls.append(p)
        source.rename(tmp_path / "neu")
        return {"success": True}

    monkeypatch.setattr(execute, "dispatch", dispatch)
    monkeypatch.setattr(execute.optimal, "resolve_targets", lambda plan: None)
    assert execute.run_apple(plan)["verification"] == "readback"
    assert calls == [plan]


@pytest.mark.parametrize("kind", ["disk-item", "file", "folder"])
def test_system_events_move_rejects_replacement(tmp_path, kind):
    source, dest = tmp_path / "alt", tmp_path / "ziel"
    source.touch()
    dest.mkdir()
    check = finder.observe_change(
        f"script.move.{kind}", {"object": str(source), "container": str(dest)}, lambda p: True
    )
    source.rename(tmp_path / "other")
    (dest / "alt").touch()
    assert not check()


def test_system_events_make_file_requires_new_regular_file(tmp_path):
    values = {"container": str(tmp_path), "name": "neu"}
    check = finder.observe_change("script.make.file", values, lambda p: True)
    target = tmp_path / "neu"
    target.mkdir()
    assert not check()
    target.rmdir()
    target.touch()
    assert check()
    assert finder.observe_change("script.make.file", values, lambda p: True) is None


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_comment_readback_is_bound_to_the_same_item(tmp_path, monkeypatch, kind):
    p = tmp_path / "A Ü"
    p.mkdir() if kind == "folder" else p.touch()
    args = {"object": str(p), "value": "Küste"}
    action = f"set.{kind}.comment"
    verify = finder.observe_change(action, args, lambda name: name == str(p))
    monkeypatch.setattr(finder, "_comment", lambda path: "Ku\u0308ste")
    assert verify()
    assert finder.observe_change(action, args, lambda name: False) is None
    assert finder.observe_change(action, dict(args, value=""), lambda name: True) is None
    monkeypatch.setattr(finder, "_comment", lambda path: "other")
    assert not verify()

    def replace(path):
        path.rename(path.with_name("old"))
        path.mkdir() if kind == "folder" else path.touch()
        return "Küste"

    monkeypatch.setattr(finder, "_comment", replace)
    assert not verify()
    assert not verify()
