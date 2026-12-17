"""Kanalzug-Leser (.cst Record-Format und Patch-#Root.cst Chunk-Format)."""

from __future__ import annotations

from kirabridge.logicgen import cst
from kirabridge.logicgen import projectdata as P

from logicgen_format_fixtures import CLAR_CST, CURRENT_PD, HORN_CST, TOY_CELESTA_PATCH, need


def test_french_horn_section_legato_references_exs():
    need(HORN_CST)
    info = cst.read_channel_strip(HORN_CST)
    assert info["name"] == "French Horn Section Legato"
    assert info["format"] == "record-0x1234"
    assert info["sampler_instrument"] == "French Horns Legato.exs"
    inst = info["slots"][0]
    assert inst["kind"] == "instrument" and inst["plugin_name"] == "EXS24"
    assert "French Horns Legato.exs" in inst["preset_refs"]
    assert "French Horns Legato.exs" in info["referenced_files"]
    assert [s["plugin_name"] for s in info["slots"][1:]] == ["Channel EQ", "SpaceDsn"]
    assert all(s["bypass"] is None for s in info["slots"])  # nicht belegt -> nicht geraten


def test_clarinet_legato():
    need(CLAR_CST)
    info = cst.read_channel_strip(CLAR_CST)
    assert info["sampler_instrument"] == "Clarinet Solo Legato.exs"


def test_patch_blob_equals_project_blob():
    """Plug-in-Zustand im Patch (#Root.cst) ist byte-gleich mit UCuA im Projekt."""
    need(TOY_CELESTA_PATCH, CURRENT_PD)
    info = cst.read_channel_strip(TOY_CELESTA_PATCH)
    assert info["format"] == "chunk" and info["sampler_instrument"] == "Toy Celesta.exs"
    rec = cst.instrument_record(TOY_CELESTA_PATCH)
    pd = P.ProjectData.load(CURRENT_PD)
    seed = next(c for c in pd.chunks if c.name == "AuCU" and c.ref_a == 8 and c.ref_b == 2)
    assert P.parse_plugin_record(rec).blob == P.parse_plugin_record(seed.data).blob
    assert len(seed.data) - len(rec) == 20  # UUID + 4 Byte im Projekt
    comp = next(s for s in info["slots"] if s["plugin_name"] == "Compressor")
    assert {p["key"] for p in comp["parameters"]} >= {"threshold_db", "ratio", "attack_ms"}
