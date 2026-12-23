import plistlib
import sqlite3

from kirabridge.logicgen import api, catalog, packs, scan


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(value))


def test_modern_offers_file_evidence_and_member_search(tmp_path, monkeypatch):
    bundle = tmp_path / "Logic Library.bundle"
    definitions = bundle / "Application Support/Package Definitions"
    _write(
        definitions / "ml_offer.plist",
        {
            "Bundle Identifier": "offer",
            "Bundle Name": "Fresh Pack",
            "PackageVersion": 2,
            "DownloadSize": 1000,
            "DownloadName": "keep-private.aar",
        },
    )
    _write(
        definitions / "ml_installed.plist",
        {
            "Bundle Identifier": "existing",
            "Bundle Name": "Existing Pack",
            "PackageVersion": -2,
            "FileChecks": [
                "./Apple Loops/Other/Spring Bass.caf",
                "./Apple Loops/Other/Missing.caf",
                "../outside.caf",
            ],
        },
    )
    audio = bundle / "Apple Loops/Other/Spring Bass.caf"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"not read by pack metadata")
    (tmp_path / "outside.caf").write_bytes(b"must not count")
    monkeypatch.setattr(packs, "CACHE", tmp_path / "no-cache")
    monkeypatch.setattr(catalog.plugins_mod, "LOGIC_APP", str(tmp_path / "No Logic.app"))
    root = scan.Root(
        "library_bundle",
        str(bundle),
        ("Apple Loops", "Application Support/Package Definitions"),
        "",
        0,
    )
    computed = catalog.build_catalog(roots=[root], index_path=":memory:")
    monkeypatch.setattr(api, "_CATALOG", computed)

    offer = api.catalog_search("fresh", kind="sound_pack")["results"][0]
    assert offer["offer"]["catalogued"] and offer["offer"]["currently_downloadable"] is None
    assert offer["availability"]["state"] == "unknown"
    assert offer["availability"]["installed"] is None
    assert offer["update"]["state"] == "unknown"
    assert "keep-private.aar" not in repr(offer)

    matches = api.catalog_search("spring bass", kind="sound_pack", nonblocking=True)["results"]
    assert [r["matches_by"] for r in matches] == ["exact_member_name"]
    result = api.catalog_get(matches[0]["id"], alternatives=True, nonblocking=True)
    assert result["entry"]["availability"]["state"] == "some_checks_present"
    assert result["entry"]["availability"]["checks_present"] == 1
    assert result["entry"]["membership"]["known_members"] == 2
    assert result["alternatives"] == [] and result["applied"] is False
    denied = api.catalog_get(matches[0]["id"], visible=lambda _: False)["entry"]
    assert denied["offer"]["catalogued"] is True
    assert denied["availability"]["checks_present"] is None
    assert all(row["found_locally"] is None for row in denied["membership"]["examples"])
    assert "outside.caf" not in repr(result)
    assert not api.catalog_search("spring bass-ish", kind="sound_pack")["results"]


def test_legacy_exact_join_update_and_same_category_alternatives(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    base = tmp_path / "Allowed legacy"
    base.mkdir()
    target = base / "Missing.wav"
    candidate = base / "Present.wav"
    candidate.write_bytes(b"not read")
    no_receipt = base / "Unknown.wav"
    no_receipt.write_bytes(b"not read")
    outside = tmp_path / "Unsafe.wav"
    outside.write_bytes(b"should not be trusted")
    names = {
        "Wanted": ("com.apple.pkg.Wanted", target),
        "Alternate": ("com.apple.pkg.Alternate", candidate),
        "Unknown": ("com.apple.pkg.Unknown", no_receipt),
        "Outside": ("com.apple.pkg.Outside", outside),
    }
    groups = [
        {
            "Name": "SoundPacks",
            "SubContent": [{"Name": name, "Packages": [name]} for name in names],
        }
    ]
    stock = {
        "ConfigVersion": "20",
        "Content": {"en": groups},
        "Packages": {
            k: {"PackageID": pid, "FileCheck": str(p), "PackageVersion": 2}
            for k, (pid, p) in names.items()
        },
    }
    _write(cache / packs.LEGACY_CATALOG, stock)
    db = cache / (packs.LEGACY_CATALOG + "_PackageContents.db")
    with sqlite3.connect(db) as con:
        con.executescript(
            "CREATE TABLE packages(packageId INTEGER PRIMARY KEY, packageName TEXT);"
            "CREATE TABLE assets(assetId INTEGER PRIMARY KEY, packageId INTEGER, path TEXT);"
            "CREATE TABLE dbinfo(type TEXT,value TEXT);"
        )
        con.executemany(
            "INSERT INTO dbinfo VALUES (?,?)",
            [("plist", packs.LEGACY_CATALOG + ".plist"), ("version", "19")],
        )
        for i, (k, (_, p)) in enumerate(names.items(), 1):
            con.execute("INSERT INTO packages VALUES (?,?)", (i, k))
            con.execute("INSERT INTO assets VALUES (?,?,?)", (i, i, str(p)[::-1]))
    monkeypatch.setattr(packs, "CACHE", cache)
    monkeypatch.setattr(packs, "LEGACY_ROOTS", (str(base),))
    monkeypatch.setattr(
        packs, "_pkgutil", lambda *args: b"com.apple.pkg.Wanted\n" if args == ("--pkgs",) else b""
    )
    monkeypatch.setattr(
        packs, "_receipt_version", lambda name: "1.5" if name.endswith("Wanted") else None
    )
    computed = catalog.build_catalog(roots=[], index_path=":memory:")
    monkeypatch.setattr(api, "_CATALOG", computed)

    matches = api.catalog_search("missing.wav", kind="sound_pack")["results"]
    assert [r["id"] for r in matches] == ["sound_pack:legacy:Wanted"]
    wanted = api.catalog_get(matches[0]["id"], alternatives=True)
    entry = wanted["entry"]
    assert entry["update"] == {"state": "newer_version_in_catalog", "receipt_comparisons": 1}
    assert entry["offer"]["source"] == "apple_cached_legacy_catalog"
    assert entry["membership"]["source_version"] == "19"
    assert entry["membership"]["known_members"] == 1
    assert entry["availability"]["installed"] is None
    assert wanted["match_evidence"] == "same_apple_catalog_category" and not wanted["applied"]
    assert {r["name"] for r in wanted["alternatives"]} == {"Alternate", "Unknown"}
    assert api.catalog_get("sound_pack:legacy:Unknown")["entry"]["update"]["state"] == "unknown"

    # Version fields are deliberately different between the vendor's plist and DB.
    # An unexpected dbinfo target is disallowed even if all package keys still join.
    with sqlite3.connect(db) as con:
        con.execute("UPDATE dbinfo SET value='wrong' WHERE type='plist'")
    newer = catalog.build_catalog(roots=[], index_path=":memory:")
    assert newer.sound_packs.legacy_db is None
