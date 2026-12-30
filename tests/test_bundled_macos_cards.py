"""A wheel's public Atlas must work offline without taking over the user's store."""

import json
import os
from pathlib import Path

import pytest
from test_appcards import card

from kirabridge.appcards import library, package, runtime, schema, search


@pytest.fixture
def paths(tmp_path, monkeypatch):
    wheel = tmp_path / "bundled" / "macos"
    (wheel / "search").mkdir(parents=True)
    root = tmp_path / "user"
    monkeypatch.setattr(library, "_BUNDLED", wheel)
    monkeypatch.setattr(runtime, "store", lambda: root)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda _: (None, {}))
    monkeypatch.setattr(runtime, "adapter_fingerprint", lambda: None)
    monkeypatch.setattr(runtime, "runner_fingerprint", lambda: None)
    return wheel, root


def emit(wheel, subject, *, label="Wellenreiter", receipts=()):
    action = subject["actions"][0]
    archive = wheel / f"{subject['id']}-{subject['version']}.kbcard"
    archive.write_bytes(package.build(subject, receipts))
    sha = schema.digest(archive.read_bytes())
    (wheel / "SHA256SUMS").write_text(f"{sha}  {archive.name}\n")
    side = wheel / "search" / archive.with_suffix(".json").name
    metadata = {
        "format": search.FORMAT,
        "card": {k: subject[k] for k in ("id", "platform", "version")},
        "app": subject["app"],
        "actions": [
            {
                "id": action["id"],
                "digest": schema.action_digest(subject, action, action["routes"][0]),
                "title": {"de": label, "en": "Surfboard"},
            }
        ],
    }
    metadata["card"]["package_sha256"] = sha
    side.write_bytes(schema.canonical(metadata))
    index = {
        "package": archive.name,
        "package_sha256": sha,
        "search": side.name,
        "search_sha256": schema.digest(side.read_bytes()),
    }
    (wheel / "search" / "index.json").write_bytes(
        schema.canonical({"format": search.FORMAT, "entries": [index]})
    )
    return archive, side


def test_read_only_wheel_across_search_preflight_and_execution_lookup(paths, monkeypatch):
    wheel, root = paths
    subject = card()
    archive, _ = emit(wheel, subject)
    sha = schema.digest(archive.read_bytes())
    # Batch preflight goes straight to the library without any preceding sync.
    assert library.card(root, "macos", subject["id"])["sha256"] == sha
    assert runtime.find(subject["id"])["sha256"] == sha
    assert runtime.catalog()["cards"][0]["id"] == subject["id"]
    for query in ("Wellenreiter", "Surfboard"):
        (hit,) = search.find(root, query, catalog_only=True)["results"]
        assert hit["action_id"] == "get.file.name"
    assert search.describe(root, subject["id"], "get.file.name")["title"] == "Wellenreiter"
    assert search.exact_find(root, "Surfboard", catalog_only=True)["results"]
    assert not root.exists() and not library.sources(root)
    snapshot = search.index(root)
    monkeypatch.setattr(package, "read", lambda _: pytest.fail("unnecessary repeat unpack"))
    assert search.index(root) is snapshot


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_no_automatic_cross_platform_catalog(paths, monkeypatch, platform):
    wheel, root = paths
    emit(wheel, card())
    monkeypatch.setattr(runtime, "host_platform", lambda: platform)
    assert not search.index(root)
    assert not list(library.cards(root, platform))
    assert not library.card(root, "macos", card()["id"])
    with pytest.raises(schema.CardError):
        runtime.find(card()["id"])
    assert not root.exists()


def test_user_conflict_and_receipts_survive_and_do_not_get_foreign_titles(paths):
    wheel, root = paths
    subject = card()
    emit(wheel, subject)
    assert search.find(root, "Wellenreiter", catalog_only=True)["results"]
    source = root.parent / "chosen"
    source.mkdir()
    proof = {"format": "kb-receipt/1", "action": "get.file.name"}
    local = package.build(card(title="PrivateName"), [proof])
    (source / "local.kbcard").write_bytes(local)
    library.add_source(root, source)
    configured = (root / "sources.json").read_bytes()
    assert not search.find(root, "Wellenreiter", catalog_only=True)["results"]
    assert search.find(root, "PrivateName", catalog_only=True)["results"]
    assert runtime.find(subject["id"])["receipts"] == [proof]
    assert "kept local package" in runtime.catalog()["problems"][0]
    assert "kept local package" in search.state(root)["problems"][0]
    assert library.sources(root) == [source.resolve()]
    assert (root / "sources.json").read_bytes() == configured
    assert (root / "macos" / subject["id"] / "1.kbcard").read_bytes() == local


def test_latest_package_wins_without_mutating_local_versions(paths):
    wheel, root = paths
    original = package.build(card())
    library.add(root, original)
    archive, _ = emit(wheel, card(version=2))
    assert runtime.find(card()["id"])["card"]["version"] == 2
    assert search.index(root)[0][0]["card"]["version"] == 2
    folder = root / "macos" / card()["id"]
    assert (folder / "1.kbcard").read_bytes() == original
    assert not (folder / "2.kbcard").exists()
    archive.write_bytes(b"corrupt")
    assert runtime.find(card()["id"])["card"]["version"] == 1
    assert search.index(root)[0][0]["card"]["version"] == 1
    emit(wheel, card(version=2))
    assert search.index(root)[0][0]["card"]["version"] == 2
    library.add(root, package.build(card(version=3)))
    assert search.index(root)[0][0]["card"]["version"] == 3
    assert runtime.find(card()["id"])["card"]["version"] == 3
    assert [i["card"]["version"] for i in library.cards(root, "macos")] == [3]


@pytest.mark.parametrize("bad", ["checksum", "platform", "unlisted", "symlink", "path"])
def test_unlisted_or_bad_package_is_never_an_active_card(paths, bad):
    wheel, root = paths
    subject = card()
    if bad == "platform":
        subject["platform"] = "windows"
    archive, _ = emit(wheel, subject)
    sums = wheel / "SHA256SUMS"
    if bad == "checksum":
        sums.write_text("0" * 64 + "  " + archive.name + "\n")
    elif bad == "unlisted":
        sums.unlink()
    elif bad == "symlink":
        target = archive.rename(wheel.parent / archive.name)
        archive.symlink_to(target)
    elif bad == "path":
        sums.write_text(sums.read_text().replace("  macos.", "  ../macos."))
    assert not search.index(root)
    assert not library.card(root, "macos", subject["id"])
    with pytest.raises(schema.CardError):
        runtime.find(subject["id"])


@pytest.mark.parametrize(
    "bad", ["digest", "index", "foreign", "app", "action", "shape", "unlisted", "symlink"]
)
def test_search_companion_is_bound_and_can_be_repaired_in_place(paths, bad):
    wheel, root = paths
    archive, side = emit(wheel, card())
    assert search.find(root, "Wellenreiter", catalog_only=True)["results"]
    path = side.parent / "index.json"
    index = json.loads(path.read_bytes())
    entry = index["entries"][0]
    meta = json.loads(side.read_bytes())
    if bad == "foreign":
        meta["card"]["id"] = "macos.someone.else"
    if bad == "app":
        meta["app"]["id"] = "someone.else"
    if bad == "shape":
        meta["actions"] = None
    if bad == "action":
        meta["actions"][0]["digest"] = "a" * 64
    if bad == "index":
        entry["package_sha256"] = "b" * 64
    if bad == "unlisted":
        index["entries"] = []
    side.write_bytes(schema.canonical(meta))
    entry["search_sha256"] = "c" * 64 if bad == "digest" else schema.digest(side.read_bytes())
    path.write_bytes(schema.canonical(index))
    if bad == "symlink":
        target = side.rename(wheel.parent / side.name)
        side.symlink_to(target)
    assert not search.find(root, "Wellenreiter", catalog_only=True)["results"]
    assert search.find(root, "get.file.name", catalog_only=True)["results"]
    assert runtime.find(card()["id"])["sha256"] == schema.digest(archive.read_bytes())
    side.unlink()
    emit(wheel, card(), label="Neuwort")
    assert search.find(root, "Neuwort", catalog_only=True)["results"]


def test_one_published_archive_in_the_wheel_layout(paths):
    if not os.environ.get("ATLAS"):
        pytest.skip("optional offline Atlas checkout")
    wheel, root = paths
    dist = Path(os.environ["ATLAS"]) / "dist" / "macos"
    name = "macos.cksum-1.kbcard"
    sums = (dist / "SHA256SUMS").read_text().splitlines()
    (wheel / "SHA256SUMS").write_text(next(row for row in sums if row.endswith("  " + name)))
    for file in (name, "search/index.json", "search/macos.cksum-1.json"):
        (wheel / file).write_bytes((dist / file).read_bytes())
    (hit,) = search.find(root, "CRC-Prüfsumme", catalog_only=True)["results"]
    assert (hit["card_id"], hit["action_id"]) == ("macos.cksum", "crc")
    assert hit["title"] == "CRC-Prüfsumme und Größe"
    assert runtime.find(hit["card_id"])["receipts"]
    assert not root.exists()
