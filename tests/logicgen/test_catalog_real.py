"""Pflicht-Realtests gegen die echte Logic-Library (übersprungen, wenn Pfade fehlen).

Der Katalog wird auf die nötigen Unterordner der Startquellen begrenzt, damit der Test in
Sekunden läuft; Logik und Auflösung sind dieselben wie beim Vollscan.
"""

from __future__ import annotations

import os

import pytest

from kirabridge.logicgen import catalog, scan

HOME = os.path.expanduser("~")
LIB = os.path.join(HOME, "Music/Logic Pro Library.bundle")
APP = "/Library/Application Support/Logic"
HORN_CST = "Channel Strip Settings/Instrument/10 Orchestral/02 Brass/French Horn Section Legato.cst"
CLAR_CST = "Channel Strip Settings/Instrument/10 Orchestral/01 Woodwinds/Clarinet Legato.cst"
HORN_EXS = os.path.join(APP, "Sampler Instruments/09 Orchestral/02 Brass/French Horns Legato.exs")
CLAR_EXS = os.path.join(
    APP, "Sampler Instruments/09 Orchestral/01 Woodwinds/Clarinet Solo Legato.exs"
)

needs_library = pytest.mark.skipif(
    not all(
        os.path.exists(p)
        for p in (os.path.join(LIB, HORN_CST), os.path.join(LIB, CLAR_CST), HORN_EXS, CLAR_EXS)
    ),
    reason="echte Logic-Library nicht vorhanden",
)


@pytest.fixture(scope="module")
def real_catalog(tmp_path_factory):
    idx = str(tmp_path_factory.mktemp("idx") / "real.sqlite")
    roots = (
        scan.Root(
            "library_bundle",
            LIB,
            (
                "Channel Strip Settings/Instrument/10 Orchestral",
                "Samples/z_Legacy/Orchestral",
            ),
            "Logic Pro Library.bundle (~/Music)",
            0,
        ),
        scan.Root(
            "logic_app_support",
            APP,
            (
                "Channel Strip Settings/Instrument/10 Orchestral",
                "Sampler Instruments/09 Orchestral",
                "EXS Factory Samples/08 Orchestral",
            ),
            "/Library/Application Support/Logic",
            1,
        ),
    )
    return catalog.build_catalog(roots=roots, index_path=idx)


@needs_library
def test_french_horn_section_legato_chain(real_catalog):
    e = real_catalog.resolve_path(os.path.join(LIB, HORN_CST))
    assert e is not None
    assert e["id"] == "cst:instrument/orchestral/brass/french-horn-section-legato"
    roots = {loc["root"] for loc in e["locations"]}
    assert roots == {"library_bundle", "logic_app_support"}  # Doppelung: ein Eintrag, zwei Fundorte
    exs_refs = [r for r in e["preset_refs"] if r["kind"] == "exs"]
    assert [os.path.basename(r["path"]) for r in exs_refs] == ["French Horns Legato.exs"]
    assert exs_refs[0]["path"] == HORN_EXS
    assert e["instrument"]["plugin_id"] == "logic:sampler"
    assert e["samples"], "keine Samples aufgelöst"
    for s in e["samples"]:
        assert isinstance(s["exists"], bool)
        if s["exists"]:
            assert os.path.isfile(s["path"]) and s["sample_rate"] and s["channels"]
    assert any(s["file_name"] == "HO-4L_nA_sus_f_C3.wav" and s["exists"] for s in e["samples"])
    assert e["key_range"] == [21, 108]


@needs_library
def test_clarinet_chain(real_catalog):
    e = real_catalog.resolve_path(os.path.join(LIB, CLAR_CST))
    assert e is not None and e["name"] == "Clarinet Legato"
    exs_refs = [r for r in e["preset_refs"] if r["kind"] == "exs"]
    assert [r["path"] for r in exs_refs] == [CLAR_EXS]
    assert e["samples"] and all(isinstance(s["exists"], bool) for s in e["samples"])
    x = real_catalog.resolve_path(CLAR_EXS)
    assert x["kind"] == "exs" and x["key_range"]


@needs_library
def test_orchestra_map_sampler_files_resolve(real_catalog):
    if not os.path.exists(catalog.ORCHESTRA_MAP):
        pytest.skip("Kira-Orchester-Instrumente.json fehlt")
    r = real_catalog.check_orchestra_map()
    with_file = [t for t in r["tracks"] if t["file"] and "/09 Orchestral/" in t["file"]]
    assert len(with_file) == 13  # Klavier liegt außerhalb des Testausschnitts
    for t in with_file:
        assert t["id"] and t["found"], t
