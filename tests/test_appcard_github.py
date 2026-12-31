"""Public distribution snapshots only. No live network, app, grants or personal files."""

import io
import json
import os
import tarfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_appcards import tool_card
from test_bundled_macos_cards import emit

from kirabridge.appcards import (
    cli,
    execute,
    github,
    library,
    package,
    runtime,
    schema,
    search,
    status,
)
from kirabridge.bridge_core.models import BridgeError


def publish(directory, version, label="Kupferdraht", *, proven=True):
    (directory / "search").mkdir(parents=True, exist_ok=True)
    subject = {**tool_card(), "version": version}
    action = subject["actions"][0]
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "digest": schema.action_digest(subject, action, action["routes"][0]),
        "host": {"build": "2", "arch": "x86_64", "locale": "de"},
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
        "path": "runner-code",
        "variants": 3,
        "runs": 5,
        "passed": 5,
    }
    return emit(directory, subject, label=label, receipts=[receipt] if proven else [])


@pytest.fixture
def feed(monkeypatch, tmp_path):
    root = tmp_path / "store"
    src = tmp_path / "src"
    monkeypatch.setattr(runtime, "store", lambda: root)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(library, "_BUNDLED", tmp_path / "bundled" / "macos")
    client = httpx.Client
    state = SimpleNamespace(pin="1" * 40, src=src, root=root, calls=[], link=False)

    def respond(request):
        state.calls.append(str(request.url))
        if str(request.url) == github.HEAD:
            return httpx.Response(200, text=state.pin)
        assert str(request.url) == f"https://codeload.github.com/{github.REPO}/tar.gz/{state.pin}"
        out = io.BytesIO()
        prefix = f"KiraBridge-App-Atlas-{state.pin}"
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            tar.add(state.src, arcname=prefix + "/dist/macos")
            if state.link:
                link = tarfile.TarInfo(prefix + "/dist/macos/bad-1.kbcard")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../outside"
                tar.addfile(link)
        return httpx.Response(200, content=out.getvalue())

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    return state


def test_cli_hot_update_and_stale_order(feed, tmp_path):
    root = feed.root
    before = search.index(root)
    publish(feed.src, 2)
    args = SimpleNamespace(action="github", commit=feed.pin)
    assert cli.execute(args)["added"] == 1
    old = search.index(root)
    assert old is not before and cli.execute(args)["unchanged"] == 1
    assert old is search.index(root)
    first = search.find(root, "Kupferdraht", compact=True)["results"][0]
    feed.pin = args.commit = "2" * 40
    feed.src = tmp_path / "v3"
    publish(feed.src, 3, "Wolkenbruch")
    assert cli.execute(args)["updated"] == 1
    assert not search.find(root, "Kupferdraht", compact=True)["results"]
    second = search.find(root, "Wolkenbruch", compact=True)["results"][0]
    assert second["card_version"] == 3 and second["status"] == "not_probed"
    assert runtime.find(second["card_id"])["sha256"] == second["package_sha256"]
    assert library.card(root, "macos", "macos.cp")["card"]["version"] == 3
    assert next(library.cards(root, "macos"))["sha256"] == second["package_sha256"]
    assert len(feed.calls) == 6
    args = execute.AppCardRunInput(
        card_id="macos.cp",
        action_id=first["action_id"],
        expected_package_sha256=first["package_sha256"],
    )
    with pytest.raises(BridgeError) as changed:
        execute.prepare(args, None, batch=True)
    assert changed.value.code == "card_changed"


@pytest.mark.parametrize(
    "problem",
    [
        "sum",
        "binding",
        "index",
        "action",
        "missing",
        "link",
        "downgrade",
        "pin",
        "identity",
        "index_error",
        "local",
    ],
)
def test_failed_update_keeps_previous_generation(feed, tmp_path, problem, monkeypatch):
    publish(feed.src, 2)
    github.update(feed.root)
    old = search.index(feed.root)
    pointer = library.github_root(feed.root, "macos") / "current"
    feed.pin = "2" * 40
    feed.src = tmp_path / "next"
    card, side = publish(feed.src, 1 if problem == "downgrade" else 3, proven=problem != "missing")
    index = side.parent / "index.json"
    if problem == "sum":
        card.write_bytes(b"bad")
    if problem == "binding":
        side.write_bytes(b"{}")
    if problem == "index":
        index.unlink()
    if problem == "link":
        feed.link = True
    if problem in ("action", "identity"):
        data = json.loads(side.read_bytes())
        if problem == "action":
            data["actions"][0]["digest"] = "0" * 64
        else:
            data["card"]["id"] = "wrong"
        side.write_bytes(schema.canonical(data))
        manifest = json.loads(index.read_bytes())
        manifest["entries"][0]["search_sha256"] = schema.digest(side.read_bytes())
        index.write_bytes(schema.canonical(manifest))
    if problem == "index_error":

        def fail(*args, **kwargs):
            raise schema.CardError("index changed")

        monkeypatch.setattr(search, "_build", fail)
    if problem == "local":
        path = feed.root / "macos" / "macos.cp" / "4.kbcard"
        path.parent.mkdir(parents=True)
        path.write_bytes(card.read_bytes())
    result = cli.execute(
        SimpleNamespace(action="github", commit="3" * 40 if problem == "pin" else None)
    )
    assert result["failed"]
    assert pointer.read_text().startswith("1" * 40 + "-")
    if problem != "local":
        assert search.index(feed.root) is old


def test_a_card_for_a_newer_kirabridge_is_skipped_and_the_rest_arrives(feed, tmp_path, monkeypatch):
    from test_appcards import tool_card as tool

    def other(version, operation):
        """A second card, whose adapter operation may be unknown here."""
        subject = {**tool(), "id": "macos.neu", "version": version}
        action = json.loads(json.dumps(subject["actions"][0]))
        text = {"type": "text"}
        action |= {"effect": "read", "params": {"text": text}}
        action.pop("on_existing", None)
        action["routes"] = [
            {
                "id": "a",
                "kind": "adapter",
                "adapter": "macos.logic.keys",
                "operation": operation,
                "params": {"text": "{text}"},
            }
        ]
        subject["actions"] = [action]
        receipt = {
            "format": "kb-receipt/1",
            "mode": "native",
            "digest": schema.action_digest(subject, action, action["routes"][0]),
            "host": {"build": "2", "arch": "x86_64", "locale": "de"},
            "cases": dict.fromkeys(status.REQUIRED, "pass"),
            "adapter": {"id": "macos.logic.keys", "sha256": "a" * 64},
            "path": "runner-code",
            "variants": 3,
            "runs": 5,
            "passed": 5,
        }
        return subject, [receipt]

    def release(name, copied, version, operation):
        feed.pin, feed.src = name * 40, tmp_path / name
        publish(feed.src, copied)
        first = json.loads((feed.src / "search/index.json").read_bytes())
        sums = (feed.src / "SHA256SUMS").read_text()
        with monkeypatch.context() as patch:
            operations = schema.ADAPTER_OPS["macos.logic.keys"]
            patch.setitem(operations, "future", operations["search_commands"])
            subject, receipts = other(version, operation)
            emit(feed.src, subject, receipts=receipts)
        index = json.loads((feed.src / "search/index.json").read_bytes())
        index["entries"] += first["entries"]
        (feed.src / "search/index.json").write_bytes(schema.canonical(index))
        with (feed.src / "SHA256SUMS").open("a") as manifest:
            manifest.write(sums)

    release("1", 2, 1, "search_commands")
    result = github.update(feed.root)
    assert result["added"] == 2 and result["skipped"] == []
    for name, copied, version in (("2", 3, 2), ("3", 4, 3)):
        release(name, copied, version, "future")
        result = github.update(feed.root)
        (skipped,) = result["skipped"]
        assert skipped["card_id"] == "macos.neu" and skipped["version"] == version
        assert "adapter operation is not allowed" in skipped["reason"]
        assert skipped["kept_version"] == 1 and result["updated"] == 1
        assert library.card(feed.root, "macos", "macos.cp")["card"]["version"] == copied
        assert library.card(feed.root, "macos", "macos.neu")["card"]["version"] == 1
        assert set(search.index(feed.root).by_id) == {"macos.cp", "macos.neu"}
    # The next KiraBridge knows the operation and needs no new download.
    operations = schema.ADAPTER_OPS["macos.logic.keys"]
    monkeypatch.setitem(operations, "future", operations["search_commands"])
    github.generation.cache_clear()
    assert library.card(feed.root, "macos", "macos.neu")["card"]["version"] == 3


def test_a_new_card_for_a_newer_kirabridge_does_not_excuse_damage(feed, monkeypatch):
    publish(feed.src, 2)
    card = next(feed.src.glob("*.kbcard"))

    def unknown(data):
        raise schema.UnsupportedCard("adapter operation is not allowed")

    monkeypatch.setattr(package, "load", unknown)
    with pytest.raises(schema.CardError, match="no Atlas card fits"):
        github.update(feed.root)
    card.write_bytes(b"bad")
    with pytest.raises(schema.CardError, match="checksum mismatch"):
        github.update(feed.root)
    assert not (library.github_root(feed.root, "macos") / "current").exists()


def test_local_tie_and_private_cards_preserved(feed):
    local = library.add(feed.root, package.build(tool_card()))
    publish(feed.src, 2)
    assert github.update(feed.root)["local"] == 1
    assert search.index(feed.root).by_id["macos.cp"]["sha256"] == local["sha256"]


def test_no_foreign_platform_or_implicit_download(feed, monkeypatch):
    monkeypatch.setattr(runtime, "host_platform", lambda: "linux")
    assert cli.execute(SimpleNamespace(action="github", commit=None))["failed"]
    assert not feed.calls and not feed.root.exists()


@pytest.mark.parametrize(
    "query",
    [
        "Finder nicht löschen, dann umbenennen",
        'Create a note "one then two"',
        "If the folder exists then delete the file",
        "Kopieren oder löschen, danach die Datei öffnen",
    ],
)
def test_ambiguous_orders_never_become_steps(feed, query):
    result = search.workflow(feed.root, query, language="de", limit=3, offset=0)
    assert result == {"workflow": [], "requires_clarification": True, "executed": False}


def test_better_wheel_receipts_survive_later_wheel_upgrade(feed, monkeypatch, tmp_path):
    archive, _ = publish(feed.src, 2)
    github.update(feed.root)
    old = package.read(archive)
    wheel = tmp_path / "upgraded"
    (wheel / "search").mkdir(parents=True)
    pkg, _ = emit(
        wheel,
        old["card"],
        receipts=[*old["receipts"], {**old["receipts"][0], "runs": 7, "passed": 7}],
    )
    monkeypatch.setattr(library, "_BUNDLED", wheel)
    assert runtime.find("macos.cp")["sha256"] == schema.digest(pkg.read_bytes())


def test_hot_generation_is_not_reused_after_corruption(feed):
    publish(feed.src, 2)
    github.update(feed.root)
    assert search.index(feed.root).by_id
    folder = library.github_root(feed.root, "macos")
    snapshot = folder / (folder / "current").read_text()
    raw = snapshot.read_bytes()
    snapshot.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    assert not search.index(feed.root).by_id
    assert library.card(feed.root, "macos", "macos.cp") is None
    snapshot.write_bytes(raw)
    assert search.index(feed.root).by_id


def test_workflow_explicit_id_switches_app_and_quoted_text_is_not_split(feed):
    from test_appcards import card

    library.add(feed.root, package.build(tool_card()))
    library.add(feed.root, package.build(card()))
    for query in ("Create 'one then two'", "Notiz ‚eins dann zwei‘ erstellen"):
        assert not search.workflow(feed.root, query, language="de", limit=3, offset=0)["workflow"]
    result = search.workflow(
        feed.root,
        "macos.cp/copy-file then macos.test.app/get.file.name",
        language="en",
        limit=3,
        offset=0,
    )
    assert [row["results"][0]["card_id"] for row in result["workflow"]] == [
        "macos.cp",
        "macos.test.app",
    ]


@pytest.mark.skipif(not os.environ.get("KIRABRIDGE_ATLAS_DIST"), reason="external Atlas archives")
@pytest.mark.parametrize(
    ("language", "query", "expected"),
    [
        [
            "de",
            "Wie groß ist die Datei im Finder, dann benenne die Datei um",
            ["finder/get.file.size", "finder/set.file.name"],
        ],
        [
            "en",
            "Duplicate the file in Finder then rename the file",
            ["finder/script.duplicate", "finder/set.file.name"],
        ],
        [
            "en",
            "List all tabs in Safari, then create a new folder in Notes",
            ["safari.tabs/tabs", "notes.text/create_folder"],
        ],
        [
            "de",
            "Zeige mir die Spuren in Logic Pro, danach liste die Tabs in Safari auf",
            ["logic10.live/tracks", "safari.tabs/tabs"],
        ],
        [
            "de",
            "Wann beginnt der Termin im Kalender, dann zeig mir die Dateigröße im Finder",
            ["ical/get.event.start-date", "finder/get.file.size"],
        ],
        [
            "en",
            "Where is my Calendar event taking place? Then show the file size in Finder",
            ["ical/get.event.location", "finder/get.file.size"],
        ],
        [
            "de",
            "Im Finder die Datei duplizieren, danach im Finder die Datei umbenennen, "
            "dann in Safari die Tabs auflisten",
            ["finder/script.duplicate", "finder/set.file.name", "safari.tabs/tabs"],
        ],
        [
            "en",
            "List the tabs in Safari then show the tracks in Logic Pro "
            "then create a folder in Notes",
            ["safari.tabs/tabs", "logic10.live/tracks", "notes.text/create_folder"],
        ],
        [
            "de",
            "Öffne in Safari einen neuen Tab und zeige anschließend die Dateigröße im Finder",
            ["safari.tabs/open", "finder/get.file.size"],
        ],
        [
            "en",
            "First list open tabs in Safari, "
            "next show the file size in Finder, finally create a folder in Notes",
            ["safari.tabs/tabs", "finder/get.file.size", "notes.text/create_folder"],
        ],
        [
            "de",
            "Zuerst die Dateigröße im Finder anzeigen, "
            "danach die Datei umbenennen und zum Schluss die Tabs in Safari auflisten",
            ["finder/get.file.size", "finder/set.file.name", "safari.tabs/tabs"],
        ],
        [
            "en",
            "1. List open tabs in Safari\n2. Show file size in Finder\n3. Create a folder in Notes",
            ["safari.tabs/tabs", "finder/get.file.size", "notes.text/create_folder"],
        ],
        [
            "de",
            "1. Liste die offenen Tabs in Safari auf\n2. "
            "Wie groß ist die Datei im Finder?\n3. Erstelle einen Ordner in Notizen",
            ["safari.tabs/tabs", "finder/get.file.size", "notes.text/create_folder"],
        ],
        [
            "en",
            "In Finder, duplicate the file, then rename it, then show its size",
            ["finder/script.duplicate", "finder/set.file.name", "finder/get.file.size"],
        ],
        [
            "de",
            "Dupliziere im Finder die Datei, benenne sie dann um und zeige mir danach ihre Größe",
            ["finder/script.duplicate", "finder/set.file.name", "finder/get.file.size"],
        ],
    ],
)
def test_real_catalog_workflow_lookup(tmp_path, monkeypatch, language, query, expected):
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(library, "_BUNDLED", Path(os.environ["KIRABRIDGE_ATLAS_DIST"]))
    result = search.workflow(tmp_path, query, language=language, limit=5, offset=0)
    assert not result["executed"]
    assert [
        row["results"][0]["card_id"] + "/" + row["results"][0]["action_id"]
        for row in result["workflow"]
    ] == ["macos.com.apple." + key for key in expected]


@pytest.mark.skipif(not os.environ.get("KIRABRIDGE_ATLAS_DIST"), reason="external Atlas archives")
@pytest.mark.parametrize(
    ("query", "card_id", "action_id"),
    [
        (
            "Ergänze die bestehende Notiz in Notizen um einen Absatz.",
            "macos.com.apple.notes.text",
            "append",
        ),
        (
            "Plattenbelegung einer Datei im Finder",
            "macos.com.apple.finder",
            "get.file.physical-size",
        ),
        ("Welche Tabs sind in Safari geöffnet?", "macos.com.apple.safari.tabs", "tabs"),
    ],
)
def test_german_action_or_state(tmp_path, monkeypatch, query, card_id, action_id):
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(library, "_BUNDLED", Path(os.environ["KIRABRIDGE_ATLAS_DIST"]))
    hit = search.find(tmp_path, query, catalog_only=True, compact=True)["results"][0]
    assert (hit["card_id"], hit["action_id"]) == (card_id, action_id)


@pytest.mark.parametrize(
    "query",
    [
        "1. Open Safari\n3. Create a folder in Notes",
        "1. Open Safari\n1. Create a folder in Notes",
        "Zuerst in Safari Tabs öffnen, falls möglich danach einen Ordner anlegen",
        'First search for "one, next two", finally open Safari',
    ],
)
def test_uncertain_workflows_require_clarification(tmp_path, query):
    assert search.workflow(tmp_path, query, language="en", limit=3, offset=0) == {
        "workflow": [],
        "executed": False,
        "requires_clarification": True,
    }


@pytest.mark.parametrize("query", ["Show the next tab in Safari", "In Safari, next tab"])
def test_next_tab_is_not_a_sequence(tmp_path, query):
    assert search.workflow(tmp_path, query, language="en", limit=3, offset=0) is None
