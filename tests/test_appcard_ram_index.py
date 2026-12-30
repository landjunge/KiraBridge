"""One process, synthetic stores. Never start, grant access to or operate an app."""

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_appcard_run import finder_card
from test_appcards import card
from test_bundled_macos_cards import emit

from kirabridge.appcards import execute, library, package, queries, runtime, schema, search
from kirabridge.bridge_core.models import BridgeError
from kirabridge.read_query import ReadQuery, read_query_async


@pytest.fixture
def store(tmp_path, monkeypatch):
    root, wheel = tmp_path / "store", tmp_path / "wheel"
    (wheel / "search").mkdir(parents=True)
    monkeypatch.setattr(library, "_BUNDLED", wheel)
    monkeypatch.setattr(runtime, "store", lambda: root)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(runtime, "ranked", lambda _: pytest.fail("unexpected device probe"))
    return root


def test_background_load_is_shared_and_does_not_hold_execution_lock(store, monkeypatch):
    emit(library._BUNDLED, card())
    started, release = threading.Event(), threading.Event()
    reads = []
    original = package.read

    def slow(path):
        reads.append(path)
        started.set()
        if not release.wait(5):
            raise TimeoutError
        return original(path)

    monkeypatch.setattr(package, "read", slow)
    worker = search.prewarm()
    assert started.wait(5)
    try:
        assert search.prewarm(store) is worker
        assert search._lock.acquire(timeout=1)
        search._lock.release()
    finally:
        release.set()
    worker.join(5)
    assert not worker.is_alive() and not store.exists()

    def unexpected(*args):
        pytest.fail("unchanged catalog was rebuilt")

    monkeypatch.setattr(search, "_build", unexpected)
    with ThreadPoolExecutor(max_workers=6) as pool:
        copies = list(pool.map(search.index, [store] * 12))
    assert len(reads) == 1 and all(c is copies[0] for c in copies)
    assert search.find(store, "Wellenreiter", compact=True)["total"] == 1


@pytest.mark.parametrize("target", ["wheel", "local", "SHA256SUMS", "index", "companion"])
def test_prewarm_retries_transient_io_errors_without_file_change(store, monkeypatch, target):
    wheel = library._BUNDLED
    if target == "local":
        library.add(store, package.build(card()))
        path = store / "macos" / card()["id"] / "1.kbcard"
    else:
        archive, side = emit(wheel, card())
        path = {
            "wheel": archive,
            "SHA256SUMS": wheel / "SHA256SUMS",
            "index": side.parent / "index.json",
            "companion": side,
        }[target]
    original = Path.open
    failures = []

    def once(self, *args, **kwargs):
        if self == path and not failures:
            failures.append(self)
            raise OSError("temporarily unavailable")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", once)
    worker = search.prewarm()
    worker.join(5)
    assert not worker.is_alive() and failures == [path]
    detail = search.card_details(store, card()["id"])
    if target != "local":
        assert detail["actions"][0]["title"] == "Wellenreiter"
    assert search.index(store).revision.complete


def test_wheel_parent_becoming_symlink_and_back_invalidates_hot_index(store, monkeypatch):
    parent = store.parent / "bundled"
    wheel = parent / "macos"
    (wheel / "search").mkdir(parents=True)
    monkeypatch.setattr(library, "_BUNDLED", wheel)
    emit(wheel, card())
    assert search.index(store)
    backup = parent.rename(store.parent / "hidden")
    parent.symlink_to(backup, target_is_directory=True)
    assert not search.index(store)
    assert library.card(store, "macos", card()["id"]) is None
    parent.unlink()
    backup.rename(parent)
    assert search.index(store)


def test_prewarm_defers_incoming_import_until_normal_lookup(store):
    path = store / "incoming" / "new.kbcard"
    path.parent.mkdir(parents=True)
    path.write_bytes(package.build(card()))
    search.prewarm().join(5)
    assert not (store / "macos").exists()
    assert search.card_details(store, card()["id"])["card_version"] == 1
    assert (store / "macos").is_dir()


def test_refresh_during_build_retries_and_never_publishes_stale_bytes(store, monkeypatch):
    library.add(store, package.build(card()))
    original = search.document
    changed = False

    def replace(*args):
        nonlocal changed
        if not changed:
            changed = True
            library.add(store, package.build(card(version=2)))
        return original(*args)

    monkeypatch.setattr(search, "document", replace)
    assert search.card_details(store, card()["id"])["card_version"] == 2


def test_warm_wheel_rechecks_changed_source_index_and_regular_files(store):
    wheel = library._BUNDLED
    archive, side = emit(wheel, card())
    search.prewarm().join(5)

    def title():
        return search.card_details(store, card()["id"])["actions"][0]["title"]

    assert title() == "Wellenreiter"
    index = side.parent / "index.json"
    original = index.read_bytes()
    index.write_text("{}")
    assert title() != "Wellenreiter"
    index.write_bytes(original)
    assert title() == "Wellenreiter"
    previous = side.stat()
    side.write_bytes(b" " * previous.st_size)
    os.utime(side, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert title() != "Wellenreiter"
    emit(wheel, card(), label="Erneuert")
    assert title() == "Erneuert"
    sums = wheel / "SHA256SUMS"
    data = sums.read_bytes()
    sums.unlink()
    with pytest.raises(schema.CardError):
        title()
    sums.write_bytes(data)
    assert title() == "Erneuert"
    moved = archive.rename(wheel.parent / archive.name)
    archive.symlink_to(moved)
    with pytest.raises(schema.CardError):
        title()


@pytest.mark.parametrize("target", ["sources.json", "SHA256SUMS", "test.kbcard", "evolution.json"])
def test_retry_for_configured_sources_and_local_terms(store, monkeypatch, target):
    source = store.parent / "source"
    source.mkdir()
    payload = package.build(card())
    (source / "test.kbcard").write_bytes(payload)
    (source / "SHA256SUMS").write_text(schema.digest(payload) + "  test.kbcard\n")
    library.add_source(store, source)
    (store / "evolution.json").write_text('{"format":"kb-discovery-delta/1","changes":{}}')
    original = Path.open

    def blocked(self, *args, **kwargs):
        if self.name == target:
            raise OSError("temporarily unavailable")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", blocked)
        first = search.index(store)
        assert not first.revision.complete
        if target != "evolution.json":
            assert not first
    recovered = search.index(store)
    assert recovered.revision.complete and recovered.version is not None
    assert recovered.by_id[card()["id"]]["sha256"] == schema.digest(payload)
    assert search.index(store) is recovered


def test_source_and_platform_isolation(store, monkeypatch):
    root2 = store.parent / "other"
    library.add(store, package.build(card()))
    assert not search.index(root2)
    assert search.index(store)
    source = store.parent / "source"
    source.mkdir()
    new = package.build(card(version=2))
    (source / "new.kbcard").write_bytes(new)
    sums = source / "SHA256SUMS"
    sums.write_text("0" * 64 + "  new.kbcard\n")
    library.add_source(store, source)
    assert search.card_details(store, card()["id"])["card_version"] == 1
    sums.write_text(schema.digest(new) + "  new.kbcard\n")
    assert search.card_details(store, card()["id"])["card_version"] == 2
    monkeypatch.setattr(runtime, "host_platform", lambda: "linux")
    assert not search.index(store)
    assert not search.index(root2)


def test_paged_exact_card_and_fresh_details(store, monkeypatch):
    c = card()
    a = c["actions"][0]
    c["actions"] = [{**a, "id": f"get.file.name{i}"} for i in range(30)]
    sha = library.add(store, package.build(c))["sha256"]
    cid = c["id"]
    page = search.card_details(store, cid, limit=500)
    assert len(page["actions"]) == page["next_offset"] == search.PAGE
    assert page["package_sha256"] == sha and page["status"] == "not_probed"
    rest = queries.answer(
        "appcard.describe",
        queries.AppCardDescribeInput(card_id=cid, offset=page["next_offset"]),
        None,
    )
    assert rest["next_offset"] is None and len(rest["actions"]) == 5
    assert page["actions"][-1]["action_id"] != rest["actions"][0]["action_id"]
    assert search.card_details(store, cid, offset=30)["actions"] == []
    with pytest.raises(schema.CardError):
        search.card_details(store, "test.app")
    with pytest.raises(schema.CardError):
        search.locate(store, cid, "get.file.name")
    aid = c["actions"][0]["id"]
    current = []

    def probe(item):
        assert len(item["card"]["actions"]) == 1
        current.append(1)
        return ({"version": "1", "build": str(len(current))}, {})

    monkeypatch.setattr(runtime, "ranked", probe)
    monkeypatch.setattr(runtime, "adapter_modules", lambda: None)
    first = search.describe(store, cid, aid)
    second = search.describe(store, cid, aid)
    assert first["app_version"] != second["app_version"]
    assert second["package_sha256"] == sha


async def test_compact_read_reauthorizes_and_detaches_answers(store, bridge, config):
    c = finder_card()
    sha = library.add(store, package.build(c))["sha256"]
    args = {"query": "Datei löschen", "compact": True}
    query = ReadQuery(operation="appcard.find", arguments=args)
    policy = config.principals["local"]
    policy.permission_level = "medium"
    policy.capabilities = ["accessibility.action"]
    hit = (await read_query_async(bridge, "local", query))["results"][0]
    assert hit["package_sha256"] == sha and hit["status"] == "not_probed"
    assert hit["required"] == hit["parameters"] == ["object"]
    assert hit["effect"] == "destructive" and "experience" not in json.dumps(hit)
    hit["parameters"].clear()
    inventory = search.find(store, compact=True)
    inventory["apps"][0]["card_id"] = "modified"
    assert search.find(store, compact=True)["apps"][0]["card_id"] == c["id"]
    assert search.find(store, **args)["results"][0]["parameters"] == ["object"]
    policy.capabilities = []
    with pytest.raises(BridgeError):
        await read_query_async(bridge, "local", query)


@pytest.mark.parametrize("value", ["", "A" * 64, "a" * 63, "a" * 64 + "\n", b"a" * 64, "z" * 64])
def test_pin_rejects_noncanonical_values(value):
    with pytest.raises(ValidationError):
        execute.AppCardRunInput(card_id="c", action_id="a", expected_package_sha256=value)


def test_package_pin_cannot_be_applied_after_intent_resolution():
    args = {"app": "Finder", "intent": "Dateiname lesen"}
    assert execute.AppCardRunInput(**args).expected_package_sha256 is None
    with pytest.raises(ValidationError, match="requires card_id and action_id"):
        execute.AppCardRunInput(**args, expected_package_sha256="a" * 64)


@pytest.mark.parametrize("batch", [False, True])
def test_pin_rejects_drift_before_route_selection_even_with_same_version(store, batch):
    c = finder_card()
    digest = library.add(store, package.build(c))["sha256"]
    args = execute.AppCardRunInput(
        card_id=c["id"], action_id=c["actions"][0]["id"], expected_package_sha256=digest
    )
    receipt = {"format": "kb-receipt/1", "action": args.action_id}
    library.add(store, package.build(c, [receipt]))
    with pytest.raises(BridgeError) as changed:
        execute.prepare(args, None, batch=batch)
    assert changed.value.code == "card_changed"
    answer = execute.preflight(args, None, batch=batch)
    assert not answer["ready"] and not answer["executed"]
    assert answer["problems"][0]["code"] == "card_changed"


def test_static_value_checks_allow_bindings_without_touching_paths(monkeypatch):
    action = {
        "params": {
            "target": {"type": "input_file"},
            "name": {"type": "text"},
            "count": {"type": "integer", "min": 1, "max": 2},
            "mode": {"type": "choice", "choices": ["text", "raw"]},
            "replace": {"type": "boolean"},
        },
        "routes": [{"kind": "cli"}],
    }
    values = {"target": "/fixture", "count": 1, "mode": "text", "replace": False}
    checked = []
    monkeypatch.setattr(execute, "check_path", lambda name, scope: checked.append(name))
    execute.check_param_values(action, values, optional=("name",))
    execute.check_param_values(action, {**values, "count": 2}, optional=("name",))
    for patch in (
        {"count": True},
        {"count": 0},
        {"count": 3},
        {"replace": 0},
        {"name": 1},
        {"mode": "other"},
        {"unknown": "x"},
    ):
        with pytest.raises(BridgeError) as err:
            execute.check_param_values(action, {**values, **patch}, optional=("name",))
        assert err.value.code == "invalid_arguments"
    for optional in ((), ("name", "extra")):
        with pytest.raises(BridgeError):
            execute.check_param_values(action, values, optional=optional)
    assert not checked
    execute.check_params({}, action, values, None, optional=("name",))
    assert checked == ["/fixture"]


def test_matching_pin_keeps_scope_enforcement(store, monkeypatch):
    c = finder_card()
    sha = library.add(store, package.build(c))["sha256"]
    args = execute.AppCardRunInput(
        card_id=c["id"],
        action_id=c["actions"][0]["id"],
        expected_package_sha256=sha,
        params={"object": "/outside/dummy"},
    )
    monkeypatch.setattr(runtime, "ranked", lambda _: (None, {}))
    from kirabridge.filesystem_manager import PathScope

    result = execute.preflight(args, PathScope([]))
    assert result["problems"][0]["code"] == "path_denied"
    assert not result["executed"]


def test_continuous_replacement_is_never_cached_as_success(store, monkeypatch):
    library.add(store, package.build(card()))
    original = search.document

    def conflict(c, *args):
        library.add(store, package.build(card(version=c["version"] + 1)))
        return original(c, *args)

    with monkeypatch.context() as patch:
        patch.setattr(search, "document", conflict)
        with pytest.raises(schema.CardError, match="changed"):
            search.index(store)
    assert search.card_details(store, card()["id"])["card_version"] == 3
