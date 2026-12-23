"""Katalog-Tests mit selbst erzeugten Mini-Fixtures (keine echte Library nötig)."""

from __future__ import annotations

import json
import os
import struct
from concurrent.futures import ThreadPoolExecutor

import pytest

from kirabridge.logicgen import audioinfo, catalog, exs, patchfile, plugins, scan

# ----------------------------------------------------------------------------- Fixtures


def make_wav(path, rate=44100, chans=2, bits=16, frames=1000, root=None):
    align = chans * bits // 8
    data = b"\x00" * (frames * align)
    fmt = struct.pack("<HHIIHH", 1, chans, rate, rate * align, align, bits)
    chunks = (
        b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    )
    if root is not None:
        smpl = struct.pack("<9I", 0, 0, 0, root, 0, 0, 0, 1, 0) + struct.pack(
            "<6I", 0, 0, 10, 900, 0, 0
        )
        chunks += b"smpl" + struct.pack("<I", len(smpl)) + smpl
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)


def _ext80(v: float) -> bytes:
    import math

    m, e = math.frexp(v)
    e += 16382
    mant = int(m * (1 << 64))
    return struct.pack(">HQ", e, mant)


def make_aiff(path, rate=48000, chans=1, bits=24, frames=480, base_note=60):
    comm = struct.pack(">hIh", chans, frames, bits) + _ext80(rate)
    inst = (
        bytes([base_note, 0, 0, 127, 0, 127])
        + struct.pack(">h", 0)
        + struct.pack(">hhh", 0, 0, 0) * 2
    )
    ssnd = struct.pack(">II", 0, 0) + b"\x00" * (frames * chans * bits // 8)
    body = b"AIFF"
    for cid, c in ((b"COMM", comm), (b"INST", inst), (b"SSND", ssnd)):
        body += cid + struct.pack(">I", len(c)) + c + (b"\x00" if len(c) & 1 else b"")
    with open(path, "wb") as f:
        f.write(b"FORM" + struct.pack(">I", len(body)) + body)


def make_caf(path, rate=44100.0, chans=2, bits=16, frames=2000):
    desc = struct.pack(">d4sIIIII", rate, b"lpcm", 0, chans * bits // 8, 1, chans, bits)
    data = struct.pack(">I", 0) + b"\x00" * (frames * chans * bits // 8)
    with open(path, "wb") as f:
        f.write(b"caff" + struct.pack(">HH", 1, 0))
        f.write(b"desc" + struct.pack(">q", len(desc)) + desc)
        f.write(b"data" + struct.pack(">q", len(data)) + data)


def _block(btype: int, index: int, name: str, content: bytes) -> bytes:
    head = bytes([1, 1, 0, btype]) + struct.pack("<III", len(content), index, 0) + b"TBOS"
    return head + name.encode().ljust(64, b"\x00") + content


def _zone(root, klo, khi, vlo, vhi, group, sample, start=0, end=1000, loop=True, vel_on=True):
    c = bytearray(96)
    c[0] = 0x08 if vel_on else 0
    c[1], c[6], c[7], c[9], c[10] = root, klo, khi, vlo, vhi
    struct.pack_into("<IIIII", c, 12, start, end, 100, 900, 0)
    c[33] = 1 if loop else 0
    struct.pack_into("<II", c, 88, group, sample)
    return bytes(c)


def _group(vlo, vhi):
    c = bytearray(92)
    c[5], c[6] = vlo, vhi
    return bytes(c)


def _sample(path_dir: str, file_name: str):
    c = bytearray(592)
    struct.pack_into("<IIIIII", c, 0, 0, 1000, 44100, 16, 2, 2)
    c[80 : 80 + len(path_dir)] = path_dir.encode()
    c[336 : 336 + len(file_name)] = file_name.encode()
    return bytes(c)


def make_exs(path, sample_dir: str, names=("Horn_C3.wav", "Horn_C4.wav")):
    data = _block(0x00, 0xFFFFFFFF, "Test Horns", bytes(40))
    data += _block(0x01, 0, "Zone 1", _zone(48, 21, 59, 0, 127, 0, 0, vel_on=False))
    data += _block(0x01, 1, "Zone 2", _zone(60, 60, 96, 0, 127, 1, 1, vel_on=False))
    data += _block(0x02, 0, "Horn_sus_mf", _group(0, 88))
    data += _block(0x02, 1, "Horn_sus_f", _group(89, 127))
    for i, n in enumerate(names):
        data += _block(0x03, i, n, _sample(sample_dir, n))
    with open(path, "wb") as f:
        f.write(data)


@pytest.fixture()
def library(tmp_path):
    a = tmp_path / "LibA"  # entspricht Logic Pro Library.bundle
    b = tmp_path / "LibB"  # entspricht /Library/Application Support/Logic
    cst_rel = "Channel Strip Settings/Instrument/10 Orchestral/02 Brass/Test Horn Legato.cst"
    cst_bytes = (
        b"\x00"
        * 16
        + b"Instrument 1\x00Test Horn Legato.cst\x00EXS24\x00MELCPMAS1MASTest Horns.exs\x00"
        b"Channel EQ\x00Compressor\x00"
    )
    for base in (a, b):
        p = base / cst_rel
        p.parent.mkdir(parents=True)
        p.write_bytes(cst_bytes)
    si = b / "Sampler Instruments/09 Orchestral/02 Brass"
    si.mkdir(parents=True)
    sd = b / "EXS Factory Samples/Orchestral/Test Horns"
    sd.mkdir(parents=True)
    make_wav(sd / "Horn_C3.wav", root=48)
    make_exs(si / "Test Horns.exs", "/Old/Location/Test Horns")
    # zweites Instrument mit fehlendem Sample
    make_exs(si / "Broken.exs", "/Old/Location", names=("Horn_C3.wav", "Nowhere_X1.wav"))
    # Patch-Bundle
    pb = a / "Patches/Instrument/Brass/Test Horn.patch"
    pb.mkdir(parents=True)
    (pb / "#Root.cst").write_bytes(cst_bytes)
    import plistlib

    (pb / "data.plist").write_bytes(
        plistlib.dumps(
            {
                "channels": [
                    {
                        "Filename": "#Root.cst",
                        "Root": 1,
                        "Channel_name": "Test Horn",
                        "Channel_sends": [],
                    }
                ]
            }
        )
    )
    roots = (
        scan.Root(
            "library_bundle", str(a), ("Patches", "Channel Strip Settings", "Samples"), "A", 0
        ),
        scan.Root(
            "logic_app_support",
            str(b),
            ("Channel Strip Settings", "Sampler Instruments", "EXS Factory Samples"),
            "B",
            1,
        ),
    )
    return {
        "tmp": tmp_path,
        "a": a,
        "b": b,
        "roots": roots,
        "index": str(tmp_path / "idx.sqlite"),
        "cst_rel": cst_rel,
        "sd": sd,
        "si": si,
    }


# ----------------------------------------------------------------------------- Audio


def test_audio_headers(tmp_path):
    make_wav(tmp_path / "a.wav", frames=44100, root=60)
    make_aiff(tmp_path / "b", frames=480)  # ohne Endung, Inhalt entscheidet
    make_caf(tmp_path / "c.caf", frames=2205)
    (tmp_path / "d.aaz").write_bytes(b"AAZ\x11" + b"\x00" * 64)
    w = audioinfo.read_audio_info(str(tmp_path / "a.wav"))
    assert (w["format"], w["sample_rate"], w["channels"], w["bit_depth"], w["frames"]) == (
        "wav",
        44100,
        2,
        16,
        44100,
    )
    assert w["duration_s"] == 1.0 and w["root_note"] == 60 and w["loops"][0]["end"] == 900
    a = audioinfo.read_audio_info(str(tmp_path / "b"))
    assert (a["format"], a["sample_rate"], a["channels"], a["bit_depth"], a["root_note"]) == (
        "aiff",
        48000,
        1,
        24,
        60,
    )
    assert a["duration_s"] == 0.01
    c = audioinfo.read_audio_info(str(tmp_path / "c.caf"))
    assert (c["format"], c["codec"], c["frames"], c["duration_s"]) == ("caf", "pcm", 2205, 0.05)
    d = audioinfo.read_audio_info(str(tmp_path / "d.aaz"))
    assert d["readable"] is False and "Alchemy" in d["error"]
    (tmp_path / "e.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEjunk")
    assert audioinfo.read_audio_info(str(tmp_path / "e.wav"))["readable"] is False


# ----------------------------------------------------------------------------- EXS


def test_exs_parse(tmp_path):
    make_exs(tmp_path / "t.exs", "/Some/Dir")
    info = exs.parse_exs(str(tmp_path / "t.exs"))
    assert info["byte_order"] == "little" and info["instrument_name"] == "Test Horns"
    assert len(info["zones"]) == 2 and len(info["groups"]) == 2 and len(info["samples"]) == 2
    z = info["zones"][1]
    assert (z["root_note"], z["key_low"], z["key_high"], z["loop_on"], z["sample_index"]) == (
        60,
        60,
        96,
        True,
        1,
    )
    assert z["effective_velocity"] == [89, 127]
    assert info["key_range"] == [21, 96]
    assert info["velocity_layers"] == [(0, 88), (89, 127)]
    assert info["articulations"] == ["sustain"]
    refs = exs.sample_refs(info)
    assert refs[0]["expected_path"] == "/Some/Dir/Horn_C3.wav" and refs[0]["zones"] == [0]


def test_exs_bad_magic():
    with pytest.raises(exs.ExsError):
        exs.parse_exs_bytes(b"\x01\x01\x00\x00" + b"\x00" * 12 + b"XXXX" + b"\x00" * 100)


# ----------------------------------------------------------------------------- Presets


def test_pst_and_string_scan(tmp_path):
    vals = [0.0, -20.0, 2.0, 15.0, 50.0]
    data = (
        struct.pack("<III", 24 + 4 * len(vals), 1, len(vals)) + b"GAMETSPP" + struct.pack("<I", 154)
    )
    data += struct.pack(f"<{len(vals)}f", *vals)
    (tmp_path / "c.pst").write_bytes(data)
    r = plugins.read_pst(
        str(tmp_path / "c.pst"), [{"id": 0, "name": "Threshold"}, {"id": 2, "name": "Attack"}]
    )
    assert r["readable"] and r["plugin_code"] == 154
    assert [(p["name"], p["value"]) for p in r["parameters"]] == [
        ("Threshold", -20.0),
        ("Attack", 15.0),
    ]
    s = patchfile.string_scan_cst(
        b"\x00MELCPMAS1MASFoo Bar.exs\x00/Library/Audio/IR/x.SDIR\x00EXS24\x00", {"EXS24"}
    )
    assert s["refs"] == ["Foo Bar.exs", "/Library/Audio/IR/x.SDIR"] and s["plugins_mentioned"] == [
        "EXS24"
    ]
    assert plugins.plugin_id("Channel EQ") == "logic:channel-eq"
    assert (
        plugins.plugin_role("Arpeggiator") == "midi_fx"
        and plugins.plugin_role("Sampler") == "instrument"
    )


# ----------------------------------------------------------------------------- Katalog


def test_catalog_link_dedupe_and_status(library, monkeypatch):
    monkeypatch.setattr(plugins, "logic_internal_plugins", lambda: [])
    cat = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    cid = "cst:instrument/orchestral/brass/test-horn-legato"
    e = cat.get(cid)
    assert e is not None, [x["id"] for x in cat.search("horn")]
    assert len(e["locations"]) == 2  # Doppelung LibA/LibB = ein Eintrag
    assert e["locations"][0]["root"] == "library_bundle"
    assert e["instrument"]["plugin_id"] == "logic:sampler"
    exs_ref = [r for r in e["preset_refs"] if r["kind"] == "exs"][0]
    assert exs_ref["exists"] and exs_ref["id"] == "exs:orchestral/brass/test-horns"
    assert e["family"] == "Instrument/Orchestral/Brass" and e["articulation"] == "legato"
    assert e["key_range"] == [21, 96]
    by = {s["file_name"]: s for s in e["samples"]}
    assert by["Horn_C3.wav"]["exists"] and by["Horn_C3.wav"]["sample_rate"] == 44100
    assert by["Horn_C3.wav"]["path"].endswith(
        "EXS Factory Samples/Orchestral/Test Horns/Horn_C3.wav"
    )
    assert by["Horn_C4.wav"]["exists"] is False
    assert any(m["type"] == "sample" and m["name"] == "Horn_C4.wav" for m in e["missing"])
    assert e["status"]["found"] and e["status"]["resolved"] is False
    assert e["status"]["loaded_in_logic"] is False and e["status"]["audible_verified"] is False
    assert {x["plugin_id"] for x in e["effects"]} >= {"logic:channel-eq", "logic:compressor"}
    # Patch -> #Root.cst -> exs
    p = cat.get("patch:instrument/brass/test-horn")
    assert p and p["instrument"]["plugin_id"] == "logic:sampler" and p["samples"]
    # referenzierte Samples + portable Assets (keine Kopie)
    rs = cat.referenced_samples(cid)
    assert rs["present"] == 1 and rs["missing"][0]["file_name"] == "Horn_C4.wav"
    pa = cat.portable_assets([cid])
    assert pa["file_count"] == 1 and pa["copy"] is False and "Apple" in pa["license_note"]


def test_search_compact_paged_and_json(library):
    cat = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    page = cat.search_page("horn", limit=2, offset=0)
    json.dumps(page)
    assert page["total"] >= 3 and len(page["results"]) == 2
    assert page["results"][0]["line"].count(" | ") == 7
    only = cat.search("horn", kind="exs")
    assert {r["kind"] for r in only} == {"exs"}
    assert cat.search("horn", family="Brass")
    assert cat.search("", kind="sample")  # Samples nur auf Anfrage


def test_mark_verified_only_explicit(library):
    cat = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    cid = "exs:orchestral/brass/test-horns"
    with pytest.raises(ValueError):
        cat.mark_verified(cid, "audible_verified", "")
    with pytest.raises(ValueError):
        cat.mark_verified(cid, "resolved", {"x": 1})
    cat.mark_verified(cid, "loaded_in_logic", {"project": "t.logicx", "readback": "Test Horns"})
    st = catalog.load_catalog(library["index"]).get(cid)["status"]
    assert st["loaded_in_logic"]["value"] is True and st["audible_verified"] is False


def test_lazy_lookup_and_lazy_audio_work_across_mcp_threads(library):
    initial = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    initial.con.close()
    cid = "cst:instrument/orchestral/brass/test-horn-legato"
    with ThreadPoolExecutor(max_workers=2) as workers:
        # The MCP cache is built in whichever worker handles the first request.
        cat = workers.submit(catalog.load_catalog, library["index"]).result()
        entry = cat.get(cid)
        assert entry["samples"][0]["sample_rate"] == 44100
        assert "sample" not in cat._loaded
        before = cat.search_page("horn")["results"]
        workers.submit(cat.mark_verified, cid, "loaded_in_logic", {"project": "test"}).result()
        after = cat.search_page("horn")["results"]
        assert [row["id"] for row in before] == [row["id"] for row in after]
        marked = next(row for row in after if row["id"] == cid)
        assert marked["status"]["loaded_in_logic"]["value"] is True


def test_incremental_rescan_move_delete_symlink(library):
    c1 = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    first = c1.scan_stats
    assert first["parsed"] == first["walked"]
    c2 = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    assert c2.scan_stats["parsed"] == 0 and c2.scan_stats["reused"] == first["walked"]
    # verschieben -> ohne Neulesen nachgezogen
    sd = library["sd"]
    (sd / "Moved").mkdir()
    os.rename(sd / "Horn_C3.wav", sd / "Moved" / "Horn_C3.wav")
    # löschen
    os.remove(library["si"] / "Broken.exs")
    # Symlink nach außen wird nicht verfolgt
    ext = library["tmp"] / "outside"
    ext.mkdir()
    make_wav(ext / "Evil.wav")
    os.symlink(ext, sd / "link")
    c3 = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    s = c3.scan_stats
    assert s["reused_moved"] == 1 and s["parsed"] == 0 and s["removed"] == 2
    assert any(p.endswith("link") for p in s["skipped_symlink"] + s["skipped_external"])
    assert c3.get("exs:orchestral/brass/broken") is None
    smp = {x["file_name"]: x for x in c3.get("exs:orchestral/brass/test-horns")["samples"]}
    assert smp["Horn_C3.wav"]["path"].endswith("Moved/Horn_C3.wav")
    # veränderte Datei wird neu gelesen
    make_wav(sd / "Moved" / "Horn_C3.wav", rate=48000, root=48)
    os.utime(sd / "Moved" / "Horn_C3.wav", ns=(1, 2))
    c4 = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    assert c4.scan_stats["parsed"] == 1


def test_resolve_path_content_var_and_export(library, tmp_path):
    assert catalog.expand_content_vars(
        "${CONTENT_iOS:Logic Pro Library.bundle}/Samples/x.wav"
    ) == os.path.join(os.path.expanduser("~"), "Music/Logic Pro Library.bundle/Samples/x.wav")
    cat = catalog.build_catalog(roots=library["roots"], index_path=library["index"])
    e = cat.resolve_path(str(library["b"] / library["cst_rel"]))
    assert e and e["id"] == "cst:instrument/orchestral/brass/test-horn-legato"
    out = tmp_path / "cat.json"
    r = cat.export_json(str(out))
    doc = json.loads(out.read_text())
    assert (
        doc["schema"] == "kira.logicgen.catalog" and doc["schema_version"] == 1 and r["entries"] > 0
    )
    with pytest.raises(FileExistsError):
        cat.export_json(str(out))


def test_extra_roots_and_extension_less_sample(library, tmp_path):
    extra = tmp_path / "Extra"
    (extra / "Samples").mkdir(parents=True)
    make_aiff(extra / "Samples" / "Nowhere_X1")  # ohne Endung, Name ohne .wav
    cat = catalog.build_catalog(
        roots=library["roots"], extra_roots=[str(extra)], index_path=library["index"]
    )
    smp = {s["file_name"]: s for s in cat.get("exs:orchestral/brass/broken")["samples"]}
    assert smp["Nowhere_X1.wav"]["exists"] and smp["Nowhere_X1.wav"]["match"].startswith("stem")


def test_ref_cleaning_and_legacy_content_paths():
    assert catalog.clean_ref("MELCPMAS3MASSpacious.exs") == "Spacious.exs"
    assert catalog.clean_ref("ZCLEMSAMPSAM1Yamaha Grand Piano.exs") == "Yamaha Grand Piano.exs"
    assert catalog.clean_ref("MASTER.exs") == "MASTER.exs"
    assert (
        catalog.clean_ref("SNsShpe = Alchemy/Libraries/WaveNoise/White.wav")
        == "Alchemy/Libraries/WaveNoise/White.wav"
    )
    m = catalog.map_legacy_content_path(
        catalog._LEGACY_CONTENT + "Samples/Alchemy Samples/Bass/x.caf"
    )
    assert m[0].endswith("Logic Pro Library.bundle/Samples/Alchemy Samples/Bass/x.caf")
    assert m[1] == "/Library/Application Support/Logic/Alchemy Samples/Bass/x.caf"


def test_alchemy_preset_links_samples(library):
    pdir = library["a"] / "Plug-In Settings/Alchemy/Pads"
    pdir.mkdir(parents=True)
    (pdir / "Glow.acp").write_text(
        "\r\n<alchemypreset>\r\nVersion = 166\r\nName = Glow\r\n"
        "SFile = " + catalog._LEGACY_CONTENT + "Samples/Alchemy Samples/Pads/Glow C3.caf\r\n"
        "SNsShpe = Alchemy/Libraries/WaveNoise/White.wav\r\n"
    )
    sdir = library["a"] / "Samples/Alchemy Samples/Pads"
    sdir.mkdir(parents=True)
    make_wav(sdir / "Glow C3.wav")
    roots = (
        scan.Root("library_bundle", str(library["a"]), ("Plug-In Settings", "Samples"), "A", 0),
    )
    cat = catalog.build_catalog(roots=roots, index_path=library["index"])
    e = cat.get("acp:alchemy/pads/glow")
    assert e["instrument"]["plugin_id"] == "logic:alchemy" and e["details"]["preset_name"] == "Glow"
    assert e["samples"][0]["exists"] and e["samples"][0]["path"].endswith("Glow C3.wav")
    assert "by_stem" in e["samples"][0]["match"]
    assert e["internal_refs"] == ["Alchemy/Libraries/WaveNoise/White.wav"]
    assert e["status"]["resolved"] is True
