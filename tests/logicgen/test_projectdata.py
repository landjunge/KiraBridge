"""ProjectData-Format: Roundtrip, Vergleichspaar, Events, Kanalzüge (echte 12.2-Dateien)."""

from __future__ import annotations

import struct
import unicodedata

import pytest
from logicgen_format_fixtures import BACKUP_PD, COMPRESSOR_DEFAULT_PST, CURRENT_PD, need

from kirabridge.logicgen import projectdata as P


@pytest.fixture(scope="module")
def pair():
    need(CURRENT_PD, BACKUP_PD)
    return P.ProjectData.load(BACKUP_PD), P.ProjectData.load(CURRENT_PD)


@pytest.mark.parametrize("path", [CURRENT_PD, BACKUP_PD])
def test_roundtrip_is_byte_identical(path):
    need(path)
    raw = path.read_bytes()
    pd = P.ProjectData.parse(raw)
    assert pd.to_bytes() == raw
    assert len(pd.chunks) == 837


def test_file_header_length_field(pair):
    before, after = pair
    assert struct.unpack_from("<Q", after.file_header, 16)[0] == CURRENT_PD.stat().st_size - 24
    assert CURRENT_PD.stat().st_size - BACKUP_PD.stat().st_size == 12


def test_size_difference_is_only_the_region_name(pair):
    """12 Byte Wachstum = Namensfeld eines qeSM (Ohne Namen 22 -> Wo das Licht noch trägt)."""
    before, after = pair
    grown = [
        (i, len(b.data) - len(a.data))
        for i, (a, b) in enumerate(zip(before.chunks, after.chunks, strict=True))
        if len(a.data) != len(b.data)
    ]
    assert grown == [(602, 12)]
    assert P.region_name(before.chunks[602]) == "Ohne Namen 22"
    # Logic speichert NFD: "trägt" = "tra" + U+0308 + "gt"
    assert P.region_name(after.chunks[602]) == unicodedata.normalize(
        "NFD", "Wo das Licht noch trägt"
    )
    renamed = P.set_region_name(before.chunks[602], "Wo das Licht noch trägt")
    assert len(renamed.data) == len(after.chunks[602].data)
    assert renamed.data[0x10 : 0x12 + 25] == after.chunks[602].data[0x10 : 0x12 + 25]
    assert renamed.declared_length == after.chunks[602].declared_length


def test_velocity_change_reproduces_logic_file_exactly(pair):
    before, after = pair
    old = before.chunks[673].data
    new = P.set_velocity(old, 0, 90)
    assert new == after.chunks[673].data
    assert sum(x != y for x, y in zip(old, new, strict=True)) == 1
    assert P.notes_in(old)[0].velocity == 0x2B
    # Kein anderes Längenfeld/Zähler in der Sequenz hängt an der Velocity
    assert len(new) == len(old)


def test_no_other_note_differences_between_backup_and_current(pair):
    before, after = pair
    for i, (a, b) in enumerate(zip(before.chunks, after.chunks, strict=True)):
        if a.name != "EvSq" or i == 673:
            continue
        na, nb = P.notes_in(a.data), P.notes_in(b.data)
        assert [(n.position, n.pitch, n.velocity, n.length) for n in na] == [
            (n.position, n.pitch, n.velocity, n.length) for n in nb
        ], i


def test_note_layout(pair):
    _, after = pair
    first = P.notes_in(after.chunks[673].data)[0]
    assert (first.position, first.pitch, first.velocity, first.length, first.channel) == (
        P.BAR1_TICK,
        50,
        90,
        2592,
        0,
    )


def test_note_events_rebuild_and_resize(pair):
    _, after = pair
    pd = P.ProjectData.parse(CURRENT_PD.read_bytes())
    notes = [
        P.Note(
            position=P.BAR1_TICK + k * 480,
            pitch=60 + k,
            velocity=20 + 30 * k,
            length=240,
            channel=1,
        )
        for k in range(4)
    ]
    data = P.build_note_events(notes)
    assert [(n.position, n.pitch, n.velocity, n.length, n.channel) for n in P.notes_in(data)] == [
        (n.position, n.pitch, n.velocity, n.length, n.channel) for n in notes
    ]
    assert data.endswith(P.END_RECORD)
    pd.replace_data(673, data)
    raw = pd.to_bytes()
    again = P.ProjectData.parse(raw)
    assert struct.unpack_from("<Q", raw, 16)[0] == len(raw) - 24
    assert len(again.chunks[673].data) == len(data) == 4 * 32 + 16


def test_tempo_and_markers(pair):
    _, after = pair
    info = P.read_project_data(after)
    assert info["tempo"][0]["position"] == P.BAR1_TICK
    assert info["tempo"][0]["bpm"] == pytest.approx(68.7731)
    assert [m["name"] for m in info["markers"]][:2] == ["I Ferner Atem", "II Umlaufbahn"]
    assert info["markers"][1]["bar"] == 49.0 == info["tempo"][1]["bar"]


def test_tracks_map_to_channel_strips(pair):
    _, after = pair
    tracks = P.tracks(after)
    assert len(tracks) == 16
    celesta = tracks[1]
    assert (celesta["region_name"], celesta["env_name"], celesta["channel_name"]) == (
        "Celesta - Lichtpunkte",
        "Toy Celesta",
        "Inst 2",
    )
    assert celesta["instrument"]["plugin_name"] == "Sampler"
    assert celesta["instrument"]["exs"] == "Toy Celesta.exs"
    cello = next(t for t in tracks if t["patch_name"] == "Studio Cellos")
    assert cello["instrument"]["exs"] == "Studio Cellos.exs"


def test_compressor_blob_layout_matches_pst():
    need(COMPRESSOR_DEFAULT_PST)
    blob = COMPRESSOR_DEFAULT_PST.read_bytes()
    params = P.compressor_params(blob)
    assert params["threshold_db"]["value"] == -20
    assert params["ratio"]["value"] == pytest.approx(2.1, abs=1e-4)
    assert params["attack_ms"]["value"] == 15
    assert params["makeup_db"]["value"] == 0
    new, bad = P.set_compressor_params(blob, {"threshold_db": -24.5, "ratio": 4.0, "nope": 1})
    assert bad == ["nope"]
    assert len(new) == len(blob)
    assert P.compressor_params(new)["threshold_db"]["value"] == -24.5


def test_project_compressor_record(pair):
    _, after = pair
    slots = P.plugin_slots(after)
    comp = next(s for s in slots[7] if s.get("plugin_name") == "Compressor")
    assert comp["slot"] == 4 and comp["kind"] == "audio_fx"
    assert comp["parameters"]["threshold_db"]["value"] == pytest.approx(-17.5)
    # 700-Byte-Variante mit Zwischenteil: Blob am Ende
    long_comp = next(s for s in slots[13] if s.get("plugin_name") == "Compressor")
    assert long_comp["length"] == 700 and "parameters" in long_comp


def test_region_length_and_name_padding(pair):
    _, after = pair
    klavier = next(t for t in P.tracks(after) if t["region_name"] == "Klavier - Motiv")
    mseq = after.chunks[klavier["mseq_index"]]
    assert P.region_length(mseq) == 1493760  # 389 Takte, deckt letzte Note ab
    assert klavier["region_position"] == P.REGION_ORIGIN
    for name in ("ab", "abc", "Ä"):  # gerade/ungerade/NFD
        renamed = P.set_region_name(mseq, name)
        assert P.region_name(renamed) == unicodedata.normalize("NFD", name)
        assert P.region_length(renamed) == 1493760
